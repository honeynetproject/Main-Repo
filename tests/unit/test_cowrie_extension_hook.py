"""The v3 command-resolution hook against a stand-in protocol class (Phase 13 v2; adapted from the v2 tests).

The stand-in is written by this test (no Cowrie code is copied); the pinned source hash is monkeypatched to the
stand-in's own hash, so these tests prove the pin verification and the fail-closed logic. The binder used here is
built on the real ``cdpdeception_core.decide`` but returns marker classes instead of Cowrie command classes. The real
pins, binder and classes are exercised against Cowrie 3.1.5 by ``cowrie/extension/cdpcontrol_hook_trial.py`` and
``cdpdeception_trial.py`` (image build, or a local Cowrie copy).

Adaptations from v2 (listed in the Phase 13 v2 report): ``install`` takes a binder instead of the six templates;
``verify_pins`` takes the running targets and returns one result per pin; a session without an entry, or without a
``transportId``, now answers egress commands offline instead of stock (D-218). The fail-closed rules are unchanged:
a session lookup or binder failure denies every egress class and leaves everything else stock."""
import importlib.util
import sys
import weakref
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "cowrie" / "extension"))
import cdpcontrol_core as core  # noqa: E402
import cdpcontrol_hook as hook  # noqa: E402
import cdpdeception_core as dc  # noqa: E402

STANDIN = '''
class HoneyPotBaseProtocol:
    commands = {}

    def getProtoTransport(self):
        return self._transport

    def getCommand(self, cmd, paths, cwd):
        return self.commands.get(cmd, "STOCK:" + cmd)


class PipeProtocol:
    def __init__(self, protocol, cwd):
        self.protocol, self.cwd, self.error_prefix, self.errors = protocol, cwd, "-bash: ", []

    def _emit_redirection_error(self, message):
        self.errors.append(message)

    def _prepare_output_file(self, target, append):
        return {"virtual": target}
'''
EGRESS = {"cowrie.commands.wget": ["/usr/bin/wget", "wget", "/usr/bin/dget", "dget"],
          "cowrie.commands.curl": ["/usr/bin/curl", "curl"], "cowrie.commands.tftp": ["/usr/bin/tftp", "tftp"],
          "cowrie.commands.ftpget": ["/usr/bin/ftpget", "ftpget"],
          "cowrie.commands.nc": ["/bin/nc", "nc", "/usr/bin/nc", "netcat", "/bin/netcat"]}


class Transport:
    def __init__(self, sid):
        self.transportId = sid
        self.transport = object()


class DecideBinder:
    """``decide`` mapped to marker classes: deny -> None, stock -> the stock class, else a project marker."""

    def __init__(self, registry):
        self.registry, self.calls = registry, []

    def bind(self, proto, sid, cmd, paths, cwd, resolved):
        d = dc.decide(self.registry.profile_of(sid), cmd, getattr(resolved, "__module__", None))
        self.calls.append((sid, cmd, d.kind))
        if d.kind == "deny":
            return None
        if d.kind == "stock":
            return resolved
        return type(f"Command_cdp_{d.tool}", (), {"__module__": "cdpdeception_cowrie", "decision": d})

    def redirect_refusal(self, pp, target):
        if self.registry.profile_of(getattr(pp.protocol.getProtoTransport(), "transportId", None)) != "PROFILE_F":
            return None
        op = dc.friction_path_class(target)
        return None if op is None else dc.friction_target_message("redirect", target, pp.error_prefix)


@pytest.fixture
def mod(tmp_path, monkeypatch):
    path = tmp_path / "protocol_standin.py"
    path.write_text(STANDIN)
    spec = importlib.util.spec_from_file_location("protocol_standin", path)
    m = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, "protocol_standin", m)          # inspect resolves classes through sys.modules
    spec.loader.exec_module(m)
    cls = m.HoneyPotBaseProtocol
    for module, names in EGRESS.items():
        c = type("Command_egress", (), {"__module__": module})
        for n in names:
            cls.commands[n] = c
    cls.commands["ls"] = type("Command_ls", (), {"__module__": "cowrie.commands.ls"})
    cls.commands["uptime"] = type("Command_uptime", (), {"__module__": "cowrie.commands.uptime"})
    m.path = path
    return m


