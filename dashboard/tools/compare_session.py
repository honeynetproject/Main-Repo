"""AC16-2 helper: does the dashboard show what the database holds for one session? Standard library only.

Two steps, because the AI Core API is reachable only from inside the Docker networks and the database only from the VM:

    # 1. inside the dashboard container: what the dashboard reads for the session (JSON on stdout; the token is never printed)
    sudo docker compose exec -T dashboard python /app/dashboard/tools/compare_session.py export --session <ID> > /tmp/p16-export.json
    # 2. on the VM, from the repository root: compare that export with the database (opened read-only)
    python3 dashboard/tools/compare_session.py check --session <ID> --export /tmp/p16-export.json

``check`` prints one PASS or FAIL line per comparison (counts and identifiers only, no command text) and exits 1 on any FAIL.
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from dashboard import format as fmt  # noqa: E402
from dashboard.api_client import AiCoreClient  # noqa: E402

DEFAULT_DB = "data/app/db/platform.sqlite3"


def export(client: AiCoreClient, session_id: str) -> dict:
    """What the dashboard reads and formats for one session (the same client and row builders its pages use)."""
    detail = client.session(session_id)
    predictions = client.predictions(limit=1000)
    return {"session_id": session_id, "source_ip": detail.get("source_ip"), "status": detail["store_status"],
            "command_count": detail.get("command_count"), "commands": len(detail.get("commands") or []),
            "predictions": [{"id": p["classification_id"], "method": p["method"], "status": p["status"], "labels": p["predicted_labels"]}
                            for p in detail.get("predictions") or []],
            "decisions": [{"id": d["decision_id"], "selected": d["selected_action"], "controller": d["status"]} for d in detail["decisions"]],
            "session_row": fmt.session_rows([x for x in client.sessions("all", 1000) if x["session_id"] == session_id], predictions)}


def check(db_path: str, exported: dict) -> list:
    """(ok, name, detail) per comparison of the export with the database."""
    sid = exported["session_id"]
    conn = sqlite3.connect(Path(db_path).resolve().as_uri() + "?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    out = []

    def same(name, got, want):
        out.append((got == want, name, "" if got == want else f"dashboard {got!r}, database {want!r}"))

    row = conn.execute("SELECT source_ip, status, command_count FROM sessions WHERE session_id=?", (sid,)).fetchone()
    if row is None:
        return [(False, "session exists in the database", sid)]
    same("source address", exported["source_ip"], row["source_ip"])
    same("store status", exported["status"], row["status"])
    same("command count", exported["command_count"], row["command_count"])
    same("commands shown", exported["commands"], conn.execute("SELECT COUNT(*) FROM commands WHERE session_id=?", (sid,)).fetchone()[0])
    db_preds = [{"id": r["classification_id"], "method": r["method"], "status": r["status"], "labels": json.loads(r["predicted_labels"])}
                for r in conn.execute("SELECT classification_id, method, status, predicted_labels FROM predictions WHERE session_id=? ORDER BY created_at", (sid,))]
    same("classifier results (method, status, labels)", exported["predictions"], db_preds)
    db_dec = [{"id": r["decision_id"], "selected": r["selected_action"],
               "controller": r["result_status"] or ("accepted" if r["submitted"] else "not_submitted")}
              for r in conn.execute("SELECT d.decision_id, d.selected_action, d.submitted, a.status AS result_status FROM adaptive_decisions d "
                                    "LEFT JOIN action_results a ON a.decision_id=d.decision_id WHERE d.session_id=? ORDER BY d.decided_at, d.rowid", (sid,))]
    same("decisions (selected action, controller status)", exported["decisions"], db_dec)
    shown = (exported["session_row"] or [{}])[0]
    same("sessions-table row: commands", shown.get("Commands"), row["command_count"])
    same("sessions-table row: labels of the newest classification", shown.get("Labels"),
         fmt.labels_text(db_preds[-1]["labels"]) if db_preds else "not classified")
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("export")
    e.add_argument("--session", required=True)
    c = sub.add_parser("check")
    c.add_argument("--session", required=True)
    c.add_argument("--export", required=True)
    c.add_argument("--db", default=DEFAULT_DB)
    args = ap.parse_args(argv)
    if args.cmd == "export":
        print(json.dumps(export(AiCoreClient(mock=False), args.session), sort_keys=True))
        return 0
    exported = json.loads(Path(args.export).read_text("utf-8"))
    if exported.get("session_id") != args.session:
        print(f"FAIL export is for another session ({exported.get('session_id')})")
        return 1
    results = check(args.db, exported)
    for ok, name, detail in results:
        print(("PASS " if ok else "FAIL ") + name + (f": {detail}" if detail else ""))
    verdict = all(ok for ok, _, _ in results)
    print("RESULT: " + ("PASS" if verdict else "FAIL"))
    return 0 if verdict else 1


if __name__ == "__main__":
    sys.exit(main())
