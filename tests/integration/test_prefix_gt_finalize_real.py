"""REAL-DATA run of the prefix ground-truth finalization (scripts/prefix_gt/finalize.py).

Reads the git-ignored private inputs (both pass outputs, the adjudicated review workbook, work items, key map,
payload table, guideline, manifest, sampling report, DECISIONS.md) and writes ONLY to pytest's tmp_path, never
to private/final_gt/. SKIPS when the private inputs are absent; a skip is not a pass. Standard library only.
"""
import json

import pytest

from scripts.prefix_gt import finalize as F
from scripts.prefix_gt import gt

PRIVATE = gt.PRIVATE
pytestmark = pytest.mark.skipif(not all((PRIVATE / n).is_file() for n in F.INPUT_FILES.values()),
                                reason="private prefix ground-truth inputs absent")

# The inputs the 2026-11-10 finalization was run on. Exact counts are asserted only for these bytes; with any
# other workbook or pass file, only the invariants are checked.
PINNED = {"workbook": "9e57706a2fb9f3184722c8b56f0fcddab7c806fa777b65dece208dca88a00f3a",
          "pass_a": "34e4d22590c8026e0609badfc3578e5f5d822e761b854923ff0e0c6180e747b0",
          "pass_b": "009179daabbcf52bf68183dbb4c14f8c8d944a4ea6f5e6667fa1184a769fcc68"}


@pytest.fixture(scope="module")
def run(tmp_path_factory):
    out = tmp_path_factory.mktemp("final_gt")
    before = {k: gt.sha256_file(PRIVATE / n) for k, n in F.INPUT_FILES.items()}
    s = F.build(PRIVATE, out)
    after = {k: gt.sha256_file(PRIVATE / n) for k, n in F.INPUT_FILES.items()}
    return s, out, before, after


def test_sources_unchanged_and_outputs_verify(run):
    s, out, before, after = run
    assert before == after and s["inputs_unchanged"]
    ok, res = F.verify(PRIVATE, out)
    assert ok, {k: v for k, v in res.items() if v.startswith("FAIL")}


def test_guideline_and_pass_integrity(run):
    s, *_ = run
    for name in ("guideline_sha256_matches_approval", "sampling_report_sha256_matches_approval",
                 "approved_cron_rules_in_guideline", "work_items_sha256_matches_manifest",
                 "key_map_sha256_matches_manifest", "payloads_sha256_matches_manifest",
                 "pass_a_structure_and_validation", "pass_b_structure_and_validation", "workbook_queue_columns",
                 "key_map_split_matches_sessions_csv", "status_precedence_decision_recorded"):
        assert s["checks"][name]["passed"], (name, s["checks"][name])


def test_invariants_of_the_ground_truth(run):
    s, out, *_ = run
    adj = gt.read_jsonl(out / "human_adjudication.jsonl")
    gtr = gt.read_jsonl(out / "prefix_ground_truth.jsonl")
    assert len(adj) == s["counts"]["total_unique_prefixes"] == 645
    assert all(r["human_decision"] in ("accept", "correct") for r in gtr)
    assert not [a for a in adj if a["resolution_status"] == F.NOT_REVIEWED and a["in_ground_truth"]]
    assert all(set(r["labels"]) <= set(gt.LABELS) for r in gtr)
    assert s["readiness"] != "READY" or not [a for a in adj if not a["in_ground_truth"]
                                             and a["resolution_status"] != F.EXCLUDED_AMBIGUOUS]
    text = (out / "prefix_ground_truth.jsonl").read_text() + (out / "human_adjudication.jsonl").read_text()
    key_map = json.loads((PRIVATE / "key_map.json").read_text())
    assert "session_id" not in text
    assert not [v["session_id"] for v in key_map.values() if f'"{v["session_id"]}"' in text]


def test_pinned_counts_for_the_2026_11_10_inputs(run):
    s, out, *_ = run
    if any(s["input_sha256"][k] != h for k, h in PINNED.items()):
        pytest.skip("inputs differ from the pinned 2026-11-10 files; only invariants apply")
    c = s["counts"]
    assert s["readiness"] == "PARTIALLY_READY"
    assert (c["in_review_queue"], c["accept_decisions_recorded"], c["needs_further_review"], c["not_reviewed"],
            c["status_rule_conflicts"], c["mandatory_review_not_documented"], c["invalid_decisions"],
            c["final_ground_truth"]) == (370, 166, 204, 275, 0, 12, 0, 154)
    adj = {a["prefix_id"]: a for a in gt.read_jsonl(out / "human_adjudication.jsonl")}
    cron = sorted(f"{k}@{n}" for k in ("K009", "K015", "K035", "K103") for n in (10, 15, 18))
    assert sorted(p for p, a in adj.items() if a["resolution_status"] == F.UNRESOLVED_MANDATORY) == cron
    for pid in cron:                                   # D-079: LABELED, PER-01 still suspicious, flag kept, excluded
        a = adj[pid]
        assert a["recomputed_status"] == "LABELED" and a["status_instruction"] == "LABELED"
        assert a["final_label_strengths"] == {"Discovery": "confirmed", "Persistence": "suspicious"}
        assert a["mandatory_review"] == gt.MANDATORY_REVIEW_CRON and not a["in_ground_truth"]
        assert a["pass_a"]["status"] == a["pass_b"]["status"] == "SUSPICIOUS_ONLY"   # sources untouched
    assert not s["checks"]["workbook_audited_supplied_pass_b"]["passed"]          # supplied pass B was edited
    assert s["workbook"]["command_diff_positions"]["not_in_workbook"] == ["K041#34"]
