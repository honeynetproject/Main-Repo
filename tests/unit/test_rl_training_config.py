"""Phase 13A M1: cdp-train-config-v1 validation, defaults, identity and the capability check (spec §6.2)."""
import copy
import json
from pathlib import Path

import pytest

from ai_core.rl.intent_reward import DEFAULT_CONFIG
from ai_core.rl_training.canonical import sha256_json
from ai_core.rl_training.config import (TrainingConfigError, check_capabilities, config_sha256,
                                        final_bundle_eligibility, resolve_config, run_id_for)
from ai_core.rl_training.runner import run_directory

ROOT = Path(__file__).resolve().parents[2]
SCHEMA = ROOT / "ai_core/rl_training/schemas/cdp-train-config-v1.schema.json"
MIN = {"schema": "cdp-train-config-v1", "budget": {"hard_cap_episodes": 10}, "seeds": {"master_seed": 1}}
# Golden identities: a deliberate change to the configuration contract must update these (spec §6.2).
# Updated at M2 (2026-11-18): new fields apply_delay, families, expire_rate; jitter is catalogue-specific.
# Updated at M3 (2026-11-18): classification.token_table_sha256 (D-154); inputs section (not identity).
GOLDEN = {"compat_c0_20261116.json": "af5ebd9bba80ca5eaf4130568e90f11bb890cab819c24e1635d8bdad18b71524",
          "dev_reference_m1.json": "4d050cf17bf4b6c26dd4d978ee89f050e781273655513a96ded35c0dc9d5c6d3"}


def doc(**sections):
    d = copy.deepcopy(MIN)
    for k, v in sections.items():
        d[k] = v
    return d


def test_defaults_reproduce_the_approved_baseline():
    r = resolve_config(MIN)
    assert r["learning"]["gamma"] == 0.9                                       # D-028
    assert r["learning"]["alpha"] == {"kind": "constant", "value": 0.1}        # D-028
    assert r["learning"]["epsilon"] == {"kind": "constant", "value": 0.1}      # D-102
    assert r["learning"]["initial_table"] == "zeros" and r["learning"]["max_steps"] == 50
    assert r["reward"] == {"version": "cdp-reward-v1", "config_name": "C0",
                           "config_sha256": sha256_json(DEFAULT_CONFIG.to_dict())}
    assert r["seeds"] == {"master_seed": 1, "agent_seed": 1} and r["split"] == "train"
    assert r["compat_phase12"] is False and r["output"]["root"] == "reports/phase13a/runs"


def test_config_hash_is_stable_and_ignores_key_order_number_form_and_storage():
    a = resolve_config(doc(learning={"gamma": 1, "max_steps": 50}, budget={"hard_cap_episodes": 10}))
    b = resolve_config(json.loads(json.dumps(doc(budget={"hard_cap_episodes": 10},
                                                 learning={"max_steps": 50, "gamma": 1.0}))))
    assert config_sha256(a) == config_sha256(b)
    c = resolve_config(doc(learning={"gamma": 1.0}, output={"root": "/elsewhere"}, logging={"compress": True}))
    assert config_sha256(c) == config_sha256(a) and run_id_for(c) == run_id_for(a)
    d = resolve_config(doc(learning={"gamma": 0.5}))
    assert config_sha256(d) != config_sha256(a)
    assert run_id_for(a) == "run-" + config_sha256(a)[:16]


@pytest.mark.parametrize("name", sorted(GOLDEN))
def test_golden_config_identities(name):
    r = resolve_config(json.loads((ROOT / "scripts/phase13a/configs" / name).read_text()))
    assert config_sha256(r) == GOLDEN[name]


