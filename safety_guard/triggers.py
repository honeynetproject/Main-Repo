"""Hard containment rules over normalized Cowrie events (D-185). Deterministic; reads only the guard's own store.

* ``T-PF`` port forwarding: any ``cowrie.direct-tcpip.*`` event in the session (an attempt to use the honeypot as a
  relay or tunnel);
* ``T-CF`` connection flood: at least ``count`` authenticated connections (``cowrie.login.success``) from the session's
  source IP within ``window_s`` seconds ending at the session's latest event. Brute force (failed logins, connections
  that never authenticate) never counts (R-13, D-290, owner's choice OT-15 (a));
* ``T-CMD`` command flood: at least ``per_minute`` commands from the session inside any 60-second window;
* ``T-BL`` operator blocklist: the source IP is inside a configured blocklist network.

Each trigger carries the ``event_uid`` values that prove it. No classifier output and no RL state is read.
"""
from __future__ import annotations

import ipaddress
from dataclasses import dataclass, field
from typing import Iterable, List, Tuple

from .config import GuardConfig

PORT_FORWARD_PREFIX = "cowrie.direct-tcpip."
FLOOD_EVENT = "cowrie.login.success"      # D-290: only connections that authenticate count towards T-CF
MAX_EVIDENCE = 20


@dataclass(frozen=True)
class Trigger:
    session_id: str
    source_ip: str
    trigger_id: str
    evidence_event_uids: Tuple[str, ...] = field(default=())
    detail: str = ""


def _ip_of(conn, sid: str):
    row = conn.execute("SELECT source_ip FROM sessions WHERE session_id=?", (sid,)).fetchone()
    return row[0] if row else None


def evaluate(conn, session_ids: Iterable[str], cfg: GuardConfig) -> List[Trigger]:
    out: List[Trigger] = []
    for sid in sorted(set(session_ids)):
        ip = _ip_of(conn, sid)
        if not ip:
            continue
        hit = _first_hit(conn, sid, ip, cfg)
        if hit is not None:
            out.append(hit)
    return out


def _first_hit(conn, sid: str, ip: str, cfg: GuardConfig):
    applied = "session_id=? AND orphan_reason IS NULL"
    if cfg.port_forward_enabled:
        rows = conn.execute(f"SELECT event_uid FROM events WHERE {applied} AND source_event_type LIKE ? "
                            "ORDER BY timestamp_us LIMIT ?", (sid, PORT_FORWARD_PREFIX + "%", MAX_EVIDENCE)).fetchall()
        if rows:
            return Trigger(sid, ip, "T-PF", tuple(r[0] for r in rows), "port forwarding attempted")
    try:
        addr = ipaddress.ip_address(ip)
        if any(addr in n for n in cfg.blocklist):
            first = conn.execute(f"SELECT event_uid FROM events WHERE {applied} ORDER BY timestamp_us LIMIT 1",
                                 (sid,)).fetchone()
            return Trigger(sid, ip, "T-BL", (first[0],) if first else (), "source on the operator blocklist")
    except ValueError:
        pass
    last = conn.execute(f"SELECT MAX(timestamp_us) FROM events WHERE {applied}", (sid,)).fetchone()[0]
    if last is not None:
        lo = last - cfg.connection_flood_window_s * 1_000_000
        rows = conn.execute("SELECT event_uid FROM events WHERE source_ip=? AND source_event_type=? "
                            "AND orphan_reason IS NULL AND timestamp_us BETWEEN ? AND ? ORDER BY timestamp_us",
                            (ip, FLOOD_EVENT, lo, last)).fetchall()
        if len(rows) >= cfg.connection_flood_count:
            return Trigger(sid, ip, "T-CF", tuple(r[0] for r in rows[-MAX_EVIDENCE:]),
                           f"{len(rows)} authenticated connections in {cfg.connection_flood_window_s} s")
    times = [r[0] for r in conn.execute("SELECT timestamp_us FROM commands WHERE session_id=? ORDER BY timestamp_us",
                                        (sid,))]
    n = cfg.command_flood_per_minute
    for i in range(len(times) - n + 1):
        if times[i + n - 1] - times[i] < 60_000_000:
            uids = conn.execute("SELECT event_uid FROM commands WHERE session_id=? AND timestamp_us BETWEEN ? AND ? "
                                "ORDER BY timestamp_us LIMIT ?", (sid, times[i], times[i + n - 1], MAX_EVIDENCE)).fetchall()
            return Trigger(sid, ip, "T-CMD", tuple(r[0] for r in uids), f"{n} commands within 60 s")
    return None
