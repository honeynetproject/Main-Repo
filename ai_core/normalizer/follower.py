"""Incremental Cowrie JSONL follower with a restart-safe cursor.

Guarantees (Phase 7 spec 7):
  * only newline-terminated lines are processed; a trailing partial line is kept
    out of the durable state (the cursor only ever points at a line start);
  * a malformed complete line is written to normalization_errors in the same
    transaction as the cursor advance;
  * the cursor moves in the SAME transaction as the event inserts and session
    updates, so a persistence failure leaves the cursor behind and the lines are
    simply retried;
  * file generations are identified by a hash of their first complete line, not
    by path or inode alone; rename- and copy-truncate rotation drain the old
    generation first, and anything that cannot be drained is recorded visibly.

Audit remediation (2026-11-19):
  * F-06: a line longer than ``max_line_bytes`` is recorded (``oversize_line_skipped``) and
    skipped up to its newline in the same transaction as the cursor advance, so later events
    are never blocked. While its newline has not been written yet the follower waits, as for any
    partial line, and records ``oversize_partial_line`` once.
  * F-07: a generation whose first line is at least ``IDENT_LIMIT`` bytes long is identified by
    the hash of its first ``IDENT_LIMIT`` bytes (``sha256-prefix:``), which never change in an
    append-only file. Files with a normal first line keep the original ``sha256:`` identity.
  * F-11: with ``inferred_timeout_s`` set, every committed batch applies the D-056 inferred-timeout
    rule (``sessions.manager``).
  * F-01: ``on_commit(session_ids)`` is called after each committed batch with the sessions it
    touched; its exceptions are logged and never affect ingestion or the cursor.
"""
from __future__ import annotations

import hashlib
import logging
import os
import sqlite3
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable, List, Optional, Tuple

from ai_core.persistence import db
from ai_core.persistence.db import transaction
from ai_core.sessions.manager import apply_event, close_inferred_sessions, recompute_sessions

from .normalizer import normalize_line
from .schemas import NormalizationError, SourceRef

log = logging.getLogger("ai_core.follower")

IDENT_LIMIT = 1 << 20  # max bytes scanned for the first newline when identifying a file
SKIP_SCAN_CHUNK = 1 << 20


@dataclass
class PollStats:
    lines: int = 0
    events_inserted: int = 0
    duplicates: int = 0
    errors: int = 0
    rotations: int = 0

    def add(self, other: "PollStats") -> None:
        for k in self.__dict__:
            setattr(self, k, getattr(self, k) + getattr(other, k))

    @property
    def progressed(self) -> bool:
        return bool(self.lines or self.rotations)


