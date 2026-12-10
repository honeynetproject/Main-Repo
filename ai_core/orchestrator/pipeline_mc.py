"""The live adaptive loop for agent v2 (Monte-Carlo, ``ADAPTIVE_AGENT=v2``; D-342; Revision 3 §6–§7).

``LivePipelineMC`` is the Phase 15 v2 ``LivePipeline`` (classification cadence, decisions, the bounded controller
worker, results, latency, finalization, eviction) with the agent-v2 tracker and persistence:

* every closed window is written to ``adaptive_steps`` when it closes (its reward is authoritative and never
  recomputed); after every step of an act-learn session its complete tracker snapshot is written to
  ``adaptive_session_state`` in the same transaction as the step's records;
* at the terminal event an eligible trajectory is checked against the stored rows and applied once through the update
  journal (``journal_mc``: T1, table save, T2); the ledger (``adaptive_episodes``) records ``applied`` or
  ``discarded`` with a reason; ``adaptive_transitions`` gets the applied episodes' rows with their update fields;
* ``recover()`` runs at start, before the follower: journal reconciliation first, then every snapshot is restored (or
  the session excluded: never a partial trajectory) and caught up with the rows committed after it. Ingestion calls
  the loop after every committed batch, so at most one batch can be committed but unprocessed, and catching up
  restored sessions before the next batch reproduces the original partition;
* a session first seen with earlier decisions (another mode, or a lost snapshot) is excluded, so learning only ever
  uses trajectories that act-learn saw from their opening decision;
* a journal conflict or a write failure halts learning: no table write and no submission from then on (the service
  runs a conflict found at start as shadow).
"""
from __future__ import annotations

import json
import logging
import uuid
from pathlib import Path
from typing import Callable, Optional

from ai_core.adaptive import journal_mc, store_mc
from ai_core.adaptive.config_mc import AdaptiveConfigMC
from ai_core.adaptive.journal_mc import JournalConflict, TableState
from ai_core.adaptive.tracker_live import LiveEpisodeTracker, SnapshotError, known
from ai_core.adaptive.tracker_mc import episode_id, trajectory_sha256
from ai_core.persistence.db import transaction

from .pipeline import MODE_LEARN, QUEUE_SIZE, LivePipeline, _j, _now

log = logging.getLogger("ai_core.orchestrator")
PIPELINE_MC_VERSION = "cdp-live-pipeline-mc-v1"


