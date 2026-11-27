"""Child-process driver for the agent-v2 crash-injection tests (Revision 3 §7.6, C0-C12). Run as

    python -m tests.phase11v3_crash <lab dir> <boundary> <action>

It reopens the lab on its files, arms ``boundary`` by patching a persistence function in this process only (no
fault-injection code exists in production modules) so that the process ends at once with ``os._exit(77)`` when the
boundary is reached, then performs ``action``: ``close`` (send the session's terminal batch), ``recover`` (start
only), ``checkpoint`` or ``rollback:<checkpoint name>``.
"""
import contextlib
import os
import sys
from pathlib import Path

from ai_core.adaptive import journal_mc
from ai_core.adaptive.tracker_live import LiveEpisodeTracker
from ai_core.persistence import connect
from tests.phase11v3_helpers import LabMC
from tests.phase15v2_helpers import FakeController

EXIT = 77


def die(*_a, **_k):
    os._exit(EXIT)


def _transaction_dying_at(n):
    calls = {"n": 0}
    real = journal_mc.transaction

    @contextlib.contextmanager
    def tx(conn):
        calls["n"] += 1
        if calls["n"] != n:
            with real(conn):
                yield conn
            return
        conn.execute("BEGIN IMMEDIATE")
        yield conn
        die()                                       # inside the transaction, before COMMIT
    return tx


def _during_apply(patch):
    real = journal_mc.apply_and_save

    def wrapped(*a, **k):
        patch()
        return real(*a, **k)
    journal_mc.apply_and_save = wrapped


def _nth_fsync(n):
    real, calls = os.fsync, {"n": 0}

    def fsync(fd):
        calls["n"] += 1
        if calls["n"] == n:
            die()
        return real(fd)
    return fsync


def arm(boundary: str) -> None:
    if boundary == "C0":
        journal_mc.prepare = die
    elif boundary == "C1":
        journal_mc.transaction = _transaction_dying_at(1)
    elif boundary == "C2":
        journal_mc.apply_and_save = die
    elif boundary == "C3":                          # temporary table file written, before its fsync
        _during_apply(lambda: setattr(os, "fsync", _nth_fsync(1)))
    elif boundary == "C4":                          # fsynced, before the rename
        _during_apply(lambda: setattr(os, "replace", die))
    elif boundary == "C5":                          # renamed, before the directory fsync
        _during_apply(lambda: setattr(os, "fsync", _nth_fsync(2)))
    elif boundary == "C6":
        journal_mc.finish = die
    elif boundary == "C7":
        journal_mc.transaction = _transaction_dying_at(2)
    elif boundary == "C7r":                         # C7 during recovery, whose first journal transaction is T2
        journal_mc.transaction = _transaction_dying_at(1)
    elif boundary == "C8":
        LiveEpisodeTracker.mark_applied = die
    elif boundary == "C10":
        journal_mc.atomic_write = die
    elif boundary == "C11":                         # the rollback marked the journal, before the table write
        journal_mc.atomic_write = die
    elif boundary != "none":
        raise SystemExit(f"unknown boundary {boundary}")


def main(argv):
    lab_dir, boundary, action = Path(argv[0]), argv[1], argv[2]
    if action.startswith("rollback:"):
        arm(boundary)
        conn = connect(lab_dir / "platform.sqlite3")
        journal_mc.rollback(conn, lab_dir / "adaptive", action.split(":", 1)[1])
        return 0
    if action == "recover":
        arm(boundary)
        LabMC(lab_dir, controller=FakeController())
        return 0
    lab = LabMC(lab_dir, controller=FakeController())
    arm(boundary)
    if action == "close":
        lab.send(lab.cmd("ls"), lab.close())
    elif action == "checkpoint":
        lab.pipe.save_checkpoint("test")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
