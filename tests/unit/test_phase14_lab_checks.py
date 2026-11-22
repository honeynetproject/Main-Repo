"""Phase 14: the OT-10 lab helper scripts/phase14/lab_checks.py (D-293). [IMPL]

Each step against fakes for sudo, the executor socket, Docker and iptables, a temporary guard database and Cowrie
log; the evidence file; the reboot proof by boot ID; standard library only; every OT-10 command line parses.

D-294 (OT-10 run 3, the after-reboot step stalled): every step starts with an uncaptured ``sudo -v`` and a ``sudo -n``
probe; captured calls use ``sudo -n`` and get no terminal; long calls print a progress line first; ``reboot_check.sh``
is streamed live; ``l14-8`` and ``finish`` refuse while L14-7 is pending; ``deploy/reboot_check.sh`` bounds every check
(run here against fake ``docker``, ``systemctl`` and ``python3``, never the real executor socket).
"""
import ast
import importlib.util
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("p14_lab", ROOT / "scripts/phase14/lab_checks.py")
LC = importlib.util.module_from_spec(spec)
spec.loader.exec_module(LC)
KALI = "10.77.10.20"
CODES = {"10.77.20.20": "protected_address", "192.168.23.1": "protected_address",
         "8.8.8.8": "outside_attacker_networks", "not-an-ip": "invalid_ip"}


class World:
    """A fake VM: the executor's set, a guard database, a Cowrie log, an iptables counter, answers to prompts."""

    def __init__(self, root: Path):
        self.root, self.blocked, self.counter, self.calls = root, set(), 0, []
        (root / ".env").write_text("CDP_CONTROL_TOKEN=secret\nGUARD_MODE=detect\nORCHESTRATOR_MODE=shadow\n")
        (root / "data/app/state/safety_guard").mkdir(parents=True)
        (root / "data/cowrie/var/log/cowrie").mkdir(parents=True)
        (root / "data/cowrie/var/log/cowrie/cowrie.json").write_text("")
        self.db = root / "data/app/state/safety_guard/guard.sqlite3"
        c = sqlite3.connect(self.db)
        c.execute("CREATE TABLE containment_events (seq INTEGER PRIMARY KEY, session_id TEXT, source_ip TEXT, "
                  "trigger_id TEXT, mode TEXT, block_status TEXT, disconnect_status TEXT, verified INTEGER, "
                  "created_at TEXT)")
        c.commit(); c.close()
        self.on_trigger = None
        self.answers = []
        self.sudo_ok, self.sudo_n_ok = True, True
        self.reboot_lines = ["PASS  firewall blocks restored (R-11)", "T13: PASS"]

    def add_record(self, mode, block, disconnect, verified):
        c = sqlite3.connect(self.db)
        c.execute("INSERT INTO containment_events(session_id, source_ip, trigger_id, mode, block_status, "
                  "disconnect_status, verified, created_at) VALUES('s', ?, 'T-PF', ?, ?, ?, ?, 'now')",
                  (KALI, mode, block, disconnect, verified))
        c.commit(); c.close()

    def tty(self, argv):
        self.calls.append(("tty", argv))
        return 0 if self.sudo_ok else 1

    def stream(self, argv):
        self.calls.append(("stream", argv))
        return 0, list(self.reboot_lines)

    def run(self, argv):
        self.calls.append(argv)
        out = ""
        if argv[:1] == ["sudo"] and argv[:2] != ["sudo", "-n"]:
            raise AssertionError(f"a captured sudo call without -n could prompt unseen: {argv}")
        if argv == ["sudo", "-n", "true"]:
            ok = self.sudo_ok and self.sudo_n_ok
            return types.SimpleNamespace(stdout="", stderr="" if ok else "sudo: a password is required",
                                         returncode=0 if ok else 1)
        if argv[:5] == ["sudo", "-n", "python3", "-I", "-c"]:
            req = json.loads(argv[6])
            op = req["op"]
            if op == "health":
                out = {"ok": True, "rule_present": True, "blocked": len(self.blocked), "persisted": len(self.blocked),
                       "missing": []}
            elif op == "list_blocked":
                out = {"ok": True, "blocked": sorted(self.blocked)}
            elif op == "unblock_source_ip":
                self.blocked.discard(req["ip"])
                out = {"ok": True, "verified": True, "code": "unblocked"}
            elif op == "block_source_ip":
                out = {"ok": False, "code": CODES.get(req["ip"], "blocked")}
            out = json.dumps(out)
        elif argv[:4] == ["sudo", "-n", "iptables", "-L"]:
            out = f"    {self.counter}  1148 DROP tcp -- * * 0.0.0.0/0 172.28.0.10 /* cdp-firewall-executor */\n"
        elif "ps" in argv and "compose" in argv:
            out = json.dumps([{"Service": s, "State": "running"} for s in LC.SERVICES])
        elif argv[:2] == ["git", "rev-parse"]:
            out = "abc123\n"
        return types.SimpleNamespace(stdout=out, stderr="", returncode=0)

    def ask(self, prompt):
        if "trigger" in prompt and self.on_trigger:
            self.on_trigger()
        return self.answers.pop(0) if self.answers and "[y/n]" in prompt else ""


