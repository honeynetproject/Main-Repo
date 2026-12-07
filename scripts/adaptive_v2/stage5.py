#!/usr/bin/env python3
"""MC agent v2, Stage 5 tooling: A/A, pilot and the pinned sample-size addendum (Revision 3 §4.4–§4.5, §11 stages
5a–5c; pre-registration §2, §3 E1, E2, E7, §5; D-347). [IMPL]; every number from a live run is [LAB].

    addendum-stage5               pin this tool and the Stage 5 plan (addendum role "stage5") before the first A/A run
    switch <arm>                  owner, on the VM (sudo): act-frozen on the pinned warm-start table with
                                  ADAPTIVE_POLICY=<arm> (agent | rule-v2 | random | static-a), or `shadow`; captures the
                                  egress counters first, recreates ai-core, checks the agent status, logs the switch
    run-command <aa-1|aa-2|pilot-candidate|pilot-expert>
                                  print the persona-runner command of that run (Claude runs it on the VM after the
                                  owner's go-ahead for that run, as in 13C, D-322)
    aa --run1 DIR --run2 DIR      5a: rule-v2 twice on heldout 5000-5099: sigma_AA, the drift between the runs with its
                                  interval, failure counts, and the drift rule's outcome (interleaved or sequential)
    pilot --candidate DIR --expert DIR
                                  5b: candidate and rule-v2 on heldout 5200-5399: the paired SD sigma_d and its 90 %
                                  upper bound; the mean difference and the arm means go to a SEALED file only
    n                             5c: the pinned computation of n (E1, E2), the cap check, the conjunction power check
                                  and the resampling check; writes and pins addendum 3 (role "n") before any
                                  confirmation seed is touched
    safety --run DIR --egress-before F --egress-after F
                                  the AC13C-6 checks for one run (13C tool, read-only)

``aa``, ``pilot`` and ``n`` refuse unless the Stage 0 pins and addendum "stage5" are intact and this file still has its
pinned SHA-256. Returns are the 13C replay returns of act-frozen sessions (D-326): the stored event rows replayed with
the unchanged tracker and reward v2. No confirmation seed (heldout 6000-7999) is read by anything here.
"""
from __future__ import annotations

