"""Phase 10 UNIT tests for the offline prefix-evaluation library (scripts/phase10/prefix_eval.py).

They use synthetic sessions and a FAKE router - no dataset, no model. Real-artifact checks are in
tests/integration/test_phase10_real.py. Needs numpy (scikit-learn for the split test)."""
import json
from pathlib import Path

import pytest

np = pytest.importorskip("numpy")

from ai_core.classifier import LABELS, ClassificationMetadata  # noqa: E402
from ai_core.classifier.result import FallbackReason, InputError, FailureCategory, build_failed_result  # noqa: E402
from ai_core.classifier.result import build_fallback_result, build_model_result  # noqa: E402
from ai_core.sessions.fullsession import build_full_session, raw_session_string  # noqa: E402
from scripts.phase10 import prefix_eval as P  # noqa: E402
from tests.classifier_fakes import prediction  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
CFG = P.load_config(ROOT / "scripts/phase10/config.json")
RAW = raw_session_string(["uname -a", "cat /proc/cpuinfo | grep name", "   ", "crontab -l", "chmod +x ./a",
                          "./a", "w", "free -m", "ls", "top", "which ls", "nproc"])   # 11 counted commands


def _contains_key(obj, words):
    if isinstance(obj, dict):
        return any(any(w in str(k).lower() for w in words) or _contains_key(v, words) for k, v in obj.items())
    if isinstance(obj, list):
        return any(_contains_key(v, words) for v in obj)
    return False


# ---- 1, 2, 6: cumulative prefixes, short sessions, preprocessing parity --------------------------------
def test_prefixes_are_cumulative_and_keep_original_order():
    cmds = P.split_commands(RAW)
    assert P.prefix_commands(cmds, 1) == ["uname -a"]
    assert P.prefix_commands(cmds, 3) == ["uname -a", "cat /proc/cpuinfo | grep name", "   ", "crontab -l"]
    p5 = P.prefix_commands(cmds, 5)
    assert p5 == cmds[:6] and p5[-1] == "./a"                    # whole history, never just the last commands


def test_whitespace_commands_do_not_count_but_stay_in_the_text():
    cmds = P.split_commands(RAW)
    assert len(P.nonempty_positions(cmds)) == 11 and len(cmds) == 12


def test_sessions_shorter_than_a_checkpoint_are_unavailable_not_padded():
    cmds = P.split_commands(RAW)
    assert P.prefix_commands(cmds, 11) == cmds and P.prefix_commands(cmds, 12) is None
    recs = P.build_prefix_records(0, "s0", "val", RAW, CFG["prefix_lengths"])
    assert [r.prefix for r in recs] == [1, 3, 5, 10, P.FULL]          # 15, 20, 25 unavailable for 11 commands
    assert all(r.n_commands_session == 11 for r in recs)


def test_prefix_text_uses_the_deployed_training_preprocessing():
    cmds = P.split_commands(RAW)
    assert P.split_commands(raw_session_string(cmds)) == cmds        # exact inverse of the Phase 7 raw format
    recs = {r.prefix: r for r in P.build_prefix_records(0, "s0", "val", RAW, CFG["prefix_lengths"])}
    assert recs[5].text == build_full_session(P.prefix_commands(cmds, 5))
    assert recs[P.FULL].text == build_full_session(cmds)
    # 10 of 11 commands: the 11th ('nproc') is not in the prefix, so it is a strict prefix of the full text
    assert recs[10].text == recs[P.FULL].text[: len(recs[10].text)] and not recs[10].equals_full_text
    assert recs[P.FULL].text.endswith(" nproc") and not recs[10].text.endswith("nproc")
    assert recs[P.FULL].text.startswith(recs[1].text) and not recs[1].equals_full_text
    assert recs[5].text_fingerprint == P.text_fingerprint(recs[5].text)


def test_public_records_never_carry_session_text():
    recs = P.build_prefix_records(0, "s0", "val", RAW, CFG["prefix_lengths"])
    for r in recs:
        d = r.public()
        assert "text" not in d and "uname" not in json.dumps(d)


def test_malformed_raw_session_is_rejected():
    with pytest.raises(ValueError):
        P.split_commands("uname -a ; ls")
    with pytest.raises(ValueError):
        P.prefix_commands(["a"], 0)


# ---- 3, 14: determinism and reproducibility -------------------------------------------------------
def test_prefix_generation_is_deterministic():
    a = [r.public() for r in P.build_prefix_records(3, "s3", "test", RAW, CFG["prefix_lengths"])]
    b = [r.public() for r in P.build_prefix_records(3, "s3", "test", RAW, CFG["prefix_lengths"])]
    assert a == b


