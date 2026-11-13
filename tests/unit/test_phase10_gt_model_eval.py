"""UNIT tests for the Step A model evaluation (scripts/phase10/gt_model_eval.py).

Pure-Python parts only (metric arithmetic, masking, weighting, the recommendation gate, validation-only filtering,
the D-086 options, P1-P6 and the TEST gate). No model, no torch: runs in .venv and .venv-ml; the one numpy-based
test skips in the stdlib-only .venv. The real run is `python -m scripts.phase10.gt_model_eval all`.
"""
import pytest

from scripts.phase10 import gt_model_eval as ME

L = list(ME.LABELS)          # Defense Evasion, Discovery, Execution, Harmless, Impact, Other, Persistence


def row(*labels):
    return [l in labels for l in L]


def test_label_order_is_the_model_contract_order():
    assert tuple(L) == ("Defense Evasion", "Discovery", "Execution", "Harmless", "Impact", "Other", "Persistence")


def test_multilabel_counts_micro_exact_and_hamming():
    Y = [row("Discovery"), row("Discovery", "Persistence")]
    P = [row("Discovery", "Harmless"), row("Discovery")]
    m = ME.multilabel(Y, P)
    assert m["micro"]["tp"] == 2 and m["micro"]["fp"] == 1 and m["micro"]["fn"] == 1
    assert m["micro"]["precision"] == pytest.approx(2 / 3) and m["micro"]["recall"] == pytest.approx(2 / 3)
    assert m["exact_match_ratio"] == 0.0
    assert m["hamming_loss"] == pytest.approx(2 / 14)
    assert m["per_class"]["Harmless"]["fp"] == 1 and m["per_class"]["Persistence"]["fn"] == 1
    # macro is over labels with reference support only (Discovery, Persistence)
    assert m["macro_supported_labels"]["labels"] == ["Discovery", "Persistence"]


def test_mask_removes_cells_from_scoring_in_both_directions():
    Y = [row("Harmless")]
    P = [row()]                                          # model misses Harmless
    M = [[l != "Harmless" for l in L]]                   # Harmless cell masked (e.g. HAR-01-only support)
    m = ME.multilabel(Y, P, M)
    assert m["micro"]["fn"] == 0 and m["exact_match_ratio"] == 1.0
    P2 = [row("Harmless")]
    m2 = ME.multilabel([row()], P2, M)                   # a prediction on a masked cell is not a false positive
    assert m2["micro"]["fp"] == 0


def test_sensitivity_mask_only_masks_labels_resting_solely_on_contested_mappings():
    rec = {"eval_exclusions": [{"label": "Harmless", "only_supported_by": ["HAR-01"]},
                               {"label": "Persistence", "only_supported_by": ["PER-01"]}]}
    mask = ME.sensitivity_mask(rec)
    assert not mask[L.index("Harmless")] and not mask[L.index("Persistence")]
    assert all(mask[L.index(l)] for l in L if l not in ("Harmless", "Persistence"))
    assert all(ME.sensitivity_mask({"eval_exclusions": []}))


def test_weights_change_micro_figures():
    Y = [row("Discovery"), row("Discovery")]
    P = [row("Discovery"), row()]
    assert ME.multilabel(Y, P, w=[3.0, 1.0])["micro"]["recall"] == pytest.approx(0.75)


def test_campaign_weights_give_each_campaign_equal_mass():
    rows = [{"campaign_key": "a", "item_key": "K1"}, {"campaign_key": "a", "item_key": "K1"},
            {"campaign_key": "a", "item_key": "K2"}, {"campaign_key": "b", "item_key": "K3"}]
    w = ME.campaign_weights(rows)
    assert sum(w) == pytest.approx(len(rows))
    assert sum(w[:3]) == pytest.approx(w[3])             # campaign a (3 prefixes) == campaign b (1 prefix)
    assert w[0] + w[1] == pytest.approx(w[2])            # two sessions in campaign a weigh the same


