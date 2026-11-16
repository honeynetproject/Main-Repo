"""Phase 13: handing real controller outcomes to the Phase 12 reward (D-122, D-123; spec section 3.4).

The controller's final statuses and the reward's outcome vocabulary coincide (``applied``,
``rejected``, ``failed``, ``expired``), so the bridge is a checked identity. The formula, the
values and the ledger are untouched: the caller builds ``RewardEvidence`` with the outcome this
function returns. Two rules it enforces rather than hides:

- the decision taken on a session's closing snapshot has no outcome (``None``, D-123), whatever
  the controller recorded for it;
- the reward's invariant that No-op is always ``applied`` (D-122) cannot represent a No-op the
  controller rejected or expired, so that case raises ``OutcomeNotRepresentable`` instead of being
  mapped to something it is not. (Phase 13 report, section 5: a proposal for Phase 12's owner.)
"""
from __future__ import annotations

from typing import Optional

from ai_core.rl.intent_reward import OUTCOMES

from .core import FINAL_STATUSES, STATUS_APPLIED, ActionResult


class OutcomeNotRepresentable(ValueError):
    """The controller result has no faithful Phase 12 outcome."""


def reward_outcome(result: ActionResult, *, closing_decision: bool = False) -> Optional[str]:
    if not isinstance(result, ActionResult):
        raise TypeError("reward_outcome takes an ActionResult")
    if closing_decision:
        return None
    if result.status not in FINAL_STATUSES or result.status not in OUTCOMES:
        raise OutcomeNotRepresentable(f"status {result.status!r} is not a Phase 12 outcome")
    if result.action_id == 0 and result.status != STATUS_APPLIED:
        raise OutcomeNotRepresentable(
            f"No-op {result.status} ({result.result_code}) has no Phase 12 representation (D-122)")
    return result.status
