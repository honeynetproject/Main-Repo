"""Credential redaction for read projections (audit F-18).

The raw Cowrie log is the evidence source and the database keeps the complete raw event (D-040,
D-053). Everything that leaves AI Core through a read API, a report or the dashboard goes through
``redact_event`` first, so passwords typed by attackers are never exposed beyond the VM."""
from __future__ import annotations

from typing import Any, Mapping

REDACTED = "REDACTED"
SECRET_FIELDS = ("password", "passwd", "key", "fingerprint_private")


def redact_event(event: Mapping[str, Any]) -> dict:
    """A copy of one Cowrie event with every credential field replaced by ``REDACTED``."""
    out = dict(event)
    for name in SECRET_FIELDS:
        if name in out and out[name] not in (None, ""):
            out[name] = REDACTED
    return out
