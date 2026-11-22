"""The frozen live policy (audit F-04, D-178). Phase 15 v2 (D-229, D-275): no longer on the live path; kept only as
the loader of the historical RB-2 baseline file ``deploy/policy/rb2_policy_table.json``.

``LivePolicy.load(path)`` reads a ``cdp-policy-table-v1`` document (``scripts/remediation/build_live_policy.py``),
verifies its SHA-256 over the canonical JSON of every other field, its state encoding, its 144 entries and the
registry of its actions, and refuses anything else (``PolicyError``). Selection is deterministic (epsilon = 0):
the entry's action when the controller currently supports it, else the entry's fallback action when supported,
else No-op. This is deployment-time action masking: the training agent, its nine-action selection and its
update are unchanged (D-110), and no unsupported action is ever submitted.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import FrozenSet, Iterable, Optional, Tuple

from ai_core.observations.encoder import N_STATES, encoding_spec
from ai_core.rl.actions import REGISTRY

FORMAT, VERSION = "cdp-policy-table", "cdp-policy-table-v1"
DEFAULT_POLICY_PATH = Path(__file__).resolve().parents[2] / "deploy" / "policy" / "rb2_policy_table.json"
MAX_POLICY_BYTES = 4 * 1024 * 1024
NO_OP_ACTION_ID = 0                     # D-103 action 0
SOURCE_TABLE, SOURCE_FALLBACK, SOURCE_MASKED_NO_OP = "table", "fallback_masked", "no_op_masked"


class PolicyError(ValueError):
    """The policy document is missing, altered or incompatible."""


def canonical_sha256(obj) -> str:
    data = json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False).encode("ascii")
    return hashlib.sha256(data).hexdigest()


@dataclass(frozen=True)
class Selection:
    state_id: int
    table_action: int
    action_id: int
    source: str

    @property
    def masked(self) -> bool:
        return self.action_id != self.table_action


class LivePolicy:
    def __init__(self, doc: dict, path: Optional[Path] = None):
        self.doc = doc
        self.path = path
        self.policy_id: str = doc["policy_id"]
        self.sha256: str = doc["sha256"]
        self._actions: Tuple[int, ...] = tuple(e["action_id"] for e in doc["entries"])
        self._fallbacks: Tuple[int, ...] = tuple(e.get("fallback_action", NO_OP_ACTION_ID) for e in doc["entries"])

    @classmethod
    def load(cls, path=None) -> "LivePolicy":
        path = Path(path) if path is not None else DEFAULT_POLICY_PATH
        try:
            raw = path.read_bytes()
        except OSError as e:
            raise PolicyError(f"cannot read the policy table {path}: {type(e).__name__}") from None
        if len(raw) > MAX_POLICY_BYTES:
            raise PolicyError("policy table too large")
        try:
            doc = json.loads(raw.decode("ascii"))
        except (UnicodeDecodeError, ValueError):
            raise PolicyError("policy table is not canonical ASCII JSON") from None
        cls.validate(doc)
        return cls(doc, path)

    @staticmethod
    def validate(doc) -> None:
        if not isinstance(doc, dict) or doc.get("format") != FORMAT or doc.get("version") != VERSION:
            raise PolicyError("not a cdp-policy-table-v1 document")
        if doc.get("sha256") != canonical_sha256({k: v for k, v in doc.items() if k != "sha256"}):
            raise PolicyError("policy table SHA-256 mismatch (altered after it was built)")
        if not isinstance(doc.get("policy_id"), str) or not doc["policy_id"]:
            raise PolicyError("policy_id missing")
        if doc.get("state_encoding") != encoding_spec():
            raise PolicyError("policy table was built for a different state encoding")
        if doc.get("actions") != REGISTRY.snapshot():
            raise PolicyError("policy table was built for a different action registry")
        entries = doc.get("entries")
        if not isinstance(entries, list) or len(entries) != N_STATES:
            raise PolicyError(f"policy table must have {N_STATES} entries")
        for i, e in enumerate(entries):
            if not isinstance(e, dict) or e.get("state_id") != i:
                raise PolicyError(f"entry {i} is out of order")
            for key in ("action_id", "fallback_action"):
                v = e.get(key, NO_OP_ACTION_ID if key == "fallback_action" else None)
                if not (isinstance(v, int) and not isinstance(v, bool) and 0 <= v < len(REGISTRY)):
                    raise PolicyError(f"entry {i}: invalid {key}")

    def select(self, state_id: int, supported_actions: Iterable[int]) -> Selection:
        if not (isinstance(state_id, int) and not isinstance(state_id, bool) and 0 <= state_id < N_STATES):
            raise PolicyError("state_id out of range")
        allowed: FrozenSet[int] = frozenset(supported_actions) | {NO_OP_ACTION_ID}
        table = self._actions[state_id]
        if table in allowed:
            return Selection(state_id, table, table, SOURCE_TABLE)
        fb = self._fallbacks[state_id]
        if fb in allowed:
            return Selection(state_id, table, fb, SOURCE_FALLBACK)
        return Selection(state_id, table, NO_OP_ACTION_ID, SOURCE_MASKED_NO_OP)

    def describe(self) -> dict:
        return {"policy_id": self.policy_id, "sha256": self.sha256, "path": str(self.path) if self.path else None,
                "policy_source": self.doc.get("policy_source"), "summary": self.doc.get("summary")}
