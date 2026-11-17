"""Phase 13: handing real controller outcomes to the Phase 12 reward (D-122, D-123; spec section 3.4).

The controller's final statuses and the reward's outcome vocabulary coincide (``applied``,
``rejected``, ``failed``, ``expired``), so the bridge is a checked identity. The formula, the
values and the ledger are untouched: the caller builds ``RewardEvidence`` with the outcome this
function returns. Two rules it enforces rather than hides:

- the decision taken on a session's closing snapshot has no outcome (``None``, D-123), whatever
  the controller recorded for it;
- a controller result with code ``session_closed`` or ``session_not_found`` is that closing-snapshot
  decision for every action (D-131): the session ended before the action could apply, which is not
  a failure; ``request_expired`` stays ``expired`` and pays P_action;
- the reward's invariant that No-op is always ``applied`` (D-122) cannot represent any other
  non-applied No-op, so that case raises ``OutcomeNotRepresentable`` instead of being mapped to
  something it is not.
"""
from __future__ import annotations

from typing import Optional

from ai_core.rl.intent_reward import OUTCOMES

from .core import CODE_SESSION_CLOSED, CODE_SESSION_NOT_FOUND, FINAL_STATUSES, STATUS_APPLIED, ActionResult

CLOSING_RESULT_CODES = (CODE_SESSION_CLOSED, CODE_SESSION_NOT_FOUND)     # D-131


class OutcomeNotRepresentable(ValueError):
    """The controller result has no faithful Phase 12 outcome."""


def reward_outcome(result: ActionResult, *, closing_decision: bool = False) -> Optional[str]:
    if not isinstance(result, ActionResult):
        raise TypeError("reward_outcome takes an ActionResult")
    if closing_decision:
        return None
    if result.result_code in CLOSING_RESULT_CODES:
        # D-131: the session was already closed (Phase 7) or no longer held by the extension when the
        # request arrived. That is the D-123 closing-snapshot decision for every action: no outcome,
        # reward 0, terminal update. A request that was merely too old stays "expired" (P_action).
        return None
    if result.status not in FINAL_STATUSES or result.status not in OUTCOMES:
        raise OutcomeNotRepresentable(f"status {result.status!r} is not a Phase 12 outcome")
    if result.action_id == 0 and result.status != STATUS_APPLIED:
        raise OutcomeNotRepresentable(
            f"No-op {result.status} ({result.result_code}) has no Phase 12 representation (D-122)")
    return result.status
