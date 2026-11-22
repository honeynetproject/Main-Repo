#!/usr/bin/env python3
"""Phase 13C simulator runs T0 and T1 (PHASE13C_SPECIFICATION §7; D-314, D-317, D-318). Every result is [SIM].

    t0       random-policy (and static/rule) calibration runs on VALIDATION personas ->
             docs/phases/evidence/phase11v2_state_gate_sim.json  (state gate, OI-R1)
             docs/phases/evidence/phase12v2_calibration.json     (reward calibration, OI-R2)
    t1       simulator pre-training: S agent seeds x E episodes on TRAIN personas, learning curves on validation
             personas, final tables -> reports/phase13c/t1/ (git-ignored) and docs/phases/evidence/phase13c_t1.json
    heldout  the ONE held-out evaluation of the final tables against Random, Static-A and cdp-rule-v2 (refuses to
             run twice: it writes a marker next to the evidence)
    bundle   export the candidate cdp-adaptive-bundle-v1 (the validation-selected seed) with a provenance manifest
    --check  (t0) exit 1 if the committed evidence differs from a fresh run

The criteria below were fixed in this file before the first T0 run (the evidence records this file's SHA-256).
Calibration uses validation personas only (PHASE12_V2_SPECIFICATION §4); the held-out set is touched once, at the
end of T1, and nothing is changed after it.
"""
from __future__ import annotations