def test_checkpoint_groups():
    assert ME.group_of(1, 40) == "k=1" and ME.group_of(15, 40) == "k=15"
    assert ME.group_of(40, 40) == "full (k=n>15)" and ME.group_of(5, 5) == "k=5"


def test_ref_matrix_and_empty_reference():
    assert ME.ref_matrix({"labels": ["Persistence", "Discovery"]}) == row("Discovery", "Persistence")
    assert ME.ref_matrix({"labels": []}) == row()


def _leak(**over):
    s = {"validation_sessions": 60, "in_train_partition": 0, "session_id_in_train": 0, "in_test_partition": 0,
         "saved_val_encoding_matches": 60}
    s.update(over)
    return {"summary": s, "split_reconstruction_matches_saved_labels": {"train": True, "val": True, "test": True}}


def _m(f1, lo, hi, n=10):
    return {"n_prefixes": n, "exact_match_ratio": f1, "micro": {"f1": f1}, "bootstrap": {"micro_f1": {"ci95": [lo, hi]}}}


def _res(early=(0.80, 0.70, 0.90), end=(0.82, 0.72, 0.92), unsupported_share=0.1):
    return {"primary": _m(0.8, 0.7, 0.9, 100), "per_checkpoint": {},
            "early_vs_session_end": {"early_k_le_5_excluding_session_end": _m(*early), "session_end": _m(*end)},
            "insufficient_evidence_analysis": {"with_any_predicted_label": 1, "n_prefixes": 10,
                                               "share_with_any_predicted_label": unsupported_share,
                                               "max_probability": {"median": 0.5}},
            "convention_diagnostic": {"reference_vs_dataset_label": {"micro": {"f1": 0.8}, "exact_match_ratio": 0.3},
                                      "model_vs_dataset_label": {"micro": {"f1": 0.9}, "exact_match_ratio": 0.5}}}


def test_recommendation_invalid_on_any_session_leakage_or_provenance_gap():
    assert ME.recommend(_res(), _leak(in_train_partition=1))[0].startswith("EVALUATION INVALID")
    assert ME.recommend(_res(), _leak(session_id_in_train=2))[0].startswith("EVALUATION INVALID")
    assert ME.recommend(_res(), _leak(saved_val_encoding_matches=59))[0].startswith("EVALUATION INVALID")


def test_recommendation_ready_when_no_degradation_and_few_unsupported_predictions():
    assert ME.recommend(_res(), _leak())[0] == "READY FOR PHASE 11 — EXISTING MODEL"


def test_recommendation_retraining_on_significant_early_degradation():
    # early-prefix interval entirely below the session-end interval on the same reference
    assert ME.recommend(_res(early=(0.55, 0.50, 0.60), end=(0.78, 0.70, 0.85)), _leak())[0] == \
        "RETRAINING REQUIRED BEFORE PHASE 11"


def test_recommendation_retraining_on_unsupported_predictions():
    assert ME.recommend(_res(unsupported_share=0.9), _leak())[0] == "RETRAINING REQUIRED BEFORE PHASE 11"


# ---- D-086: configuration, session-phase metrics, acceptance, the TEST gate -------------------------------------
def test_default_configuration_is_the_original_step_a():
    ME.configure()
    assert ME.is_default_run() and ME.CHECKPOINT == "RESCUED_checkpoint.pth" and ME.OUT == ME.DEFAULT_OUT
    assert ME.pred_file() == "predictions_validation.jsonl" and ME.EVAL_SPLIT == "validation"


