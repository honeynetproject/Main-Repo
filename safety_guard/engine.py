"""Containment decisions and their execution (D-032, D-034-D-036, D-185).

Modes: ``detect`` records what would be contained (statuses ``skipped``); ``enforce`` first blocks the source IP
(executor ``block_source_ip``, verified by the executor's own read-back) so the attacker cannot simply reconnect,
then closes the session (extension guard route, verified by polling liveness). Each result is recorded on its own;
a failed block is recorded as ``failed`` and the record is never marked verified (acceptance T11). A source outside
the configured attacker networks or inside a protected network (the VM, its gateway, the management LAN, the
VM-to-host NAT network) is never blocked: ``refused_protected``. At most one containment per session.
"""
from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from typing import Callable, Iterable, Optional

from . import triggers as T
from .config import GuardConfig
from .store import GuardStore

log = logging.getLogger("safety_guard")
MODE_OFF, MODE_DETECT, MODE_ENFORCE = "off", "detect", "enforce"
MODES = (MODE_OFF, MODE_DETECT, MODE_ENFORCE)


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


class GuardEngine:
    def __init__(self, conn, config: Optional[GuardConfig], store: GuardStore, *, mode: str = MODE_DETECT,
                 executor=None, cowrie=None, clock: Callable[[], str] = _now):
        if mode not in MODES:
            raise ValueError(f"mode must be one of {MODES}")
        if mode == MODE_ENFORCE and (executor is None or cowrie is None or config is None):
            raise ValueError("enforce mode needs a configuration, the executor client and the Cowrie guard client")
        self.conn, self.config, self.store, self.mode = conn, config, store, mode
        self.executor, self.cowrie, self._clock = executor, cowrie, clock
        self.counters = {}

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