@pytest.fixture
def base(mod):
    return mod.HoneyPotBaseProtocol


def standin_pins(mod):
    """PINS whose getCommand entry is the stand-in's own hash, and targets for it."""
    sha = core.function_source_sha256(mod.path, "HoneyPotBaseProtocol", "getCommand")
    pins = {core.GETCOMMAND_PIN: ("shell/protocol.py", "HoneyPotBaseProtocol", "getCommand", sha)}
    return pins, {core.GETCOMMAND_PIN: (mod.HoneyPotBaseProtocol, "getCommand")}


def proto(cls, transport):
    p = object.__new__(cls)
    p._transport = transport
    return p


def registry():
    r = core.Registry(instance_id="i", clock=lambda: 0.0, seed_fn=lambda s: 1)
    r.set_applicable(core.PROFILES)
    return r


def test_verify_pins_accepts_only_the_pinned_source(mod):
    pins, targets = standin_pins(mod)
    assert {n: r.ok for n, r in hook.verify_pins(targets, pins).items()} == {core.GETCOMMAND_PIN: True}
    bad = {core.GETCOMMAND_PIN: pins[core.GETCOMMAND_PIN][:3] + ("0" * 64,)}
    res = hook.verify_pins(targets, bad)[core.GETCOMMAND_PIN]
    assert not res.ok and res.actual == pins[core.GETCOMMAND_PIN][3]
    assert not hook.verify_pins({}, pins)[core.GETCOMMAND_PIN].ok              # a missing target fails its pin
    assert set(hook.verify_pins({})) == set(core.PINS)


def test_deny_set_check_rejects_a_changed_table(base):
    assert hook.deny_set_ok(base)[0]
    del base.commands["netcat"]
    ok, computed = hook.deny_set_ok(base)
    assert not ok and "netcat" not in computed


def test_resolution_per_session_and_stock_fallthrough(base):
    reg = registry()
    for s in ("safe1", "prof_g", "plain"):
        reg.session_connected(s)
    reg.apply("safe1", "SAFE_BASELINE", None)
    reg.apply("prof_g", "PROFILE_G", None)
    errors = []
    original = hook.install(base, reg, DecideBinder(reg), lambda k, s: errors.append((k, s)))
    try:
        safe, g, plain, no_sid = (proto(base, Transport("safe1")), proto(base, Transport("prof_g")),
                                  proto(base, Transport("plain")), proto(base, object()))
        for name in core.PINNED_SAFE_BASELINE_DENY:
            assert safe.getCommand(name, [], "/") is None                       # Cowrie: command not found
            for other in (plain, g, no_sid):                                    # D-218: offline, never stock
                cls = other.getCommand(name, [], "/")
                assert cls.__name__.startswith("Command_cdp_") and cls.decision.mode == "offline"
                assert not core.is_egress_command(cls)
        assert safe.getCommand("ls", [], "/") is base.commands["ls"]
        assert safe.getCommand("./wget", [], "/") == "STOCK:./wget"            # unresolved by stock: stock answer
        assert g.getCommand("uptime", [], "/").decision.kind == "template"
        assert g.getCommand("ls", [], "/") is base.commands["ls"]
        assert errors == []
        assert reg._refs.keys() >= {"safe1", "prof_g", "plain"}
    finally:
        hook.uninstall(base, original)
    assert base.getCommand is original and not getattr(base.getCommand, hook.MARKER, False)


def test_session_lookup_failure_denies_egress_and_reports(base):
    reg = registry()
    errors = []
    original = hook.install(base, reg, DecideBinder(reg), lambda k, s: errors.append((k, s)))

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


def test_binder_failure_denies_egress_even_for_a_profile_a_session(base, monkeypatch):
    reg = registry()
    reg.session_connected("s1")
    binder = DecideBinder(reg)
    errors = []
    original = hook.install(base, reg, binder, lambda k, s: errors.append((k, s)))
    try:
        monkeypatch.setattr(binder, "bind", lambda *a: (_ for _ in ()).throw(KeyError("corrupt")))
        p = proto(base, Transport("s1"))
        assert p.getCommand("nc", [], "/") is None and p.getCommand("/usr/bin/curl", [], "/") is None
        assert p.getCommand("ls", [], "/") is base.commands["ls"]
        assert errors == [("bind:KeyError", "s1")] * 3
    finally:
        hook.uninstall(base, original)


