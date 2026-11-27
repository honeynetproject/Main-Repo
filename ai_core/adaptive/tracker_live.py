"""Agent v2 live: the episode tracker with snapshots, restore and exclusion (D-342; Revision 3 §6, §7.3). Standard
library only.

``LiveEpisodeTracker`` is ``EpisodeTracker`` (unchanged, so the live loop learns exactly as the simulator did) plus
what the live loop needs to survive restarts:

* ``snapshot(sid)`` / ``restore(sid, doc)``: a session's complete tracker state as JSON (window key, reward state,
  feature memory, confirmed profile and switch state, submitted decisions, the pending window and the trajectory so
  far). The live loop writes it in the same SQLite transaction as the step's records, so after a crash the session
  continues exactly where its last committed step left it.
* ``exclude(sid, reason, events, decisions)``: a session that cannot be continued exactly (no or invalid snapshot,
  earlier decisions under another mode or version) keeps getting decisions but its trajectory is marked invalid, so it
  is discarded whole at its terminal event and never applied partly.
* At the terminal event of an eligible act-learn trajectory the update is **planned, not applied**: the record carries
  ``status: planned`` and the pure ``EpisodePlan``; the live loop applies it under the update journal (Revision 3
  §7.4) and then calls ``mark_applied``.
"""
from __future__ import annotations

from dataclasses import asdict
from typing import Mapping, Optional, Sequence

from .features import FeatureMemory
from .tracker import _Pending, _Session
from .tracker_mc import EpisodeTracker

SNAPSHOT_VERSION = "cdp-adaptive-session-snapshot-v1"
EXCLUSION_REASONS = ("crash_unrecoverable", "mode_changed", "version_mismatch", "integrity_mismatch")


class SnapshotError(ValueError):
    pass


class LiveEpisodeTracker(EpisodeTracker):
    def snapshot(self, sid: str) -> dict:
        s = self.sessions[sid]
        p = s.pending
        return {"version": SNAPSHOT_VERSION, "start_us": s.start_us,
                "reward_state": None if s.reward_state is None else s.reward_state.to_dict(),
                "last_key": list(s.last_key), "opened": s.opened, "memory": asdict(s.memory), "profile": s.profile,
                "last_change": None if s.last_change is None else list(s.last_change),
                "issued": {k: list(v) for k, v in s.issued.items()},
                "pending": None if p is None else {"decision_id": p.decision_id, "state_id": p.state_id,
                                                   "selected": p.selected, "window_key": list(p.window_key),
                                                   "status": p.status},
                "decisions": s.decisions, "trajectory": [dict(x) for x in s.trajectory],
                "meta": {k: list(v) for k, v in s.meta.items()}, "invalid": s.invalid, "late_applied": s.late_applied}

    def restore(self, sid: str, doc: Mapping) -> None:
        if sid in self.sessions or sid in self.ended:
            raise SnapshotError(f"session {sid} is already known to this tracker")
        try:
            if doc["version"] != SNAPSHOT_VERSION:
                raise SnapshotError("unknown snapshot version")
            rs = doc["reward_state"]
            sess = _Session(doc["start_us"], None if rs is None else self.reward.SessionRewardState.from_dict(rs))
            sess.last_key = tuple(doc["last_key"])
            sess.opened = bool(doc["opened"])
            sess.memory = FeatureMemory(**doc["memory"])
            sess.profile = doc["profile"]
            sess.last_change = None if doc["last_change"] is None else tuple(doc["last_change"])
            sess.issued = {k: tuple(v) for k, v in doc["issued"].items()}
            p = doc["pending"]
            sess.pending = None if p is None else _Pending(p["decision_id"], p["state_id"], p["selected"],
                                                          tuple(p["window_key"]), p["status"])
            sess.decisions = int(doc["decisions"])
            sess.trajectory = [dict(x) for x in doc["trajectory"]]
            sess.meta = {k: tuple(v) for k, v in doc["meta"].items()}
            sess.invalid, sess.late_applied = doc["invalid"], int(doc["late_applied"])
        except SnapshotError:
            raise
        except (KeyError, TypeError, ValueError) as e:
            raise SnapshotError(f"malformed snapshot: {type(e).__name__}") from None
        self.sessions[sid] = sess

    def exclude(self, sid: str, reason: str, events: Sequence[Mapping], decisions: int) -> None:
        """Continue ``sid`` from now on without ever learning from it (its trajectory is discarded at the end)."""
        if reason not in EXCLUSION_REASONS:
            raise SnapshotError(f"reason must be one of {EXCLUSION_REASONS}")
        self.sessions.pop(sid, None)
        sess = self._session(sid, events)
        if self.learning:
            sess.reward_state = self.reward.SessionRewardState.new(sess.start_us, history=events)
        sess.opened, sess.decisions, sess.invalid = True, int(decisions), reason   # every stored row counts as new


    def mark_applied(self, episode_id: str) -> None:
        self.applied.add(episode_id)

    def _finish(self, sid: str, sess, reason: str) -> dict:
        learn, self.learn = self.learn, False
        try:
            ledger = super()._finish(sid, sess, reason)
        finally:
            self.learn = learn
        if not learn or ledger["status"] != "not_learning":
            return ledger
        plan = self.agent.plan_episode([(s["state_id"], s["executed_action"], s["reward"]) for s in sess.trajectory])
        return {**ledger, "status": "planned", "reason": None, "plan": plan,
                "trajectory": [dict(s) for s in sess.trajectory]}


def known(tracker: LiveEpisodeTracker, sid: str) -> Optional[str]:
    """``"open"``, ``"ended"`` or None (never seen by this process)."""
    return "open" if sid in tracker.sessions else "ended" if sid in tracker.ended else None
