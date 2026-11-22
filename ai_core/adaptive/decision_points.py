"""Phase 11 v2: decision points, the switch-limit view and the permitted set P(s) (RL_ADAPTIVE_AGENT §1, §3; D-222,
D-224, D-252). Standard library only.

* Opening decision: the first committed batch of a session after its ``cowrie.login.success``.
* Command decision: every later committed batch that adds at least one ``cowrie.command.input``.
* None for a closed or contained session, and at most one per session per batch.

P(s) comes from the controller's published ``GET /api/v1/health`` (``mask`` per risk level, already intersected with
the bound actions, and ``switch_limit``). Anything missing or malformed gives No-op only (fail closed, as the
controller does). No-op is always in P(s). The action that would re-select the active profile is left out: it is
the same as No-op (D-252). The controller still re-validates every request.
"""
from __future__ import annotations

from typing import Mapping, Optional, Sequence

from .actions import ACTION_TO_PROFILE, N_ACTIONS
from .features import EV_COMMAND, EV_LOGIN

OPENING, COMMAND = "opening", "command"
NO_OP_ONLY = frozenset({0})


def decision_kind(all_events: Sequence[Mapping], new_events: Sequence[Mapping], *, opened: bool) -> Optional[str]:
    """``opening``, ``command`` or None for one session in one committed batch (closed/contained sessions are the
    caller's terminal case and never reach this)."""
    if not opened:
        return OPENING if any(e.get("source_event_type") == EV_LOGIN for e in all_events) else None
    return COMMAND if any(e.get("source_event_type") == EV_COMMAND for e in new_events) else None


def switch_allowed(limit: Optional[Mapping], *, last_change: Optional[tuple], commands_now: int,
                   time_now_us: Optional[int]) -> bool:
    """The agent's view of the controller's switch limit (D-224, D-239). ``last_change`` is ``(commands, time_us)``
    at the decision whose change the controller applied; the opening change (none before) is never limited.
    A malformed limit forbids changes."""
    if limit is None or last_change is None:
        return True
    try:
        min_commands = limit["min_commands_between_changes"]
        min_seconds = limit["min_seconds_between_changes"]
        seconds = (time_now_us - last_change[1]) / 1_000_000
        return commands_now - last_change[0] >= min_commands and seconds >= min_seconds
    except (KeyError, TypeError):
        return False


def permitted_set(health: Optional[Mapping], risk: Optional[str], *, active_profile: Optional[str] = None,
                  switch_ok: bool = True) -> frozenset:
    if not switch_ok or not isinstance(health, Mapping):
        return NO_OP_ONLY
    mask = health.get("mask", {}).get(risk) if risk is not None and isinstance(health.get("mask"), Mapping) \
        else health.get("mask_when_risk_unknown")
    if not isinstance(mask, (list, tuple)) or not all(isinstance(a, int) and not isinstance(a, bool)
                                                       and 0 <= a < N_ACTIONS for a in mask):
        return NO_OP_ONLY
    current = active_profile or "PROFILE_A"        # a session without a registry entry behaves as PROFILE_A
    return frozenset(a for a in mask if ACTION_TO_PROFILE.get(a) != current) | NO_OP_ONLY
