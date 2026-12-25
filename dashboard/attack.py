"""MITRE ATT&CK grouping for the Techniques screen, the overview card and the session panel (D-434). Standard library only.

The read API's ``/api/v1/detections`` lists, per session, the technique IDs and the rule IDs that matched, but not the
tactic or severity of each rule (those are in the per-session detail only). ``RULES`` is that part of
``ai_core/detection/catalogue_v1.json`` (``cdp-detect-v1``, D-425, D-429): rule -> (technique, tactic, severity).
``tests/unit/test_dashboard_attack.py`` fails when the two differ, so a catalogue change must update this table.
The dashboard reads the catalogue's facts only; it never runs a rule.
"""
from __future__ import annotations

from collections import defaultdict
from typing import Optional

RULES = {
    "DET-DIS-001": ("T1082", "Discovery", "low"),
    "DET-DIS-002": ("T1033", "Discovery", "low"),
    "DET-DIS-003": ("T1087.001", "Discovery", "low"),
    "DET-DIS-004": ("T1057", "Discovery", "low"),
    "DET-DIS-005": ("T1016", "Discovery", "low"),
    "DET-DIS-006": ("T1083", "Discovery", "low"),
    "DET-DIS-007": ("T1518", "Discovery", "low"),
    "DET-DIS-008": ("T1046", "Discovery", "high"),
    "DET-DIS-009": ("T1053.003", "Discovery", "low"),
    "DET-DIS-010": ("T1018", "Discovery", "low"),
    "DET-EXE-001": ("T1105", "Command and Control", "medium"),
    "DET-EXE-002": ("T1059.004", "Execution", "high"),
    "DET-EXE-003": ("T1059.004", "Execution", "high"),
    "DET-EXE-004": ("T1222.002", "Defense Evasion", "medium"),
    "DET-EXE-005": ("T1059.006", "Execution", "medium"),
    "DET-EXE-006": ("T1059.004", "Execution", "medium"),
    "DET-EXE-007": ("T1027", "Defense Evasion", "high"),
    "DET-PER-001": ("T1053.003", "Persistence", "high"),
    "DET-PER-002": ("T1098.004", "Persistence", "high"),
    "DET-PER-003": ("T1136.001", "Persistence", "high"),
    "DET-PER-004": ("T1098", "Persistence", "high"),
    "DET-PER-005": ("T1543.002", "Persistence", "high"),
    "DET-PER-006": ("T1546.004", "Persistence", "high"),
    "DET-PER-007": ("T1574.006", "Persistence", "high"),
    "DET-DEF-001": ("T1070.003", "Defense Evasion", "high"),
    "DET-DEF-002": ("T1070.002", "Defense Evasion", "high"),
    "DET-DEF-003": ("T1222.002", "Defense Evasion", "medium"),
    "DET-DEF-004": ("T1562.004", "Defense Evasion", "high"),
    "DET-DEF-005": ("T1562.001", "Defense Evasion", "high"),
    "DET-DEF-006": ("T1562.001", "Defense Evasion", "medium"),
    "DET-DEF-007": ("T1564.001", "Defense Evasion", "medium"),
    "DET-DEF-008": ("T1036.005", "Defense Evasion", "medium"),
    "DET-DEF-009": ("T1140", "Defense Evasion", "low"),
    "DET-DEF-010": ("T1027", "Defense Evasion", "low"),
    "DET-DEF-011": ("T1564", "Defense Evasion", "medium"),
    "DET-IMP-001": ("T1485", "Impact", "critical"),
    "DET-IMP-002": ("T1496", "Impact", "high"),
    "DET-IMP-003": ("T1489", "Impact", "high"),
    "DET-OTH-001": ("T1059.004", "Command and Control", "critical"),
    "DET-OTH-002": ("T1552.001", "Credential Access", "high"),
    "DET-OTH-003": ("T1110", "Credential Access", "high"),
    "DET-OTH-004": ("T1021.004", "Lateral Movement", "high"),
    "DET-OTH-005": ("T1572", "Command and Control", "high"),
    "DET-OTH-006": ("T1048", "Exfiltration", "high"),
    "DET-OTH-007": ("T1560.001", "Collection", "low"),
    "DET-OTH-008": ("T1611", "Privilege Escalation", "critical"),
    "DET-OTH-009": ("T1548", "Privilege Escalation", "medium"),
}
# Enterprise ATT&CK tactics in their kill-chain order (the matrix's columns)
TACTIC_ORDER = ("Reconnaissance", "Resource Development", "Initial Access", "Execution", "Persistence",
                "Privilege Escalation", "Defense Evasion", "Credential Access", "Discovery", "Lateral Movement",
                "Collection", "Command and Control", "Exfiltration", "Impact")
SEVERITY_ORDER = ("critical", "high", "medium", "low")
SEVERITY_KIND = {"critical": "crit", "high": "crit", "medium": "warn", "low": "neutral"}


