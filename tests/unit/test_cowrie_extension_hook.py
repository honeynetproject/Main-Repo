"""Phase 13 second pass: the command-resolution hook against a stand-in protocol class.

The stand-in is written by this test (no Cowrie code is copied); the pinned source hash is
monkeypatched to the stand-in's own hash, so these tests prove the verification and fail-closed
logic. The real pins are verified against the real Cowrie class inside the image build
(``cowrie/extension/cdpcontrol_hook_trial.py``)."""
import importlib.util
import sys
import weakref
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "cowrie" / "extension"))
import cdpcontrol_core as core  # noqa: E402
import cdpcontrol_hook as hook  # noqa: E402

STANDIN = '''
class HoneyPotBaseProtocol:
    commands = {}

    def txtcmd(self, txt):
        class Command_txtcmd:
            body = txt
        return Command_txtcmd

    def getProtoTransport(self):
        return self._transport

    def getCommand(self, cmd, paths, cwd):
        return self.commands.get(cmd, "STOCK:" + cmd)
'''
EGRESS = {"cowrie.commands.wget": ["/usr/bin/wget", "wget", "/usr/bin/dget", "dget"],
          "cowrie.commands.curl": ["/usr/bin/curl", "curl"], "cowrie.commands.tftp": ["/usr/bin/tftp", "tftp"],
          "cowrie.commands.ftpget": ["/usr/bin/ftpget", "ftpget"],
          "cowrie.commands.nc": ["/bin/nc", "nc", "/usr/bin/nc", "netcat", "/bin/netcat"]}


class Transport:
    def __init__(self, sid):
        self.transportId = sid
        self.transport = object()


@pytest.fixture
def base(tmp_path, monkeypatch):
    path = tmp_path / "protocol_standin.py"
    path.write_text(STANDIN)
    spec = importlib.util.spec_from_file_location("protocol_standin", path)
    mod = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, "protocol_standin", mod)      # inspect resolves classes through sys.modules
    spec.loader.exec_module(mod)
    cls = mod.HoneyPotBaseProtocol
    for module, names in EGRESS.items():
        c = type("Command_egress", (), {"__module__": module})
        for n in names:
            cls.commands[n] = c
    cls.commands["ls"] = type("Command_ls", (), {"__module__": "cowrie.commands.ls"})
    monkeypatch.setattr(core, "PINNED_GETCOMMAND_SHA256",
                        core.function_source_sha256(path, "HoneyPotBaseProtocol", "getCommand"))
    return cls


def proto(cls, transport):
    p = object.__new__(cls)
    p._transport = transport
    return p


@pytest.fixture
def templates():
    return core.load_templates(ROOT / "cowrie" / "extension" / "templates" / "profile_g")


def test_verify_pins_accepts_only_the_pinned_source_and_deny_set(base, monkeypatch):
    assert hook.verify_pins(base) == (True, "pins verified")
    monkeypatch.setattr(core, "PINNED_GETCOMMAND_SHA256", "0" * 64)
    ok, reason = hook.verify_pins(base)
    assert not ok and "differs from the pin" in reason


def test_verify_pins_rejects_a_changed_deny_set(base):
    del base.commands["netcat"]
    ok, reason = hook.verify_pins(base)
    assert not ok and "deny set" in reason


def test_resolution_per_session_and_stock_fallthrough(base, templates):
    reg = core.Registry(instance_id="i", clock=lambda: 0.0)
    for s in ("safe1", "prof_g", "plain"):
        reg.session_connected(s)
    reg.apply("safe1", "SAFE_BASELINE", None)
    reg.apply("prof_g", "PROFILE_G", None)
    errors = []
    original = hook.install(base, reg, templates, lambda k, s: errors.append((k, s)))
    try:
        safe, g, plain, no_sid = (proto(base, Transport("safe1")), proto(base, Transport("prof_g")),
                                  proto(base, Transport("plain")), proto(base, object()))
        for name in core.PINNED_SAFE_BASELINE_DENY:
            assert safe.getCommand(name, [], "/") is None                       # Cowrie: command not found
            assert plain.getCommand(name, [], "/") is base.commands[name]       # other sessions: stock
            assert g.getCommand(name, [], "/") is base.commands[name]
            assert no_sid.getCommand(name, [], "/") is base.commands[name]      # no transportId: stock
        assert safe.getCommand("ls", [], "/") is base.commands["ls"]
        assert safe.getCommand("./wget", [], "/") == "STOCK:./wget"            # relative path left to Cowrie
        cls = g.getCommand("/usr/bin/uptime", [], "/")
        assert cls.__name__ == "Command_txtcmd" and cls.body == templates["uptime"]
        assert g.getCommand("ls", [], "/") is base.commands["ls"]
        assert errors == []
        assert reg._refs.keys() >= {"safe1", "prof_g", "plain"}
    finally:
        hook.uninstall(base, original)
    assert base.getCommand is original and not getattr(base.getCommand, hook.MARKER, False)


def test_session_lookup_failure_denies_egress_and_reports(base, templates):
    reg = core.Registry(instance_id="i", clock=lambda: 0.0)
    errors = []
    original = hook.install(base, reg, templates, lambda k, s: errors.append((k, s)))

    class Broken:
        def getProtoTransport(self):
            raise RuntimeError("terminal gone")
    try:
        p = object.__new__(base)
        p.getProtoTransport = Broken().getProtoTransport
        for name in core.PINNED_SAFE_BASELINE_DENY:
            assert p.getCommand(name, [], "/") is None                          # fail closed
        assert p.getCommand("ls", [], "/") is base.commands["ls"]
        assert errors[0] == ("session_lookup:RuntimeError", None) and len(errors) == 16
    finally:
        hook.uninstall(base, original)


def test_registry_failure_denies_egress_even_for_a_stock_session(base, templates, monkeypatch):
    reg = core.Registry(instance_id="i", clock=lambda: 0.0)
    reg.session_connected("s1")                                                 # stock (no profile)
    errors = []
    original = hook.install(base, reg, templates, lambda k, s: errors.append((k, s)))
    try:
        monkeypatch.setattr(reg, "resolve", lambda *a, **k: (_ for _ in ()).throw(KeyError("corrupt")))
        p = proto(base, Transport("s1"))
        assert p.getCommand("nc", [], "/") is None and p.getCommand("/usr/bin/curl", [], "/") is None
        assert p.getCommand("ls", [], "/") is base.commands["ls"]
        assert errors == [("resolve:KeyError", "s1")] * 3
    finally:
        hook.uninstall(base, original)


def test_double_install_is_refused_and_pins_detect_a_wrapped_method(base, templates):
    reg = core.Registry(instance_id="i", clock=lambda: 0.0)
    original = hook.install(base, reg, templates, lambda k, s: None)
    try:
        with pytest.raises(RuntimeError):
            hook.install(base, reg, templates, lambda k, s: None)
        assert hook.verify_pins(base) == (False, "getCommand is already wrapped")
    finally:
        hook.uninstall(base, original)


def test_the_weak_reference_lets_the_sweep_see_a_closed_transport(base, templates):
    reg = core.Registry(instance_id="i", clock=lambda: 0.0)
    reg.session_connected("s1")
    reg.apply("s1", "PROFILE_G", None)
    original = hook.install(base, reg, templates, lambda k, s: None)
    try:
        t = Transport("s1")
        proto(base, t).getCommand("uptime", [], "/")
        assert reg.sweep() == []
        t.transport = None                                                      # Cowrie's connectionLost
        assert reg.sweep() == ["s1"]
    finally:
        hook.uninstall(base, original)