@pytest.mark.parametrize("bad, fragment", [
    ({**MIN, "extra": 1}, "unknown keys"),
    ({**MIN, "schema": "cdp-train-config-v0"}, "schema"),
    (doc(environment={"id": "E2"}), "environment.id"),
    (doc(environment={"jitter": 1.0}), "jitter"),
    (doc(environment={"jitter": float("nan")}), "finite"),
    (doc(environment={"response_model": {"version": "x"}}), "response_model"),
    (doc(environment={"colour": "red"}), "unknown keys"),
    (doc(support_model={"reject_rate": 0.7, "fail_rate": 0.4}), "must not exceed 1"),
    (doc(support_model={"reject_rate": True}), "number"),
    (doc(classification={"mode": "scripted", "variant": "rules"}), "scripted mode"),
    (doc(classification={"mode": "router-cache", "variant": "rules"}), "cache_sha256"),
    (doc(classification={"mode": "router-cache", "variant": "both", "cache_sha256": "a" * 64}), "variant"),
    (doc(reward={"version": "cdp-reward-v2"}), "reward.version"),
    (doc(reward={"config_name": "C1"}), "config_name"),
    (doc(reward={"config_sha256": "0" * 64}), "does not match"),
    ({**MIN, "split": "test"}, "split"),
    (doc(learning={"initial_table": "optimistic"}), "zeros"),
    (doc(learning={"gamma": 1.5}), "gamma"),
    (doc(learning={"alpha": {"kind": "constant", "value": 0.0}}), "(0, 1]"),
    (doc(learning={"alpha": {"kind": "visit_count", "omega": 0.8, "value": 1}}), "unknown keys"),
    (doc(learning={"epsilon": {"kind": "linear_decay", "start": 0.1, "end": 0.5, "decay_episodes": 10}}),
     "start >= end"),
    (doc(learning={"epsilon": {"kind": "exponential_decay", "start": 1.0, "end": 0.0, "decay_episodes": 10}}),
     "> 0"),
    (doc(learning={"epsilon": {"kind": "linear_decay", "start": 1.0, "end": 0.1, "decay_episodes": 0}}), ">= 1"),
    (doc(learning={"max_steps": 0}), "max_steps"),
    (doc(budget={"hard_cap_episodes": 10, "checkpoint_interval": 11}), "checkpoint_interval"),
    (doc(budget={"hard_cap_episodes": True}), "int"),
    (doc(budget={"hard_cap_episodes": 10, "stopping_rule": {"kind": "fixed_episodes", "n": 3}}), "stopping_rule"),
    (doc(seeds={"master_seed": -1}), "master_seed"),
    (doc(seeds={"master_seed": 1.0}), "int"),
    (doc(output={"root": "reports/phase13a/../../x"}), ".."),
    (doc(logging={"compress": "yes"}), "bool"),
])
def test_invalid_documents_are_rejected(bad, fragment):
    with pytest.raises(TrainingConfigError, match=None) as e:
        resolve_config(bad)
    assert fragment in str(e.value)


@pytest.mark.parametrize("change, fragment", [
    ({"support_model": {"id": "cdp-support-v1"}}, "support_model"),
    ({"learning": {"epsilon": {"kind": "linear_decay", "start": 1.0, "end": 0.1, "decay_episodes": 5}}}, "constant"),
    ({"budget": {"hard_cap_episodes": 10, "checkpoint_interval": 5}}, "one segment"),
    ({"seeds": {"master_seed": 1, "agent_seed": 2}}, "agent seed"),
])
def test_compatibility_mode_rules(change, fragment):
    with pytest.raises(TrainingConfigError) as e:
        resolve_config({**doc(**change), "compat_phase12": True})
    assert fragment in str(e.value)


CONV_RULE = {"kind": "convergence", "wall_clock_cap_s": 1800, "W": 5, "delta": 0.1, "span_fraction": 0.1,
             "budget_factor": 2, "n_min": 100, "k_min": 30, "coverage_target": 0.95, "level": 0.95,
             "reachable_states": [0, 1, 2], "validation": {"per_family": 100, "eval_seed": 4401, "bootstrap": 1000,
                                                           "nim": {"kind": "fraction_of_rb2", "value": 0.05}},
             "safety": {"ear_margin": 0.0, "raf_margin": 0.0}}


