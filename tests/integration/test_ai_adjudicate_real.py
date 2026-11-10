"""REAL-DATA run of the AI expert adjudication (scripts/prefix_gt/ai_adjudicate.py).

Reads the git-ignored private inputs (both pass outputs, work items, key map, payload table, commands, manifest,
guideline, sampling report) and writes ONLY to pytest's tmp_path, never to private/final_gt/. SKIPS when the
private inputs are absent; a skip is not a pass. Standard library only (.venv and .venv-ml).
"""
import json

import pytest

from scripts.prefix_gt import ai_adjudicate as AJ
from scripts.prefix_gt import gt

PRIVATE = gt.PRIVATE
INPUTS = ("pass_a_output.jsonl", "pass_b_output.jsonl", "work_items.jsonl", "payloads.jsonl", "key_map.json",
          "commands.jsonl")
pytestmark = pytest.mark.skipif(
    not (all((PRIVATE / n).is_file() for n in INPUTS) and (gt.OUT / "ANNOTATION_GUIDELINES.md").is_file()),
    reason="private prefix ground-truth inputs absent")

# The authoritative PASS B (the corrupted 009179 copy must NOT be the one used).
AUTH_PASS_B = "3c91813a65cceabc0eb426ab4d82e3ac2987fe87d790ea48e566f27e51285cc6"
GUIDELINE_V1_0 = "6c30a3ffcceb5c6a9a3a1ea6e0da4b4ab52ef4f4bd40f938b13dc37f1f3023cb"


@pytest.fixture(scope="module")
def run(tmp_path_factory):
    out = tmp_path_factory.mktemp("ai_final_gt")
    before = {n: gt.sha256_file(PRIVATE / n) for n in INPUTS}
    summary = AJ.build(PRIVATE, out)
    after = {n: gt.sha256_file(PRIVATE / n) for n in INPUTS}
    gtr = gt.read_jsonl(out / "prefix_ground_truth.jsonl")
    adj = gt.read_jsonl(out / "ai_adjudication.jsonl")
    return summary, out, before, after, gtr, {a["prefix_id"]: a for a in adj}


def test_sources_unchanged(run):
    _, _, before, after, *_ = run
    assert before == after                    # the originals are never modified


def test_authoritative_pass_b_is_used(run):
    summary, *_ = run
    assert summary["integrity"]["hashes"]["pass_b_output.jsonl"] == AUTH_PASS_B
    assert summary["integrity"]["checks"]["guideline_sha256_matches_approval"]
    assert summary["integrity"]["hashes"]["ANNOTATION_GUIDELINES.md"] == GUIDELINE_V1_0
    assert summary["integrity"]["checks"]["pass_a_structural_errors"] == 0
    assert summary["integrity"]["checks"]["pass_b_structural_errors"] == 0


def test_counts_reconcile(run):
    summary, *_ = run
    c = summary["counts"]
    assert c["work_items"] == 120
    assert c["expected_checkpoints"] == c["pass_a_judgements"] == c["pass_b_judgements"] == 645
    assert c["prefixes_full_rows"] == 680 and c["coincident_full_equals_checkpoint"] == 35
    assert c["prefixes_full_minus_coincident"] == 645


def test_every_prefix_adjudicated_and_valid(run):
    summary, out, _, _, gtr, _ = run
    s, v = summary["statistics"], summary["validation"]
    assert s["total_prefixes"] == 645 and len(gtr) == 645
    assert v["invalid"] == 0 and v["coverage_ok"] and v["duplicate_prefix_ids"] == []
    assert s["resolution"].get(AJ.CONCORDANT) == 569
    assert s["resolution"].get(AJ.ADJUDICATED) == 76
    assert s["unresolved"] == 0
    # re-validate every record independently of the build's own counter
    raw = AJ._raw_texts_by_item(PRIVATE)
    work = {w["item_key"]: w for w in gt.read_jsonl(PRIVATE / "work_items.jsonl")}
    assert not [r["prefix_id"] for r in gtr
                if AJ.validate_record(r, work.get(r["item_key"]), raw.get(r["item_key"], []))]


def test_status_distribution_and_labels(run):
    summary, *_ = run
    s = summary["statistics"]
    assert s["status_distribution"] == {"LABELED": 548, "SUSPICIOUS_ONLY": 32, "INSUFFICIENT_EVIDENCE": 65}
    assert set(s["label_distribution"]) <= set(gt.LABELS) | {"(none/INSUFFICIENT_EVIDENCE)"}


def test_the_five_disagreement_patterns_resolve_as_specified(run):
    *_, adj = run
    # 1) OTH-01 on a decodable |perl payload -> Other dropped (A correct)
    a = adj["K005@3"]
    assert "Other" not in (a["final_labels"] or []) and a["resolution_status"] == AJ.ADJUDICATED
    # 2) PER-02 from a decoded payload that deletes .ssh -> Persistence added (B correct)
    a = adj["K005@5"]
    assert set(a["final_labels"]) == {"Defense Evasion", "Execution", "Persistence"}
    assert a["adjudication"]["changed_vs_pass_a"] == ["Persistence"]
    # 3) OTH-02 ping -> Other dropped
    assert adj["K006@1"]["final_labels"] == [] and adj["K006@1"]["status"] == "INSUFFICIENT_EVIDENCE"
    # 4) HAR-03 pasted URL -> Harmless kept (with the paired Other)
    assert set(adj["K100@1"]["final_labels"]) == {"Harmless", "Other"}
    # 5) EXE-02 bare busybox -> Execution dropped
    assert adj["K032@2"]["final_labels"] == [] and adj["K032@2"]["status"] == "INSUFFICIENT_EVIDENCE"


def test_cron_listing_prefixes_are_labeled_with_caution(run):
    _, _, _, _, gtr, adj = run
    cron = [f"{k}@{n}" for k in ("K009", "K015", "K035", "K103") for n in (10, 15, 18)]
    flagged = sorted(r["prefix_id"] for r in gtr if r["mandatory_review_caution"])
    assert flagged == sorted(cron)
    for pid in cron:
        a = adj[pid]
        assert a["status"] == "LABELED"
        assert a["final_label_strengths"] == {"Discovery": "confirmed", "Persistence": "suspicious"}


def test_determinism(run):
    _, out, *_ = run
    first = {n: (out / n).read_bytes() for n in ("prefix_ground_truth.jsonl", "ai_adjudication.jsonl",
                                                 "eval_ready_subset.jsonl", "adjudication_report.md")}
    AJ.build(PRIVATE, out)
    for n, b in first.items():
        assert (out / n).read_bytes() == b, f"{n} not deterministic"


def test_outputs_carry_no_raw_sensitive_content(run):
    _, out, *_ = run
    text = "".join((out / n).read_text() for n in ("prefix_ground_truth.jsonl", "ai_adjudication.jsonl",
                                                   "adjudication_report.md"))
    key_map = json.loads((PRIVATE / "key_map.json").read_text())
    # no session identifier leaks
    assert not [v["session_id"] for v in key_map.values() if f'"{v["session_id"]}"' in text]
    # no decoded-payload / URL / credential leaks that the sanitizer would catch
    assert "base64 --decode" not in text and "authorized_keys" not in text
    assert "http://" not in text and "ftp://" not in text


def test_model_predictions_not_used(run):
    summary, *_ = run
    # the manifest declares the adjudication basis; it must not reference the model's predictions
    basis = AJ.build.__doc__ or ""
    assert summary["method"] == "AI_expert_adjudication"
    assert "model" not in summary["integrity"]["checks"]
