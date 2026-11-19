"""Phase 13A V5 (spec §7.5, as clarified at G2 for finding F-01): replay of the Phase 13 lab sessions through the
E1 mechanical layer.

Inputs, read-only. The owner-run lab sessions S1 and S2 come from ``reports/phase13/cowrie_lab_sessions.json``,
which supplies:
- the controller audit (the profile timeline: applied results with ``active_profile`` and ``completed_at``);
- the lab's per-command verdicts (``items``, matched to ``raw.bypass`` by ID and exact command).

The ``cowrie.command.input`` and ``cowrie.command.failed`` events come from the raw Cowrie log
(``data/cowrie/var/log/cowrie/``). Each input event is classified under the profile in effect at its timestamp.

**Evidence channels.** They are kept apart and never merged into one "observed" count.

* **Cowrie event channel.** A ``cowrie.command.failed`` event logged on an input event. This is the only evidence
  Cowrie itself records. Cowrie logs it when its own shell resolves a suppressed name: mechanical route ``shell``,
  ``mechanical.failed_event_expected``. The check is two-way: the set of inputs with a failed event must equal the
  set of inputs with a predicted ``shell``-route suppression.
* **Nested inputs.** For ``sh -c``/``bash -c`` lines, and for each line of an executed script file, Cowrie logs
  the inner command as its own ``cowrie.command.input`` event, which follows the rule above. Such a nested event is
  attributed to its outer line, not counted as a lab-issued command.
* **Lab terminal-verdict channel.** The Phase 13 lab's own pass verdict "suppressed in S1": the egress program's
  stock output signature is absent in S1's terminal output and present in S2's. It is **not a Cowrie event**. Every
  predicted suppression without its own failed event must carry this verdict:
  - ``sh -c`` outer lines additionally have Cowrie evidence through their nested input's failed event, which is
    already counted in the event channel;
  - ``sudo``/``busybox`` lines (route ``wrapper``) have no Cowrie event at all.

Script-file invocation lines (lab B10) are excluded and counted, because the mechanical layer does not model script
contents. The script lines Cowrie logs as nested inputs are classified normally.

Only counts, command names and route names leave this script. This validates the mechanical layer only, never any
attacker reaction (V7).

    python3 scripts/phase13a/lab_replay_v5.py
"""
from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from ai_core.rl_training import mechanical as M  # noqa: E402

LAB = ROOT / "reports/phase13/cowrie_lab_sessions.json"
LOG_DIR = ROOT / "data/cowrie/var/log/cowrie"
SCRIPT_FILE_ITEMS = ("B10",)          # script-file invocations: contents not modelled (documented limitation)
FORMAT = "cdp-13a-v5-replay-v2"


def lab_verdicts(lab: dict) -> dict:
    """{command: True|False} from the lab's own items, matched to ``raw.bypass`` by item ID and exact command
    (the item's check text starts with the quoted command). Only "suppressed in S1" verdicts count."""
    out = {}
    for b in lab["raw"]["bypass"]:
        prefix = f"'{b['command']}':"
        hits = [i for i in lab["items"] if i["id"] == b["id"] and i["check"].startswith(prefix)]
        if len(hits) == 1:
            out[b["command"]] = bool(hits[0]["pass"]) and "suppressed in S1" in hits[0]["check"]
    return out


def _events(log_dir: Path, sessions) -> dict:
    events = {s: [] for s in sessions}
    for f in sorted(log_dir.glob("cowrie.json*")):
        for line in f.open(errors="replace"):
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if e.get("session") in events and e.get("eventid") in ("cowrie.command.input", "cowrie.command.failed"):
                events[e["session"]].append(e)
    for evs in events.values():
        evs.sort(key=lambda e: e["timestamp"])
    return events


def _name(command: str) -> str:
    segs = M.segments(command)
    return M.command_name(segs[0]) if segs else ""