def test_the_convergence_rule_is_implemented_at_m4_and_validated_strictly():
    r = resolve_config(doc(budget={"hard_cap_episodes": 10, "checkpoint_interval": 5, "stopping_rule": CONV_RULE}))
    check_capabilities(r)
    assert r["budget"]["stopping_rule"]["kind"] == "convergence" and r["budget"]["stopping_rule"]["W"] == 5
    for bad, fragment in ((dict(CONV_RULE, W=2), "W"), ({"kind": "convergence"}, "needs"),
                          (dict(CONV_RULE, reachable_states=[0, 0]), "distinct"),
                          (dict(CONV_RULE, validation=dict(CONV_RULE["validation"], nim={"kind": "x", "value": 1})), "nim")):
        with pytest.raises(TrainingConfigError) as e:
            resolve_config(doc(budget={"hard_cap_episodes": 10, "checkpoint_interval": 5, "stopping_rule": bad}))
        assert fragment in str(e.value)
    with pytest.raises(TrainingConfigError, match="checkpoint"):
        resolve_config(doc(budget={"hard_cap_episodes": 10, "stopping_rule": CONV_RULE}))
    with pytest.raises(TrainingConfigError, match="no parameters"):
        resolve_config(doc(budget={"hard_cap_episodes": 10, "stopping_rule": {"kind": "fixed_episodes", "W": 5}}))


def test_transition_logging_is_storage_only():
    a = resolve_config(doc())
    b = resolve_config(doc(logging={"compress": True, "transitions": False}))
    assert config_sha256(a) == config_sha256(b) and a["logging"]["transitions"] is True


@pytest.mark.parametrize("bad, fragment", [
    (doc(environment={"scenario_catalogue": "cdp-personas-v1", "jitter": 0.2}), "jitter must be null"),
    (doc(environment={"scenario_catalogue": "cdp-personas-v1", "families": ["F3"]}), "held-out"),
    (doc(environment={"scenario_catalogue": "cdp-personas-v1", "families": ["F1", "F1"]}), "distinct"),
    (doc(environment={"scenario_catalogue": "cdp-personas-v1", "families": ["F11"]}), "families"),
    (doc(environment={"families": ["F1"]}), "only to the cdp-personas-v1"),
    (doc(environment={"apply_delay": 2}), "apply_delay"),
    (doc(environment={"scenario_catalogue": "cdp-personas-v1", "apply_delay": -1}), "apply_delay"),
    (doc(support_model={"expire_rate": 0.1}), "only to cdp-support-v1"),
    (doc(support_model={"id": "cdp-support-v1", "reject_rate": 0.1}), "reject_rate must be 0"),
])
def test_m2_field_rules(bad, fragment):
    with pytest.raises(TrainingConfigError) as e:
        resolve_config(bad)
    assert fragment in str(e.value)


def test_m2_persona_and_support_configuration_resolves_and_is_implemented():
    r = resolve_config(doc(environment={"scenario_catalogue": "cdp-personas-v1", "apply_delay": 2},
                           support_model={"id": "cdp-support-v1", "expire_rate": 0.05, "fail_rate": 0.05}))
    check_capabilities(r)
    assert r["environment"]["jitter"] is None and r["environment"]["families"] is None
    assert r["environment"]["apply_delay"] == 2 and r["support_model"]["expire_rate"] == 0.05
    fam = resolve_config(doc(environment={"scenario_catalogue": "cdp-personas-v1", "families": ["F2", "F1"]}))
    assert fam["environment"]["families"] == ["F2", "F1"]


E1_ENV = {"id": "E1", "scenario_catalogue": "cdp-personas-v1",
          "response_model": {"version": "cdp-response-v1", "regime": "R+"}}


@pytest.mark.parametrize("bad, fragment", [
    (doc(environment={**E1_ENV, "scenario_catalogue": "phase12-reference-v1"}), "E1 runs the cdp-personas-v1"),
    (doc(environment={"id": "E1", "scenario_catalogue": "cdp-personas-v1"}), "needs a response model"),
    (doc(environment={**E1_ENV, "response_model": {"version": "cdp-response-v0", "regime": "R+"}}), "version"),
    (doc(environment={**E1_ENV, "response_model": {"version": "cdp-response-v1", "regime": "R9"}}), "regime"),
    (doc(environment={**E1_ENV, "response_model": {"version": "cdp-response-v1", "regime": "R+",
                                                   "h_point": {"HD-02": 0.5}}}), "not an H parameter"),
    (doc(environment={**E1_ENV, "response_model": {"version": "cdp-response-v1", "regime": "R+",
                                                   "h_point": {"HD-01": 7}}}), "must be one of"),
    (doc(environment={**E1_ENV, "response_model": {"version": "cdp-response-v1", "regime": "R+",
                                                   "h_point": {"HD-06": 1}}}), "environment.apply_delay"),
    (doc(environment={**E1_ENV, "apply_delay": 5}), "HD-06"),
    (doc(environment={**E1_ENV, "response_model": {"version": "cdp-response-v1", "regime": "R+",
                                                   "catalogue_sha256": "0" * 64}}), "does not match"),
    (doc(classification={"cadence": "d072_provisional"}), "token table"),
    (doc(classification={"token_table_sha256": "a" * 64}), "only for the d072"),
    (doc(classification={"mode": "router-cache", "variant": "rules", "cache_sha256": "a" * 64}), "inputs.router_cache"),
    (doc(classification={"cadence": "d072_provisional", "token_table_sha256": "a" * 64}), "inputs.token_table"),
])
def test_m3_field_rules(bad, fragment):
    with pytest.raises(TrainingConfigError) as e:
        resolve_config(bad)
    assert fragment in str(e.value)