import argparse
import json
import math
import random
import statistics
import sys
from datetime import datetime, timezone
from pathlib import Path
from statistics import NormalDist
from typing import Dict, List, Mapping, Optional, Sequence

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
for _p in (str(ROOT), str(HERE), str(ROOT / "scripts" / "phase13c"), str(ROOT / "scripts" / "phase13v2")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

STAGE5_VERSION = "cdp-mc-v2-stage5-v1"
EVIDENCE = ROOT / "docs" / "phases" / "evidence"
REPORTS = ROOT / "reports" / "adaptive_v2"
SEALED = REPORTS / "sealed"
PIN_FILE = EVIDENCE / "mc_v2_prereg_pin.json"
ADDENDUM_STAGE5 = EVIDENCE / "mc_v2_addendum_stage5.json"
ADDENDUM_N = EVIDENCE / "mc_v2_addendum3_n.json"
WARM_START_SHA256 = "ec736076c59fee1470deb47674d095127ab6c3c1732d68490c45a2a781ff865e"
CADIR = "/app/state/adaptive/v2"
ARMS = ("agent", "rule-v2", "random", "static-a")

# Pre-registration §2, §3 E1/E2, §5 (D-332, D-333); Revision 3 §4.5. Sets are (split, first, count).
PLAN = {
    "aa_set": ["heldout", 5000, 100], "pilot_set": ["heldout", 5200, 200],
    "aa_policy": "rule-v2", "pilot_arms": ["agent", "rule-v2"],
    "drift_threshold": 0.1, "drift_interval": "two-sided 95 % paired bootstrap, 10,000 resamples",
    "alpha_one_sided": 0.05, "power": 0.80, "delta_live": 0.3, "mu1_non_inferiority": 0.0,
    "planning": {"random": {"effect": 0.84, "sd": 2.52}, "static-a": {"effect": 1.07, "sd": 1.57}},
    "sigma_ub_level": 0.90, "min_n": 120, "pair_loss_q": 0.10, "block": 20, "cap_per_arm": 1200,
    "confirmation_reserve": ["heldout", 6000, 2000],
    "conjunction_power": "product of the three normal-approximation powers (the statistics taken as independent: "
                         "conservative for a conjunction of positively correlated tests)",
    "resampling_check": "2,000 seeded resamples of the centred pilot differences at n_target; reported, changes "
                        "nothing (Revision 3 §4.5)",
    "warm_start_sha256": WARM_START_SHA256, "concurrency": 4,
}
RUNS = {"aa-1": ("aa_set", "rule-v2"), "aa-2": ("aa_set", "rule-v2"), "pilot-candidate": ("pilot_set", "agent"),
        "pilot-expert": ("pilot_set", "rule-v2")}
CODE = ["scripts/adaptive_v2/stage5.py", "scripts/adaptive_v2/stage4.py", "scripts/phase13c/live.py",
        "scripts/phase13c/persona_runner.py", "scripts/phase13c/personas.py", "scripts/phase13c/analysis.py",
        "ai_core/adaptive/tracker.py", "ai_core/adaptive/reward.py", "ai_core/adaptive/features.py"]


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


# ---- statistics (standard library) ----------------------------------------------------------------------------------

def _gamma_p(a: float, x: float) -> float:
    """Regularized lower incomplete gamma P(a, x): series for x < a + 1, continued fraction otherwise."""
    if x <= 0:
        return 0.0
    lg = math.lgamma(a)
    if x < a + 1:
        term = total = 1.0 / a
        ap = a
        for _ in range(10000):
            ap += 1
            term *= x / ap
            total += term
            if abs(term) < abs(total) * 1e-15:
                break
        return total * math.exp(-x + a * math.log(x) - lg)
    b, c, d = x + 1 - a, 1e300, 1 / (x + 1 - a)
    h = d
    for i in range(1, 10000):
        an = -i * (i - a)
        b += 2
        d = an * d + b
        d = 1e-300 if abs(d) < 1e-300 else d
        c = b + an / c
        c = 1e-300 if abs(c) < 1e-300 else c
        d = 1 / d
        delta = d * c
        h *= delta
        if abs(delta - 1) < 1e-15:
            break
    return 1 - math.exp(-x + a * math.log(x) - lg) * h


def chi2_ppf(p: float, k: int) -> float:
    """The p-quantile of the chi-square distribution with k degrees of freedom (lower tail), by bisection."""
    lo, hi = 0.0, k + 40 * math.sqrt(2 * k) + 100
    for _ in range(200):
        mid = (lo + hi) / 2
        if _gamma_p(k / 2, mid / 2) < p:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def sigma_upper(s: float, m: int, level: float = 0.90) -> float:
    """Pre-registration E7: s * sqrt((m - 1) / chi2_{1 - level, m - 1}), chi2 the LOWER (1 - level) quantile."""
    return s * math.sqrt((m - 1) / chi2_ppf(1 - level, m - 1))


def ceil20(x: float, block: int = 20) -> int:
    return int(math.ceil(x / block - 1e-12) * block)


def n_required(sd: float, delta_effect: float, power: float, alpha: float = 0.05) -> float:
    z = NormalDist().inv_cdf(1 - alpha) + NormalDist().inv_cdf(power)
    return (z * sd / delta_effect) ** 2


def conjunction_power(n: int, comps: Mapping[str, tuple], alpha: float = 0.05) -> float:
    """P(all three one-sided tests reject) under the planning values, with the statistics independent: the product of
    the three normal-approximation powers (exact for independent statistics, conservative for positively correlated
    ones)."""
    za = NormalDist().inv_cdf(1 - alpha)
    return math.prod(NormalDist().cdf(eff * math.sqrt(n) / sd - za) for eff, sd in comps.values())


def resampling_power(diffs: Sequence[float], n: int, delta: float, reps: int = 2000,
                     seed: str = "cdp-mc-v2-resampling") -> float:
    """Share of resamples (n draws from the pilot differences centred at 0) whose normal one-sided 95 % lower bound
    is above -delta. The centring removes the pilot's mean difference, which stays sealed."""
    mu = statistics.fmean(diffs)
    c = [d - mu for d in diffs]
    za = NormalDist().inv_cdf(0.95)
    rng = random.Random(seed)
    hits = 0
    for _ in range(reps):
        x = [c[rng.randrange(len(c))] for _ in range(n)]
        if statistics.fmean(x) - za * statistics.stdev(x) / math.sqrt(n) > -delta:
            hits += 1
    return hits / reps


def compute_n(sigma_ub: float, plan: Mapping = PLAN, pilot_diffs: Optional[Sequence[float]] = None) -> dict:
    """E1 and E2: the pinned procedure; no other input than sigma_UB (and the centred pilot differences for the
    reported resampling check)."""
    p = plan
    comps = {"non_inferiority_vs_rule_v2": (p["mu1_non_inferiority"] + p["delta_live"], sigma_ub),
             "superiority_vs_random": (p["planning"]["random"]["effect"], p["planning"]["random"]["sd"]),
             "superiority_vs_static_a": (p["planning"]["static-a"]["effect"], p["planning"]["static-a"]["sd"])}
    n_c = {k: n_required(sd, eff, p["power"], p["alpha_one_sided"]) for k, (eff, sd) in comps.items()}
    n_target = ceil20(max(p["min_n"], math.ceil(max(n_c.values()))), p["block"])
    joint = conjunction_power(n_target, comps, p["alpha_one_sided"])
    raised = 0
    while joint < p["power"] and n_target <= p["cap_per_arm"]:
        n_target += p["block"]
        raised += 1
        joint = conjunction_power(n_target, comps, p["alpha_one_sided"])
    n_run = ceil20(n_target / (1 - p["pair_loss_q"]), p["block"])
    feasible = n_target <= p["cap_per_arm"] and n_run <= p["confirmation_reserve"][2]
    out = {"n_per_comparison": {k: round(v, 3) for k, v in n_c.items()}, "n_target": n_target,
           "raised_for_conjunction_steps": raised, "conjunction_power_at_n_target": joint, "n_run": n_run,
           "feasible": feasible,
           "outcome": "confirmation may proceed at the pinned n" if feasible else
                      "not performed: infeasible at the approved margin (pre-registration §2, Revision 3 §4.2.1)",
           "confirmation_positions": ([p["confirmation_reserve"][0], p["confirmation_reserve"][1], n_run]
                                      if feasible else None),
           "hours_estimate_four_arms_at_25_s": round(4 * n_run * 25 / 3600, 1)}
    if pilot_diffs is not None:
        out["resampling_power_at_n_target"] = resampling_power(pilot_diffs, n_target, p["delta_live"])
    return out


def paired_ci95(diffs: Sequence[float], seed: str) -> dict:
    import analysis as A
    b = A.paired_bootstrap(list(diffs), [0.0] * len(diffs), seed=seed)
    return {"n": b["n"], "mean": b["mean_diff"], "ci95": b["ci"]}


# ---- runs and pairing ----------------------------------------------------------------------------------------------

def arm_episodes(run_dir: Path, *, policy: str, data_root: Path = ROOT, lab=None) -> dict:
    """Replay returns of one act-frozen run, with the checks that it ran as the arm it claims."""
    import live as LV
    lab = lab or LV.Lab(data_root)
    run = LV.load_run(Path(run_dir))
    eps = LV.frozen_episodes(lab, run)
    recs = run["records"]
    problems = []
    for e in eps:
        if e["modes"] != ["act-frozen"] or e["policies"] != [policy] or e["qtables"] != [WARM_START_SHA256]:
            problems.append({"session": e["session"], "modes": e["modes"], "policies": e["policies"],
                             "qtables": e["qtables"]})
    return {"dir": str(run_dir), "episodes": eps, "records": len(recs),
            "not_ok": sum(1 for r in recs if not r.get("ok")),
            "unmapped": sum(1 for r in recs if r.get("ok") and not r.get("cowrie_session")),
            "misaligned": sum(1 for e in eps if not e["aligned"]), "wrong_arm": problems}


def pair(a: Sequence[Mapping], b: Sequence[Mapping]) -> List[tuple]:
    """(item, a_return, b_return) for persona instances present, aligned and valid in both arms."""
    kb = {(e["family"], e["seed"], e["split"]): e for e in b if e["aligned"]}
    out = []
    for e in a:
        k = (e["family"], e["seed"], e["split"])
        if e["aligned"] and k in kb:
            out.append((k, e["return"], kb[k]["return"]))
    return out


def _arm_summary(arm: Mapping) -> dict:
    return {k: arm[k] for k in ("dir", "records", "not_ok", "unmapped", "misaligned")} | {
        "episodes": len(arm["episodes"]), "wrong_arm": len(arm["wrong_arm"])}


def analyse_aa(run1: Mapping, run2: Mapping, plan: Mapping = PLAN) -> dict:
    pairs = pair(run1["episodes"], run2["episodes"])
    d = [x - y for _k, x, y in pairs]
    ci = paired_ci95(d, "cdp-mc-v2-aa") if d else {"n": 0}
    sigma = statistics.stdev(d) if len(d) > 1 else None
    drift = bool(d) and (abs(ci["mean"]) > plan["drift_threshold"] or not (ci["ci95"][0] <= 0 <= ci["ci95"][1]))
    valid = bool(d) and not run1["wrong_arm"] and not run2["wrong_arm"]
    return {"stage": "5a A/A", "evidence_label": "[LAB]", "policy": plan["aa_policy"], "set": plan["aa_set"],
            "runs": [_arm_summary(run1), _arm_summary(run2)], "pairs": len(d), "sigma_aa": sigma,
            "drift": ci, "drift_rule": f"|mean| > {plan['drift_threshold']} or the 95 % interval excludes 0",
            "drift_found": drift, "confirmation_arm_order": "interleaved by block" if drift else "sequential",
            "valid": valid}


def analyse_pilot(cand: Mapping, expert: Mapping, plan: Mapping = PLAN) -> tuple:
    """(evidence, sealed): the evidence holds no mean of either arm and no mean difference."""
    pairs = pair(cand["episodes"], expert["episodes"])
    d = [x - y for _k, x, y in pairs]
    m = len(d)
    s = statistics.stdev(d) if m > 1 else None
    ub = sigma_upper(s, m, plan["sigma_ub_level"]) if s is not None else None
    evidence = {"stage": "5b pilot", "evidence_label": "[LAB]", "set": plan["pilot_set"],
                "runs": {"candidate": _arm_summary(cand), "expert": _arm_summary(expert)}, "pairs": m,
                "sigma_d": s, "sigma_ub_90": ub, "chi2_lower_10": chi2_ppf(0.10, m - 1) if m > 1 else None,
                "valid": m > 1 and not cand["wrong_arm"] and not expert["wrong_arm"],
                "sealed": "the mean difference and both arm means are in the sealed file only (Revision 3 §4.2.1)"}
    sealed = {"stage": "5b pilot, SEALED until the confirmatory analysis", "pairs": m,
              "mean_difference_candidate_minus_rule_v2": statistics.fmean(d) if d else None,
              "candidate_mean": statistics.fmean(x for _k, x, _y in pairs) if pairs else None,
              "rule_v2_mean": statistics.fmean(y for _k, _x, y in pairs) if pairs else None,
              "differences": d}
    return evidence, sealed


# ---- pins ------------------------------------------------------------------------------------------------------------

def _ladder():
    import ladder as L
    return L


def check_pins(pin_file: Path = PIN_FILE) -> dict:
    L = _ladder()
    for rel, h in L._pin_doc(pin_file)["sha256"].items():
        if L.sha256(ROOT / rel) != h:
            raise SystemExit(f"{rel} differs from its Stage 0 pin")
    try:
        add = L.pinned(pin_file, "stage5")
    except L.LadderError as e:
        raise SystemExit(str(e)) from None
    bad = sorted(f for f, h in add["code_sha256"].items() if L.sha256(ROOT / f) != h)
    if bad:
        raise SystemExit(f"code changed since the stage-5 addendum: {bad}")
    return add


def addendum_stage5() -> dict:
    L = _ladder()
    return {"version": "cdp-mc-v2-addendum-stage5", "pre_registration_section": "6 (stages 4 to 7: 5c)",
            "tool": STAGE5_VERSION, "plan": PLAN, "code_sha256": {f: L.sha256(ROOT / f) for f in CODE},
            "runs": {k: {"set": PLAN[v[0]], "policy": v[1]} for k, v in RUNS.items()}, "written_at": now()}


def _write(path: Path, doc: Mapping) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(doc, indent=1, sort_keys=True, default=str) + "\n")


