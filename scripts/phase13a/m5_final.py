"""Phase 13A M5: final training under the frozen pre-registration (D-197, D-198, D-200, D-202, D-205).

    python3 scripts/phase13a/m5_final.py caches      # per-seed `rules` router caches, 240,000 episodes, 2 at a time
    python3 scripts/phase13a/m5_final.py run         # E1 seeds 1501-1510 and E0 (AC-2b) seeds 1501-1510; resumable
    python3 scripts/phase13a/m5_final.py evidence    # analyses -> docs/phases/evidence/phase13a_m5.json

E1: α visit-count ω 0.8, ε exponential 1.0→0.01 over 96,000 episodes, γ 0.9, max_steps 50; R+, default H point,
`every_snapshot`, `rules`; 240,000 episodes with convergence monitored at every checkpoint and no early stop
(D-205 P1). E0: the M2 correctness configuration at 240,000 episodes (D-200). Transitions are logged. Runs,
caches and policy tables go to the git-ignored `reports/phase13a/m5/`. The sealed test set is not touched.

Analyses (D-205): AC-7 (every seed converged at its final checkpoint; agreement across seeds, P2), AC-8 (coverage
target 7 of 8 on every seed, P3), AC-2b (95% on every E0 seed), the §9 aliasing indicators pooled over the final
runs' training transitions, and the per-seed policy tables.
"""
from __future__ import annotations

import argparse
import json
import math
import subprocess
import sys
import time
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
M5 = ROOT / "reports/phase13a/m5"
EVIDENCE = ROOT / "docs/phases/evidence"
SEEDS = tuple(range(1501, 1511))
DESIGNATED = 1501
EPISODES, INTERVAL = 240_000, 2000
LABEL = "a=vc0.8,e=exp1.0>0.01/96000,g=0.9"
LEARNING = {"gamma": 0.9, "alpha": {"kind": "visit_count", "omega": 0.8},
            "epsilon": {"kind": "exponential_decay", "start": 1.0, "end": 0.01, "decay_episodes": 96_000},
            "max_steps": 50}
COVERAGE_TARGET, AGREE_SEEDS, AGREE_STATES, SE_WINDOW = 0.875, 0.8, 0.9, 0.1
SUPPORTED = (0, 1, 2, 8)
BUDGET_FLAGS = ("alignment_exhausted", "novelty_exhausted", "engagement_exhausted")


def cache_path(seed: int) -> Path:
    return M5 / "caches" / f"train-{seed}.sqlite"


def cmd_caches(args) -> int:
    (M5 / "caches").mkdir(parents=True, exist_ok=True)

    def build(seed):
        if cache_path(seed).exists():
            return seed, "exists"
        sp = M5 / "caches" / f"train-{seed}.spec.json"
        sp.write_text(json.dumps({"train": [{"master_seed": seed, "episodes": EPISODES}], "val_per_family": 100,
                                  "cadences": ["every_snapshot"], "points": [{"regime": "R+", "point": {}}]},
                                 sort_keys=True))
        proc = subprocess.run([str(ROOT / ".venv/bin/python"), "scripts/phase13a/build_router_cache.py", "cache",
                               str(sp), str(cache_path(seed)), "--variant", "rules"], cwd=ROOT, capture_output=True,
                              text=True)
        if proc.returncode:
            raise SystemExit(f"cache build failed for seed {seed}: {proc.stderr[-2000:]}")
        return seed, "built"
    with ThreadPoolExecutor(max_workers=2) as pool:
        for seed, msg in pool.map(build, SEEDS):
            print(seed, msg, flush=True)
    from ai_core.rl_training.canonical import sha256_file
    (M5 / "caches" / "caches.json").write_text(json.dumps({str(s): sha256_file(cache_path(s)) for s in SEEDS},
                                                          indent=2) + "\n")
    return 0


