"""Controlled test doubles for the Phase 13 controller tests.

These are STUBS: they prove the controller's lifecycle, validation, idempotency and fail-closed
logic. They do not touch Cowrie and are not evidence that any profile changes Cowrie behaviour
(no verified mechanism exists; see docs/CONTROLLER_ACTION_EXECUTION.md)."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Dict, List, Optional, Tuple

from ai_core.rl.actions import N_ACTIONS, PROFILES
from ai_core.rl.agent import Selection
from controller.adapter import AdapterOutcome

FIXED_NOW = datetime(2026, 11, 16, 10, 0, 0, tzinfo=timezone.utc)
FIXED_NOW_ISO = "2026-11-16T10:00:00.000000Z"


def fixed_clock() -> datetime:
    return FIXED_NOW


class FakeCowrieAdapter:
    """In-memory adapter. ``behaviour`` is None (apply and observe the profile), an AdapterOutcome to
    return, an exception instance to raise, or a callable(session_id, profile, previous) returning one
    of those. ``fail_next`` overrides the behaviour for exactly one call."""
    name = "cowrie-fake"
    version = "test"
    cowrie_version = None
    mechanism = "in-memory-test-double"

    def __init__(self, supported=PROFILES, behaviour=None):
        self._supported = frozenset(supported)
        self.behaviour = behaviour
        self.fail_next = None
        self.calls: List[Tuple[str, str, str, float]] = []
        self.state: Dict[str, str] = {}

    def supported_profiles(self):
        return self._supported

    def apply_profile(self, session_id: str, profile: str, *, previous: str, deadline_s: float) -> AdapterOutcome:
        self.calls.append((session_id, profile, previous, deadline_s))
        b = self.fail_next if self.fail_next is not None else self.behaviour
        self.fail_next = None
        if callable(b) and not isinstance(b, (AdapterOutcome, BaseException)):
            b = b(session_id, profile, previous)
        if isinstance(b, BaseException):
            raise b
        if b is None:
            self.state[session_id] = profile
            return AdapterOutcome(True, "profile_applied", observed_profile=profile)
        if isinstance(b, AdapterOutcome) and b.ok:
            self.state[session_id] = profile
        return b


class StrictFakeAdapter(FakeCowrieAdapter):
    """Records every attribute the controller touches, so a test can prove it uses only the protocol."""

    def __init__(self, *a, **kw):
        object.__setattr__(self, "accessed", [])
        super().__init__(*a, **kw)

    def __getattribute__(self, name):
        if not name.startswith("_") and name not in ("accessed", "calls", "state", "behaviour", "fail_next"):
            object.__getattribute__(self, "accessed").append(name)
        return object.__getattribute__(self, name)


class ScriptedAgent:
    """Replaces the Q-learning agent in pipeline tests: returns the scripted action IDs in order."""

    def __init__(self, action_ids):
        self._ids = list(action_ids)
        self._i = 0
        for a in self._ids:
            assert isinstance(a, int) and 0 <= a < N_ACTIONS

    def select_action(self, state_id: int) -> Selection:
        a = self._ids[self._i % len(self._ids)]
        self._i += 1
        return Selection(state_id, a, "exploit", (0.0,) * N_ACTIONS, (a,))


def session_rows(session_id: str = "307491d7cd54", status: str = "active", count: int = 7) -> dict:
    return {"session_id": session_id, "command_count": count, "full_session": "id uname -a ls -la pwd whoami exit",
            "full_session_rule": "section0-v1", "started_at_utc": "2026-11-04T20:33:27.991783Z",
            "last_activity_at_utc": "2026-11-04T20:34:06.461977Z", "status": status}