# ---- the owner's arm switch -------------------------------------------------------------------------------------------

def env_lines(arm: str) -> Dict[str, str]:
    if arm == "shadow":
        return {"ORCHESTRATOR_MODE": "shadow", "ADAPTIVE_AGENT": "v2", "ADAPTIVE_QTABLE": f"{CADIR}/qtable.json",
                "ADAPTIVE_CONFIG": f"{CADIR}/config.json"}
    if arm not in ARMS:
        raise SystemExit(f"arm must be one of {ARMS} or shadow")
    return {"ORCHESTRATOR_MODE": "act-frozen", "ADAPTIVE_AGENT": "v2", "ADAPTIVE_QTABLE": f"{CADIR}/qtable.json",
            "ADAPTIVE_QTABLE_SHA256": WARM_START_SHA256, "ADAPTIVE_CONFIG": f"{CADIR}/config.json",
            "ADAPTIVE_POLICY": arm}


KEYS = ("ORCHESTRATOR_MODE", "ADAPTIVE_AGENT", "ADAPTIVE_QTABLE", "ADAPTIVE_QTABLE_SHA256", "ADAPTIVE_CONFIG",
        "ADAPTIVE_POLICY")


def rewrite_env(text: str, values: Mapping[str, str]) -> str:
    lines = [l for l in text.splitlines() if l.split("=", 1)[0] not in KEYS]
    return "\n".join(lines + [f"{k}={v}" for k, v in values.items()]) + "\n"


