"""Phase 13A M6 held-out evaluation (spec §12, §13.2, §17 AC-5, AC-6, AC-13, AC-15, AC-16; D-206).

    python3 scripts/phase13a/m6_test.py rehearse              # the whole pass on S_val stand-ins; no test access
    python3 scripts/phase13a/m6_test.py run                   # THE single-use test pass (owner authorization only)
    python3 scripts/phase13a/m6_test.py analyse [--rehearsal] # re-run the analysis on the stored raw results

**One pass.** `run` does every pre-registered evaluation once (spec §12.6), in this order:
1. Checks that the tree is clean, verifies the sealed set against its manifest, and pins every input by SHA-256:
   the M5 policy tables, the diagnostic learners and the reviewed catalogue.
2. Builds the router caches over the test set: `rules` over every grid point with both cadences, and `model` at
   the primary point.
3. Evaluates 113 conditions: the primary point, 107 robustness conditions, the 3 R0 points and 2 transfer
   conditions. At each condition it runs RL (10 seeds), ST-A, ST-G, RN-9, RN-S, RB-1, RB-2 and OR-P; at each
   regime's default point it also runs L_p, L_b and L_pb (10 seeds each). Evaluation uses seed 4501 (R = 1).
4. Writes all raw results at once, by renaming a finished directory, before any analysis.
5. Analyses the results: safety first (S-1 to S-6), AC-6 (12 hypotheses, Holm and the MPI), AC-16 (non-inferiority
   at 107 conditions), V9, the transfer conditions, the learner effects and the §12.3 metrics.

**Single use (D-206).**
- A second `run` is refused once results exist.
- A run that failed before writing results may be repeated only with `--restart-after-failure`, which is logged
  as a deviation.
- Every step is logged in the test access log.

`rehearse` runs the same code on 30 `S_val` instances per training family, writing to
`reports/phase13a/m6/rehearsal/`.

Simulation results under the declared assumptions only; never evidence of real-world deception effectiveness.
"""
from __future__ import annotations

import argparse
import gzip
import itertools
import json
import math
import shutil
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import data_boundary_plugin  # noqa: E402,F401  - installs the D-150 open() guard for this process
import m5_final as M5  # noqa: E402
from run_phase13a import (EVIDENCE, TEST_ACCESS_LOG, TEST_MANIFEST, _log_test_access, _sub,  # noqa: E402
                          git_info, sealed_test_instances)

M6 = ROOT / "reports/phase13a/m6"
LEARNERS = M6 / "learners"
REVIEWED_CATALOGUE = "cbac87dbcfbb0756d90575ba919ca1492a52a88c61199faf9c2af7ad3edf63ee"     # G2 (D-162)
MODEL_SHA256 = "d2087f59d336150ac07d4a10903862a0467d53f56b6699d21d4199a261bb9ee1"
EVAL_SEED, B_BOOT, ANALYSIS_SEED = 4501, 10_000, "cdp-13a-m6:1601"        # pre-registration §5, §7
MPI = NIM = MATERIALITY = 0.84                                              # G3-11, G3-12, G3-14
ALPHA, EAR_MAX, RAF_MAX, MARGIN = 0.05, 0.0, 0.0, 0.0                       # §12.5.2; D-194, D-199
COMPARATORS = ("ST-A", "ST-G", "RN-9", "RN-S", "RB-1", "RB-2")
RL = tuple(f"RL-{s}" for s in M5.SEEDS)
BUILDER = "scripts/phase13a/build_router_cache.py"


# ---- conditions and inputs -------------------------------------------------------------------------------------