def test_non_default_run_requires_an_out_dir_and_a_pinned_hash(tmp_path):
    try:
        with pytest.raises(SystemExit):
            ME.configure(checkpoint="x.pth", sha256="a" * 64)                  # no --out-dir
        with pytest.raises(SystemExit):
            ME.configure(checkpoint="x.pth", out_dir=tmp_path)                  # no --sha256
        with pytest.raises(SystemExit):
            ME.configure(checkpoint="x.pth", sha256="XYZ", out_dir=tmp_path)    # not a SHA-256
        ME.configure(checkpoint="x.pth", sha256="a" * 64, out_dir=tmp_path)
        assert not ME.is_default_run() and ME.OUT == tmp_path.resolve() and ME.MODEL_FILES[0] == "x.pth"
    finally:
        ME.configure()


def test_phase_mapping_highest_stage_wins():
    assert ME.phase_of([]) == 0 and ME.phase_of(["Harmless", "Other"]) == 0
    assert ME.phase_of(["Discovery"]) == 1 and ME.phase_of(["Discovery", "Impact"]) == 2
    assert ME.phase_of(["Execution", "Defense Evasion"]) == 3 and ME.phase_of(["Harmless", "Persistence"]) == 3


def _p(pid, item, group, labels):
    return {"prefix_id": pid, "item_key": item, "group": group, "predicted_labels": labels}


def test_phase_metrics_count_agreement_escalation_and_the_early_population():
    pytest.importorskip("numpy")                     # session bootstrap; the stdlib-only .venv skips
    refs ={"a": {"labels": ["Discovery"]}, "b": {"labels": []}, "c": {"labels": ["Persistence"]}, "d": {"labels": ["Execution"]}}
    preds = [_p("a", "K1", "k=1", ["Discovery", "Persistence"]),     # RECON -> PERSIST: over-escalated, false PERSIST
             _p("b", "K1", "k=2", []),                                 # NONE == NONE (INSUFFICIENT is scored)
             _p("c", "K2", "k=10", ["Discovery"]),                     # PERSIST -> RECON: under-escalated
             _p("d", "K2", "full (k=n>15)", ["Impact"])]               # EXPLOIT == EXPLOIT
    m = ME.phase_metrics(preds, refs)
    assert m["agreement_all"] == 0.5 and m["agreement_early_k_le_5"] == 0.5 and m["agreement_k_ge_10_and_full"] == 0.5
    assert m["over_escalation_rate"] == 0.25 and m["under_escalation_rate"] == 0.25 and m["false_persist"] == 1
    assert m["n_early_k_le_5"] == 2 and m["confusion_reference_by_predicted"]["RECON"]["PERSIST"] == 1


CRIT = {"P1": {"min": 0.85, "ci_lower_min": 0.80}, "P2": {"min": 0.80}, "P3": {"max": 0.10},
        "P4": {"max_exclusive": 0.50}, "P5": {}, "P6": {}}


def _acc_res(phase_all=0.9, lo=0.85, early=0.86, over=0.05, ins=0.3, e=(0.88, 0.83, 0.93), end=(0.91, 0.87, 0.95)):
    return {"phase": {"agreement_all": phase_all, "agreement_early_k_le_5": early, "over_escalation_rate": over,
                      "bootstrap": {"agreement_all": {"ci95": [lo, 0.95]}}},
            "early_vs_session_end": {"early_k_le_5_excluding_session_end": _m(*e), "session_end": _m(*end)},
            "insufficient_evidence_analysis": {"share_with_any_predicted_label": ins}}


def _comp(e=(0.56, 0.50, 0.62)):
    return {"early_vs_session_end": {"early_k_le_5_excluding_session_end": _m(*e)}}


def test_acceptance_passes_on_validation_like_figures():
    acc = ME.acceptance(_acc_res(), _comp(), CRIT)
    assert acc["all_pass"] and all(acc[k]["pass"] for k in CRIT)


@pytest.mark.parametrize("change,crit", [
    (dict(phase_all=0.84), "P1"), (dict(lo=0.79), "P1"), (dict(early=0.79), "P2"), (dict(over=0.11), "P3"),
    (dict(ins=0.5), "P4"), (dict(e=(0.6, 0.55, 0.65), end=(0.9, 0.86, 0.94)), "P5")])
