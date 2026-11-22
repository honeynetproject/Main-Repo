"""Phase 13: where the controller learns whether a session is still active.

The controller fails closed: an unknown session, an unknown status value, or a source that raises
means the request is rejected. The SQLite source reads the Phase 7 ``sessions`` table (one
writer, ``ai_core.ingest``) strictly read-only.
"""
from __future__ import annotations

import json
from contextvars import ContextVar
import sqlite3
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import quote
from typing import Dict, Mapping, Optional, Protocol, runtime_checkable

SESSION_ACTIVE = "active"
SESSION_CLOSED = "closed"
SESSION_STATUSES = (SESSION_ACTIVE, SESSION_CLOSED)       # Phase 7 values (sessions.manager)
# Re-audit R-06 (D-187): an active session the Safety Guard has contained (enforce mode). The controller rejects it:
# playbook Phase 13 step 2 and Phase 14 step 6 (new deception actions are denied once a session is contained).
SESSION_CONTAINED = "contained"
MAX_STATUS_BYTES = 65536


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


# Phase 15 v2 (D-280): the request ID of the controller request being processed, set by the service's worker and sent
# with the status lookups it makes, so AI Core's log carries the same ID.
REQUEST_ID: ContextVar[Optional[str]] = ContextVar("cdp_request_id", default=None)
STATUS_RETRIES = 1                      # transport errors only (a read; D-280)


class HttpSessionStatus:
    """Reads a session's status from the AI Core read API (``GET /api/v1/sessions/{id}/status``): the controller
    container never opens AI Core's database (D-043, audit F-03). 404 means unknown; any other failure raises
    ``SessionStatusError`` (the controller then rejects the request: fail closed).

    Re-audit R-02 (D-186): the dedicated status route answers a few hundred bytes whatever the session's size; the
    full session detail (commands, predictions, decisions) used before could exceed the read limit for long sessions
    and every action for them was rejected. A reply larger than ``MAX_STATUS_BYTES`` is an explicit error, never a
    truncated parse. Re-audit R-06 (D-187): an active session with an enforce-mode containment is ``contained``."""

    def __init__(self, base_url: str, *, token: Optional[str] = None, timeout_s: float = 2.0):
        self._base = base_url.rstrip("/")
        self._token = token or None
        self._timeout = float(timeout_s)

    def status(self, session_id: str) -> Optional[str]:
        if not isinstance(session_id, str) or not session_id:
            return None
        req = urllib.request.Request(f"{self._base}/api/v1/sessions/{quote(session_id, safe='')}/status")
        if self._token:
            req.add_header("Authorization", "Bearer " + self._token)
        if REQUEST_ID.get():
            req.add_header("X-Request-ID", REQUEST_ID.get())
        for attempt in range(STATUS_RETRIES + 1):
            try:
                with urllib.request.urlopen(req, timeout=self._timeout) as resp:
                    raw = resp.read(MAX_STATUS_BYTES + 1)
                break
            except urllib.error.HTTPError as e:
                if e.code == 404:
                    return None
                raise SessionStatusError(f"AI Core answered {e.code}") from None
            except OSError as e:
                if attempt == STATUS_RETRIES:
                    raise SessionStatusError(f"AI Core unreachable: {type(e).__name__}") from None
        if len(raw) > MAX_STATUS_BYTES:
            raise SessionStatusError("AI Core status reply too large")
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise SessionStatusError("AI Core returned an unreadable status") from None
        value = payload.get("store_status") if isinstance(payload, dict) else None
        if not isinstance(value, str):
            raise SessionStatusError("AI Core returned no session status")
        if value == SESSION_ACTIVE and payload.get("contained") is True:
            return SESSION_CONTAINED
        return value