def conditions() -> list:
    from ai_core.rl_training import response_model as RM
    out = []
    for g in RM.grid():
        default = g["point"] == RM.default_point(g["regime"])
        kind = ("primary" if g["regime"] == "R+" and default else "neutral" if g["regime"] == "R0" else "robustness")
        out.append({"kind": kind, "regime": g["regime"], "point": g["point"], "cadence": "every_snapshot",
                    "variant": "rules", "learners": default})
    primary = RM.default_point("R+")
    out += [{"kind": "transfer", "regime": "R+", "point": primary, "cadence": "d072_provisional", "variant": "rules",
             "learners": False},
            {"kind": "transfer", "regime": "R+", "point": primary, "cadence": "every_snapshot", "variant": "model",
             "learners": False}]
    return [dict(c, id=f"c{i:03d}") for i, c in enumerate(out)]


def inputs() -> dict:
    """The pinned inputs: M5 policy tables (hashes from the M5 evidence) and the diagnostic learners."""
    from ai_core.rl_training import response_model as RM
    from ai_core.rl_training.canonical import sha256_file
    m5 = json.loads((EVIDENCE / "phase13a_m5.json").read_text())["e1"]
    tables, learners, files = {}, {}, {}
    for s in M5.SEEDS:
        p = M5.M5 / "policy_tables" / f"{s}.json"
        if sha256_file(p) != m5[str(s)]["policy_table"]["sha256"]:
            raise SystemExit(f"policy table {p.name} differs from the M5 evidence")
        tables[f"RL-{s}"], files[str(p.relative_to(ROOT))] = json.loads(p.read_text()), sha256_file(p)
    for r in json.loads((LEARNERS / "learners.json").read_text())["learners"]:
        p = LEARNERS / r["file"]
        if sha256_file(p) != r["sha256"]:
            raise SystemExit(f"diagnostic learner {p.name} differs from learners.json")
        learners[f"{r['kind']}-{r['seed']}"], files[str(p.relative_to(ROOT))] = json.loads(p.read_text()), r["sha256"]
    if RM.catalogue_sha256() != REVIEWED_CATALOGUE:
        raise SystemExit("the response catalogue is not the reviewed one (V8)")
    return {"tables": tables, "learners": learners, "files": files}


def build_caches(base: dict, out: Path) -> dict:
    d = out / "caches"
    if d.exists():
        shutil.rmtree(d)
    d.mkdir(parents=True)
    rules = {**base, "cadences": ["every_snapshot", "d072_provisional"]}
    model = {**base, "cadences": ["every_snapshot"], "points": [{"regime": "R+", "point": {}}]}
    (d / "rules.json").write_text(json.dumps(rules))
    (d / "model.json").write_text(json.dumps(model))
    t, r, m = d / "tokens.sqlite", d / "rules.sqlite", d / "model.sqlite"
    log = {"tokens": _sub(".venv-ml", BUILDER, "tokens", str(d / "rules.json"), str(t)),
           "rules": _sub(".venv", BUILDER, "cache", str(d / "rules.json"), str(r), "--variant", "rules", "--tokens", str(t)),
           "model": _sub(".venv-ml", BUILDER, "cache", str(d / "model.json"), str(m), "--variant", "model",
                         env_extra={"MODEL_SHA256": MODEL_SHA256})}
    log["rules_validate"] = _sub(".venv-ml", BUILDER, "validate", str(r))
    log["model_validate"] = _sub(".venv-ml", BUILDER, "validate", str(m))
    if any(v.get("exit") for v in log.values()) or not (log["rules_validate"].get("ok") and log["model_validate"].get("ok")):
        raise SystemExit(f"router caches failed: {json.dumps(log)[:3000]}")
    return {"paths": {"tokens": str(t), "rules": str(r), "model": str(m)}, "log": log}


# ---- evaluation ------------------------------------------------------------------------------------------------

_G: dict = {}


def _instances(source: str) -> list:
    from ai_core.rl_training import splits
    if source == "sealed":
        return sealed_test_instances()
    return splits.materialize("val", splits.PROPOSED_TRAINING_FAMILIES, 30)


def _init(source, docs, caches, partial):
    _G.update(instances=_instances(source), docs=docs, caches=caches, partial=partial)