def switch(arm: str, host=None, env_path: Path = ROOT / ".env", wait=None) -> dict:
    import os
    import time
    import stage4 as S4
    host = host or S4.Host()
    host.sudo_ready()
    egress = host.egress(f"switch-{arm}")
    values = env_lines(arm)
    tmp = env_path.with_name(".env.stage5.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as fh:
        fh.write(rewrite_env(env_path.read_text(), values))
    os.replace(tmp, env_path)
    host.compose("up", "-d", "--no-deps", "ai-core")
    st = None
    for _ in range(30):
        (wait or time.sleep)(2)
        st = host.agent_status()
        if st:
            break
    want_mode = values["ORCHESTRATOR_MODE"]
    bad = []
    st = st or {}
    if st.get("mode") != want_mode:
        bad.append(f"mode {st.get('mode')!r}, requested {want_mode!r}")
    if (st.get("versions") or {}).get("agent") != "cdp-adaptive-agent-v2":
        bad.append("the agent is not cdp-adaptive-agent-v2")
    if arm != "shadow" and (st.get("policy") != arm or st.get("qtable_loaded_sha256") != WARM_START_SHA256):
        bad.append(f"policy {st.get('policy')!r} or table {str(st.get('qtable_loaded_sha256'))[:12]} is not the arm")
    rec = {"at": now(), "arm": arm, "env": values, "egress": str(Path(egress).relative_to(ROOT)), "status": st,
           "check": "OK" if not bad else "MISMATCH: " + "; ".join(bad)}
    REPORTS.mkdir(parents=True, exist_ok=True)
    with open(REPORTS / "stage5-switch-log.jsonl", "a") as fh:
        fh.write(json.dumps(rec, sort_keys=True) + "\n")
    return rec


def run_command(name: str) -> str:
    key, _policy = RUNS[name]
    split, start, n = PLAN[key]
    return (f".venv/bin/python scripts/phase13c/persona_runner.py run --set {split} --start {start} --sessions {n} "
            f"--concurrency {PLAN['concurrency']} --lag-db data/app/db/platform.sqlite3 "
            f"--out reports/adaptive_v2/{name}-$(date -u +%Y%m%dT%H%M%SZ)")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("addendum-stage5")
    sub.add_parser("switch").add_argument("arm")
    sub.add_parser("run-command").add_argument("name", choices=sorted(RUNS))
    a = sub.add_parser("aa")
    a.add_argument("--run1", type=Path, required=True)
    a.add_argument("--run2", type=Path, required=True)
    p = sub.add_parser("pilot")
    p.add_argument("--candidate", type=Path, required=True)
    p.add_argument("--expert", type=Path, required=True)
    sub.add_parser("n")
    s = sub.add_parser("safety")
    s.add_argument("--run", type=Path, required=True)
    s.add_argument("--egress-before", type=Path, required=True)
    s.add_argument("--egress-after", type=Path, required=True)
    args = ap.parse_args(argv)
    L = _ladder()
    if args.cmd == "addendum-stage5":
        if ADDENDUM_STAGE5.exists():
            raise SystemExit(f"{ADDENDUM_STAGE5.name} exists; addenda are never rewritten")
        _write(ADDENDUM_STAGE5, addendum_stage5())
        print(json.dumps(L.add_pin(PIN_FILE, ADDENDUM_STAGE5, "stage5")))
        return 0
    if args.cmd == "switch":
        rec = switch(args.arm)
        print(json.dumps(rec["status"], sort_keys=True))
        print("CHECK:", rec["check"])
        return 0 if rec["check"] == "OK" else 1
    if args.cmd == "run-command":
        print(run_command(args.name))
        return 0
    if args.cmd == "safety":
        import live as LV
        doc = LV.safety(LV.Lab(ROOT), [args.run], egress_before=args.egress_before, egress_after=args.egress_after)
        _write(EVIDENCE / "mc_v2_stage5" / f"{utc()}-safety-{args.run.name}.json", doc)
        print(json.dumps({"pass": doc["pass"], **{k: v["pass"] for k, v in doc["checks"].items()}}, indent=1))
        return 0 if doc["pass"] else 1
    check_pins()
    if args.cmd == "aa":
        doc = analyse_aa(arm_episodes(args.run1, policy=PLAN["aa_policy"]),
                         arm_episodes(args.run2, policy=PLAN["aa_policy"]))
        _write(EVIDENCE / "mc_v2_aa.json", doc)
        print(json.dumps({k: doc[k] for k in ("pairs", "sigma_aa", "drift_found", "confirmation_arm_order", "valid")}))
        return 0 if doc["valid"] else 1
    if args.cmd == "pilot":
        ev, sealed = analyse_pilot(arm_episodes(args.candidate, policy="agent"),
                                   arm_episodes(args.expert, policy="rule-v2"))
        SEALED.mkdir(parents=True, exist_ok=True)
        sealed_path = SEALED / "pilot_sealed.json"
        if sealed_path.exists():
            raise SystemExit("the pilot was analysed already; the sealed file is never rewritten")
        _write(sealed_path, sealed)
        ev["sealed_file_sha256"] = L.sha256(sealed_path)
        _write(EVIDENCE / "mc_v2_pilot.json", ev)
        print(json.dumps({k: ev[k] for k in ("pairs", "sigma_d", "sigma_ub_90", "valid")}))
        return 0 if ev["valid"] else 1
    pilot = json.loads((EVIDENCE / "mc_v2_pilot.json").read_text())
    if not pilot.get("valid"):
        raise SystemExit("the pilot is not valid; n is not computed")
    sealed_path = SEALED / "pilot_sealed.json"
    if L.sha256(sealed_path) != pilot["sealed_file_sha256"]:
        raise SystemExit("the sealed pilot file differs from the hash recorded in the pilot evidence")
    if ADDENDUM_N.exists():
        raise SystemExit(f"{ADDENDUM_N.name} exists; addenda are never rewritten")
    diffs = json.loads(sealed_path.read_text())["differences"]
    doc = {"version": "cdp-mc-v2-addendum3-n", "pre_registration": "§3 E1, E2; Revision 3 §4.4-§4.5 (5c)",
           "sigma_ub_90": pilot["sigma_ub_90"], "pilot_evidence_sha256": L.sha256(EVIDENCE / "mc_v2_pilot.json"),
           "aa_evidence_sha256": L.sha256(EVIDENCE / "mc_v2_aa.json") if (EVIDENCE / "mc_v2_aa.json").exists() else None,
           "computation": compute_n(pilot["sigma_ub_90"], PLAN, diffs), "plan": PLAN, "written_at": now()}
    _write(ADDENDUM_N, doc)
    print(json.dumps(L.add_pin(PIN_FILE, ADDENDUM_N, "n")))
    print(json.dumps({k: doc["computation"][k] for k in ("n_target", "n_run", "feasible", "outcome")}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