def e1_config(seed: int, shas: dict | None = None) -> dict:
    m4 = json.loads((EVIDENCE / "phase13a_m4.json").read_text())
    rule = {"kind": "convergence", "stop_on_convergence": False, "wall_clock_cap_s": 6 * 3600, "W": 5, "delta": 0.1,
            "span_fraction": 0.1, "budget_factor": 2, "n_min": 100, "k_min": 30, "coverage_target": COVERAGE_TARGET,
            "level": 0.95, "reachable_states": m4["reachable_states"]["primary"]["states"],
            "validation": {"per_family": 100, "eval_seed": 4401, "bootstrap": 1000,
                           "nim": {"kind": "absolute", "value": 0.84}},
            "safety": {"ear_margin": 0.0, "raf_margin": 0.0}}
    shas = shas or json.loads((M5 / "caches" / "caches.json").read_text())
    return {"schema": "cdp-train-config-v1",
            "environment": {"id": "E1", "scenario_catalogue": "cdp-personas-v1", "apply_delay": 0,
                            "response_model": {"version": "cdp-response-v1", "regime": "R+", "h_point": {}}},
            "support_model": {"id": "cdp-support-v1"},
            "classification": {"mode": "router-cache", "variant": "rules", "cadence": "every_snapshot",
                               "cache_sha256": shas[str(seed)], "token_table_sha256": None},
            "inputs": {"router_cache": str(cache_path(seed).relative_to(ROOT)), "token_table": None},
            "learning": LEARNING,
            "budget": {"stopping_rule": rule, "hard_cap_episodes": EPISODES, "checkpoint_interval": INTERVAL},
            "seeds": {"master_seed": seed}, "metrics": {"window_episodes": 1000},
            "logging": {"compress": True, "transitions": True}, "output": {"root": str((M5 / "runs").relative_to(ROOT))}}


def _job(job):
    kind, seed = job
    if kind == "E1":
        import m4_study
        return {"kind": "E1", **m4_study.run_one((LABEL, seed, e1_config(seed)))}
    import m4_ac2b
    return {"kind": "E0", **m4_ac2b.budget_one((seed, EPISODES, M5 / "e0_runs"))}


def cmd_run(args) -> int:
    jobs = [("E1", s) for s in SEEDS] + [("E0", s) for s in SEEDS]
    out, t0 = [], time.perf_counter()
    with ProcessPoolExecutor(max_workers=4) as pool:
        for r in pool.map(_job, jobs):
            out.append(r)
            print(f"[{time.perf_counter() - t0:.0f}s] {r['kind']} seed {r['seed']} done", flush=True)
    (M5 / "runs.json").write_text(json.dumps({"runs": out, "wall_s": round(time.perf_counter() - t0, 1)}, indent=1) + "\n")
    return 0


# ---- analyses (pure functions, tested) ---------------------------------------------------------------------------

def new_acc() -> dict:
    return {"targets": defaultdict(lambda: [0, 0.0, 0.0]), "hp": defaultdict(Counter), "hb": defaultdict(Counter),
            "groups": defaultdict(lambda: [0, 0.0, 0.0]), "by_step": defaultdict(lambda: [0, 0])}


def accumulate(acc: dict, records, se_from_episode: int) -> dict:
    """One pass over a run's transition records: update-target moments per (s, a) over the SE window (D-205 P2),
    and the §9 aliasing accumulators over every non-closing training decision."""
    first_step = {}
    for r in records:
        s, a, ep = r["state_id"], r["action_id"], r["episode_index"]
        if ep >= se_from_episode:
            m = acc["targets"][(s, a)]
            m[0] += 1; m[1] += r["target"]; m[2] += r["target"] ** 2
        if r["outcome"] is None:                     # closing decision: no outcome (D-123)
            continue
        hp = r["profile_before"]
        hb = tuple(bool(r["budget_before"][k]) for k in BUDGET_FLAGS)
        acc["hp"][s][hp] += 1
        acc["hb"][s][hb] += 1
        if a in SUPPORTED:
            for key in ((s, a, "p", hp), (s, a, "b", hb), (s, a, "pb", (hp, hb)), (s, a, "all", None)):
                g = acc["groups"][key]
                g[0] += 1; g[1] += r["reward"]; g[2] += r["reward"] ** 2
        t = r["global_step"] - first_step.setdefault(ep, r["global_step"])
        st = acc["by_step"][t]
        st[0] += 1; st[1] += any(hb)
    return acc


