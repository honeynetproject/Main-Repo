"""Phase 17 test world: a synthetic platform database and Safety Guard store (the Phase 16 seed) with the contained
sessions closed, plus a mini world built from explicit events. Everything is synthetic; no raw Cowrie log is used."""
from __future__ import annotations

import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path

from ai_core.normalizer.follower import LogFollower
from ai_core.persistence import connect, init_schema
from ai_core.reports.service import ReportService
from tests import phase16_helpers as H
from tests.conftest import line, make_event

CLOSED_A = datetime(2026, 12, 1, 10, 0, 40, tzinfo=timezone.utc)      # the seeded session A closes at this time


def at(seconds: float, base: datetime = CLOSED_A) -> str:
    return (base + timedelta(seconds=seconds)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def seed_world(tmp: Path) -> Path:
    """The Phase 16 seed, with the contained sessions C and E closed at their last activity."""
    ctx = H.seed(tmp)
    conn = connect(tmp / "platform.sqlite3")
    conn.execute("DELETE FROM reports")
    conn.execute("UPDATE sessions SET status='closed', closure_reason='cowrie.session.closed', "
                 "closed_at_utc=last_activity_at_utc WHERE session_id IN (?,?)", (H.C, H.E))
    conn.close()
    del ctx
    return tmp


def copy_world(base: Path, dest: Path):
    """A private copy of a seeded world: (connection, guard lookup)."""
    shutil.copytree(base, dest)
    (dest / "reports").mkdir(exist_ok=True)
    for f in (dest / "reports").glob("*"):
        f.unlink()
    from ai_core.api.server import ApiContext
    ctx = ApiContext(dest / "platform.sqlite3", report_dir=dest / "reports", guard_db_path=dest / "guard.sqlite3")
    return connect(dest / "platform.sqlite3"), ctx.containment_of


def service(conn, report_dir, lookup=lambda sid: None, now=lambda: at(3600), **kw) -> ReportService:
    return ReportService(conn, report_dir, containment_lookup=lookup, clock=now, **kw)


def mini_world(tmp: Path, events: list):
    """A database built from explicit events by the real follower."""
    tmp.mkdir(parents=True, exist_ok=True)
    (tmp / "cowrie.json").write_bytes(b"".join(line(e) for e in events))
    conn = connect(tmp / "platform.sqlite3")
    init_schema(conn)
    LogFollower(conn, tmp / "cowrie.json").replay()
    return conn


def pending(**kw) -> dict:
    rec = {"trigger_id": "T-EGRESS", "origin": "rule", "mode": "enforce", "block_status": "pending",
           "disconnect_status": "pending", "verified": 0, "created_at": at(2), "completed_at": None,
           "detail_json": {"reason": "egress tool use"}}
    rec.update(kw)
    return rec


__all__ = ["H", "at", "seed_world", "copy_world", "service", "mini_world", "pending", "make_event", "CLOSED_A"]
