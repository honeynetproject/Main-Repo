"""Agent v2: the episode tracker (D-330, D-334; pre-registration §3 E3, Revision 3 §6). Standard library only.

``EpisodeTracker`` is v1's ``TransitionTracker`` (decision points, observation, P(s), windows, executed-action
resolution, reward per window, modes) with one change: closing a window never updates the table. In act-learn each
closed window becomes a step of the session's trajectory. At the terminal event (``session_closed``,
``inferred_timeout`` or ``contained``) the whole trajectory is checked and, if eligible, applied once through the
agent's ``plan_episode`` and ``apply``. An ineligible trajectory is discarded whole, never partly.

Attribution: the credited cell is (state, executed action). A rejected, failed or expired request is an executed
No-op whose failure penalty is inside the window reward. A controller result that arrives after its window closed
does not rewrite that step; it is counted as ``late_applied`` (the session's confirmed profile still moves).

Records: each window record returned by ``step``/``end`` has the v1 keys except the update fields, plus
``deferred``, ``explored`` and ``forced``. The terminal record adds ``episode``: the ledger entry (status
``applied``, ``discarded`` with a reason, or ``not_learning``) and, when applied, one update record per step.

Eligibility checked here: one terminal event (E2), decisions 0..n-1 in order with only the last step terminal (E3),
every step with a finite reward of the running version and a single reward configuration (E4), and not applied
before in this process (E6). E1 holds by construction (a tracker's mode never changes); E5 and E7 belong to
persistence (Stage 1c).
"""
from __future__ import annotations

import hashlib
import math
from typing import Mapping, Optional, Sequence

from .actions import REGISTRY_VERSION
from .agent import REWARD_VERSION, canonical_json
from .agent_mc import AGENT_VERSION
from .state import STATE_VERSION
from .tracker import FAILED_STATUSES, Step, TrackerError, TransitionTracker, row_key

VERSIONS = {"state": STATE_VERSION, "actions": REGISTRY_VERSION, "reward": REWARD_VERSION, "agent": AGENT_VERSION}
LEDGER_STATUSES = ("applied", "discarded", "not_learning")
DISCARD_REASONS = ("reward_unavailable", "version_mismatch", "sequence_broken", "duplicate")


def _seq(decision_id: str) -> int:
    return int(decision_id.rsplit("#", 1)[1])


def trajectory_sha256(steps: Sequence[Mapping]) -> str:
    """Over the ordered (seq, decision ID, state, executed action, reward as repr, terminal) tuples (Revision 3 §7.5);
    ``repr`` of a float round-trips exactly."""
    rows = [[_seq(s["decision_id"]), s["decision_id"], s["state_id"], s["executed_action"], repr(s["reward"]),
             s["terminal"]] for s in steps]
    return hashlib.sha256(canonical_json(rows)).hexdigest()


def episode_id(session_id: str, traj_sha256: str) -> str:
    return hashlib.sha256(canonical_json([session_id, traj_sha256, VERSIONS])).hexdigest()