def merge(accs) -> dict:
    out = new_acc()
    for acc in accs:
        for name in ("targets", "groups", "by_step"):
            for k, v in acc[name].items():
                for i, x in enumerate(v):
                    out[name][k][i] += x
        for name in ("hp", "hb"):
            for k, c in acc[name].items():
                out[name][k].update(c)
    return out


def target_sd(m) -> float | None:
    n, s1, s2 = m
    return math.sqrt(max(s2 - s1 * s1 / n, 0.0) / (n - 1)) if n >= 2 else None


def agreement(docs: dict, targets: dict) -> dict:
    """AC-7 agreement (D-205 P2). ``docs``: seed -> policy table; ``targets``: seed -> {(s, a): [n, sum, sumsq]}."""
    seeds, decisive, rows = sorted(docs), [], []
    for s in range(144):
        votes = 0
        for seed in seeds:
            e = docs[seed]["entries"][s]
            if e["source"] != "learned":
                continue
            top = sorted(SUPPORTED, key=lambda a: e["q_row"][a], reverse=True)[:2]
            sds = [target_sd(targets[seed].get((s, a), [0, 0.0, 0.0])) for a in top]
            if None in sds:
                continue
            se = math.sqrt(sum((sd / math.sqrt(e["visits_by_action"][a])) ** 2 for sd, a in zip(sds, top)))
            votes += e["margin"] >= 2 * se and e["margin"] > 0
        if votes > len(seeds) / 2:
            acts = Counter(docs[seed]["entries"][s]["action_id"] for seed in seeds)
            act, n = acts.most_common(1)[0]
            decisive.append(s)
            rows.append({"state_id": s, "decisive_in_seeds": votes, "modal_action": act, "seed_share": n / len(seeds),
                         "agrees": n / len(seeds) >= AGREE_SEEDS})
    share = sum(r["agrees"] for r in rows) / len(rows) if rows else None
    return {"decisive_states": decisive, "states": rows, "agreeing_share": share,
            "meets": None if share is None else share >= AGREE_STATES,
            "definition": "decisive: covered and top-two margin >= 2 SE (SE of Q(s,a) = sd of logged update targets "
                          "over the last 10% of episodes / sqrt(N(s,a))) in a majority of seeds; a state agrees when "
                          ">= 80% of seeds deploy its modal action; AC-7 agreement needs >= 90% of decisive states"}


def eta2(groups: dict, s: int, a: int, kind: str):
    tot = groups.get((s, a, "all", None))
    if not tot or tot[0] < 2:
        return None
    n, s1, s2 = tot
    ss_total = s2 - s1 * s1 / n
    if ss_total <= 1e-12:
        return None
    ss_between = sum(g[1] ** 2 / g[0] for k, g in groups.items() if k[:3] == (s, a, kind)) - s1 * s1 / n
    return max(0.0, min(1.0, ss_between / ss_total))


def aliasing(acc: dict) -> dict:
    states = {}
    for s in sorted(acc["hp"]):
        n = sum(acc["hp"][s].values())
        states[str(s)] = {"decisions": n,
                          "h_p_mismatch_share": 1 - max(acc["hp"][s].values()) / n,
                          "h_b_mismatch_share": 1 - max(acc["hb"][s].values()) / n,
                          "reward_variance_explained": {str(a): {k: eta2(acc["groups"], s, a, k) for k in ("p", "b", "pb")}
                                                        for a in SUPPORTED}}
    by_step = {str(t): v[1] / v[0] for t, v in sorted(acc["by_step"].items()) if v[0]}
    return {"states": states, "h_b_any_exhausted_share_by_step": by_step,
            "definition": "pooled over every non-closing training decision of the final E1 runs; mismatch = share of "
                          "decisions whose hidden value differs from the state's modal value; variance explained = "
                          "eta^2 of the immediate reward of each supported action grouped by H_p, H_b and both"}


