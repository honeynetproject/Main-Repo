#!/usr/bin/env python3
"""R-11 check (D-291) for ``deploy/reboot_check.sh``: are the blocks the firewall executor persisted in the set again?

Asks the executor (``health``: ``persisted``, ``missing``) over its socket, and lists the Safety Guard's verified block
records (read-only) beside them. The executor's persisted list is the reference, because the guard never learns about
an operator's unblock; a guard block that is no longer persisted is shown as released, not as missing.
Exit 0 when the executor answers and no persisted block is missing. Standard library only; run as root (the socket is
``root:cdp-firewall 0660``). Not ``nc -U``: Ubuntu's AppArmor profile for nc.openbsd refuses that socket.
"""
from __future__ import annotations

import json
import socket
import sqlite3
import sys
from pathlib import Path

SOCKET = "/run/cdp-firewall/executor.sock"
GUARD_DB = Path(__file__).resolve().parents[1] / "data/app/state/safety_guard/guard.sqlite3"


def executor_health(path: str = SOCKET) -> dict:
    s = socket.socket(socket.AF_UNIX)
    s.settimeout(5)
    s.connect(path)
    s.sendall(b'{"op":"health"}\n')
    return json.loads(s.recv(65536).decode())


def guard_blocks(db: Path = GUARD_DB) -> list:
    if not db.is_file():
        return []
    c = sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)
    try:
        return sorted({r[0] for r in c.execute("SELECT source_ip FROM containment_events WHERE mode='enforce' "
                                               "AND block_status='verified'")})
    finally:
        c.close()


def summary(health: dict, guard: list) -> tuple:
    missing = list(health.get("missing") or [])
    ok = bool(health.get("ok")) and not missing
    line = (f"blocks: persisted={health.get('persisted')} in_set={health.get('blocked')} "
            f"missing={missing or 'none'} guard_verified={guard or 'none'}")
    return ok, line


def main(argv=None) -> int:
    try:
        health = executor_health()
    except (OSError, ValueError) as e:
        print(f"blocks: executor unreachable ({type(e).__name__})")
        return 1
    ok, line = summary(health, guard_blocks())
    print(line)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