class EpisodeTracker(TransitionTracker):
    def __init__(self, agent, *, mode: str, reward=None, reward_config=None, learn: bool = True):
        """``learn=False`` keeps act-learn's rewards and ledger without touching the table (simulator baselines)."""
        super().__init__(agent, mode=mode, reward=reward, reward_config=reward_config)
        self.learn = bool(learn) and self.learning
        if self.learn and not (callable(getattr(agent, "plan_episode", None)) and callable(getattr(agent, "apply", None))):
            raise TrackerError("learning needs an agent with plan_episode and apply (agent v2)")
        # shortcut: applied episode IDs are kept for the process lifetime, like ``ended``; persistence (Stage 1c)
        # carries them across restarts.
        self.applied: set = set()

    def _session(self, sid, events):
        sess = super()._session(sid, events)
        if not hasattr(sess, "trajectory"):
            sess.trajectory, sess.meta, sess.invalid, sess.late_applied = [], {}, None, 0
        return sess

    def step(self, sid: str, events: Sequence[Mapping], *, health: Optional[Mapping],
             classification: Optional[Mapping] = None, contained: bool = False) -> Step:
        st = super().step(sid, events, health=health, classification=classification, contained=contained)
        d = st.decision
        if d is not None and self.learning:
            self.sessions[sid].meta[d["decision_id"]] = (d["explored"], d["permitted"] == [0])
        return st

    def record_result(self, sid: str, decision_id: str, status: str) -> None:
        sess = self.sessions.get(sid)
        late = (status == "applied" and sess is not None and decision_id in sess.issued
                and any(s["decision_id"] == decision_id for s in getattr(sess, "trajectory", ())))
        super().record_result(sid, decision_id, status)
        if late:
            sess.late_applied += 1

    def end(self, sid: str, events: Sequence[Mapping], reason: str) -> Optional[dict]:
        sess = self.sessions.get(sid)
        rec = super().end(sid, events, reason)
        if rec is None or sess is None:
            return rec
        return {**rec, "episode": self._finish(sid, sess, reason)}

    def _close(self, sess, events, end_key, next_state, next_permitted, *, terminal: bool) -> dict:
        p, sess.pending = sess.pending, None
        status = "noop" if p.selected == 0 else (p.status or "expired")
        executed = p.selected if status == "applied" else 0
        explored, forced = sess.meta.pop(p.decision_id, (False, False))
        outcome = self.reward.WindowOutcome(profile_changed=status == "applied", action_failed=status in FAILED_STATUSES)
        window = [e for e in events if p.window_key < row_key(e) <= end_key]
        rec = {"decision_id": p.decision_id, "state_id": p.state_id, "selected_action": p.selected,
               "executed_action": executed, "result": status, "next_state_id": next_state, "terminal": terminal,
               "window_events": len(window), "explored": explored, "forced": forced, "deferred": True}
        args = (window, outcome, sess.reward_state) + (() if self.reward_config is None else (self.reward_config,))
        try:
            breakdown, sess.reward_state = self.reward.compute_window_reward(*args)
            total = breakdown.total
            if isinstance(total, bool) or not isinstance(total, (int, float)) or not math.isfinite(total):
                raise ValueError("non-finite reward")
        except Exception as e:  # the whole trajectory is discarded (Revision 3 §6); no command text is kept
            sess.invalid = sess.invalid or "reward_unavailable"
            rec.update(reward=None, reward_components={}, reason_codes=[], reward_version=None,
                       reward_config_sha256=None, error=type(e).__name__)
        else:
            if breakdown.version != REWARD_VERSION:
                sess.invalid = sess.invalid or "version_mismatch"
            rec.update(reward=float(total), reward_components=dict(breakdown.components),
                       reason_codes=list(breakdown.reason_codes), reward_version=breakdown.version,
                       reward_config_sha256=breakdown.config_sha256)
        sess.trajectory.append(dict(rec))
        return rec

    def _finish(self, sid: str, sess, reason: str) -> dict:
        steps = sess.trajectory
        tsha = trajectory_sha256(steps)
        eid = episode_id(sid, tsha)
        ledger = {"episode_id": eid, "session_id": sid, "trajectory_sha256": tsha, "terminal_reason": reason,
                  "steps": len(steps), "contained": reason == "contained", "late_applied": sess.late_applied,
                  "failed_attempts": sum(1 for s in steps if s["result"] in FAILED_STATUSES), "return": None}
        why = sess.invalid
        if why is None and ([_seq(s["decision_id"]) for s in steps] != list(range(len(steps)))
                            or [s["terminal"] for s in steps] != [False] * (len(steps) - 1) + [True]):
            why = "sequence_broken"
        if why is None and len({(s["reward_version"], s["reward_config_sha256"]) for s in steps}) != 1:
            why = "version_mismatch"
        if why is None and eid in self.applied:
            why = "duplicate"
        if why is not None:
            return {**ledger, "status": "discarded", "reason": why}
        ledger["return"] = math.fsum(s["reward"] for s in steps)
        if not self.learn:
            return {**ledger, "status": "not_learning", "reason": None}
        plan = self.agent.plan_episode([(s["state_id"], s["executed_action"], s["reward"]) for s in steps])
        self.agent.apply(plan)
        self.applied.add(eid)
        updates = [{"decision_id": s["decision_id"], "selected_action": s["selected_action"], "result": s["result"],
                    **r} for s, r in zip(steps, plan.records)]
        return {**ledger, "status": "applied", "reason": None, "updates": updates, "updates_after": self.agent.updates}
