"""twisted.trial tests of the v3 hooks and plugin against the real Cowrie 3.1.5 (run in the image build).

Skipped where Cowrie is not importable. They check, on the running classes:
- every pin of ``cdpcontrol_core.PINS`` and the computed 15-name egress deny set;
- the fail-closed rule of the ``getCommand`` wrapper (a binder that raises or returns an egress class);
- that every path variant of the egress commands (D-171) resolves to deny under SAFE_BASELINE and to a project class
  (never the stock egress class) in every other profile and in a session without an entry (D-218);
- the real plugin, started as Cowrie's ``load_plugins`` would, serving ``/health`` v3 over loopback HTTP.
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
    from . import cdpdeception_core as dc
except ImportError:
    import cdpcontrol_core as core  # type: ignore[no-redef]
    import cdpcontrol_hook as hook  # type: ignore[no-redef]
    import cdpcontrol_trial as endpoint_trial  # type: ignore[no-redef]
    import cdpdeception_core as dc  # type: ignore[no-redef]

try:
    import cowrie.shell.protocol as P
except Exception:  # noqa: BLE001
    P = None


def require_cowrie(test, module) -> None:
    """Skip without Cowrie, except where ``CDP_REQUIRE_COWRIE=1`` (the image build): there a missing Cowrie fails."""
    if module is None:
        if os.environ.get("CDP_REQUIRE_COWRIE") == "1":
            test.fail("cowrie is not importable but CDP_REQUIRE_COWRIE=1")
        raise unittest.SkipTest("cowrie is not importable here")


def content_dir() -> Path:
    for candidate in (os.environ.get("CDP_CONTENT_PATH"), Path(__file__).parent / "content",
                      Path("/cowrie/cowrie-git/cdp/content")):
        if candidate and (Path(candidate) / "manifest.json").is_file():
            return Path(candidate)
    raise RuntimeError("deception content not found")


class _Transport:
    def __init__(self, sid):
        self.transportId = sid
        self.transport = object()


class RealCowriePinTests(unittest.TestCase):
    def setUp(self):
        require_cowrie(self, P)
        from . import cdpcontrol as plugin_module
        self.targets = plugin_module.pin_targets()

    def test_every_pin_matches_the_running_cowrie(self):
        results = hook.verify_pins(self.targets)
        self.assertEqual(set(results), set(core.PINS))
        bad = {n: r.to_dict() for n, r in results.items() if not r.ok}
        self.assertEqual(bad, {})
        ok, computed = hook.deny_set_ok(P.HoneyPotBaseProtocol)
        self.assertTrue(ok, computed)

    def test_a_changed_internal_fails_only_its_pin_and_the_modules_that_need_it(self):
        expected = dict(core.PINS)
        rel, cls, fn, _ = expected["Command_ssh"]
        expected["Command_ssh"] = (rel, cls, fn, "0" * 64)
        results = hook.verify_pins(self.targets, expected)
        self.assertFalse(results["Command_ssh"].ok)
        content = dc.load_content(content_dir())
        health = core.module_health(results, content, hook_installed=True, lab_verified=core.MODULES)
        self.assertFalse(health[dc.M_BREADCRUMB].applicable)
        self.assertTrue(health[dc.M_DECOY].verified and health[dc.M_NET_OFFLINE].verified)
        self.assertNotIn("PROFILE_E", core.profiles_where(health, "applicable"))
        self.assertIn("PROFILE_D", core.profiles_where(health, "verified"))


class _RaisingBinder:
    def bind(self, *a):
        raise RuntimeError("boom")

    def redirect_refusal(self, *a):
        raise RuntimeError("boom")


class _EgressBinder:
    def bind(self, proto, sid, cmd, paths, cwd, resolved):
        return resolved


class RealCowrieFailClosedTests(unittest.TestCase):
    def setUp(self):
        require_cowrie(self, P)
        self.base = P.HoneyPotBaseProtocol
        self.registry = core.Registry(instance_id="build", clock=lambda: 0.0)
        self.registry.session_connected("sess00000001")
        base = self.base

        class Proto(base):
            def __init__(self, transport):
                self._t = transport

            def getProtoTransport(self):
                return self._t
        self.proto = Proto(_Transport("sess00000001"))

    def _install(self, binder):
        errors = []
        original = hook.install(self.base, self.registry, binder, lambda k, s: errors.append(k))
        self.addCleanup(hook.uninstall, self.base, original)
        return errors

    def test_a_raising_binder_denies_egress_and_keeps_everything_else_stock(self):
        errors = self._install(_RaisingBinder())
        for name in sorted(core.PINNED_SAFE_BASELINE_DENY):
            self.assertIsNone(self.proto.getCommand(name, ["/bin", "/usr/bin"], "/root"), name)
        self.assertIs(self.proto.getCommand("ls", ["/bin"], "/root"), self.base.commands["ls"])
        self.assertTrue(errors and all(e == "bind:RuntimeError" for e in errors))

    def test_a_binder_returning_a_stock_egress_class_is_overruled(self):
        errors = self._install(_EgressBinder())
        self.assertIsNone(self.proto.getCommand("wget", ["/usr/bin"], "/root"))
        self.assertEqual(errors, ["bind:egress_class_returned"])

    def test_purge_removes_every_egress_name_from_a_command_table(self):
        table = dict(self.base.commands)
        fake = type("Base", (), {"commands": table})
        removed = hook.purge_egress(fake)
        self.assertEqual(set(removed), core.PINNED_SAFE_BASELINE_DENY)
        self.assertFalse(any(core.is_egress_command(c) for c in table.values()))
        self.assertIn("ls", table)


class RealCowriePathVariantTests(unittest.TestCase):
    """D-171 + D-218: path variants of the egress commands never reach a stock egress class in any profile."""
    VARIANTS = ("./wget", "/usr/bin/../bin/wget", "//usr/bin/wget", "/usr/./bin/curl", "../usr/bin/curl",
                "/usr//bin/curl", "./nc", "../../bin/nc", "/bin/../bin/netcat", "/usr/bin/./tftp", "./ftpget")
    CWD = {"./wget": "/usr/bin", "./nc": "/bin", "./ftpget": "/usr/bin", "../usr/bin/curl": "/root",
           "../../bin/nc": "/usr/bin"}

    def setUp(self):
        require_cowrie(self, P)
        from cowrie.shell.fs import HoneyPotFilesystem
        from . import cdpdeception_cowrie as binding
        self.base = P.HoneyPotBaseProtocol
        self.fs = HoneyPotFilesystem("linux-x64-lsb", "/root")
        self.registry = core.Registry(instance_id="build", clock=lambda: 0.0, seed_fn=lambda s: 1)
        self.registry.set_applicable(core.PROFILES)
        self.binder = binding.Binder(self.registry, dc.load_content(content_dir()))

    def _proto(self, sid):
        base, fs = self.base, self.fs

        class Proto(base):
            def __init__(self, transport):
                self._t = transport
                self.fs = fs
                self.events = None

            def getProtoTransport(self):
                return self._t
        return Proto(_Transport(sid))

    def test_path_variants_resolve_to_egress_classes_in_stock_cowrie(self):
        stock = self._proto("stock0000002")
        resolved = [stock.getCommand(v, ["/bin", "/usr/bin"], self.CWD.get(v, "/root")) for v in self.VARIANTS]
        self.assertTrue([v for v, cls in zip(self.VARIANTS, resolved) if core.is_egress_command(cls)],
                        "no variant resolved to an egress class; the fixture no longer exercises F-15")

    def test_every_profile_answers_every_variant_without_a_stock_egress_class(self):
        sids = {p: f"s{i:011d}" for i, p in enumerate(core.PROFILES)}
        for profile, sid in sids.items():
            self.registry.session_connected(sid)
            self.registry.apply(sid, profile, None)
        self.registry.session_connected("noentry00001")
        errors = []
        original = hook.install(self.base, self.registry, self.binder, lambda k, s: errors.append(k))
        self.addCleanup(hook.uninstall, self.base, original)
        for profile, sid in list(sids.items()) + [("PROFILE_A", "noentry00001")]:
            proto = self._proto(sid)
            for v in self.VARIANTS + tuple(sorted(core.PINNED_SAFE_BASELINE_DENY)):
                cwd = self.CWD.get(v, "/root")
                got = proto.getCommand(v, ["/bin", "/usr/bin"], cwd)
                self.assertFalse(core.is_egress_command(got), (profile, v))
                stock_cls = original(proto, v, ["/bin", "/usr/bin"], cwd)     # Cowrie's own resolution
                if core.is_egress_command(stock_cls):
                    if profile == dc.SAFE_BASELINE:
                        self.assertIsNone(got, (profile, v))
                    else:
                        self.assertTrue(got is not None and got.__name__.startswith("Command_cdp_"), (profile, v))
        self.assertIs(self._proto(sids["PROFILE_A"]).getCommand("ls", ["/bin"], "/root"), self.base.commands["ls"])
        self.assertEqual(errors, [])


class RealPluginHealthTests(unittest.TestCase):
    """Start the real plugin as Cowrie's ``load_plugins`` would (``Output()`` calls ``start()``), with the token, a
    loopback listener and the content path given through Cowrie's environment overrides, then read ``/health``."""
    timeout = 20
    ENV = {"COWRIE_OUTPUT_CDPCONTROL_TOKEN": endpoint_trial.TOKEN,
           "COWRIE_OUTPUT_CDPCONTROL_LISTEN_ENDPOINTS": "tcp:0:interface=127.0.0.1"}

    def setUp(self):
        require_cowrie(self, P)
        import cowrie
        import cowrie._version as version_module
        from . import cdpcontrol as plugin_module
        self.cowrie, self.version_module = cowrie, version_module
        env = dict(self.ENV, COWRIE_OUTPUT_CDPCONTROL_CONTENT_PATH=str(content_dir()),
                   COWRIE_OUTPUT_CDPCONTROL_LAB_VERIFIED_MODULES=self.lab_verified())
        for key, value in env.items():
            self.addCleanup(self._restore_env, key, os.environ.get(key))
            os.environ[key] = value
        self.clients = []
        self.plugin = plugin_module.Output()
        self.addCleanup(self._stop_plugin)
        self.assertTrue(self.plugin.enabled)
        self.assertEqual(len(self.plugin.ports), 1)
        self.portno = self.plugin.ports[0].getHost().port

    def lab_verified(self) -> str:
        return ""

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
        self.plugin.stop()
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
        self.assertIsInstance(self.cowrie.__version__, types.ModuleType)
        self.assertIs(self.cowrie.__version__, self.version_module)
        self.assertEqual(type(self.version_module.__version__), str)

    def test_plugin_metadata_carries_the_real_version_string(self):
        info = self.plugin.state.info
        self.assertEqual(tuple(info), core.HEALTH_INFO_KEYS)
        self.assertEqual(info["cowrie_version"], core.COWRIE_VERSION_PINNED)
        health = self.plugin.state.health()
        self.assertEqual(json.loads(core.encode_json(health)), health)

    @defer.inlineCallbacks
    def test_health_v3_over_http_and_401_without_token(self):
        resp = yield self.get_health(endpoint_trial.TOKEN)
        status, headers, _ = endpoint_trial.parse(resp)
        self.assertEqual(status, 200)
        body = json.loads(resp.partition(b"\r\n\r\n")[2].decode())
        self.assertEqual((body["extension_version"], body["hook_ok"], body["deny_set_ok"]),
                         ("cdp-cowrie-ext-v3", True, True))
        self.assertEqual(body["applicable_profiles"], sorted(core.PROFILES))
        self.assertEqual(body["supported_profiles"], [])                 # nothing lab-verified yet (D-233)
        self.assertEqual(set(body["modules"]), set(core.MODULES))
        self.assertTrue(all(m["pin_ok"] and m["content_ok"] and m["applicable"] and not m["verified"]
                            for m in body["modules"].values()))
        self.assertTrue(all(p["ok"] for p in body["pins"].values()))
        self.assertEqual(body["delay_bounds"], core.delay_bounds())
        self.assertTrue(all(s["ok"] for s in body["content"].values()))
        self.assertIsNone(body["egress_fallback"])
        status, _, payload = endpoint_trial.parse((yield self.get_health(None)))
        self.assertEqual((status, payload), (401, None))


class RealPluginLabVerifiedTests(RealPluginHealthTests):
    """With ``lab_verified_modules`` listing the modules of SAFE_BASELINE, A and G, exactly those are supported."""

    def lab_verified(self) -> str:
        return "M-NET-DENY M-NET-OFFLINE M-TEMPLATES-CTX bogus"

    @defer.inlineCallbacks
    def test_health_v3_over_http_and_401_without_token(self):
        resp = yield self.get_health(endpoint_trial.TOKEN)
        body = json.loads(resp.partition(b"\r\n\r\n")[2].decode())
        self.assertEqual(body["supported_profiles"], ["PROFILE_A", "PROFILE_G", "SAFE_BASELINE"])
        self.assertEqual(body["lab_verified_modules"], ["M-NET-DENY", "M-NET-OFFLINE", "M-TEMPLATES-CTX"])
        self.assertEqual(body["applicable_profiles"], sorted(core.PROFILES))
