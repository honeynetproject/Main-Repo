"""Session Manager: idempotent event insertion and deterministic session
snapshots. Sessions are keyed ONLY by Cowrie's session id.

Session aggregates are recomputed from the stored events/commands in a stable
order (timestamp, file generation sequence, byte offset), so late-arriving
events, replays and restarts all converge to the same snapshot.

Audit remediation (2026-11-19):

* **Downloads (F-12).** ``download_count`` counts Cowrie 3.1.5 ``cowrie.session.file_download``
  events that carry a ``url`` (wget/curl/tftp/ftpget network downloads). The same event id without
  ``url`` is Cowrie saving shell-redirection output ("Saved redir contents ...", verified in the lab
  log of 2026-11-17) and is not a download. ``has_downloads`` is ``download_count > 0``.
* **Inferred timeout (F-11, D-056, D-168).** With ``inferred_timeout_s`` set, a session without a
  close event whose last activity lies more than that many seconds before the newest stored event
  (the log's high-water mark, not the wall clock, so replays converge) is ``closed`` with
  ``closure_reason = 'inferred_timeout'`` and ``is_complete = 0``. A later event for the session
  re-opens it on the next recompute. ``close_inferred_sessions`` applies the rule to sessions that
  were not touched by the batch.
* **Incremental full_session (F-22).** ``full_session`` is extended from the stored text instead of
  being rebuilt from every command when that is provably identical (``_try_incremental``); any
  doubt falls back to the full rebuild. Tested for equivalence against ``build_full_session``.
"""
from __future__ import annotations

import hashlib
import json
from typing import Iterable, Optional, Set

from ai_core.normalizer.schemas import NormalizedEvent

from .fullsession import RULE_ID, build_full_session

SESSION_CLOSED_EVENT = "cowrie.session.closed"  # verified in captured Phase 5/6 data
FILE_DOWNLOAD_EVENT = "cowrie.session.file_download"  # verified in the Phase 13 lab log (Cowrie 3.1.5)
CLOSURE_INFERRED_TIMEOUT = "inferred_timeout"   # D-056 / D-168
INCR_STATE_VERSION = "cdp-incr-v1"
_ORDER = "timestamp_us, file_seq, byte_offset_start"
_ORDER_DESC = "timestamp_us DESC, file_seq DESC, byte_offset_start DESC"


def insert_event(conn, ev: NormalizedEvent) -> bool:
    """INSERT OR IGNORE by event_uid. True if newly inserted, False if duplicate."""
    cur = conn.execute(
        "INSERT OR IGNORE INTO events(event_uid,raw_fingerprint,schema_version,uid_version,source,source_event_type,"
        "timestamp_original,timestamp_utc,timestamp_us,session_id,source_ip,username,message,command,is_command_input,"
        "orphan_reason,validation_errors,raw_event,raw_line,log_file_id,file_seq,byte_offset_start,byte_offset_end)"
        " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (ev.event_uid, ev.raw_fingerprint, ev.schema_version, ev.uid_version, ev.source, ev.source_event_type,
         None if ev.timestamp_original is None else str(ev.timestamp_original),
         ev.timestamp_utc, ev.timestamp_us, ev.session_id, ev.source_ip, ev.username, ev.message, ev.command,
         int(ev.is_command_input), ev.orphan_reason,
         json.dumps(ev.validation_errors), json.dumps(ev.raw_event, ensure_ascii=False), ev.raw_line,
         ev.log_file_id, ev.file_seq, ev.byte_offset_start, ev.byte_offset_end))
    return cur.rowcount == 1


def apply_event(conn, ev: NormalizedEvent, touched: Optional[Set[str]] = None) -> bool:
    """Persist one event and its command record. Returns False for a duplicate
    event_uid (nothing else is touched). Call recompute_sessions() on `touched`
    before committing."""
    if not insert_event(conn, ev):
        return False
    if ev.orphan_reason is None:
        conn.execute("INSERT OR IGNORE INTO sessions(session_id) VALUES(?)", (ev.session_id,))
        if ev.is_command_input:
            conn.execute(
                "INSERT OR IGNORE INTO commands(event_uid,session_id,command_text,is_empty,timestamp_utc,timestamp_us,"
                "file_seq,byte_offset_start) VALUES(?,?,?,?,?,?,?,?)",
                (ev.event_uid, ev.session_id, ev.command, int(ev.command.strip() == ""),
                 ev.timestamp_utc, ev.timestamp_us, ev.file_seq, ev.byte_offset_start))
        if touched is not None:
            touched.add(ev.session_id)
    return True