def replay(lab_path: Path = LAB, log_dir: Path = LOG_DIR) -> dict:  # noqa: C901 - one pass, explicit channels
    lab = json.loads(Path(lab_path).read_text())
    sessions = {v: k for k, v in lab["raw"]["sessions"].items()}
    verdict = lab_verdicts(lab)
    script_files = {b["command"] for b in lab["raw"]["bypass"] if b["id"] in SCRIPT_FILE_ITEMS}
    timeline = {}
    for rec in lab["raw"]["controller_audit"]:
        r = rec.get("result") or {}
        if rec.get("record") == "action_result" and r.get("status") == "applied" and r.get("active_profile"):
            timeline.setdefault(r["session_id"], []).append((r["completed_at"], r["active_profile"]))
    out = {}
    for sid, evs in _events(Path(log_dir), sessions).items():
        label = sessions[sid]
        tl = sorted(timeline.get(sid, []))
        inputs = []                                             # [command, profile, has_failed_event]
        unpaired = 0
        for e in evs:
            if e["eventid"] == "cowrie.command.input":
                profile = "PROFILE_A"
                for ts, p in tl:
                    if ts <= e["timestamp"]:
                        profile = p
                inputs.append([e["input"], profile, False])
            elif inputs and not inputs[-1][2]:
                inputs[-1][2] = True                            # a failed event belongs to the input it follows
            else:
                unpaired += 1
        c, mismatches, by_profile = Counter(), Counter(), Counter()
        nested_of = {}                                          # index of nested input -> index of its outer line
        for k, (cmd, profile, failed) in enumerate(inputs):
            if k in nested_of:
                continue
            nxt = inputs[k + 1][0].strip() if k + 1 < len(inputs) else None
            if nxt is not None and (nxt in M.shell_c_arguments(cmd) or cmd in script_files):
                nested_of[k + 1] = k
        for k, (cmd, profile, failed) in enumerate(inputs):
            nested = k in nested_of
            c["input_events"] += 1
            c["nested_input_events" if nested else "lab_issued_inputs"] += 1
            by_profile[profile] += 1
            c["cowrie_failed_events"] += failed
            if cmd in script_files:
                c["script_file_inputs_excluded"] += 1
                if failed:
                    mismatches[f"{_name(cmd)}|script-file line has its own failed event"] += 1
                continue
            predicted = M.response_class(cmd, profile) == M.EGRESS_NOT_FOUND
            expect_event = M.failed_event_expected(cmd, profile)
            c["predicted_suppressions"] += predicted
            # Cowrie event channel, two-way
            if failed != expect_event:
                mismatches[f"{_name(cmd)}|{profile}|failed_event={failed}|expected={expect_event}"] += 1
            c["event_channel_agree"] += failed == expect_event
            if not predicted:
                if verdict.get(cmd) and profile == "SAFE_BASELINE" and label == "S1":
                    mismatches[f"{_name(cmd)}|{profile}|lab verdict suppressed but not predicted"] += 1
                continue
            if failed:
                c["suppressed_with_own_failed_event"] += 1
                c["of_which_nested"] += nested
                continue
            # predicted suppression without its own Cowrie event: needs the lab's terminal-output verdict
            has_verdict = label == "S1" and profile == "SAFE_BASELINE" and verdict.get(cmd) is True
            route_set = {r for seg, r in M.routes(cmd) if M.segment_class(M.command_name(seg), profile)
                         == M.EGRESS_NOT_FOUND}
            nested_failed = (k + 1) in nested_of and inputs[k + 1][2]
            if not has_verdict:
                mismatches[f"{_name(cmd)}|{profile}|predicted suppression with neither failed event nor verdict"] += 1
                continue
            c["suppressed_lab_verdict_without_own_event"] += 1
            if M.SHELL_C in route_set and nested_failed:
                c["of_which_shell_c_nested_event"] += 1         # Cowrie evidence through the nested input
            elif route_set == {M.WRAPPER}:
                c["of_which_wrapper_verdict_only"] += 1         # no Cowrie event at all
            else:
                mismatches[f"{_name(cmd)}|{profile}|no own event, route {sorted(route_set)}, nested={nested_failed}"] += 1
        if unpaired:
            mismatches["failed event without a preceding input"] += unpaired
        combined = c["suppressed_with_own_failed_event"] + c["suppressed_lab_verdict_without_own_event"]
        out[label] = {
            "session": sid, "input_events": c["input_events"], "lab_issued_inputs": c["lab_issued_inputs"],
            "nested_input_events": c["nested_input_events"],
            "script_file_inputs_excluded": c["script_file_inputs_excluded"],
            "inputs_by_profile": dict(by_profile), "profile_timeline": [p for _, p in tl],
            "predicted_suppressions": c["predicted_suppressions"],
            "cowrie_event_channel": {
                "cowrie_failed_events": c["cowrie_failed_events"],
                "on_lab_issued_inputs": c["suppressed_with_own_failed_event"] - c["of_which_nested"],
                "on_nested_inputs": c["of_which_nested"],
                "inputs_agreeing_with_shell_route_prediction": c["event_channel_agree"]},
            "lab_terminal_verdict_channel": {
                "predicted_suppressions_without_own_cowrie_event": c["suppressed_lab_verdict_without_own_event"],
                "of_which_shell_c_with_nested_cowrie_event": c["of_which_shell_c_nested_event"],
                "of_which_wrapper_no_cowrie_event": c["of_which_wrapper_verdict_only"],
                "note": "lab verdicts are terminal-output comparisons (S1 vs S2), not Cowrie events"},
            "combined_predicted_suppressions_evidenced": combined,
            "mismatches": dict(mismatches),
            "equal": not mismatches and combined == c["predicted_suppressions"]}
    return {"format": FORMAT, "lab_run_at": lab.get("run_at"), "sessions": out, "mechanical": M.MECHANICAL_ID,
            "v5_holds": bool(out) and all(v["equal"] for v in out.values()),
            "interpretation": "two channels reported separately: Cowrie cowrie.command.failed events (two-way, "
                              "shell-route suppressions) and the lab's terminal-output verdicts for predicted "
                              "suppressions without their own Cowrie event; wrapper verdicts are never Cowrie events",
            "note": "mechanical layer only; no attacker reaction is validated (V7)"}


if __name__ == "__main__":
    print(json.dumps(replay(), indent=2))
