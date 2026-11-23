#!/usr/bin/env python3
"""Phase 13C fidelity gate tooling (PHASE13C_SPECIFICATION §6, RQ4; D-316): the simulator against the lab, for the
same persona seeds and the same fixed action schedule. The simulator half runs now [SIM]; the live half needs the
runner against the real Cowrie (OT-12, OT-14) and stays pending until then.

    plan    --out PLAN.json [--k 20]       paired seeds (domain cdp-13c-fidelity-v1) and a schedule per item
    sim     --plan PLAN.json --out SIM.json [--stock STOCK.json]   (default: the T0/T1 stock_model.json; the
                                                                     gate uses the step-1 rebuild, D-325)
    live    --run RUN_DIR [RUN_DIR...] --out LIVE.json  (runner runs with --plan, after `persona_runner.py map`)
    compare --sim SIM.json --live LIVE.json --out REPORT.json [--gate 0.95]

Schedule: item j of a family switches to profile ``PROFILES[j % 8]`` after the persona's 2nd line (the spec's
example "switch to profile X at decision 2"; a line index, because the runner applies through the extension at the
same point and decision timing is a loop property, not a fidelity property). Metrics per family (spec §6): exact
agreement of the persona's command sequence, and of the per-step ``cdp.deception.*`` event types (event time in
[step sent, next step sent), ``profile_applied`` excluded). Gate: both at least ``--gate`` (provisional 0.95).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Dict, List

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import personas as P  # noqa: E402

FIDELITY_VERSION = "cdp-13c-fidelity-v1"
SCHEDULE_AT = 2
PROFILES = ("SAFE_BASELINE", "PROFILE_A", "PROFILE_B", "PROFILE_C", "PROFILE_D", "PROFILE_E", "PROFILE_F",
            "PROFILE_G")


def make_plan(k: int = 20, families=P.FAMILIES) -> dict:
    items = [{"family": f, "seed": P.seed_for("fidelity", f, j), "split": "fidelity", "index": j,
              "schedule": [SCHEDULE_AT, PROFILES[j % len(PROFILES)]]} for f in families for j in range(k)]
    return {"version": FIDELITY_VERSION, "label": "plan", "library": P.LIBRARY_VERSION,
            "library_sha256": P.library_sha256(), "k_per_family": k, "schedule_rule": f"line {SCHEDULE_AT}, "
            "profile PROFILES[j % 8]", "items": items}


def record_from_lines(item: dict, lines: List[dict]) -> dict:
    cmds = [ln["text"] for ln in lines if ln.get("kind") in ("cmd", "answer")]
    events = [list(ln.get("deception_events", [])) for ln in lines if ln.get("kind") in ("cmd", "answer")]
    return {"family": item["family"], "seed": item["seed"], "schedule": item.get("schedule"),
            "commands": cmds, "step_events": events}


EV_INPUT = "cowrie.command.input"
EV_APPLIED = "cdp.deception.profile_applied"


def sim_step_events(lines: List[dict], rows: List[dict]) -> List[dict]:
    """The simulator's per-step ``cdp.deception.*`` types with the plan's definition (event time in [step sent, next
    step sent), ``profile_applied`` excluded), where a typed line's send time is its own ``cowrie.command.input`` row:
    the simulator logs that row at the send instant, often in the same microsecond as the event the command causes.
    ``sim.step_events`` compares a float-rounded send time and can file such a tie one step early; the live half has
    no ties (Cowrie logs a command milliseconds after the runner sends it). D-329. Answer lines (no input row) keep
    the simulator's millisecond send time."""
    rows = sorted(rows, key=lambda r: (r["timestamp_us"], r["byte_offset_start"]))
    t0 = rows[0]["timestamp_us"] if rows else 0
    inputs = iter([r["timestamp_us"] for r in rows if r["source_event_type"] == EV_INPUT])
    starts = []
    for ln in lines:
        nxt = next(inputs, None) if ln.get("kind") == "cmd" else None
        starts.append(nxt if nxt is not None else t0 + int(round(ln["t"] * 1_000_000)))
    out = []
    for i, ln in enumerate(lines):
        lo = starts[i]
        hi = starts[i + 1] if i + 1 < len(starts) else float("inf")
        kinds = sorted({r["source_event_type"] for r in rows if r["source_event_type"].startswith("cdp.deception.")
                        and r["source_event_type"] != EV_APPLIED and lo <= r["timestamp_us"] < hi})
        out.append({**ln, "deception_events": kinds})
    return out


def run_sim(plan: dict, stock: Path = None) -> dict:
    import sim as S
    world = S.World.load(stock) if stock else S.World.load()
    out = []
    for it in plan["items"]:
        r = S.run_episode(world, S.EpisodeSpec(it["family"], it["seed"], it["split"]), policy=None, mode="none",
                          schedule=tuple(it["schedule"]) if it.get("schedule") else None, keep_events=True)
        out.append(record_from_lines(it, sim_step_events(r["lines"], r["events"])))
    return {"version": FIDELITY_VERSION, "label": "[SIM]", "half": "sim", "world": world.identity(),
            "step_events": "D-329 (send time = the line's own command input row)",
            "plan_sha256": hashlib.sha256(json.dumps(plan, sort_keys=True).encode()).hexdigest(), "records": out}


