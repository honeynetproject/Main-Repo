"""Agent v2 live (D-342): crash injection at every persistence boundary of the update journal (Revision 3 §7.6,
C0-C12). [IMPL]

The session's last batch (or recovery, a checkpoint, a rollback) runs in a child process in which one persistence
function is patched to end the process at once (``os._exit``) at the boundary (``tests/phase11v3_crash.py``; no
fault-injection code is in production modules). This process then restarts on the same files and must reach the
uninterrupted run's result: byte-identical table, the episode applied exactly once (one table entry, one COMMITTED
journal row, one ledger row, one set of transitions), no other episode lost or duplicated, and a valid record chain."""
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from ai_core.adaptive import journal_mc, store_mc
from tests.phase11v3_helpers import LabMC, applied_once, fingerprint
from tests.phase15v2_helpers import FakeController

ROOT = Path(__file__).resolve().parents[2]


def open_session(d: Path) -> LabMC:
    d.mkdir()
    lab = LabMC(d, controller=FakeController())
    lab.send(lab.login(), lab.cmd("uname -a"))
    lab.send(lab.cmd("id"))
    lab.send(lab.cmd("w"), lab.cmd("ps"))
    return lab


def child(d: Path, boundary: str, action: str = "close") -> int:
    return subprocess.run([sys.executable, "-m", "tests.phase11v3_crash", str(d), boundary, action], cwd=ROOT,
                          capture_output=True, text=True, timeout=60).returncode


def restart(d: Path) -> LabMC:
    lab = LabMC(d, controller=FakeController())
    lab.follower.replay()
    lab.quiesce()
    return lab


@pytest.fixture(scope="module")
def baseline(tmp_path_factory):
    d = tmp_path_factory.mktemp("crash") / "base"
    lab = open_session(d)
    lab.crash()
    assert child(d, "none") == 0
    lab = restart(d)
    fp = fingerprint(lab)
    assert fp["episodes"][0]["status"] == "applied"
    return fp


def check(lab, base):
    fp = fingerprint(lab)
    assert fp == base
    (ep,) = fp["episodes"]
    assert applied_once(lab, ep["episode_id"]) and fp["state_rows"] == []
    assert [s["seq"] for s in fp["steps"]] == list(range(len(fp["steps"])))
    return fp


@pytest.mark.parametrize("boundary,order", [
    ("C0", None),     # deltas computed, before T1: no journal row; redone from the session snapshot
    ("C1", None),     # inside T1 before its commit: no row (SQLite atomicity)
    ("C2", "b"),      # T1 committed, before any table write
    ("C3", "b"),      # temporary table file written, before its fsync
    ("C4", "b"),      # fsynced, before the rename
    ("C5", "a"),      # renamed, before the directory fsync (rename visible)
    ("C6", "a"),      # table durable, before T2
    ("C7", "a"),      # inside T2 before its commit
    ("C8", None),     # T2 committed, before the in-memory bookkeeping
])
def test_crash_at_each_journal_boundary(tmp_path, baseline, boundary, order):
    d = tmp_path / boundary
    lab = open_session(d)
    lab.crash()
    assert child(d, boundary) == 77
    lab = restart(d)
    expected = {"a": {"order_a": 1, "order_b": 0}, "b": {"order_a": 0, "order_b": 1},
                None: {"order_a": 0, "order_b": 0}}[order]
    assert lab.recovered["reconcile"] == expected
    check(lab, baseline)
    assert not list((d / "adaptive").glob(".qtable.json.*.tmp")) or boundary in ("C3", "C4")


def test_c5_lost_rename_recovers_by_order_b(tmp_path, baseline):
    d = tmp_path / "C5lost"
    lab = open_session(d)
    pre = lab.table_path.read_bytes()
    lab.crash()
    assert child(d, "C5") == 77
    lab.table_path.write_bytes(pre)                                           # the rename did not survive
    lab = restart(d)
    assert lab.recovered["reconcile"] == {"order_a": 0, "order_b": 1}
    check(lab, baseline)


