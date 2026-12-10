#!/usr/bin/env python3
"""MC agent v2, Stage 7 tooling: the live confirmation, run once (Revision 3 §4.3, §4.5, §11 stage 7, §12;
pre-registration §2, §3 E1, E8, §5; addendum 3; D-349). [IMPL]; every number from a live run is [LAB].

    addendum-stage7          pin this tool and the confirmation plan (addendum role "stage7") before any
                             confirmation seed is touched
    run-command <arm>        print the persona-runner command of one arm (agent | rule-v2 | random | static-a):
                             held-out positions 6000.. for addendum 3's n_run sessions; Claude runs it on the VM
                             after the owner's go-ahead for that arm
    confirm --agent D --rule-v2 D --random D --static-a D
                             the frozen analysis, ONCE: writes its marker first, then the three gated tests, the
                             overall outcome (ACCEPT / REJECT / INCONCLUSIVE), the reported superiority over rule-v2,
                             per-family tables, action diagnostics and provenance
    unseal                   only after `confirm`: opens the pilot's sealed file (hash-checked) and records the
                             pilot's mean difference and arm means next to the confirmation

Arms run one after the other in the pinned order (the A/A found no drift, D-348); the switch is
``stage5.py switch <arm>`` and each arm has its own pre-flight and egress captures. ``confirm`` refuses unless the
Stage 0 pins and addenda "stage5", "n" and "stage7" are intact and the runs are the pinned arms on the pinned table.
Returns are the 13C replay returns (D-326). Decision rules (Revision 3 §4.3, strict boundaries E8), with LB and UB
the ends of the two-sided 90 % paired bootstrap interval (10,000 resamples):

* non-inferiority vs rule-v2: PASS if LB > -0.3; FAIL if UB < -0.3; else INCONCLUSIVE
* superiority vs Random and vs Static-A: PASS if LB > 0; FAIL if UB < 0; else INCONCLUSIVE
* ACCEPT if all three PASS; REJECT if any FAILs; otherwise INCONCLUSIVE
* superiority vs rule-v2 is reported, never gated: SUPERIOR / INFERIOR / NOT DISTINGUISHABLE
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Mapping

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
for _p in (str(ROOT), str(HERE), str(ROOT / "scripts" / "phase13c"), str(ROOT / "scripts" / "phase13v2")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import stage5 as S5  # noqa: E402

STAGE7_VERSION = "cdp-mc-v2-stage7-v1"
EVIDENCE = S5.EVIDENCE
PIN_FILE = S5.PIN_FILE
ADDENDUM_STAGE7 = EVIDENCE / "mc_v2_addendum_stage7.json"
RESULT = EVIDENCE / "mc_v2_live_confirmation.json"
UNSEALED = EVIDENCE / "mc_v2_pilot_unsealed.json"
MARKER = EVIDENCE / ".mc_v2_live_confirmation_done"
ORDER = ("agent", "rule-v2", "random", "static-a")
PLAN = {
    "arms_in_order": list(ORDER), "arm_order_rule": "sequential (A/A: no drift, D-348)",
    "set_from": "addendum 3 confirmation_positions", "delta_live": S5.PLAN["delta_live"],
    "interval": "two-sided 90 % paired bootstrap, 10,000 resamples; its lower end is the one-sided 95 % bound",
    "pairing": "per comparison, persona instances present, aligned and of the right arm in both arms (E1)",
    "gated": ["non_inferiority_vs_rule_v2", "superiority_vs_random", "superiority_vs_static_a"],
    "reported": ["superiority_vs_rule_v2", "per_family", "action_use"],
    "warm_start_sha256": S5.WARM_START_SHA256, "concurrency": S5.PLAN["concurrency"],
}
CODE = ["scripts/adaptive_v2/stage7.py", "scripts/adaptive_v2/stage5.py", "scripts/phase13c/live.py",
        "scripts/phase13c/persona_runner.py", "scripts/phase13c/analysis.py", "ai_core/adaptive/tracker.py",
        "ai_core/adaptive/reward.py"]


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def label(lo: float, hi: float, delta: float = 0.0, gated: bool = True) -> str:
    if gated:
        return "PASS" if lo > -delta else "FAIL" if hi < -delta else "INCONCLUSIVE"
    return "SUPERIOR" if lo > 0 else "INFERIOR" if hi < 0 else "NOT DISTINGUISHABLE"


def compare(cand_eps, comp_eps, seed: str) -> dict:
    import analysis as A
    pairs = S5.pair(cand_eps, comp_eps)
    x = [a for _k, a, _b in pairs]
    y = [b for _k, _a, b in pairs]
    if not pairs:
        return {"n": 0}
    c90 = A.paired_bootstrap(x, y, seed=seed, level=0.90)
    c95 = A.paired_bootstrap(x, y, seed=seed)
    return {"n": len(pairs), "mean_diff": c90["mean_diff"], "ci90": c90["ci"], "ci95": c95["ci"],
            "one_sided_lower_95": c90["ci"][0], "share_positive": c90["share_positive"]}


def overall(labels: Mapping[str, str]) -> str:
    vals = [labels[k] for k in PLAN["gated"]]
    return "ACCEPT" if all(v == "PASS" for v in vals) else "REJECT" if "FAIL" in vals else "INCONCLUSIVE"


def valid_episodes(arm: Mapping) -> list:
    """E1 technical exclusions, decided without looking at returns: sessions that ran as another arm are dropped (the
    pairing then drops misaligned replays and items missing from either arm)."""
    wrong = {w["session"] for w in arm["wrong_arm"]}
    return [e for e in arm["episodes"] if e.get("session") not in wrong]


def analyse(arms: Mapping[str, Mapping], delta: float = S5.PLAN["delta_live"]) -> dict:
    import analysis as A
    import personas as P
    eps = {name: valid_episodes(a) for name, a in arms.items()}
    cand = eps["agent"]
    vs = {name: compare(cand, eps[name], f"cdp-mc-v2-confirm|{name}")
          for name in ("rule-v2", "random", "static-a")}
    ok = all(vs[n].get("n", 0) > 1 for n in vs)
    labels = {}
    if ok:
        labels = {"non_inferiority_vs_rule_v2": label(*vs["rule-v2"]["ci90"], delta=delta),
                  "superiority_vs_random": label(*vs["random"]["ci90"]),
                  "superiority_vs_static_a": label(*vs["static-a"]["ci90"]),
                  "superiority_vs_rule_v2": label(*vs["rule-v2"]["ci90"], gated=False)}
    fams = list(P.FAMILIES)
    per_family = {name: A.compare(*[[e for e in x if e["aligned"]] for x in (cand, eps[name])],
                                  seed=f"cdp-mc-v2-confirm-fam|{name}", families=fams)
                  for name in vs} if ok else {}
    means = {name: A.describe([e["return"] for e in x if e["aligned"]]) for name, x in eps.items()}
    return {"stage": "7 confirmation", "evidence_label": "[LAB]", "delta_live": delta,
            "arms": {n: S5._arm_summary(a) for n, a in arms.items()},
            "wrong_arm_sessions": {n: len(a["wrong_arm"]) for n, a in arms.items()},
            "means": means, "candidate_vs": vs, "labels": labels,
            "outcome": overall(labels) if ok else "INCONCLUSIVE (not enough valid pairs)",
            "per_family_vs": per_family,
            "decision_rules": __doc__.split("Decision rules", 1)[1].strip()}


def action_use(arm_dir: Path) -> dict:
    """Share of each selected action over the candidate arm's decisions (Revision 3 §12 item 6)."""
    import live as LV
    lab = LV.Lab(ROOT)
    run = LV.load_run(Path(arm_dir))
    acts = Counter()
    forced = total = 0
    for rec in run["records"]:
        sid = rec.get("cowrie_session")
        for d in lab.decisions(sid) if sid else []:
            total += 1
            acts[d["selected_action"]] += 1
            forced += json.loads(d["permitted_json"]) == [0]
    return {"decisions": total, "selected_action_share": {str(a): n / total for a, n in sorted(acts.items())}
            if total else {}, "forced_noop_share": forced / total if total else None}


