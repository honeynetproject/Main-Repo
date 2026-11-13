"""REAL regression checks for the D-086 options of scripts/phase10/gt_model_eval.py.

1. With no options, inference reproduces the saved original Step A predictions (RESCUED, validation).
2. With --checkpoint/--comparator, inference reproduces the 2026-11-13 candidate predictions and the session-phase
   figures recorded in the candidate evaluation note (candidate 0.897, RESCUED 0.733, rule fallback 0.907).
Validation only; writes only to tmp_path. SKIPS without torch, the private reference, the models or saved outputs.
"""
import json
import shutil

import pytest

pytest.importorskip("torch")
pytest.importorskip("transformers")
pytest.importorskip("sklearn")

from scripts.phase10 import gt_model_eval as ME  # noqa: E402

BASE = ME.DEFAULT_OUT / "predictions_validation.jsonl"
CAND_DIR = ME.PRIVATE / "model_evaluation_prefix_candidate"
CAND = ("../prefix_out/PREFIX_checkpoint.pth", "708946fa589bc5fe0e87ce16086225b680e8264cf06c884941e93350e43544b3")
HAVE = (ME.FINAL / "prefix_ground_truth.jsonl").is_file() and (ME.MODEL_DIR / ME.DEFAULT_CHECKPOINT).is_file() and BASE.is_file()
pytestmark = pytest.mark.skipif(not HAVE, reason="private reference, models or saved Step A predictions absent")


def _by_id(rows):
    return {r["prefix_id"]: r for r in rows}


def _same(a, b, tol=1e-5):
    a, b = _by_id(a), _by_id(b)
    assert set(a) == set(b)
    assert all(sorted(a[k]["predicted_labels"]) == sorted(b[k]["predicted_labels"]) for k in a)
    assert max(abs(a[k]["scores"][l] - b[k]["scores"][l]) for k in a for l in ME.LABELS) < tol


def test_default_run_reproduces_the_saved_step_a_predictions(tmp_path):
    try:
        ME.configure(out_dir=tmp_path)
        assert ME.is_default_run()
        refs, _ = ME.load_reference()
        out = ME.infer(refs)
        assert out["model_version"] == ME.expected_version(ME.DEFAULT_CHECKPOINT, ME.DEFAULT_SHA256)
        _same(ME.gt.read_jsonl(tmp_path / "predictions_validation.jsonl"), ME.gt.read_jsonl(BASE))
        assert (tmp_path / "predictions_validation_rules.jsonl").is_file()
    finally:
        ME.configure()


@pytest.mark.skipif(not ((ME.MODEL_DIR / CAND[0]).is_file() and (CAND_DIR / "predictions_validation.jsonl").is_file()),
                    reason="candidate checkpoint or its 2026-11-13 evaluation absent")
def test_candidate_options_reproduce_predictions_phase_figures_and_report(tmp_path):
    try:
        ME.configure(checkpoint=CAND[0], sha256=CAND[1], comparator=ME.DEFAULT_CHECKPOINT,
                     comparator_sha256=ME.DEFAULT_SHA256, out_dir=tmp_path)
        assert not ME.is_default_run()
        refs_list, _ = ME.load_reference()
        refs = _by_id(refs_list)
        ME.infer(refs_list)
        cand = ME.gt.read_jsonl(tmp_path / "predictions_validation.jsonl")
        comp = ME.gt.read_jsonl(tmp_path / "predictions_validation_comparator.jsonl")
        rules = ME.gt.read_jsonl(tmp_path / "predictions_validation_rules.jsonl")
        _same(cand, ME.gt.read_jsonl(CAND_DIR / "predictions_validation.jsonl"))
        _same(comp, ME.gt.read_jsonl(BASE))
        phase = {n: round(ME.phase_metrics(p, refs)["agreement_all"], 3) for n, p in
                 (("candidate", cand), ("rescued", comp), ("rules", rules))}
        assert phase == {"candidate": 0.897, "rescued": 0.733, "rules": 0.907}
        # report: the audit is model-independent, so the 2026-11-13 one is reused (an older file, older key names)
        shutil.copy(CAND_DIR / "leakage_audit.json", tmp_path / "leakage_audit.json")
        rep = ME.report()
        assert rep["recommendation"] == f"STEP A RULE PASSED — CHECKPOINT {CAND[0]}"
        m = json.loads((tmp_path / "validation_metrics.json").read_text())
        assert round(m["primary"]["micro"]["f1"], 3) == 0.902 and set(m["comparison"]) == {"comparator", "rules"}
        text = (tmp_path / "step_a_evaluation_report.md").read_text(encoding="utf-8")
        assert "existing DistilBERT" not in text and "Session phase (D-085)" in text
        # the baseline folder is never overwritten by another checkpoint
        ME.configure(checkpoint=CAND[0], sha256=CAND[1], out_dir=ME.DEFAULT_OUT)
        with pytest.raises(SystemExit, match="holds predictions of"):
            ME.guard_output(ME.DEFAULT_OUT / ME.pred_file("primary"), ME.expected_version(*CAND))
    finally:
        ME.configure()