def test_c9_a_second_crash_during_recovery(tmp_path, baseline):
    d = tmp_path / "C9"
    lab = open_session(d)
    lab.crash()
    assert child(d, "C2") == 77                                              # T1 committed, table untouched
    assert child(d, "C6", "recover") == 77                                   # recovery re-saved the table, then died
    lab = restart(d)
    assert lab.recovered["reconcile"] == {"order_a": 1, "order_b": 0}
    check(lab, baseline)


@pytest.mark.parametrize("first,second", [("C2", "C2"), ("C2", "C3"), ("C2", "C4"), ("C2", "C5"), ("C2", "C6"),
                                          ("C2", "C7r"), ("C4", "C6"), ("C6", "C6"), ("C6", "C7r"), ("C7", "C7r")])
def test_a_second_crash_at_each_recovery_boundary(tmp_path, baseline, first, second):
    d = tmp_path / f"{first}-{second}"
    lab = open_session(d)
    lab.crash()
    assert child(d, first) == 77
    assert child(d, second, "recover") == 77
    check(restart(d), baseline)


def test_c10_crash_during_a_checkpoint(tmp_path, baseline):
    d = tmp_path / "C10"
    lab = open_session(d)
    lab.crash()
    assert child(d, "none") == 0
    table = (d / "adaptive" / "qtable.json").read_bytes()
    assert child(d, "C10", "checkpoint") == 77
    assert (d / "adaptive" / "qtable.json").read_bytes() == table
    lab = restart(d)
    check(lab, baseline)
    assert lab.pipe.save_checkpoint("again") is not None                     # a checkpoint can be made again


def test_c11_an_interrupted_rollback_is_refused_until_it_is_run_again(tmp_path):
    d = tmp_path / "C11"
    lab = open_session(d)
    ckpt = lab.pipe.save_checkpoint("before")
    lab.send(lab.cmd("ls"), lab.close())
    eid = lab.rows("SELECT episode_id FROM adaptive_episodes")[0]["episode_id"]
    lab.crash()
    assert child(d, "C11", f"rollback:{ckpt.name}") == 77
    lab = restart(d)
    assert lab.pipe.halted and "rollback did not complete" in lab.pipe.halted
    lab.crash()
    out = journal_mc.rollback(__import__("ai_core.persistence", fromlist=["connect"]).connect(d / "platform.sqlite3"),
                              d / "adaptive", ckpt.name)
    assert out["rows_rolled_back"] == 0                                       # already marked by the first attempt
    lab = restart(d)
    assert lab.pipe.halted is None and lab.recovered["reconcile"] == {"order_a": 0, "order_b": 0}
    assert (d / "adaptive" / "qtable.json").read_bytes() == ckpt.read_bytes()
    assert lab.rows("SELECT status FROM adaptive_update_journal") == [{"status": "ROLLED_BACK"}]
    assert lab.rows("SELECT status FROM adaptive_episodes WHERE episode_id=?", eid) == [{"status": "rolled_back"}]
    assert [r["rows_rolled_back"] for r in lab.rows("SELECT * FROM adaptive_rollbacks ORDER BY rollback_id")] == [1, 0]


def test_c12_an_older_table_without_a_rollback_record_halts_learning(tmp_path):
    d = tmp_path / "C12"
    lab = open_session(d)
    ckpt = lab.pipe.save_checkpoint("before")
    lab.send(lab.cmd("ls"), lab.close())
    lab.crash()
    shutil.copyfile(ckpt, d / "adaptive" / "qtable.json")
    lab = restart(d)
    assert lab.pipe.halted and "not in the table" in lab.pipe.halted
    lab.send(lab.login("s2"), lab.cmd("uname -a", "s2"))
    assert lab.pipe.counters.get("submit_skipped_halted") == 1 and lab.table_path.read_bytes() == ckpt.read_bytes()


def test_the_crash_driver_patches_nothing_in_production_modules():
    """The boundaries are reached through ordinary function names; production code has no test hooks."""
    for mod in ("ai_core/adaptive/journal_mc.py", "ai_core/orchestrator/pipeline_mc.py", "ai_core/adaptive/tracker_live.py"):
        text = (ROOT / mod).read_text()
        assert "os._exit" not in text and "inject" not in text.lower() and "phase11v3_crash" not in text
    assert json.loads(json.dumps(store_mc.VERSIONS))["agent"] == "cdp-adaptive-agent-v2"
