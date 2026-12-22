"""The live adaptive loop of AI Core (Phase 15 v2; D-215, D-222, D-275 to D-284). It replaces the RB-2 live slice
(D-173, D-178): the RB-2 stage, ``BOUND_ACTIONS`` and the D-174 "no decision before the first usable classification"
gate are gone (D-229; ``deploy/policy/rb2_policy_table.json`` stays as a baseline file).

After each committed ingestion batch, for every touched session (``process``):

1. classification at the D-072 cadence (``CheckpointPolicy``), for labels only; it never gates a decision (D-222);
2. ``TransitionTracker.step`` (``ai_core.adaptive``) over the session's stored rows: the decision point (the opening
   batch after the login, then every batch with a command), the state, P(s) from the controller's published health
   document and the session's switch state, the pending transition closed with ``cdp-adaptive-reward-v2`` (D-319) and the
   Q update (act-learn only), and the selected action;
3. the closed transition and the decision go to ``adaptive_transitions`` and ``adaptive_decisions`` in one transaction;
4. act-frozen and act-learn: a profile-changing decision goes on the bounded queue of ``ControllerWorker``, whose
   single thread does all controller I/O (R-10: ingestion never waits; a full queue is ``failed / queue_full``). The
   final results come back to this thread, the only writer (``drain``, also on the follower's idle ``tick``):
   ``action_results``, the tracker (executed action, confirmed profile) and the latency fields.

A Cowrie close, an inferred timeout (``sweep_closed``) and a containment end the episode with a terminal transition.
A closed session is classified once at close and finalized (``session_finalization``) for the report service, but only
once the Safety Guard is done with it (R-09, D-292): ``FINALIZE_GRACE_S`` after its close and with no ``pending`` guard
block or disconnect; after ``FINALIZE_MAX_WAIT_S`` it is finalized regardless, so a crashed guard cannot hold a report
forever (the report then shows the pending status as it is).
act-learn saves the table after every batch that changed it, and checkpoints at start, every ``checkpoint_every``
updates and at shutdown (``agent_checkpoints``). Every failure is contained per session and logged without command
text; nothing here can stop ingestion.
"""
from __future__ import annotations

import json
import logging
import queue
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Dict, Iterable, Mapping, Optional

from ai_core.adaptive import store
from ai_core.adaptive.actions import REGISTRY
from ai_core.adaptive.agent import AdaptiveAgent
from ai_core.adaptive.config import AdaptiveConfig
from ai_core.adaptive.state import STATE_VERSION
from ai_core.adaptive.tracker import TransitionTracker
from ai_core.classifier.result import ClassificationMetadata
from ai_core.persistence.db import transaction

from .checkpoint import TRIGGER_CLOSE, TRIGGER_DISPLAY, CheckpointPolicy

log = logging.getLogger("ai_core.orchestrator")

MODE_OFF, MODE_SHADOW, MODE_FROZEN, MODE_LEARN = "off", "shadow", "act-frozen", "act-learn"
MODES = (MODE_OFF, MODE_SHADOW, MODE_FROZEN, MODE_LEARN)
ACT_MODES = (MODE_FROZEN, MODE_LEARN)
USABLE_STATUSES = ("ok", "degraded")
IDEMPOTENCY_PREFIX = "cdp-live-"
PIPELINE_VERSION = "cdp-live-pipeline-v2"
REQUEST_SCHEMA_VERSION = "2.0"           # action-request carrying a cdp-adaptive-state-v1 state ID (D-283)
QUEUE_SIZE = 64
FINALIZE_GRACE_S = 15.0        # R-09: the guard's verify timeout (5 s, guard_triggers.json) plus its poll and a margin
FINALIZE_MAX_WAIT_S = 300.0
HEALTH_REFRESH_S = 5.0
DISPLAY_TICK_BUDGET_S = 0.25      # D-424: display classifications per idle tick stop after this much time
DISPLAY_TICK_MAX = 8              # ... or after this many sessions; the rest wait for the next tick
FINAL = ("applied", "rejected", "failed", "expired")
EV_PROFILE_APPLIED, EV_COMMAND = "cdp.deception.profile_applied", "cowrie.command.input"


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _j(obj) -> str:
    return json.dumps(obj, sort_keys=True, default=str)


