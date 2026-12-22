"""AI Core read API (audit F-03, D-044, D-179). Read-only, standard library (``http.server``).

Endpoints (``phase0_contracts/contracts/openapi.yaml``): ``/api/v1/health``, ``/api/v1/status``,
``/api/v1/sessions`` (``status`` = active | closed | contained | all), ``/api/v1/sessions/{id}``,
``/api/v1/sessions/{id}/decisions``, ``/api/v1/sessions/{id}/status`` (small status for the controller, R-02),
``/api/v1/sessions/{id}/events`` (credentials redacted, F-18, R-03),
``/api/v1/predictions``, ``/api/v1/detections`` (D-425: technique summaries computed on read), ``/api/v1/action-results``, ``/api/v1/containments``, ``/api/v1/reports`` and
``/api/v1/reports/{report_id}/download?format=pdf|stix``; Phase 15 v2 (D-279) adds ``/api/v1/agent/status``,
``/api/v1/agent/transitions`` and ``/api/v1/agent/learning``, and ``/sessions/{id}/decisions`` now lists the adaptive
agent's decisions (state features, P(s), selected and executed action, reward components, latency). ``ROUTES`` is
the complete list: anything else is 404, and a test checks every entry against the OpenAPI contract (D-282).

Every response carries ``X-Request-ID``: the caller's value when it is a short safe token, otherwise a new UUID; it
is logged with the route and status (D-280). ``accepted`` is never shown as ``applied`` (D-031).

Every request opens its own read-only connection (``mode=ro``), so the API never writes the platform database
and never competes with the single writer (D-042). The server listens only on the container's private networks
(never published, compose.yaml). ``AI_CORE_API_TOKEN`` is required as a bearer token; the service refuses every
request with 503 when it is not configured (``require_token``, re-audit R-07), unless explicitly opted out.
"""
from __future__ import annotations

import hmac
import json
import logging
import re
import sqlite3
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Callable, Optional
from urllib.parse import parse_qs, urlsplit

from ai_core import detection
from ai_core.persistence.redact import redact_event
from ai_core.reports.service import redact_command

log = logging.getLogger("ai_core.api")

API_VERSION = "cdp-ai-core-api-v1"
SID_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")
REPORT_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
MAX_LIMIT = 1000
EXAMPLES_PER_TECHNIQUE, EXAMPLE_CHARS = 2, 400     # D-428: overview examples (the dashboard shortens them further)
RID_RE = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")
ROUTES = (("GET", "/api/v1/health"), ("GET", "/api/v1/status"), ("GET", "/api/v1/sessions"),
          ("GET", "/api/v1/sessions/{session_id}"), ("GET", "/api/v1/sessions/{session_id}/decisions"),
          ("GET", "/api/v1/sessions/{session_id}/status"), ("GET", "/api/v1/sessions/{session_id}/events"),
          ("GET", "/api/v1/predictions"), ("GET", "/api/v1/detections"), ("GET", "/api/v1/action-results"), ("GET", "/api/v1/containments"),
          ("GET", "/api/v1/reports"), ("GET", "/api/v1/reports/{report_id}/download"),
          ("GET", "/api/v1/agent/status"), ("GET", "/api/v1/agent/transitions"), ("GET", "/api/v1/agent/learning"))
DECISION_SQL = (
    "SELECT d.decision_id, d.step_id, d.session_id, d.kind, d.mode, d.policy, d.state_version, d.state_id, "
    "d.features_json AS features, d.derivation_json AS derivation, d.permitted_json AS permitted, d.switch_allowed, "
    "d.selected_action, d.explored, d.epsilon, d.q_values_json AS q_values, d.submitted, d.target_profile, "
    "d.qtable_sha256, d.config_sha256, d.committed_at, d.decided_at, d.applied_at, d.effect_event_at, "
    "d.first_command_at, r.status AS result_status, r.result_code, r.result_json, t.reward, "
    "t.components_json AS reward_components, t.reason_codes_json AS reward_reason_codes, t.closed_by "
    "FROM adaptive_decisions d LEFT JOIN action_results r ON r.decision_id = d.decision_id "
    "LEFT JOIN adaptive_transitions t ON t.decision_id = d.decision_id WHERE d.session_id=? "
    "ORDER BY d.decided_at, d.rowid")


def known_route(method: str, path: str) -> bool:
    parts = [p for p in path.split("/") if p]
    for m, template in ROUTES:
        tpl = [p for p in template.split("/") if p]
        if m == method and len(tpl) == len(parts) and all(a[0] == "{" or a == b for a, b in zip(tpl, parts)):
            return True
    return False