def run_live(run_dir: Path) -> dict:
    """Records from a runner run: the commands from the transcripts, the per-step event types from the Cowrie log
    events of the mapped session (event time between consecutive send times). Run ``persona_runner.py map`` first."""
    import persona_runner as R
    run_dir = Path(run_dir)
    log = json.loads((run_dir / "summary.json").read_text())["args"].get("cowrie_log")
    starts = [R.parse_iso(s) for s in (json.loads(x).get("started_at") for x in
                                       (run_dir / "sessions.jsonl").read_text().splitlines()) if s]
    by_session: Dict[str, list] = {}
    for ev in R.read_logs(Path(log), since=min(starts) - 86400 if starts else None):
        by_session.setdefault(ev.get("session"), []).append(ev)
    mapped = {r["index"]: r.get("cowrie_session")
              for r in map(json.loads, (run_dir / "sessions.jsonl").read_text().splitlines())}
    out = []
    for p in sorted((run_dir / "transcripts").glob("*.json")):
        rec = json.loads(p.read_text())
        evs = by_session.get(mapped.get(rec["index"]), [])
        times = [R.parse_iso(ln["sent_at"]) for ln in rec["lines"]]
        lines = []
        for i, ln in enumerate(rec["lines"]):
            lo, hi = times[i], times[i + 1] if i + 1 < len(times) else float("inf")
            kinds = sorted({e["eventid"] for e in evs if str(e.get("eventid", "")).startswith("cdp.deception.")
                            and e["eventid"] != "cdp.deception.profile_applied"
                            and lo <= R.parse_iso(e["timestamp"]) < hi})
            lines.append({**ln, "deception_events": kinds})
        out.append(record_from_lines({"family": rec["family"], "seed": rec["seed"], "schedule": rec["schedule"]},
                                     lines))
    return {"version": FIDELITY_VERSION, "label": "[LAB]", "half": "live", "run": str(run_dir), "records": out}


def compare(sim: dict, live: dict, gate: float = 0.95) -> dict:
    key = lambda r: (r["family"], r["seed"])  # noqa: E731
    lv = {key(r): r for r in live["records"]}
    fam: Dict[str, dict] = {}
    for r in sim["records"]:
        x = lv.get(key(r))
        f = fam.setdefault(r["family"], {"n": 0, "missing": 0, "commands_equal": 0, "events_equal": 0, "both": 0,
                                         "first_divergence": []})
        if x is None:
            f["missing"] += 1
            continue
        f["n"] += 1
        ce = r["commands"] == x["commands"]
        ee = ce and r["step_events"] == x["step_events"]
        f["commands_equal"] += ce
        f["events_equal"] += ee
        f["both"] += ce and ee
        if not (ce and ee) and len(f["first_divergence"]) < 5:
            i = next((i for i, (a, b) in enumerate(zip(r["commands"], x["commands"])) if a != b),
                     min(len(r["commands"]), len(x["commands"])))
            f["first_divergence"].append({"seed": r["seed"], "step": i, "sim": r["commands"][i:i + 1],
                                          "live": x["commands"][i:i + 1]})
    for f in fam.values():
        n = max(1, f["n"])
        f["command_agreement"] = f["commands_equal"] / n
        f["event_agreement"] = f["events_equal"] / n
        f["pass"] = f["missing"] == 0 and f["command_agreement"] >= gate and f["event_agreement"] >= gate
    return {"version": FIDELITY_VERSION, "label": "[SIM] vs [LAB]", "gate": gate, "families": fam,
            "excluded_families": sorted(k for k, v in fam.items() if not v["pass"])}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("plan")
    a.add_argument("--out", required=True, type=Path)
    a.add_argument("--k", type=int, default=20)
    b = sub.add_parser("sim")
    b.add_argument("--plan", required=True, type=Path)
    b.add_argument("--out", required=True, type=Path)
    b.add_argument("--stock", type=Path, default=None)
    c = sub.add_parser("live")
    c.add_argument("--run", required=True, nargs="+", type=Path)
    c.add_argument("--out", required=True, type=Path)
    d = sub.add_parser("compare")
    d.add_argument("--sim", required=True, type=Path)
    d.add_argument("--live", required=True, type=Path)
    d.add_argument("--out", required=True, type=Path)
    d.add_argument("--gate", type=float, default=0.95)
    args = ap.parse_args(argv)
    if args.cmd == "plan":
        doc = make_plan(args.k)
    elif args.cmd == "sim":
        doc = run_sim(json.loads(args.plan.read_text()), args.stock)
    elif args.cmd == "live":
        parts = [run_live(r) for r in args.run]
        doc = {**parts[0], "run": [str(r) for r in args.run], "records": [x for d in parts for x in d["records"]]}
    else:
        doc = compare(json.loads(args.sim.read_text()), json.loads(args.live.read_text()), args.gate)
    args.out.write_text(json.dumps(doc, indent=1, sort_keys=True) + "\n")
    print(json.dumps({k: v for k, v in doc.items() if k not in ("items", "records")}, indent=1)[:3000])
    return 0


if __name__ == "__main__":
    sys.exit(main())
