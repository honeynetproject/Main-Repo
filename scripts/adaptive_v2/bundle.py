#!/usr/bin/env python3
"""MC agent v2, Stage 3: bundle the confirmed candidate and validate it (Revision 3 §8.1 step 3, §8.3; D-341).

    export     refuses unless the confirmation passed its gate for the pinned candidate and the candidate table still
               has its pinned SHA-256; writes artifacts/rl/cdp-adaptive-bundle-v2-<UTC date>-<table sha12>/ with a
               provenance manifest (code hashes of the Stage 2 run, persona set and positions, all K table hashes,
               selection and confirmation record). v1 bundles are not touched.
    validate   the checks of Revision 3 §8.3, written to docs/phases/evidence/mc_v2_bundle_validation.json:
               validate-bundle under v2; refused by the v1 code and the reverse; finite values and states 0..539;
               every Q value within the range of observed returns-to-go (and 0, the initial value); visit counts;
               determinism (the candidate seed is retrained with the same code path and must give a byte-identical
               table); the warm-start visit cap's step size; the file SHA-256 to pin for act-frozen.

The reproduction reads only the candidate's train-split positions and the T1 curve set (val 0-279), never a
sealed set. [IMPL]; numbers are [SIM].
"""
from __future__ import annotations

import argparse
import json
import math
import statistics
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
for _p in (str(ROOT), str(HERE), str(ROOT / "scripts" / "phase13c")):
    if _p not in sys.path:
        sys.path.insert(0, _p)
import ladder as L  # noqa: E402
import personas as P  # noqa: E402
import sim as S  # noqa: E402
import sim_mc  # noqa: E402
from ai_core.adaptive import bundle_mc, store, store_mc  # noqa: E402
from ai_core.adaptive import reward as R  # noqa: E402
from ai_core.adaptive.agent_mc import AdaptiveAgentMC  # noqa: E402
from ai_core.adaptive.state import N_STATES  # noqa: E402

BUNDLE_TOOL_VERSION = "cdp-mc-v2-bundle-tool-v1"
VALIDATION = L.EVIDENCE / "mc_v2_bundle_validation.json"
WARM_START_CAP = 20                                  # D-321, carried over (Revision 3 §8.3)