def _ro(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True, timeout=5)
    conn.row_factory = sqlite3.Row
    return conn


def _rows(conn, sql: str, args=()) -> list:
    return [dict(r) for r in conn.execute(sql, args)]


def _json_fields(rows: list, *fields) -> list:
    for r in rows:
        for f in fields:
            if isinstance(r.get(f), str):
                try:
                    r[f] = json.loads(r[f])
                except ValueError:
                    pass
    return rows


class ApiContext:
    """What the handler needs: the database paths and a live-status provider (pipeline, router, controller)."""

    def __init__(self, database_path, *, report_dir=None, guard_db_path=None, token: Optional[str] = None,
                 status_provider: Callable[[], dict] = dict, require_token: bool = False):
        self.database_path = Path(database_path)
        self.report_dir = Path(report_dir) if report_dir else None
        self.guard_db_path = Path(guard_db_path) if guard_db_path else None
        self.token = token or None
        self.status_provider = status_provider
        # Re-audit R-07 (D-191): the service requires a token; without one every request is refused (fail closed).
        self.require_token = bool(require_token)

    # ---- queries ------------------------------------------------------------------------------------
    def containment_of(self, session_id: str) -> Optional[dict]:
        """The Safety Guard's record for one session (read-only), or None. Re-audit R-06 (D-187)."""
        if not self.guard_db_path or not self.guard_db_path.is_file():
            return None
        try:
            with _ro(self.guard_db_path) as g:
                rows = _rows(g, "SELECT * FROM containment_events WHERE session_id=? ORDER BY seq DESC LIMIT 1",
                             (session_id,))
        except sqlite3.Error:
            return None
        return _json_fields(rows, "detail_json")[0] if rows else None

    def contained(self) -> dict:
        """session_id -> latest containment record, from the Safety Guard's own store (read-only)."""
        if not self.guard_db_path or not self.guard_db_path.is_file():
            return {}
        try:
            with _ro(self.guard_db_path) as g:
                rows = _rows(g, "SELECT * FROM containment_events ORDER BY seq")
        except sqlite3.Error:
            return {}
        out = {}
        for r in _json_fields(rows, "detail_json"):
            if r.get("session_id"):
                out[r["session_id"]] = r
        return out

    def summary(self, s: dict, contained: dict) -> dict:
        status = s["status"]
        if s["session_id"] in contained and contained[s["session_id"]].get("mode") == "enforce":
            status = "contained"
        elif status == "closed" and s.get("closure_reason") == "inferred_timeout":
            status = "timed_out"
        return {"session_id": s["session_id"], "source_ip": s.get("source_ip"), "started_at": s.get("started_at_utc"),
                "ended_at": s.get("closed_at_utc"), "command_count": s.get("command_count") or 0, "status": status,
                "store_status": s["status"], "closure_reason": s.get("closure_reason"),
                "last_activity_at": s.get("last_activity_at_utc"), "event_count": s.get("event_count"),
                "has_downloads": s.get("has_downloads"), "download_count": s.get("download_count")}


