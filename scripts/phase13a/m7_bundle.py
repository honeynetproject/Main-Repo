"""Phase 13A M7 (spec §14, §17 AC-10 to AC-12, §17.2, §18.2; D-208): bundle, reproduction, AC-12, evidence.

    python3 scripts/phase13a/m7_bundle.py repro      # AC-11: re-run seed 1501's configuration from the run commit
    python3 scripts/phase13a/m7_bundle.py bundle     # artifacts/rl/<policy_id>/ for the designated seed 1501
    python3 scripts/phase13a/m7_bundle.py evidence   # AC-10, AC-11, AC-12 -> docs/phases/evidence/phase13a_m7.json

**Bundle.** `bundle` writes the core files through `validator.write_bundle` (ε 0) and checks that the policy
table's entries equal the M5 table that M6 evaluated. It then adds the provenance, evaluation, safety and diagnosis
files, built only from committed evidence and the M5 run directory, and validates the result.

**Not a deployment.** The phase verdict is NOT READY: the bundle is not approved for deployment and nothing is wired
live (D-208).

**Reproduction.** `repro` extracts `git archive <run commit>` into `reports/phase13a/m7/repro/src`, links the pinned
router cache read-only, and re-runs the configuration there.

`evidence` reads the latest regression run (`reports/phase13a/regression/`) for AC-12 (e) and the named tests.
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import m5_final as M5  # noqa: E402
from run_phase13a import EVIDENCE, git_info  # noqa: E402

M7 = ROOT / "reports/phase13a/m7"
ARTIFACTS = ROOT / "artifacts/rl"
BUNDLE_DATE = "20261120"                          # D-208
BASE_A6 = "1150b356946dcd321bfdcb255082ed8f5c7365cd"          # AC-12 (a), (c), (d) reference (A6)
G0_BASE = "071a254"                                            # branch base (G0)
PROTECTED = ["ai_core/rl", "ai_core/observations", "ai_core/classifier", "controller", "cowrie", "data/cowrie"]
APPROVED_TEST_EDITS = {                                        # AC-12(e) exceptions (A6, G3-27; D-151 for phase11)
    "tests/controller_fakes.py", "tests/integration/test_controller_pipeline.py",
    "tests/integration/test_phase11_pipeline.py", "tests/integration/test_replay_e2e.py",
    "tests/integration/test_router_isolation.py", "tests/integration/test_sessions.py",
    "tests/unit/test_controller_unit.py", "tests/unit/test_cowrie_extension_core.py",
    "tests/unit/test_cowrie_http_adapter.py"}
NAMED_TESTS = {                                                # junit IDs (classname::name) checked by AC-12 and the safety report
    "AC-12(a) pins": "tests.integration.test_controller_pipeline::",
    "AC-12(b) Phase 11 log fe6444a6": "tests.integration.test_phase12_reward_sim::test_phase11_default_path_is_byte_identical_to_its_evidence",
    "AC-12(b) Phase 12 determinism": "tests.integration.test_phase12_reward_sim::test_same_seed_gives_byte_identical_logs_and_tables",
    "AC-12(d) imports": "tests.integration.test_replay_e2e::",
    "T-S1": "tests.unit.test_rl_training_policies::",
    "T-S2, T-S3, T-S5": "tests.unit.test_rl_training_safety_handling::",
    "T-S4": "tests.unit.test_rl_training_validator::"}
NOT_DEPLOYABLE = ("Phase 13A verdict NOT READY (AC-2b, AC-6, AC-7, AC-13). This bundle is the designated seed's "
                  "artifact for assessment only: not approved for deployment, not wired live (D-208).")


def _ev(name: str) -> dict:
    return json.loads((EVIDENCE / name).read_text())


def _run(seed: int = M5.DESIGNATED):
    from ai_core.rl_training.checkpoint import load_checkpoint
    d = M5._run_dir(seed)
    man = json.loads((d / "manifest.json").read_text())
    ck = load_checkpoint(d / "checkpoints" / man["checkpoints"][-1]["name"], config_sha256=man["config_sha256"],
                         source_sha256=man["source_sha256"])
    return d, man, ck.stored


# ---- AC-11 reproduction ----------------------------------------------------------------------------------------

def cmd_repro(args) -> int:
    from ai_core.rl.agent import LearningParams
    from ai_core.rl.store import save_qtable
    _, man, stored = _run()
    work = M7 / "repro"
    if work.exists():
        shutil.rmtree(work)
    src = work / "src"
    src.mkdir(parents=True)
    tar = work / "src.tar"
    # no test files: the copy sits under the repository root, where pytest would collect duplicates
    subprocess.run(["git", "archive", "--format=tar", "-o", str(tar), man["git"]["commit"], "--", ".",
                    ":(exclude)tests", ":(exclude,glob)**/test_*.py", ":(exclude,glob)**/*_test.py",
                    ":(exclude,glob)**/conftest.py"],
                   cwd=ROOT, check=True)
    with tarfile.open(tar) as t:
        t.extractall(src, filter="data")
    caches = src / "reports/phase13a/m5/caches"
    caches.mkdir(parents=True)
    for name in ("caches.json", f"train-{M5.DESIGNATED}.sqlite"):        # pinned by SHA-256 in the configuration
        (caches / name).symlink_to(M5.M5 / "caches" / name)
    code = ("import json, sys; sys.path.insert(0, 'scripts/phase13a'); import m5_final as M, m4_study as S; "
            f"print(json.dumps(S.run_one(('repro', {M5.DESIGNATED}, M.e1_config({M5.DESIGNATED})))))")
    proc = subprocess.run([sys.executable, "-c", code], cwd=src, capture_output=True, text=True)
    if proc.returncode:
        raise SystemExit(f"reproduction failed: {proc.stderr[-3000:]}")
    rdir = src / "reports/phase13a/m5/runs" / man["run_id"]
    rman = json.loads((rdir / "manifest.json").read_text())
    from ai_core.rl_training.checkpoint import load_checkpoint
    rck = load_checkpoint(rdir / "checkpoints" / rman["checkpoints"][-1]["name"], config_sha256=rman["config_sha256"],
                          source_sha256=rman["source_sha256"]).stored
    stamp = man["ended_at_utc"]                          # the bundle's fixed cdp-qtable timestamps (D-208)
    payload = {k: save_qtable(work / f"{k}.qtable.json", s.table, LearningParams(alpha=s.params.alpha,
                                                                               gamma=s.params.gamma, epsilon=0.0),
                              created_at_utc=stamp, updated_at_utc=stamp)
               for k, s in (("original", stored), ("reproduced", rck))}
    out = {"run_commit": man["git"]["commit"], "run_id": man["run_id"], "reproduced_run_id": rman["run_id"],
           "config_sha256": [man["config_sha256"], rman["config_sha256"]],
           "source_sha256": [man["source_sha256"], rman["source_sha256"]],
           "final_table_sha256": [man["final_table_sha256"], rman["final_table_sha256"]],
           "transition_log_sha256": [man["transition_log_sha256"], rman["transition_log_sha256"]],
           "qtable_payload_sha256": [payload["original"], payload["reproduced"]],
           "episodes": [man["episodes_completed"], rman["episodes_completed"]]}
    out["reproduces"] = all(v[0] == v[1] for v in out.values() if isinstance(v, list))
    out["note"] = ("the archive sits inside the repository's working tree, so the reproduced manifest's `git` block "
                   "names the enclosing checkout; the code that ran is the archive's (`source_sha256` above)")
    (M7 / "repro.json").write_text(json.dumps(out, indent=2) + "\n")
    (M7 / "repro_manifest.json").write_text(json.dumps(rman, indent=2) + "\n")
    shutil.rmtree(src)                                   # the hashes above are the record; no source copy is left
    tar.unlink()
    print(json.dumps(out, indent=2))
    return 0 if out["reproduces"] else 1


# ---- bundle ----------------------------------------------------------------------------------------------------

def _latest_regression() -> Path:
    return sorted(p for p in (ROOT / "reports/phase13a/regression").glob("2*") if (p / "summary.json").exists())[-1]


def _named_outcomes(reg: Path) -> dict:
    from regression import junit_outcomes
    now = {**junit_outcomes(reg / "junit_venv.xml"), **junit_outcomes(reg / "junit_venv-ml.xml")}
    out = {}
    for label, prefix in NAMED_TESTS.items():
        hits = {k: v for k, v in now.items() if k == prefix or (prefix.endswith("::") and k.startswith(prefix))}
        out[label] = {"tests": len(hits), "all_passed": bool(hits) and all(v == "passed" for v in hits.values())}
    return out


def diagnosis() -> dict:
    """The §18.2 matrix with its supporting figures, read from the committed evidence (no recommendation)."""
    m5, m6 = _ev("phase13a_m5.json"), _ev("phase13a_m6.json")
    h, met = m6["ac6"]["hypotheses"], m6["metrics_primary"]
    learners = m6["diagnostic_learners"]
    rows = {
        "lack_of_sequential_advantage": {
            "evidence": {"rl_minus_rb2_procedure": h["RB-2/procedure"]["estimate"],
                         "or_p_mean_return": met["OR-P"]["mean_return"], "rb2_mean_return": met["RB-2"]["mean_return"],
                         "l_pb_minus_rl_by_regime": {r: v["L_pb"]["estimate"] for r, v in learners.items()},
                         "ac16_rl_minus_rb2_range": [min(c["estimate"] for c in m6["ac16"]["conditions"]),
                                                     max(c["estimate"] for c in m6["ac16"]["conditions"])],
                         "ac3_pass": _ev("phase13a_ac3.json")["ac3"]["ac3_pass"]},
            "indicated": True},
        "reward_function_limitations": {
            "evidence": {"engagement_outcomes_equal_rl_rb2_st_a": all(
                met[p][k] == met["RB-2"][k] for p in ("RL-1501", "ST-A")
                for k in ("mean_final_dwell_s", "mean_commands_seen", "mean_command_types_seen", "mean_labels_seen")),
                "st_a_gap_by_family": h["ST-A/procedure"]["per_family"],
                "or_p_ear": met["OR-P"]["risk"]["ear"],
                "ear_by_seed": {k: met[k]["risk"]["ear"] for k in met if k.startswith("RL-")}},
            "indicated": True},
        "partial_observability": {
            "evidence": {"delta_by_regime": {r: {k: v[k]["estimate"] for k in ("L_p", "L_b", "L_pb")}
                                             for r, v in learners.items()},
                         "materiality": 0.84,
                         "any_material": any(v[k]["material"] for v in learners.values() for k in ("L_p", "L_b", "L_pb"))},
            "indicated": False, "note": "learners' partial coverage can bias their effects downward (spec §9 item 4)"},
        "assumption_sensitivity": {
            "evidence": {"grid_points": sum(m6["v6_grid_points_evaluated"].values()),
                         "rl_minus_rb2_all_zero": all(c["estimate"] == 0.0 for c in m6["ac16"]["conditions"]),
                         "transfer": m6["transfer"]},
            "indicated": False},
        "learning_process_failure": {
            "evidence": {"seeds_converged_at_final": m5["ac7"]["seeds_converged_at_final"],
                         "ac2b_every_seed_meets": m5["ac2b"]["every_seed_meets"],
                         "differs_from_rb2_covered": m6["deployed_differs_from_rb_2_share"],
                         "learned_return_equals_rb2": all(met[k]["mean_return"] == met["RB-2"]["mean_return"]
                                                          for k in met if k.startswith("RL-"))},
            "indicated": "partial", "note": "AC-7 and AC-2b fail and seeds differ in state 52, but the learned "
                                            "return equals the attainable ceiling"}}
    return {"format": "cdp-13a-diagnosis-v1", "spec": "§18.2", "causes": rows,
            "recommendation": None, "note": "No change to the reward, state space or algorithm is recommended; any "
                                            "change needs a separate proposal and owner decision (§18.2)."}


def cmd_bundle(args) -> int:
    from ai_core.rl_training import policy_table as PT
    from ai_core.rl_training import validator
    from ai_core.rl_training.canonical import write_json
    d, man, stored = _run()
    tmp = M7 / "bundle.tmp"
    if tmp.exists():
        shutil.rmtree(tmp)
    dep = validator.write_bundle(tmp, stored.table, alpha=stored.params.alpha, gamma=stored.params.gamma,
                                 date_yyyymmdd=BUNDLE_DATE, coverage_status="frozen (D-202, G3-19)",
                                 saved_at_utc=man["ended_at_utc"])
    evaluated = json.loads((M5.M5 / "policy_tables" / f"{M5.DESIGNATED}.json").read_text())
    if json.loads((tmp / "policy_table.json").read_text())["entries"] != evaluated["entries"]:
        raise SystemExit("the bundle's policy table differs from the table evaluated at M6")
    m5, m6, reg = _ev("phase13a_m5.json"), _ev("phase13a_m6.json"), _latest_regression()
    seeds = {str(s): M5._run_dir(s).name for s in M5.SEEDS}
    write_json(tmp / "training_config.json", man["config"])
    write_json(tmp / "training_manifest.json", {**man, "t_seeds_run_ids": seeds, "designated_seed": M5.DESIGNATED,
                                                "bundle_note": NOT_DEPLOYABLE})
    curves = {}
    for s in M5.SEEDS:
        hist = json.loads((M5._run_dir(s) / "analysis/convergence.json").read_text())["history"]
        curves[str(s)] = {"checkpoints": [{"episode": c["episode"], "validation_return": c["validation"]["mean_return"],
                                           "ear": c["safety"]["ear"], "dq_max": c["dq_max"],
                                           "coverage": c["coverage"]["share"], "converged": c["converged"]} for c in hist],
                          "final": m5["e1"][str(s)]["dims_at_final"], "first_met": m5["e1"][str(s)]["first_met"]}
    write_json(tmp / "episode_metrics_summary.json", {"format": "cdp-13a-episode-metrics-v1", "curves": curves,
                                                     "aggregates_only": True})
    write_json(tmp / "evaluation_results.json", {
        "format": "cdp-13a-evaluation-v1", "note": m6["note"],
        "test": {k: m6[k] for k in ("ac6", "ac16", "v9_neutral_control", "transfer", "diagnostic_learners",
                                     "metrics_primary", "deployed_differs_from_rb_2_share", "v6_grid_points_evaluated")},
        "validation_final_runs": {s: {k: v[k] for k in ("validation_return", "vs_rb_2", "converged_at_final")}
                                  for s, v in m5["e1"].items()},
        "ac3": {k: _ev("phase13a_ac3.json")["ac3"][k] for k in ("ac3_pass", "family_composite_pass",
                                                                "family_no_branch_pass", "calibration_rejections")},
        "sources": {n: validator.sha256_file(EVIDENCE / n) for n in
                    ("phase13a_m5.json", "phase13a_m6.json", "phase13a_ac3.json", "phase13a_e2.json")}})
    write_json(tmp / "safety_report.json", {"format": "cdp-13a-safety-v1", "test": m6["safety"],
                                            "validation_c_s_by_seed": {s: v["safety"] for s, v in m5["e1"].items()},
                                            "named_tests": _named_outcomes(reg), "regression_run": reg.name})
    write_json(tmp / "diagnosis.json", diagnosis())
    a6 = m6["ac6"]["hypotheses"]
    (tmp / "training_summary.md").write_text(
        f"# {dep['policy_id']}\n\n**{NOT_DEPLOYABLE}**\n\n"
        f"- Designated seed {M5.DESIGNATED}; run `{man['run_id']}` at `{man['git']['commit'][:7]}` (clean); "
        f"240,000 episodes, configuration D-197/D-198, R+, `rules`, `every_snapshot`.\n"
        f"- Held-out test (M6, single use): RL − RB-2 = {a6['RB-2/artifact']['estimate']:.3f} (artifact) and "
        f"{a6['RB-2/procedure']['estimate']:.3f} (procedure); RL beats ST-A by {a6['ST-A/artifact']['estimate']:.3f}.\n"
        f"- Safety: this seed's EAR is {m6['safety']['primary']['EAR/artifact']['value']:.3f}; the procedure-level "
        f"EAR is {m6['safety']['primary']['EAR/procedure']['value']:.3f} (seeds 1502, 1508, 1509).\n"
        "- Limitations: simulated personas and declared reaction assumptions only; 7 of 144 states learned, the "
        "rest on cdp-fallback-v1; never evidence of real-world deception effectiveness.\n"
        "- Report: docs/phases/PHASE13A_REPORT.md.\n")
    validator.write_sums(tmp)
    res = validator.validate_bundle(tmp)
    if not res.ok:
        raise SystemExit(f"bundle invalid: {res.cause} {res.detail}")
    dest = ARTIFACTS / dep["policy_id"]
    if dest.exists():
        shutil.rmtree(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp.rename(dest)
    print(json.dumps({"policy_id": dep["policy_id"], "qtable_sha256": dep["qtable_sha256"], "valid": True}, indent=2))
    return 0


# ---- AC-10 to AC-12 evidence -----------------------------------------------------------------------------------

def _git(*a) -> str:
    return subprocess.run(["git", *a], cwd=ROOT, capture_output=True, text=True, check=True).stdout


def cmd_evidence(args) -> int:
    from ai_core.rl_training import validator
    from ai_core.rl.store import load_qtable
    bundle = next(p for p in sorted(ARTIFACTS.glob("cdp-policy-*")) if p.is_dir())
    val = validator.validate_bundle(bundle)
    dep = json.loads((bundle / "deployment.json").read_text())
    stored = load_qtable(bundle / "qtable.json")
    d, man, _ = _run()
    repro = json.loads((M7 / "repro.json").read_text())
    reg = _latest_regression()
    summary = json.loads((reg / "summary.json").read_text())
    named = _named_outcomes(reg)
    edited = sorted(_git("diff", "--name-only", "--diff-filter=M", G0_BASE, "HEAD", "--", "tests").split())
    required = ("run_id", "config_sha256", "config", "git", "source_sha256", "environment", "contracts", "seeds",
                "episodes_completed", "checkpoints", "segments", "started_at_utc", "ended_at_utc")
    data = {"phase": "13A", "milestone": "M7", "decisions": ["D-206", "D-207", "D-208"], "git": git_info(),
            "bundle": {"path": str(bundle.relative_to(ROOT)), "policy_id": dep["policy_id"]},
            "ac10": {"validator_ok": val.ok, "cause": val.cause, "qtable_epsilon": stored.params.epsilon,
                     "deployment_epsilon": dep["epsilon"],
                     "not_phase11_table": stored.sha256 != validator.PHASE11_TABLE["payload_sha256"],
                     "regenerates_byte_identically": val.ok},
            "ac11": {"manifest_has_required_fields": all(k in man for k in required),
                     "run_commit": man["git"]["commit"], "tree_clean_at_run": man["git"]["clean"],
                     "bundle_ineligible_reasons": man["final_bundle_ineligible_reasons"],
                     "sha256sums_verify": val.ok,
                     "reproduction": repro,
                     "bundle_qtable_matches_reproduction": repro["qtable_payload_sha256"][1] == dep["qtable_sha256"]},
            "ac12": {"a_pins_unchanged_since_a6_base": _git("diff", "--name-only", BASE_A6, "HEAD", "--",
                                                           "tests/integration/test_controller_pipeline.py") == "",
                     "named_tests": named,
                     "c_protected_paths_changed_since_a6_base": _git("diff", "--name-only", BASE_A6, "HEAD", "--",
                                                                    *PROTECTED).split(),
                     "c_model_sha256_ok": summary["control"]["model_sha256_ok"],
                     "e_regression_run": reg.name, "e_regression_ok": summary["ok"],
                     "e_suites": [{k: s[k] for k in ("venv", "summary_line", "blocked_opens", "counts")} |
                                  {"lost": s["baseline"]["previously_passing_not_passing_now"],
                                   "renamed_and_passing": s["baseline"].get("renamed_and_passing")}
                                  for s in summary["suites"]],
                     "e_existing_tests_edited_since_g0": edited,
                     "e_unapproved_edits": [f for f in edited if f not in APPROVED_TEST_EDITS],
                     "e_excluded_under_d150": summary["exclusions"],
                     "f_known_failures": {"register": "tests/integration/test_router_real.py::"
                                                      "test_router_overhead_over_the_phase8_adapter_is_small",
                                          "g0_final_baseline": "1415 passed, 0 failed in .venv-ml (the test passed)",
                                          "final": "not run: test_router_real.py is a D-150 exclusion; its inputs "
                                                   "(ai_core/classifier, the model) are covered by the control"}}}
    data["checks"] = {"ac10": all(data["ac10"][k] for k in ("validator_ok", "not_phase11_table"))
                      and data["ac10"]["qtable_epsilon"] == 0.0 == data["ac10"]["deployment_epsilon"],
                      "ac11": data["ac11"]["manifest_has_required_fields"] and data["ac11"]["tree_clean_at_run"]
                      and not data["ac11"]["bundle_ineligible_reasons"] and val.ok and repro["reproduces"]
                      and data["ac11"]["bundle_qtable_matches_reproduction"],
                      "ac12": data["ac12"]["a_pins_unchanged_since_a6_base"]
                      and all(v["all_passed"] for v in named.values())
                      and not data["ac12"]["c_protected_paths_changed_since_a6_base"]
                      and data["ac12"]["c_model_sha256_ok"] and data["ac12"]["e_regression_ok"]
                      and not data["ac12"]["e_unapproved_edits"]}
    (EVIDENCE / "phase13a_m7.json").write_text(json.dumps(data, indent=2, default=str) + "\n")
    print(json.dumps(data["checks"], indent=2))
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["repro", "bundle", "evidence"])
    args = ap.parse_args(argv)
    return {"repro": cmd_repro, "bundle": cmd_bundle, "evidence": cmd_evidence}[args.cmd](args)


if __name__ == "__main__":
    raise SystemExit(main())
