"""Containment decisions and their execution (D-032, D-034-D-036, D-185).

Modes: ``detect`` records what would be contained (statuses ``skipped``); ``enforce`` first blocks the source IP
(executor ``block_source_ip``, verified by the executor's own read-back) so the attacker cannot simply reconnect,
then closes the session (extension guard route, verified by polling liveness). Each result is recorded on its own;
a failed block is recorded as ``failed`` and the record is never marked verified (acceptance T11). A source outside
the configured attacker networks or inside a protected network (the VM, its gateway, the management LAN, the
VM-to-host NAT network) is never blocked: ``refused_protected``. At most one containment per session.

Catch-up (re-audit R-05, D-190): when the guard starts, its follower first drains the log written before or while it
was not running (``catch_up``). A hit found then is acted upon only if its session can still be live (no close
event and last activity within ``catch_up_window_s`` of the wall clock; Cowrie ends every SSH connection 1200 s after
login, D-135); otherwise it is recorded with mode ``historical`` and nothing is blocked or closed.
"""
from __future__ import annotations

import logging
import time
import uuid
from datetime import datetime, timezone
from typing import Callable, Iterable, Optional

from . import triggers as T
from .config import GuardConfig
from .store import GuardStore

log = logging.getLogger("safety_guard")
MODE_OFF, MODE_DETECT, MODE_ENFORCE = "off", "detect", "enforce"
MODES = (MODE_OFF, MODE_DETECT, MODE_ENFORCE)
MODE_HISTORICAL = "historical"     # record mode of a hit found while catching up on a session that cannot be live
CATCH_UP_WINDOW_S = 1260.0         # D-135: interactive_timeout 1200 s is a hard cap on SSH connection age; + 60 s


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _now_us() -> int:
    return int(time.time() * 1_000_000)


class GuardEngine:
    def __init__(self, conn, config: Optional[GuardConfig], store: GuardStore, *, mode: str = MODE_DETECT,
                 executor=None, cowrie=None, clock: Callable[[], str] = _now,
                 now_us: Callable[[], int] = _now_us, catch_up_window_s: float = CATCH_UP_WINDOW_S):
        if mode not in MODES:
            raise ValueError(f"mode must be one of {MODES}")
        if mode == MODE_ENFORCE and (executor is None or cowrie is None or config is None):
            raise ValueError("enforce mode needs a configuration, the executor client and the Cowrie guard client")
        self.conn, self.config, self.store, self.mode = conn, config, store, mode
        self.executor, self.cowrie, self._clock = executor, cowrie, clock
        self._now_us, self.catch_up_window_s = now_us, float(catch_up_window_s)
        self.catching_up = False
        self.counters = {}

    def catch_up(self, follower) -> None:
        """Drain the log that was written before the guard (re)started; old hits become ``historical`` (R-05)."""
        self.catching_up = True
        try:
            follower.replay()
        finally:
            self.catching_up = False

    def _still_current(self, session_id: str) -> bool:
        row = self.conn.execute("SELECT status, last_activity_us FROM sessions WHERE session_id=?",
                                (session_id,)).fetchone()
        if row is None or row[0] != "active" or row[1] is None:
            return False
        return row[1] >= self._now_us() - int(self.catch_up_window_s * 1_000_000)

    def _record_historical(self, hit) -> None:
        row = {"request_id": str(uuid.uuid4()), "session_id": hit.session_id, "source_ip": hit.source_ip,
               "trigger_id": hit.trigger_id, "origin": "rule", "mode": MODE_HISTORICAL, "block_status": "skipped",
               "disconnect_status": "skipped", "verified": False, "evidence_event_uids": list(hit.evidence_event_uids),
               "detail": {"reason": hit.detail, "historical": "found while catching up; the session cannot be live"},
               "created_at": self._clock(), "completed_at": self._clock()}
        if self.store.record(row):
            self._count(f"historical_{hit.trigger_id}")
            log.info("historical hit session=%s trigger=%s (not acted upon)", hit.session_id, hit.trigger_id)

    def _count(self, k):
        self.counters[k] = self.counters.get(k, 0) + 1

    def process(self, session_ids: Iterable[str]) -> None:
        if self.mode == MODE_OFF or self.config is None:
            return
        try:
            hits = T.evaluate(self.conn, [s for s in session_ids if not self.store.has_session(s)], self.config)
        except Exception as exc:  # noqa: BLE001 - logged; the next batch re-evaluates
            self._count("evaluation_errors")
            log.error("guard_evaluation_error category=%s", type(exc).__name__)
            return
        for hit in hits:
            if self.catching_up and not self._still_current(hit.session_id):
                self._record_historical(hit)
                continue
            self.contain(hit.session_id, hit.source_ip, hit.trigger_id, hit.evidence_event_uids, origin="rule",
                         detail=hit.detail)

    def contain(self, session_id: str, source_ip: str, trigger_id: str, evidence=(), *, origin: str,
                request_id: Optional[str] = None, detail: str = "") -> Optional[dict]:
        rid = request_id or str(uuid.uuid4())
        enforce = self.mode == MODE_ENFORCE
        row = {"request_id": rid, "session_id": session_id, "source_ip": source_ip, "trigger_id": trigger_id,
               "origin": origin, "mode": self.mode, "block_status": "pending" if enforce else "skipped",
               "disconnect_status": "pending" if enforce else "skipped", "verified": False,
               "evidence_event_uids": list(evidence), "detail": {"reason": detail}, "created_at": self._clock(),
               "completed_at": None if enforce else self._clock()}
        if not self.store.record(row):
            return None                                       # already contained (idempotent)
        self._count(f"triggered_{trigger_id}")
        log.warning("containment session=%s trigger=%s mode=%s", session_id, trigger_id, self.mode)
        if not enforce:
            return self.store.get(session_id)
        ok, why = self.config.blockable(source_ip)
        if not ok:
            block = "refused_protected"
            block_detail = {"reason": why}
        else:
            reply = self.executor.call("block_source_ip", ip=source_ip, request_id=rid, session_id=session_id)
            block = "verified" if reply.get("ok") and reply.get("verified") else "failed"
            block_detail = {k: reply.get(k) for k in ("code", "detail", "verified", "already_blocked")}
        self.store.update(session_id, block_status=block)
        disconnect = self.cowrie.close_session(session_id, self.config.verify_timeout_s)
        verified = block == "verified" and disconnect in ("verified", "not_live")
        self.store.update(session_id, disconnect_status=disconnect, verified=verified, completed_at=self._clock(),
                          detail_json={"reason": detail, "block": block_detail})
        self._count(f"block_{block}")
        self._count(f"disconnect_{disconnect}")
        return self.store.get(session_id)
