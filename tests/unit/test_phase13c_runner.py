"""Phase 13C: the live persona runner (D-313), tested with fakes only. [IMPL] Nothing here opens an SSH session."""
from __future__ import annotations

import json
import os
import random
import sqlite3
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "phase13c"))
import persona_runner as R  # noqa: E402
import personas as P  # noqa: E402
import sim as S  # noqa: E402

SECRET = "cdp-unit-secret-pw"


class FakeClock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += max(0.0, s)


class SimDriver:
    """A fake SSH driver whose honeypot is the simulator's shell (stock Cowrie plus extension v3, PROFILE_A)."""
    ports = iter(range(41000, 42000))

    def __init__(self, world, profile=None, fail_at=None):
        self.sh = S.SimShell("fakesess0001", "10.77.10.10", world.stock, world.content, 1, lambda t, o: None)
        self.sh.now = S.EPOCH
        if profile:
            self.sh.apply(profile, "d", 1, S.EPOCH)
        self.local_port, self.t, self.fail_at, self.n = next(self.ports), S.EPOCH, fail_at, 0
        self.closed = False

    def _kind(self):
        return "password" if self.sh.dialog is not None else "shell"

    def line(self, text):
        self.n += 1
        if self.fail_at == self.n:
            raise TimeoutError("fake timeout")
        self.t += 1
        out, ms = self.sh.line(text, self.t, random.Random(0))
        return out.rstrip("\n"), ms, self._kind()

    def answer(self, text):
        self.t += 1
        out, ms = self.sh.answer(text, self.t, random.Random(0))
        return out, ms, self._kind()

    def close(self):
        self.closed = True


@pytest.fixture(scope="module")
def world():
    return S.World.load()


def test_prompt_detection_and_output_extraction():
    raw = b"ls -la /tmp\r\n\x1b[4ltotal 0\r\nfoo\r\n\x1b[4h*@svr04:~# "
    assert R.prompt_kind(raw) == "shell"
    assert R.extract_output(raw, "ls -la /tmp", "shell") == "total 0\nfoo"
    pw = b"ssh admin@db-prod-01\r\nadmin@db-prod-01's password: "
    assert R.prompt_kind(pw) == "password"
    assert R.extract_output(pw, "ssh admin@db-prod-01", "password") == "admin@db-prod-01's password: "
    assert R.prompt_kind(b"downloading 50%") is None
    assert P.observe(R.extract_output(pw, "ssh admin@db-prod-01", "password")) >= {"PROMPT"}


def test_credentials_are_read_and_never_printed(tmp_path, capsys):
    db = tmp_path / "userdb.txt"
    db.write_text(f"# comment\nroot:x:!locked\nphil:x:{SECRET}\n")
    assert R.credentials(db) == ("phil", SECRET)
    db.write_text("*:x:*\n")
    user, pw = R.credentials(db)
    assert user == "*" and pw.startswith("cdp-persona-")
    assert SECRET not in capsys.readouterr().out


def test_local_port_from_a_fake_proc(tmp_path):
    fd = tmp_path / "4242" / "fd"
    fd.mkdir(parents=True)
    os.symlink("socket:[777]", fd / "3")
    os.symlink("/dev/null", fd / "1")
    (tmp_path / "net").mkdir()
    (tmp_path / "net" / "tcp").write_text(
        "  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode\n"
        "   0: 0A4D0A0A:A1B2 0A4D0A0A:08AE 01 00000000:00000000 00:00000000 00000000  1000        0 777 1\n"
        "   1: 0100007F:1F90 00000000:0000 0A 00000000:00000000 00:00000000 00000000  1000        0 778 1\n")
    assert R.local_port_of(4242, 2222, proc=tmp_path) == 0xA1B2
    assert R.local_port_of(4242, 22, proc=tmp_path) is None
    assert R.local_port_of(99999, 2222, proc=tmp_path) is None


def test_pacer_never_exceeds_the_rate():
    clock = FakeClock()
    pacer = R.Pacer(20, clock=clock, sleep=clock.sleep)
    starts = [pacer.wait() for _ in range(70)]
    assert all(b - a >= 3.0 - 1e-9 for a, b in zip(starts, starts[1:]))
    assert pacer.max_per_minute() <= 20
    for bad in (0, 21, 120):
        with pytest.raises(ValueError):
            R.Pacer(bad)


def test_one_session_against_the_simulated_honeypot(world):
    rec = R.run_session(5, "P4", 11, "val", lambda: SimDriver(world, "PROFILE_E"), sleep=lambda s: None)
    assert rec["ok"] and rec["error"] is None and rec["src_port"] >= 41000
    assert rec["lines"][-1]["text"] == "exit" and rec["persona_trace"]
    answers = [ln for ln in rec["lines"] if ln["kind"] == "answer"]
    assert all(ln["text"] == "<answer>" for ln in answers)
    if answers:                                  # the dialog is driven to its end, then the shell is back
        assert any("Permission denied (publickey" in ln["output"] for ln in answers)