def ingest_event(conn, ev: NormalizedEvent, inferred_timeout_s: Optional[float] = None) -> bool:
    """Convenience for tests/single events: apply + recompute (caller owns the transaction)."""
    touched: Set[str] = set()
    inserted = apply_event(conn, ev, touched)
    recompute_sessions(conn, touched, inferred_timeout_s)
    return inserted


def recompute_sessions(conn, session_ids: Iterable[str], inferred_timeout_s: Optional[float] = None) -> None:
    hw = _high_water_us(conn) if inferred_timeout_s else None
    for sid in sorted(set(session_ids)):
        recompute_session(conn, sid, inferred_timeout_s=inferred_timeout_s, high_water_us=hw)


def _high_water_us(conn) -> Optional[int]:
    row = conn.execute("SELECT MAX(timestamp_us) AS m FROM events WHERE orphan_reason IS NULL").fetchone()
    return row["m"] if row else None


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:32]


def _needs_full_rebuild(command_text: str) -> bool:
    # The training decoder only acts on chunks containing both of these; such a chunk can also make the
    # whole session fall back to undecoded cleaning (IndexError), so it is never handled incrementally.
    return "echo" in command_text and "base64 --decode" in command_text


def _try_incremental(conn, sid: str, stored) -> Optional[tuple]:
    """(full_session, commands_total, state) extended from the stored snapshot, or None.

    Exact because the section0-v1 token list of a command sequence is the concatenation of the token
    lists of its commands whenever no command contains the base64-decode pattern (commands are joined
    with ' ; ', and both ';' and whitespace are token separators; each token is cleaned on its own)."""
    if stored is None or not stored["incr_state"] or stored["full_session"] is None:
        return None
    try:
        st = json.loads(stored["incr_state"])
        if st.get("v") != INCR_STATE_VERSION or st.get("h") != _digest(stored["full_session"]):
            return None                      # written by another writer or version: rebuild
        w_us, w_seq, w_off = (int(x) for x in st["w"])
        n_prev = int(st["n"])
    except (ValueError, TypeError, KeyError):
        return None
    if stored["commands_total"] != n_prev:
        return None
    upto = conn.execute(
        "SELECT COUNT(*) AS n FROM commands WHERE session_id=? AND (timestamp_us < ? OR (timestamp_us = ? AND "
        "(file_seq < ? OR (file_seq = ? AND byte_offset_start <= ?))))",
        (sid, w_us, w_us, w_seq, w_seq, w_off)).fetchone()["n"]
    if upto != n_prev:
        return None                          # a late command sorts before the watermark: rebuild
    tail = conn.execute(
        f"SELECT command_text, timestamp_us, file_seq, byte_offset_start FROM commands WHERE session_id=? AND "
        "(timestamp_us > ? OR (timestamp_us = ? AND (file_seq > ? OR (file_seq = ? AND byte_offset_start > ?)))) "
        f"ORDER BY {_ORDER}", (sid, w_us, w_us, w_seq, w_seq, w_off)).fetchall()
    if any(_needs_full_rebuild(r["command_text"]) for r in tail):
        return None
    if any(_needs_full_rebuild(r["command_text"]) for r in conn.execute(
            "SELECT command_text FROM commands WHERE session_id=? AND command_text LIKE '%base64 --decode%'", (sid,))):
        return None                          # the stored text may depend on the decoder: rebuild
    piece = build_full_session([r["command_text"] for r in tail])
    text = stored["full_session"] if not piece else (piece if not stored["full_session"]
                                                     else stored["full_session"] + " " + piece)
    last = tail[-1] if tail else None
    w = [last["timestamp_us"], last["file_seq"], last["byte_offset_start"]] if last else [w_us, w_seq, w_off]
    return text, n_prev + len(tail), w


