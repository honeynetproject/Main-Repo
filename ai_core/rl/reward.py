"""Phase 11: the reward *interface* and controlled test reward sources only (D-108).

The project reward function (engagement, novelty, intent value, risk penalty, ...) belongs to
Phase 12 and is deliberately not implemented here. Phase 11 needs only a way to feed a reward to
the Q-learning update, so that the update, the simulator and persistence can be tested.

Every source here is a *test* source: ``is_project_reward`` is False and its name starts with
``test:``. A Phase 12 implementation must satisfy the same ``RewardSource`` protocol.

Phase 12 (D-111) adds one optional field, ``TransitionContext.evidence`` (default None), which
carries the derived evidence the project reward (``intent_reward.IntentAwareReward``) needs. Test
sources ignore it, so every Phase 11 use is unchanged.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Mapping, Optional, Protocol, Tuple, runtime_checkable


class RewardError(ValueError):
    """A reward source produced, or was asked for, an unusable reward."""


@dataclass(frozen=True)
class TransitionContext:
    """What a reward source may look at for one transition. It carries no session text."""
    episode_id: str
    step: int
    state_id: int
    action_id: int
    next_state_id: Optional[int]
    terminal: bool
    terminal_reason: Optional[str]
    scripted_reward: Optional[float] = None   # set by a scripted scenario step (test value)
    evidence: Optional[object] = None         # Phase 12 (D-111): an intent_reward.RewardEvidence; no session text


@runtime_checkable
class RewardSource(Protocol):
    name: str
    is_project_reward: bool

    def reward(self, ctx: TransitionContext) -> float: ...


def checked_reward(value) -> float:
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        raise RewardError("a reward must be an int or float (not bool)")
    try:
        f = float(value)
    except OverflowError:
        raise RewardError("reward too large") from None
    if not math.isfinite(f):
        raise RewardError("a reward must be finite")
    return f


class ScriptedTestReward:
    """Returns the reward written in the scenario step (``ctx.scripted_reward``). Test values only."""
    name = "test:scripted-step"
    is_project_reward = False

    def reward(self, ctx: TransitionContext) -> float:
        if ctx.scripted_reward is None:
            raise RewardError("this scenario step has no scripted test reward")
        return checked_reward(ctx.scripted_reward)


class TableTestReward:
    """A fixed (state_id, action_id) -> reward table with a default. Test values only."""
    name = "test:state-action-table"
    is_project_reward = False

    def __init__(self, table: Mapping[Tuple[int, int], float], default: float = 0.0):
        self._table = {k: checked_reward(v) for k, v in dict(table).items()}
        self._default = checked_reward(default)

    def reward(self, ctx: TransitionContext) -> float:
        return self._table.get((ctx.state_id, ctx.action_id), self._default)


class ConstantTestReward:
    """The same reward for every transition. Test values only."""
    is_project_reward = False

    def __init__(self, value: float):
        self._value = checked_reward(value)
        self.name = f"test:constant({self._value!r})"

    def reward(self, ctx: TransitionContext) -> float:
        return self._value
