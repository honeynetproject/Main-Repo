"""Agent v2: every-visit Monte-Carlo control ``cdp-adaptive-agent-v2`` over the v1 masked table (D-330, D-334;
pre-registration ``docs/phases/MC_V2_PREREGISTRATION.md`` §3 E3). Standard library only.

* Selection, the epsilon schedule and seeded tie-breaking are v1's (``AdaptiveAgent``), unchanged.
* There is no one-step update: ``update`` refuses. Learning happens once per finished, eligible episode.
  ``plan_episode`` is pure: for the ordered steps (state, executed action, reward) it returns each step's update record
  and the absolute post-values of every touched (state, action). ``apply`` writes those values; applying the same
  plan twice leaves the same table.
* Order: t = 0 .. T forward; target G_t = fsum(r_t .. r_T) (undiscounted return-to-go); alpha from the current
  N(s_t, a_t); Q moves toward G_t; then N increments. Every visit counts, and each step is one tick of the update
  counter that drives epsilon, as in v1.
* ``AgentConfigMC`` has no gamma, so its SHA-256 differs from every v1 configuration; v1 code, tables and bundles are
  untouched (D-335).
"""
from __future__ import annotations

import hashlib
import math
from dataclasses import asdict, dataclass
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from .actions import N_ACTIONS
from .agent import ALPHA_MODES, AdaptiveAgent, AgentError, canonical_json
from .state import validate_state_id

AGENT_VERSION = "cdp-adaptive-agent-v2"


@dataclass(frozen=True)
class AgentConfigMC:
    """Pre-registration §2: visit step size 1/(1+N)^0.9; epsilon values as the v1 live configuration."""
    alpha_mode: str = "visit"
    alpha: float = 0.1                # constant mode
    alpha_power: float = 0.9          # visit mode (D-330)
    epsilon_start: float = 0.2
    epsilon_floor: float = 0.05
    epsilon_decay: float = 0.999      # per update
    seed: int = 0

    def __post_init__(self):
        if self.alpha_mode not in ALPHA_MODES:
            raise AgentError(f"alpha_mode must be one of {ALPHA_MODES}")
        for name, lo, hi in (("alpha", 0, 1), ("alpha_power", 0.5, 1), ("epsilon_start", 0, 1),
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


@dataclass(frozen=True)
class EpisodePlan:
    """Computed from the table as it was at ``updates_before``; ``post`` holds absolute rows (q, n) per state."""
    records: Tuple[dict, ...]
    post: Dict[int, Tuple[Tuple[float, ...], Tuple[int, ...]]]
    updates_before: int
    updates_after: int


def _step(step) -> Tuple[int, int, float]:
    try:
        s, a, r = step
    except (TypeError, ValueError):
        raise AgentError("a step is (state_id, executed_action, reward)") from None
    s = validate_state_id(s)
    if not isinstance(a, int) or isinstance(a, bool) or not 0 <= a < N_ACTIONS:
        raise AgentError("the executed action must be an action ID 0..8")
    if isinstance(r, bool) or not isinstance(r, (int, float)) or not math.isfinite(r):
        raise AgentError("reward must be a finite number")
    return s, a, float(r)


class AdaptiveAgentMC(AdaptiveAgent):
    def __init__(self, config: AgentConfigMC = AgentConfigMC(), q: Optional[Dict[int, List[float]]] = None,
                 n: Optional[Dict[int, List[int]]] = None, updates: int = 0):
        if not isinstance(config, AgentConfigMC):
            raise AgentError("agent v2 needs an AgentConfigMC (a v1 AgentConfig carries gamma)")
        super().__init__(config, q=q, n=n, updates=updates)

    def update(self, *args, **kwargs):
        raise AgentError("agent v2 has no one-step update; episodes go through plan_episode and apply (D-330)")

    def plan_episode(self, steps: Iterable) -> EpisodePlan:
        steps = [_step(x) for x in steps]
        if not steps:
            raise AgentError("an episode needs at least one step")
        c = self.config
        rewards = [r for _s, _a, r in steps]
        q: Dict[int, List[float]] = {}
        n: Dict[int, List[int]] = {}
        records = []
        for t, (s, a, r) in enumerate(steps):
            if s not in q:
                q[s] = list(self.q.get(s, [0.0] * N_ACTIONS))
                n[s] = list(self.n.get(s, [0] * N_ACTIONS))
            target = math.fsum(rewards[t:])
            alpha = c.alpha if c.alpha_mode == "constant" else 1.0 / (1 + n[s][a]) ** c.alpha_power
            old = q[s][a]
            new = old + alpha * (target - old)
            if not math.isfinite(new):
                raise AgentError("the update produced a non-finite value")
            q[s][a] = new
            n[s][a] += 1
            records.append({"t": t, "state_id": s, "executed_action": a, "reward": r, "target": target,
                            "old_q": old, "new_q": new, "alpha": alpha, "visits": n[s][a]})
        return EpisodePlan(tuple(records), {s: (tuple(q[s]), tuple(n[s])) for s in q}, self.updates,
                           self.updates + len(steps))

    def apply(self, plan: EpisodePlan) -> None:
        """Write the plan's absolute values. A plan already applied is a no-op; a plan computed from another table
        state is refused."""
        done = self.updates == plan.updates_after and all(
            tuple(self.q.get(s, ())) == qv and tuple(self.n.get(s, ())) == nv for s, (qv, nv) in plan.post.items())
        if done:
            return
        if self.updates != plan.updates_before:
            raise AgentError("the plan was computed from another table state")
        for s, (qv, nv) in plan.post.items():
            self.q[s], self.n[s] = list(qv), list(nv)
        self.updates = plan.updates_after

    def apply_episode(self, steps: Sequence) -> EpisodePlan:
        plan = self.plan_episode(steps)
        self.apply(plan)
        return plan