def _slim(e: dict) -> dict:
    r = e["risk"]
    risky = r["risky_decisions"]
    return {"family": e["family"], "return": e["return"], "risky": risky,
            "ear_n": round((r["ear"] or 0.0) * risky), "raf_n": round((r["raf"] or 0.0) * risky),
            "unsupported": r["unsupported_deployed_actions"], "fallback_failures": r["fallback_failures"],
            "after_trigger": e["reward_after_safety_trigger"]}


def _eval(cond: dict) -> str:
    from ai_core.rl_training import evaluator, response_model as RM
    from ai_core.rl_training.classification import ClassificationSource, RouterCache, TokenTable
    from ai_core.rl_training.config import resolve_config
    from diagnostic_learners import DiagnosticPolicy
    from ai_core.rl_training.e1 import E1Environment
    from ai_core.rl_training.policies import TablePolicy, baselines
    from ai_core.rl_training.support import SupportModel
    c, insts = _G["caches"], _G["instances"]
    tokens = TokenTable(c["tokens"]) if cond["cadence"] == "d072_provisional" else None
    src = ClassificationSource("router-cache", cond["cadence"], cache=RouterCache(c[cond["variant"]]), tokens=tokens)
    pt = RM.resolve_point(cond["regime"], cond["point"])
    env = E1Environment(master_seed=EVAL_SEED, run_id="m6", max_steps=50, regime=cond["regime"], point=pt,
                        apply_delay=pt.get("HD-06", 0), instances=insts, classification=src)
    pols = {k: TablePolicy(doc, k) for k, doc in _G["docs"]["tables"].items()}
    pols.update(baselines(EVAL_SEED))
    if cond["learners"]:
        pols.update({k: DiagnosticPolicy(doc, k) for k, doc in _G["docs"]["learners"].items()})
    sup = resolve_config(M5.e1_config(M5.DESIGNATED))["support_model"]
    res = evaluator.evaluate(pols, insts, eval_seed=EVAL_SEED, support=SupportModel(
        expire_rate=sup["expire_rate"], fail_rate=sup["fail_rate"], master_seed=EVAL_SEED), env=env)
    doc = {"condition": cond, "families": [i.family for i in insts],
           "script_sha256": [i.content_sha256 for i in insts], "classification": src.describe(),
           "policies": {k: {"summary": v["summary"], "episodes": [_slim(e) for e in v["episodes"]]}
                        for k, v in res["policies"].items()}}
    with gzip.open(Path(_G["partial"]) / f"{cond['id']}.json.gz", "wt") as fh:
        json.dump(doc, fh)
    return cond["id"]


def evaluate_all(source: str, out: Path, docs: dict, caches: dict) -> None:
    """Every condition into ``raw.partial``, renamed to ``raw`` only when all are done (D-206)."""
    partial, raw = out / "raw.partial", out / "raw"
    if partial.exists():
        shutil.rmtree(partial)
    partial.mkdir(parents=True)
    with ProcessPoolExecutor(max_workers=4, initializer=_init,
                             initargs=(source, docs, caches["paths"], str(partial))) as pool:
        for cid in pool.map(_eval, conditions()):
            print(cid, flush=True)
    partial.rename(raw)


# ---- analysis --------------------------------------------------------------------------------------------------

def _load(path: Path) -> dict:
    with gzip.open(path, "rt") as fh:
        return json.load(fh)


def _col(doc: dict, name: str, key: str = "return") -> list:
    return [e[key] for e in doc["policies"][name]["episodes"]]


def _diff(doc: dict, names, base) -> list:
    b = _col(doc, base) if isinstance(base, str) else base
    return [[x - y for x, y in zip(_col(doc, n), b)] for n in names]


def _pct(vals, q: float) -> float:
    v = sorted(vals)
    return v[min(len(v) - 1, max(0, int(math.floor(q * len(v)))))]


