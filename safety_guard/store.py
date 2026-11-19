"""The Safety Guard's containment records (SQLite, its own file; D-031/D-036: each result recorded separately).

``containment_events`` is read by the AI Core API (read-only) for the dashboard and the incident reports."""
from __future__ import annotations

import json
import os
import sqlite3
import threading
from pathlib import Path
from typing import List, Optional

DDL = """
CREATE TABLE IF NOT EXISTS containment_events (
    seq                INTEGER PRIMARY KEY AUTOINCREMENT,
    request_id         TEXT NOT NULL UNIQUE,
    session_id         TEXT NOT NULL UNIQUE,
    source_ip          TEXT NOT NULL,
    trigger_id         TEXT NOT NULL,
    origin             TEXT NOT NULL,
    mode               TEXT NOT NULL,
    block_status       TEXT NOT NULL,
    disconnect_status  TEXT NOT NULL,
    verified           INTEGER NOT NULL,
    evidence_json      TEXT NOT NULL,
    detail_json        TEXT NOT NULL,
    created_at         TEXT NOT NULL,
    completed_at       TEXT
);
"""


class GuardStore:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if not self.path.exists():
            os.close(os.open(self.path, os.O_RDWR | os.O_CREAT, 0o640))
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(str(self.path), isolation_level=None, timeout=30, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=FULL")
        self._conn.executescript(DDL)

    def has_session(self, session_id: str) -> bool:
        with self._lock:
            return self._conn.execute("SELECT 1 FROM containment_events WHERE session_id=?",
                                      (session_id,)).fetchone() is not None

    def record(self, row: dict) -> bool:
        """Insert a new containment record; False if the session already has one."""
        with self._lock:
            cur = self._conn.execute(
                "INSERT OR IGNORE INTO containment_events(request_id, session_id, source_ip, trigger_id, origin, mode, "
                "block_status, disconnect_status, verified, evidence_json, detail_json, created_at, completed_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (row["request_id"], row["session_id"], row["source_ip"], row["trigger_id"], row["origin"], row["mode"],
                 row["block_status"], row["disconnect_status"], int(row["verified"]),
                 json.dumps(list(row.get("evidence_event_uids", []))), json.dumps(row.get("detail", {}), sort_keys=True),
                 row["created_at"], row.get("completed_at")))
            return cur.rowcount == 1

    def update(self, session_id: str, **fields) -> None:
        cols = {k: (json.dumps(v, sort_keys=True) if k == "detail_json" else (int(v) if k == "verified" else v))
                for k, v in fields.items()}
        sets = ", ".join(f"{k}=?" for k in cols)
        with self._lock:
            self._conn.execute(f"UPDATE containment_events SET {sets} WHERE session_id=?", (*cols.values(), session_id))

    def get(self, session_id: str) -> Optional[dict]:
        with self._lock:
            row = self._conn.execute("SELECT * FROM containment_events WHERE session_id=?", (session_id,)).fetchone()
        return dict(row) if row else None

    def all(self, limit: int = 1000) -> List[dict]:
        with self._lock:
            return [dict(r) for r in self._conn.execute("SELECT * FROM containment_events ORDER BY seq DESC LIMIT ?",
                                                        (limit,))]