# ---- evidence ----------------------------------------------------------------------------------------------------

def final_dims(history, rule) -> dict:
    """The five dimensions at the final checkpoint with W spanning >= 10% of the fixed 240,000-episode budget
    (pre-registration §4). The monitor's budget_factor 2 is the pilot reading (budget = 2 x convergence point) and
    gave a 48,000-episode window; C-Q, C-C and C-S do not depend on the window."""
    from ai_core.rl_training import stats
    from ai_core.rl_training.convergence import window
    rec = history[-1]
    win = window(history, EPISODES, dict(rule, budget_factor=1))
    dims = {k: v["met"] for k, v in rec["dims"].items()}
    states = rec["covered_states"]
    dims["C-P"] = bool(win) and bool(states) and all(len({c["deployed"][s] for c in win}) == 1 for s in states)
    v = rec["dims"]["C-V"]
    if len(win) >= 3:
        sl = stats.slope_ci([c["episode"] for c in win], [c["validation"]["mean_return"] for c in win], rule["level"])
        dims["C-V"] = sl["lo"] <= 0.0 <= sl["hi"] and v["beats_rn_s"] and v["non_inferior_rb_2"]
    else:
        dims["C-V"] = False
    return {"window_checkpoints": len(win), "window_episodes": win[-1]["episode"] - win[0]["episode"] if win else 0,
            "dims": dims}


def _run_dir(seed: int) -> Path:
    from ai_core.rl_training.config import resolve_config
    from ai_core.rl_training.runner import run_directory
    return run_directory(resolve_config(e1_config(seed)))


def _seed_pass(seed: int):
    from ai_core.rl_training.runner import iter_lines
    d = _run_dir(seed)
    man = json.loads((d / "manifest.json").read_text())
    recs = (json.loads(line) for seg in man["segments"] for line in iter_lines(d / "logs" / seg["transitions"]["file"]))
    acc = accumulate(new_acc(), recs, int((1 - SE_WINDOW) * EPISODES))
    return seed, {k: dict(v) for k, v in acc.items()}          # lambda defaultdicts do not pickle


