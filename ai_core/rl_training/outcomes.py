"""Phase 13A: action-outcome models used by the training runner.

M1 provides ``uniform-rates-v1``, the Phase 12 semantics (D-122): No-op is always ``applied``;
actions 1-8 are ``rejected`` with probability ``reject_rate``, ``failed`` with ``fail_rate``,
otherwise ``applied``. Profiles B-F are *applied* under this model, so it is a development and
compatibility model only. The support model ``cdp-support-v1`` (D-137) replaces it in M2.

Two draw disciplines:

* ``sequential`` (compatibility mode, spec §6.8): one run-level generator ``"{seed}:outcomes"``
  advanced once by every action 1-8, even at zero rates, exactly as ``ai_core/rl/simulator.py``.
* counter-based (every other run, spec §6.4): a fresh per-step generator, and **no draw** when the
  outcome is deterministic (No-op, or both rates 0), so an action never shifts any other random number.

The decision on a closing snapshot has no outcome (D-123); the runner handles it before asking a model.
"""
from __future__ import annotations

import random
from typing import Optional, Tuple

from ai_core.rl.intent_reward import OUTCOME_APPLIED, OUTCOME_FAILED, OUTCOME_REJECTED

from .streams import STREAM_OUTCOME, step_random

UNIFORM_RATES_ID = "uniform-rates-v1"
CODE_REJECT_RATE = "simulated_reject_rate"
CODE_FAIL_RATE = "simulated_fail_rate"


class UniformRateOutcomes:
    id = UNIFORM_RATES_ID

    def __init__(self, reject_rate: float, fail_rate: float, *, master_seed: int, sequential: bool):
        if not (0.0 <= reject_rate <= 1.0 and 0.0 <= fail_rate <= 1.0 and reject_rate + fail_rate <= 1.0):
            raise ValueError("invalid outcome rates")
        self.reject_rate, self.fail_rate = float(reject_rate), float(fail_rate)
        self.master_seed = master_seed
        self.sequential = sequential
        self._generator: Optional[random.Random] = random.Random(f"{master_seed}:outcomes") if sequential else None

    def outcome(self, action_id: int, episode_index: int, step: int,
                profile_in_effect: Optional[str] = None) -> Tuple[str, Optional[str]]:
        if action_id == 0:
            return OUTCOME_APPLIED, None
        if self.sequential:
            u = self._generator.random()
        elif self.reject_rate == 0.0 and self.fail_rate == 0.0:
            return OUTCOME_APPLIED, None
        else:
            u = step_random(self.master_seed, STREAM_OUTCOME, episode_index, step).random()
        if u < self.reject_rate:
            return OUTCOME_REJECTED, CODE_REJECT_RATE
        if u < self.reject_rate + self.fail_rate:
            return OUTCOME_FAILED, CODE_FAIL_RATE
        return OUTCOME_APPLIED, None

    def describe(self) -> dict:
        return {"id": self.id, "reject_rate": self.reject_rate, "fail_rate": self.fail_rate,
                "draws": "sequential (Phase 12 compatibility)" if self.sequential else "per-step counter-based"}