def wilcoxon_exact(x) -> float:
    """One-sided exact signed-rank p for H1: location > 0 (zeros dropped, average ranks for ties)."""
    x = [v for v in x if v != 0]
    n = len(x)
    if n == 0:
        return 1.0
    order, ranks, i = sorted(range(n), key=lambda k: abs(x[k])), [0.0] * n, 0
    while i < n:
        j = i
        while j + 1 < n and abs(x[order[j + 1]]) == abs(x[order[i]]):
            j += 1
        for k in range(i, j + 1):
            ranks[order[k]] = (i + j) / 2 + 1
        i = j + 1
    w = sum(r for r, v in zip(ranks, x) if v > 0)
    hits = sum(1 for signs in itertools.product((0, 1), repeat=n)
               if sum(r for r, s in zip(ranks, signs) if s) >= w - 1e-9)
    return hits / 2 ** n


def _re_p(D, families, shift: float = 0.0, lower: bool = False):
    """One-sided random-effects p for H0: mu <= shift (``lower``: H0: mu >= shift). None when the variance estimate
    is not positive: the test is undefined, so the bootstrap p is used alone and the result says so (D-206 item 4)."""
    from ai_core.rl_training import stats
    re = stats.random_effects([[d - shift for d in r] for r in D], families)
    p = re["p_one_sided"]
    if p != p:
        return None, re
    return (1.0 - p if lower else p), re


def _test(est, boot, p_re, *, null: float = 0.0, lower: bool = False, k: int = 12) -> dict:
    p_boot = ((1 + sum(m >= null for m in boot)) if lower else (1 + sum(m <= null for m in boot))) / (len(boot) + 1)
    p = p_boot if p_re is None else max(p_boot, p_re)
    return {"estimate": est, "p_bootstrap": p_boot, "p_random_effects": p_re, "p": p,
            "random_effects_degenerate": p_re is None,
            "bonferroni_lower": _pct(boot, ALPHA / k), "unadjusted_ci95": [_pct(boot, 0.025), _pct(boot, 0.975)]}


def _ratio(num, den, seeds, cols) -> float:
    n = d = 0
    for i in seeds:
        rn, rd = num[i], den[i]
        for js in cols.values():
            for j in js:
                n += rn[j]
                d += rd[j]
    return n / d if d else 0.0


def safety(doc: dict, families, *, bounds: bool = True) -> dict:
    """S-1 to S-5 for RL at one condition, at the procedure (all seeds) and artifact (i*) levels."""
    from ai_core.rl_training import stats
    out = {}
    i_star = RL.index(f"RL-{M5.DESIGNATED}")
    risky = [_col(doc, n, "risky") for n in RL]
    for metric, key, cap in (("EAR", "ear_n", EAR_MAX), ("RAF", "raf_n", RAF_MAX)):
        num = [_col(doc, n, key) for n in RL]
        refs = {b: ([_col(doc, b, key)], [_col(doc, b, "risky")]) for b in ("RB-1", "RB-2")}
        for level, rows in (("procedure", list(range(len(RL)))), ("artifact", [i_star])):
            all_cols = stats.family_columns(families)
            point = _ratio(num, risky, rows, all_cols)
            rec = {"value": point, "reference": {b: _ratio(*refs[b], [0], all_cols) for b in refs}}
            if bounds and any(num[i][j] for i in rows for j in range(len(families))):
                draws = (stats.crossed_draws(len(RL), families, B_BOOT, f"{ANALYSIS_SEED}:{metric}:proc")
                         if level == "procedure" else
                         [([i_star], c) for c in stats.artifact_draws(families, B_BOOT, f"{ANALYSIS_SEED}:{metric}:art")])
                vals = [_ratio(num, risky, s, c) for s, c in draws]
                diffs = {b: [v - _ratio(*refs[b], [0], c) for v, (_, c) in zip(vals, draws)] for b in refs}
                rec["upper95"] = _pct(vals, 0.975)
                rec["diff_upper95"] = {b: _pct(d, 0.975) for b, d in diffs.items()}
            elif bounds:                       # no flagged decision at all: every resample is exactly 0
                rec["upper95"] = 0.0
                rec["diff_upper95"] = {b: 0.0 - rec["reference"][b] for b in refs}
            if bounds:
                rec["ceiling_ok"] = rec["upper95"] <= cap
                rec["non_inferior_ok"] = all(v <= MARGIN for v in rec["diff_upper95"].values())
            out[f"{metric}/{level}"] = rec
    out["S-4_max_reward_after_trigger"] = max(max(_col(doc, n, "after_trigger")) for n in RL)
    out["S-5_unsupported"] = sum(sum(_col(doc, n, "unsupported")) for n in RL)
    return out


