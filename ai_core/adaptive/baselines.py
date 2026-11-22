"""Phase 15 v2: the evaluation baselines of ``ADAPTIVE_POLICY`` (D-215; RL_ADAPTIVE_AGENT §7; D-276). Standard library only.

Drop-in replacements for ``AdaptiveAgent`` in the tracker, for ``act-frozen`` only (they never learn):

* ``static-a``: keep stock Cowrie (PROFILE_A); since P(s) never holds the active profile, it is No-op on a stock session;
* ``random``: uniform over P(s), with its own seeded RNG;
* ``rule-v2``: the expert rule ``cdp-rule-v2`` (provisional; frozen in the Phase 19 pre-registration).

Each selects only from P(s): a target that P(s) does not hold becomes No-op.
"""
from __future__ import annotations

import random
from typing import Iterable, Mapping, Optional

from .actions import PROFILE_TO_ACTION
from .agent import AgentError, check_permitted
from .state import decode

POLICIES = ("agent", "static-a", "random", "rule-v2")
RULE_VERSION = "cdp-rule-v2"


def rule_v2(features: Mapping[str, str]) -> Optional[str]:
    if features["risk"] == "RISKY" and features["stage"] == "POST":
        return "PROFILE_F"
    if features["stage"] == "PAYLOAD":
        return "PROFILE_B"
    if features["stage"] == "RECON":
        return "PROFILE_E" if features["tempo"] == "INTERACTIVE_LIKE" else "PROFILE_D"
    return None


class BaselinePolicy:
    def __init__(self, name: str, seed: int = 0):
        if name not in POLICIES[1:]:
            raise AgentError(f"baseline must be one of {POLICIES[1:]}")
        self.name = name
        self.rng = random.Random(f"{name}:{seed}")

    def select(self, state_id: int, permitted: Iterable[int], *, explore: bool) -> dict:
        p = check_permitted(permitted)
        if self.name == "random":
            action = self.rng.choice(p)
        else:
            target = "PROFILE_A" if self.name == "static-a" else rule_v2(decode(state_id))
            action = PROFILE_TO_ACTION.get(target, 0)
            action = action if action in p else 0
        return {"action": action, "explored": False, "epsilon": 0.0}

    def update(self, *args, **kwargs):
        raise AgentError("baseline policies never learn (act-frozen only)")
