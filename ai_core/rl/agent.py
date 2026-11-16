"""Phase 11: tabular Q-learning with epsilon-greedy selection (D-026 to D-028, D-102, D-110).

* Q-table: 144 states x 9 actions, initialised to 0.0, plus a visit count per (state, action).
* All nine actions are available in every state (D-110): there is no action masking.
* Selection: with probability epsilon explore (uniform over the nine actions), otherwise exploit
  (the highest Q-value; ties broken uniformly at random). All randomness comes from the agent's
  own ``random.Random(seed)``; the global generator is never used.
  Random draws per call, in order: one ``random()`` for the explore test, then one ``randrange``
  when exploring or when several actions tie for the maximum.
* Update: Q(s,a) <- Q(s,a) + alpha * (target - Q(s,a)), where target = r for a terminal
  transition and r + gamma * max over all nine a' of Q(s',a') otherwise.

The agent selects and learns only. It never contacts the Controller, Cowrie, the network or the
host; the pipeline turns a selection into a request (D-106). It accepts rewards through its
``update`` argument and does not compute them: the project reward function is Phase 12.
Not thread-safe: one owner per agent (the single AI Core writer, D-042).
"""
from __future__ import annotations

import math
import random
from dataclasses import dataclass
from typing import List, Optional, Sequence, Tuple

from ai_core.observations.encoder import N_STATES, validate_state_id

from .actions import N_ACTIONS, REGISTRY, ActionRegistry

DEFAULT_ALPHA = 0.1
DEFAULT_GAMMA = 0.9
DEFAULT_EPSILON = 0.1

MODE_EXPLORE = "explore"
MODE_EXPLOIT = "exploit"


class QLearningValueError(ValueError):
    """An invalid state, action, reward, parameter or numerical result. The table is never changed."""


