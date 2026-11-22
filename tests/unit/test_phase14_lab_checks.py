"""Phase 14: the OT-10 lab helper scripts/phase14/lab_checks.py (D-293). [IMPL]

Each step against fakes for sudo, the executor socket, Docker and iptables, a temporary guard database and Cowrie
log; the evidence file; the reboot proof by boot ID; standard library only; every OT-10 command line parses.
"""
import ast
import importlib.util
import json
import re
import sqlite3
import sys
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

    def add_record(self, mode, block, disconnect, verified):
        c = sqlite3.connect(self.db)
        c.execute("INSERT INTO containment_events(session_id, source_ip, trigger_id, mode, block_status, "
                  "disconnect_status, verified, created_at) VALUES('s', ?, 'T-PF', ?, ?, ?, ?, 'now')",
                  (KALI, mode, block, disconnect, verified))
        c.commit(); c.close()

    def run(self, argv):
        self.calls.append(argv)
        out = ""
        if argv[:4] == ["sudo", "python3", "-I", "-c"]:
            req = json.loads(argv[5])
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
        elif argv[:3] == ["sudo", "iptables", "-L"]:
            out = f"    {self.counter}  1148 DROP tcp -- * * 0.0.0.0/0 172.28.0.10 /* cdp-firewall-executor */\n"
        elif "ps" in argv and "compose" in argv:
            out = json.dumps([{"Service": s, "State": "running"} for s in LC.SERVICES])
        elif argv[:2] == ["git", "rev-parse"]:
            out = "abc123\n"
        elif argv[:2] == ["sudo", "deploy/reboot_check.sh"]:
            out = "PASS  firewall blocks restored (R-11)\nT13: PASS\n"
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
    w.lab = LC.Lab(run=w.run, ask=w.ask, sleep=lambda s: None, root=tmp_path)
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
    assert world.calls[-1] == ["sudo", "docker", "compose", "--profile", "application", "up", "-d", "safety-guard"]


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
    systemctl = [c[2] for c in world.calls if c[:2] == ["sudo", "systemctl"]]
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