@pytest.fixture
def world(tmp_path, monkeypatch):
    monkeypatch.setattr(LC, "EVIDENCE", tmp_path / "evidence.json")
    monkeypatch.setattr(LC, "ROOT", tmp_path)
    w = World(tmp_path)
    w.lab = LC.Lab(run=w.run, ask=w.ask, sleep=lambda s: None, root=tmp_path, tty=w.tty, stream=w.stream)
    return w


def test_l14_1_passes_only_on_the_expected_refusal_codes(world):
    assert world.lab.l14_1()[0] == []
    CODES["8.8.8.8"] = "blocked"
    try:
        assert world.lab.l14_1()[0] != []
    finally:
        CODES["8.8.8.8"] = "outside_attacker_networks"


def test_set_mode_changes_only_the_guard_line_and_restarts_the_guard(world):
    world.lab.set_mode("enforce")
    assert (world.root / ".env").read_text() == "CDP_CONTROL_TOKEN=secret\nGUARD_MODE=enforce\nORCHESTRATOR_MODE=shadow\n"
    assert world.calls[-1] == ["sudo", "-n", "docker", "compose", "--profile", "application", "up", "-d", "safety-guard"]


def test_l14_2_detect_record_and_logged_forward(world):
    def kali():
        (world.root / "data/cowrie/var/log/cowrie/cowrie.json").write_text('{"eventid":"cowrie.direct-tcpip.request"}\n')
        world.add_record("detect", "skipped", "skipped", 0)
    world.on_trigger = kali
    reasons, facts = world.lab.l14_2()
    assert reasons == [] and facts["forward_events_added"] == 1 and facts["record"]["mode"] == "detect"


def test_l14_2_fails_without_a_record(world):
    reasons, _ = world.lab.l14_2()
    assert any("T-PF" in r for r in reasons) and any("direct-tcpip" in r for r in reasons)


def test_l14_3_enforce_block_counter_and_timeout(world):
    def kali():
        world.add_record("enforce", "verified", "verified", 1)
        world.blocked.add(KALI)
        world.counter = 20
    world.on_trigger, world.answers = kali, ["y"]
    reasons, facts = world.lab.l14_3()
    assert reasons == [] and facts["blocked"] == [KALI] and facts["drop_counter"] == 20
    assert "GUARD_MODE=enforce" in (world.root / ".env").read_text()


def test_l14_4_unblocks_first_and_restarts_the_executor_even_on_failure(world):
    world.blocked.add(KALI)
    world.on_trigger = lambda: world.add_record("enforce", "failed", "verified", 0)
    reasons, facts = world.lab.l14_4()
    assert reasons == [] and facts["unblock"]["ok"] and KALI not in world.blocked
    systemctl = [c[3] for c in world.calls if c[:3] == ["sudo", "-n", "systemctl"]]
    assert systemctl[-2:] == ["stop", "start"]