def default_router_factory():
    """The Phase 9 ClassifierRouter: loads the pinned model once (or starts on the rule fallback); never raises.
    ``CLASSIFIER_RULESET`` picks the fallback ruleset (``cdp-rules-v1`` by default, ``cdp-rules-v2`` opt-in, D-422)."""
    import os
    from ai_core.classifier.router import ClassifierRouter
    from .fallback_rules import RULESETS, rules_factory_for
    chosen = os.environ.get("CLASSIFIER_RULESET")
    if chosen and chosen not in RULESETS:
        log.warning("classifier_ruleset_unknown value_ignored=1 using=cdp-rules-v1")
    return ClassifierRouter(rules_factory=rules_factory_for(os.environ))


def _usable(result: Mapping) -> bool:
    return result.get("status") in USABLE_STATUSES and bool(result.get("predicted_labels"))


class ControllerWorker:
    """The only thread that talks to the controller (R-10, D-277): submissions from a bounded queue, in order, and the
    health document every ``refresh_s``. ``put`` never blocks; results wait in ``results`` for the writer thread."""

    def __init__(self, controller, *, size: int = QUEUE_SIZE, refresh_s: float = HEALTH_REFRESH_S):
        self.controller, self.refresh_s = controller, refresh_s
        self.health = self._health()              # once at start-up, on the caller's thread (not on ingestion)
        self._q: queue.Queue = queue.Queue(maxsize=size)
        self.results: queue.SimpleQueue = queue.SimpleQueue()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="controller-worker", daemon=True)
        self._thread.start()

    def _health(self) -> Optional[dict]:
        try:
            h = self.controller.health()
        except Exception:  # noqa: BLE001 - unreadable health means P(s) = {No-op} (fail closed)
            return None
        return h if isinstance(h, dict) else None

    def put(self, request: dict) -> bool:
        try:
            self._q.put_nowait(request)
            return True
        except queue.Full:
            return False

    @property
    def depth(self) -> int:
        return self._q.qsize()

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                req = self._q.get(timeout=self.refresh_s)
            except queue.Empty:
                req = None
            if req is not None:
                try:
                    res = self.controller.submit(req)
                except Exception as exc:  # noqa: BLE001 - the client never raises; a bug guard
                    res = {"status": "failed", "result_code": "client_error", "result_message": type(exc).__name__}
                self.results.put((req["decision_id"], res))
            self.health = self._health()          # the client caches it for a few seconds

    def close(self, timeout: float = 2.0) -> None:
        """Stop; requests still queued are never submitted and come back as ``failed / shutdown``."""
        self._stop.set()
        while True:
            try:
                req = self._q.get_nowait()
            except queue.Empty:
                break
            if req is not None:
                self.results.put((req["decision_id"], {"status": "failed", "result_code": "shutdown",
                                                       "result_message": "ai-core stopped before submission"}))
        self._q.put(None)                         # wakes the worker; the queue was just emptied
        self._thread.join(timeout)