def test_acceptance_fails_each_criterion_past_its_threshold(change, crit):
    acc = ME.acceptance(_acc_res(**change), _comp(), CRIT)
    assert acc[crit]["pass"] is False and acc["all_pass"] is False


def test_acceptance_p6_needs_the_candidate_clearly_above_the_comparator():
    assert ME.acceptance(_acc_res(), _comp(e=(0.85, 0.80, 0.90)), CRIT)["P6"]["pass"] is False


def test_criteria_must_have_exactly_the_preregistered_shape():
    with pytest.raises(SystemExit):
        ME.check_criteria({k: v for k, v in CRIT.items() if k != "P6"})
    with pytest.raises(SystemExit):
        ME.check_criteria(CRIT | {"P1": {"min": 0.85}})
    with pytest.raises(SystemExit):
        ME.check_criteria(CRIT | {"P3": {"max": "0.1"}})


def test_recommendation_for_another_checkpoint_never_claims_readiness():
    assert ME.recommend(_res(), _leak(), "CHECKPOINT x.pth")[0] == "STEP A RULE PASSED — CHECKPOINT x.pth"
    assert ME.recommend(_res(unsupported_share=0.9), _leak(), "CHECKPOINT x.pth")[0] == "STEP A RULE FAILED — CHECKPOINT x.pth"


def test_recommendation_reads_generic_leakage_keys_and_the_prefix_training_check():
    s = {"evaluated_sessions": 100, "in_train_partition": 0, "session_id_in_train": 0, "in_other_heldout_partition": 0,
         "saved_encoding_matches": 100, "prefix_training": {"evaluated_sessions_in_prefix_training_examples": 0}}
    leak = {"summary": s, "split_reconstruction_matches_saved_labels": {"train": True, "val": True, "test": True}}
    assert ME.recommend(_res(), leak, "CHECKPOINT x")[0].startswith("STEP A RULE PASSED")
    s["prefix_training"]["evaluated_sessions_in_prefix_training_examples"] = 1
    assert ME.recommend(_res(), leak, "CHECKPOINT x")[0].startswith("EVALUATION INVALID")


def test_test_run_accepts_no_other_option():
    with pytest.raises(SystemExit):
        ME.main(["test-run", "--checkpoint", "x.pth"])


def test_the_committed_gate_is_closed_and_test_run_refuses():
    from scripts.phase10 import test_gate
    assert test_gate.TEST_EVALUATION_AUTHORIZED is False
    assert test_gate.AUTHORIZATION_RECORD is None and test_gate.PREREGISTRATION_SHA256 is None
    with pytest.raises(SystemExit, match="not authorized"):
        ME.test_run(gate=test_gate)


