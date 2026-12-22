#!/usr/bin/env python3
"""Phase 17 lab checks (OT-27, OT-28; D-370). Read-only, standard library only; poppler tools when present.

Run on the Ubuntu VM from the repository root, as yourself, after a live Kali session has closed:

    python3 scripts/phase17/lab_checks.py list
    python3 scripts/phase17/lab_checks.py check --session <id> --label normal    [--evidence]
    python3 scripts/phase17/lab_checks.py check --session <id> --label contained [--evidence]
    python3 scripts/phase17/lab_checks.py confirm --dashboard-stopped --pdf-screen --pdf-print-preview
    python3 scripts/phase17/lab_checks.py finish

``check`` opens the platform database and the guard store read-only, reads the report row and both files, and prints one
PASS or FAIL per check (L17-1 to L17-7) plus a side-by-side of what the database says and what the PDF shows, so you can
compare them for one session. It prints no password: L17-7 reads the attacker-typed login passwords of the session in
memory only, to prove none of them is in either file, and prints how many it checked. ``--evidence`` records pass or
fail (no secrets, no raw credentials) in ``docs/phases/evidence/phase17_lab.json``.
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import sqlite3
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from ai_core.reports import pdf as project_pdf, stix  # noqa: E402  (the project's own parser and STIX check)

EVIDENCE = ROOT / "docs/phases/evidence/phase17_lab.json"
DB = ROOT / "data/app/db/platform.sqlite3"
GUARD = ROOT / "data/app/state/safety_guard/guard.sqlite3"
REPORTS = ROOT / "reports/generated"
SECTIONS = ("Incident Summary", "Provenance and Labels", "Observed Activity", "Command timeline", "Machine Inference",
            "Containment and Safety Guard", "Limitations")                                    # cdp-report-v2
SECTIONS_V3 = ("Summary", "What the Attacker Did", "What the Platform Did", "What the Classifier Said", "Containment",
               "Limitations", "Technical Appendix")                                           # cdp-report-v3 (D-403)
SECTIONS_V4 = ("Summary", "What the Attacker Did", "What the Platform Did", "What the Classifier Said",
               "Attack Techniques", "Containment", "Limitations", "Technical Appendix")       # cdp-report-v4 (D-427)
SECTIONS_V5 = SECTIONS_V4                                                                     # cdp-report-v5 (D-428): same sections
CHECKS = ("L17-1", "L17-2", "L17-3", "L17-4", "L17-5", "L17-6", "L17-7")


def ro(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(f"{Path(path).resolve().as_uri()}?mode=ro", uri=True, timeout=5)
    conn.row_factory = sqlite3.Row
    return conn


def sha256(path: Path) -> str:
    import hashlib
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def run(*cmd) -> str:
    return subprocess.run(cmd, capture_output=True, text=True, check=True, stdin=subprocess.DEVNULL).stdout


def pdf_text(path: Path) -> tuple:
    """(text, parser): poppler's pdftotext when installed (a standard parser), else the project's own."""
    if shutil.which("pdftotext"):
        return run("pdftotext", "-layout", str(path), "-"), "pdftotext"
    return project_pdf.extract_text(Path(path).read_bytes()), "project"


def flat(text: str) -> str:
    return " ".join(text.split())


def listing(db: Path, limit: int = 20) -> list:
    with ro(db) as c:
        return [dict(r) for r in c.execute(
            "SELECT s.session_id, s.status, s.closed_at_utc, COALESCE(r.status, 'no report') AS report "
            "FROM sessions s LEFT JOIN reports r ON r.session_id=s.session_id WHERE s.status='closed' "
            "ORDER BY s.closed_at_utc DESC LIMIT ?", (limit,))]


def guard_record(guard: Path, sid: str):
    if not guard or not Path(guard).is_file():
        return None
    with ro(guard) as g:
        r = g.execute("SELECT * FROM containment_events WHERE session_id=?", (sid,)).fetchone()
    return None if r is None else dict(r)


def run_checks(db: Path, reports: Path, guard: Path, sid: str) -> tuple:
    """-> (results {check: (ok, detail)}, comparison rows [(field, database, pdf, ok)])"""
    res, rows = {}, []
    with ro(db) as c:
        rep = c.execute("SELECT * FROM reports WHERE session_id=?", (sid,)).fetchone()
        sess = c.execute("SELECT * FROM sessions WHERE session_id=?", (sid,)).fetchone()
        n_dec = c.execute("SELECT COUNT(*) FROM adaptive_decisions WHERE session_id=?", (sid,)).fetchone()[0]
        by_type = {name[len("cdp.deception."):]: n for name, n in c.execute(
            "SELECT source_event_type, COUNT(*) FROM events WHERE session_id=? AND source_event_type LIKE "
            "'cdp.deception.%' GROUP BY 1", (sid,))}
        passwords = [p for (raw,) in c.execute("SELECT raw_event FROM events WHERE session_id=? AND source_event_type "
                                               "IN ('cowrie.login.success','cowrie.login.failed')", (sid,))
                     for p in [json.loads(raw).get("password")] if isinstance(p, str) and len(p) >= 4 and p != "REDACTED"]
    if rep is None or sess is None:
        return {"L17-1": (False, "no report row or no session")}, rows
    rep, sess = dict(rep), dict(sess)
    pdf_path, stix_path = reports / rep["pdf_path"], reports / rep["stix_path"]
    files = rep["status"] == "ready" and pdf_path.is_file() and stix_path.is_file()
    hashes = files and sha256(pdf_path) == rep["pdf_sha256"] and sha256(stix_path) == rep["stix_sha256"]
    res["L17-1"] = (bool(hashes), f"status {rep['status']}, files {'present' if files else 'missing'}, hashes {'match' if hashes else 'differ'}")
    if not files:
        return res, rows
    try:
        bundle = json.loads(stix_path.read_text())
        problems = stix.validate_bundle(bundle)
    except ValueError:
        bundle, problems = {"objects": []}, ["the STIX file is not valid JSON"]
    res["L17-2"] = (not problems, "project STIX check: " + (", ".join(problems[:3]) or "no problems"))
    text, parser = pdf_text(pdf_path)
    t = flat(text)
    detail, ok = [f"parser {parser}"], parser == "pdftotext"
    if parser == "pdftotext":
        pages = int(re.search(r"Pages:\s+(\d+)", run("pdfinfo", str(pdf_path))).group(1))
        fonts = [ln.split() for ln in run("pdffonts", str(pdf_path)).splitlines()[2:] if ln.strip()]
        ok = bool(fonts) and all(f[3] == "yes" for f in fonts) and f"Page {pages} of {pages}" in t
        detail.append(f"{pages} pages, {len(fonts)} fonts, all embedded: {all(f[3] == 'yes' for f in fonts)}")
    res["L17-3"] = (ok, "; ".join(detail))
    expected = (SECTIONS_V5 if "cdp-report-v5" in t else SECTIONS_V4 if "cdp-report-v4" in t
                else SECTIONS_V3 if "cdp-report-v3" in t else SECTIONS)
    missing = [s for s in expected if s not in t]
    res["L17-4"] = (not missing, "all sections present" if not missing else "missing: " + ", ".join(missing))
    obs = next((o for o in bundle.get("objects", []) if o["type"] == "observed-data"), {})
    note = next((o for o in bundle.get("objects", []) if o["type"] == "note"), {})
    rec = guard_record(guard, sid)
    stix_ok = obs.get("x_cdp_session_id") == sid and sid in t
    stix_ok &= obs.get("first_observed", "")[:23] == (sess["started_at_utc"] or "")[:23]
    last = sess["closed_at_utc"] or sess["last_activity_at_utc"] or ""
    stix_ok &= obs.get("last_observed", "")[:23] == last[:23]
    if rec:
        c = note.get("x_cdp_containment") or {}
        stix_ok &= (c.get("block_status"), c.get("disconnect_status")) == (rec["block_status"], rec["disconnect_status"])
        stix_ok &= f"Block status {rec['block_status']}" in t and f"Disconnect status {rec['disconnect_status']}" in t
    else:
        stix_ok &= note.get("x_cdp_containment") is None and "No containment record exists" in t
    res["L17-5"] = (bool(stix_ok), "STIX, PDF and the database agree on session, times and containment (T14)"
                    if stix_ok else "STIX, PDF and the database disagree")
    for field, db_val, pat in (("Commands typed", sess["command_count"], r"Commands typed (\d+)"),
                               ("Events stored", sess["event_count"], r"Events stored (\d+)")):
        m = re.search(pat, t)
        rows.append((field, str(db_val), m.group(1) if m else "not found", bool(m) and m.group(1) == str(db_val)))
    m = re.search(r"Agent decisions (\d+|none recorded)", t)
    shown = m.group(1) if m else "not found"
    rows.append(("Agent decisions", str(n_dec), shown, shown == (str(n_dec) if n_dec else "none recorded")))
    sec = re.search(r"Deception events by type.*?(?=Table \d+\. Deception events in order|Containment and Safety Guard|$)", t)
    shown = {k: re.search(rf"\b{re.escape(k)} (\d+)\b", sec.group(0) if sec else "") for k in by_type}
    shown_n = {k: int(m.group(1)) if m else None for k, m in shown.items()}
    rows.append(("Deception events", ", ".join(f"{k} {n}" for k, n in sorted(by_type.items())) or "none",
                 ", ".join(f"{k} {n}" for k, n in sorted(shown_n.items())) or "none", shown_n == by_type))
    rows.append(("Started (UTC)", sess["started_at_utc"], sess["started_at_utc"] if sess["started_at_utc"] in t else "not found",
                 sess["started_at_utc"] in t))
    rows.append(("Block / disconnect", f"{rec['block_status']} / {rec['disconnect_status']}" if rec else "no record",
                 "shown" if (rec is None or (f"Block status {rec['block_status']}" in t)) else "not found",
                 rec is None or f"Block status {rec['block_status']}" in t))
    res["L17-6"] = (all(r[3] for r in rows), f"{sum(r[3] for r in rows)} of {len(rows)} fields equal")
    leaked = [p for p in passwords if p in text or p in stix_path.read_text()]
    res["L17-7"] = (not leaked, f"{len(passwords)} attacker-typed login passwords checked; {len(leaked)} found in the files")
    return res, rows


def update_evidence(label: str, sid: str, results: dict) -> None:
    ev = json.loads(EVIDENCE.read_text()) if EVIDENCE.is_file() else {"schema": "cdp-phase17-lab-v1", "runs": {}, "owner_confirmations": {}}
    ev["runs"][label] = {"session_id": sid, "checked_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                         "checks": {k: ("pass" if ok else "fail") for k, (ok, _) in results.items()}}
    EVIDENCE.write_text(json.dumps(ev, indent=1, sort_keys=True) + "\n")


def finish(ev: dict) -> tuple:
    need = {lab: all(ev.get("runs", {}).get(lab, {}).get("checks", {}).get(k) == "pass" for k in CHECKS) for lab in ("normal", "contained")}
    conf = ev.get("owner_confirmations", {})
    ok = all(need.values()) and all(conf.get(k) for k in ("dashboard_stopped", "pdf_screen", "pdf_print_preview"))
    return ok, need, conf


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--db", type=Path, default=DB)
    ap.add_argument("--guard-db", type=Path, default=GUARD)
    ap.add_argument("--reports", type=Path, default=REPORTS)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    ck = sub.add_parser("check")
    ck.add_argument("--session", required=True)
    ck.add_argument("--label", choices=("normal", "contained"), required=True)
    ck.add_argument("--evidence", action="store_true")
    cf = sub.add_parser("confirm")
    for f in ("dashboard-stopped", "pdf-screen", "pdf-print-preview"):
        cf.add_argument(f"--{f}", action="store_true")
    sub.add_parser("finish")
    a = ap.parse_args(argv)
    if a.cmd == "list":
        for r in listing(a.db):
            print(f"{r['session_id']}  closed {r['closed_at_utc']}  report: {r['report']}")
        return 0
    if a.cmd == "confirm":
        ev = json.loads(EVIDENCE.read_text()) if EVIDENCE.is_file() else {"schema": "cdp-phase17-lab-v1", "runs": {}, "owner_confirmations": {}}
        for k in ("dashboard_stopped", "pdf_screen", "pdf_print_preview"):
            if getattr(a, k):
                ev["owner_confirmations"][k] = True
        EVIDENCE.write_text(json.dumps(ev, indent=1, sort_keys=True) + "\n")
        print("recorded:", sorted(ev["owner_confirmations"]))
        return 0
    if a.cmd == "finish":
        ev = json.loads(EVIDENCE.read_text()) if EVIDENCE.is_file() else {}
        ok, need, conf = finish(ev)
        print("normal session checks pass:", need["normal"], "| contained session checks pass:", need["contained"],
              "| owner confirmations:", conf or "none")
        print("ALL LIVE CHECKS PASS" if ok else "LIVE CHECKS NOT COMPLETE")
        return 0 if ok else 1
    results, rows = run_checks(a.db, a.reports, a.guard_db, a.session)
    with ro(a.db) as c:
        r = c.execute("SELECT pdf_path, stix_path FROM reports WHERE session_id=?", (a.session,)).fetchone()
    if r and r["pdf_path"]:
        print(f"PDF : {a.reports / r['pdf_path']}\nSTIX: {a.reports / r['stix_path']}\n")
    for k in CHECKS:
        if k in results:
            print(f"{'PASS' if results[k][0] else 'FAIL'}  {k}  {results[k][1]}")
        else:
            print(f"FAIL  {k}  not run (an earlier check failed)")
    if rows:
        print("\nDatabase against PDF (compare these with the open PDF):")
        for field, d, p, ok in rows:
            print(f"  {'ok  ' if ok else 'DIFF'} {field:<22} database: {d:<30} pdf: {p}")
    if a.evidence:
        update_evidence(a.label, a.session, {k: results.get(k, (False, "")) for k in CHECKS})
        print("recorded in", EVIDENCE.relative_to(ROOT))
    return 0 if all(k in results and results[k][0] for k in CHECKS) else 1


if __name__ == "__main__":
    sys.exit(main())