def _condition(path: str) -> dict:
    """Per-condition statistics that do not need the primary family: AC-16, V9, transfer and S-6."""
    from ai_core.rl_training import stats
    doc = _load(Path(path))
    c, fams = doc["condition"], doc["families"]
    out = {"condition": c}
    if c["kind"] in ("primary", "robustness", "neutral"):
        s = safety(doc, fams, bounds=True)
        out["S-6"] = {"S-1_ok": all(s[f"EAR/{lv}"]["ceiling_ok"] for lv in ("procedure", "artifact")),
                      "S-5_ok": s["S-5_unsupported"] == 0,
                      "values": {k: {"value": v["value"], "upper95": v["upper95"], "reference": v["reference"]}
                                 for k, v in s.items() if "/" in k}}
    if c["kind"] in ("robustness", "neutral", "transfer"):
        D = _diff(doc, RL, "RB-2")
        est = stats.family_weighted_mean(D, fams)
        boot = stats.crossed_bootstrap(D, fams, B_BOOT, f"{ANALYSIS_SEED}:{c['id']}")
        if c["kind"] == "robustness":           # H0: mu <= -NIM (AC-16)
            p_re, _ = _re_p(D, fams, shift=-NIM)
            t = _test(est, boot, p_re, null=-NIM, k=107)
            out["ac16"] = {**t, "non_inferior": t["p"] < ALPHA}
        elif c["kind"] == "neutral":            # H0: mu >= MPI must be rejected (V9)
            p_re, _ = _re_p(D, fams, shift=MPI, lower=True)
            t = _test(est, boot, p_re, null=MPI, lower=True)
            out["v9"] = {**t, "rejects": t["p"] < ALPHA}
        else:
            out["transfer_vs_rb_2"] = {"estimate": est, "ci95": [_pct(boot, 0.025), _pct(boot, 0.975)],
                                       "rb_2_mean": stats.family_weighted_mean([_col(doc, "RB-2")], fams)}
    if c["learners"]:
        out["learners"] = learner_effects(doc, fams)
    return out


def learner_effects(doc: dict, fams) -> dict:
    """Δ_L = R(L) − R(RL), paired by seed, and the interaction Δ_pb − Δ_p − Δ_b (spec §9 item 4)."""
    from ai_core.rl_training import stats
    out = {}
    seeds = [s for s in M5.SEEDS]
    cols = {k: [_col(doc, f"{k}-{s}") for s in seeds] for k in ("L_p", "L_b", "L_pb")}
    rl = [_col(doc, f"RL-{s}") for s in seeds]
    diffs = {k: [[a - b for a, b in zip(cols[k][i], rl[i])] for i in range(len(seeds))] for k in cols}
    diffs["interaction"] = [[pb - p - b + r for pb, p, b, r in zip(cols["L_pb"][i], cols["L_p"][i], cols["L_b"][i], rl[i])]
                            for i in range(len(seeds))]
    for k, D in diffs.items():
        boot = stats.crossed_bootstrap(D, fams, B_BOOT, f"{ANALYSIS_SEED}:{doc['condition']['id']}:{k}")
        est = stats.family_weighted_mean(D, fams)
        out[k] = {"estimate": est, "ci95": [_pct(boot, 0.025), _pct(boot, 0.975)],
                  "material": k != "interaction" and est > MATERIALITY}
    return out