@pytest.fixture
def world(tmp_path, monkeypatch):
    """A complete fake repository: every frozen file, both checkpoints, the sealed set, a pre-registration and an open
    gate. check_test_authorization must accept it; each test breaks exactly one thing."""
    import hashlib
    import json
    import types
    from pathlib import Path
    root = tmp_path.resolve()
    monkeypatch.setattr(ME, "ROOT", root)
    monkeypatch.setattr(ME, "MODEL_DIR", root / "models/models")
    monkeypatch.setattr(ME, "DEFAULT_SET_DIR", root / "data/annotations/phase10_prefix_ground_truth")
    sha = lambda p: hashlib.sha256(Path(p).read_bytes()).hexdigest()

    def put(rel, text):
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        return p

    def freeze(pre):
        for rel in ME.required_frozen_files(pre):
            pre["frozen_files"][rel] = sha(put(rel, f"content of {rel}"))
        return pre

    pre = {"schema": ME.PREREGISTRATION_SCHEMA, "decisions": ["D-083", "D-084", "D-085", "D-087"],
           "candidate": {"checkpoint": "../prefix_out/PREFIX_checkpoint.pth",
                         "sha256": sha(put("models/prefix_out/PREFIX_checkpoint.pth", "candidate"))},
           "comparator": {"checkpoint": "RESCUED_checkpoint.pth", "sha256": sha(put("models/models/RESCUED_checkpoint.pth", "rescued"))},
           "acceptance_set_dir": "data/annotations/sealed", "secondary_set_dir": "data/annotations/phase10_prefix_ground_truth",
           "output_dir": "data/annotations/sealed/private/test_evaluation",
           "phase_mapping": {"stage_of_label": dict(ME.PHASE_STAGE)}, "criteria": dict(CRIT), "frozen_files": {}}
    freeze(pre)
    (root / "data/annotations/phase10_prefix_ground_truth").mkdir(parents=True, exist_ok=True)
    prereg = root / "scripts/phase10/test_preregistration.json"

    def authorize(p):
        prereg.parent.mkdir(parents=True, exist_ok=True)
        prereg.write_text(json.dumps(p), encoding="utf-8")
        return types.SimpleNamespace(TEST_EVALUATION_AUTHORIZED=True, AUTHORIZATION_RECORD="docs/DECISIONS.md D-0xx (test)",
                                     PREREGISTRATION_SHA256=sha(prereg))

    return types.SimpleNamespace(pre=pre, prereg=prereg, authorize=authorize, put=put, freeze=freeze, root=root)


def test_a_complete_authorized_preregistration_is_accepted(world):
    gate = world.authorize(world.pre)
    assert ME.check_test_authorization(world.prereg, gate)["criteria"] == CRIT


def _refused(world, gate, match):
    with pytest.raises(SystemExit, match=match):
        ME.check_test_authorization(world.prereg, gate)


def test_gate_refuses_without_the_flag_or_the_record(world):
    gate = world.authorize(world.pre)
    gate.TEST_EVALUATION_AUTHORIZED = False
    _refused(world, gate, "not authorized")
    gate.TEST_EVALUATION_AUTHORIZED, gate.AUTHORIZATION_RECORD = True, " "
    _refused(world, gate, "AUTHORIZATION_RECORD")


def test_gate_refuses_a_preregistration_edited_after_authorization(world):
    gate = world.authorize(world.pre)
    world.prereg.write_text(world.prereg.read_text().replace("0.85", "0.5"), encoding="utf-8")
    _refused(world, gate, "differs from the one the owner authorized")


def test_gate_refuses_a_changed_frozen_file_or_checkpoint(world):
    gate = world.authorize(world.pre)
    world.put("scripts/phase10/gt_model_eval.py", "edited after the freeze")
    _refused(world, gate, "changed since the pre-registration")
    world.freeze(world.pre)
    gate = world.authorize(world.pre)
    world.put("models/prefix_out/PREFIX_checkpoint.pth", "other weights")
    _refused(world, gate, "candidate checkpoint")


def test_gate_refuses_a_missing_required_frozen_entry(world):
    del world.pre["frozen_files"]["ai_core/classifier/router.py"]
    _refused(world, world.authorize(world.pre), "lacks required entries")


def test_gate_refuses_another_phase_mapping(world):
    world.pre["phase_mapping"] = {"stage_of_label": dict(ME.PHASE_STAGE) | {"Impact": 3}}
    _refused(world, world.authorize(world.pre), "phase mapping")


def test_gate_refuses_the_labeller_exposed_set_as_the_acceptance_set(world):
    world.pre["acceptance_set_dir"] = "data/annotations/phase10_prefix_ground_truth"
    world.pre["output_dir"] = "data/annotations/phase10_prefix_ground_truth/private/test_evaluation"
    world.freeze(world.pre)
    _refused(world, world.authorize(world.pre), "sealed D-083 sample")