class LivePipelineMC(LivePipeline):
    def __init__(self, conn, *, router_factory: Callable[[], object], table: TableState, mode: str, policy=None,
                 policy_name: str = "agent", controller=None, config: Optional[AdaptiveConfigMC] = None,
                 checkpoint=None, containment_lookup=None, reward=None, clock: Callable[[], str] = _now,
                 id_factory: Callable[[], str] = lambda: str(uuid.uuid4()), queue_size: int = QUEUE_SIZE, lock=None):
        self.table, self.halted = table, None
        super().__init__(conn, router_factory=router_factory, agent=table.agent, mode=mode, policy=policy,
                         policy_name=policy_name, controller=controller, config=config or AdaptiveConfigMC(),
                         table_path=table.path, checkpoint=checkpoint, containment_lookup=containment_lookup,
                         reward=reward, clock=clock, id_factory=id_factory, queue_size=queue_size, lock=lock)
        learn = mode == MODE_LEARN and policy is None and table.path is not None
        self.tracker = LiveEpisodeTracker(policy or table.agent, mode=mode, reward=reward,
                                          reward_config=self.config.reward, learn=learn)
        self.tracker.applied = set(table.applied)
        self.versions_json = json.dumps(store_mc.VERSIONS, sort_keys=True)
        self._written: dict = {}                # session -> snapshot JSON last written
        self._snapshot()

    # ---- start-up recovery ----------------------------------------------------------------------------
    def recover(self) -> dict:
        out = {"reconcile": None, "restored": 0, "excluded": 0, "stale": 0, "mode_changed": 0}
        rows = self.conn.execute("SELECT * FROM adaptive_session_state ORDER BY session_id").fetchall()
        if not self.tracker.learning:
            for r in rows:                     # an act-learn run's open trajectories cannot continue in this mode
                self._discard_snapshot(r, "mode_changed")
                out["mode_changed"] += 1
            return out
        try:
            out["reconcile"] = journal_mc.reconcile(self.conn, self.table)
        except JournalConflict as e:
            self._halt(f"journal_conflict: {e}")
            return out
        self.tracker.applied = set(self.table.applied)
        for r in self.conn.execute("SELECT * FROM adaptive_session_state ORDER BY session_id").fetchall():
            sid = r["session_id"]
            sess = self.conn.execute("SELECT status FROM sessions WHERE session_id=?", (sid,)).fetchone()
            final = self.conn.execute("SELECT 1 FROM session_finalization WHERE session_id=?", (sid,)).fetchone()
            if sess is None or final is not None:
                self._discard_snapshot(r, "stale")
                out["stale"] += 1
                continue
            reason = None
            if r["versions_json"] != self.versions_json or r["config_sha256"] != self.config_sha256:
                reason = "version_mismatch"
            else:
                try:
                    doc = json.loads(r["snapshot_json"])
                    self.tracker.restore(sid, doc)
                    if trajectory_sha256(doc["trajectory"]) != trajectory_sha256(self._stored_steps(sid)):
                        reason = "integrity_mismatch"
                except (ValueError, KeyError, TypeError, SnapshotError):
                    reason = "crash_unrecoverable"
            if reason is not None:
                self.tracker.sessions.pop(sid, None)
                self._exclude(sid, reason)
                out["excluded"] += 1
            else:
                self._replay_results(sid)
                out["restored"] += 1
            try:
                self._process_one(sid, self._clock())      # catch up with the rows committed after the snapshot
            except Exception as exc:  # noqa: BLE001
                self._count("session_errors")
                log.error("live_pipeline_error session=%s category=%s", sid, type(exc).__name__)
        # sessions the unprocessed batch may have started: open, never seen by act-learn (no snapshot, no decision, no
        # ledger row); processing them now, before the next batch, keeps their first batch on its own
        fresh = self.conn.execute(
            "SELECT session_id FROM sessions WHERE status != 'closed' AND session_id NOT IN (SELECT session_id FROM "
            "adaptive_session_state) AND session_id NOT IN (SELECT session_id FROM adaptive_decisions) AND session_id "
            "NOT IN (SELECT session_id FROM adaptive_episodes) ORDER BY session_id").fetchall()
        for r in fresh:
            try:
                self._process_one(r["session_id"], self._clock())
                out["caught_up_new"] = out.get("caught_up_new", 0) + 1
            except Exception as exc:  # noqa: BLE001
                self._count("session_errors")
                log.error("live_pipeline_error session=%s category=%s", r["session_id"], type(exc).__name__)
        self._snapshot()
        return out

    def _replay_results(self, sid: str) -> None:
        """Controller results stored after the snapshot was written are fed to the tracker again, in decision order:
        a result that came before its window closed sets the executed action, a later one only moves the confirmed
        profile (``late_applied``), exactly as when it first arrived."""
        sess = self.tracker.sessions[sid]
        for step_id in sorted(sess.issued, key=lambda k: int(k.rsplit("#", 1)[1])):
            row = self.conn.execute("SELECT r.status FROM action_results r JOIN adaptive_decisions d ON d.decision_id = "
                                    "r.decision_id WHERE d.step_id=? ORDER BY d.rowid DESC LIMIT 1", (step_id,)).fetchone()
            if row is not None:
                self.tracker.record_result(sid, step_id, row["status"])
        with transaction(self.conn):
            self._write_snapshot(sid, force=True)

    def _stored_steps(self, sid: str) -> list:
        return [{"decision_id": r["step_id"], "state_id": r["state_id"], "executed_action": r["executed_action"],
                 "reward": r["reward"], "terminal": bool(r["terminal"])} for r in self.conn.execute(
            "SELECT * FROM adaptive_steps WHERE session_id=? ORDER BY seq", (sid,))]

    def _events(self, sid: str) -> list:
        return [dict(r) for r in self.conn.execute(
            "SELECT * FROM events WHERE session_id=? ORDER BY timestamp_us, file_seq, byte_offset_start", (sid,))]

    def _exclude(self, sid: str, reason: str) -> None:
        n = self.conn.execute("SELECT COUNT(*) FROM adaptive_decisions WHERE session_id=?", (sid,)).fetchone()[0]
        self.tracker.exclude(sid, reason, self._events(sid), n)
        self._count(f"excluded_{reason}")
        with transaction(self.conn):
            self._write_snapshot(sid, force=True)

    def _discard_snapshot(self, r, reason: str) -> None:
        try:
            traj = json.loads(r["snapshot_json"]).get("trajectory", [])
            tsha = trajectory_sha256(traj)
        except (ValueError, KeyError, TypeError, AttributeError):
            traj, tsha = [], trajectory_sha256([])
        sid = r["session_id"]
        led = {"episode_id": episode_id(sid, tsha), "session_id": sid, "trajectory_sha256": tsha,
               "status": "discarded", "reason": reason, "terminal_reason": None, "steps": len(traj), "return": None,
               "contained": False, "late_applied": 0, "failed_attempts": 0}
        with transaction(self.conn):
            journal_mc.write_terminal_records(self.conn, {"ledger": led}, self._clock())
        self._count(f"episodes_discarded_{reason}")

    # ---- per batch ----------------------------------------------------------------------------------------
    def _process_one(self, sid: str, committed: str) -> None:
        if self.tracker.learning and known(self.tracker, sid) is None:
            prior = self.conn.execute("SELECT mode FROM adaptive_decisions WHERE session_id=?", (sid,)).fetchall()
            if self.conn.execute("SELECT 1 FROM adaptive_episodes WHERE session_id=?", (sid,)).fetchone():
                self.tracker.ended.add(sid)    # its episode is already recorded (e.g. ended before a restart)
            elif prior:
                self._exclude(sid, "mode_changed" if any(p["mode"] != MODE_LEARN for p in prior)
                              else "crash_unrecoverable")
        super()._process_one(sid, committed)

    def _record(self, sid: str, decision: Optional[dict], update: Optional[dict], committed: str) -> None:
        did = self._ids() if decision is not None else None
        now = self._clock()
        terminal = update is not None and update.get("terminal")
        with transaction(self.conn):
            if update is not None and not terminal:
                journal_mc.insert_step(self.conn, self._step_row(sid, update), now)
            if decision is not None:
                self._insert_decision(sid, did, decision, committed, now)
            self._write_snapshot(sid)
        if update is not None:
            self._count("transitions")
        if decision is not None:
            self._count(f"decisions_{self.mode}")
            if self.tracker.learning:
                self._uuid_of[decision["decision_id"]] = did
            if decision["submit"]:
                self._submit(sid, did, decision, now)
        if terminal:
            self._count("episodes")
            self._terminal(sid, update, now)

    def _write_snapshot(self, sid: str, force: bool = False) -> None:
        if not self.tracker.learning or sid not in self.tracker.sessions:
            return
        snap = json.dumps(self.tracker.snapshot(sid), sort_keys=True)
        if not force and self._written.get(sid) == snap:
            return
        self.conn.execute("INSERT OR REPLACE INTO adaptive_session_state(session_id, snapshot_json, versions_json, "
                          "config_sha256, updated_at) VALUES(?,?,?,?,?)",
                          (sid, snap, self.versions_json, self.config_sha256, self._clock()))
        self._written[sid] = snap

    def _decision_uuid(self, step_id: str) -> str:
        did = self._uuid_of.pop(step_id, None)
        if did is None:
            row = self.conn.execute("SELECT decision_id FROM adaptive_decisions WHERE step_id=? ORDER BY rowid DESC "
                                    "LIMIT 1", (step_id,)).fetchone()
            did = row[0] if row else step_id
        return did

    def _step_row(self, sid: str, u: dict) -> dict:
        return {"decision_id": self._decision_uuid(u["decision_id"]), "session_id": sid,
                "seq": int(u["decision_id"].rsplit("#", 1)[1]), "step_id": u["decision_id"], "state_id": u["state_id"],
                "selected_action": u["selected_action"], "executed_action": u["executed_action"], "result": u["result"],
                "reward": u["reward"], "components_json": _j(u["reward_components"]),
                "reason_codes_json": _j(u["reason_codes"]), "reward_version": u["reward_version"],
                "reward_config_sha256": u["reward_config_sha256"], "next_state_id": u["next_state_id"],
                "terminal": int(bool(u["terminal"])), "window_events": u["window_events"],
                "explored": int(bool(u["explored"])), "forced": int(bool(u["forced"]))}

    def _terminal(self, sid: str, update: dict, now: str) -> None:
        ep = update["episode"]
        last = self._step_row(sid, update)
        self._written.pop(sid, None)
        led = {k: ep[k] for k in ("episode_id", "session_id", "trajectory_sha256", "terminal_reason", "steps", "return",
                                  "contained", "late_applied", "failed_attempts")}
        status, reason = ep["status"], ep["reason"]
        if status == "not_learning" and self.halted is not None:
            status, reason = "discarded", "learning_halted"
        if status == "planned":
            stored = self._stored_steps(sid) + [{"decision_id": last["step_id"], "state_id": last["state_id"],
                                                 "executed_action": last["executed_action"], "reward": last["reward"],
                                                 "terminal": True}]
            if trajectory_sha256(stored) != ep["trajectory_sha256"]:
                status, reason = "discarded", "integrity_mismatch"
            elif self.halted is not None:
                status, reason = "discarded", "learning_halted"
        if status != "planned":
            led.update(status=status, reason=reason, **({"return": None} if status == "discarded" else {}))
            with transaction(self.conn):
                journal_mc.write_terminal_records(self.conn, {"ledger": led, "last_step": last}, now)
            self._count(f"episodes_{status}" + (f"_{reason}" if reason else ""))
            return
        plan = ep["plan"]
        rows = [dict(r) for r in self.conn.execute("SELECT * FROM adaptive_steps WHERE session_id=? ORDER BY seq",
                                                   (sid,))] + [last]
        transitions = []
        for t, (s, r) in enumerate(zip(rows, plan.records)):
            transitions.append({
                "decision_id": s["decision_id"], "session_id": sid,
                "closed_by": rows[t + 1]["decision_id"] if t + 1 < len(rows) else None, "state_id": s["state_id"],
                "selected_action": s["selected_action"], "executed_action": s["executed_action"], "result": s["result"],
                "reward": s["reward"], "components_json": s["components_json"],
                "reason_codes_json": s["reason_codes_json"], "reward_version": s["reward_version"],
                "reward_config_sha256": s["reward_config_sha256"], "next_state_id": s["next_state_id"],
                "terminal": s["terminal"], "terminal_reason": ep["terminal_reason"] if t + 1 == len(rows) else None,
                "target": r["target"], "old_q": r["old_q"], "new_q": r["new_q"], "alpha": r["alpha"],
                "visits": r["visits"], "window_events": s["window_events"], "updates": plan.updates_before + t + 1})
        led.update(status="applied", reason=None)
        payload = {"ledger": led, "last_step": last, "transitions": transitions}
        try:
            seq = journal_mc.prepare(self.conn, self.table, ep["episode_id"], sid, ep["trajectory_sha256"], plan, payload)
            journal_mc.apply_and_save(self.table, ep["episode_id"], seq, journal_mc.deltas_of(plan))
            journal_mc.finish(self.conn, seq)
        except Exception as exc:  # noqa: BLE001 - recovery resolves the PREPARED row at the next start
            self._halt(f"journal_write_failed: {type(exc).__name__}")
            return
        self.tracker.mark_applied(ep["episode_id"])
        self._count("episodes_applied")

    def _result(self, did: str, res) -> None:
        sid = self._inflight.get(did, (res.get("session_id"), None))[0]
        super()._result(did, res)
        if self.tracker.learning and isinstance(sid, str) and sid in self.tracker.sessions:
            with transaction(self.conn):
                self._write_snapshot(sid)

    # ---- halting, submission, table and status ---------------------------------------------------------------
    def _halt(self, reason: str) -> None:
        self.halted = reason
        self.tracker.learn = False
        self._count("learning_halted")
        log.error("adaptive_learning_halted reason=%s", reason)

    def _submit(self, sid: str, did: str, d: dict, now: str) -> None:
        if self.halted is not None:
            self._count("submit_skipped_halted")
            return
        super()._submit(sid, did, d, now)

    def _persist(self) -> None:
        if (self.tracker.learning and self.table.path is not None and self.halted is None
                and self.table.agent.updates - self._ckpt_updates >= self.config.checkpoint_every):
            self.save_checkpoint("scheduled")

    def save_checkpoint(self, reason: str) -> Optional[Path]:
        if self.table.path is None or self.halted is not None:
            return None
        path = journal_mc.checkpoint(self.table, self.table.path.parent)
        a = self.table.agent
        with transaction(self.conn):
            self.conn.execute(
                "INSERT INTO agent_checkpoints(reason, path, file_sha256, payload_sha256, config_sha256, "
                "agent_config_sha256, updates, states, episodes, created_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                (reason, str(path), store_mc.file_sha256(path), self.table.payload_sha256(), self.config_sha256,
                 a.config.sha256(), a.updates, len(a.q), self.counters.get("episodes_applied", 0), self._clock()))
        self._ckpt_updates = a.updates
        return path

    def abandon(self) -> None:
        """Stop the controller worker without writing anything or releasing the writer lock (start-up conflict)."""
        self._closed = True
        if self.worker is not None:
            self.worker.close()

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self.worker is not None:
            self.worker.close()
            self.drain()
        if self.tracker.learning and self.halted is None and self.table.path is not None:
            self.save_checkpoint("shutdown")
        if self._lock is not None:
            self._lock.close()

    def _snapshot(self) -> None:
        super()._snapshot()
        ts = getattr(self, "table", None)
        if ts is None:
            return
        self.status.update(versions=dict(store_mc.VERSIONS), qtable_payload_sha256=ts.payload_sha256(),
                           agent_version="v2", pipeline_version=PIPELINE_MC_VERSION,
                           learning_halted=getattr(self, "halted", None), journal_seq=ts.journal_seq)

    def describe(self) -> dict:
        return {**super().describe(), "pipeline_version": PIPELINE_MC_VERSION, "agent_version": "v2",
                "learning_halted": self.halted}