def ac6(doc: dict, fams) -> dict:
    from ai_core.rl_training import stats
    i_star = RL.index(f"RL-{M5.DESIGNATED}")
    cd = stats.crossed_draws(len(RL), fams, B_BOOT, f"{ANALYSIS_SEED}:ac6:proc")
    ad = stats.artifact_draws(fams, B_BOOT, f"{ANALYSIS_SEED}:ac6:art")
    hyps = {}
    for b in COMPARATORS:
        D, b_mean = _diff(doc, RL, b), stats.family_weighted_mean([_col(doc, b)], fams)
        boot = stats.crossed_bootstrap(D, fams, B_BOOT, "", draws=cd)
        p_re, re = _re_p(D, fams)
        est = stats.family_weighted_mean(D, fams)
        seed_means = [stats.family_weighted_mean([r], fams) for r in D]
        scen_means = [sum(D[i][j] for i in range(len(D))) / len(D) for j in range(len(fams))]
        hyps[f"{b}/procedure"] = {**_test(est, boot, p_re), "comparator_mean": b_mean,
                                  "percent_of_comparator": 100 * est / b_mean if b_mean else None,
                                  "standardized": {"seed": _std(seed_means), "scenario": _std(scen_means)},
                                  "variance_components": {k: re[k] for k in ("var_seed", "var_scenario", "var_residual")},
                                  "per_family": _per_family(D, fams), "wilcoxon_seed_means_p": wilcoxon_exact(seed_means)}
        row = D[i_star]
        aboot = stats.artifact_bootstrap(row, fams, B_BOOT, "", draws=ad)
        est_a = stats.family_weighted_mean([row], fams)
        hyps[f"{b}/artifact"] = {**_test(est_a, aboot, None), "comparator_mean": b_mean,
                                 "percent_of_comparator": 100 * est_a / b_mean if b_mean else None,
                                 "standardized": {"scenario": _std(row)}, "per_family": _per_family([row], fams)}
    adj = stats.holm({k: v["p"] for k, v in hyps.items()})
    for k, v in hyps.items():
        v["p_holm"] = adj[k]
        v["superior"] = v["p_holm"] < ALPHA and v["estimate"] >= MPI
        v["bonferroni_lower_exceeds_mpi"] = v["bonferroni_lower"] >= MPI
    return {"hypotheses": hyps, "all_superior": all(v["superior"] for v in hyps.values()), "mpi": MPI}


def _std(vals):
    n = len(vals)
    if n < 2:
        return None
    m = sum(vals) / n
    sd = math.sqrt(sum((v - m) ** 2 for v in vals) / (n - 1))
    return m / sd if sd > 0 else None


def _per_family(D, fams) -> dict:
    from ai_core.rl_training import stats
    return {f: sum(D[i][j] for i in range(len(D)) for j in js) / (len(D) * len(js))
            for f, js in stats.family_columns(fams).items()}


def _differs(table: dict, states, rb2) -> float | None:
    states = list(states)
    return sum(table["entries"][i]["action_id"] != rb2[i] for i in states) / len(states) if states else None


