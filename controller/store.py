"""Durable controller state (audit F-10, D-172): SQLite, standard library only.

Holds every final action result (unique idempotency key), each live session's profile state, the
adapter backend instance last seen, and the append-only audit records. ``RLController`` reloads it
at start-up, so a retried request is answered with its stored result after a restart and is never
applied twice (playbook Phase 13 step 7). Closed sessions are deleted from ``session_profiles``.

The file is the controller's own database (``$STATE_DIR/controller/controller.sqlite3`` by
default), never AI Core's platform database, which keeps exactly one writer (D-042). It is created
with mode 0600.
"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
from pathlib import Path
from typing import List, Mapping, Optional

from .audit import encode_record

STORE_SCHEMA_VERSION = "cdp-controller-store-v1"
DEFAULT_STORE_FILE = "controller.sqlite3"

DDL = """
CREATE TABLE IF NOT EXISTS store_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS action_results (
    seq              INTEGER PRIMARY KEY AUTOINCREMENT,
    idempotency_key  TEXT UNIQUE,
    decision_id      TEXT,
    session_id       TEXT,
    status           TEXT NOT NULL,
    result_code      TEXT NOT NULL,
    received_at      TEXT NOT NULL,
    result_json      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_action_results_decision ON action_results(decision_id, seq);
CREATE INDEX IF NOT EXISTS idx_action_results_session ON action_results(session_id, seq);
CREATE TABLE IF NOT EXISTS session_profiles (
    session_id  TEXT PRIMARY KEY,
    state_json  TEXT NOT NULL,
    updated_at  TEXT
);
CREATE TABLE IF NOT EXISTS audit_records (
    seq          INTEGER PRIMARY KEY AUTOINCREMENT,
    record_json  TEXT NOT NULL
);
"""


def default_store_path(env: Optional[Mapping[str, str]] = None) -> Path:
    env = os.environ if env is None else env
    return Path(env.get("STATE_DIR", "data/app/state")) / "controller" / env.get("CONTROLLER_STORE_FILE",
                                                                                 DEFAULT_STORE_FILE)


class SqliteControllerStore:
    """Thread-safe (one connection, one lock); every write is its own committed transaction."""

    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if not self.path.exists():
            os.close(os.open(self.path, os.O_RDWR | os.O_CREAT, 0o600))
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(str(self.path), isolation_level=None, timeout=30, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=FULL")
        self._conn.executescript(DDL)
        self._conn.execute("INSERT OR IGNORE INTO store_meta(key, value) VALUES('schema', ?)", (STORE_SCHEMA_VERSION,))

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # ---- results ----------------------------------------------------------------------------------
    def put_result(self, result: Mapping) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT OR IGNORE INTO action_results(idempotency_key, decision_id, session_id, status, result_code,"
                " received_at, result_json) VALUES(?,?,?,?,?,?,?)",
                (result.get("idempotency_key") if result.get("request_status") != "rejected"
                 or result.get("result_code") != "malformed_request" else None,
                 result.get("decision_id"), result.get("session_id"), result["status"], result["result_code"],
                 result["received_at"], json.dumps(dict(result), sort_keys=True)))

    def _one(self, sql: str, args) -> Optional[dict]:
        with self._lock:
            row = self._conn.execute(sql, args).fetchone()
        return json.loads(row["result_json"]) if row else None

    def get_by_key(self, idempotency_key: str) -> Optional[dict]:
        return self._one("SELECT result_json FROM action_results WHERE idempotency_key=?", (idempotency_key,))

    def get_by_decision(self, decision_id: str) -> Optional[dict]:
        """The first result recorded for this decision (a later ``decision_id_reused`` rejection never replaces it)."""
        return self._one("SELECT result_json FROM action_results WHERE decision_id=? ORDER BY seq LIMIT 1",
                         (decision_id,))

    def results(self, session_id: Optional[str] = None, limit: int = 1000) -> List[dict]:
        with self._lock:
            if session_id is None:
                rows = self._conn.execute("SELECT result_json FROM action_results ORDER BY seq DESC LIMIT ?", (limit,))
            else:
                rows = self._conn.execute("SELECT result_json FROM action_results WHERE session_id=? "
                                          "ORDER BY seq DESC LIMIT ?", (session_id, limit))
            return [json.loads(r["result_json"]) for r in rows]

    # ---- session profile states -------------------------------------------------------------------
    def put_state(self, state: Mapping) -> None:
        with self._lock:
            self._conn.execute("INSERT INTO session_profiles(session_id, state_json, updated_at) VALUES(?,?,?) "
                               "ON CONFLICT(session_id) DO UPDATE SET state_json=excluded.state_json, "
                               "updated_at=excluded.updated_at",
                               (state["session_id"], json.dumps(dict(state), sort_keys=True), state.get("updated_at")))

    def delete_state(self, session_id: str) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM session_profiles WHERE session_id=?", (session_id,))

    def load_states(self) -> List[dict]:
        with self._lock:
            return [json.loads(r["state_json"]) for r in
                    self._conn.execute("SELECT state_json FROM session_profiles ORDER BY session_id")]

    # ---- meta -------------------------------------------------------------------------------------
    def get_meta(self, key: str) -> Optional[str]:
        with self._lock:
            row = self._conn.execute("SELECT value FROM store_meta WHERE key=?", (key,)).fetchone()
        return row["value"] if row else None

    def set_meta(self, key: str, value: str) -> None:
        with self._lock:
            self._conn.execute("INSERT INTO store_meta(key, value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET "
                               "value=excluded.value", (key, value))

    # ---- audit sink (controller.audit.AuditSink) --------------------------------------------------
    def append(self, record: Mapping) -> None:
        line = encode_record(record).rstrip("\n")
        with self._lock:
            self._conn.execute("INSERT INTO audit_records(record_json) VALUES(?)", (line,))

    def audit_records(self, limit: int = 10000) -> List[dict]:
        with self._lock:
            return [json.loads(r["record_json"]) for r in
                    self._conn.execute("SELECT record_json FROM audit_records ORDER BY seq LIMIT ?", (limit,))]