class Handler(BaseHTTPRequestHandler):
    server_version = "cdp-ai-core"
    protocol_version = "HTTP/1.1"
    ctx: ApiContext = None  # set by make_server

    request_id = None

    def log_message(self, fmt, *args):  # no request lines with query strings in the logs
        pass

    def _send(self, status: int, payload, content_type: str = "application/json", extra=None) -> None:
        data = payload if isinstance(payload, bytes) else json.dumps(payload, sort_keys=True, default=str).encode()
        log.info("api_request request_id=%s method=%s path=%s status=%d", self.request_id, self.command,
                 urlsplit(self.path).path, status)
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("X-Request-ID", self.request_id or "")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def _authorized(self) -> bool:
        if not self.ctx.token:
            return True
        got = self.headers.get("Authorization", "")
        return hmac.compare_digest(got.encode(), ("Bearer " + self.ctx.token).encode())

    def do_GET(self):  # noqa: C901 - one route per branch
        got = self.headers.get("X-Request-ID", "")
        self.request_id = got if RID_RE.match(got) else str(uuid.uuid4())
        if self.ctx.require_token and not self.ctx.token:
            return self._send(503, {"error": "api_token_not_configured"})
        if not self._authorized():
            return self._send(401, {"error": "unauthorized"})
        url = urlsplit(self.path)
        q = {k: v[-1] for k, v in parse_qs(url.query).items()}
        parts = [p for p in url.path.split("/") if p]
        try:
            if not known_route("GET", url.path):
                return self._send(404, {"error": "not_found"})
            route = parts[2:]
            if route == ["health"]:
                st = self.ctx.status_provider()
                mode = st.get("classifier_mode") or "unavailable"
                return self._send(200, {"status": "ok" if mode == "distilbert" else "degraded",
                                        "classifier_mode": mode, "api_version": API_VERSION})
            with _ro(self.ctx.database_path) as conn:
                return self._route(conn, route, q)
        except sqlite3.Error as e:
            log.error("api_db_error category=%s", type(e).__name__)
            return self._send(503, {"error": "database_unavailable"})
        except (ValueError, KeyError) as e:
            return self._send(400, {"error": "bad_request", "detail": type(e).__name__})

    def _limit(self, q) -> int:
        return max(1, min(MAX_LIMIT, int(q.get("limit", "200"))))

    def _route(self, conn, route, q):  # noqa: C901
        ctx = self.ctx
        if route == ["status"]:
            st = dict(ctx.status_provider())
            active = conn.execute("SELECT COUNT(*) FROM sessions WHERE status='active'").fetchone()[0]
            st.update({"active_sessions": active, "ai_core_status": "ok", "api_version": API_VERSION,
                       "sessions_total": conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0],
                       "contained_sessions": sum(1 for r in ctx.contained().values() if r.get("mode") == "enforce")})
            return self._send(200, st)
        if route == ["sessions"]:
            want = q.get("status", "all")
            if want not in ("active", "closed", "contained", "timed_out", "all"):
                raise ValueError("status")
            contained = ctx.contained()
            rows = _rows(conn, "SELECT * FROM sessions ORDER BY COALESCE(last_activity_at_utc, '') DESC LIMIT ?",
                         (MAX_LIMIT * 10,))
            items = [ctx.summary(r, contained) for r in rows]
            if want != "all":
                items = [i for i in items if i["status"] == want or (want == "closed" and i["store_status"] == "closed")]
            return self._send(200, {"items": items[: self._limit(q)]})
        if len(route) >= 2 and route[0] == "sessions":
            sid = route[1]
            if not SID_RE.match(sid):
                raise ValueError("session_id")
            row = conn.execute("SELECT * FROM sessions WHERE session_id=?", (sid,)).fetchone()
            if row is None:
                return self._send(404, {"error": "not_found"})
            if route[2:] == ["decisions"]:
                return self._send(200, {"items": self._decisions(conn, sid)})
            if route[2:] == ["status"]:
                # Re-audit R-02/R-06 (D-186, D-187): a small, bounded answer for the controller's status check, whatever
                # the session's size; "contained" means an enforce-mode Safety Guard record exists.
                rec = ctx.containment_of(sid)
                contained = bool(rec) and rec.get("mode") == "enforce"
                summary = ctx.summary(dict(row), {sid: rec} if rec else {})
                return self._send(200, {"session_id": sid, "store_status": row["status"], "status": summary["status"],
                                        "closure_reason": row["closure_reason"], "contained": contained,
                                        "containment_mode": rec.get("mode") if rec else None})
            if route[2:] == ["events"]:
                evs = _rows(conn, "SELECT event_uid, source_event_type, timestamp_utc, raw_event FROM events "
                                  "WHERE session_id=? ORDER BY timestamp_us, file_seq, byte_offset_start LIMIT ?",
                            (sid, self._limit(q)))
                for e in evs:
                    e["raw_event"] = redact_event(json.loads(e["raw_event"]))
                return self._send(200, {"items": evs})
            if route[2:]:
                return self._send(404, {"error": "not_found"})
            contained = ctx.contained()
            detail = ctx.summary(dict(row), contained)
            commands = [r["command_text"] for r in conn.execute(
                "SELECT command_text FROM commands WHERE session_id=? ORDER BY timestamp_us, file_seq, "
                "byte_offset_start", (sid,))]
            predictions = _json_fields(_rows(conn, "SELECT classification_id, command_count, trigger, method, "
                                                   "status, predicted_labels, token_count, truncated, created_at "
                                                   "FROM predictions WHERE session_id=? ORDER BY created_at",
                                             (sid,)), "predicted_labels")
            found = detection.detect(commands)                   # D-425: computed on read, for people only
            for pr in predictions:                               # D-428: what the rules had found at each step
                pr["rule_labels"] = detection.labels_at(found, commands, pr.get("command_count"))
            latest = predictions[-1] if predictions else {}
            detail.update({
                "full_session": row["full_session"], "full_session_rule": row["full_session_rule"],
                "commands": commands,
                "predictions": predictions,
                "detections": found,
                "intent": detection.fuse(latest.get("predicted_labels"), found["labels"], method=latest.get("method")),
                "decisions": self._decisions(conn, sid),
                "containment": contained.get(sid),
                "report": next(iter(_rows(conn, "SELECT report_id, created_at, content_sha256 FROM reports "
                                                "WHERE session_id=? AND status='ready'", (sid,))), None)})
            return self._send(200, detail)
        if route == ["detections"]:
            # D-425: per-session technique summaries for the newest sessions, computed from stored commands on read
            sids = [r["session_id"] for r in conn.execute(
                "SELECT session_id FROM sessions ORDER BY COALESCE(last_activity_at_utc, '') DESC LIMIT ?",
                (self._limit(q),))]
            cmds = {s: [] for s in sids}
            for i in range(0, len(sids), 500):
                part = sids[i:i + 500]
                for r in conn.execute("SELECT session_id, command_text FROM commands WHERE session_id IN (%s) "
                                      "ORDER BY session_id, timestamp_us, file_seq, byte_offset_start"
                                      % ",".join("?" * len(part)), part):
                    cmds[r["session_id"]].append(r["command_text"])
            cat = detection.default()
            items, examples = [], {}
            for sx in sids:
                found = detection.detect(cmds[sx], cat)
                items.append(dict(detection.summary(found), session_id=sx))
                # D-428: up to EXAMPLES_PER_TECHNIQUE distinct commands per technique, newest sessions first, with the
                # report's password masking (this list mixes sessions on the overview)
                for d in found["detections"]:
                    have = examples.setdefault(d["technique"], [])
                    for n in d["commands"]:
                        if len(have) >= EXAMPLES_PER_TECHNIQUE:
                            break
                        text = redact_command(cmds[sx][n - 1][:EXAMPLE_CHARS])
                        if all(e["text"] != text for e in have):
                            have.append({"session_id": sx, "n": n, "text": text})
            return self._send(200, {"version": cat.version,
                                    "technique_names": detection.technique_names(cat),
                                    "technique_examples": examples, "items": items})
        if route == ["predictions"]:
            sid = q.get("session_id")
            sql = "SELECT * FROM predictions" + (" WHERE session_id=?" if sid else "") + " ORDER BY created_at DESC LIMIT ?"
            rows = _rows(conn, sql, ((sid,) if sid else ()) + (self._limit(q),))
            return self._send(200, {"items": _json_fields(rows, "predicted_labels", "result_json")})
        if route == ["agent", "status"]:
            st = ctx.status_provider()
            agent = dict(st.get("agent") or {"mode": st.get("orchestrator_mode", "off")})
            agent["last_checkpoint"] = next(iter(_rows(conn, "SELECT * FROM agent_checkpoints ORDER BY checkpoint_id "
                                                             "DESC LIMIT 1")), None)
            agent["decisions_total"] = conn.execute("SELECT COUNT(*) FROM adaptive_decisions").fetchone()[0]
            agent["transitions_total"] = conn.execute("SELECT COUNT(*) FROM adaptive_transitions").fetchone()[0]
            return self._send(200, agent)
        if route == ["agent", "transitions"]:
            sid = q.get("session_id")
            if sid is not None and not SID_RE.match(sid):
                raise ValueError("session_id")
            sql = ("SELECT * FROM adaptive_transitions" + (" WHERE session_id=?" if sid else "")
                   + " ORDER BY created_at DESC, rowid DESC LIMIT ?")
            rows = _rows(conn, sql, ((sid,) if sid else ()) + (self._limit(q),))
            return self._send(200, {"items": _json_fields(rows, "components_json", "reason_codes_json")})
        if route == ["agent", "learning"]:
            return self._send(200, self._learning(conn, self._limit(q)))
        if route == ["action-results"]:
            rows = _rows(conn, "SELECT * FROM action_results ORDER BY recorded_at DESC LIMIT ?", (self._limit(q),))
            return self._send(200, {"items": _json_fields(rows, "result_json")})
        if route == ["containments"]:
            return self._send(200, {"items": list(ctx.contained().values())})
        if route == ["reports"]:
            # D-369: the default lists ready reports with the Phase 16 shape; ?status=pending|failed|all adds the lifecycle columns
            want = q.get("status", "ready")
            if want not in ("ready", "pending", "failed", "all"):
                raise ValueError("status")
            cols = "report_id, session_id, content_sha256, stix_sha256, pdf_sha256, created_at" + (
                "" if want == "ready" else ", status, error, attempts, generated_at")
            rows = _rows(conn, f"SELECT {cols} FROM reports" + ("" if want == "all" else " WHERE status=?")
                         + " ORDER BY created_at DESC LIMIT ?", (() if want == "all" else (want,)) + (self._limit(q),))
            return self._send(200, {"items": rows})
        if len(route) == 3 and route[0] == "reports" and route[2] == "download":
            rid, fmt = route[1], q.get("format")
            if not REPORT_RE.match(rid) or fmt not in ("pdf", "stix") or ctx.report_dir is None:
                raise ValueError("report")
            row = conn.execute("SELECT * FROM reports WHERE report_id=?", (rid,)).fetchone()
            if row is None:
                return self._send(404, {"error": "not_found"})
            if row["status"] != "ready":
                return self._send(404, {"error": "report_not_ready", "status": row["status"]})
            path = ctx.report_dir / Path(row["pdf_path" if fmt == "pdf" else "stix_path"]).name
            if not path.is_file():
                return self._send(404, {"error": "file_missing"})
            ctype = "application/pdf" if fmt == "pdf" else "application/stix+json;version=2.1"
            return self._send(200, path.read_bytes(), ctype,
                              {"Content-Disposition": f'attachment; filename="{path.name}"'})
        return self._send(404, {"error": "not_found"})

    def _decisions(self, conn, sid: str) -> list:
        rows = _json_fields(_rows(conn, DECISION_SQL, (sid,)), "features", "derivation", "permitted", "q_values",
                            "result_json", "reward_components", "reward_reason_codes")
        for r in rows:
            # ActionStatus shape (openapi): only a final controller result gives a status beyond accepted (D-031)
            r["status"] = r["result_status"] or ("accepted" if r["submitted"] else "not_submitted")
            # RL_ADAPTIVE_AGENT §4: applied -> the selected action; not submitted or not applied -> No-op; pending -> unknown
            r["executed_action"] = (r["selected_action"] if r["result_status"] == "applied" else
                                    None if r["submitted"] and r["result_status"] is None else 0)
            r.update(policy_id=r["policy"], table_action=r["selected_action"], created_at=r["decided_at"])  # Phase 16 keys
        return rows

    def _learning(self, conn, limit: int) -> dict:
        """Aggregates per episode (session) over the recorded transitions (act-learn only), newest first."""
        episodes = _rows(conn, "SELECT session_id, COUNT(*) AS transitions, SUM(reward) AS reward_total, "
                               "AVG(reward) AS reward_mean, MAX(terminal) AS ended, MAX(terminal_reason) AS terminal_reason,"
                               " MIN(created_at) AS first_update_at, MAX(created_at) AS last_update_at, "
                               "MAX(updates) AS updates_after FROM adaptive_transitions GROUP BY session_id "
                               "ORDER BY last_update_at DESC LIMIT ?", (limit,))
        sums = {e["session_id"]: {} for e in episodes}
        if sums:
            marks = ",".join("?" * len(sums))
            for sid, comps in conn.execute(f"SELECT session_id, components_json FROM adaptive_transitions "
                                           f"WHERE session_id IN ({marks})", tuple(sums)):
                for k, v in json.loads(comps).items():
                    sums[sid][k] = sums[sid].get(k, 0) + v
        for e in episodes:
            e["reward_components"] = sums[e["session_id"]]
        tot = conn.execute("SELECT COUNT(DISTINCT session_id), COUNT(*), COALESCE(SUM(reward), 0) "
                           "FROM adaptive_transitions").fetchone()
        executed = {str(a): n for a, n in conn.execute("SELECT executed_action, COUNT(*) FROM adaptive_transitions "
                                                         "GROUP BY executed_action ORDER BY executed_action")}
        return {"episodes": episodes, "totals": {"episodes": tot[0], "transitions": tot[1], "reward_total": tot[2],
                                                 "executed_actions": executed}}


def make_server(ctx: ApiContext, host: str = "0.0.0.0", port: int = 8000) -> ThreadingHTTPServer:
    handler = type("BoundHandler", (Handler,), {"ctx": ctx})
    srv = ThreadingHTTPServer((host, port), handler)
    srv.daemon_threads = True
    return srv


def serve_in_thread(ctx: ApiContext, host: str = "0.0.0.0", port: int = 8000):
    srv = make_server(ctx, host, port)
    t = threading.Thread(target=srv.serve_forever, name="ai-core-api", daemon=True)
    t.start()
    return srv, t
