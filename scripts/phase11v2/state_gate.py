"""Phase 11 v2 state gate (spec §3.3, AC11v2-5, OI-R1): reachability of ``cdp-adaptive-state-v1`` on replayed lab logs.

    python3 scripts/phase11v2/state_gate.py            # writes docs/phases/evidence/phase11v2_state_gate.json
    python3 scripts/phase11v2/state_gate.py --check    # exit 1 if the committed evidence differs from a fresh run

The Phase 13C simulator does not exist yet, so this measures what the sanitized Phase 5/6 lab capture
(``tests/fixtures/cowrie/phase5_6_sanitized.jsonl``) can show: it is replayed through real Phase 7 ingestion, one
committed batch per line (the most decision points live batching can produce), into the tracker in ``shadow`` mode
with every action permitted. Shadow mode submits nothing, so ``profile_family`` stays BASELINE and ``engaged`` stays
NO: the capture predates extension v3 and has no controller. Those two features, the visit distribution under a
learning policy and the coverage forecast for live budgets need the simulator. This is fixture reachability, never
live coverage. The output is deterministic (no timestamps), so ``--check`` can verify it.
"""
from __future__ import annotations

import argparse
import hashlib
import itertools
import json
import sys
import tempfile
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from ai_core.adaptive.agent import AdaptiveAgent  # noqa: E402
from ai_core.adaptive.state import FEATURES, N_STATES, STATE_VERSION  # noqa: E402
from ai_core.adaptive.tracker import TransitionTracker  # noqa: E402
from ai_core.normalizer.follower import LogFollower  # noqa: E402
from ai_core.persistence import connect, init_schema  # noqa: E402

FIXTURE = "tests/fixtures/cowrie/phase5_6_sanitized.jsonl"
EVIDENCE = ROOT / "docs/phases/evidence/phase11v2_state_gate.json"
CODE = ("ai_core/adaptive/features.py", "ai_core/adaptive/state.py", "ai_core/adaptive/decision_points.py",
        "ai_core/adaptive/tracker.py")
BEHAVIOUR = ("stage", "tempo", "last_reaction", "risk")
ALL = list(range(9))
HEALTH = {"mask": {"SAFE": ALL, "RISKY": ALL}, "mask_when_risk_unknown": ALL, "switch_limit": None}


def sha256(rel: str) -> str:
    return hashlib.sha256((ROOT / rel).read_bytes()).hexdigest()


def decisions_from_fixture() -> list:
    out = []
    with tempfile.TemporaryDirectory() as d:
        conn = connect(Path(d) / "gate.sqlite3")
        init_schema(conn)
        tr = TransitionTracker(AdaptiveAgent(), mode="shadow")

        def on_commit(session_ids):
            for sid in session_ids:
                rows = [dict(r) for r in conn.execute("SELECT * FROM events WHERE session_id=? ORDER BY "
                                                      "timestamp_us, file_seq, byte_offset_start", (sid,))]
                step = tr.step(sid, rows, health=HEALTH)
                if step.decision:
                    out.append(step.decision)

        LogFollower(conn, ROOT / FIXTURE, batch_lines=1, on_commit=on_commit).replay()
        conn.close()
    return out


def evidence(decisions: list) -> dict:
    domains = dict(FEATURES)
    states = Counter(d["state_id"] for d in decisions)
    combos = Counter(tuple(d["features"][f] for f in BEHAVIOUR) for d in decisions)
    sessions = {d["session_id"] for d in decisions}
    last = {d["session_id"]: d for d in decisions}                       # each session's final decision
    rules = Counter(r for d in last.values() for r in d["derivation"]["stage"]["rules"])
    impact_only = sum(1 for d in last.values() if d["features"]["stage"] == "POST"
                      and {r for r in d["derivation"]["stage"]["rules"] if r.startswith("S-PO")} == {"S-PO-IMPACT"})
    return {
        "gate": "Phase 11 v2 state gate (spec §3.3, AC11v2-5, OI-R1)",
        "evidence_label": "[IMPL] fixture replay; not [SIM], not [LAB], not live coverage",
        "state_version": STATE_VERSION,
        "source": {"fixture": FIXTURE, "fixture_sha256": sha256(FIXTURE), "batching": "one committed batch per line",
                   "mode": "shadow (nothing submitted; every action permitted)",
                   "code_sha256": {rel: sha256(rel) for rel in CODE}},
        "counts": {"sessions_with_decisions": len(sessions), "decisions": len(decisions),
                   "opening_decisions": sum(d["kind"] == "opening" for d in decisions),
                   "command_decisions": sum(d["kind"] == "command" for d in decisions)},
        "reachability": {
            "nominal_states": N_STATES, "distinct_states_visited": len(states),
            "visits_per_state": {str(k): v for k, v in sorted(states.items())},
            "behaviour_combinations_nominal": 3 * 3 * 3 * 2,
            "behaviour_combinations_visited": len(combos),
            "behaviour_visits": {"|".join(k): v for k, v in sorted(combos.items())},
            "behaviour_never_visited": sorted("|".join(c) for c in itertools.product(*(domains[f] for f in BEHAVIOUR))
                                              if c not in combos),
            "feature_value_visits": {f: {v: sum(d["features"][f] == v for d in decisions) for v in domains[f]}
                                     for f, _ in FEATURES},
        },
        "stage_rules": {"sessions_per_rule_at_their_last_decision": dict(sorted(rules.items())),
                        "sessions_post_only_via_destructive_indicator": impact_only},
        "not_measurable_without_the_simulator": [
            "profile_family (needs controller-confirmed profiles)",
            "engaged (needs extension v3 cdp.deception.* events)",
            "visit distribution under a learning policy",
            "coverage forecast for live budgets",
        ],
        "verdict": "PENDING",
        "verdict_reason": ("The simulator-based gate (Phase 13C) has not run. The fixture shows reachability of the "
                           "behaviour features only, on 13 short lab sessions. cdp-adaptive-state-v1 stays "
                           "provisional (D-254): no feature, cut-off or merge is frozen from this evidence."),
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args(argv)
    text = json.dumps(evidence(decisions_from_fixture()), indent=2, sort_keys=True) + "\n"
    if args.check:
        same = EVIDENCE.is_file() and EVIDENCE.read_text() == text
        print("evidence matches" if same else "evidence differs from a fresh run")
        return 0 if same else 1
    EVIDENCE.write_text(text)
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