def _synthetic(n=400, seed=0):
    rng = np.random.default_rng(seed)
    labels = (rng.random((n, 7)) < 0.3).astype(np.int64)
    labels[::50, LABELS.index("Impact")] = 1
    seqs = {i: f"seq{i % 37}" for i in range(n)}
    return labels, seqs


def test_sample_selection_is_deterministic_and_keeps_every_rare_label_session():
    labels, seqs = _synthetic()
    rows = list(range(0, 400, 2))
    cfg = dict(CFG["sample"], uniform_random=50, per_sequence_cap=2)
    a = P.select_sample(rows, seqs, labels, {"seq1", "seq2"}, cfg)
    b = P.select_sample(rows, seqs, labels, {"seq1", "seq2"}, cfg)
    assert a == b and set(a) <= set(rows)                              # only rows of this split
    for lab in cfg["rare_labels"]:
        li = LABELS.index(lab)
        assert {r for r in rows if labels[r, li]} <= {r for r, s in a.items() if f"rare_label:{lab}" in s}
    assert all("unseen_sequence" in a[r] for r in rows if seqs[r] not in {"seq1", "seq2"})


def test_split_reconstruction_is_reproducible_and_disjoint():
    pytest.importorskip("sklearn")
    s1 = P.reconstruct_split(1000, CFG["split"])
    s2 = P.reconstruct_split(1000, CFG["split"])
    assert all((s1[k] == s2[k]).all() for k in s1)
    assert (len(s1["train"]), len(s1["val"]), len(s1["test"])) == (600, 200, 200)
    P.assert_disjoint(s1, session_ids=[f"id{i}" for i in range(1000)])


# ---- 4, 5: split isolation ------------------------------------------------------------------------
def test_overlapping_rows_or_session_ids_are_detected():
    with pytest.raises(AssertionError):
        P.assert_disjoint({"train": np.array([1, 2]), "test": np.array([2, 3])})
    ids = ["a", "b", "a"]                                               # same session id on two rows
    with pytest.raises(AssertionError):
        P.assert_disjoint({"train": np.array([0]), "test": np.array([2])}, session_ids=ids)


def test_all_prefixes_of_a_session_stay_in_its_split():
    recs = P.build_prefix_records(7, "s7", "val", RAW, CFG["prefix_lengths"])
    assert {r.split for r in recs} == {"val"} and {r.row for r in recs} == {7}


# ---- 7: label order -------------------------------------------------------------------------------
def test_scores_are_mapped_by_label_name_not_position():
    scores = {l: i / 10 for i, l in enumerate(LABELS)}
    reversed_scores = dict(reversed(list(scores.items())))
    assert P.scores_to_array(reversed_scores) == [i / 10 for i in range(7)]
    with pytest.raises(ValueError):
        P.scores_to_array({l: 0.1 for l in LABELS[:6]})


# ---- 8, 10: classification metrics and the ground-truth guard --------------------------------------
def test_multilabel_metrics_on_a_known_fixture():
    t = np.zeros((4, 7), dtype=int)
    p = np.zeros((4, 7), dtype=int)
    d, h, x = LABELS.index("Discovery"), LABELS.index("Harmless"), LABELS.index("Execution")
    t[:, d] = [1, 1, 1, 0]; p[:, d] = [1, 1, 0, 1]                      # tp 2, fp 1, fn 1
    t[:, h] = [1, 0, 0, 0]; p[:, h] = [1, 1, 0, 0]                      # tp 1, fp 1
    p[:, x] = [0, 0, 0, 0]
    m = P.multilabel_metrics(t, p, ground_truth_kind="full_session_labels_on_full_session", prefixes=[P.FULL] * 4)
    pd = m["per_label"]["Discovery"]
    assert (pd["tp"], pd["fp"], pd["fn"], pd["support"]) == (2, 1, 1, 3)
    assert pd["precision"] == pytest.approx(2 / 3) and pd["recall"] == pytest.approx(2 / 3) and pd["f1"] == pytest.approx(2 / 3)
    assert m["micro_f1"] == pytest.approx(2 * (3 / 5) * (3 / 4) / (3 / 5 + 3 / 4))
    assert m["macro_f1_over_labels_with_support"] == pytest.approx((2 / 3 + 2 / 3) / 2)
    assert m["harmless_false_positives"] == {**m["harmless_false_positives"], "count": 1, "denominator": 3}
    assert m["per_label"]["Execution"]["precision"] is None and m["per_label"]["Execution"]["recall"] is None
    assert m["predicted_label_count_distribution"] == {"0": 1, "1": 1, "2": 2}


