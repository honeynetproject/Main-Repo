"""Phase 13: where the controller learns whether a session is still active.

The controller fails closed: an unknown session, an unknown status value, or a source that raises
means the request is rejected. The SQLite source reads the Phase 7 ``sessions`` table (one
writer, ``ai_core.ingest``) strictly read-only.
"""
from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Dict, Mapping, Optional, Protocol, runtime_checkable

SESSION_ACTIVE = "active"
SESSION_CLOSED = "closed"
SESSION_STATUSES = (SESSION_ACTIVE, SESSION_CLOSED)       # Phase 7 values (sessions.manager)


class SessionStatusError(RuntimeError):
    """The status source could not answer; the controller rejects the request."""


@runtime_checkable
class SessionStatusSource(Protocol):
    def status(self, session_id: str) -> Optional[str]: ...


class StaticSessionStatus:
    """A fixed mapping (tests and offline runs)."""

    def __init__(self, statuses: Optional[Mapping[str, str]] = None):
        self._statuses: Dict[str, str] = dict(statuses or {})

    def set(self, session_id: str, status: Optional[str]) -> None:
        if status is None:
            self._statuses.pop(session_id, None)
        else:
            self._statuses[session_id] = status

    def status(self, session_id: str) -> Optional[str]:
        return self._statuses.get(session_id)


class SQLiteSessionStatus:
    """Reads ``sessions.status`` from the Phase 7 database, read-only, one short connection per call."""

    def __init__(self, database_path):
        self._path = Path(database_path)

    def status(self, session_id: str) -> Optional[str]:
        if not isinstance(session_id, str) or not session_id:
            return None
        if not self._path.is_file():
            raise SessionStatusError(f"session database not found: {self._path}")
        uri = self._path.resolve().as_uri() + "?mode=ro"
        try:
            conn = sqlite3.connect(uri, uri=True, timeout=1.0)
        except sqlite3.Error as e:
            raise SessionStatusError(f"cannot open the session database: {e}") from None
        try:
            row = conn.execute("SELECT status FROM sessions WHERE session_id=?", (session_id,)).fetchone()
        except sqlite3.Error as e:
            raise SessionStatusError(f"session status query failed: {e}") from None
        finally:
            conn.close()
        return None if row is None else row[0]