def test_gate_refuses_a_second_run_and_a_non_private_output(world):
    gate = world.authorize(world.pre)
    (world.root / world.pre["output_dir"]).mkdir(parents=True)
    _refused(world, gate, "one-shot")
    world.pre["output_dir"] = "reports/test_evaluation"
    _refused(world, world.authorize(world.pre), "git-ignored")


@pytest.mark.skipif(not (ME.FINAL / "prefix_ground_truth.jsonl").is_file(), reason="private reference absent")
def test_load_reference_returns_validation_only():
    refs, info = ME.load_reference()
    assert refs and all(r["split"] == "validation" for r in refs)
    assert info["records_validation"] + info["records_test_excluded"] == info["records_total"]


# ---- D-089: UNRESOLVED prefixes are reported, never scored ------------------------------------------------------
def test_unresolved_marker_matches_the_adjudicator():
    from scripts.prefix_gt import ai_adjudicate as AJ
    assert ME.UNRESOLVED_RESOLUTION == AJ.UNRESOLVED
    assert ME.is_unresolved({"resolution_status": AJ.UNRESOLVED, "labels": None, "status": None})
    assert ME.is_unresolved({"labels": None})
    assert not ME.is_unresolved({"resolution_status": AJ.CONCORDANT, "labels": [], "status": "INSUFFICIENT_EVIDENCE"})


def _u():
    return {"labels": None, "status": None, "resolution_status": ME.UNRESOLVED_RESOLUTION}


def _pk(pid, item, k, group, labels):
    return _p(pid, item, group, labels) | {"k": k}


def test_phase_metrics_exclude_unresolved_from_every_denominator_and_report_them():
    pytest.importorskip("numpy")
    refs = {"a": {"labels": ["Discovery"]}, "u1": _u(), "c": {"labels": ["Discovery"]},
            "d": {"labels": []}, "u2": _u()}
    preds = [_pk("a", "K1", 1, "k=1", ["Discovery"]),            # RECON == RECON
             _pk("u1", "K1", 2, "k=2", ["Persistence"]),         # UNRESOLVED: scored as NONE it would be over-escalated
             _pk("c", "K1", 3, "k=3", ["Discovery"]),            # RECON == RECON
             _pk("d", "K2", 1, "k=1", []),                       # NONE == NONE (INSUFFICIENT stays scored)
             _pk("u2", "K2", 2, "k=2", [])]                      # UNRESOLVED at session end
    m = ME.phase_metrics(preds, refs)
    assert m["n_prefixes"] == 3 and m["agreement_all"] == 1.0 and m["over_escalation_rate"] == 0.0
    assert m["n_early_k_le_5"] == 3 and m["agreement_early_k_le_5"] == 1.0 and m["false_persist"] == 0
    assert sum(sum(r.values()) for r in m["confusion_reference_by_predicted"].values()) == 3
    u = m["unresolved"]
    assert u["n_prefixes"] == 2 and u["n_prefixes_total"] == 5 and u["share_of_all_prefixes"] == 0.4
    assert u["n_sessions"] == 2 and u["n_early_k_le_5"] == 2 and u["per_group"] == {"k=2": 2}
    # the old behaviour (UNRESOLVED as phase NONE) would have given 3/5 agreement and one over-escalation
    assert m["agreement_all"] != 3 / 5