class LogFollower:
    def __init__(self, conn: sqlite3.Connection, log_path, batch_lines: int = 500,
                 read_chunk: int = 1 << 20, max_line_bytes: int = 16 << 20,
                 inferred_timeout_s: Optional[float] = None,
                 on_commit: Optional[Callable[[Iterable[str]], None]] = None):
        self.conn = conn
        self.path = Path(log_path)
        self.batch_lines = max(1, batch_lines)
        self.read_chunk = read_chunk
        self.max_line_bytes = max_line_bytes
        self.inferred_timeout_s = inferred_timeout_s if inferred_timeout_s and inferred_timeout_s > 0 else None
        self.on_commit = on_commit

    # ---- identity ---------------------------------------------------------
    @staticmethod
    def identify(path: Path) -> Optional[Tuple[str, int, int]]:
        """(log_file_id, size, inode) once the generation is identifiable, else None.

        Identifiable means a complete first line shorter than IDENT_LIMIT (identity: hash of that
        line, unchanged from Phase 7) or at least IDENT_LIMIT bytes before the first newline
        (identity: hash of the first IDENT_LIMIT bytes; F-07)."""
        with open(path, "rb") as f:
            st = os.fstat(f.fileno())
            data = b""
            while b"\n" not in data and len(data) < IDENT_LIMIT:
                chunk = f.read(min(8192, IDENT_LIMIT - len(data)))
                if not chunk:
                    break
                data += chunk
        idx = data.find(b"\n", 0, IDENT_LIMIT)
        if idx >= 0:
            return "sha256:" + hashlib.sha256(data[:idx]).hexdigest(), st.st_size, st.st_ino
        if len(data) >= IDENT_LIMIT:
            return "sha256-prefix:" + hashlib.sha256(data[:IDENT_LIMIT]).hexdigest(), st.st_size, st.st_ino
        return None

    # ---- public API -------------------------------------------------------
    def poll_once(self) -> PollStats:
        stats = PollStats()
        try:
            ident = self.identify(self.path)
        except FileNotFoundError:
            return stats
        if ident is None:
            return stats  # empty file or only a partial first line: nothing complete yet
        file_id, size, inode = ident

        cursor = db.get_cursor(self.conn, file_id)
        if cursor is None:
            prev = db.get_current_cursor(self.conn)
            if prev is not None:
                stats.add(self._drain_previous(prev))
                stats.rotations += 1
            with transaction(self.conn):
                db.create_cursor(self.conn, file_id, inode, str(self.path), size)
            cursor = db.get_cursor(self.conn, file_id)
        elif not cursor["is_current"] and not cursor["finished"]:
            pass
        if size < cursor["committed_offset"]:
            msg = f"file shrank: size={size} < committed_offset={cursor['committed_offset']}; restarting generation at 0"
            log.error("truncation_detected file=%s offset=%d detail=%s", self.path, cursor["committed_offset"], msg)
            with transaction(self.conn):
                db.record_error(self.conn, file_id, cursor["committed_offset"], "truncation_detected", msg, "")
                db.set_cursor_offset(self.conn, file_id, 0, size)
            cursor = db.get_cursor(self.conn, file_id)
            stats.errors += 1
        stats.add(self._process(self.path, cursor, final=False))
        return stats

    def replay(self) -> PollStats:
        """Deterministic one-shot: poll until no more progress (used by tests/tools)."""
        total = PollStats()
        while True:
            s = self.poll_once()
            total.add(s)
            if not s.progressed:
                return total

    def run(self, stop: threading.Event, interval: float = 1.0, on_tick: Optional[Callable[[], None]] = None) -> None:
        """Follow mode. Stops cleanly when `stop` is set; anything not committed is re-read on restart.
        ``on_tick`` runs on this thread after every poll, also when nothing was committed (Phase 15 v2, D-277: the
        live loop writes the controller's results from here, the only writer)."""
        while not stop.is_set():
            try:
                progressed = self.poll_once().progressed
            except (OSError, sqlite3.Error) as exc:
                log.error("poll_failed file=%s category=%s detail=%s", self.path, type(exc).__name__, exc)
                progressed = False
            if on_tick is not None:
                try:
                    on_tick()
                except Exception as exc:  # noqa: BLE001 - downstream processing never affects ingestion
                    log.error("on_tick_failed category=%s", type(exc).__name__)
            if not progressed:
                stop.wait(interval)

    # ---- rotation ---------------------------------------------------------
    def _find_generation(self, file_id: str) -> Optional[Path]:
        parent = self.path.parent
        try:
            names = sorted(os.listdir(parent))
        except OSError:
            return None
        for name in names:
            cand = parent / name
            if cand == self.path or not name.startswith(self.path.name) or not cand.is_file():
                continue
            try:
                ident = self.identify(cand)
            except OSError:
                continue
            if ident and ident[0] == file_id:
                return cand
        return None

    def _drain_previous(self, prev) -> PollStats:
        stats = PollStats()
        old = self._find_generation(prev["log_file_id"])
        if old is None:
            detail = (f"previous generation (last_size={prev['last_size']}, committed={prev['committed_offset']}) "
                      "not found after rotation; unread bytes may be lost")
            log.error("rotation_source_missing file=%s offset=%d", self.path, prev["committed_offset"])
            with transaction(self.conn):
                db.record_error(self.conn, prev["log_file_id"], prev["committed_offset"],
                                "rotation_source_missing", detail, "")
                db.finish_cursor(self.conn, prev["log_file_id"])
            stats.errors += 1
            return stats
        stats.add(self._process(old, prev, final=True))
        with transaction(self.conn):
            db.finish_cursor(self.conn, prev["log_file_id"])
        log.info("rotation_drained old=%s new=%s", old, self.path)
        return stats

    # ---- reading ----------------------------------------------------------
    def _process(self, path: Path, cursor, final: bool) -> PollStats:
        stats = PollStats()
        file_id, file_seq = cursor["log_file_id"], cursor["file_seq"]
        with open(path, "rb") as f:
            size = os.fstat(f.fileno()).st_size
            offset = cursor["committed_offset"]
            f.seek(offset)
            buf, base = b"", offset
            while True:
                chunk = f.read(self.read_chunk)
                if not chunk:
                    break
                buf += chunk
                lines: List[Tuple[int, bytes]] = []
                pos = 0
                while True:
                    nl = buf.find(b"\n", pos)
                    if nl < 0:
                        break
                    lines.append((base + pos, buf[pos:nl]))
                    pos = nl + 1
                for i in range(0, len(lines), self.batch_lines):
                    stats.add(self._commit_batch(file_id, file_seq, lines[i:i + self.batch_lines], size))
                base += pos
                buf = buf[pos:]
                if len(buf) > self.max_line_bytes:
                    end = self._find_line_end(f, base + len(buf))
                    if end is None and not final:
                        # its newline is not written yet: wait like any partial line, recorded once
                        with transaction(self.conn):
                            db.record_error(self.conn, file_id, base, "oversize_partial_line",
                                            f"{len(buf)}+ bytes without newline (limit {self.max_line_bytes})", "")
                        stats.errors += 1
                        return stats
                    new_offset = size if end is None else end
                    with transaction(self.conn):
                        db.record_error(self.conn, file_id, base, "oversize_line_skipped",
                                        f"{new_offset - base} bytes skipped (limit {self.max_line_bytes})", "")
                        db.set_cursor_offset(self.conn, file_id, new_offset, size)
                    log.error("oversize_line_skipped file=%s offset=%d bytes=%d", path, base, new_offset - base)
                    stats.errors += 1
                    stats.lines += 1
                    f.seek(new_offset)
                    buf, base = b"", new_offset
                    continue
            if buf and final:
                # a rotated file will never grow again: its trailing partial line is
                # recorded (not silently dropped) and the generation is finished.
                with transaction(self.conn):
                    db.record_error(self.conn, file_id, base, "partial_final_line_on_rotation",
                                    f"{len(buf)} unterminated bytes at end of rotated file",
                                    buf.decode("utf-8", errors="replace"))
                    db.set_cursor_offset(self.conn, file_id, base, size)
                stats.errors += 1
        return stats

    def _find_line_end(self, f, start: int) -> Optional[int]:
        """Absolute offset just past the next newline at or after ``start`` (file position), or None."""
        pos = start
        f.seek(start)
        while True:
            chunk = f.read(SKIP_SCAN_CHUNK)
            if not chunk:
                return None
            i = chunk.find(b"\n")
            if i >= 0:
                return pos + i + 1
            pos += len(chunk)

    def _notify(self, touched) -> None:
        if self.on_commit is None or not touched:
            return
        try:
            self.on_commit(sorted(touched))
        except Exception as exc:  # noqa: BLE001 - downstream processing never affects ingestion
            log.error("on_commit_failed category=%s", type(exc).__name__)

    def _commit_batch(self, file_id: str, file_seq: int, lines, size: int) -> PollStats:
        stats = PollStats()
        touched = set()
        with transaction(self.conn):
            for off, raw in lines:
                stats.lines += 1
                if not raw.strip():
                    continue  # blank line: nothing to record
                src = SourceRef(file_id, file_seq, off, off + len(raw) + 1)
                res = normalize_line(raw, src)
                if isinstance(res, NormalizationError):
                    db.record_error(self.conn, file_id, off, res.error_type, res.error_detail, res.raw_line)
                    stats.errors += 1
                    log.warning("normalization_error file=%s offset=%d category=%s", self.path, off, res.error_type)
                elif apply_event(self.conn, res, touched):
                    stats.events_inserted += 1
                else:
                    stats.duplicates += 1
            last_off, last_raw = lines[-1]
            recompute_sessions(self.conn, touched, self.inferred_timeout_s)
            closed = close_inferred_sessions(self.conn, self.inferred_timeout_s)
            db.set_cursor_offset(self.conn, file_id, last_off + len(last_raw) + 1, size)
        if closed:
            log.info("sessions_closed_by_inferred_timeout count=%d", closed)
        self._notify(touched)
        return stats
