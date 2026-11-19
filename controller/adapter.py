"""Phase 13: the narrow adapter boundary between the controller and Cowrie (ARCHITECTURE.md 3.7).

An adapter exposes exactly two operations: the set of profiles it has *verified* it can apply, and
``apply_profile(session_id, profile, previous=..., deadline_s=..., decision_id=...)``. It takes no
parameters, no command text and no session content, so nothing an attacker types can reach it, and the agent
never holds a reference to it: only ``RLController`` calls it.

``UnverifiedCowrieAdapter`` was the only adapter of the first Phase 13 pass; the second pass added the verified
``controller.cowrie_http_adapter.CowrieHttpAdapter`` (D-129-D-134, extension v2 since D-171), which the controller
service uses when ``CDP_CONTROL_URL`` and ``CDP_CONTROL_TOKEN`` are set. The first-pass audit of the pinned
Cowrie 3.1.5 deployment (compose.yaml; docs/CONTROLLER_ACTION_EXECUTION.md section 6) found no
supported runtime mechanism that changes one session's deception behaviour: the configuration is
read once at start-up, hostname and SSH banner are static, there is no response delay feature, no
administrative API, and operator ``txtcmds`` files are global and not mounted. So it verifies no
profile and reports ``adapter_unavailable`` if it is ever asked to apply one. A verified adapter
needs an approved mechanism and a new decision first.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import FrozenSet, Optional, Protocol, runtime_checkable

from ai_core.rl.actions import PROFILES

from .audit import safe_code

ADAPTER_PROTOCOL_VERSION = "cdp-cowrie-adapter-v1"
MAX_DETAIL_LEN = 200

CODE_ADAPTER_UNAVAILABLE = "adapter_unavailable"
CODE_ADAPTER_TIMEOUT = "adapter_timeout"
CODE_ADAPTER_ERROR = "adapter_error"
CODE_PROFILE_UNSUPPORTED = "profile_unsupported"
CODE_SESSION_NOT_FOUND = "session_not_found"
CODE_PROFILE_APPLIED = "profile_applied"


def _printable(s: str) -> bool:
    return s.isprintable() and len(s) <= MAX_DETAIL_LEN


@dataclass(frozen=True)
class AdapterOutcome:
    """What an adapter reports for one ``apply_profile`` call.

    ``ok`` means the profile is verifiably in effect for that session. ``observed_profile`` is the
    profile the adapter observed after the call when it can observe one (the controller treats a
    mismatch with the requested profile as a failure). ``state_uncertain`` means the adapter may
    have changed Cowrie partially; the controller then tries to restore the last valid profile."""
    ok: bool
    code: str
    detail: Optional[str] = None
    observed_profile: Optional[str] = None
    state_uncertain: bool = False
    instance_id: Optional[str] = None          # the adapter's backend instance (D-129 reconciliation)
    observed_previous: Optional[str] = None    # the profile the backend held before this call, when known

    def __post_init__(self):
        if not isinstance(self.ok, bool) or not isinstance(self.state_uncertain, bool):
            raise ValueError("ok and state_uncertain must be bools")
        if not safe_code(self.code):
            raise ValueError("code must be a short safe code")
        if self.detail is not None and (not isinstance(self.detail, str) or not _printable(self.detail)):
            raise ValueError(f"detail must be None or printable text of at most {MAX_DETAIL_LEN} characters")
        for name in ("observed_profile", "observed_previous"):
            value = getattr(self, name)
            if value is not None and value not in PROFILES:
                raise ValueError(f"{name} must be None or a registry profile")
        if self.instance_id is not None and not safe_code(self.instance_id):
            raise ValueError("instance_id must be None or a short safe code")
        if self.ok and self.state_uncertain:
            raise ValueError("a successful outcome cannot leave the state uncertain")

    def to_dict(self) -> dict:
        return {"ok": self.ok, "code": self.code, "detail": self.detail, "observed_profile": self.observed_profile,
                "state_uncertain": self.state_uncertain, "instance_id": self.instance_id,
                "observed_previous": self.observed_previous}


@runtime_checkable
class CowrieAdapter(Protocol):
    name: str
    version: str
    cowrie_version: Optional[str]
    mechanism: str

    def supported_profiles(self) -> FrozenSet[str]: ...

    def apply_profile(self, session_id: str, profile: str, *, previous: str, deadline_s: float,
                      decision_id: Optional[str] = None) -> AdapterOutcome: ...


class UnverifiedCowrieAdapter:
    """No verified mechanism exists for the pinned deployment: supports nothing, applies nothing."""
    name = "cowrie-unverified"
    version = "1.0"
    cowrie_version = "3.1.5 (pinned by digest in compose.yaml)"
    mechanism = "none"

    def supported_profiles(self) -> FrozenSet[str]:
        return frozenset()

    def apply_profile(self, session_id: str, profile: str, *, previous: str, deadline_s: float,
                      decision_id: Optional[str] = None) -> AdapterOutcome:
        return AdapterOutcome(False, CODE_ADAPTER_UNAVAILABLE,
                              "no verified Cowrie mechanism for this profile; see CONTROLLER_ACTION_EXECUTION.md")