def test_l14_6_and_l14_8_unblock_kali_before_asking(world):
    world.blocked.add(KALI)
    world.answers = ["y"]
    assert world.lab.l14_6()[0] == [] and world.blocked == set()
    world.blocked.add(KALI)
    world.answers = ["y"]
    assert world.lab.l14_8()[0] == [] and world.blocked == set()


def test_l14_7_needs_a_real_reboot_and_a_restored_block(world, monkeypatch):
    world.on_trigger = lambda: (world.add_record("enforce", "verified", "verified", 1), world.blocked.add(KALI))
    monkeypatch.setattr(world.lab, "boot_id", lambda: "boot-1")
    reasons, facts = world.lab.l14_7_before()
    assert reasons == []
    LC.record("l14-7-before", reasons, facts, "abc")
    assert world.lab.l14_7_after()[0] == ["no reboot since l14-7-before (same boot id)"]
    monkeypatch.setattr(world.lab, "boot_id", lambda: "boot-2")
    assert world.lab.l14_7_after()[0] == []


def test_main_records_evidence_and_prints_the_verdict(world, capsys):
    assert LC.main(["l14-1"], lab=world.lab) == 0
    doc = json.loads((world.root / "evidence.json").read_text())
    assert doc["checks"]["L14-1"]["pass"] and doc["runs"][0]["commit"] == "abc123"
    out = capsys.readouterr().out
    assert out.strip().endswith("PASS") and "secret" not in out


def test_the_helper_is_standard_library_only():
    tree = ast.parse((ROOT / "scripts/phase14/lab_checks.py").read_text())
    mods = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    mods |= {n.module.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module}
    assert mods - {"__future__"} <= set(sys.stdlib_module_names)


def test_every_helper_command_in_the_ot10_guide_is_a_step():
    text = (ROOT / "docs/OWNER_TASKS.md").read_text()
    ot10 = text[text.index("## OT-10"):text.index("## OT-11")]
    steps = re.findall(r"scripts/phase14/lab_checks\.py ([a-z0-9-]+)", ot10)
    assert set(steps) == set(LC.IDS) and "sudo nc -U" not in ot10        # no command may use nc on the socket


# ---- D-294: sudo, progress, live reboot check, the L14-7 gate ---------------------------------------------------------
def kali_blocked_by_the_trigger(world):
    world.on_trigger = lambda: (world.add_record("enforce", "verified", "verified", 1), world.blocked.add(KALI))


def test_every_step_starts_with_an_uncaptured_sudo_v_and_a_non_interactive_probe(world):
    assert LC.main(["l14-1"], lab=world.lab) == 0
    assert world.calls[0] == ("tty", ["sudo", "-v"]) and world.calls[1] == ["sudo", "-n", "true"]
    sudo = [c for c in world.calls if isinstance(c, list) and c[:1] == ["sudo"]]
    assert sudo and all(c[:2] == ["sudo", "-n"] for c in sudo)


def test_a_failed_sudo_v_starts_nothing_and_records_nothing(world, capsys):
    world.sudo_ok = False
    assert LC.main(["l14-1"], lab=world.lab) == 2
    assert world.calls == [("tty", ["sudo", "-v"])] and not (world.root / "evidence.json").exists()
    assert "not started" in capsys.readouterr().out


def test_sudo_that_still_wants_a_password_non_interactively_starts_nothing(world, capsys):
    world.sudo_n_ok = False
    assert LC.main(["l14-1"], lab=world.lab) == 2
    assert not any(isinstance(c, list) and "python3" in c for c in world.calls)
    assert "a password is required" in capsys.readouterr().out and not (world.root / "evidence.json").exists()


def test_sudo_is_revalidated_in_the_open_after_each_question(world):
    world.blocked.add(KALI)
    world.answers = ["y"]
    world.lab.l14_6()
    asked = [i for i, c in enumerate(world.calls) if c == ("tty", ["sudo", "-v"])]
    assert asked and asked[-1] > max(i for i, c in enumerate(world.calls) if isinstance(c, list) and "python3" in c
                                      and json.loads(c[6])["op"] == "unblock_source_ip")


