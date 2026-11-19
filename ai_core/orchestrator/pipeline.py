"""The live vertical slice (audit F-01, D-173): after each committed ingestion batch, for every touched session:

1. ``CheckpointPolicy.trigger`` decides whether to classify now (D-072 live policy, D-174);
2. ``ClassifierRouter.classify`` (model or rule fallback; never raises) -> ``predictions`` row;
3. no RL decision before the first usable classification (F-21), none for a closed session and none for a session
   the Safety Guard has contained (re-audit R-06, D-187);
4. ``ObservationBuilder.build`` -> state 0..143 (per-session carry-over memory kept in process);
5. ``LivePolicy.select`` (frozen table, epsilon 0, masked to the controller's verified actions; F-04)
   -> ``rl_decisions`` row;
6. mode ``act`` only: a profile-changing action is sent to the controller service and its final result is
   stored in ``action_results``; mode ``shadow`` records the decision without submitting it.

Closed sessions (including sessions closed by the inferred timeout, which no batch touches) are classified once
at close and finalized by ``sweep_closed``. Every failure is contained per session and logged without command
text; nothing here can stop ingestion (the follower also contains ``on_commit`` exceptions).
"""
from __future__ import annotations

import json
import logging
import uuid
from datetime import datetime, timezone
from typing import Callable, Dict, Iterable, Mapping, Optional

from ai_core.classifier.result import ClassificationMetadata
from ai_core.observations.builder import ObservationBuilder, ObservationInputError, SessionMemory
from ai_core.persistence.db import transaction
from ai_core.rl.actions import REGISTRY
from ai_core.rl.controller_port import ActionRequest

from .checkpoint import TRIGGER_CLOSE, CheckpointPolicy
from .policy import LivePolicy

log = logging.getLogger("ai_core.orchestrator")

MODE_OFF, MODE_SHADOW, MODE_ACT = "off", "shadow", "act"
MODES = (MODE_OFF, MODE_SHADOW, MODE_ACT)
BOUND_ACTIONS = frozenset({0, 1, 2, 8})          # D-130: SAFE_BASELINE, PROFILE_A, PROFILE_G (+ No-op)
USABLE_STATUSES = ("ok", "degraded")
IDEMPOTENCY_PREFIX = "cdp-live-"
PIPELINE_VERSION = "cdp-live-pipeline-v1"


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def default_router_factory():
    """The Phase 9 ClassifierRouter: loads the pinned model once (or starts on the rule fallback); never raises."""
    from ai_core.classifier.router import ClassifierRouter
    return ClassifierRouter()


def _usable(result: Mapping) -> bool:
    return result.get("status") in USABLE_STATUSES and bool(result.get("predicted_labels"))