import argparse
import hashlib
import itertools
import json
import math
import os
import subprocess
import sys
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
for _p in (str(ROOT), str(HERE)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import analysis as A  # noqa: E402
import personas as P  # noqa: E402
import sim as S  # noqa: E402
from ai_core.adaptive import reward as R  # noqa: E402
from ai_core.adaptive.agent import AdaptiveAgent, AgentConfig  # noqa: E402
from ai_core.adaptive.state import FEATURES, N_STATES, STATE_VERSION  # noqa: E402

EVIDENCE = ROOT / "docs" / "phases" / "evidence"
REPORTS = ROOT / "reports" / "phase13c"
POLICIES_T0 = ("random", "static-a", "static:SAFE_BASELINE", "static:PROFILE_B", "static:PROFILE_C",
               "static:PROFILE_D", "static:PROFILE_E", "static:PROFILE_F", "static:PROFILE_G", "rule-v2")
T0 = {"val_sessions": 700, "policies": list(POLICIES_T0)}
# ---- criteria, fixed before the first T0 run ------------------------------------------------------------------
CRITERIA = {
    # Phase 12 v2 spec §4, made operational (thresholds belong to the 13C plan, D-268):
    "C1_max_component_share_per_family": 0.70,      # random policy; share of sum |component| over all transitions
    "C2_unforced_largest_action_share_max": 0.40,   # random policy; decisions where P(s) offers a choice
    "C2_unforced_entropy_min_bits": 0.75 * math.log2(9),
    "C3_nonreactive_families": ["P2", "P7"],
    "C3_max_mean_advantage_vs_static_a": 0.25,      # one switch cost: no policy may GAIN more from controls
    # Phase 11 v2 spec §3.3, made operational:
    "SG_live_budget_sessions": 1500,                # T2 provisional N (spec §7)
    "SG_min_expected_visits": 10,
    "SG_min_decision_mass_covered": 0.90,           # share of decisions in states expected to get >= 10 visits
}
# C1 as applied after the owner's decision of 2026-11-22 (D-319): pooled over the validation population; the
# per-family shares stay in the evidence as a diagnostic (P6 can only ever earn novelty).
C1_SCOPE = "pooled (D-319); per-family reported as a diagnostic"
# Every calibration run is logged (PHASE12_V2_SPECIFICATION §4). Runs 1-3 are summarized here; run 4 is this file's.
CALIBRATION_LOG = [
    {"run": 1, "date": "2026-11-22", "reward": "cdp-adaptive-reward-v1", "config": "provisional (novelty 1.0)",
     "result": "state gate pass (124 states, decision mass 0.98); C1 per family FAIL (novelty share P2 0.81, P4 0.75,"
               " P6 0.93, P7 0.75); C2 pass (unforced largest share 0.124, entropy 3.15 bits); C3 FAIL "
               "(static:PROFILE_B +0.81 on P2, +1.04 on P7; download_simulated engagement)"},
    {"run": 2, "date": "2026-11-22", "reward": "v1 with download_simulated rows removed (exploration wrapper)",
     "config": "provisional", "result": "C3 worst mean advantage +0.207 (static:PROFILE_D and rule-v2 on P2: "
                                         "blind reads of a decoy path); P1 static:PROFILE_B advantage +3.52"},
    {"run": 3, "date": "2026-11-22", "reward": "cdp-adaptive-reward-v1", "config": "novelty 1.0/0.8/0.7/0.6",
     "result": "random policy, pooled novelty share 0.728/0.681/0.651/0.616; per family P6 stays >= 0.889"},
]
T1 = {"agent_seeds": [0, 1, 2, 3, 4], "episodes": 30000, "eval_every": 1500, "val_sessions": 280,
      "heldout_sessions": 1400, "epsilon_start": 1.0, "epsilon_floor": 0.05,
      "epsilon_reaches_floor_at_share": 0.6, "updates_per_episode_estimate": 8.0}
HELDOUT_CRITERION = ("AC13C-5 [SIM]: for the validation-selected candidate, mean held-out return minus the "
                     "baseline's mean return on the same personas > 0 with the one-sided 95% paired bootstrap lower "
                     "bound > 0, against Random AND against Static-A. cdp-rule-v2 is reported, not gated.")


def sha256(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def code_hashes() -> dict:
    files = ["scripts/phase13c/personas.py", "scripts/phase13c/sim.py", "scripts/phase13c/train.py",
             "scripts/phase13c/analysis.py", "scripts/phase13c/stock_model.json",
             "cowrie/extension/cdpdeception_core.py", "ai_core/adaptive/features.py", "ai_core/adaptive/state.py",
             "ai_core/adaptive/decision_points.py", "ai_core/adaptive/tracker.py", "ai_core/adaptive/agent.py",
             "ai_core/adaptive/reward.py", "deploy/policy/permitted_actions.json"]
    return {f: sha256(ROOT / f) for f in files}


def git_head() -> str:
    try:
        return subprocess.run(["git", "-C", str(ROOT), "rev-parse", "HEAD"], capture_output=True, text=True,
                              check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def episodes(world, split: str, n: int, policy_name: str, *, start: int = 0, agent=None, reward_config=None,
             mode: str = "act-learn") -> list:
    out = []
    for fam, seed, j in P.instances(split, n, start):
        pol = agent if (agent is not None and policy_name == "learn") else S.Policy(
            policy_name, seed=seed, agent=agent)
        r = S.run_episode(world, S.EpisodeSpec(fam, seed, split), policy=pol, mode=mode, reward_config=reward_config)
        r.pop("lines", None)
        out.append(r)
    return out


# ---- T0 -----------------------------------------------------------------------------------------------------------

def state_gate(runs: dict) -> dict:
    domains = dict(FEATURES)
    rnd = A.decisions_of(runs["random"])
    union = [d for name in POLICIES_T0 for d in A.decisions_of(runs[name])]
    visits = Counter(d["state_id"] for d in rnd)
    reach = Counter(d["state_id"] for d in union)
    sessions = len(runs["random"])
    per_session = len(rnd) / sessions
    budget = CRITERIA["SG_live_budget_sessions"]
    expected = {s: v / sessions * budget for s, v in visits.items()}
    k = CRITERIA["SG_min_expected_visits"]
    covered = sum(v for s, v in visits.items() if expected[s] >= k) / len(rnd)
    beh = ("stage", "tempo", "last_reaction", "risk")
    combos = Counter(tuple(d["features"][f] for f in beh) for d in union)
    forecast = {str(m): sum(1 for e in expected.values() if e >= m) for m in (1, 5, 10, 30, 100)}
    marg = {f: {v: sum(d["features"][f] == v for d in rnd) for v in domains[f]} for f, _ in FEATURES}
    marg_union = {f: {v: sum(d["features"][f] == v for d in union) for v in domains[f]} for f, _ in FEATURES}
    fam = {}
    for f in P.FAMILIES:
        ds = [d for r in runs["random"] if r["family"] == f for d in r["decisions"]]
        fam[f] = {"decisions": len(ds), "distinct_states": len({d["state_id"] for d in ds}),
                  "stage": dict(Counter(d["features"]["stage"] for d in ds)),
                  "tempo": dict(Counter(d["features"]["tempo"] for d in ds))}
    passed = covered >= CRITERIA["SG_min_decision_mass_covered"]
    return {
        "gate": "Phase 11 v2 state gate (spec §3.3, AC11v2-5, OI-R1), simulator half",
        "evidence_label": "[SIM] cdp-adaptive-sim-v1 under cdp-personas-v2 validation personas; not [LAB]",
        "state_version": STATE_VERSION,
        "random_policy": {"sessions": sessions, "decisions": len(rnd), "decisions_per_session": per_session,
                          "distinct_states": len(visits), "visits_per_state": {str(s): v for s, v in
                                                                               sorted(visits.items())},
                          "feature_value_visits": marg},
        "all_t0_policies": {"decisions": len(union), "distinct_states": len(reach),
                            "never_visited_states": N_STATES - len(reach), "feature_value_visits": marg_union,
                            "behaviour_combinations_visited": len(combos), "behaviour_combinations_nominal": 54,
                            "behaviour_never_visited": sorted("|".join(c) for c in itertools.product(
                                *(domains[f] for f in beh)) if c not in combos)},
        "per_family_random": fam,
        "coverage_forecast": {"live_budget_sessions": budget, "expected_decisions": per_session * budget,
                              "states_with_expected_visits_at_least": forecast,
                              "decision_mass_in_states_with_expected_visits_at_least_k": covered, "k": k},
        "criterion": {"SG_min_decision_mass_covered": CRITERIA["SG_min_decision_mass_covered"], "pass": passed},
    }


def calibration(runs: dict, config: R.RewardConfig) -> dict:
    rnd = runs["random"]
    shares = A.family_component_shares(rnd)
    c1 = {f: max(v.values()) if v else 0.0 for f, v in shares.items()}
    pooled = A.component_shares(A.updates_of(rnd))
    col = A.unforced_collapse(rnd)
    un = col["unforced"]
    c2 = {"unforced_largest_share": un["largest_share"], "unforced_entropy_bits": un["entropy_bits"]}
    adv = {}
    for name in POLICIES_T0:
        if name == "static-a":
            continue
        row = {}
        for f in CRITERIA["C3_nonreactive_families"]:
            a = [r for r in runs[name] if r["family"] == f]
            b = [r for r in runs["static-a"] if r["family"] == f]
            row[f] = A.paired_bootstrap(*A.paired_by_item(a, b), seed=f"t0|c3|{name}|{f}")
        adv[name] = row
    worst = max(v["mean_diff"] for row in adv.values() for v in row.values())
    returns = {name: {"overall": A.describe([r["return"] for r in runs[name]]), "by_family": A.by_family(runs[name])}
               for name in POLICIES_T0}
    return {
        "gate": "Phase 12 v2 reward calibration (spec §4, AC12v2-4, OI-R2), simulator only, validation personas",
        "evidence_label": "[SIM] cdp-adaptive-sim-v1 under cdp-personas-v2 validation personas; not [LAB]",
        "reward_version": R.REWARD_VERSION, "config": config.to_dict(), "config_sha256": config.config_sha256(),
        "bounds": R.bounds(config),
        "C1_scope": C1_SCOPE, "C1_component_shares_random_pooled": pooled,
        "C1_max_share_pooled": max(pooled.values()),
        "C1_pass": max(pooled.values()) <= CRITERIA["C1_max_component_share_per_family"],
        "C1_diagnostic_shares_random_by_family": shares, "C1_diagnostic_max_share_by_family": c1,
        "C1_diagnostic_families_above_threshold": sorted(f for f, v in c1.items()
                                                          if v > CRITERIA["C1_max_component_share_per_family"]),
        "calibration_log": CALIBRATION_LOG + [{"run": 4, "date": "2026-11-22", "reward": R.REWARD_VERSION,
                                               "config_sha256": config.config_sha256(), "result": "this file"}],
        "C2_collapse_random": col,
        "C2_pass": (c2["unforced_largest_share"] <= CRITERIA["C2_unforced_largest_action_share_max"]
                    and c2["unforced_entropy_bits"] >= CRITERIA["C2_unforced_entropy_min_bits"]),
        "C3_nonreactive_advantage_vs_static_a": adv, "C3_worst_mean_advantage": worst,
        "C3_pass": worst <= CRITERIA["C3_max_mean_advantage_vs_static_a"],
        "component_totals_by_policy": {name: A.component_totals(runs[name]) for name in POLICIES_T0},
        "returns_by_policy": returns,
    }


def t0(config: R.RewardConfig = R.DEFAULT_CONFIG) -> tuple:
    world = S.World.load()
    runs = {name: episodes(world, "val", T0["val_sessions"], name, reward_config=config) for name in POLICIES_T0}
    common = {"t0": T0, "criteria": CRITERIA, "world": world.identity(), "code_sha256": code_hashes(),
              "personas_sha256": P.library_sha256()}
    return {**common, **state_gate(runs)}, {**common, **calibration(runs, config)}, runs


# ---- T1 -----------------------------------------------------------------------------------------------------------

def agent_config(seed: int) -> AgentConfig:
    total = T1["episodes"] * T1["updates_per_episode_estimate"] * T1["epsilon_reaches_floor_at_share"]
    decay = math.exp(math.log(T1["epsilon_floor"] / T1["epsilon_start"]) / total)
    return AgentConfig(epsilon_start=T1["epsilon_start"], epsilon_floor=T1["epsilon_floor"],
                       epsilon_decay=round(decay, 10), seed=seed)


def evaluate(world, agent, split: str, n: int, config, start: int = 0) -> list:
    return episodes(world, split, n, "greedy", agent=agent, reward_config=config, start=start)


def train_seed(args) -> dict:
    seed, config_dict, out_dir = args
    config = R.RewardConfig(**{k: v for k, v in config_dict.items() if k != "version"})
    world = S.World.load()
    agent = AdaptiveAgent(agent_config(seed))
    curve, train_returns = [], []
    E, every = T1["episodes"], T1["eval_every"]
    for e, (fam, pseed, _j) in enumerate(P.instances("train", E, start=seed * E)):
        r = S.run_episode(world, S.EpisodeSpec(fam, pseed, "train"), policy=agent, mode="act-learn",
                          reward_config=config)
        train_returns.append(r["return"])
        if (e + 1) % every == 0:
            val = evaluate(world, agent, "val", T1["val_sessions"], config)
            curve.append({"episodes": e + 1, "updates": agent.updates, "epsilon": agent.epsilon(),
                          "val_mean_return": A.mean([x["return"] for x in val]),
                          "val_by_family": {f: v["mean"] for f, v in A.by_family(val).items()},
                          "train_mean_return_window": A.mean(train_returns[-every:]),
                          "states_in_table": len(agent.q)})
    from ai_core.adaptive import store
    path = Path(out_dir) / f"seed{seed}" / "qtable.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = store.save(agent, path)
    return {"seed": seed, "curve": curve, "qtable": str(path.relative_to(ROOT)), "qtable_sha256": sha256(path),
            "payload_sha256": doc.get("payload_sha256"), "updates": agent.updates,
            "config": agent.config.to_dict(), "config_sha256": agent.config.sha256()}


def t1(config: R.RewardConfig, workers: int = 5) -> dict:
    out_dir = REPORTS / "t1"
    out_dir.mkdir(parents=True, exist_ok=True)
    world = S.World.load()
    baselines = {name: A.mean([r["return"] for r in episodes(world, "val", T1["val_sessions"], name,
                                                               reward_config=config)])
                 for name in ("random", "static-a", "rule-v2")}
    with ProcessPoolExecutor(max_workers=workers) as ex:
        seeds = list(ex.map(train_seed, [(s, config.to_dict(), str(out_dir)) for s in T1["agent_seeds"]]))
    final = {s["seed"]: s["curve"][-1]["val_mean_return"] for s in seeds}
    candidate = max(final, key=lambda s: (final[s], -s))
    return {"run": "T1 simulator pre-training", "evidence_label": "[SIM]", "t1": T1,
            "reward_config_sha256": config.config_sha256(), "reward_config": config.to_dict(),
            "world": world.identity(), "code_sha256": code_hashes(), "git_head": git_head(),
            "validation_baselines_mean_return": baselines, "seeds": seeds,
            "candidate_selection": "the seed with the highest final validation mean return (ties: lowest seed)",
            "candidate_seed": candidate, "heldout_criterion": HELDOUT_CRITERION}


def heldout(t1_doc: dict, config: R.RewardConfig) -> dict:
    from ai_core.adaptive import store
    marker = EVIDENCE / ".phase13c_heldout_done"
    if marker.exists():
        raise SystemExit("the held-out evaluation has already run once (D-317); it is not repeated")
    marker.write_text(json.dumps({"t1_reward_config_sha256": t1_doc["reward_config_sha256"]}) + "\n")
    world = S.World.load()
    n = T1["heldout_sessions"]
    base = {name: episodes(world, "heldout", n, name, reward_config=config) for name in ("random", "static-a",
                                                                                         "rule-v2")}
    fams = list(P.FAMILIES)
    res = {"criterion": HELDOUT_CRITERION, "sessions": n, "baselines": {
        name: {"overall": A.describe([r["return"] for r in v]), "by_family": A.by_family(v)}
        for name, v in base.items()}, "seeds": {}}
    for s in t1_doc["seeds"]:
        agent = store.load(ROOT / s["qtable"])
        rl = evaluate(world, agent, "heldout", n, config)
        res["seeds"][str(s["seed"])] = {
            "overall": A.describe([r["return"] for r in rl]), "by_family": A.by_family(rl),
            "vs": {name: A.compare(rl, base[name], seed=f"heldout|{s['seed']}|{name}", families=fams)
                   for name in base},
            "collapse": A.unforced_collapse(rl), "component_shares": A.family_component_shares(rl)}
    c = res["seeds"][str(t1_doc["candidate_seed"])]["vs"]
    res["candidate_seed"] = t1_doc["candidate_seed"]
    res["AC13C_5_pass"] = all(c[b]["overall"]["mean_diff"] > 0 and c[b]["overall"]["one_sided_lower"] > 0
                              for b in ("random", "static-a"))
    return res


def bundle(t1_doc: dict, out_dir: Path) -> dict:
    from ai_core.adaptive import store
    s = next(x for x in t1_doc["seeds"] if x["seed"] == t1_doc["candidate_seed"])
    prov = {"commit": {"git_head": git_head(), "working_tree": "uncommitted 13C files; hashes in code_sha256",
                       "code_sha256": t1_doc["code_sha256"]},
            "persona_set": {"library": P.LIBRARY_VERSION, "sha256": P.library_sha256(), "split": "train",
                            "start": s["seed"] * T1["episodes"], "episodes": T1["episodes"]},
            "seeds": {"agent_seed": s["seed"], "persona_domain": "cdp-13c-train-v1", "sim": S.SIM_VERSION,
                      "reward_config_sha256": t1_doc["reward_config_sha256"]},
            "episodes": T1["episodes"]}
    return store.export_bundle(ROOT / s["qtable"], out_dir, prov)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("t0")
    a.add_argument("--check", action="store_true")
    a.add_argument("--config", type=Path, default=None, help="a cdp-adaptive-reward-config-v1 JSON (default: "
                                                             "the provisional values)")
    a.add_argument("--out-dir", type=Path, default=EVIDENCE)
    b = sub.add_parser("t1")
    b.add_argument("--config", type=Path, default=None)
    b.add_argument("--workers", type=int, default=5)
    sub.add_parser("heldout").add_argument("--config", type=Path, default=None)
    c = sub.add_parser("bundle")
    c.add_argument("--out", type=Path, required=True)
    args = ap.parse_args(argv)
    config = R.DEFAULT_CONFIG
    if getattr(args, "config", None):
        d = json.loads(args.config.read_text())
        config = R.RewardConfig(**{k: v for k, v in d.items() if k != "version"})
    if args.cmd == "t0":
        gate, cal, _runs = t0(config)
        texts = {args.out_dir / "phase11v2_state_gate_sim.json": gate,
                 args.out_dir / "phase12v2_calibration.json": cal}
        texts = {p: json.dumps(doc, indent=1, sort_keys=True) + "\n" for p, doc in texts.items()}
        if args.check:
            same = all(p.is_file() and p.read_text() == t for p, t in texts.items())
            print("evidence matches" if same else "evidence differs from a fresh run")
            return 0 if same else 1
        for p, t in texts.items():
            p.write_text(t)
        print(json.dumps({"state_gate_pass": gate["criterion"]["pass"], "C1": cal["C1_pass"], "C2": cal["C2_pass"],
                          "C3": cal["C3_pass"], "distinct_states": gate["all_t0_policies"]["distinct_states"]}))
        return 0
    if args.cmd == "t1":
        doc = t1(config, args.workers)
        (EVIDENCE / "phase13c_t1.json").write_text(json.dumps(doc, indent=1, sort_keys=True) + "\n")
        print(json.dumps({s["seed"]: s["curve"][-1]["val_mean_return"] for s in doc["seeds"]}))
        return 0
    t1_doc = json.loads((EVIDENCE / "phase13c_t1.json").read_text())
    if args.cmd == "heldout":
        doc = heldout(t1_doc, config)
        (EVIDENCE / "phase13c_heldout.json").write_text(json.dumps(doc, indent=1, sort_keys=True) + "\n")
        print(json.dumps({"AC13C_5_pass": doc["AC13C_5_pass"], "candidate": doc["candidate_seed"]}))
        return 0
    m = bundle(t1_doc, args.out)
    print(json.dumps(m, indent=1, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