def test_long_captured_calls_print_a_progress_line_first(world):
    world.lab.note = lambda text: world.calls.append(("note", text))
    world.blocked.add(KALI)
    world.on_trigger = lambda: world.add_record("enforce", "failed", "verified", 0)
    world.lab.setup(); world.lab.l14_4(); world.lab.l14_5(); world.lab.set_mode("enforce")
    long = [i for i, c in enumerate(world.calls) if isinstance(c, list) and c[2:3] in (["docker"], ["systemctl"])]
    assert len(long) >= 6 and all(world.calls[i - 1][0] == "note" for i in long)


def test_default_runners_keep_captured_and_streamed_commands_off_the_terminal(tmp_path, monkeypatch):
    seen = {}
    monkeypatch.setattr(LC.subprocess, "run", lambda argv, **kw: seen.update(kw) or types.SimpleNamespace(
        stdout="", stderr="", returncode=0))
    LC.Lab(root=tmp_path).run(["true"])
    assert seen["stdin"] is subprocess.DEVNULL and seen["capture_output"] is True


def test_stream_lines_shows_each_line_while_the_command_still_runs(tmp_path):
    marker = tmp_path / "seen"
    child = ("import pathlib, sys, time; print('first', flush=True); m = pathlib.Path(sys.argv[1]); t = time.time()\n"
             "while not m.exists() and time.time() - t < 10: time.sleep(0.05)\n"
             "print('second' if m.exists() else 'too late'); print('stdin:', repr(sys.stdin.read()))")
    shown = []

    def show(line):
        shown.append(line)
        if line == "first":
            marker.write_text("x")             # only a live reader can do this before the child gives up
    t0 = time.monotonic()
    code, lines = LC.stream_lines([sys.executable, "-c", child, str(marker)], tmp_path, timeout_s=30, show=show)
    assert code == 0 and lines == ["first", "second", "stdin: ''"] == shown and time.monotonic() - t0 < 8


def test_stream_lines_stops_a_command_that_never_ends(tmp_path):
    t0 = time.monotonic()
    code, lines = LC.stream_lines([sys.executable, "-c", "print('started', flush=True); import time; time.sleep(60)"],
                                  tmp_path, timeout_s=1, show=lambda line: None)
    assert code is None and lines[0] == "started" and "stopped" in lines[-1] and time.monotonic() - t0 < 15


def test_l14_7_after_streams_reboot_check_and_needs_the_exact_t13_line(world, monkeypatch):
    kali_blocked_by_the_trigger(world)
    monkeypatch.setattr(world.lab, "boot_id", lambda: "boot-1")
    LC.record("l14-7-before", *world.lab.l14_7_before(), "abc")
    monkeypatch.setattr(world.lab, "boot_id", lambda: "boot-2")
    reasons, facts = world.lab.l14_7_after()
    assert reasons == [] and ("stream", ["sudo", "-n", "deploy/reboot_check.sh"]) in world.calls
    assert facts["reboot_check"] == world.reboot_lines and facts["reboot_check_exit"] == 0
    world.reboot_lines = ["FAIL  safety guard healthy (no answer within 20 s)", "T13: FAIL  (not T13: PASS)"]
    assert "reboot_check.sh did not end with T13: PASS" in world.lab.l14_7_after()[0]


