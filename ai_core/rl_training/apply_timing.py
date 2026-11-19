"""Phase 13A (D-137, spec §7.4 item 2): delayed profile changes, semantics ``cdp-apply-timing-v1``.

The semantics are fixed; only the delay ``d`` (number of commands) is an H parameter (default 0; its
grid levels are approved with the catalogue at G2).

* State: an effective profile E (commands execute under it; initially ``PROFILE_A``, D-113) and at
  most one pending change P = (target T, remaining commands r).
* An ``applied`` decision with target T: if P exists and T == P.T, nothing changes (no reset of r);
  else if T == E, any pending change is discarded and none is created; otherwise P := (T, d),
  replacing an earlier pending change.
* Immediately before each subsequent command: if P exists and r == 0, then E := T and P is cleared.
  The command executes under E. If P still exists, r := r - 1. With d = 0 the change takes effect
  before the first command of the next step; with d > 0 the count carries across steps.
* No-op (no target), ``rejected``, ``failed``, ``expired`` and the closing decision (no outcome) never
  affect P. Session end discards P.
* The reward ledger is not touched: its profile changes at the decision whatever d is.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import List, Optional, Sequence, Tuple

from ai_core.rl.intent_reward import OUTCOME_APPLIED

TIMING_ID = "cdp-apply-timing-v1"
INITIAL_PROFILE = "PROFILE_A"


@dataclass(frozen=True)
class TimingState:
    effective: str
    pending: Optional[Tuple[str, int]]          # (target, remaining commands) or None

    def to_dict(self) -> dict:
        return {"effective": self.effective, "pending": None if self.pending is None else list(self.pending)}


class ApplyTiming:
    def __init__(self, delay: int = 0, initial: str = INITIAL_PROFILE):
        if not isinstance(delay, int) or isinstance(delay, bool) or delay < 0:
            raise ValueError("delay must be an int >= 0")
        self.delay = delay
        self.effective = initial
        self.pending: Optional[Tuple[str, int]] = None
        self.ended = False

    @property
    def state(self) -> TimingState:
        return TimingState(self.effective, self.pending)

    def on_decision(self, outcome: Optional[str], target: Optional[str]) -> None:
        """Apply one decision's result. Only an applied action with a target can change P."""
        if self.ended:
            raise RuntimeError("the session has ended")
        if outcome != OUTCOME_APPLIED or target is None:
            return
        if self.pending is not None and target == self.pending[0]:
            return                                              # same target re-applied: no reset
        if target == self.effective:
            self.pending = None                                 # back to the effective profile: discard
            return
        self.pending = (target, self.delay)

    def before_command(self) -> str:
        """Advance by one command; returns the profile the command executes under."""
        if self.ended:
            raise RuntimeError("the session has ended")
        if self.pending is not None and self.pending[1] == 0:
            self.effective, self.pending = self.pending[0], None
        profile = self.effective
        if self.pending is not None:
            self.pending = (self.pending[0], self.pending[1] - 1)
        return profile

    def run_commands(self, commands: Sequence[str]) -> List[str]:
        return [self.before_command() for _ in commands]

    def end_session(self) -> None:
        self.pending = None
        self.ended = True
