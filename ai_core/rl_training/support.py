"""Phase 13A (D-137, spec §8.1): support model ``cdp-support-v1`` — action outcomes that mirror the controller.

Precedence (the first rule that applies decides):

1. Closing-snapshot decision, every action: **no outcome** (reward 0, terminal; D-123). Handled by the
   runner before this model is consulted (``RewardEvidence`` refuses any outcome there).
2. Request expiry for actions 1-8 (sensitivity only; ``expire_rate`` 0 by default): ``expired`` /
   ``request_expired``; profile preserved; P_action 2 (D-122, D-131).
3. Action 0 (No-op): ``applied`` / ``no_op``; profile preserved.
4. Actions 3-7 (``PROFILE_B``..``PROFILE_F``): ``rejected`` / ``profile_unsupported``; profile preserved;
   P_action 2 (D-122, D-130).
5. Actions 1, 2, 8 (``SAFE_BASELINE``, ``PROFILE_A``, ``PROFILE_G``): ``applied`` (code
   ``profile_applied``, or ``profile_already_active`` when the target is already in effect, as
   ``controller/core.py`` reports), or ``failed`` / ``adapter_error`` at the sensitivity ``fail_rate``
   (default 0).

The supported set is restated here because this package cannot import ``controller``; a test asserts
it equals ``controller.cowrie_http_adapter.BOUND_PROFILES`` and the D-130 bindings (T-RT02-5).
The live controller can also return ``expired`` for a No-op; the Phase 12 reward cannot represent it
(D-122), so the simulator never draws it (a documented simulation-live difference, spec §8.1).

Random draws (spec §6.4): deterministic outcomes draw nothing; a non-zero rate draws from that step's
own outcome generator (expiry first, then failure), so an action never shifts another random number.
"""
from __future__ import annotations

from typing import Optional, Tuple

from ai_core.rl.actions import REGISTRY
from ai_core.rl.intent_reward import OUTCOME_APPLIED, OUTCOME_EXPIRED, OUTCOME_FAILED, OUTCOME_REJECTED

from .streams import STREAM_OUTCOME, step_random

SUPPORT_ID = "cdp-support-v1"
BOUND_PROFILES = frozenset({"SAFE_BASELINE", "PROFILE_A", "PROFILE_G"})              # D-130 (restated)
SUPPORTED_ACTIONS = tuple(sorted(a.action_id for a in REGISTRY
                                 if a.target_profile is None or a.target_profile in BOUND_PROFILES))   # (0, 1, 2, 8)
UNSUPPORTED_ACTIONS = tuple(a.action_id for a in REGISTRY if a.action_id not in SUPPORTED_ACTIONS)   # (3..7)
CODE_NO_OP = "no_op"
CODE_PROFILE_APPLIED = "profile_applied"
CODE_PROFILE_ALREADY_ACTIVE = "profile_already_active"
CODE_PROFILE_UNSUPPORTED = "profile_unsupported"
CODE_REQUEST_EXPIRED = "request_expired"
CODE_ADAPTER_ERROR = "adapter_error"
CODE_SESSION_CLOSED = "session_closed"


class SupportModel:
    id = SUPPORT_ID

    def __init__(self, *, expire_rate: float = 0.0, fail_rate: float = 0.0, master_seed: int):
        for name, v in (("expire_rate", expire_rate), ("fail_rate", fail_rate)):
            if not isinstance(v, (int, float)) or isinstance(v, bool) or not 0.0 <= v <= 1.0:
                raise ValueError(f"{name} must be in [0, 1]")
        self.expire_rate, self.fail_rate, self.master_seed = float(expire_rate), float(fail_rate), master_seed

    def outcome(self, action_id: int, episode_index: int, step: int,
                profile_in_effect: Optional[str] = None) -> Tuple[str, str]:
        """Outcome and controller-style result code for a non-closing decision."""
        spec = REGISTRY.get(action_id)
        rng = None
        if action_id != 0 and self.expire_rate > 0.0:                                  # rule 2
            rng = step_random(self.master_seed, STREAM_OUTCOME, episode_index, step)
            if rng.random() < self.expire_rate:
                return OUTCOME_EXPIRED, CODE_REQUEST_EXPIRED
        if action_id == 0:                                                              # rule 3
            return OUTCOME_APPLIED, CODE_NO_OP
        if action_id in UNSUPPORTED_ACTIONS:                                            # rule 4
            return OUTCOME_REJECTED, CODE_PROFILE_UNSUPPORTED
        if self.fail_rate > 0.0:                                                        # rule 5
            rng = rng or step_random(self.master_seed, STREAM_OUTCOME, episode_index, step)
            if rng.random() < self.fail_rate:
                return OUTCOME_FAILED, CODE_ADAPTER_ERROR
        return OUTCOME_APPLIED, (CODE_PROFILE_ALREADY_ACTIVE if spec.target_profile == profile_in_effect
                                 else CODE_PROFILE_APPLIED)

    def describe(self) -> dict:
        return {"id": self.id, "supported_actions": list(SUPPORTED_ACTIONS), "bound_profiles": sorted(BOUND_PROFILES),
                "expire_rate": self.expire_rate, "fail_rate": self.fail_rate,
                "precedence": ["closing_decision", "request_expired", "no_op", "profile_unsupported",
                               "applied_or_failed"],
                "draws": "per-step counter-based; none when deterministic"}
