"""Phase 13 v2: the action registry ``cdp-actions-v2`` (D-217; docs/DECEPTION_ACTIONS.md §2). Standard library only.

A temporary copy for the controller until Phase 11 v2 lands ``ai_core/adaptive/actions.py``; Phase 15 v2 replaces it
with an import plus an equality test. IDs 0-8 are those of v1, but the meanings are the v2 catalogue: every profile is
an observable per-session deception module set in extension v3, and no profile opens an outbound connection (D-218).
Containment is not an action (D-029, D-225); no action takes parameters.
"""
from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType
from typing import Mapping, Optional, Tuple

REGISTRY_VERSION = "cdp-actions-v2"
N_ACTIONS = 9
EFFECT_NONE = "none"                 # keep the exact current profile (equals ai_core.rl.actions.EFFECT_NONE)
EFFECT_SET_PROFILE = "set_profile"   # select one per-session profile (equals ai_core.rl.actions.EFFECT_SET_PROFILE)
SAFE_BASELINE = "SAFE_BASELINE"
PROFILES = (SAFE_BASELINE, "PROFILE_A", "PROFILE_B", "PROFILE_C", "PROFILE_D", "PROFILE_E", "PROFILE_F", "PROFILE_G")
FAMILIES = ("SAFE", "BASELINE", "ENGAGE", "FRICTION", "LURE")


class InvalidActionError(ValueError):
    pass


@dataclass(frozen=True)
class ActionSpec:
    action_id: int
    code: str
    target_profile: Optional[str]
    family: Optional[str]
    description: str
    effect: str
    audit_logging: str = "unchanged"

    @property
    def name(self) -> str:
        return self.code

    def to_dict(self) -> dict:
        return {"action_id": self.action_id, "code": self.code, "target_profile": self.target_profile,
                "family": self.family, "description": self.description, "effect": self.effect}


ACTIONS: Tuple[ActionSpec, ...] = (
    ActionSpec(0, "NO_OP", None, None, "Nothing changes; the current profile stays.", EFFECT_NONE),
    ActionSpec(1, "RETURN_TO_SAFE_PROFILE", SAFE_BASELINE, "SAFE",
               "Restricted system: network tools answer 'command not found'; every other deception module is off.",
               EFFECT_SET_PROFILE),
    ActionSpec(2, "PROFILE_A_DEFAULT", "PROFILE_A", "BASELINE",
               "Stock Cowrie 3.1.5 responses; network tools fail as if offline.", EFFECT_SET_PROFILE),
    ActionSpec(3, "PROFILE_B_HIGH_ENGAGEMENT", "PROFILE_B", "ENGAGE",
               "Simulated download success with a placeholder file, simulated execution, simulated package installs.",
               EFFECT_SET_PROFILE),
    ActionSpec(4, "PROFILE_C_DELAYED_RESPONSE", "PROFILE_C", "FRICTION",
               "Bounded, jittered per-command delay with a per-session budget; network tools fail as offline.",
               EFFECT_SET_PROFILE),
    ActionSpec(5, "PROFILE_D_DECOY_RICH", "PROFILE_D", "LURE",
               "Synthetic decoy files with honeytoken markers in plausible places; access is logged.",
               EFFECT_SET_PROFILE),
    ActionSpec(6, "PROFILE_E_INFORMATIVE_BREADCRUMBS", "PROFILE_E", "LURE",
               "Lateral-movement lures in hosts, known_hosts, history and neighbour outputs; pivots are logged.",
               EFFECT_SET_PROFILE),
    ActionSpec(7, "PROFILE_F_CONTROLLED_FRICTION", "PROFILE_F", "FRICTION",
               "Plausible permission errors on persistence and privilege operations.", EFFECT_SET_PROFILE),
    ActionSpec(8, "PROFILE_G_CONTEXTUAL_RESPONSES", "PROFILE_G", "ENGAGE",
               "A busier production server: allowlisted templates keyed by command and argument pattern.",
               EFFECT_SET_PROFILE),
)


def _is_action_id(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool) and 0 <= v < N_ACTIONS


class ActionRegistry:
    """Read-only lookup over ``ACTIONS`` with the interface ``RLController`` and ``controller.profiles`` use."""
    version = REGISTRY_VERSION

    def __init__(self, actions: Tuple[ActionSpec, ...] = ACTIONS):
        actions = tuple(actions)
        if tuple(a.action_id for a in actions) != tuple(range(N_ACTIONS)):
            raise ValueError("the registry must hold action IDs 0..8 in order")
        if len({a.code for a in actions}) != N_ACTIONS:
            raise ValueError("action codes must be unique")
        for a in actions:
            if a.effect == EFFECT_NONE and (a.target_profile is not None or a.family is not None):
                raise ValueError("No-op selects no profile")
            if a.effect == EFFECT_SET_PROFILE and (a.target_profile not in PROFILES or a.family not in FAMILIES):
                raise ValueError(f"bad profile or family for action {a.action_id}")
            if a.audit_logging != "unchanged":
                raise ValueError("no action may change audit logging")
        if len({a.target_profile for a in actions if a.target_profile}) != N_ACTIONS - 1:
            raise ValueError("each profile action must select a distinct profile")
        self._actions = actions
        self._by_id: Mapping[int, ActionSpec] = MappingProxyType({a.action_id: a for a in actions})

    @property
    def ids(self) -> Tuple[int, ...]:
        return tuple(self._by_id)

    def __len__(self) -> int:
        return len(self._actions)

    def __iter__(self):
        return iter(self._actions)

    def get(self, action_id) -> ActionSpec:
        if not _is_action_id(action_id):
            raise InvalidActionError(f"action_id must be an int in 0..{N_ACTIONS - 1}")
        return self._by_id[action_id]

    def validate(self, action_id, parameters=None) -> ActionSpec:
        spec = self.get(action_id)
        if parameters is not None and (not isinstance(parameters, Mapping) or len(parameters) != 0):
            raise InvalidActionError(f"action {action_id} takes no parameters")
        return spec

    def snapshot(self) -> dict:
        return {"version": REGISTRY_VERSION, "items": [a.to_dict() for a in self._actions]}


REGISTRY = ActionRegistry()
ACTION_TO_PROFILE: Mapping[int, str] = MappingProxyType({a.action_id: a.target_profile for a in ACTIONS
                                                         if a.target_profile})
PROFILE_TO_ACTION: Mapping[str, int] = MappingProxyType({p: a for a, p in ACTION_TO_PROFILE.items()})
PROFILE_FAMILY: Mapping[str, str] = MappingProxyType({a.target_profile: a.family for a in ACTIONS if a.target_profile})


def is_v2(registry) -> bool:
    return getattr(registry, "version", None) == REGISTRY_VERSION