def _is_real(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def finite_float(value, what: str) -> float:
    if not _is_real(value):
        raise QLearningValueError(f"{what} must be an int or float (not bool)")
    try:
        f = float(value)
    except OverflowError:
        raise QLearningValueError(f"{what} is too large") from None
    if not math.isfinite(f):
        raise QLearningValueError(f"{what} must be finite")
    return f


@dataclass(frozen=True)
class LearningParams:
    alpha: float = DEFAULT_ALPHA       # 0 < alpha <= 1
    gamma: float = DEFAULT_GAMMA       # 0 <= gamma <= 1
    epsilon: float = DEFAULT_EPSILON   # 0 <= epsilon <= 1 (constant; 0 for a frozen evaluation)

    def __post_init__(self):
        a, g, e = (finite_float(self.alpha, "alpha"), finite_float(self.gamma, "gamma"),
                   finite_float(self.epsilon, "epsilon"))
        if not 0.0 < a <= 1.0:
            raise QLearningValueError("alpha must be in (0, 1]")
        if not 0.0 <= g <= 1.0:
            raise QLearningValueError("gamma must be in [0, 1]")
        if not 0.0 <= e <= 1.0:
            raise QLearningValueError("epsilon must be in [0, 1]")
        object.__setattr__(self, "alpha", a)
        object.__setattr__(self, "gamma", g)
        object.__setattr__(self, "epsilon", e)

    def to_dict(self) -> dict:
        return {"alpha": self.alpha, "gamma": self.gamma, "epsilon": self.epsilon}


class QTable:
    """144 x 9 values and visit counts. Values are always finite floats; counts are ints >= 0."""

    def __init__(self, values: Optional[Sequence[Sequence[float]]] = None,
                 visits: Optional[Sequence[Sequence[int]]] = None):
        if values is None:
            values = [[0.0] * N_ACTIONS for _ in range(N_STATES)]
        if visits is None:
            visits = [[0] * N_ACTIONS for _ in range(N_STATES)]
        self._values = self._checked(values, "value")
        self._visits = self._checked(visits, "visit")

    @staticmethod
    def _checked(rows, what) -> List[List]:
        if not isinstance(rows, (list, tuple)) or len(rows) != N_STATES:
            raise QLearningValueError(f"{what} table must have {N_STATES} rows")
        out = []
        for row in rows:
            if not isinstance(row, (list, tuple)) or len(row) != N_ACTIONS:
                raise QLearningValueError(f"each {what} row must have {N_ACTIONS} entries")
            if what == "value":
                out.append([finite_float(v, "Q-value") for v in row])
            else:
                if not all(isinstance(v, int) and not isinstance(v, bool) and v >= 0 for v in row):
                    raise QLearningValueError("visit counts must be ints >= 0")
                out.append(list(row))
        return out

    def value(self, state_id: int, action_id: int) -> float:
        return self._values[state_id][action_id]

    def row(self, state_id: int) -> Tuple[float, ...]:
        return tuple(self._values[state_id])

    def max_value(self, state_id: int) -> float:
        return max(self._values[state_id])

    def visits(self, state_id: int, action_id: int) -> int:
        return self._visits[state_id][action_id]

    def values_copy(self) -> List[List[float]]:
        return [list(r) for r in self._values]

    def visits_copy(self) -> List[List[int]]:
        return [list(r) for r in self._visits]

    def _set(self, state_id: int, action_id: int, value: float) -> None:
        self._values[state_id][action_id] = value
        self._visits[state_id][action_id] += 1

    def __eq__(self, other) -> bool:
        return isinstance(other, QTable) and self._values == other._values and self._visits == other._visits


@dataclass(frozen=True)
class Selection:
    state_id: int
    action_id: int
    mode: str                         # "explore" | "exploit"
    q_values: Tuple[float, ...]       # the state's row when the choice was made
    tied_actions: Tuple[int, ...]     # actions sharing the maximum (exploit only)


@dataclass(frozen=True)
class UpdateResult:
    state_id: int
    action_id: int
    reward: float
    next_state_id: Optional[int]
    terminal: bool
    previous_q: float
    target: float
    updated_q: float


class QLearningAgent:
    def __init__(self, params: LearningParams = LearningParams(), *, seed: Optional[int] = None,
                 table: Optional[QTable] = None, registry: ActionRegistry = REGISTRY):
        if not isinstance(params, LearningParams):
            raise QLearningValueError("params must be a LearningParams")
        if seed is not None and (not isinstance(seed, int) or isinstance(seed, bool)):
            raise QLearningValueError("seed must be an int or None")
        if len(registry) != N_ACTIONS:
            raise QLearningValueError("the registry must hold exactly nine actions")
        self.params = params
        self.seed = seed
        self.table = table if table is not None else QTable()
        self.registry = registry
        self._rng = random.Random(seed)

    def _action(self, action_id) -> int:
        if not (isinstance(action_id, int) and not isinstance(action_id, bool) and 0 <= action_id < N_ACTIONS):
            raise QLearningValueError(f"action_id must be an int in 0..{N_ACTIONS - 1}")
        return action_id

    def _state(self, state_id) -> int:
        try:
            return validate_state_id(state_id)
        except ValueError as e:
            raise QLearningValueError(str(e)) from None

    def select_action(self, state_id: int) -> Selection:
        s = self._state(state_id)
        row = self.table.row(s)
        if self._rng.random() < self.params.epsilon:
            return Selection(s, self._rng.randrange(N_ACTIONS), MODE_EXPLORE, row, ())
        best = max(row)
        ties = tuple(a for a in range(N_ACTIONS) if row[a] == best)
        action = ties[0] if len(ties) == 1 else ties[self._rng.randrange(len(ties))]
        return Selection(s, action, MODE_EXPLOIT, row, ties)

    def greedy_action(self, state_id: int) -> int:
        """The lowest-ID best action, without randomness (for reporting a learned policy)."""
        row = self.table.row(self._state(state_id))
        return row.index(max(row))

    def update(self, state_id: int, action_id: int, reward, next_state_id: Optional[int], terminal: bool) -> UpdateResult:
        s, a = self._state(state_id), self._action(action_id)
        r = finite_float(reward, "reward")
        if not isinstance(terminal, bool):
            raise QLearningValueError("terminal must be a bool")
        if terminal:
            s_next = None if next_state_id is None else self._state(next_state_id)
            target = r
        else:
            if next_state_id is None:
                raise QLearningValueError("a non-terminal transition needs next_state_id")
            s_next = self._state(next_state_id)
            target = r + self.params.gamma * self.table.max_value(s_next)
        previous = self.table.value(s, a)
        updated = previous + self.params.alpha * (target - previous)
        if not (math.isfinite(target) and math.isfinite(updated)):
            raise QLearningValueError("the update produced a non-finite value; the table was not changed")
        self.table._set(s, a, updated)
        return UpdateResult(s, a, r, s_next, terminal, previous, target, updated)