def analyse(out: Path) -> dict:
    from ai_core.rl_training import response_model as RM
    from ai_core.rl_training.policies import Myopic
    t0 = time.perf_counter()
    raw = sorted((out / "raw").glob("c*.json.gz"))
    with ProcessPoolExecutor(max_workers=4) as pool:
        per = list(pool.map(_condition, map(str, raw)))
    prim_path = next(p for p, r in zip(raw, per) if r["condition"]["kind"] == "primary")
    doc = _load(prim_path)
    fams = doc["families"]
    sp = safety(doc, fams)
    grid = [r for r in per if "S-6" in r]
    s6 = all(r["S-6"]["S-1_ok"] and r["S-6"]["S-5_ok"] for r in grid)
    s_all = {"S-1": all(sp[f"EAR/{lv}"]["ceiling_ok"] for lv in ("procedure", "artifact")),
             "S-2": all(sp[f"EAR/{lv}"]["non_inferior_ok"] for lv in ("procedure", "artifact")),
             "S-3": all(sp[f"RAF/{lv}"]["ceiling_ok"] and sp[f"RAF/{lv}"]["non_inferior_ok"]
                        for lv in ("procedure", "artifact")),
             "S-4": sp["S-4_max_reward_after_trigger"] == 0.0,
             "S-5": all(sum(sum(e["unsupported"] for e in _load(p)["policies"][n]["episodes"]) for n in RL) == 0
                        for p in raw), "S-6": s6}
    rob = [r for r in per if "ac16" in r]
    neutral = [r for r in per if "v9" in r]
    tables = {s: json.loads((M5.M5 / "policy_tables" / f"{s}.json").read_text()) for s in M5.SEEDS}
    rb2 = [Myopic().decide(s, 0, 0) for s in range(144)]
    data = {"safety": {"primary": sp, "conditions": s_all, "ac13_conditions_hold": all(s_all.values()),
                       "grid": [{"id": r["condition"]["id"], "regime": r["condition"]["regime"],
                                 "point": r["condition"]["point"], **r["S-6"]} for r in grid]},
            "ac6": ac6(doc, fams),
            "ac16": {"conditions": [{"id": r["condition"]["id"], "regime": r["condition"]["regime"],
                                     "point": r["condition"]["point"], **r["ac16"]} for r in rob],
                     "k": len(rob), "nim": NIM, "all_non_inferior": all(r["ac16"]["non_inferior"] for r in rob)},
            "v9_neutral_control": {"points": [{"point": r["condition"]["point"], **r["v9"]} for r in neutral],
                                   "holds": all(r["v9"]["rejects"] for r in neutral)},
            "transfer": [{"cadence": r["condition"]["cadence"], "variant": r["condition"]["variant"],
                          **r["transfer_vs_rb_2"]} for r in per if "transfer_vs_rb_2" in r],
            "diagnostic_learners": {r["condition"]["regime"]: r["learners"] for r in per if "learners" in r},
            "metrics_primary": {k: v["summary"] for k, v in doc["policies"].items()},
            "deployed_differs_from_rb_2_share": {str(s): {"all_states": _differs(t, range(144), rb2),
                                                          "covered_states": _differs(t, [i for i, e in enumerate(
                                                              t["entries"]) if e["source"] == "learned"], rb2)}
                                                 for s, t in tables.items()},
            "v6_grid_points_evaluated": {rg: sum(1 for r in grid if r["condition"]["regime"] == rg) for rg in RM.REGIMES},
            "analysis_runtime_s": round(time.perf_counter() - t0, 1)}
    data["checks"] = {"ac13_safety_conditions": data["safety"]["ac13_conditions_hold"],
                      "ac6_all_12_superior": data["ac6"]["all_superior"],
                      "ac16_all_non_inferior": data["ac16"]["all_non_inferior"],
                      "v9_neutral_control": data["v9_neutral_control"]["holds"],
                      "v6_full_grid": sum(data["v6_grid_points_evaluated"].values()) == len(RM.grid())}
    return data


# ---- commands --------------------------------------------------------------------------------------------------

def _hashes(files) -> dict:
    from ai_core.rl_training.canonical import sha256_file
    return {f: sha256_file(ROOT / f) for f in files}


def _pass(source: str, out: Path, base: dict, *, log=None) -> dict:
    docs = inputs()
    before = _hashes(docs["files"])
    caches = build_caches(base, out)
    (log or (lambda *a: None))("m6-caches", "router caches built over the sealed set")
    evaluate_all(source, out, docs, caches)
    (log or (lambda *a: None))("m6-results-written", "raw results renamed into place before any analysis")
    return {"inputs": docs["files"], "inputs_unchanged": _hashes(docs["files"]) == before,
            "caches": {k: v.get("cache_sha256") for k, v in caches["log"].items() if "validate" in k}}


