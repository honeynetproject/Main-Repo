"""Phase 11 v2 test doubles: the Phase 12 v2 reward interface (until ``ai_core/adaptive/reward.py`` is merged), a
scripted controller, a controller health payload, and a replay of a Cowrie JSONL through Phase 7 ingestion with
one committed batch per line. The reward double is NOT ``cdp-adaptive-reward-v2``; it only has its shape."""
from __future__ import annotations

import types
from dataclasses import dataclass, field

from ai_core.normalizer.follower import LogFollower
from ai_core.persistence import connect, init_schema

ALL = list(range(9))
HEALTH = {"mask": {"SAFE": ALL, "RISKY": ALL}, "mask_when_risk_unknown": ALL,
          "switch_limit": {"min_commands_between_changes": 2, "min_seconds_between_changes": 5}}
HEALTH_NO_LIMIT = {**HEALTH, "switch_limit": None}


@dataclass(frozen=True)
class WindowOutcome:
    profile_changed: bool
    action_failed: bool


@dataclass(frozen=True)
class SessionRewardState:
    session_start_us: object
    windows: int = 0

    @classmethod
    def new(cls, session_start_us, history=()):
        return cls(session_start_us)

    def to_dict(self):
        return {"session_start_us": self.session_start_us, "windows": self.windows}

    @classmethod
    def from_dict(cls, d):
        return cls(**d)


@dataclass(frozen=True)
class RewardBreakdown:
    total: float
    components: dict = field(default_factory=dict)
    reason_codes: tuple = ()
    version: str = "cdp-adaptive-reward-v2"
    config_sha256: str = "0" * 64


CALLS = []


def compute_window_reward(events, outcome, state, config=None):
    """+1 per command in the window, -0.25 for a profile change, -1 for a failed request."""
    CALLS.append((len(events), outcome))
    cmds = sum(1 for e in events if e.get("source_event_type") == "cowrie.command.input")
    comp = {"commands": float(cmds), "switch_cost": -0.25 if outcome.profile_changed else 0.0,
            "action_failure": -1.0 if outcome.action_failed else 0.0}
    return RewardBreakdown(sum(comp.values()), comp, ("DOUBLE",)), SessionRewardState(state.session_start_us,
                                                                                      state.windows + 1)


REWARD = types.SimpleNamespace(compute_window_reward=compute_window_reward, WindowOutcome=WindowOutcome,
                               SessionRewardState=SessionRewardState)


class ScriptedController:
    """Final result per submission: ``outcomes`` maps action ID -> status (default ``applied``)."""

    def __init__(self, outcomes=None):
        self.outcomes, self.submitted = dict(outcomes or {}), []

    def submit(self, decision):
        self.submitted.append((decision["decision_id"], decision["selected_action"]))
        return self.outcomes.get(decision["selected_action"], "applied")


def session_events(conn, sid):
    return [dict(r) for r in conn.execute(
        "SELECT * FROM events WHERE session_id=? ORDER BY timestamp_us, file_seq, byte_offset_start", (sid,))]


def replay(log_path, db_path, tracker, *, controller=None, health=HEALTH):
    """Ingest ``log_path`` one line per batch; step the tracker for every touched session. Returns (decisions,
    updates) in order."""
    conn = connect(db_path)
    init_schema(conn)
    decisions, updates = [], []

    errors = []

    def on_commit(session_ids):
        try:
            _steps(session_ids)
        except Exception as e:   # the follower swallows on_commit errors; surface them to the test
            errors.append(e)
            raise

    def _steps(session_ids):
        for sid in session_ids:
            step = tracker.step(sid, session_events(conn, sid), health=health)
            if step.update:
                updates.append(step.update)
            if step.decision:
                decisions.append(step.decision)
                if step.decision["submit"] and controller is not None:
                    tracker.record_result(sid, step.decision["decision_id"], controller.submit(step.decision))

    LogFollower(conn, log_path, batch_lines=1, on_commit=on_commit).replay()
    conn.close()
    if errors:
        raise errors[0]
    return decisions, updates
