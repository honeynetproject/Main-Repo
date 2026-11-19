"""Phase 13A (D-142, D-143, spec §13.2): the reference decision function, with fail-closed mode.

``DecisionFunction.load(bundle_dir)`` loads a bundle through ``validator.validate_bundle``. If validation
fails for any reason (or the validator itself raises), the function

* does not use the table, and never substitutes a training checkpoint, the Phase 11 table or a raw Q-table;
* never repairs the file;
* runs ``cdp-fallback-v1`` for every state (RISKY -> ``SAFE_BASELINE``, SAFE -> No-op);
* reports the degraded mode ``policy_unavailable:<cause>``.

No validation failure reaches the caller as an exception (T-S4). A later live integration must decide
through this function and its fail-closed mode (RT-08, D-143); live wiring is out of scope in 13A.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from ai_core.observations.encoder import validate_state_id

from .policy_table import FALLBACK_ID, fallback_action
from .validator import validate_bundle

MODE_TABLE = "policy_table"


@dataclass(frozen=True)
class Decision:
    action_id: int
    source: str            # "learned" | "fallback"
    mode: str              # "policy_table" | "policy_unavailable:<cause>"
    reason: str


class DecisionFunction:
    def __init__(self, entries: Optional[list], mode: str, policy_id: Optional[str], detail: str = ""):
        self._entries, self.mode, self.policy_id, self.detail = entries, mode, policy_id, detail

    @classmethod
    def load(cls, bundle_dir) -> "DecisionFunction":
        try:
            v = validate_bundle(bundle_dir)
        except Exception as e:  # noqa: BLE001 - fail closed on anything the validator did not anticipate
            return cls(None, f"policy_unavailable:validator_error:{type(e).__name__}", None, str(e))
        if not v.ok:
            return cls(None, f"policy_unavailable:{v.cause}", None, v.detail)
        return cls(v.policy_table["entries"], MODE_TABLE, v.deployment["policy_id"])

    @property
    def degraded(self) -> bool:
        return self._entries is None

    def decide(self, state_id: int) -> Decision:
        s = validate_state_id(state_id)                 # a programming error raises; validation failures never do
        if self._entries is None:
            return Decision(fallback_action(s), "fallback", self.mode, FALLBACK_ID)
        e = self._entries[s]
        return Decision(e["action_id"], e["source"], self.mode, e["reason"])
