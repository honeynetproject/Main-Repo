"""Audit remediation F-15 (D-171): SAFE_BASELINE denies egress by resolved command class, not only by name.

Uses a stand-in written by this test whose getCommand resolves paths the way Cowrie 3.1.5 does (exact name,
then path normalisation). The same behaviour is checked against the real Cowrie class by
cowrie/extension/cdpcontrol_hook_trial.py::RealCowriePathVariantTests (image build, or a local Cowrie 3.1.5).

Phase 13 v2 (D-218, D-233): the hook takes a binder instead of the six templates, and sessions other than SAFE_BASELINE
now answer every egress variant offline (a project class) instead of stock; the SAFE_BASELINE denial and the
fail-closed profile-lookup rule are asserted exactly as before. Listed in docs/phases/PHASE13_V2_REPORT.md."""
import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "cowrie" / "extension"))
import cdpcontrol_core as core  # noqa: E402
import cdpcontrol_hook as hook  # noqa: E402
import cdpdeception_core as dc  # noqa: E402

STANDIN = '''
import posixpath


class HoneyPotBaseProtocol:
    commands = {}

    def txtcmd(self, txt):
        class Command_txtcmd:
            body = txt
        return Command_txtcmd

    def getProtoTransport(self):
        return self._transport

    def getCommand(self, cmd, paths, cwd):
        if cmd in self.commands:
            return self.commands[cmd]
        if cmd[:1] in (".", "/"):
            path = posixpath.normpath(posixpath.join(cwd, cmd))
            if path.startswith("//"):
                path = "/" + path.lstrip("/")
        else:
            path = next((p + "/" + cmd for p in paths if p + "/" + cmd in self.commands), None)
        return self.commands.get(path)
'''
EGRESS = {"cowrie.commands.wget": ["/usr/bin/wget", "wget", "/usr/bin/dget", "dget"],
          "cowrie.commands.curl": ["/usr/bin/curl", "curl"], "cowrie.commands.tftp": ["/usr/bin/tftp", "tftp"],
          "cowrie.commands.ftpget": ["/usr/bin/ftpget", "ftpget"],
          "cowrie.commands.nc": ["/bin/nc", "nc", "/usr/bin/nc", "netcat", "/bin/netcat"]}
VARIANTS = [("./wget", "/usr/bin"), ("/usr/bin/../bin/wget", "/"), ("//usr/bin/wget", "/"),
            ("/usr/./bin/curl", "/"), ("../usr/bin/curl", "/root"), ("./nc", "/bin"), ("/bin/../bin/netcat", "/")]


class Transport:
    def __init__(self, sid):
        self.transportId = sid
        self.transport = object()


@pytest.fixture
def base(tmp_path, monkeypatch):
    path = tmp_path / "protocol_paths_standin.py"
    path.write_text(STANDIN)
    spec = importlib.util.spec_from_file_location("protocol_paths_standin", path)
    mod = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, "protocol_paths_standin", mod)
    spec.loader.exec_module(mod)
    cls = mod.HoneyPotBaseProtocol
    for module, names in EGRESS.items():
        c = type("Command_egress", (), {"__module__": module})
        for n in names:
            cls.commands[n] = c
    cls.commands["/bin/ls"] = cls.commands["ls"] = type("Command_ls", (), {"__module__": "cowrie.commands.ls"})
    monkeypatch.setattr(core, "PINNED_GETCOMMAND_SHA256",
                        core.function_source_sha256(path, "HoneyPotBaseProtocol", "getCommand"))
    return cls


def proto(cls, transport):
    p = object.__new__(cls)
    p._transport = transport
    return p


class Binder:
    """cdpdeception_core.decide mapped to marker classes (the real binder runs in the trial suites)."""

    def __init__(self, reg):
        self.reg = reg

    def bind(self, proto, sid, cmd, paths, cwd, resolved):
        d = dc.decide(self.reg.profile_of(sid), cmd, getattr(resolved, "__module__", None))
        if d.kind == "deny":
            return None
        if d.kind == "net":
            return type(f"Command_cdp_{d.tool}", (), {"__module__": "cdpdeception_cowrie", "mode": d.mode})
        return resolved


@pytest.fixture
def registry():
    reg = core.Registry(instance_id="i", clock=lambda: 0.0)
    reg.set_applicable(core.PROFILES)
    for s in ("safe1", "plain", "prof_g"):
        reg.session_connected(s)
    reg.apply("safe1", "SAFE_BASELINE", None)
    reg.apply("prof_g", "PROFILE_G", None)
    return reg


def test_stand_in_reproduces_the_bypass_without_the_hook(base):
    p = proto(base, Transport("safe1"))
    assert all(core.is_egress_command(p.getCommand(v, ["/bin", "/usr/bin"], cwd)) for v, cwd in VARIANTS)


def test_safe_baseline_denies_every_path_variant_and_other_sessions_answer_offline(base, registry):
    errors = []
    original = hook.install(base, registry, Binder(registry), lambda k, s: errors.append((k, s)))
    try:
        safe, plain, g = (proto(base, Transport(s)) for s in ("safe1", "plain", "prof_g"))
        for v, cwd in VARIANTS:
            assert safe.getCommand(v, ["/bin", "/usr/bin"], cwd) is None, v
            for other in (plain, g):
                cls = other.getCommand(v, ["/bin", "/usr/bin"], cwd)
                assert not core.is_egress_command(cls) and cls.mode == "offline", v
        assert safe.getCommand("/bin/../bin/ls", ["/bin"], "/") is base.commands["/bin/ls"]
        assert errors == []
    finally:
        hook.uninstall(base, original)


def test_profile_lookup_failure_denies_resolved_egress_classes(base, registry, monkeypatch):
    errors = []
    original = hook.install(base, registry, Binder(registry), lambda k, s: errors.append((k, s)))
    try:
        monkeypatch.setattr(registry, "profile_of", lambda sid: (_ for _ in ()).throw(RuntimeError("x")))
        p = proto(base, Transport("plain"))
        assert p.getCommand("./wget", ["/usr/bin"], "/usr/bin") is None
        assert p.getCommand("/bin/../bin/ls", ["/bin"], "/") is base.commands["/bin/ls"]
        assert errors == [("bind:RuntimeError", "plain")] * 2
    finally:
        hook.uninstall(base, original)


def test_is_egress_command_fails_closed_on_unreadable_objects():
    class Weird:
        def __getattribute__(self, name):
            raise RuntimeError("no")
    assert core.is_egress_command(Weird()) is True
    assert core.is_egress_command(None) is False and core.is_egress_command("STOCK:./wget") is False


def test_extension_version_is_v3():
    assert core.EXTENSION_VERSION == "cdp-cowrie-ext-v3"
