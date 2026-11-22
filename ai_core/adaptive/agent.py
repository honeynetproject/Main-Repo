"""Phase 11 v2: the online masked tabular Q-learner ``cdp-adaptive-agent-v1`` (D-216; RL_ADAPTIVE_AGENT §3-§4, D-253).
Standard library only.

* Sparse table: state -> nine Q-values plus nine visit counts; an unseen state reads as all zeros.
* Selection over P(s) only: with ``explore`` (act-learn), ε-greedy; otherwise greedy. Ties are broken uniformly at
  random with the agent's own RNG, seeded from ``(config.seed, updates)`` so a reloaded table does not replay the
  same draws.
* ε = max(floor, start · decay^updates). α = 1/(1+N(s,a))^power (visit count) or a constant.
* ``update`` takes the EXECUTED action: target r + γ·max over a′ ∈ P(s′) of Q(s′, a′), or r when terminal.
"""
from __future__ import annotations

import hashlib
import json
import math
import random
from dataclasses import asdict, dataclass
from typing import Dict, Iterable, List, Optional

from .actions import N_ACTIONS
from .state import validate_state_id

AGENT_VERSION = "cdp-adaptive-agent-v1"
REWARD_VERSION = "cdp-adaptive-reward-v2"     # the version the reward module must report (D-223; v2: D-319)
ALPHA_MODES = ("visit", "constant")


class AgentError(ValueError):
    pass


def canonical_json(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


@dataclass(frozen=True)
class AgentConfig:
    """Provisional values (D-216, D-253); a run freezes them and is identified by ``sha256()``."""
    gamma: float = 0.9
    alpha_mode: str = "visit"
    alpha: float = 0.1                # constant mode
    alpha_power: float = 0.8          # visit mode
    epsilon_start: float = 0.2        # live act-learn start (simulator pre-training uses 1.0)
    epsilon_floor: float = 0.05
    epsilon_decay: float = 0.999      # per update
    seed: int = 0

    def __post_init__(self):
        if self.alpha_mode not in ALPHA_MODES:
            raise AgentError(f"alpha_mode must be one of {ALPHA_MODES}")
        for name, lo, hi in (("gamma", 0, 1), ("alpha", 0, 1), ("alpha_power", 0.5, 1), ("epsilon_start", 0, 1),
                             ("epsilon_floor", 0, 1), ("epsilon_decay", 0, 1)):
            v = getattr(self, name)
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not lo <= v <= hi:
                raise AgentError(f"{name} must be a number in [{lo}, {hi}]")
        if self.alpha == 0 or self.epsilon_floor > self.epsilon_start:
            raise AgentError("alpha must be > 0 and epsilon_floor <= epsilon_start")
        if not isinstance(self.seed, int) or isinstance(self.seed, bool):
            raise AgentError("seed must be an int")

    def to_dict(self) -> dict:
        return asdict(self)

    def sha256(self) -> str:
        return hashlib.sha256(canonical_json(self.to_dict())).hexdigest()


def check_permitted(permitted: Iterable[int]) -> List[int]:
    p = sorted(set(permitted))
    if 0 not in p or not all(isinstance(a, int) and not isinstance(a, bool) and 0 <= a < N_ACTIONS for a in p):
        raise AgentError("P(s) must contain No-op (0) and only action IDs 0..8")
    return p


def _finite(v, what) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        raise AgentError(f"{what} must be a finite number")
    return float(v)


class AdaptiveAgent:
    def __init__(self, config: AgentConfig = AgentConfig(), q: Optional[Dict[int, List[float]]] = None,
                 n: Optional[Dict[int, List[int]]] = None, updates: int = 0):
        self.config = config
        self.q: Dict[int, List[float]] = {s: list(v) for s, v in (q or {}).items()}
        self.n: Dict[int, List[int]] = {s: list(v) for s, v in (n or {}).items()}
        if set(self.q) != set(self.n):
            raise AgentError("Q-values and visit counts must cover the same states")
        self.updates = updates
        self.rng = random.Random(f"{config.seed}:{updates}")

    def values(self, state_id: int) -> List[float]:
        return list(self.q.get(validate_state_id(state_id), [0.0] * N_ACTIONS))

    def epsilon(self) -> float:
        c = self.config
        return max(c.epsilon_floor, c.epsilon_start * c.epsilon_decay ** self.updates)

    def select(self, state_id: int, permitted: Iterable[int], *, explore: bool) -> dict:
        p = check_permitted(permitted)
        q = self.values(state_id)
        eps = self.epsilon() if explore else 0.0
        if explore and self.rng.random() < eps:
            return {"action": self.rng.choice(p), "explored": True, "epsilon": eps}
        best = max(q[a] for a in p)
        ties = [a for a in p if q[a] == best]
        return {"action": ties[0] if len(ties) == 1 else self.rng.choice(ties), "explored": False, "epsilon": eps}

    def update(self, state_id: int, executed: int, reward: float, next_state: Optional[int],
               next_permitted: Optional[Iterable[int]], terminal: bool) -> dict:
        s = validate_state_id(state_id)
        if not isinstance(executed, int) or isinstance(executed, bool) or not 0 <= executed < N_ACTIONS:
            raise AgentError("the executed action must be an action ID 0..8")
        r = _finite(reward, "reward")
        if terminal:
            target, nxt = r, None
        else:
            nxt = validate_state_id(next_state)
            q_next = self.values(nxt)
            target = r + self.config.gamma * max(q_next[a] for a in check_permitted(next_permitted))
        q = self.q.setdefault(s, [0.0] * N_ACTIONS)
        n = self.n.setdefault(s, [0] * N_ACTIONS)
        c = self.config
        alpha = c.alpha if c.alpha_mode == "constant" else 1.0 / (1 + n[executed]) ** c.alpha_power
        old = q[executed]
        q[executed] = old + alpha * (target - old)
        n[executed] += 1
        self.updates += 1
        return {"state_id": s, "executed_action": executed, "reward": r, "next_state_id": nxt, "terminal": terminal,
                "target": target, "old_q": old, "new_q": q[executed], "alpha": alpha, "visits": n[executed]}