def test_a_binder_that_returns_a_stock_egress_class_is_overruled(base, monkeypatch):
    reg = registry()
    binder = DecideBinder(reg)
    errors = []
    original = hook.install(base, reg, binder, lambda k, s: errors.append((k, s)))
    try:
        monkeypatch.setattr(binder, "bind", lambda proto, sid, cmd, paths, cwd, resolved: resolved)
        assert proto(base, Transport("s1")).getCommand("wget", [], "/") is None
        assert errors == [("bind:egress_class_returned", "s1")]
    finally:
        hook.uninstall(base, original)


def test_double_install_is_refused_and_pins_detect_a_wrapped_method(mod, base):
    reg = registry()
    pins, targets = standin_pins(mod)
    original = hook.install(base, reg, DecideBinder(reg), lambda k, s: None)
    try:
        with pytest.raises(RuntimeError):
            hook.install(base, reg, DecideBinder(reg), lambda k, s: None)
        res = hook.verify_pins(targets, pins)[core.GETCOMMAND_PIN]
        assert not res.ok and res.actual == "wrapped"
    finally:
        hook.uninstall(base, original)


def test_the_weak_reference_lets_the_sweep_see_a_closed_transport(base):
    reg = registry()
    reg.session_connected("s1")
    reg.apply("s1", "PROFILE_G", None)
    original = hook.install(base, reg, DecideBinder(reg), lambda k, s: None)
    try:
        t = Transport("s1")
        proto(base, t).getCommand("uptime", [], "/")
        assert reg.sweep() == []
        t.transport = None                                                      # Cowrie's connectionLost
        assert reg.sweep() == ["s1"]
    finally:
        hook.uninstall(base, original)


def test_redirect_hook_refuses_persistence_targets_under_f_only(mod):
    reg = registry()
    for s in ("f1", "a1"):
        reg.session_connected(s)
    reg.apply("f1", "PROFILE_F", None)
    pipe = mod.PipeProtocol
    errors = []
    original = hook.install_redirect_hook(pipe, DecideBinder(reg), lambda k, s: errors.append(k))
    try:
        f_pp = pipe(proto(mod.HoneyPotBaseProtocol, Transport("f1")), "/root")
        assert f_pp._prepare_output_file("/root/.ssh/authorized_keys", True) is None
        assert f_pp.errors == ["-bash: /root/.ssh/authorized_keys: Operation not permitted\n"]
        assert f_pp._prepare_output_file("/tmp/x", False) == {"virtual": "/tmp/x"}
        a_pp = pipe(proto(mod.HoneyPotBaseProtocol, Transport("a1")), "/root")
        assert a_pp._prepare_output_file("/root/.ssh/authorized_keys", True) == {"virtual": "/root/.ssh/authorized_keys"}
        with pytest.raises(RuntimeError):
            hook.install_redirect_hook(pipe, DecideBinder(reg), lambda k, s: None)
    finally:
        hook.uninstall_redirect_hook(pipe, original)
    assert not getattr(pipe._prepare_output_file, hook.MARKER, False)


def test_a_failing_redirect_binder_falls_back_to_cowrie(mod):
    class Raising:
        def redirect_refusal(self, pp, target):
            raise ValueError("x")
    pipe = mod.PipeProtocol
    errors = []
    original = hook.install_redirect_hook(pipe, Raising(), lambda k, s: errors.append(k))
    try:
        pp = pipe(proto(mod.HoneyPotBaseProtocol, Transport("s")), "/")
        assert pp._prepare_output_file("/etc/passwd", False) == {"virtual": "/etc/passwd"}
        assert errors == ["redirect:ValueError"]
    finally:
        hook.uninstall_redirect_hook(pipe, original)


def test_purge_egress_removes_every_egress_name(base):
    removed = hook.purge_egress(base)
    assert set(removed) == core.PINNED_SAFE_BASELINE_DENY
    assert not any(core.is_egress_command(c) for c in base.commands.values()) and "ls" in base.commands
    assert hook.purge_egress(type("X", (), {})) == []
