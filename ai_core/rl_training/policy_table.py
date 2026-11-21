"""Phase 13A (D-137, D-142, spec §13.1, §8.2): the frozen policy table ``cdp-policy-table-v1``.

144 entries derived deterministically from a Q-table and its visit counts:

* **covered** state (spec §11.5): at least ``n_min`` visits, and each supported action {0, 1, 2, 8} at least
  ``k_min`` times. The entry is the greedy action among the supported actions; ties prefer the fallback
  action if it is tied, otherwise the lowest ID. If the greedy action over all nine is unsupported, the
  entry is still supported and the state is flagged ``unsupported_greedy_anomaly`` (a diagnostic).
* **uncovered or unreachable** state: fallback ``cdp-fallback-v1``: ``SAFE_BASELINE`` (1) when behavioural
  risk is RISKY, otherwise No-op (0).

Each entry records the action, its source (``learned`` | ``fallback``), visits, the Q-row, the top-two
margin among supported actions and the reason. The coverage thresholds are recorded in the table: N_min
and k are *proposed* (100 and 30, spec §11.5) and frozen only at G3, so tables derived before G3 carry
``"coverage_status": "provisional"``. This is a deployment rule, not action masking: the agent, its
nine-action selection and its update are unchanged (D-110).
"""
from __future__ import annotations

from typing import Optional

from ai_core.observations.encoder import N_STATES, decode, encoding_spec
from ai_core.observations.features import BehavioralRisk
from ai_core.rl.actions import REGISTRY

from .canonical import canonical_bytes, sha256_bytes, sha256_json
from .support import SUPPORTED_ACTIONS

FORMAT = "cdp-policy-table"
VERSION = "cdp-policy-table-v1"
FALLBACK_ID = "cdp-fallback-v1"
TIE_RULE = "supported-greedy; ties prefer the fallback action, then the lowest ID"
PROPOSED_N_MIN, PROPOSED_K_MIN = 100, 30          # spec §11.5, proposed; frozen at G3


def fallback_action(state_id: int) -> int:
    return 1 if decode(state_id).behavioral_risk is BehavioralRisk.RISKY else 0


def table_content_sha256(values, visits) -> str:
    return sha256_json({"q_values": values, "visit_counts": visits})


def derive(table, *, n_min: int = PROPOSED_N_MIN, k_min: int = PROPOSED_K_MIN,
           coverage_status: str = "provisional", qtable_payload_sha256: Optional[str] = None,
           shield: Optional[str] = None) -> dict:
    """``shield`` (13B, D-210: ``cdp-shield-v1``) deploys ``SAFE_BASELINE`` in every RISKY state, covered or not."""
    values, visits = table.values_copy(), table.visits_copy()
    entries = []
    for s in range(N_STATES):
        row, vis = values[s], visits[s]
        total = sum(vis)
        fb = fallback_action(s)
        covered = total >= n_min and all(vis[a] >= k_min for a in SUPPORTED_ACTIONS)
        entry = {"state_id": s, "visits": total, "visits_by_action": list(vis), "q_row": list(row),
                 "fallback_action": fb}
        if covered:
            best = max(row[a] for a in SUPPORTED_ACTIONS)
            ties = [a for a in SUPPORTED_ACTIONS if row[a] == best]
            action = 1 if shield and fb == 1 else (fb if fb in ties else min(ties))
            ordered = sorted((row[a] for a in SUPPORTED_ACTIONS), reverse=True)
            entry.update(action_id=action, source="learned", reason="covered", margin=ordered[0] - ordered[1],
                         unsupported_greedy_anomaly=max(row) > best)
        else:
            entry.update(action_id=fb, source="fallback", reason="unvisited" if total == 0 else "uncovered",
                         margin=None, unsupported_greedy_anomaly=False)
        entries.append(entry)
    doc = {"format": FORMAT, "version": VERSION, "fallback": FALLBACK_ID, "tie_rule": TIE_RULE,
           "supported_actions": list(SUPPORTED_ACTIONS), "state_encoding": encoding_spec(),
           "actions": REGISTRY.snapshot(), "coverage": {"n_min": n_min, "k_min": k_min, "status": coverage_status},
           "table_content_sha256": table_content_sha256(values, visits), "qtable_payload_sha256": qtable_payload_sha256,
           "summary": {"learned": sum(e["source"] == "learned" for e in entries),
                       "fallback": sum(e["source"] == "fallback" for e in entries),
                       "unsupported_greedy_anomalies": sum(e["unsupported_greedy_anomaly"] for e in entries)},
           "entries": entries}
    if shield:
        doc["shield"] = shield
    doc["sha256"] = sha256_json({k: v for k, v in doc.items() if k != "sha256"})
    return doc


def serialize(doc: dict) -> bytes:
    return canonical_bytes(doc) + b"\n"


def checksum_ok(doc: dict) -> bool:
    return isinstance(doc, dict) and doc.get("sha256") == sha256_bytes(canonical_bytes(
        {k: v for k, v in doc.items() if k != "sha256"}))
