"""Build the frozen live policy table (audit F-04, D-178).

    python3 scripts/remediation/build_live_policy.py                      # RB-2 -> deploy/policy/rb2_policy_table.json
    python3 scripts/remediation/build_live_policy.py --qtable PATH --out deploy/policy/rl_policy_table.json

The live orchestrator (``ai_core/orchestrator/policy.py``) never imports the offline training package: it loads
this document, checks its SHA-256 and structure, and masks every selection to the actions the controller has
verified at that moment. RB-2 (``cdp-myopic-v1``) is the acting policy because Phase 13A M4 found that no learned
table improved on it; a trained Q-table becomes a drop-in replacement through ``--qtable`` (spec 13.1 derivation,
``ai_core.rl_training.policy_table.derive``) once it is shown to add value.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from ai_core.observations.encoder import N_STATES, decode, encoding_spec  # noqa: E402
from ai_core.rl.actions import REGISTRY  # noqa: E402
from ai_core.rl_training.canonical import canonical_bytes, sha256_json  # noqa: E402
from ai_core.rl_training.policies import MYOPIC_ID, describe_myopic, myopic_table  # noqa: E402
from ai_core.rl_training.policy_table import FALLBACK_ID, fallback_action  # noqa: E402
from ai_core.rl_training.support import SUPPORTED_ACTIONS  # noqa: E402

FORMAT, VERSION = "cdp-policy-table", "cdp-policy-table-v1"


def rb2_document() -> dict:
    table = myopic_table()
    entries = []
    for s in range(N_STATES):
        f = decode(s)
        entries.append({"state_id": s, "action_id": table[(f.session_phase.value, f.behavioral_risk.value)],
                        "source": "rule", "reason": f"{MYOPIC_ID}:{f.session_phase.value}/{f.behavioral_risk.value}",
                        "fallback_action": fallback_action(s)})
    doc = {"format": FORMAT, "version": VERSION, "policy_id": "RB-2", "policy_source": MYOPIC_ID,
           "fallback": FALLBACK_ID, "supported_actions": list(SUPPORTED_ACTIONS), "state_encoding": encoding_spec(),
           "actions": REGISTRY.snapshot(), "derivation": describe_myopic(),
           "summary": {"rule": N_STATES, "learned": 0, "fallback": 0}, "entries": entries}
    doc["sha256"] = sha256_json({k: v for k, v in doc.items() if k != "sha256"})
    return doc


def qtable_document(path: Path) -> dict:
    from ai_core.rl.store import load_qtable
    from ai_core.rl_training.policy_table import derive
    stored = load_qtable(path)
    doc = derive(stored.table, coverage_status="provisional", qtable_payload_sha256=stored.sha256)
    doc = {k: v for k, v in doc.items() if k != "sha256"}
    doc["policy_id"], doc["policy_source"] = "RL", f"qtable:{path.name}"
    doc["sha256"] = sha256_json(doc)
    return doc


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--qtable", type=Path, help="derive from a saved cdp-qtable instead of RB-2")
    ap.add_argument("--out", type=Path, default=ROOT / "deploy/policy/rb2_policy_table.json")
    args = ap.parse_args(argv)
    doc = qtable_document(args.qtable) if args.qtable else rb2_document()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_bytes(canonical_bytes(doc) + b"\n")
    print(f"{args.out.relative_to(ROOT) if args.out.is_relative_to(ROOT) else args.out}: {doc['policy_id']} "
          f"sha256={doc['sha256']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
