"""Phase 11: the nine-action registry (DECISIONS.md section 4.2, D-029, D-103, D-110).

IDs and meanings are fixed by the decision register. The registry describes what each action
*requests*; it applies nothing. The Controller (Phase 13) validates and applies actions, so every
entry is marked ``controller_support = "not_implemented"`` until Phase 13 verifies its behaviour.

Containment is not an RL action (D-029): no entry blocks a source IP, ends a session, changes
firewall rules, or requests or vetoes containment. No action takes parameters, so no action can
carry a command string.
"""
from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType
from typing import Mapping, Optional, Tuple

REGISTRY_VERSION = "cdp-actions-v1"
N_ACTIONS = 9

EFFECT_NONE = "none"                # keep the exact current profile
EFFECT_SET_PROFILE = "set_profile"  # select a predefined per-session profile
SAFE_BASELINE = "SAFE_BASELINE"     # the restricted baseline (action 1), distinct from PROFILE_A
PROFILES = (SAFE_BASELINE, "PROFILE_A", "PROFILE_B", "PROFILE_C", "PROFILE_D", "PROFILE_E", "PROFILE_F", "PROFILE_G")


class InvalidActionError(ValueError):
    """Unknown action ID, or parameters supplied to an action that takes none."""


@dataclass(frozen=True)
class ActionSpec:
    action_id: int
    code: str
    name: str
    description: str
    effect: str
    target_profile: Optional[str]
    phase0_code: str                         # name in phase0_contracts/docs/rl-state-action.md (traceability)
    audit_logging: str = "unchanged"         # no action may change audit logging
    controller_support: str = "not_implemented"   # Phase 13 must verify the behaviour first

    def to_dict(self) -> dict:
        return {"action_id": self.action_id, "code": self.code, "name": self.name, "description": self.description,
                "effect": self.effect, "target_profile": self.target_profile, "phase0_code": self.phase0_code,
                "audit_logging": self.audit_logging, "controller_support": self.controller_support}


ACTIONS: Tuple[ActionSpec, ...] = (
    ActionSpec(0, "NO_OP", "No-op",
               "Keep the exact current profile unchanged; no profile mutation.",
               EFFECT_NONE, None, "NO_OP"),
    ActionSpec(1, "RETURN_TO_SAFE_PROFILE", "Return-to-safe-profile",
               "Restore the predefined restricted safe baseline. Does not end or block the session.",
               EFFECT_SET_PROFILE, SAFE_BASELINE, "RETURN_TO_SAFE_PROFILE"),
    ActionSpec(2, "PROFILE_A_DEFAULT_LOW_INTERACTION", "Profile A - Default/Low-Interaction",
               "Select the known baseline response profile, normally at session start.",
               EFFECT_SET_PROFILE, "PROFILE_A", "PROFILE_A_DEFAULT_LOW_INTERACTION"),
    ActionSpec(3, "PROFILE_B_HIGH_ENGAGEMENT", "Profile B - High-Engagement",
               "Use a more responsive but still simulated output persona.",
               EFFECT_SET_PROFILE, "PROFILE_B", "PROFILE_B_HIGH_INTERACTION_AGGRESSIVE"),
    ActionSpec(4, "PROFILE_C_DELAYED_RESPONSE", "Profile C - Delayed Response",
               "Apply a bounded, preconfigured response delay; the Controller enforces the maximum.",
               EFFECT_SET_PROFILE, "PROFILE_C", "PROFILE_C_DELAYED_RESPONSE"),
    ActionSpec(5, "PROFILE_D_DECOY_RICH", "Profile D - Decoy-Rich",
               "Expose only predefined fake files and harmless synthetic contents.",
               EFFECT_SET_PROFILE, "PROFILE_D", "PROFILE_D_DECOY_RICH"),
    ActionSpec(6, "PROFILE_E_VERBOSE_OUTPUT_TELEMETRY", "Profile E - Verbose Output/Telemetry",
               "Select an approved informative output/diagnostic profile. Global audit logging stays enabled.",
               EFFECT_SET_PROFILE, "PROFILE_E", "PROFILE_E_VERBOSE_LOGGING"),
    ActionSpec(7, "PROFILE_F_PERSONA_BANNER", "Profile F - Persona/Banner",
               "Select a coherent, preconfigured per-session persona/banner where supported.",
               EFFECT_SET_PROFILE, "PROFILE_F", "PROFILE_F_MISLEADING_BANNER"),
    ActionSpec(8, "PROFILE_G_CONTEXTUAL_RESPONSES", "Profile G - Contextual Responses",
               "Select from allowlisted command-response templates; no arbitrary command execution.",
               EFFECT_SET_PROFILE, "PROFILE_G", "PROFILE_G_CUSTOM_COMMAND_RESPONSES"),
)


def _is_action_id(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool) and 0 <= v < N_ACTIONS


class ActionRegistry:
    """Read-only lookup and validation over ACTIONS."""

    def __init__(self, actions: Tuple[ActionSpec, ...] = ACTIONS):
        actions = tuple(actions)
        if tuple(a.action_id for a in actions) != tuple(range(N_ACTIONS)):
            raise ValueError("the registry must hold action IDs 0..8 in order")
        if len({a.code for a in actions}) != N_ACTIONS:
            raise ValueError("action codes must be unique")
        for a in actions:
            if a.effect == EFFECT_NONE and a.target_profile is not None:
                raise ValueError("a no-change action has no target profile")
            if a.effect == EFFECT_SET_PROFILE and a.target_profile not in PROFILES:
                raise ValueError(f"unknown target profile {a.target_profile!r}")
            if a.effect not in (EFFECT_NONE, EFFECT_SET_PROFILE) or a.audit_logging != "unchanged":
                raise ValueError("actions may only keep or select a profile, and never change audit logging")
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
        """Check an action request: a known ID and no parameters (``None`` or an empty mapping)."""
        spec = self.get(action_id)
        if parameters is not None and (not isinstance(parameters, Mapping) or len(parameters) != 0):
            raise InvalidActionError(f"action {action_id} takes no parameters")
        return spec

    def snapshot(self) -> dict:
        """What a saved Q-table must agree with (D-104)."""
        return {"version": REGISTRY_VERSION,
                "items": [{"action_id": a.action_id, "code": a.code, "name": a.name, "description": a.description}
                          for a in self._actions]}


REGISTRY = ActionRegistry()