def test_full_session_labels_cannot_score_incomplete_prefixes():
    t = np.zeros((2, 7), dtype=int)
    with pytest.raises(P.GroundTruthError):
        P.multilabel_metrics(t, t, ground_truth_kind="full_session_labels_on_full_session", prefixes=[5, P.FULL])
    with pytest.raises(P.GroundTruthError):
        P.multilabel_metrics(t, t, ground_truth_kind="whatever", prefixes=[P.FULL, P.FULL])
    # a prefix that IS the whole session may be scored with the session's labels
    P.multilabel_metrics(t, t, ground_truth_kind="full_session_labels_on_full_session", prefixes=[5, P.FULL],
                         equals_full=[True, True])
    P.multilabel_metrics(t, t, ground_truth_kind="prefix_annotations", prefixes=[5, 1])


# ---- 9: stability is never presented as accuracy ----------------------------------------------------
def test_stability_metrics_are_labelled_as_agreement_not_accuracy():
    a = np.zeros((3, 7), dtype=int); b = np.zeros((3, 7), dtype=int)
    d, pi = LABELS.index("Discovery"), LABELS.index("Persistence")
    a[:, d] = [1, 1, 0]; b[:, d] = [1, 1, 1]
    b[:, pi] = [0, 1, 0]
    s = P.stability_metrics(a, b)
    assert s["metric_kind"] == "prefix_full_session_agreement" and s["is_accuracy"] is False
    assert s["exact_set_agreement"] == pytest.approx(1 / 3)
    assert s["per_label"]["Discovery"]["agreement"] == pytest.approx(2 / 3)
    assert s["per_label"]["Persistence"]["appears_only_in_full"] == 1
    assert not _contains_key(s, ("precision", "recall", "f1", "accuracy\"")) and "accuracy" not in {k for k in s}


def test_campaign_weighting_gives_each_campaign_equal_weight():
    w = P.campaign_weights(["a", "a", "a", "b"])
    a = np.zeros((4, 7), dtype=int); b = np.zeros((4, 7), dtype=int)
    b[3, 0] = 1                                                       # the single 'b' session disagrees
    assert P.stability_metrics(a, b)["exact_set_agreement"] == pytest.approx(0.75)
    assert P.stability_metrics(a, b, weights=w)["exact_set_agreement"] == pytest.approx(0.5)


# ---- 11: rare-label support is reported -------------------------------------------------------------
def test_labels_without_support_are_listed_not_hidden():
    t = np.zeros((3, 7), dtype=int); t[:, LABELS.index("Discovery")] = 1
    m = P.multilabel_metrics(t, t, ground_truth_kind="full_session_labels_on_full_session", prefixes=[P.FULL] * 3)
    assert set(m["labels_without_support"]) == set(LABELS) - {"Discovery"}
    assert all(m["per_label"][l]["support"] == 0 for l in m["labels_without_support"])
    assert m["per_label"]["Impact"]["f1"] is None


# ---- 12: cold start vs warm latency ------------------------------------------------------------------
def test_latency_recorder_separates_cold_start_from_warm_samples():
    rec = P.LatencyRecorder(warmup_calls=2)
    rec.record_cold_start(4.2)
    with pytest.raises(RuntimeError):
        rec.record_cold_start(1.0)
    with pytest.raises(RuntimeError):
        rec.record("k5", "router_ms", 10.0)                           # before warm-up completes
    rec.record_warmup_call(); rec.record_warmup_call()
    for v in (10.0, 20.0, 30.0):
        rec.record("k5", "router_ms", v)
    s = rec.summary()
    assert s["cold_start_s"] == 4.2 and s["warm"]["k5"]["router_ms"]["p50"] == 20.0 and s["warm"]["k5"]["router_ms"]["n"] == 3


# ---- 13: failures are recorded, never dropped ----------------------------------------------------------
class FakeRouter:
    """Model result for most texts, fallback / invalid-input / exception for marked ones."""

    def classify(self, session_id, text, md):
        if "boom" in text:
            raise RuntimeError("harness failure")
        if "cron" in text:
            return build_fallback_result(session_id=session_id, metadata=md, reason=FallbackReason.INFERENCE_TIMEOUT,
                                         rule_evidence=(), rule_set_version="cdp-rules-v1@sha256:0", latency_ms=1.0)
        if not text.strip():
            return build_failed_result(session_id=session_id, metadata=md, category=FailureCategory.INVALID_INPUT,
                                       failure_detail=InputError.TEXT_EMPTY.value, latency_ms=0.1)
        p = prediction({"Discovery": 0.9}, model_version="stub@v0")
        return build_model_result(session_id=session_id, metadata=md, prediction=p, latency_ms=5.0)


