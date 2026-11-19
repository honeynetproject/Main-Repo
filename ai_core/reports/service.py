"""Report generation for closed sessions (audit F-03, playbook Phase 17, acceptance T12/T14, D-180).

``ReportService.sweep()`` finds closed sessions without a report and writes, from ONE content record, a STIX 2.1
bundle (``<report_id>.stix.json``) and a PDF (``<report_id>.pdf``) into the report directory, then records both
SHA-256 values in ``reports``. ``report_id`` is a UUIDv5 of the session id, so a report is generated at most once
(idempotent across restarts); files are written atomically. Credentials never appear (the content uses commands,
labels and decisions, never login events). A failure is logged and retried at the next sweep; it never affects
ingestion.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

from ai_core.persistence.db import transaction

from . import pdf, stix

log = logging.getLogger("ai_core.reports")
REPORT_NAMESPACE = uuid.UUID("b6a1d7f4-0e55-5c39-8f0a-2c1b9e7d4a33")
REPORT_VERSION = "cdp-report-v1"
MAX_COMMANDS_IN_REPORT = 400


def report_id_for(session_id: str) -> str:
    return str(uuid.uuid5(REPORT_NAMESPACE, session_id))


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _atomic_write(path: Path, data: bytes) -> None:
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


class ReportService:
    def __init__(self, conn, report_dir, *, containment_lookup: Callable[[str], Optional[dict]] = lambda sid: None,
                 clock: Callable[[], str] = _now, require_finalized: bool = False):
        self.conn = conn
        self.require_finalized = require_finalized      # with the live pipeline on: wait for its close classification
        self.report_dir = Path(report_dir)
        self.containment_lookup = containment_lookup
        self._clock = clock

    def content(self, session_id: str) -> dict:
        s = dict(self.conn.execute("SELECT * FROM sessions WHERE session_id=?", (session_id,)).fetchone())
        commands = [r[0] for r in self.conn.execute(
            "SELECT command_text FROM commands WHERE session_id=? ORDER BY timestamp_us, file_seq, byte_offset_start",
            (session_id,))]
        pred = self.conn.execute("SELECT * FROM predictions WHERE session_id=? ORDER BY (trigger='close') DESC, "
                                 "created_at DESC LIMIT 1", (session_id,)).fetchone()
        classification = None
        labels = []
        if pred is not None:
            labels = json.loads(pred["predicted_labels"])
            classification = {"classification_id": pred["classification_id"], "trigger": pred["trigger"],
                              "method": pred["method"], "status": pred["status"], "labels": labels,
                              "command_count": pred["command_count"]}
        decisions = [{"decision_id": r["decision_id"], "state_id": r["state_id"], "policy_id": r["policy_id"],
                      "selected_action": r["selected_action"], "mode": r["mode"],
                      "result_status": r["result_status"], "result_code": r["result_code"]}
                     for r in self.conn.execute(
                         "SELECT d.*, a.status AS result_status, a.result_code FROM rl_decisions d LEFT JOIN "
                         "action_results a ON a.decision_id=d.decision_id WHERE d.session_id=? ORDER BY d.created_at",
                         (session_id,))]
        containment = self.containment_lookup(session_id)
        session = {"session_id": session_id, "source_ip": s.get("source_ip"), "started_at": s.get("started_at_utc"),
                   "ended_at": s.get("closed_at_utc"), "last_activity_at": s.get("last_activity_at_utc"),
                   "status": s.get("status"), "closure_reason": s.get("closure_reason"),
                   "command_count": s.get("command_count") or 0, "event_count": s.get("event_count") or 0,
                   "download_count": s.get("download_count"), "duration_ms": s.get("duration_ms")}
        body = {"report_version": REPORT_VERSION, "session": session, "commands": commands[:MAX_COMMANDS_IN_REPORT],
                "commands_truncated": len(commands) > MAX_COMMANDS_IN_REPORT, "classification": classification,
                "labels": labels, "decisions": decisions,
                "containment": None if containment is None else {k: containment.get(k) for k in
                                                                 ("trigger_id", "mode", "disconnect_status",
                                                                  "block_status", "verified", "created_at")}}
        body["content_sha256"] = hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()
        body["summary_text"] = (f"Session {session_id} from {session['source_ip']}: {session['command_count']} commands, "
                                f"closed ({session['closure_reason']}); intent labels: {', '.join(labels) or 'none'}; "
                                f"{len(decisions)} decisions; containment: "
                                f"{(body['containment'] or {}).get('mode') or 'none'}.")
        return body

    def pdf_lines(self, c: dict) -> list:
        s = c["session"]
        lines = ["Autonomous Cyber Deception Platform - session incident report", "",
                 f"Report version: {c['report_version']}", f"Content SHA-256: {c['content_sha256']}", "",
                 f"Session ID: {s['session_id']}", f"Source IP: {s['source_ip']}", f"Started: {s['started_at']}",
                 f"Ended: {s['ended_at']} ({s['closure_reason']})", f"Commands: {s['command_count']}",
                 f"Events: {s['event_count']}", f"Downloads: {s['download_count']}", "",
                 "Classification (project labels; 'Harmless' co-occurs with attack labels and is not 'benign'):"]
        cl = c["classification"]
        lines.append(f"  labels: {', '.join(c['labels']) or 'none'}" + (
            f"; method {cl['method']}, status {cl['status']}, at {cl['trigger']}" if cl else "; not classified"))
        lines += ["", f"RL decisions: {len(c['decisions'])}"]
        lines += [f"  {d['decision_id']}: state {d['state_id']}, action {d['selected_action']} ({d['policy_id']}, "
                  f"{d['mode']}) -> {d['result_status'] or 'not submitted'}" for d in c["decisions"]]
        cont = c["containment"]
        lines += ["", "Containment: " + ("none" if not cont else
                                         f"{cont['trigger_id']} ({cont['mode']}), disconnect {cont['disconnect_status']}, "
                                         f"block {cont['block_status']}, verified {cont['verified']}"), "",
                  "Commands (attacker input as typed, emulated shell):"]
        lines += [f"  {i + 1:4d}  {cmd}" for i, cmd in enumerate(c["commands"])]
        if c["commands_truncated"]:
            lines.append(f"  ... truncated at {MAX_COMMANDS_IN_REPORT} commands")
        return lines

    def generate(self, session_id: str) -> Optional[dict]:
        rid = report_id_for(session_id)
        if self.conn.execute("SELECT 1 FROM reports WHERE report_id=?", (rid,)).fetchone():
            return None
        c = self.content(session_id)
        bundle = stix.build_bundle(c)
        problems = stix.validate_bundle(bundle)
        if problems:
            raise ValueError(f"invalid STIX bundle: {problems[:3]}")
        stix_bytes = (json.dumps(bundle, sort_keys=True, indent=1) + "\n").encode()
        pdf_bytes = pdf.render(self.pdf_lines(c), title=f"CDP report {session_id}")
        self.report_dir.mkdir(parents=True, exist_ok=True)
        stix_path, pdf_path = self.report_dir / f"{rid}.stix.json", self.report_dir / f"{rid}.pdf"
        _atomic_write(stix_path, stix_bytes)
        _atomic_write(pdf_path, pdf_bytes)
        row = (rid, session_id, c["content_sha256"], stix_path.name, pdf_path.name,
               hashlib.sha256(stix_bytes).hexdigest(), hashlib.sha256(pdf_bytes).hexdigest(), self._clock())
        with transaction(self.conn):
            self.conn.execute("INSERT OR IGNORE INTO reports(report_id, session_id, content_sha256, stix_path, pdf_path,"
                              " stix_sha256, pdf_sha256, created_at) VALUES(?,?,?,?,?,?,?,?)", row)
        return {"report_id": rid, "session_id": session_id, "content_sha256": c["content_sha256"]}

    def sweep(self, limit: int = 50) -> int:
        extra = " AND session_id IN (SELECT session_id FROM session_finalization)" if self.require_finalized else ""
        rows = self.conn.execute("SELECT session_id FROM sessions WHERE status='closed' AND session_id NOT IN "
                                 f"(SELECT session_id FROM reports){extra} ORDER BY session_id LIMIT ?", (limit,)).fetchall()
        made = 0
        for r in rows:
            try:
                made += self.generate(r["session_id"]) is not None
            except Exception as exc:  # noqa: BLE001 - retried at the next sweep
                log.error("report_failed session=%s category=%s", r["session_id"], type(exc).__name__)
        return made

    def process(self, session_ids=()) -> None:
        """``LogFollower.on_commit`` hook: one sweep per committed batch."""
        self.sweep()