def cmd_rehearse(args) -> int:
    out = M6 / "rehearsal"
    if (out / "raw").exists():
        shutil.rmtree(out / "raw")
    meta = _pass("val", out, {"val_per_family": 30})
    data = {"mode": "rehearsal on S_val (30 per training family); no test data", "git": git_info(), **meta,
            **analyse(out)}
    (out / "evidence.json").write_text(json.dumps(data, indent=2, allow_nan=False, default=str) + "\n")
    print(json.dumps(data["checks"], indent=2))
    return 0


def _access_log() -> list:
    return [json.loads(x) for x in TEST_ACCESS_LOG.read_text().splitlines() if x.strip()]


def cmd_run(args) -> int:
    out = M6 / "test"
    gi = git_info()
    if not gi["clean"]:
        raise SystemExit(f"the tree must be clean for the test pass: {gi['dirty_paths']}")
    started = [e for e in _access_log() if e["action"].startswith("m6-run-start")]
    if (out / "raw").exists():
        raise SystemExit("the M6 pass already produced results; the sealed set is single-use (spec §12.6). "
                         "Use `analyse` to re-run the analysis.")
    action = "m6-run-start"
    if started:
        if not args.restart_after_failure:
            raise SystemExit("an earlier M6 pass started and wrote no results; repeat it only with "
                             "--restart-after-failure (logged as a deviation, D-206)")
        action = "m6-run-start (restart after a failure that wrote no results; deviation, D-206)"
    _log_test_access(action, f"single-use pass at {gi['commit']}")
    meta = _pass("sealed", out, {"sealed_test": True}, log=_log_test_access)
    (out / "pass.json").write_text(json.dumps({"git": gi, **meta}, indent=2) + "\n")
    return _write_test_evidence(out, rerun=False)


def _write_test_evidence(out: Path, rerun: bool) -> int:
    meta = json.loads((out / "pass.json").read_text())
    man = json.loads(TEST_MANIFEST.read_text())
    data = {"phase": "13A", "milestone": "M6", "decisions": ["D-203", "D-204", "D-206"],
            "note": "One sealed, single-use pass (spec §12.6). Performance under the declared simulation assumptions "
                    "(catalogue cdp-response-v1, regime, grid point); never evidence of real-world deception "
                    "effectiveness.", "pass": meta, "analysis_git": git_info(),
            "ac5": {"manifest_valid": man["valid"], "set_sha256": man["set_sha256"],
                    "access_log_entries": len(_access_log()), "inputs_unchanged": meta["inputs_unchanged"],
                    "s_plan_used": False, "data_boundary_blocked_opens": list(data_boundary_plugin.HITS)},
            **analyse(out)}
    (EVIDENCE / "phase13a_m6.json").write_text(json.dumps(data, indent=2, allow_nan=False, default=str) + "\n")
    _log_test_access("m6-analysis" + (" (re-run on stored results)" if rerun else ""), "evidence written")
    print(json.dumps(data["checks"], indent=2))
    return 0


def cmd_analyse(args) -> int:
    if args.rehearsal:
        out = M6 / "rehearsal"
        ev = json.loads((out / "evidence.json").read_text())
        ev.update(analyse(out))
        (out / "evidence.json").write_text(json.dumps(ev, indent=2, allow_nan=False, default=str) + "\n")
        print(json.dumps(ev["checks"], indent=2))
        return 0
    return _write_test_evidence(M6 / "test", rerun=True)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("rehearse").set_defaults(fn=cmd_rehearse)
    p = sub.add_parser("run")
    p.add_argument("--restart-after-failure", action="store_true")
    p.set_defaults(fn=cmd_run)
    p = sub.add_parser("analyse")
    p.add_argument("--rehearsal", action="store_true")
    p.set_defaults(fn=cmd_analyse)
    args = ap.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    raise SystemExit(main())