def test_every_record_produces_a_row_including_failures_and_fallbacks():
    recs = [P.PrefixRecord(i, f"s{i}", "val", 1, 1, 1, 0, P.text_fingerprint(t), len(t), False, t)
            for i, t in enumerate(["uname", "crontab", "", "boom", "uname"])]
    cache = {}
    rows = P.classify_records(recs, FakeRouter(), lambda r: ClassificationMetadata(r.n_commands_prefix, "section0-v1"), cache)
    assert len(rows) == 5
    assert [r["status"] for r in rows] == ["ok", "uncertain", "failed", "harness_error", "ok"]
    assert rows[1]["method"] == "rule_fallback" and rows[1]["fallback_reason"] == "inference_timeout"
    assert rows[2]["failure_detail"] == "text_empty" and rows[3]["failure_detail"] == "RuntimeError"
    assert rows[4]["cached"] is True and rows[4]["router_latency_ms"] is None and rows[0]["cached"] is False
    assert rows[0]["scores"][LABELS.index("Discovery")] == pytest.approx(0.9)
    assert [P.is_model_result(r) for r in rows] == [True, False, False, False, True]


def test_identical_input_flag():
    assert P.model_input_identical_to_full({"equals_full_text": True, "input_truncated": False})
    assert P.model_input_identical_to_full({"equals_full_text": False, "input_truncated": True})
    assert not P.model_input_identical_to_full({"equals_full_text": False, "input_truncated": False})


# ---- policies and the pre-registered selection rule -------------------------------------------------
def test_policy_checkpoints_and_simulation():
    assert P.policy_checkpoints(23, 5, 5) == [5, 10, 15, 20]
    assert P.policy_checkpoints(9, 10, 5) == []
    preds = {5: ("Discovery",), 10: ("Discovery", "Persistence"), 15: ("Discovery", "Persistence"),
             20: ("Discovery", "Persistence"), P.FULL: ("Discovery", "Persistence")}
    a = P.simulate_policy(23, preds, 5, 5)
    assert a == {"classified_before_close": True, "first_checkpoint": 5, "inferences_including_close": 5,
                 "evaluated_checkpoints": [5, 10, 15, 20], "first_matches_final": False,
                 "flips_between_evaluated_checkpoints": 1}
    c = P.simulate_policy(12, {P.FULL: ("Discovery",)}, 15, 5)
    assert c["classified_before_close"] is False and c["first_checkpoint"] is None and c["inferences_including_close"] == 1


def _stab(exact, per):
    return {"exact_set_agreement": exact,
            "per_label": {l: {"agreement": per.get(l, 1.0), "full_positive_count": 100} for l in LABELS}}


def test_selection_rule_picks_the_earliest_passing_candidate_and_explains_failures():
    rule = CFG["selection_rule"]
    stab = {5: _stab(0.80, {}), 10: _stab(0.93, {"Execution": 0.94}), 15: _stab(0.95, {})}
    d = P.apply_selection_rule(stab, {5: 100.0, 10: 110.0, 15: 120.0}, rule)
    assert d["selected_start"] == 15 and d["outcome"] == "start_at_15"
    assert not d["verdicts"]["5"]["passes"] and "exact-set agreement" in d["verdicts"]["5"]["reasons"][0]
    assert any("Execution" in r for r in d["verdicts"]["10"]["reasons"])
    none = P.apply_selection_rule(stab, {5: 100.0, 10: 110.0, 15: 2500.0}, rule)
    assert none["selected_start"] is None and none["outcome"] == "no_candidate_passed"


def test_rare_labels_below_min_positives_do_not_veto_but_are_still_reported():
    rule = CFG["selection_rule"]
    st = _stab(0.95, {})
    st["per_label"]["Impact"] = {"agreement": 0.10, "full_positive_count": 2}
    d = P.apply_selection_rule({5: st, 10: st, 15: st}, {5: 1.0, 10: 1.0, 15: 1.0}, rule)
    assert d["selected_start"] == 5


def test_config_is_valid_and_hash_is_stable():
    assert CFG["required_prefix_lengths"] == [1, 3, 5, 10, 15] and CFG["threshold"] == 0.5
    assert P.config_hash(CFG) == P.config_hash(json.loads(json.dumps(CFG)))