def test_a_failing_session_is_recorded_and_the_driver_closed(world):
    drivers = []

    def factory():
        drivers.append(SimDriver(world, fail_at=2))
        return drivers[-1]
    rec = R.run_session(1, "P1", 3, "train", factory, sleep=lambda s: None)
    assert not rec["ok"] and rec["error"].startswith("TimeoutError") and drivers[0].closed


def _args(tmp_path, **kw):
    a = R.build_parser().parse_args(["run", "--set", "val", "--sessions", "6", "--concurrency", "3", "--out",
                                     str(tmp_path / "out"), "--cowrie-log", str(tmp_path / "cowrie.json"),
                                     "--guard-db", str(tmp_path / "guard.sqlite3")])
    for k, v in kw.items():
        setattr(a, k, v)
    return a


def test_run_writes_summary_with_mapping_and_guard_triggers(world, tmp_path):
    clock = FakeClock()
    args = _args(tmp_path)
    summary = R.run(args, lambda: SimDriver(world), sleep=clock.sleep, clock=clock)
    recs = [json.loads(x) for x in (tmp_path / "out" / "sessions.jsonl").read_text().splitlines()]
    assert summary["sessions"] == summary["sessions_ok"] == 6 and summary["mapped"] is None
    assert summary["guard_triggers"] is None and summary["max_connections_per_minute"] <= 20
    assert summary["families"] == {f: sum(r["family"] == f for r in recs) for f in P.FAMILIES}
    # the owner's `map` on the VM: a Cowrie log with one connect per session port, and a guard record for one
    log = tmp_path / "cowrie.json"
    log.write_text("".join(json.dumps({"eventid": "cowrie.session.connect", "session": f"s{r['index']:04d}",
                                       "src_ip": "10.77.10.10", "src_port": r["src_port"],
                                       "timestamp": r["started_at"]}) + "\n" for r in recs)
                   + json.dumps({"eventid": "cdp.deception.net_blocked", "session": "s0000",
                                 "timestamp": recs[0]["started_at"]}) + "\n")
    con = sqlite3.connect(tmp_path / "guard.sqlite3")
    con.execute("CREATE TABLE containment_events (session_id TEXT)")
    con.execute("INSERT INTO containment_events VALUES ('s0003'), ('other')")
    con.commit()
    con.close()
    mapped = R.cmd_map(R.build_parser().parse_args(["map", "--out", str(tmp_path / "out"), "--cowrie-log", str(log),
                                                    "--guard-db", str(tmp_path / "guard.sqlite3")]))
    assert mapped["mapped"] == 6 and mapped["mapping_one_to_one"] and mapped["guard_triggers"] == 1
    assert mapped["deception_events"] == 1
    for p in (tmp_path / "out").rglob("*"):
        if p.is_file():
            assert SECRET not in p.read_text()
    with pytest.raises(SystemExit):
        R.run(args, lambda: SimDriver(world), sleep=clock.sleep, clock=clock)    # never overwrites a run


def test_join_refuses_ambiguous_or_late_connects():
    recs = [{"index": 0, "src_port": 50000, "started_at": "2026-11-22T00:00:10.000000Z"},
            {"index": 1, "src_port": 50001, "started_at": "2026-11-22T00:00:10.000000Z"}]
    ev = [{"eventid": "cowrie.session.connect", "session": "a", "src_ip": "10.77.10.10", "src_port": 50000,
           "timestamp": "2026-11-22T00:00:11.000000Z"},
          {"eventid": "cowrie.session.connect", "session": "b", "src_ip": "10.77.10.10", "src_port": 50000,
           "timestamp": "2026-11-22T00:00:12.000000Z"},
          {"eventid": "cowrie.session.connect", "session": "c", "src_ip": "10.77.10.10", "src_port": 50001,
           "timestamp": "2026-11-22T00:05:00.000000Z"}]
    assert R.join(recs, ev, "10.77.10.10")["mapped"] == {}


def test_the_cli_takes_exactly_the_ot12_flags():
    a = R.build_parser().parse_args(["run", "--set", "train", "--sessions", "150", "--concurrency", "4", "--out",
                                     "reports/phase13c/run-x"])
    assert (a.set, a.sessions, a.concurrency, a.rate) == ("train", 150, 4, 20)
    with pytest.raises(SystemExit):
        R.build_parser().parse_args(["run", "--set", "test", "--sessions", "1", "--concurrency", "1", "--out", "x"])
    with pytest.raises(SystemExit):
        R.main(["run", "--set", "val", "--sessions", "1", "--concurrency", "99", "--out", "x"])
