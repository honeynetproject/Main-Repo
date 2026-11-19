"""Credential redaction for read projections (audit F-18; re-audit R-03, D-188).

The raw Cowrie log is the evidence source and the database keeps the complete raw event (D-040,
D-053). Everything that leaves AI Core through a read API, a report or the dashboard goes through
``redact_event`` first, so passwords typed by attackers are never exposed beyond the VM.

Two rules:

* every credential field (``SECRET_FIELDS``) is replaced by ``REDACTED``;
* Cowrie repeats the password inside the human-readable ``message`` of its login events
  (``login attempt [root/<password>] succeeded``). For any event that is a login event or carries a
  password field, the bracketed ``user/password`` part of ``message`` becomes ``user/REDACTED``, and any
  remaining literal copy of the password in ``message`` is replaced too (re-audit R-03).
"""
from __future__ import annotations

import re
from typing import Any, Mapping

REDACTED = "REDACTED"
SECRET_FIELDS = ("password", "passwd", "key", "fingerprint_private")
LOGIN_EVENT_PREFIX = "cowrie.login."
# "login attempt [" + "<user>/<password>" + "] <status>"; the password may itself contain "/" or "]", so the body is
# everything up to the LAST "] " that is followed by a single status word at the end of the message.
_LOGIN_MESSAGE = re.compile(r"^(?P<head>.*?login attempt \[)(?P<body>.*)(?P<tail>\]\s+\S+\s*)$", re.S)


def _scrub_login_message(message: str, username: Any, password: Any) -> str:
    m = _LOGIN_MESSAGE.match(message)
    if m:
        body = m.group("body")
        if "/" in body:
            user = username if isinstance(username, str) and body.startswith(username + "/") else body.split("/", 1)[0]
            middle = f"{user}/{REDACTED}"
        else:
            middle = REDACTED
        return f"{m.group('head')}{middle}{m.group('tail')}"
    # an unexpected message format: remove every literal copy of the password instead
    if isinstance(password, str) and password and password != REDACTED and password in message:
        return message.replace(password, REDACTED)
    return message


def redact_event(event: Mapping[str, Any]) -> dict:
    """A copy of one Cowrie event with every credential field, and the password copy inside a login event's
    ``message``, replaced by ``REDACTED``."""
    out = dict(event)
    original_password = event.get("password")
    for name in SECRET_FIELDS:
        if name in out and out[name] not in (None, ""):
            out[name] = REDACTED
    eventid = event.get("eventid")
    is_login = isinstance(eventid, str) and eventid.startswith(LOGIN_EVENT_PREFIX)
    if isinstance(out.get("message"), str) and (is_login or "password" in event):
        out["message"] = _scrub_login_message(out["message"], event.get("username"), original_password)
    return out