def test_track_b_compares_each_unresolved_prefix_with_its_neighbouring_checkpoints():
    refs = {"a": {"labels": ["Discovery"]}, "u1": _u(), "c": {"labels": ["Persistence"]}, "d": {"labels": []}, "u2": _u()}
    preds = [_pk("c", "K1", 3, "k=3", ["Persistence"]),          # deliberately out of k order
             _pk("a", "K1", 1, "k=1", ["Discovery"]),
             _pk("u1", "K1", 2, "k=2", ["Discovery"]),           # same as previous (RECON), not as next (PERSIST)
             _pk("d", "K2", 1, "k=1", []),
             _pk("u2", "K2", 2, "k=2", [])]                      # same as previous (NONE); no next checkpoint
    tb = ME.track_b_stability(preds, refs)
    assert tb["n_unresolved"] == 2
    assert tb["previous_checkpoint"] == {"n_with_neighbour": 2, "same_phase": 2, "share_same_phase": 1.0}
    assert tb["next_checkpoint"] == {"n_with_neighbour": 1, "same_phase": 0, "share_same_phase": 0.0}
    assert tb["previous_and_next"] == {"n_with_neighbour": 1, "same_phase": 0, "share_same_phase": 0.0}
    assert tb["predicted_phase_counts"] == {"NONE": 1, "RECON": 1, "EXPLOIT": 0, "PERSIST": 0}
    assert "never part of P1-P6" in tb["role"]


def _ev_pred(pid, item, k, n, labels, scores):
    group = f"k={k}" if k in (1, 2, 3, 5, 10, 15) else "full (k=n>15)"
    return {"prefix_id": pid, "item_key": item, "k": k, "n": n, "group": group, "is_session_end": k == n,
            "predicted_labels": labels, "scores": dict(zip(L, scores)), "status": "ok", "input_truncated": False,
            "campaign_key": "c" + item, "campaign_seen_in_train": True, "original_session_labels": ["Discovery"],
            "model_version": "test"}


def _ev_ref(labels, status, resolution="CONCORDANT_ACCEPTED"):
    return {"labels": labels, "status": status, "resolution_status": resolution, "mandatory_review_caution": False,
            "eval_exclusions": [], "pass_a_decision": {"labels": {}}, "pass_b_decision": {"labels": {}},
            "final_adjudication_decision": {}}


def test_evaluate_and_reports_carry_unresolved_without_scoring_them():
    pytest.importorskip("numpy")
    pytest.importorskip("sklearn")
    hi, lo = 0.9, 0.1
    disc = [lo, hi, lo, lo, lo, lo, lo]
    pers = [lo, hi, lo, lo, lo, lo, hi]
    refs = {"K1@1": _ev_ref(["Discovery"], "LABELED"), "K1@2": _ev_ref(None, None, ME.UNRESOLVED_RESOLUTION),
            "K1@3": _ev_ref(["Discovery"], "LABELED"), "K2@1": _ev_ref([], "INSUFFICIENT_EVIDENCE"),
            "K2@2": _ev_ref(["Discovery", "Persistence"], "LABELED")}
    preds = [_ev_pred("K1@1", "K1", 1, 3, ["Discovery"], disc), _ev_pred("K1@2", "K1", 2, 3, ["Persistence"], pers),
             _ev_pred("K1@3", "K1", 3, 3, ["Discovery"], disc), _ev_pred("K2@1", "K2", 1, 2, [], [lo] * 7),
             _ev_pred("K2@2", "K2", 2, 2, ["Discovery", "Persistence"], pers)]
    res = ME.evaluate([dict(p) for p in preds], refs)                 # used to fail its assertion on UNRESOLVED
    pop = res["population"]
    assert pop["unresolved_not_scored"] == 1 and pop["reference_status"]["UNRESOLVED"] == 1
    assert res["phase"]["unresolved"]["n_prefixes"] == 1 and res["phase"]["n_prefixes"] == 4
    assert res["primary"]["micro"]["tp"] == 4                          # 3 primary prefixes, UNRESOLVED absent
    sec = res["secondary_insufficient_as_all_negative"]["micro"]
    assert sec["tp"] + sec["fn"] == 4 and sec["fp"] == 0               # the UNRESOLVED Persistence call is not an FP
    assert res["convention_diagnostic"]["n_sessions"] == 2
    import json
    json.dumps(res, sort_keys=True)                                    # a None status key would raise here
    comp = ME.summary_metrics(preds, refs)
    assert comp["phase"]["unresolved"]["n_prefixes"] == 1
    md = ME.render_comparison(res, {"rules": comp})
    assert "UNRESOLVED (not scored)" in md and "| 1/5 |" in md and "Track B prediction stability" in md
    acc = ME.acceptance(res, comp, CRIT)
    assert acc["unresolved_not_scored"] == 1 and "UNRESOLVED excluded" in acc["P1"]["metric"]


