"""Phase 11 v2: the per-session transition tracker (RL_ADAPTIVE_AGENT §1, §4; D-216, D-222, D-253). Standard library only.

``step(session_id, events, ...)`` is called once per committed batch for every session the batch touched, with all
of the session's stored ``events`` rows so far (ordered). It detects the decision point, derives the observation,
computes P(s), closes the session's pending transition (reward over the window, then the Q update), selects the
next action and opens the next pending transition. ``record_result`` feeds the controller's final result back;
``end`` closes the episode at an inferred timeout (``step`` itself ends it at ``cowrie.session.closed`` or when the
caller reports the session as contained).

Executed action: an applied request is the selected action. A rejected, failed or expired request is an executed
No-op with ``action_failed``; a request still without a result when its transition closes counts as expired.
Windows are delimited by row order ``(timestamp_us, file_seq, byte_offset_start)``: a transition's window holds
the rows after its decision's last row, up to the closing step's last row. Modes: ``shadow`` (greedy, nothing
submitted, no learning), ``act-frozen`` (greedy, submitted, no learning) and ``act-learn`` (ε-greedy, submitted,
learning). Only act-learn keeps pending transitions and updates the table.

The reward (Phase 12 v2, ``ai_core/adaptive/reward.py``) is injected as a module-like object with
``compute_window_reward``, ``WindowOutcome`` and ``SessionRewardState``; in act-learn that module is imported by
default. At the opening decision the reward state is created with the session's rows so far as its history (D-267).
Shadow and act-frozen never compute a reward.
"""
from __future__ import annotations

import importlib
from dataclasses import dataclass, field
from typing import Dict, Mapping, Optional, Sequence

from .actions import ACTION_TO_PROFILE
from .agent import REWARD_VERSION, AdaptiveAgent
from .decision_points import decision_kind, permitted_set, switch_allowed
from .features import EV_CLOSED, FeatureMemory, derive
from .state import encode

MODES = ("shadow", "act-frozen", "act-learn")
RESULT_STATUSES = ("applied", "rejected", "failed", "expired")
FAILED_STATUSES = ("rejected", "failed", "expired")
TERMINAL_REASONS = ("session_closed", "inferred_timeout", "contained")


class TrackerError(ValueError):
    pass


def row_key(e: Mapping) -> tuple:
    ts = e.get("timestamp_us")
    return (ts if isinstance(ts, int) else -1, e.get("file_seq", 0), e.get("byte_offset_start", 0))


@dataclass
class _Pending:
    decision_id: str
    state_id: int
    selected: int
    window_key: tuple
    status: Optional[str] = None          # None until the controller's final result (No-op is never submitted)


@dataclass
class _Session:
    start_us: Optional[int]
    reward_state: object
    last_key: tuple = (-2, 0, 0)
    opened: bool = False
    memory: FeatureMemory = field(default_factory=FeatureMemory)
    profile: Optional[str] = None          # controller-confirmed active profile
    last_change: Optional[tuple] = None    # (commands, time_us) of the decision whose change was applied
    issued: Dict[str, tuple] = field(default_factory=dict)   # submitted decision -> (profile, commands, time_us)
    pending: Optional[_Pending] = None
    decisions: int = 0


@dataclass(frozen=True)
class Step:
    decision: Optional[dict] = None       # the decision record, or None when this batch is no decision point
    update: Optional[dict] = None         # the transition closed (and learned from) in this step, if any
    terminal: Optional[str] = None        # the reason when this step ended the episode