class LivePipeline:
    def __init__(self, conn, *, router_factory: Callable[[], object], agent: AdaptiveAgent, mode: str = MODE_SHADOW,
                 policy=None, policy_name: str = "agent", controller=None, config: Optional[AdaptiveConfig] = None,
                 table_path: Optional[Path] = None, checkpoint: Optional[CheckpointPolicy] = None,
                 containment_lookup: Optional[Callable[[str], Optional[Mapping]]] = None, reward=None,
                 clock: Callable[[], str] = _now, id_factory: Callable[[], str] = lambda: str(uuid.uuid4()),
                 queue_size: int = QUEUE_SIZE, lock=None):
        if mode not in MODES[1:]:
            raise ValueError(f"mode must be one of {MODES[1:]} (off runs no pipeline)")
        if mode in ACT_MODES and controller is None:
            raise ValueError(f"mode {mode!r} needs a controller client")
        if (policy is not None or policy_name != "agent") and mode != MODE_FROZEN:
            raise ValueError("baseline policies run only in act-frozen (D-215)")
        self.conn, self.mode, self.agent, self.policy_name = conn, mode, agent, policy_name
        self.config = config or AdaptiveConfig()
        self.config_sha256 = self.config.sha256()
        self.table_path = Path(table_path) if table_path else None
        self.loaded_sha256 = (store.file_sha256(self.table_path)
                              if self.table_path is not None and self.table_path.is_file() else None)
        self.tracker = TransitionTracker(policy or agent, mode=mode, reward=reward, reward_config=self.config.reward)
        self.checkpoint = checkpoint or CheckpointPolicy()
        self.worker = ControllerWorker(controller, size=queue_size) if controller is not None else None
        self._router_factory, self._router = router_factory, None
        self._clock, self._ids = clock, id_factory
        self._lock, self._closed = lock, False
        # Re-audit R-06 (D-187): session_id -> the Safety Guard's record (read-only), or None.
        self._containment_lookup = containment_lookup
        self._inflight: Dict[str, tuple] = {}    # decision UUID -> (session, step ID) until its final result
        self._uuid_of: Dict[str, str] = {}       # step ID -> decision UUID until its transition closes (act-learn)
        self._awaiting: Dict[str, set] = {}      # session -> applied decision UUIDs whose effect is not seen yet
        self._saved_updates = self._ckpt_updates = agent.updates
        self.counters: Dict[str, int] = {}
        self._display_pending: Dict[str, None] = {}   # D-424: open sessions to classify for display (ordered)
        self._payload = (None, None)              # (updates, payload SHA-256): recomputed only when the table changed
        self._snapshot()

    # ---- helpers ---------------------------------------------------------------------------------
    @property
    def router(self):
        if self._router is None:
            self._router = self._router_factory()            # loads the model once (or starts on the fallback)
        return self._router

    def _count(self, key: str, n: int = 1) -> None:
        self.counters[key] = self.counters.get(key, 0) + n

    def health(self) -> Optional[dict]:
        return self.worker.health if self.worker is not None else None

    def _last_prediction(self, sid: str) -> Optional[dict]:
        """The latest agent-path prediction (D-424: display rows never count for the D-072 triggers)."""
        row = self.conn.execute("SELECT * FROM predictions WHERE session_id=? AND trigger != ? "
                                "ORDER BY created_at DESC, rowid DESC LIMIT 1", (sid, TRIGGER_DISPLAY)).fetchone()
        return dict(row) if row else None

    def _last_display_count(self, sid: str) -> Optional[int]:
        row = self.conn.execute("SELECT MAX(command_count) FROM predictions WHERE session_id=? AND trigger=?",
                                (sid, TRIGGER_DISPLAY)).fetchone()
        return row[0] if row else None

    def _closed_classified(self, sid: str) -> bool:
        return self.conn.execute("SELECT 1 FROM predictions WHERE session_id=? AND trigger=? LIMIT 1",
                                 (sid, TRIGGER_CLOSE)).fetchone() is not None

    def _classification(self, sid: str) -> Optional[dict]:
        """The latest usable classification: it refines the stage feature, never gates (D-222). D-424: a display
        row is never read here, so early labels reach people only, never the agent."""
        row = self.conn.execute("SELECT result_json FROM predictions WHERE session_id=? AND status IN ('ok','degraded')"
                                " AND predicted_labels != '[]' AND trigger != ? ORDER BY created_at DESC, rowid DESC "
                                "LIMIT 1", (sid, TRIGGER_DISPLAY)).fetchone()
        return json.loads(row[0]) if row else None

    def _is_contained(self, sid: str) -> bool:
        if self._containment_lookup is None:
            return False
        try:
            rec = self._containment_lookup(sid)
        except Exception:  # noqa: BLE001 - an unreadable guard record means "assume contained": no new action
            return True
        return bool(rec) and rec.get("mode") == "enforce"

    # ---- the per-batch entry points (LogFollower.on_commit and its idle tick) ---------------------
    def process(self, session_ids: Iterable[str]) -> None:
        committed = self._clock()
        self.drain()
        session_ids = list(session_ids)
        for sid in session_ids:
            try:
                self._process_one(sid, committed)
            except Exception as exc:  # noqa: BLE001 - one session's failure never affects another or ingestion
                self._count("session_errors")
                log.error("live_pipeline_error session=%s category=%s", sid, type(exc).__name__)
        self.sweep_closed(skip=frozenset(session_ids))
        self._persist()
        self._snapshot()

    def tick(self) -> None:
        """The follower's idle tick: write the controller results that arrived since the last batch, then the display
        classifications (D-424), after every decision of the batch is already made."""
        if self.drain():
            self._snapshot()
        if self._display_pending and self._display_tick():
            self._snapshot()

    def _display_tick(self) -> int:
        """Classify waiting open sessions for display, within DISPLAY_TICK_BUDGET_S and DISPLAY_TICK_MAX."""
        deadline, done = time.monotonic() + DISPLAY_TICK_BUDGET_S, 0
        for sid in list(self._display_pending)[:DISPLAY_TICK_MAX]:
            if time.monotonic() > deadline:
                break
            self._display_pending.pop(sid, None)
            try:
                row = self.conn.execute("SELECT * FROM sessions WHERE session_id=?", (sid,)).fetchone()
                if row is not None and self.checkpoint.display_due(dict(row), self._last_display_count(sid)):
                    self._classify(dict(row), TRIGGER_DISPLAY)
                    done += 1
            except Exception as exc:  # noqa: BLE001 - display is best effort; it never affects the agent or ingestion
                self._count("display_errors")
                log.error("live_pipeline_display_error session=%s category=%s", sid, type(exc).__name__)
        return done

    def _process_one(self, sid: str, committed: str) -> None:
        row = self.conn.execute("SELECT * FROM sessions WHERE session_id=?", (sid,)).fetchone()
        if row is None:
            return
        session = dict(row)
        trigger = self.checkpoint.trigger(session, self._last_prediction(sid), self._closed_classified(sid))
        if trigger is not None:
            self._classify(session, trigger)
        if self.checkpoint.display:
            if session["status"] == "closed":
                self._display_pending.pop(sid, None)
            elif self.checkpoint.display_due(session, None):     # cheap filter; the tick re-checks against the DB
                self._display_pending[sid] = None
        events = [dict(r) for r in self.conn.execute(
            "SELECT * FROM events WHERE session_id=? ORDER BY timestamp_us, file_seq, byte_offset_start", (sid,))]
        self._effects(sid, events)
        if session["status"] == "closed":
            reason = "inferred_timeout" if session.get("closure_reason") == "inferred_timeout" else "session_closed"
            self._record(sid, None, self.tracker.end(sid, events, reason), committed)
            if self._guard_done(session):
                self._finalize(sid)
            else:
                self._count("finalization_held")
            return
        step = self.tracker.step(sid, events, health=self.health(), classification=self._classification(sid),
                                 contained=self._is_contained(sid))
        self._record(sid, step.decision, step.update, committed)
        if step.terminal:
            self._count(f"episodes_ended_{step.terminal}")
            self._forget(sid)

    def _classify(self, session: dict, trigger: str) -> dict:
        sid = session["session_id"]
        if trigger == TRIGGER_DISPLAY:
            prev = self._last_display_count(sid)
        else:
            last = self._last_prediction(sid)
            prev = None if last is None else last["command_count"]
        since = None if prev is None else max(0, (session["command_count"] or 0) - (prev or 0))
        result = self.router.classify(sid, session["full_session"] or "",
                                      ClassificationMetadata.from_session(session, since)).to_dict()
        with transaction(self.conn):
            self.conn.execute(
                "INSERT OR IGNORE INTO predictions(classification_id, session_id, command_count, trigger, method, "
                "status, predicted_labels, token_count, truncated, result_json, created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (result["classification_id"], sid, session["command_count"] or 0, trigger, result.get("method"),
                 result.get("status"), json.dumps(list(result.get("predicted_labels") or ())),
                 result.get("token_count"), None if result.get("truncated") is None else int(bool(result["truncated"])),
                 json.dumps(result, sort_keys=True), self._clock()))
        self._count(f"classified_{trigger}")
        return result

    # ---- records ---------------------------------------------------------------------------------
    def _record(self, sid: str, decision: Optional[dict], update: Optional[dict], committed: str) -> None:
        if decision is None and update is None:
            return
        did = self._ids() if decision is not None else None
        now = self._clock()
        with transaction(self.conn):
            if update is not None:
                self._insert_transition(sid, update, did, now)
            if decision is not None:
                self._insert_decision(sid, did, decision, committed, now)
        if update is not None:
            self._count("transitions")
            if update["terminal"]:
                self._count("episodes")
        if decision is None:
            return
        self._count(f"decisions_{self.mode}")
        if self.tracker.learning:
            self._uuid_of[decision["decision_id"]] = did
        if decision["submit"]:
            self._submit(sid, did, decision, now)

    def _insert_decision(self, sid: str, did: str, d: dict, committed: str, now: str) -> None:
        self.conn.execute(
            "INSERT INTO adaptive_decisions(decision_id, step_id, session_id, kind, mode, policy, state_version, "
            "state_id, features_json, derivation_json, permitted_json, switch_allowed, selected_action, explored, "
            "epsilon, q_values_json, submitted, target_profile, qtable_sha256, config_sha256, committed_at, decided_at)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (did, d["decision_id"], sid, d["kind"], self.mode, self.policy_name, STATE_VERSION, d["state_id"],
             _j(d["features"]), _j(d["derivation"]), _j(d["permitted"]), int(d["switch_allowed"]),
             d["selected_action"], int(d["explored"]), d["epsilon"], _j(self.agent.values(d["state_id"])),
             int(d["submit"]), d["target_profile"], self.loaded_sha256, self.config_sha256, committed, now))

    def _insert_transition(self, sid: str, u: dict, closed_by: Optional[str], now: str) -> None:
        did = self._uuid_of.pop(u["decision_id"], u["decision_id"])
        self.conn.execute(
            "INSERT INTO adaptive_transitions(decision_id, session_id, closed_by, state_id, selected_action, "
            "executed_action, result, reward, components_json, reason_codes_json, reward_version, reward_config_sha256,"
            " next_state_id, terminal, terminal_reason, target, old_q, new_q, alpha, visits, window_events, updates, "
            "created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (did, sid, closed_by, u["state_id"], u["selected_action"], u["executed_action"], u["result"], u["reward"],
             _j(u["reward_components"]), _j(u["reason_codes"]), u["reward_version"], u["reward_config_sha256"],
             u["next_state_id"], int(u["terminal"]), u.get("terminal_reason"), u["target"], u["old_q"], u["new_q"],
             u["alpha"], u["visits"], u["window_events"], self.agent.updates, now))

    # ---- submission and results (R-10) -------------------------------------------------------------
    def _submit(self, sid: str, did: str, d: dict, now: str) -> None:
        request = {"schema_version": REQUEST_SCHEMA_VERSION, "decision_id": did,
                   "idempotency_key": IDEMPOTENCY_PREFIX + did, "session_id": sid, "state_id": d["state_id"],
                   "action_id": d["selected_action"], "parameters": {}, "requested_at": now,
                   "reason_codes": [f"policy_{self.policy_name}", f"decision_{d['kind']}",
                                    f"action_{REGISTRY.get(d['selected_action']).code}"]}
        self._inflight[did] = (sid, d["decision_id"])
        if self.worker.put(request):
            self._count("queued")
        else:
            self._result(did, {"status": "failed", "result_code": "queue_full", "decision_id": did,
                               "session_id": sid, "result_message": "submission queue full"})

    def drain(self) -> int:
        """Write every final result the controller worker has produced; returns how many."""
        n = 0
        while self.worker is not None:
            try:
                did, res = self.worker.results.get_nowait()
            except queue.Empty:
                break
            try:
                self._result(did, res)
            except Exception as exc:  # noqa: BLE001
                log.error("live_pipeline_result_error decision=%s category=%s", did, type(exc).__name__)
            n += 1
        return n

    def _result(self, did: str, res: Mapping) -> None:
        sid, step_id = self._inflight.pop(did, (res.get("session_id"), None))
        if not isinstance(sid, str):
            return
        status = res.get("status") if res.get("status") in FINAL else "failed"
        now = self._clock()
        with transaction(self.conn):
            self.conn.execute("INSERT OR REPLACE INTO action_results(decision_id, session_id, status, result_code, "
                              "result_json, recorded_at) VALUES(?,?,?,?,?,?)",
                              (did, sid, status, res.get("result_code"), _j(dict(res)), now))
            if status == "applied":                # accepted is never applied: only a final read-back result is
                self.conn.execute("UPDATE adaptive_decisions SET applied_at=? WHERE decision_id=?",
                                  (res.get("completed_at") or now, did))
        if step_id is not None:
            self.tracker.record_result(sid, step_id, status)
        if status == "applied":
            self._awaiting.setdefault(sid, set()).add(did)
        self._count(f"result_{status}")
        if status != "applied" and res.get("result_code"):
            self._count(f"result_code_{res['result_code']}")

    def _effects(self, sid: str, events: list) -> None:
        """Latency (D-284): the extension's ``profile_applied`` event for an applied decision, and the first command
        Cowrie handled after it, both on Cowrie's event clock."""
        waiting = self._awaiting.get(sid)
        if not waiting:
            return
        for i, e in enumerate(events):
            if e.get("source_event_type") != EV_PROFILE_APPLIED:
                continue
            try:
                did = json.loads(e.get("raw_event") or "{}").get("decision_id")
            except ValueError:
                continue
            if did not in waiting:
                continue
            first = next((x for x in events[i + 1:] if x.get("source_event_type") == EV_COMMAND), None)
            with transaction(self.conn):
                self.conn.execute("UPDATE adaptive_decisions SET effect_event_at=?, first_command_at=? "
                                  "WHERE decision_id=?", (e.get("timestamp_utc"),
                                                          first.get("timestamp_utc") if first else None, did))
            if first is not None:
                waiting.discard(did)

    # ---- closed sessions and eviction (R-08) ----------------------------------------------------------
    def _guard_done(self, session: Mapping) -> bool:
        """R-09 (D-292): may the report service freeze this closed session's outcome now?"""
        try:
            closed = datetime.fromisoformat(session.get("closed_at_utc") or "")
            age = (datetime.fromisoformat(self._clock()) - closed).total_seconds()
        except (TypeError, ValueError):
            return True                                     # no close time to wait from
        if age >= FINALIZE_MAX_WAIT_S:
            return True
        if age < FINALIZE_GRACE_S:
            return False
        rec = None
        if self._containment_lookup is not None:
            try:
                rec = self._containment_lookup(session["session_id"])
            except Exception:  # noqa: BLE001 - an unreadable record: wait (up to the cap)
                return False
        return not (rec and "pending" in (rec.get("block_status"), rec.get("disconnect_status")))

    def _finalize(self, sid: str) -> None:
        with transaction(self.conn):
            self.conn.execute("INSERT OR IGNORE INTO session_finalization(session_id, finalized_at) VALUES(?,?)",
                              (sid, self._clock()))
        self._forget(sid)

    def _forget(self, sid: str) -> None:
        """An ended episode keeps nothing in memory but the results still in flight (they pop on arrival)."""
        self._awaiting.pop(sid, None)
        prefix = f"{sid}#"
        for step_id in [k for k in self._uuid_of if k.startswith(prefix)]:
            del self._uuid_of[step_id]

    def sweep_closed(self, limit: int = 100, skip=frozenset()) -> int:
        """End, classify-at-close and finalize closed sessions this batch did not touch (inferred timeout, restarts,
        sessions held for the guard, R-09)."""
        rows = [r for r in self.conn.execute(
            "SELECT session_id FROM sessions WHERE status='closed' AND session_id NOT IN "
            "(SELECT session_id FROM session_finalization) ORDER BY session_id LIMIT ?", (limit,)).fetchall()
            if r["session_id"] not in skip]
        for r in rows:
            try:
                self._process_one(r["session_id"], self._clock())
            except Exception as exc:  # noqa: BLE001
                self._count("session_errors")
                log.error("live_pipeline_error session=%s category=%s", r["session_id"], type(exc).__name__)
        return len(rows)

    # ---- table persistence (act-learn) --------------------------------------------------------------
    def _persist(self) -> None:
        if not self.tracker.learning or self.table_path is None or self.agent.updates == self._saved_updates:
            return
        store.save(self.agent, self.table_path)
        self._saved_updates = self.agent.updates
        if self.agent.updates - self._ckpt_updates >= self.config.checkpoint_every:
            self.save_checkpoint("scheduled")

    def save_checkpoint(self, reason: str) -> Optional[Path]:
        if self.table_path is None:
            return None
        path = store.checkpoint(self.agent, self.table_path.parent)
        with transaction(self.conn):
            self.conn.execute(
                "INSERT INTO agent_checkpoints(reason, path, file_sha256, payload_sha256, config_sha256, "
                "agent_config_sha256, updates, states, episodes, created_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                (reason, str(path), store.file_sha256(path), store.to_document(self.agent)["payload_sha256"],
                 self.config_sha256, self.agent.config.sha256(), self.agent.updates, len(self.agent.q),
                 self.counters.get("episodes", 0), self._clock()))
        self._ckpt_updates = self.agent.updates
        return path

    def close(self) -> None:
        """Shutdown: stop the worker, write its last results, save and checkpoint the table (act-learn), unlock."""
        if self._closed:
            return
        self._closed = True
        if self.worker is not None:
            self.worker.close()
            self.drain()
        if self.tracker.learning and self.table_path is not None:
            store.save(self.agent, self.table_path)
            self.save_checkpoint("shutdown")
        if self._lock is not None:
            self._lock.close()

    # ---- status (read by the API threads: a snapshot built on this thread, never the live table) ------
    def _snapshot(self) -> None:
        a = self.agent
        if self._payload[0] != a.updates:
            self._payload = (a.updates, store.to_document(a)["payload_sha256"])
        h = self.health()
        self.status = {
            "mode": self.mode, "policy": self.policy_name, "learning": self.tracker.learning,
            "versions": dict(store.VERSIONS), "config_sha256": self.config_sha256,
            "agent_config_sha256": a.config.sha256(), "checkpoint_every": self.config.checkpoint_every,
            "qtable_path": str(self.table_path) if self.table_path else None,
            "qtable_loaded_sha256": self.loaded_sha256, "qtable_payload_sha256": self._payload[1],
            "epsilon": a.epsilon() if self.tracker.learning else 0.0, "updates": a.updates,
            "states_reached": len(a.q), "active_episodes": len(self.tracker.sessions),
            "queue_depth": self.worker.depth if self.worker is not None else 0,
            "controller_health_ok": h is not None,
            "controller_policy": h.get("policy") if h is not None else None, "counters": dict(self.counters)}

    def classifier_health(self) -> Optional[dict]:
        return None if self._router is None else self._router.health().to_dict()

    def describe(self) -> dict:
        return {"pipeline_version": PIPELINE_VERSION, "mode": self.mode, "policy": self.policy_name,
                "checkpoint": self.checkpoint.describe(),
                "controller": getattr(self.worker.controller, "base_url", None) if self.worker else None,
                "counters": self.status["counters"]}