def test_ref_matrix_refuses_an_unresolved_reference():
    with pytest.raises(ValueError, match="UNRESOLVED"):
        ME.ref_matrix(_u())
    assert ME.ref_matrix({"labels": [], "status": "INSUFFICIENT_EVIDENCE"}) == [False] * 7     # INSUFFICIENT is scored


def test_unresolved_is_not_scored_as_none_so_p3_is_not_inflated():
    """Eight UNRESOLVED prefixes the candidate calls PERSIST: as phase NONE they would be eight over-escalations
    (P3 0.8 > 0.10, a FAIL); under D-089 they are reported, not scored, and the two resolved prefixes decide P3."""
    pytest.importorskip("numpy")
    refs = {"r1": {"labels": ["Discovery"]}, "r2": {"labels": []}} | {f"u{i}": _u() for i in range(8)}
    preds = [_pk("r1", "K1", 1, "k=1", ["Discovery"]), _pk("r2", "K2", 1, "k=1", [])] + \
            [_pk(f"u{i}", "K3", i + 1, "k=1", ["Persistence"]) for i in range(8)]
    m = ME.phase_metrics(preds, refs)
    assert m["over_escalation_rate"] == 0.0 and m["agreement_all"] == 1.0 and m["unresolved"]["n_prefixes"] == 8
    as_none = ME.phase_metrics(preds, refs | {f"u{i}": {"labels": []} for i in range(8)})    # the pre-D-089 reading
    assert as_none["over_escalation_rate"] == 0.8 and as_none["unresolved"]["n_prefixes"] == 0


def test_track_b_edges_first_checkpoint_and_a_fully_unresolved_session():
    refs = {"u1": _u(), "r2": {"labels": ["Discovery"]}, "v1": _u(), "v2": _u()}
    preds = [_pk("u1", "K1", 1, "k=1", ["Discovery"]), _pk("r2", "K1", 2, "k=2", ["Discovery"]),   # no previous
             _pk("v1", "K2", 1, "k=1", []), _pk("v2", "K2", 2, "k=2", ["Execution"])]              # all unresolved
    tb = ME.track_b_stability(preds, refs)
    assert tb["n_unresolved"] == 3
    assert tb["previous_checkpoint"] == {"n_with_neighbour": 1, "same_phase": 0, "share_same_phase": 0.0}   # v2 vs v1
    assert tb["next_checkpoint"] == {"n_with_neighbour": 2, "same_phase": 1, "share_same_phase": 0.5}       # u1, v1
    assert tb["previous_and_next"]["n_with_neighbour"] == 0 and tb["previous_and_next"]["share_same_phase"] is None


D085_APPROVED_ROW_SHA256 = "a3cee201d99220848a8fb23543534711138f9f50a4f4ed572b32bee1145f965c"   # as approved, dcf0430


def test_d085_is_unchanged_and_d089_records_the_unresolved_policy():
    import hashlib
    text = (ME.ROOT / "docs/DECISIONS.md").read_text(encoding="utf-8")
    d085 = [l for l in text.splitlines() if l.startswith("| D-085 ")]
    assert len(d085) == 1 and hashlib.sha256(d085[0].encode("utf-8")).hexdigest() == D085_APPROVED_ROW_SHA256
    d089 = [l for l in text.splitlines() if l.startswith("| D-089 ")]
    assert len(d089) == 1 and "(clarifies D-085)" in d089[0]
    for phrase in ("separate from phase NONE", "excluded from the P1–P3 correctness denominators", "Track B",
                   "sessions stay in the sealed sample"):
        assert phrase in d089[0], phrase
