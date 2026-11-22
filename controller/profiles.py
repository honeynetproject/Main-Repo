"""Phase 13: the controller's action-to-profile allowlist, derived from the Phase 11 registry.

The nine action IDs and their meanings are fixed by DECISIONS.md section 4.2 and D-103 and live in
``ai_core.rl.actions``. This module never restates them: the allowlist is *derived* from the
registry (a test checks the derivation), so the controller cannot drift from the registry.

A profile is *bound* only when the adapter in use has verified a Cowrie mechanism for it
(``SUPPORT_VERIFIED``). Phase 13 ships no verified binding: every profile is ``SUPPORT_UNVERIFIED``
under the production adapter, and the controller rejects the action rather than pretending to
apply it. The profile *meanings* are the registry descriptions; this module defines no Cowrie
behaviour for any profile (specification section 3.2: do not invent profile behaviour).
"""
from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType
from typing import FrozenSet, Iterable, Mapping, Optional, Tuple

from ai_core.rl.actions import EFFECT_SET_PROFILE, PROFILES, REGISTRY, SAFE_BASELINE, ActionRegistry

PROFILE_BINDING_VERSION = "cdp-profile-bindings-v1"
SUPPORT_VERIFIED = "verified"        # the adapter verified a Cowrie mechanism for this profile
SUPPORT_UNVERIFIED = "unverified"    # no verified mechanism: the controller rejects the action


class InvalidProfileError(ValueError):
    """Not one of the eight registry profiles."""


def validate_profile(profile) -> str:
    if not isinstance(profile, str) or profile not in PROFILES:
        raise InvalidProfileError(f"profile must be one of {PROFILES}")
    return profile


def action_to_profile(registry: ActionRegistry = REGISTRY) -> Mapping[int, str]:
    """Action ID -> profile for the eight profile actions (No-op selects nothing)."""
    out = {}
    for spec in registry:
        if spec.effect == EFFECT_SET_PROFILE:
            out[spec.action_id] = validate_profile(spec.target_profile)
    if len(out) != len(PROFILES) or set(out.values()) != set(PROFILES):
        raise InvalidProfileError("the registry must bind each profile to exactly one action")
    return MappingProxyType(out)


ACTION_TO_PROFILE: Mapping[int, str] = action_to_profile()
PROFILE_TO_ACTION: Mapping[str, int] = MappingProxyType({p: a for a, p in ACTION_TO_PROFILE.items()})
SAFE_BASELINE_ACTION = PROFILE_TO_ACTION[SAFE_BASELINE]      # action 1

# Phase 13 v2 (D-217, D-233): bindings v2, derived the same way from the cdp-actions-v2 registry. A v2 binding is
# verified only while extension v3 reports every module of the profile as lab-verified (supported_profiles).
from ai_core.adaptive import actions as actions_v2  # noqa: E402  (the canonical registry, D-283)

PROFILE_BINDING_VERSION_V2 = "cdp-profile-bindings-v2"
ACTION_TO_PROFILE_V2: Mapping[int, str] = action_to_profile(actions_v2.REGISTRY)


@dataclass(frozen=True)
class ProfileBinding:
    action_id: int
    action_code: str
    profile: str
    meaning: str                 # the registry description, never restated here
    support: str                 # SUPPORT_VERIFIED | SUPPORT_UNVERIFIED
    adapter: Optional[str]       # adapter name when verified
    mechanism: Optional[str]     # adapter mechanism when verified

    def to_dict(self) -> dict:
        return {"action_id": self.action_id, "action_code": self.action_code, "profile": self.profile,
                "meaning": self.meaning, "support": self.support, "adapter": self.adapter,
                "mechanism": self.mechanism}


def check_supported(profiles: Iterable) -> FrozenSet[str]:
    """An adapter's claimed set must name only registry profiles."""
    try:
        claimed = frozenset(profiles)
    except TypeError:
        raise InvalidProfileError("supported_profiles() must return an iterable of profile names") from None
    for p in claimed:
        validate_profile(p)
    return claimed


def bindings(supported: Iterable, adapter_name: Optional[str], mechanism: Optional[str],
             registry: ActionRegistry = REGISTRY) -> Tuple[ProfileBinding, ...]:
    """One binding per profile action, in action order, marked by the adapter's verified set."""
    claimed = check_supported(supported)
    out = []
    for spec in registry:
        if spec.effect != EFFECT_SET_PROFILE:
            continue
        verified = spec.target_profile in claimed
        out.append(ProfileBinding(spec.action_id, spec.code, spec.target_profile, spec.description,
                                  SUPPORT_VERIFIED if verified else SUPPORT_UNVERIFIED,
                                  adapter_name if verified else None, mechanism if verified else None))
    return tuple(out)