def test_m3_configuration_resolves_and_inputs_are_not_identity():
    base = doc(environment={**E1_ENV, "apply_delay": 1}, support_model={"id": "cdp-support-v1"},
               classification={"mode": "router-cache", "variant": "rules", "cache_sha256": "a" * 64,
                               "cadence": "d072_provisional", "token_table_sha256": "b" * 64},
               inputs={"router_cache": "x.sqlite", "token_table": "t.sqlite"})
    r = resolve_config(base)
    check_capabilities(r)
    from ai_core.rl_training import response_model as RM
    assert r["environment"]["response_model"] == {"version": "cdp-response-v1", "regime": "R+",
                                                  "h_point": {"HD-01": 2, "HD-03": 2, "HD-05": 0.6},
                                                  "catalogue_sha256": RM.catalogue_sha256()}
    moved = resolve_config({**base, "inputs": {"router_cache": "/elsewhere/x.sqlite", "token_table": "t2"}})
    assert config_sha256(moved) == config_sha256(r)


def test_m1_configurations_are_never_eligible_for_the_final_bundle():
    reasons = final_bundle_eligibility(resolve_config(MIN))
    assert any("E1" in r for r in reasons) and any("cdp-support-v1" in r for r in reasons)
    assert any("fixed episode count" in r for r in reasons)


def test_output_root_inside_the_repository_must_be_under_reports_phase13a(tmp_path):
    with pytest.raises(TrainingConfigError):
        run_directory(resolve_config(doc(output={"root": "docs/runs"})), ROOT)
    ok = run_directory(resolve_config(doc(output={"root": "reports/phase13a/runs"})), ROOT)
    assert ok.parent == (ROOT / "reports/phase13a/runs").resolve()
    assert run_directory(resolve_config(doc(output={"root": str(tmp_path)})), ROOT).parent == tmp_path.resolve()


# ---- the JSON Schema describes the same documents (structural rules only) ----------------------------

VALID = [MIN, json.loads((ROOT / "scripts/phase13a/configs/compat_c0_20261116.json").read_text()),
         json.loads((ROOT / "scripts/phase13a/configs/dev_reference_m1.json").read_text()),
         doc(learning={"alpha": {"kind": "visit_count", "omega": 0.6},
                       "epsilon": {"kind": "exponential_decay", "start": 0.3, "end": 0.01, "decay_episodes": 9}})]
STRUCTURALLY_INVALID = [{**MIN, "extra": 1}, doc(environment={"id": "E2"}), doc(learning={"gamma": 2}),
                        doc(learning={"alpha": {"kind": "constant"}}), doc(seeds={}), {"schema": "cdp-train-config-v1"},
                        doc(budget={"hard_cap_episodes": 0}), doc(classification={"cadence": "hourly"}),
                        doc(output={"root": ""}), doc(reward={"config_name": "C2"})]


def test_json_schema_agrees_with_the_validator():
    jsonschema = pytest.importorskip("jsonschema")
    schema = json.loads(SCHEMA.read_text())
    jsonschema.Draft202012Validator.check_schema(schema)
    validator = jsonschema.Draft202012Validator(schema)
    for d in VALID:
        assert not list(validator.iter_errors(d)), d
        resolve_config(d)
        assert not list(validator.iter_errors(resolve_config(d))), "a resolved configuration also conforms"
    for d in STRUCTURALLY_INVALID:
        assert list(validator.iter_errors(d)), d
        with pytest.raises(TrainingConfigError):
            resolve_config(d)