def git_head() -> str:
    try:
        return subprocess.run(["git", "-C", str(ROOT), "rev-parse", "HEAD"], capture_output=True, text=True,
                              check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def _evidence(name: str) -> dict:
    return json.loads((L.EVIDENCE / name).read_text())


def candidate_record(pin_file: Path = L.PIN_FILE) -> tuple:
    """(train seed record, provenance) for the pinned, confirmed candidate; refuses anything inconsistent."""
    add1 = L.pinned(pin_file, "addendum1")
    add2 = L.pinned(pin_file, "candidate")
    train, sel, conf = _evidence("mc_v2_train.json"), _evidence("mc_v2_selection.json"), _evidence("mc_v2_confirmation.json")
    seed = add2["candidate_seed"]
    if not conf.get("gate_pass") or conf["candidate_seed"] != seed or sel["candidate_seed"] != seed:
        raise L.LadderError("no confirmed candidate: the gate did not pass or the records disagree")
    s = next(x for x in train["seeds"] if x["seed"] == seed)
    if s["qtable_sha256"] != add2["qtable_sha256"] or L.sha256(Path(s["qtable"])) != add2["qtable_sha256"]:
        raise L.LadderError("the candidate table differs from the pinned one")
    pins = {a["role"]: a["sha256"] for a in L._pin_doc(pin_file)["addenda"]}
    prov = {
        "commit": {"git_head": git_head(), "stage2_code_sha256": add1["code_sha256"],
                   "bundle_code_sha256": {f: L.sha256(ROOT / f) for f in ("ai_core/adaptive/bundle_mc.py",
                                                                           "scripts/adaptive_v2/bundle.py")}},
        "persona_set": {"library": P.LIBRARY_VERSION, "sha256": P.library_sha256(), "split": "train",
                        "positions": s["train_positions"], "episodes": train["plan"]["episodes"]},
        "seeds": {"agent_seed": seed, "persona_domain": "cdp-13c-train-v1", "sim": S.SIM_VERSION,
                  "reward_config_sha256": train["reward_config_sha256"],
                  "all_k_tables_sha256": {str(x["seed"]): x["qtable_sha256"] for x in train["seeds"]}},
        "episodes": train["plan"]["episodes"],
        "candidate": {"decisions": "D-330 to D-340", "addendum1_sha256": pins["addendum1"],
                      "addendum2_sha256": pins["candidate"],
                      "selection_evidence_sha256": L.sha256(L.EVIDENCE / "mc_v2_selection.json"),
                      "confirmation_evidence_sha256": L.sha256(L.EVIDENCE / "mc_v2_confirmation.json"),
                      "simulator_gate": "PASS" if conf["gate_pass"] else "FAIL",
                      "minus_rule_v2": {k: {"mean": v["candidate_vs"]["rule-v2"]["mean_diff"],
                                            "one_sided_lower_95": v["candidate_vs"]["rule-v2"]["one_sided_lower"]}
                                        for k, v in conf["sets"].items()},
                      "label": "[SIM]"}}
    return s, prov


def export(out_root: Path = ROOT / "artifacts" / "rl") -> tuple:
    s, prov = candidate_record()
    name = f"cdp-adaptive-bundle-v2-{datetime.now(timezone.utc):%Y%m%d}-{s['qtable_sha256'][:12]}"
    return out_root / name, bundle_mc.export_bundle(Path(s["qtable"]), out_root / name, prov)


def reproduce(seed: int, plan: dict, world, reward_config=R.DEFAULT_CONFIG) -> tuple:
    """Retrain ``seed`` exactly as ``ladder.train_seed`` does (curve evaluations included: greedy ties draw from the
    agent's generator), collecting the range of the applied returns-to-go. Returns (agent, min target, max target)."""
    agent = AdaptiveAgentMC(L.agent_config(seed, plan))
    E, every = plan["episodes"], plan["eval_every"]
    start = plan["train_start"] + seed * plan["train_stride"]
    lo, hi = math.inf, -math.inf
    for e, (fam, pseed, _j) in enumerate(P.instances("train", E, start)):
        r = sim_mc.run_episode(world, S.EpisodeSpec(fam, pseed, "train"), policy=agent, reward_config=reward_config)
        ep = r["episode"]
        if ep and ep["status"] == "applied":
            for u in ep["updates"]:
                lo, hi = min(lo, u["target"]), max(hi, u["target"])
        if (e + 1) % every == 0:
            L.run_set(world, *plan["curve_set"], agent, reward_config)
    return agent, lo, hi


def _refuses(fn, *args) -> bool:
    try:
        fn(*args)
    except store.StoreError:
        return True
    return False


def validate(bundle_dir: Path, *, plan: dict = L.PLAN, world=None, v1_bundle: Path = L.V1_SIM_BUNDLE,
             repro_dir: Path = L.REPORTS / "bundle_repro") -> dict:
    agent, m = bundle_mc.validate_bundle(bundle_dir)
    seed = m["provenance"]["seeds"]["agent_seed"]
    world = world or S.World.load()
    repro, lo, hi = reproduce(seed, plan, world)
    repro_path = Path(repro_dir) / f"seed{seed}" / "qtable.json"
    store_mc.save(repro, repro_path)
    table_sha = L.sha256(Path(bundle_dir) / bundle_mc.TABLE_FILE)
    qs = [v for row in agent.q.values() for v in row]
    lo0, hi0 = min(0.0, lo), max(0.0, hi)
    visits_state = sorted(sum(n) for n in agent.n.values())
    cells = [c for n in agent.n.values() for c in n if c > 0]
    checks = {
        "validate_bundle_v2": True,
        "refused_by_v1_bundle_validator": _refuses(store.validate_bundle, bundle_dir),
        "v1_bundle_refused_by_v2_validator": _refuses(bundle_mc.validate_bundle, v1_bundle),
        "finite_values": all(math.isfinite(v) for v in qs),
        "states_within_0_539": all(0 <= s < N_STATES for s in agent.q),
        "values_within_observed_return_range": lo0 <= min(qs) and max(qs) <= hi0,
        "deterministic_reproduction": L.sha256(repro_path) == table_sha,
    }
    return {"version": BUNDLE_TOOL_VERSION, "evidence_label": "[SIM]", "bundle": str(Path(bundle_dir).relative_to(ROOT))
            if Path(bundle_dir).resolve().is_relative_to(ROOT) else str(bundle_dir),
            "manifest_sha256": L.sha256(Path(bundle_dir) / bundle_mc.MANIFEST_FILE), "qtable_sha256": table_sha,
            "act_frozen_pin": {"ADAPTIVE_QTABLE_SHA256": table_sha}, "checks": checks, "ok": all(checks.values()),
            "value_range": {"q_min": min(qs), "q_max": max(qs), "observed_target_min": lo, "observed_target_max": hi},
            "visits": {"states": len(agent.q), "cells_visited": len(cells), "per_state_total_min": visits_state[0],
                       "per_state_total_median": statistics.median(visits_state),
                       "per_state_total_max": visits_state[-1],
                       "cells_with_at_least_cap": sum(1 for c in cells if c >= WARM_START_CAP)},
            "warm_start_cap": {"cap": WARM_START_CAP, "alpha_at_cap_v2": 1 / (1 + WARM_START_CAP) ** plan["alpha_power"],
                               "alpha_at_cap_v1": 1 / (1 + WARM_START_CAP) ** 0.8,
                               "note": "with the cap, the first live update of a capped cell moves Q by about 6.5 % of "
                                       "the gap to the realised return (v1: about 8.8 %)"},
            "reproduction": {"seed": seed, "table": str(repro_path), "table_sha256": L.sha256(repro_path)},
            "validated_at": datetime.now(timezone.utc).isoformat()}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("export")
    sub.add_parser("validate").add_argument("bundle", type=Path)
    args = ap.parse_args(argv)
    if args.cmd == "export":
        out, manifest = export()
        print(json.dumps({"bundle": str(out.relative_to(ROOT)), "qtable_sha256": manifest["sha256sums"]["qtable.json"]}))
        return 0
    doc = validate(args.bundle.resolve())
    VALIDATION.write_text(json.dumps(doc, indent=1, sort_keys=True) + "\n")
    print(json.dumps({"ok": doc["ok"], "checks": doc["checks"]}))
    return 0 if doc["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