class TransitionTracker:
    def __init__(self, agent: AdaptiveAgent, *, mode: str, reward=None, reward_config=None):
        if mode not in MODES:
            raise TrackerError(f"mode must be one of {MODES}")
        self.agent, self.mode, self.reward_config = agent, mode, reward_config
        if reward is None and mode == "act-learn":
            reward = importlib.import_module("ai_core.adaptive.reward")
        self.reward = reward                 # only act-learn computes rewards
        self.sessions: Dict[str, _Session] = {}
        # shortcut: ended IDs are kept for the process lifetime (a few bytes each); bound it if ai-core ever runs for
        # millions of sessions. An ended episode (closed, timed out, contained) never gets another decision (D-187).
        self.ended: set = set()

    @property
    def learning(self) -> bool:
        return self.mode == "act-learn"

    def _session(self, sid: str, events: Sequence[Mapping]) -> _Session:
        if sid not in self.sessions:
            start = next((e["timestamp_us"] for e in events if isinstance(e.get("timestamp_us"), int)), None)
            self.sessions[sid] = _Session(start, self.reward.SessionRewardState.new(start) if self.learning else None)
        return self.sessions[sid]

    def step(self, sid: str, events: Sequence[Mapping], *, health: Optional[Mapping],
             classification: Optional[Mapping] = None, contained: bool = False) -> Step:
        if sid in self.ended:
            return Step()
        if contained or any(e.get("source_event_type") == EV_CLOSED for e in events):
            reason = "contained" if contained else "session_closed"
            return Step(update=self.end(sid, events, reason), terminal=reason)
        sess = self._session(sid, events)
        new = [e for e in events if row_key(e) > sess.last_key]
        kind = decision_kind(events, new, opened=sess.opened)
        end_key = max([sess.last_key, *map(row_key, new)])
        if kind is None:
            sess.last_key = end_key
            return Step()
        if kind == "opening" and self.learning:   # D-267: the reward state knows the rows before the first window
            sess.reward_state = self.reward.SessionRewardState.new(sess.start_us, history=events)
        values, derivation, memory = derive(events, confirmed_profile=sess.profile, classification=classification,
                                            memory=sess.memory, opening=kind == "opening")
        state_id = encode(values)
        time_now = end_key[0] if end_key[0] >= 0 else None
        switch_ok = switch_allowed(health.get("switch_limit") if isinstance(health, Mapping) else None,
                                   last_change=sess.last_change, commands_now=memory.commands, time_now_us=time_now)
        permitted = permitted_set(health, values["risk"], active_profile=sess.profile, switch_ok=switch_ok)
        update = self._close(sess, events, end_key, state_id, permitted, terminal=False) if sess.pending else None
        sel = self.agent.select(state_id, permitted, explore=self.learning)
        decision_id = f"{sid}#{sess.decisions}"
        submit = self.mode != "shadow" and sel["action"] != 0
        if submit:
            sess.issued[decision_id] = (ACTION_TO_PROFILE[sel["action"]], memory.commands, time_now)
        if self.learning:
            sess.pending = _Pending(decision_id, state_id, sel["action"], end_key)
        sess.decisions += 1
        sess.opened, sess.memory, sess.last_key = True, memory, end_key
        decision = {"decision_id": decision_id, "session_id": sid, "kind": kind, "mode": self.mode,
                    "state_id": state_id, "features": values, "derivation": derivation,
                    "permitted": sorted(permitted), "switch_allowed": switch_ok, "selected_action": sel["action"],
                    "explored": sel["explored"], "epsilon": sel["epsilon"], "submit": submit,
                    "target_profile": ACTION_TO_PROFILE.get(sel["action"]) if submit else None}
        return Step(decision=decision, update=update)

    def record_result(self, sid: str, decision_id: str, status: str) -> None:
        """The controller's final result for a submitted decision. ``applied`` moves the confirmed profile even when
        the decision's transition has already closed (as expired), because the session's real profile changed."""
        if status not in RESULT_STATUSES:
            raise TrackerError(f"status must be one of {RESULT_STATUSES}")
        sess = self.sessions.get(sid)
        if sess is None or decision_id not in sess.issued:
            return                         # unknown, never submitted, or the episode already ended
        profile, commands, time_us = sess.issued.pop(decision_id)
        if status == "applied":
            sess.profile, sess.last_change = profile, (commands, time_us)
        if sess.pending is not None and sess.pending.decision_id == decision_id:
            sess.pending.status = status

    def end(self, sid: str, events: Sequence[Mapping], reason: str) -> Optional[dict]:
        if reason not in TERMINAL_REASONS:
            raise TrackerError(f"reason must be one of {TERMINAL_REASONS}")
        sess = self.sessions.pop(sid, None)
        self.ended.add(sid)
        if sess is None or sess.pending is None:
            return None
        end_key = max([sess.last_key, *map(row_key, events)])
        return {**self._close(sess, events, end_key, None, None, terminal=True), "terminal_reason": reason}

    def _close(self, sess: _Session, events, end_key, next_state, next_permitted, *, terminal: bool) -> dict:
        p, sess.pending = sess.pending, None
        status = "noop" if p.selected == 0 else (p.status or "expired")
        executed = p.selected if status == "applied" else 0
        outcome = self.reward.WindowOutcome(profile_changed=status == "applied", action_failed=status in FAILED_STATUSES)
        window = [e for e in events if p.window_key < row_key(e) <= end_key]
        args = (window, outcome, sess.reward_state) + (() if self.reward_config is None else (self.reward_config,))
        breakdown, sess.reward_state = self.reward.compute_window_reward(*args)
        if breakdown.version != REWARD_VERSION:
            raise TrackerError(f"reward version {breakdown.version!r} is not {REWARD_VERSION!r}")
        rec = self.agent.update(p.state_id, executed, breakdown.total, next_state, next_permitted, terminal)
        return {**rec, "decision_id": p.decision_id, "selected_action": p.selected, "result": status,
                "reward_components": dict(breakdown.components), "reason_codes": list(breakdown.reason_codes),
                "reward_version": breakdown.version, "reward_config_sha256": breakdown.config_sha256,
                "window_events": len(window)}
