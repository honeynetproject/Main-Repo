#!/usr/bin/env python3
"""MC agent v2, Stage 2 tooling: the simulator ladder (Revision 3 §8.1–§8.2, §12; pre-registration §2, §5, §6;
D-339). [IMPL]; every number it produces is [SIM]. Writing this file ran nothing; each command is a separate
owner-approved step.

    addendum1      write docs/phases/evidence/mc_v2_addendum1.json (code hashes, plan, agent configurations,
                   marker path) and record its SHA-256 in mc_v2_prereg_pin.json. Required before ``train``.
    train          K = 10 agent-v2 tables from scratch, seeds 0..9, 30,000 train-split episodes each at positions
                   400000 + 30000·k; learning curves every 1,500 episodes on the T1 curve set (val 0-279, reporting
                   only). Tables -> reports/adaptive_v2/train/ (git-ignored), evidence mc_v2_train.json
    select         all K tables and cdp-rule-v2 on S2 (val 100000-100999); frozen rule: among tables whose one-sided
                   95 % lower bound of (table - rule) is greater than -delta_sim, the highest S2 mean, ties to the
                   lowest seed; none qualifying = no candidate. Evidence mc_v2_selection.json
    pin-candidate  write mc_v2_addendum2_candidate.json (candidate seed and table SHA-256) and pin it. Required
                   before ``confirm``.
    confirm        ONE run: writes its marker first, then evaluates all K tables, cdp-rule-v2, Random, Static-A and
                   the v1 simulator table on S3a (val 110000-111399) and S3b (heldout 120000-121399). Gate for the
                   candidate only: lower bound of (candidate - rule) > -delta_sim on both sets. Evidence
                   mc_v2_confirmation.json; a second run is refused.

``train``, ``select`` and ``confirm`` refuse to run unless addendum 1 is pinned and every pinned code file still has
its pinned SHA-256; ``confirm`` also needs the pinned candidate. Every function takes its sets and paths as
arguments, so the tests run it at toy scale on train-split positions without touching any pre-registered range.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import random
import statistics
import sys
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
for _p in (str(ROOT), str(HERE), str(ROOT / "scripts" / "phase13c")):
    if _p not in sys.path:
        sys.path.insert(0, _p)
import analysis as A  # noqa: E402
import personas as P  # noqa: E402
import sim as S  # noqa: E402
import sim_mc  # noqa: E402
from ai_core.adaptive import reward as R  # noqa: E402
from ai_core.adaptive import store, store_mc  # noqa: E402
from ai_core.adaptive.agent_mc import AdaptiveAgentMC, AgentConfigMC  # noqa: E402

LADDER_VERSION = "cdp-mc-v2-ladder-v1"
EVIDENCE = ROOT / "docs" / "phases" / "evidence"
REPORTS = ROOT / "reports" / "adaptive_v2"
PIN_FILE = EVIDENCE / "mc_v2_prereg_pin.json"
ADDENDUM1 = EVIDENCE / "mc_v2_addendum1.json"
ADDENDUM2 = EVIDENCE / "mc_v2_addendum2_candidate.json"
MARKER = EVIDENCE / ".mc_v2_confirmation_done"
V1_SIM_BUNDLE = ROOT / "artifacts/rl/cdp-adaptive-bundle-v1-20261122-46792148dfd5"   # 13C T1 candidate, reference

# Pre-registration §2 and §5 (D-332, D-333). Sets are (split, first position, count).
PLAN = {
    "agent_seeds": list(range(10)), "episodes": 30000, "train_start": 400000, "train_stride": 30000,
    "epsilon_start": 1.0, "epsilon_floor": 0.05, "epsilon_reaches_floor_at_share": 0.6,
    "updates_per_episode_estimate": 8.0, "alpha_power": 0.9, "eval_every": 1500,
    "curve_set": ["val", 0, 280], "selection_set": ["val", 100000, 1000],
    "confirm_sets": {"S3a": ["val", 110000, 1400], "S3b": ["heldout", 120000, 1400]},
    "delta_sim": 0.05, "baselines_selection": ["rule-v2"], "baselines_confirm": ["rule-v2", "random", "static-a"],
}
CODE = ["scripts/adaptive_v2/ladder.py", "scripts/adaptive_v2/sim_mc.py", "ai_core/adaptive/agent_mc.py",
        "ai_core/adaptive/tracker_mc.py", "ai_core/adaptive/store_mc.py", "ai_core/adaptive/agent.py",
        "ai_core/adaptive/tracker.py", "ai_core/adaptive/reward.py", "ai_core/adaptive/features.py",
        "ai_core/adaptive/state.py", "ai_core/adaptive/decision_points.py", "scripts/phase13c/sim.py",
        "scripts/phase13c/personas.py", "scripts/phase13c/analysis.py", "scripts/phase13c/stock_model.json",
        "cowrie/extension/cdpdeception_core.py", "deploy/policy/permitted_actions.json"]


class LadderError(RuntimeError):
    pass


def sha256(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def code_hashes(root: Path = ROOT) -> dict:
    return {f: sha256(root / f) for f in CODE}


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


# ---- configuration and episodes -----------------------------------------------------------------------------------

def agent_config(seed: int, plan: dict = PLAN) -> AgentConfigMC:
    """Epsilon 1.0 -> 0.05, reaching the floor at 60 % of the expected updates (as T1); visit alpha power 0.9."""
    total = plan["episodes"] * plan["updates_per_episode_estimate"] * plan["epsilon_reaches_floor_at_share"]
    decay = math.exp(math.log(plan["epsilon_floor"] / plan["epsilon_start"]) / total)
    return AgentConfigMC(alpha_power=plan["alpha_power"], epsilon_start=plan["epsilon_start"],
                         epsilon_floor=plan["epsilon_floor"], epsilon_decay=round(decay, 10), seed=seed)


def run_set(world, split: str, start: int, n: int, policy, reward_config) -> list:
    """``policy``: a baseline name, an ``AdaptiveAgentMC`` (greedy, never learns) or a v1 ``AdaptiveAgent`` (greedy)."""
    out = []
    for fam, seed, _j in P.instances(split, n, start):
        pol = S.Policy(policy, seed=seed) if isinstance(policy, str) else S.Policy("greedy", agent=policy)
        r = sim_mc.run_episode(world, S.EpisodeSpec(fam, seed, split), policy=pol, reward_config=reward_config)
        r.pop("lines", None)
        out.append(r)
    return out


def returns(records) -> list:
    return [r["return"] for r in records]


# ---- train --------------------------------------------------------------------------------------------------------

def train_seed(seed: int, *, plan: dict, out_dir: Path, reward_config=R.DEFAULT_CONFIG, world=None) -> dict:
    world = world or S.World.load()
    agent = AdaptiveAgentMC(agent_config(seed, plan))
    E, every = plan["episodes"], plan["eval_every"]
    start = plan["train_start"] + seed * plan["train_stride"]
    curve, train_returns, ledger = [], [], {}
    for e, (fam, pseed, _j) in enumerate(P.instances("train", E, start)):
        r = sim_mc.run_episode(world, S.EpisodeSpec(fam, pseed, "train"), policy=agent, reward_config=reward_config)
        train_returns.append(r["return"])
        status = r["episode"]["status"] if r["episode"] else "no_decision"
        ledger[status] = ledger.get(status, 0) + 1
        if (e + 1) % every == 0:
            val = run_set(world, *plan["curve_set"], agent, reward_config)
            curve.append({"episodes": e + 1, "updates": agent.updates, "epsilon": agent.epsilon(),
                          "curve_mean_return": A.mean(returns(val)),
                          "curve_by_family": {f: v["mean"] for f, v in A.by_family(val).items()},
                          "train_mean_return_window": A.mean(train_returns[-every:]), "states_in_table": len(agent.q)})
    path = Path(out_dir) / f"seed{seed}" / "qtable.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = store_mc.save(agent, path)
    return {"seed": seed, "train_positions": [start, start + E - 1], "curve": curve, "ledger": ledger,
            "qtable": str(path), "qtable_sha256": sha256(path), "payload_sha256": doc["payload_sha256"],
            "updates": agent.updates, "config": agent.config.to_dict(), "config_sha256": agent.config.sha256()}


def _train_job(args):
    seed, plan, out_dir = args
    return train_seed(seed, plan=plan, out_dir=Path(out_dir))


def train(plan: dict = PLAN, out_dir: Path = REPORTS / "train", workers: int = 5) -> dict:
    jobs = [(s, plan, str(out_dir)) for s in plan["agent_seeds"]]
    if workers > 1:
        with ProcessPoolExecutor(max_workers=workers) as ex:
            seeds = list(ex.map(_train_job, jobs))
    else:
        seeds = [_train_job(j) for j in jobs]
    return {"run": "MC v2 simulator training", "evidence_label": "[SIM]", "ladder": LADDER_VERSION, "plan": plan,
            "reward_config_sha256": R.DEFAULT_CONFIG.config_sha256(), "code_sha256": code_hashes(), "seeds": seeds,
            "finished_at": now()}


def load_tables(train_doc: dict) -> dict:
    out = {}
    for s in train_doc["seeds"]:
        agent, _applied, _seq = store_mc.load(Path(s["qtable"]), expected_file_sha256=s["qtable_sha256"])
        out[s["seed"]] = agent
    return out


# ---- select -------------------------------------------------------------------------------------------------------

def evaluate(world, tables: dict, sset, baselines, reward_config=R.DEFAULT_CONFIG, extra: dict = None) -> dict:
    """Records per policy on one set: ``table:<seed>`` for each table, each baseline, and ``extra`` agents by name."""
    split, start, n = sset
    recs = {name: run_set(world, split, start, n, name, reward_config) for name in baselines}
    for seed, agent in sorted(tables.items()):
        recs[f"table:{seed}"] = run_set(world, split, start, n, agent, reward_config)
    for name, agent in (extra or {}).items():
        recs[name] = run_set(world, split, start, n, agent, reward_config)
    return recs


def choose(cmp: dict, means: dict, delta: float):
    """Frozen selection rule (Revision 3 §8.2, strict boundary of pre-registration E8)."""
    ok = [s for s in sorted(cmp) if cmp[s]["one_sided_lower"] > -delta]
    return max(ok, key=lambda s: (means[s], -s)) if ok else None


def select(world, tables: dict, plan: dict = PLAN) -> dict:
    recs = evaluate(world, tables, plan["selection_set"], plan["baselines_selection"])
    rule = recs["rule-v2"]
    cmp = {s: A.paired_bootstrap(*A.paired_by_item(recs[f"table:{s}"], rule), seed=f"mc-v2|S2|{s}")
           for s in sorted(tables)}
    means = {s: A.mean(returns(recs[f"table:{s}"])) for s in sorted(tables)}
    cand = choose(cmp, means, plan["delta_sim"])
    return {"stage": "S2 selection", "evidence_label": "[SIM]", "set": plan["selection_set"],
            "rule": f"lower bound of (table - rule-v2) > -{plan['delta_sim']}; highest S2 mean; ties to the lowest seed",
            "rule_v2_mean": A.mean(returns(rule)), "tables": {str(s): {"mean": means[s], "vs_rule_v2": cmp[s]}
                                                              for s in sorted(tables)},
            "candidate_seed": cand,
            "outcome": "no candidate: stage 2 fails, nothing goes live" if cand is None else "candidate selected",
            "s2_returns": {k: returns(v) for k, v in recs.items()}, "code_sha256": code_hashes(), "finished_at": now()}


# ---- confirm ------------------------------------------------------------------------------------------------------

def label(c: dict, delta: float = 0.0) -> str:
    """Revision 3 §4.3 labels from the two-sided 90 % interval (= one-sided 5 %); ``delta`` > 0 for non-inferiority."""
    lo, hi = c["ci90"]
    if delta:
        return "PASS" if lo > -delta else "FAIL" if hi < -delta else "INCONCLUSIVE"
    return "SUPERIOR" if lo > 0 else "INFERIOR" if hi < 0 else "NOT DISTINGUISHABLE"


def paired(a, b, seed: str) -> dict:
    """Paired bootstrap at the 90 % two-sided level (its lower end is the one-sided 95 % bound) plus the 95 % one."""
    x, y = A.paired_by_item(a, b)
    c95 = A.paired_bootstrap(x, y, seed=seed)
    c90 = A.paired_bootstrap(x, y, seed=seed, level=0.90)
    return {**c95, "ci90": c90["ci"]}


def recipe_level(diffs_by_table: list, seed: str, reps: int = 2000) -> list:
    """Two-level bootstrap (tables, then instances) of the mean over tables of the per-table mean difference."""
    rng = random.Random(f"{seed}|recipe")
    k = len(diffs_by_table)
    out = []
    for _ in range(reps):
        tabs = [diffs_by_table[rng.randrange(k)] for _ in range(k)]
        out.append(A.mean([A.mean([d[rng.randrange(len(d))] for _ in range(len(d))]) for d in tabs]))
    out.sort()
    return [out[int(0.025 * reps)], out[int(0.975 * reps) - 1]]


def confirm(world, tables: dict, candidate: int, selection_doc: dict, *, plan: dict = PLAN, marker: Path = MARKER,
            v1_reference=None) -> dict:
    if marker.exists():
        raise LadderError("the confirmation has already run once; it is not repeated (pre-registration §5)")
    if candidate not in tables:
        raise LadderError("the candidate is not one of the K tables")
    marker.write_text(json.dumps({"candidate_seed": candidate, "at": now()}) + "\n")
    fams = list(P.FAMILIES)
    extra = {"v1-sim-table": v1_reference} if v1_reference is not None else {}
    out = {"stage": "one-shot confirmation", "evidence_label": "[SIM]", "candidate_seed": candidate,
           "delta_sim": plan["delta_sim"], "sets": {}, "code_sha256": code_hashes()}
    gate = []
    for name, sset in plan["confirm_sets"].items():
        recs = evaluate(world, tables, sset, plan["baselines_confirm"], extra=extra)
        cand = recs[f"table:{candidate}"]
        vs = {b: paired(cand, recs[b], f"mc-v2|{name}|cand|{b}") for b in plan["baselines_confirm"] + list(extra)}
        ni = label(vs["rule-v2"], plan["delta_sim"])
        gate.append(ni == "PASS")
        per_table = {}
        diffs = []
        for s in sorted(tables):
            x, y = A.paired_by_item(recs[f"table:{s}"], recs["rule-v2"])
            diffs.append([a - b for a, b in zip(x, y)])
            per_table[str(s)] = {"mean": A.mean(returns(recs[f"table:{s}"])), "minus_rule_v2": A.mean(diffs[-1])}
        spread = [v["minus_rule_v2"] for v in per_table.values()]
        s2 = selection_doc["tables"]
        sel_effect = {"candidate": s2[str(candidate)]["vs_rule_v2"]["mean_diff"] - per_table[str(candidate)]["minus_rule_v2"],
                      "average_over_tables": A.mean([s2[k]["vs_rule_v2"]["mean_diff"] - per_table[k]["minus_rule_v2"]
                                                     for k in per_table])}
        out["sets"][name] = {
            "set": sset, "means": {k: A.describe(returns(v)) for k, v in recs.items()},
            "candidate_vs": vs, "candidate_by_family": A.compare(cand, recs["rule-v2"], seed=f"mc-v2|{name}|fam",
                                                                  families=fams),
            "labels": {"non_inferiority_vs_rule_v2": ni, "superiority_vs_rule_v2": label(vs["rule-v2"]),
                       "superiority_vs_random": label(vs["random"]), "superiority_vs_static_a": label(vs["static-a"])},
            "training_seed_variability": {"per_table": per_table, "mean": A.mean(spread),
                                          "sd": statistics.stdev(spread) if len(spread) > 1 else 0.0,
                                          "min": min(spread), "max": max(spread)},
            "selection_effect": sel_effect,
            "recipe_level_95": recipe_level(diffs, f"mc-v2|{name}"),
            "collapse_candidate": A.unforced_collapse(cand)}
    out["gate_pass"] = all(gate)
    out["finished_at"] = now()
    return out


# ---- pins ---------------------------------------------------------------------------------------------------------

def _pin_doc(pin_file: Path) -> dict:
    return json.loads(Path(pin_file).read_text())


def add_pin(pin_file: Path, path: Path, role: str) -> dict:
    doc = _pin_doc(pin_file)
    path = Path(path).resolve()
    rel = str(path.relative_to(ROOT)) if path.is_relative_to(ROOT) else str(path)
    if any(a["role"] == role for a in doc["addenda"]):
        raise LadderError(f"an addendum with role {role!r} is already pinned")
    entry = {"role": role, "path": rel, "sha256": sha256(path), "pinned_at": now()}
    doc["addenda"].append(entry)
    Path(pin_file).write_text(json.dumps(doc, indent=1) + "\n")
    return entry


def pinned(pin_file: Path, role: str) -> dict:
    """The pinned addendum document of ``role``; refuses if absent or if the file no longer has its pinned hash."""
    for a in _pin_doc(pin_file)["addenda"]:
        if a["role"] == role:
            p = ROOT / a["path"]
            if sha256(p) != a["sha256"]:
                raise LadderError(f"{a['path']} differs from its pinned SHA-256")
            return json.loads(p.read_text())
    raise LadderError(f"no pinned addendum with role {role!r}")


def check_code(pin_file: Path = PIN_FILE) -> dict:
    """Stage 0 pins unchanged, addendum 1 pinned and intact, and every code file it lists unchanged."""
    for rel, h in _pin_doc(pin_file)["sha256"].items():
        if sha256(ROOT / rel) != h:
            raise LadderError(f"{rel} differs from its Stage 0 pin")
    add1 = pinned(pin_file, "addendum1")
    now_hashes = code_hashes()
    bad = sorted(f for f, h in add1["code_sha256"].items() if now_hashes.get(f) != h)
    if bad:
        raise LadderError(f"code changed since addendum 1: {bad}")
    return add1


def addendum1() -> dict:
    return {"version": "cdp-mc-v2-addendum1", "pre_registration_section": "6 (stage 2)", "ladder": LADDER_VERSION,
            "plan": PLAN, "code_sha256": code_hashes(),
            "agent_config_sha256": {str(s): agent_config(s).sha256() for s in PLAN["agent_seeds"]},
            "reward_config_sha256": R.DEFAULT_CONFIG.config_sha256(), "personas_sha256": P.library_sha256(),
            "sim_version": S.SIM_VERSION, "confirmation_marker": str(MARKER.relative_to(ROOT)),
            "curve_set_note": "val 0-279 is the T1 curve set (already used); curves are reporting only and never "
                              "select", "v1_reference_bundle": str(V1_SIM_BUNDLE.relative_to(ROOT)),
            "written_at": now()}


def _write(path: Path, doc: dict) -> None:
    Path(path).write_text(json.dumps(doc, indent=1, sort_keys=True) + "\n")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("addendum1")
    sub.add_parser("train").add_argument("--workers", type=int, default=5)
    sub.add_parser("select")
    sub.add_parser("pin-candidate")
    sub.add_parser("confirm")
    args = ap.parse_args(argv)
    if args.cmd == "addendum1":
        if ADDENDUM1.exists():
            raise LadderError(f"{ADDENDUM1.name} exists; addenda are never rewritten")
        _write(ADDENDUM1, addendum1())
        print(json.dumps(add_pin(PIN_FILE, ADDENDUM1, "addendum1")))
        return 0
    check_code()
    if args.cmd == "train":
        _write(EVIDENCE / "mc_v2_train.json", train(workers=args.workers))
        return 0
    train_doc = json.loads((EVIDENCE / "mc_v2_train.json").read_text())
    if args.cmd == "select":
        doc = select(S.World.load(), load_tables(train_doc))
        _write(EVIDENCE / "mc_v2_selection.json", doc)
        print(json.dumps({"candidate_seed": doc["candidate_seed"]}))
        return 0
    sel = json.loads((EVIDENCE / "mc_v2_selection.json").read_text())
    if args.cmd == "pin-candidate":
        if sel["candidate_seed"] is None:
            raise LadderError("no table qualified on S2: there is no candidate (stage 2 fails)")
        if ADDENDUM2.exists():
            raise LadderError(f"{ADDENDUM2.name} exists; addenda are never rewritten")
        s = next(x for x in train_doc["seeds"] if x["seed"] == sel["candidate_seed"])
        _write(ADDENDUM2, {"version": "cdp-mc-v2-addendum2", "candidate_seed": s["seed"],
                           "qtable_sha256": s["qtable_sha256"], "payload_sha256": s["payload_sha256"],
                           "selection_evidence_sha256": sha256(EVIDENCE / "mc_v2_selection.json"), "written_at": now()})
        print(json.dumps(add_pin(PIN_FILE, ADDENDUM2, "candidate")))
        return 0
    if args.cmd == "confirm":
        cand = pinned(PIN_FILE, "candidate")
        tables = load_tables(train_doc)
        s = next(x for x in train_doc["seeds"] if x["seed"] == cand["candidate_seed"])
        if s["qtable_sha256"] != cand["qtable_sha256"]:
            raise LadderError("the candidate table differs from the pinned one")
        v1_agent, _m = store.validate_bundle(V1_SIM_BUNDLE)
        doc = confirm(S.World.load(), tables, cand["candidate_seed"], sel, v1_reference=v1_agent)
        _write(EVIDENCE / "mc_v2_confirmation.json", doc)
        print(json.dumps({"gate_pass": doc["gate_pass"], "candidate_seed": doc["candidate_seed"]}))
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
