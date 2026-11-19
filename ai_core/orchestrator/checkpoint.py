"""When to classify a live session (audit F-20/F-21, D-174; implements D-072 for live use).

D-072 (Phase 10, provisional until now): first inference at ``first_commands`` (15) commands; re-classify only
while the previous model input was not truncated (the model reads only the first 128 tokens, so once the input
exceeds them a re-classification cannot change the result); always classify once at session close; before the
first inference the session has an explicit "no classification yet" status and no RL decision is made (F-21).
A rule-fallback result has no token information, so it is re-classified whenever the command count grew.

Triggers: ``first_checkpoint``, ``growth``, ``close``; ``None`` means "do not classify now".
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping, Optional

TRIGGER_FIRST = "first_checkpoint"
TRIGGER_GROWTH = "growth"
TRIGGER_CLOSE = "close"
DEFAULT_FIRST_COMMANDS = 15             # Phase 10 evidence: 88.8 % agreement at 15 commands (bar 90 %)


@dataclass(frozen=True)
class CheckpointPolicy:
    first_commands: int = DEFAULT_FIRST_COMMANDS

    def __post_init__(self):
        if not (isinstance(self.first_commands, int) and not isinstance(self.first_commands, bool)
                and 1 <= self.first_commands <= 1000):
            raise ValueError("first_commands must be an int in [1, 1000]")

    def trigger(self, session: Mapping, last: Optional[Mapping], closed_classified: bool) -> Optional[str]:
        """``session`` is a sessions row; ``last`` the latest predictions row for it (or None)."""
        count = session.get("command_count") or 0
        if session.get("status") == "closed":
            return None if closed_classified or count == 0 else TRIGGER_CLOSE
        if last is None:
            return TRIGGER_FIRST if count >= self.first_commands else None
        if count <= (last.get("command_count") or 0):
            return None
        if last.get("method") in ("distilbert", "distilbert_with_rule_evidence"):
            return None if last.get("truncated") else TRIGGER_GROWTH
        return TRIGGER_GROWTH

    def describe(self) -> dict:
        return {"policy": "d072-live-v1", "first_commands": self.first_commands,
                "reclassify": "while the model input is not truncated (rules: on growth)", "at_close": True}