def _rank(severity: Optional[str]) -> int:
    return SEVERITY_ORDER.index(severity) if severity in SEVERITY_ORDER else len(SEVERITY_ORDER)


def tactic_rank(tactic: str) -> int:
    return TACTIC_ORDER.index(tactic) if tactic in TACTIC_ORDER else len(TACTIC_ORDER)


def worst(severities) -> Optional[str]:
    """The most severe of ``severities`` (None when empty)."""
    return min(severities, key=_rank, default=None)


def technique_meta(detections: Optional[dict]) -> dict:
    """technique ID -> {"tactics": sorted in matrix order, "severity": the most severe rule that matched it}, over the
    sessions in ``detections`` (rules that never matched say nothing)."""
    tactics: dict = defaultdict(set)
    sev: dict = defaultdict(list)
    for item in (detections or {}).get("items") or ():
        for rid in item.get("rules") or ():
            if rid in RULES:
                t, tactic, s = RULES[rid]
                tactics[t].add(tactic)
                sev[t].append(s)
    return {t: {"tactics": sorted(tactics[t], key=tactic_rank), "severity": worst(sev[t])} for t in tactics}


def matrix(detections: Optional[dict], sessions: list = ()) -> dict:
    """The Techniques screen: techniques grouped by tactic in kill-chain order.

    A technique that two rules of different tactics detect appears under both (as on the ATT&CK matrix). For each
    (tactic, technique): the sessions in which a rule of that tactic matched it, its most severe rule, the example
    commands the API picked for the technique, and the newest start time among those sessions (``sessions`` gives the
    times; a session missing from it has none)."""
    d = detections or {}
    names = d.get("technique_names") or {}
    examples = d.get("technique_examples") or {}
    started = {s.get("session_id"): s.get("started_at") for s in sessions or ()}
    cells: dict = {}
    by_tactic_sessions: dict = defaultdict(set)
    found_sessions, severe = set(), 0
    for item in d.get("items") or ():
        sid = item.get("session_id")
        hit = False
        for rid in item.get("rules") or ():
            if rid not in RULES:
                continue
            t, tactic, s = RULES[rid]
            c = cells.setdefault((tactic, t), {"technique": t, "name": names.get(t, ""), "tactic": tactic,
                                               "sessions": set(), "severities": [], "last": None})
            c["sessions"].add(sid)
            c["severities"].append(s)
            when = started.get(sid)
            if when and (c["last"] is None or when > c["last"]):
                c["last"] = when
            by_tactic_sessions[tactic].add(sid)
            hit = True
        if hit:
            found_sessions.add(sid)
        severe += item.get("highest_severity") in ("high", "critical")
    rows = []
    for (tactic, t), c in cells.items():
        sev = worst(c["severities"])
        rows.append({"technique": t, "name": c["name"], "tactic": tactic, "sessions": len(c["sessions"]), "severity": sev,
                     "kind": SEVERITY_KIND.get(sev, "neutral"), "last": c["last"],
                     "examples": [{"session_id": e.get("session_id"), "text": e.get("text") or ""} for e in examples.get(t) or ()]})
    tactics = []
    for tactic in sorted({r["tactic"] for r in rows}, key=tactic_rank):
        mine = sorted((r for r in rows if r["tactic"] == tactic), key=lambda r: (-r["sessions"], _rank(r["severity"]), r["technique"]))
        tactics.append({"tactic": tactic, "sessions": len(by_tactic_sessions[tactic]), "techniques": mine,
                        "severity": worst(r["severity"] for r in mine)})
    return {"tactics": tactics, "technique_count": len({r["technique"] for r in rows}), "tactic_count": len(tactics),
            "sessions_scanned": len(d.get("items") or ()), "sessions_found": len(found_sessions), "severe_sessions": severe,
            "top": max((r["sessions"] for r in rows), default=0)}


def skyline(m: dict) -> dict:
    """The 3D view's data (``static/charts3d.js``): one column of bars per tactic, one bar per technique."""
    return {"kind": "skyline", "tactics": [t["tactic"] for t in m["tactics"]],
            "bars": [{"x": i, "z": j, "id": r["technique"], "name": r["name"], "tactic": t["tactic"], "n": r["sessions"],
                      "severity": r["severity"], "kind": r["kind"]}
                     for i, t in enumerate(m["tactics"]) for j, r in enumerate(t["techniques"])],
            "max": m["top"]}


def session_groups(rows: list) -> list:
    """The session page's technique rows (``format.technique_rows``) grouped by tactic in kill-chain order, the most
    severe technique first inside each tactic."""
    groups: dict = defaultdict(list)
    for r in rows:
        groups[r["tactic"]].append(r)
    return [{"tactic": tactic, "rows": sorted(groups[tactic], key=lambda r: (_rank(r["severity"]), r["first"])),
             "severity": worst(r["severity"] for r in groups[tactic])}
            for tactic in sorted(groups, key=tactic_rank)]
