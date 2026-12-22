"""When to classify a live session (audit F-20/F-21, D-174; implements D-072 for live use).

D-072 (Phase 10, provisional until now): first inference at ``first_commands`` (15) commands; re-classify only
while the previous model input was not truncated (the model reads only the first 128 tokens, so once the input
exceeds them a re-classification cannot change the result); always classify once at session close; before the
first inference the session has an explicit "no classification yet" status and no RL decision is made (F-21).
A rule-fallback result has no token information, so it is re-classified whenever the command count grew.

Triggers: ``first_checkpoint``, ``growth``, ``close``; ``None`` means "do not classify now".

D-424 adds ``display``: with ``display`` on, a session below ``first_commands`` is also classified on growth, in the
follower's idle tick (never on the decision path), for the dashboard and reports only. The agent never reads a
``display`` row and the triggers above never count one, so the agent sees exactly what it saw before.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping, Optional

TRIGGER_FIRST = "first_checkpoint"
TRIGGER_GROWTH = "growth"
TRIGGER_CLOSE = "close"
TRIGGER_DISPLAY = "display"             # D-424: early labels for people only
DEFAULT_FIRST_COMMANDS = 15             # Phase 10 evidence: 88.8 % agreement at 15 commands (bar 90 %)


@dataclass(frozen=True)
class CheckpointPolicy:
    first_commands: int = DEFAULT_FIRST_COMMANDS
    display: bool = False

    def __post_init__(self):
        if not (isinstance(self.first_commands, int) and not isinstance(self.first_commands, bool)
                and 1 <= self.first_commands <= 1000):
            raise ValueError("first_commands must be an int in [1, 1000]")
        if not isinstance(self.display, bool):
            raise ValueError("display must be a bool")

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

    def display_due(self, session: Mapping, last_display_count: Optional[int]) -> bool:
        """A display classification is due: display on, the session open, 1..first_commands-1 commands, and more
        commands than at its previous display classification."""
        count = session.get("command_count") or 0
        return (self.display and session.get("status") != "closed" and 0 < count < self.first_commands
                and count > (last_display_count or 0))

    def describe(self) -> dict:
        return {"policy": "d072-live-v1", "first_commands": self.first_commands,
                "reclassify": "while the model input is not truncated (rules: on growth)", "at_close": True,
                "display": {"enabled": self.display, "below_commands": self.first_commands, "runs_in": "idle tick",
                            "read_by_agent": False}}