@pytest.mark.parametrize("step", ["l14-8", "finish"])
def test_l14_8_and_finish_refuse_while_l14_7_is_pending(world, capsys, monkeypatch, step):
    kali_blocked_by_the_trigger(world)
    monkeypatch.setattr(world.lab, "boot_id", lambda: "boot-1")
    LC.record("l14-7-before", *world.lab.l14_7_before(), "abc")
    LC.record("l14-7-after", ["reboot_check.sh did not end with T13: PASS"], {}, "abc")     # a failed L14-7
    world.calls.clear()
    before = (world.root / "evidence.json").read_text()
    assert LC.main([step], lab=world.lab) == 2
    out = capsys.readouterr().out
    assert "refused" in out and "l14-7-after" in out and "--abandon-l14-7" in out
    assert world.calls == [] and KALI in world.blocked and (world.root / "evidence.json").read_text() == before
    LC.record("l14-7-after", [], {}, "abc")                                                 # L14-7 passes
    world.answers = ["y"]
    assert LC.main([step], lab=world.lab) == 0 and KALI not in world.blocked


def test_the_gate_can_be_abandoned_explicitly_and_says_so_in_the_evidence(world):
    kali_blocked_by_the_trigger(world)
    LC.record("l14-7-before", *world.lab.l14_7_before(), "abc")
    assert LC.main(["finish", "--abandon-l14-7"], lab=world.lab) == 0
    run = json.loads((world.root / "evidence.json").read_text())["runs"][-1]
    assert run["step"] == "finish" and run["facts"]["l14_7_gate"].startswith("abandoned")


def test_the_gate_reads_only_the_latest_l14_7_before():
    def runs(*steps):
        return {"runs": [{"step": s.rstrip("!"), "pass": not s.endswith("!")} for s in steps]}
    assert not LC.l14_7_pending(runs())
    assert not LC.l14_7_pending(runs("l14-6", "l14-8"))
    assert LC.l14_7_pending(runs("l14-7-before", "l14-8", "finish"))                 # OT-10 run 3 as recorded
    assert LC.l14_7_pending(runs("l14-7-before", "l14-7-after!"))
    assert not LC.l14_7_pending(runs("l14-7-before", "l14-7-after!", "l14-7-after"))
    assert LC.l14_7_pending(runs("l14-7-before", "l14-7-after", "l14-7-before"))


# ---- deploy/reboot_check.sh against fakes ------------------------------------------------------------------------------
FAKE_DOCKER = """#!/bin/sh
if [ -n "${FAKE_STALL:-}" ]; then case "$*" in *"$FAKE_STALL"*) exec sleep 600;; esac; fi
case "$*" in
  *" ps "*) echo cowrie ;;
  *" exec "*) cat >/dev/null ;;      # like docker compose exec -T, which still attaches its stdin
esac
exit 0
"""
FAKE_PYTHON = """#!/bin/sh
if [ -n "${FAKE_STALL:-}" ]; then case "$*" in *"$FAKE_STALL"*) exec sleep 600;; esac; fi
case "$*" in *firewall_blocks_check.py*) echo "blocks: persisted=['10.77.10.20'] missing=none";; esac
exit 0
"""


def reboot_check(tmp_path, **env):
    """Run a copy of deploy/reboot_check.sh with fake docker, systemctl and python3 (so the real executor socket is
    never touched), its stdin a pipe that stays open like a terminal. Returns (exit code, lines, seconds)."""
    (tmp_path / "deploy/egress").mkdir(parents=True, exist_ok=True)
    shutil.copy(ROOT / "deploy/reboot_check.sh", tmp_path / "deploy/reboot_check.sh")
    (tmp_path / "deploy/firewall_blocks_check.py").write_text("# not run: python3 is a fake here\n")
    (tmp_path / "data/app/state/controller").mkdir(parents=True, exist_ok=True)
    (tmp_path / "data/app/state/controller/controller.sqlite3").write_text("x")
    fake = tmp_path / "bin"
    fake.mkdir(exist_ok=True)
    for name, text in {"docker": FAKE_DOCKER, "python3": FAKE_PYTHON, "systemctl": "#!/bin/sh\nexit 0\n"}.items():
        (fake / name).write_text(text)
    (tmp_path / "deploy/egress/cdp-cowrie-egress.sh").write_text("#!/bin/sh\nexit 0\n")
    for f in [*fake.iterdir(), tmp_path / "deploy/egress/cdp-cowrie-egress.sh"]:
        f.chmod(0o755)
    environ = {"PATH": f"{fake}:/usr/bin:/bin", **env}
    t0 = time.monotonic()
    proc = subprocess.Popen(["sh", str(tmp_path / "deploy/reboot_check.sh")], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=environ, text=True)
    killer = threading.Timer(60, proc.kill)
    killer.start()
    try:
        out = proc.stdout.read()
        code = proc.wait()
    finally:
        killer.cancel()
        proc.stdin.close()
    return code, out.splitlines(), time.monotonic() - t0


