"""twisted.trial tests against the real Cowrie 3.1.5 (run in the image build).

Skipped where Cowrie is not importable. These are the runtime checks of the facts the design
established by reading the source: the pinned ``getCommand`` hash, the computed 15-name egress deny
set, and the wrapper's behaviour on the real class. ``RealPluginHealthTests`` starts the real plugin
(``cowrie.output.cdpcontrol.Output``) and reads ``/health`` over loopback HTTP: the regression test for
the HTTP 500 caused by a module object in ``cowrie_version``.
"""
from __future__ import annotations

import json
import os
import types
from pathlib import Path

from twisted.internet import defer, protocol, reactor, task
from twisted.internet.endpoints import TCP4ClientEndpoint
from twisted.trial import unittest

try:
    from . import cdpcontrol_core as core
    from . import cdpcontrol_hook as hook
    from . import cdpcontrol_trial as endpoint_trial
except ImportError:
    import cdpcontrol_core as core  # type: ignore[no-redef]
    import cdpcontrol_hook as hook  # type: ignore[no-redef]
    import cdpcontrol_trial as endpoint_trial  # type: ignore[no-redef]

try:
    import cowrie.shell.protocol as P
except Exception:  # noqa: BLE001
    P = None


def templates_dir() -> Path:
    for candidate in (os.environ.get("CDP_TEMPLATES_PATH"), Path(__file__).parent / "templates" / "profile_g",
                      Path("/cowrie/cowrie-git/cdp/templates/profile_g")):
        if candidate and Path(candidate).is_dir():
            return Path(candidate)
    raise RuntimeError("Profile G templates not found")


class _Transport:
    def __init__(self, sid):
        self.transportId = sid
        self.transport = object()


class RealCowrieHookTests(unittest.TestCase):
    def setUp(self):
        if P is None:
            raise unittest.SkipTest("cowrie is not importable here")
        self.base = P.HoneyPotBaseProtocol

    def test_pins_match_the_running_cowrie(self):
        ok, reason = hook.verify_pins(self.base)
        self.assertTrue(ok, reason)
        self.assertEqual(core.compute_deny_set(self.base.commands), core.PINNED_SAFE_BASELINE_DENY)

    def test_the_wrapper_on_the_real_class(self):
        reg = core.Registry(instance_id="build", clock=lambda: 0.0)
        for s in ("safe00000001", "stock0000001"):
            reg.session_connected(s)
        reg.apply("safe00000001", "SAFE_BASELINE", None)
        errors = []
        original = hook.install(self.base, reg, core.load_templates(templates_dir()), lambda k, s: errors.append(k))
        self.addCleanup(hook.uninstall, self.base, original)
        base = self.base

        class Proto(base):
            def __init__(self, transport):
                self._t = transport

            def getProtoTransport(self):
                return self._t

        safe, stock = Proto(_Transport("safe00000001")), Proto(_Transport("stock0000001"))
        for name in sorted(core.PINNED_SAFE_BASELINE_DENY):
            self.assertIsNone(safe.getCommand(name, ["/bin", "/usr/bin"], "/root"), name)
            self.assertIs(stock.getCommand(name, ["/bin", "/usr/bin"], "/root"), base.commands[name])
        self.assertIs(safe.getCommand("ls", ["/bin"], "/root"), base.commands["ls"])
        reg.apply("safe00000001", "PROFILE_G", None)
        cls = safe.getCommand("uptime", ["/usr/bin"], "/root")
        self.assertEqual(cls.__name__, "Command_txtcmd")
        self.assertIs(stock.getCommand("uptime", ["/usr/bin"], "/root"), base.commands["uptime"])
        self.assertEqual(errors, [])


class RealCowriePathVariantTests(unittest.TestCase):
    """Audit F-15 (D-171): Cowrie's own resolution maps path variants of the egress commands to the same
    command classes; under SAFE_BASELINE every one of them must resolve to "command not found"."""
    VARIANTS = ("./wget", "/usr/bin/../bin/wget", "//usr/bin/wget", "/usr/./bin/curl", "../usr/bin/curl",
                "/usr//bin/curl", "./nc", "../../bin/nc", "/bin/../bin/netcat", "/usr/bin/./tftp", "./ftpget")

    def setUp(self):
        if P is None:
            raise unittest.SkipTest("cowrie is not importable here")
        from cowrie.shell.fs import HoneyPotFilesystem
        self.base = P.HoneyPotBaseProtocol
        self.fs = HoneyPotFilesystem("linux-x64-lsb", "/root")

    def _proto(self, sid):
        base, fs = self.base, self.fs

        class Proto(base):
            def __init__(self, transport):
                self._t = transport
                self.fs = fs

            def getProtoTransport(self):
                return self._t
        return Proto(_Transport(sid))

    def test_path_variants_resolve_to_egress_classes_in_stock_cowrie(self):
        stock = self._proto("stock0000002")
        cwd_for = {"./wget": "/usr/bin", "./nc": "/bin", "./ftpget": "/usr/bin", "../usr/bin/curl": "/root",
                   "../../bin/nc": "/usr/bin"}
        resolved = [stock.getCommand(v, ["/bin", "/usr/bin"], cwd_for.get(v, "/root")) for v in self.VARIANTS]
        egress = [v for v, cls in zip(self.VARIANTS, resolved) if core.is_egress_command(cls)]
        self.assertTrue(egress, "no variant resolved to an egress class; the fixture no longer exercises F-15")

    def test_safe_baseline_denies_every_path_variant(self):
        reg = core.Registry(instance_id="build", clock=lambda: 0.0)
        for s in ("safe00000002", "stock0000002"):
            reg.session_connected(s)
        reg.apply("safe00000002", "SAFE_BASELINE", None)
        errors = []
        original = hook.install(self.base, reg, core.load_templates(templates_dir()), lambda k, s: errors.append(k))
        self.addCleanup(hook.uninstall, self.base, original)
        safe, stock = self._proto("safe00000002"), self._proto("stock0000002")
        cwd_for = {"./wget": "/usr/bin", "./nc": "/bin", "./ftpget": "/usr/bin", "../usr/bin/curl": "/root",
                   "../../bin/nc": "/usr/bin"}
        for v in self.VARIANTS:
            cwd = cwd_for.get(v, "/root")
            stock_cls = stock.getCommand(v, ["/bin", "/usr/bin"], cwd)
            got = safe.getCommand(v, ["/bin", "/usr/bin"], cwd)
            if core.is_egress_command(stock_cls):
                self.assertIsNone(got, v)
            self.assertFalse(core.is_egress_command(got), v)
        self.assertIs(safe.getCommand("ls", ["/bin"], "/root"), self.base.commands["ls"])
        self.assertEqual(errors, [])


