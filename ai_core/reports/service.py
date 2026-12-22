"""Report generation for closed sessions (playbook Phase 17, acceptance T12/T14; D-180, D-365 to D-368).

``ReportService.sweep()`` finds closed sessions without a ready report and writes, from ONE content record, a STIX 2.1
bundle (``<report_id>.stix.json``) and a PDF (``<report_id>.pdf``) into the report directory.

Lifecycle (``reports.status``): ``pending`` (the session is closed but the Safety Guard may still be working: R-09), ``ready``
(both files written, hashes recorded) or ``failed`` (``error`` holds the exception category only; retried at the next
sweep up to ``MAX_ATTEMPTS``). ``report_id`` is a UUIDv5 of the session id, a ``ready`` report is never rewritten, and the
content is a pure function of the database rows plus the generation time stored in the row, so a retry writes the same
bytes. Credentials never appear: the content uses commands (with known password patterns redacted), labels, decisions and
the guard's record, never login events. A failure is logged and retried; it never affects ingestion.

R-09 (D-292): a report is written only after the guard is done with the session (the same rule the live pipeline uses to
finalize it: ``GRACE_S`` after the close and with no pending block or disconnect), or after ``MAX_WAIT_S``, when the
containment is recorded as it is and marked not final.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

from ai_core import detection
from ai_core.persistence.db import transaction

from . import pdf, report_doc, stix

log = logging.getLogger("ai_core.reports")
REPORT_NAMESPACE = uuid.UUID("b6a1d7f4-0e55-5c39-8f0a-2c1b9e7d4a33")
REPORT_VERSION = "cdp-report-v5"   # v5: classification over time, hybrid view, commands in techniques (D-428)
#                                    v4: the Attack Techniques section (D-427); v3: story first, technical appendix (D-403)
MAX_CLASSIFICATION_STEPS = 200      # D-428: a session's classification steps kept in the content
ACTION_CATALOGUE = "cdp-actions-v2"      # this build's catalogue; a test compares it with ai_core.adaptive.actions
MAX_COMMANDS_IN_REPORT = 400
MAX_DECEPTION_EVENTS = 60
MAX_ATTEMPTS = 5
GRACE_S, MAX_WAIT_S = 15.0, 300.0         # equal to FINALIZE_GRACE_S and FINALIZE_MAX_WAIT_S of the live pipeline (tested)
DECEPTION_PREFIX = "cdp.deception."
SKIP_KEYS = {"eventid", "session", "src_ip", "sensor", "timestamp", "protocol", "message", "extension_version", "profile",
             "isError", "system", "src_port", "dst_ip", "dst_port"}

# Known password-bearing forms in a typed command. Not exhaustive (said so in the report's limitations).
_REDACTIONS = (
    (re.compile(r"(\b(?:sshpass|mysql|mysqldump|mariadb|psql|mongo|mongosh|smbclient)\b[^|;&\n]*?\s-p\s?)(?!-)\S+"), r"\1[redacted]"),
    (re.compile(r"(--(?:password|passwd|pass|http-password|ftp-password)[= ])\S+"), r"\1[redacted]"),
    (re.compile(r"(\bcurl\b[^|;&\n]*?\s(?:-u|--user)[= ]?[^\s:]+:)\S+"), r"\1[redacted]"),
    (re.compile(r"(\b[a-z][a-z0-9+.-]*://[^\s:/@]+:)[^\s@/]+(@)"), r"\1[redacted]\2"),
    (re.compile(r"(\becho\s+['\"]?[^\s:'\"]+:)[^\s'\"|]+(['\"]?\s*\|\s*(?:sudo\s+)?chpasswd\b)"), r"\1[redacted]\2"),
    (re.compile(r"(\bredis-cli\b[^|;&\n]*?\s-a\s)\S+"), r"\1[redacted]"),
)


def redact_command(text: str) -> str:
    for pattern, repl in _REDACTIONS:
        text = pattern.sub(repl, text)
    return text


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


def _json(text, default=None):
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        return default


def _reason(rec: dict) -> Optional[str]:
    detail = rec.get("detail") if isinstance(rec.get("detail"), dict) else rec.get("detail_json")
    return detail.get("reason") if isinstance(detail, dict) and isinstance(detail.get("reason"), str) else None


def containment_state(rec: Optional[dict]) -> str:
    """``none`` (no record), ``pending`` (a block or disconnect is still pending) or ``final``."""
    if not rec:
        return "none"
    return "pending" if "pending" in (rec.get("block_status"), rec.get("disconnect_status")) else "final"


class ReportService:
    def __init__(self, conn, report_dir, *, containment_lookup: Callable[[str], Optional[dict]] = lambda sid: None,
                 clock: Callable[[], str] = _now, require_finalized: bool = False, data_label: str = "LAB"):
        if data_label not in ("LAB", "SIM"):
            raise ValueError("data_label must be LAB (a live lab session) or SIM (synthetic or simulator data)")
        self.data_label = data_label                    # printed on every datum; SIM only for samples and fixtures
        self.conn = conn
        self.require_finalized = require_finalized      # with the live pipeline on: wait for its close classification
        self.report_dir = Path(report_dir)
        self.containment_lookup = containment_lookup
        self._clock = clock

    # ---- R-09 ---------------------------------------------------------------------------------------------
    def guard_done(self, session: dict, rec: Optional[dict], readable: bool = True) -> bool:
        """May this closed session's outcome be frozen now? (the live pipeline's rule, D-292; an unreadable record waits for the cap)"""
        try:
            closed = datetime.fromisoformat(session.get("closed_at_utc") or session.get("last_activity_at_utc") or "")
            age = (datetime.fromisoformat(self._clock()) - closed).total_seconds()
        except (TypeError, ValueError):
            return True                                  # no close time to wait from
        if age >= MAX_WAIT_S:
            return True
        return age >= GRACE_S and readable and containment_state(rec) != "pending"

    # ---- content ------------------------------------------------------------------------------------------
    def content(self, session_id: str, generated_at: str, containment: Optional[dict] = None) -> dict:
        q = self.conn.execute
        s = dict(q("SELECT * FROM sessions WHERE session_id=?", (session_id,)).fetchone())
        raw_commands = [(r["timestamp_utc"], r["command_text"]) for r in q(
            "SELECT timestamp_utc, command_text FROM commands WHERE session_id=? ORDER BY timestamp_us, file_seq, "
            "byte_offset_start", (session_id,))]
        commands = [(at, redact_command(text)) for at, text in raw_commands]
        # D-427: techniques from the raw text, so redaction cannot hide a pattern; only command numbers are kept
        found = detection.detect([text for _, text in raw_commands])
        logins = {r[0]: r[1] for r in q("SELECT source_event_type, COUNT(*) FROM events WHERE session_id=? AND "
                                        "source_event_type IN ('cowrie.login.failed','cowrie.login.success') GROUP BY 1",
                                        (session_id,))}
        connect = q("SELECT raw_event FROM events WHERE session_id=? AND source_event_type='cowrie.session.connect' "
                    "ORDER BY timestamp_us LIMIT 1", (session_id,)).fetchone()
        connect = _json(connect[0], {}) if connect else {}
        pred = q("SELECT * FROM predictions WHERE session_id=? ORDER BY (trigger='close') DESC, created_at DESC LIMIT 1",
                 (session_id,)).fetchone()
        # D-428: every classification step, with what the technique rules had found on the same non-empty commands
        raw_texts = [text for _, text in raw_commands]
        history = [{"trigger": r["trigger"], "method": r["method"], "status": r["status"], "command_count": r["command_count"],
                    "labels": _json(r["predicted_labels"], []), "created_at": r["created_at"],
                    "rule_labels": detection.labels_at(found, raw_texts, r["command_count"])}
                   for r in q("SELECT trigger, method, status, command_count, predicted_labels, created_at FROM predictions "
                              "WHERE session_id=? ORDER BY created_at, rowid", (session_id,))]
        classification = None
        if pred is not None:
            res = _json(pred["result_json"], {}) or {}
            classification = {"classification_id": pred["classification_id"], "trigger": pred["trigger"],
                              "method": pred["method"], "status": pred["status"],
                              "labels": _json(pred["predicted_labels"], []), "command_count": pred["command_count"],
                              "truncated": pred["truncated"], "created_at": pred["created_at"],
                              "score_type": res.get("score_type"), "scores": res.get("scores"),
                              "model_version": res.get("model_version"), "rule_set_version": res.get("rule_set_version"),
                              "rule_labels": detection.labels_at(found, raw_texts, pred["command_count"])}
        decisions = [{k: r[k] for k in r.keys()} for r in q(
            "SELECT d.decision_id, d.kind, d.mode, d.policy, d.state_version, d.state_id, d.features_json, "
            "d.selected_action, d.explored, d.epsilon, d.submitted, d.target_profile, d.qtable_sha256, d.config_sha256, "
            "d.decided_at, d.applied_at, d.effect_event_at, d.first_command_at, r.status AS result_status, r.result_code, "
            "t.reward, t.components_json, t.reason_codes_json, t.reward_version, t.reward_config_sha256, t.executed_action, "
            "t.result AS transition_result, t.terminal, t.terminal_reason, t.old_q, t.new_q, t.visits, t.window_events, "
            "t.created_at AS transition_at FROM adaptive_decisions d LEFT JOIN action_results r ON "
            "r.decision_id=d.decision_id LEFT JOIN adaptive_transitions t ON t.decision_id=d.decision_id WHERE "
            "d.session_id=? ORDER BY d.decided_at, d.rowid", (session_id,))]
        for d in decisions:
            d["features"] = _json(d.pop("features_json"), {})
            d["components"] = _json(d.pop("components_json"), None)
            d["reason_codes"] = _json(d.pop("reason_codes_json"), None)
        deception = []
        for r in q("SELECT timestamp_utc, source_event_type, raw_event FROM events WHERE session_id=? AND "
                   "source_event_type LIKE 'cdp.deception.%' ORDER BY timestamp_us, file_seq, byte_offset_start",
                   (session_id,)):
            raw = _json(r["raw_event"], {}) or {}
            deception.append({"at": r["timestamp_utc"], "type": r["source_event_type"][len(DECEPTION_PREFIX):],
                              "profile": raw.get("profile"), "extension_version": raw.get("extension_version"),
                              "details": {k: raw[k] for k in sorted(raw) if k not in SKIP_KEYS}})
        counts = {}
        for e in deception:
            counts[e["type"]] = counts.get(e["type"], 0) + 1
        rec = containment
        cursor = q("SELECT log_file_id, committed_offset, updated_at FROM follower_cursors WHERE is_current=1 "
                   "ORDER BY file_seq DESC LIMIT 1").fetchone()
        fin = q("SELECT finalized_at FROM session_finalization WHERE session_id=?", (session_id,)).fetchone()
        schema = q("SELECT value FROM meta WHERE key='schema_version'").fetchone()
        schema = None if schema is None else int(schema[0])
        body = {
            "report_version": REPORT_VERSION, "report_id": report_id_for(session_id), "generated_at": generated_at,
            "data_label": self.data_label,
            "session": {"session_id": session_id, "source_ip": s.get("source_ip"), "started_at": s.get("started_at_utc"),
                        "ended_at": s.get("closed_at_utc"), "last_activity_at": s.get("last_activity_at_utc"),
                        "status": s.get("status"), "closure_reason": s.get("closure_reason"),
                        "command_count": s.get("command_count") or 0, "event_count": s.get("event_count") or 0,
                        "download_count": s.get("download_count"), "duration_ms": s.get("duration_ms"),
                        "logins_failed": logins.get("cowrie.login.failed", 0),
                        "logins_succeeded": logins.get("cowrie.login.success", 0),
                        "dst_port": connect.get("dst_port"), "protocol": connect.get("protocol")},
            "commands": [{"n": i + 1, "at": at, "text": text} for i, (at, text) in enumerate(commands[:MAX_COMMANDS_IN_REPORT])],
            "commands_total": len(commands), "commands_truncated": len(commands) > MAX_COMMANDS_IN_REPORT,
            "classification": classification, "labels": [] if classification is None else classification["labels"],
            "detections": found,
            "classification_history": history[-MAX_CLASSIFICATION_STEPS:],
            "classification_steps_total": len(history),
            "intent": detection.fuse(None if classification is None else classification["labels"], found["labels"],
                                     method=None if classification is None else classification["method"]),
            "decisions": decisions,
            "deception": {"counts": counts, "total": len(deception), "items": deception[:MAX_DECEPTION_EVENTS],
                          "extension_versions": sorted({e["extension_version"] for e in deception if e["extension_version"]})},
            "containment": None if rec is None else {
                **{k: rec.get(k) for k in ("trigger_id", "origin", "mode", "block_status", "disconnect_status", "verified",
                                           "created_at", "completed_at")},
                "reason": _reason(rec)},
            "containment_state": containment_state(rec),
            "provenance": {"schema_version": schema, "action_catalogue": ACTION_CATALOGUE,
                           "cursor": None if cursor is None else dict(cursor),
                           "finalized_at": None if fin is None else fin[0], "image_digests": None},
        }
        body["content_sha256"] = hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()
        c = body["session"]
        body["summary_text"] = (f"Session {session_id} from {c['source_ip']}: {c['command_count']} commands, closed "
                                f"({c['closure_reason']}); intent labels (inference): {', '.join(body['labels']) or 'none'}; "
                                f"{len(decisions)} agent decisions; containment: {body['containment_state']}.")
        return body

    # ---- lifecycle ----------------------------------------------------------------------------------------
    def _row(self, rid: str):
        return self.conn.execute("SELECT * FROM reports WHERE report_id=?", (rid,)).fetchone()

    def _upsert(self, rid, session_id, status, *, error=None, generated_at=None, sha="", stix_path="", pdf_path="",
                stix_sha="", pdf_sha="", attempts=0):
        with transaction(self.conn):
            self.conn.execute(
                "INSERT INTO reports(report_id, session_id, content_sha256, stix_path, pdf_path, stix_sha256, pdf_sha256, "
                "created_at, status, error, attempts, generated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(report_id) DO UPDATE SET content_sha256=excluded.content_sha256, stix_path=excluded.stix_path, "
                "pdf_path=excluded.pdf_path, stix_sha256=excluded.stix_sha256, pdf_sha256=excluded.pdf_sha256, "
                "status=excluded.status, error=excluded.error, attempts=excluded.attempts, generated_at=excluded.generated_at",
                (rid, session_id, sha, stix_path, pdf_path, stix_sha, pdf_sha, self._clock(), status, error, attempts,
                 generated_at))

    def generate(self, session_id: str) -> Optional[dict]:
        """Write the report for one closed session. None: already ready, or the guard is not done yet (row stays pending)."""
        rid = report_id_for(session_id)
        row = self._row(rid)
        if row is not None and row["status"] == "ready":
            return None
        session = dict(self.conn.execute("SELECT * FROM sessions WHERE session_id=?", (session_id,)).fetchone())
        try:
            rec, readable = self.containment_lookup(session_id), True
        except Exception:  # noqa: BLE001 - an unreadable record: wait (up to the cap)
            rec, readable = None, False
        if not self.guard_done(session, rec, readable):
            if row is None:
                self._upsert(rid, session_id, "pending")
            return None
        attempts = (row["attempts"] if row is not None else 0) + 1
        generated_at = self._clock()
        try:
            c = self.content(session_id, generated_at, rec)
            bundle = stix.build_bundle(c)
            problems = stix.validate_bundle(bundle)
            if problems:
                raise ValueError(f"invalid STIX bundle: {problems[:3]}")
            stix_bytes = (json.dumps(bundle, sort_keys=True, indent=1) + "\n").encode()
            pdf_bytes = report_doc.render(c)
            self.report_dir.mkdir(parents=True, exist_ok=True)
            stix_path, pdf_path = self.report_dir / f"{rid}.stix.json", self.report_dir / f"{rid}.pdf"
            _atomic_write(stix_path, stix_bytes)
            _atomic_write(pdf_path, pdf_bytes)
        except Exception as exc:  # noqa: BLE001 - recorded, logged without content, retried at the next sweep
            self._upsert(rid, session_id, "failed", error=type(exc).__name__, attempts=attempts)
            log.error("report_failed session=%s category=%s attempt=%d", session_id, type(exc).__name__, attempts)
            return None
        self._upsert(rid, session_id, "ready", generated_at=generated_at, sha=c["content_sha256"], stix_path=stix_path.name,
                     pdf_path=pdf_path.name, stix_sha=hashlib.sha256(stix_bytes).hexdigest(),
                     pdf_sha=hashlib.sha256(pdf_bytes).hexdigest(), attempts=attempts)
        return {"report_id": rid, "session_id": session_id, "content_sha256": c["content_sha256"]}

    def has_unfinished(self) -> bool:
        """Is a closed session still waiting for its report (never tried, pending, or failed with attempts left)?"""
        return self.conn.execute(
            "SELECT 1 FROM sessions s LEFT JOIN reports r ON r.session_id=s.session_id WHERE s.status='closed' AND "
            "(r.report_id IS NULL OR r.status='pending' OR (r.status='failed' AND r.attempts<?)) LIMIT 1",
            (MAX_ATTEMPTS,)).fetchone() is not None

    def sweep(self, limit: int = 50) -> int:
        extra = " AND s.session_id IN (SELECT session_id FROM session_finalization)" if self.require_finalized else ""
        rows = self.conn.execute(
            "SELECT s.session_id FROM sessions s LEFT JOIN reports r ON r.session_id=s.session_id WHERE s.status='closed' "
            "AND (r.report_id IS NULL OR r.status='pending' OR (r.status='failed' AND r.attempts<?))"
            f"{extra} ORDER BY s.session_id LIMIT ?", (MAX_ATTEMPTS, limit)).fetchall()
        made = 0
        for r in rows:
            try:
                made += self.generate(r["session_id"]) is not None
            except Exception as exc:  # noqa: BLE001 - never affects ingestion
                log.error("report_sweep_error session=%s category=%s", r["session_id"], type(exc).__name__)
        return made

    def process(self, session_ids=()) -> None:
        """``LogFollower.on_commit`` hook: one sweep per committed batch."""
        self.sweep()