def test_reboot_check_passes_and_no_check_reads_the_terminal(tmp_path):
    code, lines, took = reboot_check(tmp_path, REBOOT_CHECK_TIMEOUT="5")
    assert code == 0 and lines[-1] == "T13: PASS" and took < 15
    assert sum(line.startswith("PASS  ") for line in lines) == 10 and not any("FAIL" in line for line in lines)
    assert "blocks: persisted=['10.77.10.20'] missing=none" in lines


IN_THE_BACKGROUND_OF_A_TERMINAL = r"""
import fcntl, os, signal, subprocess, sys, termios, time
fcntl.ioctl(0, termios.TIOCSCTTY, 0)        # the pty is now this session's terminal, and this process its foreground
proc = subprocess.Popen(sys.argv[1:], stdin=0, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, process_group=0)
deadline, verdict = time.time() + 30, "TIMEOUT"
while time.time() < deadline:
    pid, status = os.waitpid(proc.pid, os.WNOHANG | os.WUNTRACED)
    if pid and os.WIFSTOPPED(status):
        verdict = "STOPPED " + signal.Signals(os.WSTOPSIG(status)).name
        break
    if pid:
        verdict = "EXIT %d" % os.waitstatus_to_exitcode(status)
        break
    time.sleep(0.05)
if not verdict.startswith("EXIT"):
    os.killpg(proc.pid, signal.SIGKILL)
print(verdict)
print(proc.stdout.read().decode(), end="")
"""


def test_reboot_check_is_not_stopped_when_run_in_the_background_of_a_terminal(tmp_path):
    """OT-10 run 3, reproduced: sudo-rs ran the script in the background of its pty with stdin on that pty, so the
    first `docker compose exec -T` (which attaches stdin) read the terminal and its process group was stopped by
    SIGTTIN. Here the script runs the same way, in its own process group behind a pty's foreground; the old script
    ends "STOPPED SIGTTIN", the fixed one runs to the end."""
    reboot_check(tmp_path, REBOOT_CHECK_TIMEOUT="5")          # lays out the copy and the fakes
    leader, follower = os.openpty()
    try:
        out = subprocess.run([sys.executable, "-c", IN_THE_BACKGROUND_OF_A_TERMINAL, "sh",
                              str(tmp_path / "deploy/reboot_check.sh")], stdin=follower, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, start_new_session=True, timeout=60, text=True,
                             env={"PATH": f"{tmp_path / 'bin'}:/usr/bin:/bin", "REBOOT_CHECK_TIMEOUT": "5"}).stdout
    finally:
        os.close(follower)
        os.close(leader)
    lines = out.splitlines()
    assert lines[0] == "EXIT 0" and lines[-1] == "T13: PASS", out


@pytest.mark.parametrize("stall, name", [("safety-guard", "safety guard healthy"),
                                         ("ai-core", "ai-core API healthy"),
                                         ("sqlite3", "session database readable, cursor kept")])
def test_reboot_check_reports_a_stuck_check_and_runs_the_rest(tmp_path, stall, name):
    code, lines, took = reboot_check(tmp_path, REBOOT_CHECK_TIMEOUT="1", FAKE_STALL=stall)
    assert code == 1 and lines[-1] == "T13: FAIL" and took < 30
    assert f"FAIL  {name} (no answer within 1 s)" in lines
    assert [line for line in lines if line.startswith("FAIL")] == [f"FAIL  {name} (no answer within 1 s)"]
    assert "PASS  controller store survived" in lines and any(line.startswith("blocks:") for line in lines)