def check_pins() -> dict:
    S5.check_pins()
    L = S5._ladder()
    out = {}
    for role in ("n", "stage7"):
        try:
            out[role] = L.pinned(PIN_FILE, role)
        except L.LadderError as e:
            raise SystemExit(str(e)) from None
    bad = sorted(f for f, h in out["stage7"]["code_sha256"].items() if L.sha256(ROOT / f) != h)
    if bad:
        raise SystemExit(f"code changed since the stage-7 addendum: {bad}")
    return out


def addendum_stage7() -> dict:
    L = S5._ladder()
    n = L.pinned(PIN_FILE, "n")
    pos = n["computation"]["confirmation_positions"]
    if not n["computation"]["feasible"] or not pos:
        raise SystemExit("addendum 3 says the confirmation is not feasible; nothing to pin")
    return {"version": "cdp-mc-v2-addendum-stage7", "pre_registration_section": "6 (stage 7)", "tool": STAGE7_VERSION,
            "plan": {**PLAN, "set": pos, "n_target": n["computation"]["n_target"]},
            "code_sha256": {f: L.sha256(ROOT / f) for f in CODE}, "written_at": now()}


def run_command(arm: str, positions) -> str:
    split, start, n = positions
    return (f".venv/bin/python scripts/phase13c/persona_runner.py run --set {split} --start {start} --sessions {n} "
            f"--concurrency {PLAN['concurrency']} --lag-db data/app/db/platform.sqlite3 "
            f"--out reports/adaptive_v2/confirm-{arm}-$(date -u +%Y%m%dT%H%M%SZ)")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("addendum-stage7")
    sub.add_parser("run-command").add_argument("arm", choices=ORDER)
    c = sub.add_parser("confirm")
    for arm in ORDER:
        c.add_argument(f"--{arm}", type=Path, required=True)
    sub.add_parser("unseal")
    args = ap.parse_args(argv)
    L = S5._ladder()
    if args.cmd == "addendum-stage7":
        if ADDENDUM_STAGE7.exists():
            raise SystemExit(f"{ADDENDUM_STAGE7.name} exists; addenda are never rewritten")
        S5._write(ADDENDUM_STAGE7, addendum_stage7())
        print(json.dumps(L.add_pin(PIN_FILE, ADDENDUM_STAGE7, "stage7")))
        return 0
    pins = check_pins()
    pos = pins["stage7"]["plan"]["set"]
    if args.cmd == "run-command":
        print(run_command(args.arm, pos))
        return 0
    if args.cmd == "confirm":
        if MARKER.exists():
            raise SystemExit("the live confirmation was analysed once; it is not repeated (Revision 3 §4.3)")
        MARKER.write_text(json.dumps({"at": now()}) + "\n")
        dirs = {"agent": args.agent, "rule-v2": args.rule_v2, "random": args.random, "static-a": args.static_a}
        arms = {name: S5.arm_episodes(d, policy=name) for name, d in dirs.items()}
        doc = analyse(arms)
        doc["action_use_candidate"] = action_use(dirs["agent"])
        doc["provenance"] = {"positions": pos, "addendum_n_sha256": L.sha256(EVIDENCE / "mc_v2_addendum3_n.json"),
                             "addendum_stage7_sha256": L.sha256(ADDENDUM_STAGE7), "runs": {k: str(v) for k, v in dirs.items()},
                             "pre_registration_pin": L.sha256(PIN_FILE)}
        S5._write(RESULT, doc)
        print(json.dumps({"outcome": doc["outcome"], "labels": doc["labels"],
                          "pairs": {k: v.get("n") for k, v in doc["candidate_vs"].items()}}))
        return 0
    if not RESULT.exists():
        raise SystemExit("unseal comes after the confirmatory analysis (Revision 3 §4.2.1)")
    pilot = json.loads((EVIDENCE / "mc_v2_pilot.json").read_text())
    sealed_path = S5.SEALED / "pilot_sealed.json"
    if L.sha256(sealed_path) != pilot["sealed_file_sha256"]:
        raise SystemExit("the sealed pilot file differs from the hash recorded in the pilot evidence")
    sealed = json.loads(sealed_path.read_text())
    doc = {"stage": "5b pilot, unsealed after the confirmation", "opened_at": now(),
           "confirmation_sha256": L.sha256(RESULT), "sealed_file_sha256": pilot["sealed_file_sha256"],
           **{k: sealed[k] for k in ("pairs", "mean_difference_candidate_minus_rule_v2", "candidate_mean",
                                     "rule_v2_mean")}}
    S5._write(UNSEALED, doc)
    print(json.dumps({k: doc[k] for k in ("pairs", "mean_difference_candidate_minus_rule_v2")}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