class RealPluginHealthTests(unittest.TestCase):
    """Start the real plugin as Cowrie's ``load_plugins`` would (``Output()`` calls ``start()``), with
    the token, a loopback listener and the template path given through Cowrie's environment overrides,
    then read ``/health`` over HTTP. Nothing is supplied to ``ControlState`` by hand."""
    timeout = 20
    ENV = {"COWRIE_OUTPUT_CDPCONTROL_TOKEN": endpoint_trial.TOKEN,
           "COWRIE_OUTPUT_CDPCONTROL_LISTEN_ENDPOINTS": "tcp:0:interface=127.0.0.1"}

    def setUp(self):
        if P is None:
            raise unittest.SkipTest("cowrie is not importable here")
        import cowrie
        import cowrie._version as version_module
        import cowrie.output.cdpcontrol as plugin_module
        self.cowrie, self.version_module = cowrie, version_module
        env = dict(self.ENV, COWRIE_OUTPUT_CDPCONTROL_TEMPLATES_PATH=str(templates_dir()))
        for key, value in env.items():
            self.addCleanup(self._restore_env, key, os.environ.get(key))
            os.environ[key] = value
        self.clients = []
        self.plugin = plugin_module.Output()
        self.addCleanup(self._stop_plugin)                     # runs even if an assertion below fails
        self.assertTrue(self.plugin.enabled)
        self.assertEqual(len(self.plugin.ports), 1)
        self.portno = self.plugin.ports[0].getHost().port

    @staticmethod
    def _restore_env(key, previous):
        if previous is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = previous

    @defer.inlineCallbacks
    def _stop_plugin(self):
        for c in self.clients:
            if c.transport and c.transport.connected:
                c.transport.abortConnection()
        self.plugin.stop()                                    # stops the sweep, the listener, uninstalls the hook
        yield task.deferLater(reactor, 0.05, lambda: None)

    @defer.inlineCallbacks
    def get_health(self, token):
        ep = TCP4ClientEndpoint(reactor, "127.0.0.1", self.portno)
        client = yield ep.connect(protocol.Factory.forProtocol(endpoint_trial.RawClient))
        self.clients.append(client)
        client.transport.write(endpoint_trial.raw_http("GET", "/internal/v1/health", token=token))
        resp = yield client.done
        return resp

    def test_the_pinned_cowrie_binds_a_module_to_its_package_version(self):
        """The fact behind the 500: ``cowrie.__version__`` is the ``cowrie._version`` module."""
        self.assertIsInstance(self.cowrie.__version__, types.ModuleType)
        self.assertIs(self.cowrie.__version__, self.version_module)
        self.assertEqual(type(self.version_module.__version__), str)

    def test_plugin_metadata_carries_the_real_version_string(self):
        info = self.plugin.state.info
        self.assertEqual(tuple(info), core.HEALTH_INFO_KEYS)
        self.assertEqual(info["cowrie_version"], self.version_module.__version__)
        self.assertEqual(info["cowrie_version"], core.COWRIE_VERSION_PINNED)          # the base image pin
        health = self.plugin.state.health()
        self.assertEqual(json.loads(core.encode_json(health)), health)

    @defer.inlineCallbacks
    def test_authenticated_health_is_200_json_and_unauthenticated_is_401(self):
        resp = yield self.get_health(endpoint_trial.TOKEN)
        status, headers, payload = endpoint_trial.parse(resp)
        self.assertEqual(status, 200)
        self.assertEqual(headers.get(b"content-type"), b"application/json")
        body = json.loads(resp.partition(b"\r\n\r\n")[2].decode())
        self.assertIsInstance(body, dict)
        self.assertEqual(body["cowrie_version"], self.version_module.__version__)
        self.assertEqual(type(body["cowrie_version"]), str)
        self.assertLessEqual(set(core.HEALTH_INFO_KEYS), set(body))
        self.assertEqual((body["extension_version"], body["hook_ok"], body["supported_profiles"]),
                         ("cdp-cowrie-ext-v2", True, ["PROFILE_A", "PROFILE_G", "SAFE_BASELINE"]))
        status, _, payload = endpoint_trial.parse((yield self.get_health(None)))
        self.assertEqual((status, payload), (401, None))