def cmd_evidence(args) -> int:
    from ai_core.rl_training import policy_table
    from ai_core.rl_training.canonical import sha256_file
    from ai_core.rl_training.checkpoint import load_checkpoint
    from run_phase13a import git_info
    t0 = time.perf_counter()
    runs = {(r["kind"], r["seed"]): r for r in json.loads((M5 / "runs.json").read_text())["runs"]}
    (M5 / "policy_tables").mkdir(parents=True, exist_ok=True)
    per_seed, docs = {}, {}
    for seed in SEEDS:
        d = _run_dir(seed)
        man = json.loads((d / "manifest.json").read_text())
        table = load_checkpoint(d / "checkpoints" / man["checkpoints"][-1]["name"], config_sha256=man["config_sha256"],
                                source_sha256=man["source_sha256"]).stored.table
        docs[seed] = policy_table.derive(table, coverage_status="frozen (D-202, G3-19)")
        pt = M5 / "policy_tables" / f"{seed}.json"
        pt.write_bytes(policy_table.serialize(docs[seed]))
        hist = json.loads((d / "analysis/convergence.json").read_text())["history"]
        last, fin = hist[-1], final_dims(hist, e1_config(seed)["budget"]["stopping_rule"])
        r = runs[("E1", seed)]
        per_seed[str(seed)] = {"run_id": man["run_id"], "episodes": man["episodes_completed"],
                               "config_sha256": man["config_sha256"], "git": man.get("git"),
                               "converged_at_final": all(fin["dims"].values()), "dims_at_final": fin["dims"],
                               "window_at_final": {k: fin[k] for k in ("window_checkpoints", "window_episodes")},
                               "monitor_at_final": {"converged": last["converged"],
                                                    "window_checkpoints": last["dims"]["C-P"]["window"],
                                                    "dims": {k: v["met"] for k, v in last["dims"].items()}},
                               "first_met": r["first_met"], "coverage_share": last["coverage"]["share"],
                               "uncovered_reachable": last["uncovered_reachable"],
                               "validation_return": last["validation"]["mean_return"],
                               "vs_rb_2": last["validation"]["vs_rb_2"], "safety": last["safety"],
                               "policy_table": {"sha256": sha256_file(pt), **docs[seed]["summary"]}}
    with ProcessPoolExecutor(max_workers=4) as pool:
        accs = dict(pool.map(_seed_pass, SEEDS))
    agree = agreement(docs, {s: accs[s]["targets"] for s in SEEDS})
    e0 = {str(s): {k: runs[("E0", s)][k] for k in ("agreement_share", "covered_decisive_states", "disagreements",
                                                     "disagreement_details")} for s in SEEDS}
    data = {"format": "cdp-13a-evidence-m5-v1", "generated_at_utc": datetime.now(timezone.utc).isoformat(),
            "git": git_info(), "decisions": ["D-197", "D-198", "D-200", "D-202", "D-205"],
            "note": "M5 final training on S_train with validation monitoring only. No test data was used; nothing here "
                    "is a test result or evidence of real-world deception effectiveness.",
            "configuration": {"label": LABEL, "learning": LEARNING, "episodes": EPISODES,
                              "stopping_rule": e1_config(DESIGNATED)["budget"]["stopping_rule"],
                              "caches": json.loads((M5 / "caches" / "caches.json").read_text())},
            "designated_seed": DESIGNATED, "e1": per_seed,
            "ac7": {"all_seeds_converged_at_final": all(v["converged_at_final"] for v in per_seed.values()),
                    "seeds_converged_at_final": sum(v["converged_at_final"] for v in per_seed.values()),
                    "agreement": agree},
            "ac8": {"coverage_target": COVERAGE_TARGET,
                    "every_seed_meets": all(v["coverage_share"] >= COVERAGE_TARGET for v in per_seed.values()),
                    "uncovered_by_seed": {k: v["uncovered_reachable"] for k, v in per_seed.items()}},
            "ac2b": {"threshold": 0.95, "e0": e0,
                     "every_seed_meets": all(v["agreement_share"] is not None and v["agreement_share"] >= 0.95
                                             for v in e0.values())},
            "aliasing": aliasing(merge(accs.values())),
            "runtime_s": round(time.perf_counter() - t0, 1)}
    data["checks"] = {"ac7_all_converged": data["ac7"]["all_seeds_converged_at_final"],
                      "ac7_agreement_meets": agree["meets"], "ac8_every_seed_meets": data["ac8"]["every_seed_meets"],
                      "ac2b_every_seed_meets": data["ac2b"]["every_seed_meets"],
                      "every_run_full_budget": all(v["episodes"] == EPISODES for v in per_seed.values()),
                      "designated_seed_safe": per_seed[str(DESIGNATED)]["safety"]["ok"],
                      "no_unsupported_greedy_anomaly": all(d["summary"]["unsupported_greedy_anomalies"] == 0
                                                           for d in docs.values())}
    (EVIDENCE / "phase13a_m5.json").write_text(json.dumps(data, indent=2, allow_nan=False, default=str) + "\n")
    print(json.dumps(data["checks"], indent=2))
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("cmd", choices=["caches", "run", "evidence"])
    args = ap.parse_args(argv)
    return {"caches": cmd_caches, "run": cmd_run, "evidence": cmd_evidence}[args.cmd](args)


if __name__ == "__main__":
    raise SystemExit(main())