class LivePipeline:
    def __init__(self, conn, *, router_factory: Callable[[], object], policy: LivePolicy,
                 checkpoint: Optional[CheckpointPolicy] = None, controller=None, mode: str = MODE_SHADOW,
                 builder: Optional[ObservationBuilder] = None, clock: Callable[[], str] = _now,
                 id_factory: Callable[[], str] = lambda: str(uuid.uuid4()),
                 containment_lookup: Optional[Callable[[str], Optional[Mapping]]] = None):
        if mode not in MODES:
            raise ValueError(f"mode must be one of {MODES}")
        if mode == MODE_ACT and controller is None:
            raise ValueError("mode 'act' needs a controller client")
        self.conn = conn
        self.mode = mode
        self.policy = policy
        self.checkpoint = checkpoint or CheckpointPolicy()
        self.controller = controller
        self.builder = builder or ObservationBuilder(clock=clock)
        self._router_factory = router_factory
        self._router = None
        self._clock = clock
        self._ids = id_factory
        self._memory: Dict[str, SessionMemory] = {}
        self._profile: Dict[str, str] = {}
        self.counters: Dict[str, int] = {}
        # Re-audit R-06 (D-187): session_id -> the Safety Guard's record (read-only), or None. A session with an
        # enforce-mode record is contained: it is still classified, but no deception decision is made for it.
        self._containment_lookup = containment_lookup

    # ---- helpers ---------------------------------------------------------------------------------
    @property
    def router(self):
        if self._router is None:
            self._router = self._router_factory()            # loads the model once (or starts on the fallback)
        return self._router

    def _count(self, key: str) -> None:
        self.counters[key] = self.counters.get(key, 0) + 1

    def _last_prediction(self, sid: str) -> Optional[dict]:
        row = self.conn.execute("SELECT * FROM predictions WHERE session_id=? ORDER BY created_at DESC, rowid DESC "
                                "LIMIT 1", (sid,)).fetchone()
        return dict(row) if row else None

    def _closed_classified(self, sid: str) -> bool:
        return self.conn.execute("SELECT 1 FROM predictions WHERE session_id=? AND trigger=? LIMIT 1",
                                 (sid, TRIGGER_CLOSE)).fetchone() is not None

    def _first_usable_seen(self, sid: str) -> bool:
        return self.conn.execute("SELECT 1 FROM predictions WHERE session_id=? AND status IN ('ok','degraded') "
                                 "AND predicted_labels != '[]' LIMIT 1", (sid,)).fetchone() is not None

    def _is_contained(self, sid: str) -> bool:
        if self._containment_lookup is None:
            return False
        try:
            rec = self._containment_lookup(sid)
        except Exception:  # noqa: BLE001 - an unreadable guard record means "assume contained": no new action
            return True
        return bool(rec) and rec.get("mode") == "enforce"

    def supported_actions(self) -> frozenset:
        if self.controller is not None:
            live = self.controller.supported_actions()
            if live or self.mode == MODE_ACT:
                return frozenset(live) | {0}
        return BOUND_ACTIONS

    # ---- the per-batch entry point (LogFollower.on_commit) ----------------------------------------
    def process(self, session_ids: Iterable[str]) -> None:
        if self.mode == MODE_OFF:
            return
        for sid in session_ids:
            try:
                self._process_one(sid)
            except Exception as exc:  # noqa: BLE001 - one session's failure never affects another or ingestion
                self._count("session_errors")
                log.error("live_pipeline_error session=%s category=%s", sid, type(exc).__name__)
        self.sweep_closed()

    def _process_one(self, sid: str) -> None:
        row = self.conn.execute("SELECT * FROM sessions WHERE session_id=?", (sid,)).fetchone()
        if row is None:
            return
        session = dict(row)
        trigger = self.checkpoint.trigger(session, self._last_prediction(sid), self._closed_classified(sid))
        if trigger is None:
            if session["status"] == "closed":
                self._finalize(sid)
            return
        result = self._classify(session, trigger)
        if session["status"] == "closed":
            self._finalize(sid)
            return
        if not (_usable(result) or self._first_usable_seen(sid)):
            self._count("decisions_skipped_before_first_usable_classification")
            return
        if self._is_contained(sid):
            self._count("decisions_skipped_contained")
            return
        self._decide(session, result)

    def _classify(self, session: dict, trigger: str) -> dict:
        sid = session["session_id"]
        last = self._last_prediction(sid)
        since = None if last is None else max(0, (session["command_count"] or 0) - (last["command_count"] or 0))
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

    def _decide(self, session: dict, result: dict) -> None:
        sid = session["session_id"]
        try:
            build = self.builder.build(session, result, self._memory.get(sid))
        except ObservationInputError as exc:
            self._count("observation_errors")
            log.error("observation_error session=%s detail=%s", sid, type(exc).__name__)
            return
        self._memory[sid] = build.memory
        sel = self.policy.select(build.state_id, self.supported_actions())
        spec = REGISTRY.get(sel.action_id)
        current = self._profile.get(sid)
        submit = (self.mode == MODE_ACT and sel.action_id != 0 and spec.target_profile != current)
        reasons = list(build.derivation.reason_codes) + [f"policy_{self.policy.policy_id}", f"selection_{sel.source}",
                                                          f"action_{spec.code}"]
        if self.mode == MODE_ACT and sel.action_id != 0 and not submit:
            reasons.append("target_profile_already_active")
        decision_id = self._ids()
        now = self._clock()
        with transaction(self.conn):
            self.conn.execute(
                "INSERT INTO rl_decisions(decision_id, session_id, classification_id, state_id, policy_id, policy_sha256,"
                " table_action, selected_action, submitted, selection_source, mode, reason_codes, observation_json,"
                " created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (decision_id, sid, result.get("classification_id"), build.state_id, self.policy.policy_id,
                 self.policy.sha256, sel.table_action, sel.action_id, int(submit), sel.source, self.mode,
                 json.dumps(reasons), json.dumps({"observation": build.observation.to_dict(),
                                                  "derivation": build.derivation.to_dict()}, sort_keys=True), now))
        self._count(f"decisions_{self.mode}")
        if not submit:
            return
        request = ActionRequest(decision_id=decision_id, idempotency_key=IDEMPOTENCY_PREFIX + decision_id,
                                session_id=sid, state_id=build.state_id, action_id=sel.action_id, requested_at=now,
                                reason_codes=tuple(r for r in reasons if len(r) <= 80)[:32], parameters={})
        res = self.controller.submit(request.to_dict())
        with transaction(self.conn):
            self.conn.execute("INSERT OR REPLACE INTO action_results(decision_id, session_id, status, result_code, "
                              "result_json, recorded_at) VALUES(?,?,?,?,?,?)",
                              (decision_id, sid, res.get("status", "failed"), res.get("result_code"),
                               json.dumps(res, sort_keys=True), self._clock()))
        if res.get("status") == "applied" and res.get("active_profile"):
            self._profile[sid] = res["active_profile"]
        self._count(f"submitted_{res.get('status', 'failed')}")

    # ---- closed sessions --------------------------------------------------------------------------
    def _finalize(self, sid: str) -> None:
        with transaction(self.conn):
            self.conn.execute("INSERT OR IGNORE INTO session_finalization(session_id, finalized_at) VALUES(?,?)",
                              (sid, self._clock()))
        self._memory.pop(sid, None)
        self._profile.pop(sid, None)

    def sweep_closed(self, limit: int = 100) -> int:
        """Classify-at-close and finalize closed sessions that no batch touched (inferred timeout, restarts)."""
        if self.mode == MODE_OFF:
            return 0
        rows = self.conn.execute(
            "SELECT session_id FROM sessions WHERE status='closed' AND session_id NOT IN "
            "(SELECT session_id FROM session_finalization) ORDER BY session_id LIMIT ?", (limit,)).fetchall()
        for r in rows:
            try:
                self._process_one(r["session_id"])
            except Exception as exc:  # noqa: BLE001
                self._count("session_errors")
                log.error("live_pipeline_error session=%s category=%s", r["session_id"], type(exc).__name__)
        return len(rows)

    def classifier_health(self) -> Optional[dict]:
        return None if self._router is None else self._router.health().to_dict()

    def describe(self) -> dict:
        return {"pipeline_version": PIPELINE_VERSION, "mode": self.mode, "policy": self.policy.describe(),
                "checkpoint": self.checkpoint.describe(), "controller": getattr(self.controller, "base_url", None),
                "supported_actions": sorted(self.supported_actions()), "counters": dict(self.counters)}