def recompute_session(conn, sid: str, *, inferred_timeout_s: Optional[float] = None,
                      high_water_us: Optional[int] = None) -> None:
    applied = "session_id=? AND orphan_reason IS NULL"
    first = conn.execute(f"SELECT timestamp_utc FROM events WHERE {applied} ORDER BY {_ORDER} LIMIT 1", (sid,)).fetchone()
    last = conn.execute(f"SELECT timestamp_utc, timestamp_us FROM events WHERE {applied} ORDER BY {_ORDER_DESC} LIMIT 1",
                        (sid,)).fetchone()
    n_events = conn.execute(f"SELECT COUNT(*) AS n FROM events WHERE {applied}", (sid,)).fetchone()["n"]
    ip = conn.execute(f"SELECT source_ip FROM events WHERE {applied} AND source_ip IS NOT NULL ORDER BY {_ORDER} LIMIT 1",
                      (sid,)).fetchone()
    counts = conn.execute("SELECT COUNT(*) AS n, COUNT(DISTINCT CASE WHEN is_empty=0 THEN command_text END) AS u, "
                          "SUM(CASE WHEN is_empty=0 THEN 1 ELSE 0 END) AS ne FROM commands WHERE session_id=?",
                          (sid,)).fetchone()
    stored = conn.execute("SELECT full_session, commands_total, incr_state FROM sessions WHERE session_id=?",
                          (sid,)).fetchone()
    incremental = _try_incremental(conn, sid, stored)
    if incremental is not None and incremental[1] == counts["n"]:
        full_session, n_total, w = incremental
    else:
        cmds = conn.execute(f"SELECT command_text, timestamp_us, file_seq, byte_offset_start FROM commands "
                            f"WHERE session_id=? ORDER BY {_ORDER}", (sid,)).fetchall()
        full_session, n_total = build_full_session([r["command_text"] for r in cmds]), len(cmds)
        w = [cmds[-1]["timestamp_us"], cmds[-1]["file_seq"], cmds[-1]["byte_offset_start"]] if cmds else [0, 0, -1]
    incr_state = json.dumps({"v": INCR_STATE_VERSION, "w": w, "n": n_total, "h": _digest(full_session)},
                            sort_keys=True, separators=(",", ":"))
    close = conn.execute(f"SELECT timestamp_utc, raw_event FROM events WHERE {applied} AND source_event_type=? "
                         f"ORDER BY {_ORDER} LIMIT 1", (sid, SESSION_CLOSED_EVENT)).fetchone()
    duration = None
    if close:
        d = json.loads(close["raw_event"]).get("duration_ms")
        duration = d if isinstance(d, int) and not isinstance(d, bool) else None
    downloads = 0
    for r in conn.execute(f"SELECT raw_event FROM events WHERE {applied} AND source_event_type=?",
                          (sid, FILE_DOWNLOAD_EVENT)):
        try:
            url = json.loads(r["raw_event"]).get("url")
        except ValueError:
            url = None
        downloads += int(isinstance(url, str) and url.strip() != "")
    last_us = last["timestamp_us"] if last else None
    if close:
        status, reason, closed_at, complete = "closed", SESSION_CLOSED_EVENT, close["timestamp_utc"], 1
    elif _inferred_closed(last_us, inferred_timeout_s, high_water_us):
        status, reason, closed_at, complete = "closed", CLOSURE_INFERRED_TIMEOUT, last["timestamp_utc"], 0
    else:
        status, reason, closed_at, complete = "active", None, None, 0
    conn.execute(
        "UPDATE sessions SET source_ip=?, started_at_utc=?, last_activity_at_utc=?, event_count=?, command_count=?,"
        " unique_command_count=?, full_session=?, full_session_rule=?, status=?, closure_reason=?, closed_at_utc=?,"
        " duration_ms=?, is_complete=?, has_downloads=?, download_count=?, last_activity_us=?, commands_total=?,"
        " incr_state=? WHERE session_id=?",
        (ip["source_ip"] if ip else None, first["timestamp_utc"] if first else None,
         last["timestamp_utc"] if last else None, n_events, counts["ne"] or 0, counts["u"] or 0,
         full_session, RULE_ID, status, reason, closed_at, duration, complete, int(downloads > 0), downloads,
         last_us, n_total, incr_state, sid))


def _inferred_closed(last_us: Optional[int], timeout_s: Optional[float], high_water_us: Optional[int]) -> bool:
    if not timeout_s or last_us is None or high_water_us is None:
        return False
    return high_water_us - last_us > timeout_s * 1_000_000


def close_inferred_sessions(conn, inferred_timeout_s: Optional[float]) -> int:
    """Apply the inferred-timeout rule to active sessions (caller owns the transaction). Returns the count."""
    if not inferred_timeout_s:
        return 0
    hw = _high_water_us(conn)
    if hw is None:
        return 0
    cutoff = hw - int(inferred_timeout_s * 1_000_000)
    cur = conn.execute(
        "UPDATE sessions SET status='closed', closure_reason=?, closed_at_utc=last_activity_at_utc, is_complete=0 "
        "WHERE status='active' AND last_activity_us IS NOT NULL AND last_activity_us < ?",
        (CLOSURE_INFERRED_TIMEOUT, cutoff))
    return cur.rowcount


def get_session(conn, sid: str) -> Optional[dict]:
    row = conn.execute("SELECT * FROM sessions WHERE session_id=?", (sid,)).fetchone()
    return dict(row) if row else None


def get_commands(conn, sid: str):
    return [dict(r) for r in conn.execute(
        f"SELECT * FROM commands WHERE session_id=? ORDER BY {_ORDER}", (sid,))]
