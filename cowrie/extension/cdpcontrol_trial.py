"""twisted.trial tests for the control endpoint of extension v3 (design v3 H1-H8 plus the API contract, D-233).

Runs in two places: inside the project image build (``python3 -m twisted.trial cowrie.output.cdpcontrol_trial``)
and in any environment with the pinned Twisted (``python -m twisted.trial cdpcontrol_trial`` from this
directory). Real loopback connections, no Cowrie import. ``twisted.web.http._getContentFile`` is
patched to raise for the whole run: the request path must never reach Twisted's body buffering,
which would spill large bodies to a temporary file on the reactor thread.
"""
from __future__ import annotations

import importlib
import json
import time
import types

from twisted.internet import defer, protocol, reactor, task
from twisted.internet.endpoints import TCP4ClientEndpoint
from twisted.trial import unittest
from twisted.web import http

try:
    from . import cdpcontrol_core as core
    from . import cdpcontrol_http as H
except ImportError:
    import cdpcontrol_core as core  # type: ignore[no-redef]
    import cdpcontrol_http as H  # type: ignore[no-redef]

TOKEN = "t" * 40
SID = "abc123abc123"
DID = "12345678-1234-4123-8123-123456789abc"
STARTED_AT = "2026-11-17T00:00:00.000000Z"
DYNAMIC_HEALTH_KEYS = {"instance_id", "hook_ok", "hook_installed", "resolve_errors", "callback_errors",
                       "applicable_profiles", "supported_profiles", "unauthorized_total", "rejected_total",
                       "refused_connections", "limiter", "live_sessions", "entries", "applied_total", "purged_total",
                       "cap"}
ALL_PROFILES = sorted(core.PROFILES)


def fake_health_extra(applicable=ALL_PROFILES, supported=("PROFILE_A", "SAFE_BASELINE")):
    """What the plugin's health source returns: per-module health is the plugin's; here only the profile lists."""
    return lambda: {"applicable_profiles": sorted(applicable), "supported_profiles": sorted(supported),
                    "modules": {}, "lab_verified_modules": []}


def cowrie_3_1_5_importer():
    """An importer showing Cowrie 3.1.5's layout: ``cowrie._version`` holds the string and the package's
    ``__version__`` is that module (the binding that put a module object into /health)."""
    version_module = types.ModuleType("cowrie._version")
    version_module.__version__ = version_module.version = "3.1.5"
    package = types.ModuleType("cowrie")
    package.__version__ = version_module
    modules = {"cowrie": package, "cowrie._version": version_module}

    def import_module(name):
        if name not in modules:
            raise ModuleNotFoundError(f"No module named {name!r}")
        return modules[name]
    return import_module


def no_cowrie(name):
    raise ModuleNotFoundError(f"No module named {name!r}")


class RawClient(protocol.Protocol):
    def __init__(self):
        self.buf = b""
        self.done = defer.Deferred()

    def dataReceived(self, data):
        self.buf += data

    def connectionLost(self, reason):
        if not self.done.called:
            self.done.callback(self.buf)


def raw_http(method: str, path: str, headers=None, body: bytes = b"", token=TOKEN, content_length=True) -> bytes:
    lines = [f"{method} {path} HTTP/1.1", "Host: 127.0.0.1", "Connection: close"]
    if token is not None:
        lines.append(f"Authorization: Bearer {token}")
    for k, v in (headers or {}).items():
        lines.append(f"{k}: {v}")
    if body and content_length:
        lines.append(f"Content-Length: {len(body)}")
    return ("\r\n".join(lines) + "\r\n\r\n").encode() + body


def parse(resp: bytes):
    head, _, body = resp.partition(b"\r\n\r\n")
    status = int(head.split(b" ", 2)[1]) if head.startswith(b"HTTP/1.1 ") else None
    headers = {}
    for line in head.split(b"\r\n")[1:]:
        k, _, v = line.partition(b":")
        headers[k.strip().lower()] = v.strip()
    try:
        payload = json.loads(body.decode()) if body.strip() else None
    except ValueError:
        payload = None
    return status, headers, payload


class EndpointTests(unittest.TestCase):
    timeout = 20

    def setUp(self):
        def no_spill(length):
            raise AssertionError("Twisted body buffering reached: a request would spill to disk")
        self.patch(http, "_getContentFile", no_spill)
        self.clock_value = [0.0]
        self.registry = core.Registry(instance_id="test-inst", clock=time.monotonic)
        self.registry.session_connected(SID)
        self.registry.set_applicable(core.PROFILES)
        self.applied = []
        self.state = H.ControlState(registry=self.registry, token=TOKEN, health_extra=fake_health_extra(),
                                    on_applied=lambda sid, result, payload: self.applied.append((sid, result.changed)),
                                    info=core.health_info(started_at=STARTED_AT, import_module=cowrie_3_1_5_importer()))
        self.state.hook_installed = True
        self.site = H.build_site(self.state, idle_timeout=1, abort_timeout=1, max_connections=16, max_per_peer=4,
                                 reactor=reactor)
        self.port = reactor.listenTCP(0, self.site, interface="127.0.0.1")
        self.portno = self.port.getHost().port
        self.clients = []

    @defer.inlineCallbacks
    def tearDown(self):
        for c in self.clients:
            if c.transport and c.transport.connected:
                c.transport.abortConnection()
        yield task.deferLater(reactor, 0.05, lambda: None)
        yield self.port.stopListening()

    @defer.inlineCallbacks
    def connect(self, bind=None):
        ep = TCP4ClientEndpoint(reactor, "127.0.0.1", self.portno, bindAddress=(bind, 0) if bind else None)
        client = yield ep.connect(protocol.Factory.forProtocol(RawClient))
        self.clients.append(client)
        return client

    @defer.inlineCallbacks
    def send(self, raw: bytes, bind=None):
        client = yield self.connect(bind)
        client.transport.write(raw)
        resp = yield client.done
        return resp

    # ---- API ---------------------------------------------------------------------------------------
    @defer.inlineCallbacks
    def test_health_requires_the_token_and_reports_the_pins(self):
        status, headers, payload = parse((yield self.send(raw_http("GET", "/internal/v1/health"))))
        self.assertEqual(status, 200)
        self.assertEqual(headers.get(b"connection"), b"close")
        self.assertEqual(payload["instance_id"], "test-inst")
        self.assertTrue(payload["hook_ok"])
        self.assertEqual(payload["supported_profiles"], ["PROFILE_A", "SAFE_BASELINE"])
        self.assertEqual(payload["applicable_profiles"], ALL_PROFILES)
        self.assertEqual(payload["extension_version"], "cdp-cowrie-ext-v3")
        self.assertEqual(payload["events_version"], "cdp-deception-events-v1")
        self.assertEqual(payload["cowrie_version"], "3.1.5")
        for bad in (None, "x" * 40, TOKEN[:-1] + "u"):
            status, _, body = parse((yield self.send(raw_http("GET", "/internal/v1/health", token=bad))))
            self.assertEqual((status, body), (401, None))
        self.assertEqual(self.state.unauthorized_total, 3)

    # ---- /health metadata (regression: a module object as cowrie_version made the 200 path raise) -------
    def version_cases(self):
        """(label, importer, expected cowrie_version); ``real`` is whatever this environment has (None
        outside the image, the pinned module's string inside it)."""
        return [("cowrie-3.1.5-layout", cowrie_3_1_5_importer(), "3.1.5"), ("no-cowrie", no_cowrie, None),
                ("real", importlib.import_module, Ellipsis)]

    def check_version(self, value, expected, label):
        if expected is Ellipsis:
            self.assertTrue(value is None or (type(value) is str and core.VERSION_RE.fullmatch(value)), (label, value))
        else:
            self.assertEqual(value, expected, label)
        self.assertFalse(isinstance(value, types.ModuleType), label)

    def test_health_dict_is_json_serialisable_and_keeps_every_metadata_field(self):
        for label, import_module, expected in self.version_cases():
            self.state.info = core.health_info(started_at=STARTED_AT, import_module=import_module)
            health = self.state.health()
            self.assertEqual(json.loads(core.encode_json(health)), health, label)
            self.assertLessEqual(set(core.HEALTH_INFO_KEYS) | DYNAMIC_HEALTH_KEYS, set(health), label)
            self.assertEqual((health["extension_version"], health["started_at"]), ("cdp-cowrie-ext-v3", STARTED_AT))
            self.check_version(health["cowrie_version"], expected, label)

    @defer.inlineCallbacks
    def test_health_over_http_is_200_json_with_a_string_or_null_version_and_401_without_token(self):
        for label, import_module, expected in self.version_cases():
            self.state.info = core.health_info(started_at=STARTED_AT, import_module=import_module)
            resp = yield self.send(raw_http("GET", "/internal/v1/health"))
            status, headers, payload = parse(resp)
            self.assertEqual(status, 200, label)
            self.assertEqual(headers.get(b"content-type"), b"application/json", label)
            self.assertIsInstance(json.loads(resp.partition(b"\r\n\r\n")[2].decode()), dict, label)
            self.assertLessEqual(set(core.HEALTH_INFO_KEYS), set(payload), label)
            self.check_version(payload["cowrie_version"], expected, label)
            status, _, body = parse((yield self.send(raw_http("GET", "/internal/v1/health", token=None))))
            self.assertEqual((status, body), (401, None), label)

    @defer.inlineCallbacks
    def test_apply_read_back_404_422_503_and_501(self):
        status, _, p = parse((yield self.send(raw_http("GET", f"/internal/v1/sessions/{SID}/profile"))))
        self.assertEqual((status, p["active_profile"], p["source"]), (200, "PROFILE_A", "stock"))
        body = json.dumps({"decision_id": DID, "action_id": 8, "parameters": {}, "profile": "PROFILE_G",
                           "previous": "PROFILE_A"}).encode()
        status, _, p = parse((yield self.send(raw_http("POST", f"/internal/v1/sessions/{SID}/actions",
                                                        {"Content-Type": "application/json"}, body))))
        self.assertEqual(status, 200)
        self.assertEqual((p["previous_profile"], p["active_profile"], p["applied"], p["previous_matches_claim"],
                          p["changed"]), ("PROFILE_A", "PROFILE_G", True, True, True))
        self.assertEqual((p["decision_id"], p["command_count"], p["commands_since_change"]), (DID, 0, 0))
        self.assertEqual(self.applied, [(SID, True)])                    # the plugin's telemetry/overlay callback
        status, _, p = parse((yield self.send(raw_http("GET", f"/internal/v1/sessions/{SID}/profile"))))
        self.assertEqual((p["active_profile"], p["source"], p["decision_id"]), ("PROFILE_G", "applied", DID))
        self.assertEqual((p["delay_budget_ms"], p["delay_spent_ms"], p["delay_budget_exhausted"]), (90000, 0, False))
        self.registry.command_input(SID, "id")
        status, _, p = parse((yield self.send(raw_http("GET", f"/internal/v1/sessions/{SID}/profile"))))
        self.assertEqual((p["command_count"], p["commands_since_change"]), (1, 1))
        status, _, p = parse((yield self.send(raw_http("POST", "/internal/v1/sessions/nosuch0000/actions",
                                                        {"Content-Type": "application/json"}, body))))
        self.assertEqual((status, p["code"]), (404, "session_not_found"))
        status, _, p = parse((yield self.send(raw_http("GET", "/internal/v1/sessions/nosuch0000/profile"))))
        self.assertEqual(status, 404)
        self.registry.set_applicable(set(core.PROFILES) - {"PROFILE_B"})     # a module whose pins or content failed
        bad = json.dumps({"decision_id": DID, "action_id": 3, "parameters": {}, "profile": "PROFILE_B"}).encode()
        status, _, p = parse((yield self.send(raw_http("POST", f"/internal/v1/sessions/{SID}/actions", {}, bad))))
        self.assertEqual((status, p["code"]), (422, "unsupported_profile"))
        status, _, p = parse((yield self.send(raw_http("POST", f"/internal/v1/sessions/{SID}/actions", {}, b"{"))))
        self.assertEqual((status, p["code"]), (422, "invalid_request"))
        status, _, _ = parse((yield self.send(raw_http("GET", "/internal/v1/other"))))
        self.assertEqual(status, 404)
        status, _, _ = parse((yield self.send(raw_http("PUT", f"/internal/v1/sessions/{SID}/actions", {}, body))))
        self.assertEqual(status, 501)                                     # Twisted: methods beyond GET/HEAD/POST
        resp = yield self.send(raw_http("POST", f"/internal/v1/sessions/{SID}/actions", {}, b"{"))
        self.assertIn(b"422 Unprocessable Content", resp.split(b"\r\n", 1)[0])
        self.state.hook_installed = False
        status, _, p = parse((yield self.send(raw_http("POST", f"/internal/v1/sessions/{SID}/actions", {}, body))))
        self.assertEqual((status, p["code"]), (503, "hook_unavailable"))
        status, _, p = parse((yield self.send(raw_http("GET", "/internal/v1/health"))))
        self.assertEqual((p["hook_ok"], p["supported_profiles"], p["applicable_profiles"]), (False, [], []))

    # ---- hardening -----------------------------------------------------------------------------------
    @defer.inlineCallbacks
    def test_h1_malformed_request_lines_get_400_and_close(self):
        for raw in (b"GET\r\n\r\n", b"\x00\xff\x01\x02\r\n\r\n", b"NOTHTTP /x\r\n\r\n"):
            resp = yield self.send(raw)
            self.assertTrue(resp.startswith(b"HTTP/1.1 400"), resp[:40])
        self.assertEqual(self.site.open_connections, 0)

    @defer.inlineCallbacks
    def test_h2_binary_flood_without_newline_is_closed_early(self):
        client = yield self.connect()
        client.transport.write(b"\x00\xffAB" * (256 * 1024))          # 1 MiB, no line ending
        resp = yield client.done
        self.assertEqual(resp, b"")                                      # closed without a reply
        self.assertEqual(self.site.open_connections, 0)

    @defer.inlineCallbacks
    def test_h3_incomplete_request_is_timed_out_and_aborted(self):
        client = yield self.connect()
        started = time.monotonic()
        client.transport.write(b"GET /internal/v1/health HTTP/1.1\r\nHost: x\r\n")   # never finished
        yield client.done
        elapsed = time.monotonic() - started
        self.assertTrue(0.8 <= elapsed <= 5.0, elapsed)
        self.assertEqual(self.site.open_connections, 0)

    @defer.inlineCallbacks
    def test_h4_oversized_headers_get_400(self):
        resp = yield self.send(raw_http("GET", "/internal/v1/health", {"X-Pad": "p" * 5000}))
        self.assertTrue(resp.startswith(b"HTTP/1.1 400"), resp[:40])

    @defer.inlineCallbacks
    def test_h5_oversized_body_is_refused_before_any_byte_is_buffered(self):
        raw = raw_http("POST", f"/internal/v1/sessions/{SID}/actions", {"Content-Length": "5000"})
        status, _, _ = parse((yield self.send(raw)))                      # headers only: no body ever sent
        self.assertEqual(status, 413)
        self.assertEqual(self.state.rejected_total, 1)
        lying = raw_http("POST", f"/internal/v1/sessions/{SID}/actions", {"Content-Length": "100"}) + b"x" * 100
        status, _, p = parse((yield self.send(lying)))
        self.assertEqual((status, p["code"]), (422, "invalid_request"))   # within the cap, parsed, rejected as JSON

    @defer.inlineCallbacks
    def test_h6_chunked_or_missing_content_length_gets_411(self):
        raw = raw_http("POST", f"/internal/v1/sessions/{SID}/actions", {"Transfer-Encoding": "chunked"},
                       b"5\r\nhello\r\n0\r\n\r\n", content_length=False)
        status, _, _ = parse((yield self.send(raw)))
        self.assertEqual(status, 411)
        status, _, _ = parse((yield self.send(raw_http("POST", f"/internal/v1/sessions/{SID}/actions"))))
        self.assertEqual(status, 411)                                     # POST with no body headers at all
        status, _, _ = parse((yield self.send(raw_http("GET", "/internal/v1/health", {"Transfer-Encoding": "chunked"},
                                                         b"0\r\n\r\n", content_length=False))))
        self.assertEqual(status, 411)                                     # any method with a transfer coding
        self.assertEqual(self.registry.get(SID).active_profile, "PROFILE_A")

    @defer.inlineCallbacks
    def test_h6b_unauthenticated_requests_are_refused_before_body_limits_or_parsing(self):
        raw = raw_http("POST", f"/internal/v1/sessions/{SID}/actions", {"Content-Length": "999999"}, token=None)
        status, _, _ = parse((yield self.send(raw)))
        self.assertEqual(status, 401)                                     # 401, not 413: authentication runs first
        self.assertEqual((self.state.unauthorized_total, self.registry.stats()["applied_total"]), (1, 0))

    @defer.inlineCallbacks
    def test_h7_connection_caps_per_peer_and_total(self):
        idle = []
        for _ in range(4):
            idle.append((yield self.connect(bind="127.0.0.1")))
        fifth = yield self.connect(bind="127.0.0.1")
        resp = yield fifth.done                                          # refused: closed without a reply
        self.assertEqual(resp, b"")
        self.assertEqual(self.state.refused_connections, 1)
        started = time.monotonic()
        status, _, p = parse((yield self.send(raw_http("GET", "/internal/v1/health"), bind="127.0.0.2")))
        self.assertEqual(status, 200)
        self.assertLess(time.monotonic() - started, 1.0)                 # another peer is served meanwhile
        for host in ("127.0.0.2", "127.0.0.3", "127.0.0.4"):
            for _ in range(4):
                idle.append((yield self.connect(bind=host)))
        self.assertEqual(self.site.open_connections, 16)
        extra = yield self.connect(bind="127.0.0.5")
        self.assertEqual((yield extra.done), b"")
        for c in idle:
            c.transport.loseConnection()
        yield defer.gatherResults([c.done for c in idle])
        yield task.deferLater(reactor, 0.05, lambda: None)
        self.assertEqual(self.site.open_connections, 0)
        status, _, _ = parse((yield self.send(raw_http("GET", "/internal/v1/health"), bind="127.0.0.5")))
        self.assertEqual(status, 200)

    @defer.inlineCallbacks
    def test_h8_unauthenticated_flood_never_delays_authenticated_requests(self):
        replies = []
        for _ in range(30):
            replies.append((yield self.send(raw_http("GET", "/internal/v1/health", token="n" * 40))))
        self.assertTrue(all(r.startswith(b"HTTP/1.1 401") for r in replies[:10]))   # the 10th still gets its 401
        self.assertTrue(self.state.limiter.throttled())
        self.assertTrue(all(r == b"" for r in replies[10:]))              # then closed without a reply while held
        started = time.monotonic()
        status, _, p = parse((yield self.send(raw_http("GET", "/internal/v1/health"))))
        self.assertEqual((status, p["hook_ok"]), (200, True))
        self.assertLess(time.monotonic() - started, 1.0)
        self.assertEqual(self.state.unauthorized_total, 30)

    @defer.inlineCallbacks
    def test_safe_baseline_applies_and_denies_every_egress_class(self):
        body = json.dumps({"decision_id": DID, "action_id": 1, "parameters": {}, "profile": "SAFE_BASELINE"}).encode()
        status, _, _ = parse((yield self.send(raw_http("POST", f"/internal/v1/sessions/{SID}/actions", {}, body))))
        self.assertEqual(status, 200)
        self.assertEqual(self.registry.profile_of(SID), "SAFE_BASELINE")
        for module in sorted(core.EGRESS_MODULES):
            self.assertEqual(core.dc.decide("SAFE_BASELINE", "x", module).kind, "deny", module)
            self.assertNotEqual(core.dc.decide("PROFILE_A", "x", module).kind, "stock", module)


GUARD = "g" * 40


class _FakeSSHTransport:
    """Stands in for HoneyPotSSHTransport: ``transport`` is the TCP transport, ``loseConnection`` closes it."""

    def __init__(self):
        self.transport = object()
        self.closed = 0

    def loseConnection(self):
        self.closed += 1


class GuardRouteTests(unittest.TestCase):
    """Phase 14 (D-175): the guard token reaches only disconnect and live; the control token never disconnects."""
    timeout = 20

    def setUp(self):
        self.registry = core.Registry(instance_id="guard-inst", clock=time.monotonic)
        self.registry.session_connected(SID)
        self.state = H.ControlState(registry=self.registry, token=TOKEN, guard_token=GUARD,
                                    info=core.health_info(started_at=STARTED_AT, import_module=cowrie_3_1_5_importer()))
        self.state.hook_installed = True
        self.site = H.build_site(self.state, idle_timeout=1, abort_timeout=1, reactor=reactor)
        self.port = reactor.listenTCP(0, self.site, interface="127.0.0.1")
        self.portno = self.port.getHost().port
        self.clients = []

    @defer.inlineCallbacks
    def tearDown(self):
        for c in self.clients:
            if c.transport and c.transport.connected:
                c.transport.abortConnection()
        yield task.deferLater(reactor, 0.05, lambda: None)
        yield self.port.stopListening()

    @defer.inlineCallbacks
    def send(self, raw: bytes):
        ep = TCP4ClientEndpoint(reactor, "127.0.0.1", self.portno)
        client = yield ep.connect(protocol.Factory.forProtocol(RawClient))
        self.clients.append(client)
        client.transport.write(raw)
        resp = yield client.done
        return parse(resp)

    def test_tokens_must_differ(self):
        self.assertRaises(core.ExtensionError, H.ControlState, registry=self.registry, token=TOKEN, guard_token=TOKEN)

    @defer.inlineCallbacks
    def test_control_token_can_never_disconnect(self):
        t = _FakeSSHTransport()
        self.registry.touch(SID, lambda: t)
        status, _, payload = yield self.send(raw_http("POST", f"/internal/v1/sessions/{SID}/disconnect",
                                                      body=b"{}", token=TOKEN))
        self.assertEqual((status, payload["code"], t.closed), (403, core.CODE_FORBIDDEN, 0))

    @defer.inlineCallbacks
    def test_guard_token_cannot_read_health_or_change_profiles(self):
        for raw in (raw_http("GET", "/internal/v1/health", token=GUARD),
                    raw_http("GET", f"/internal/v1/sessions/{SID}/profile", token=GUARD),
                    raw_http("POST", f"/internal/v1/sessions/{SID}/actions", token=GUARD,
                             body=json.dumps({"decision_id": DID, "action_id": 1, "parameters": {},
                                              "profile": "SAFE_BASELINE", "previous": None}).encode())):
            status, _, payload = yield self.send(raw)
            self.assertEqual((status, payload["code"]), (403, core.CODE_FORBIDDEN))
        self.assertEqual(self.registry.profile_of(SID), "PROFILE_A")

    @defer.inlineCallbacks
    def test_guard_disconnects_a_live_session_and_reads_liveness(self):
        t = _FakeSSHTransport()
        self.registry.touch(SID, lambda: t)
        status, _, payload = yield self.send(raw_http("GET", f"/internal/v1/sessions/{SID}/live", token=GUARD))
        self.assertEqual((status, payload["live"]), (200, True))
        status, _, payload = yield self.send(raw_http("POST", f"/internal/v1/sessions/{SID}/disconnect",
                                                      body=b"{}", token=GUARD))
        self.assertEqual((status, payload["close_requested"], t.closed), (200, True, 1))
        self.assertEqual(self.state.guard_disconnects, 1)
        self.registry.session_closed(SID)                     # Cowrie's cowrie.session.closed event
        status, _, payload = yield self.send(raw_http("GET", f"/internal/v1/sessions/{SID}/live", token=GUARD))
        self.assertEqual(payload["live"], False)
        status, _, payload = yield self.send(raw_http("POST", f"/internal/v1/sessions/{SID}/disconnect",
                                                      body=b"{}", token=GUARD))
        self.assertEqual((status, payload["code"]), (404, core.CODE_SESSION_NOT_FOUND))

    @defer.inlineCallbacks
    def test_a_session_without_a_transport_reference_is_reported(self):
        status, _, payload = yield self.send(raw_http("POST", f"/internal/v1/sessions/{SID}/disconnect",
                                                      body=b"{}", token=GUARD))
        self.assertEqual((status, payload["code"]), (409, core.CODE_NO_TRANSPORT))

    @defer.inlineCallbacks
    def test_guard_closes_a_session_that_never_ran_a_command(self):
        """Re-audit R-04 (D-189): ``ssh -N -L`` and connection floods never call getCommand, so the registry has no
        transport reference; the finder locates the SSH transport among the reactor's connections by transportId."""
        t = _FakeSSHTransport()
        t.transportId = SID

        class _Reader:
            protocol = t
        self.state.transport_finder = lambda sid: core.find_transport_by_id(lambda: [object(), _Reader()], sid)
        status, _, payload = yield self.send(raw_http("POST", f"/internal/v1/sessions/{SID}/disconnect",
                                                      body=b"{}", token=GUARD))
        self.assertEqual((status, payload["close_requested"], t.closed), (200, True, 1))

    @defer.inlineCallbacks
    def test_the_reactor_finder_runs_on_the_real_reactor(self):
        """The plugin's finder over ``reactor.getReaders`` works on this reactor and finds no unknown session."""
        self.state.transport_finder = lambda sid: core.find_transport_by_id(reactor.getReaders, sid)
        self.assertTrue(callable(getattr(reactor, "getReaders", None)))
        status, _, payload = yield self.send(raw_http("POST", f"/internal/v1/sessions/{SID}/disconnect",
                                                      body=b"{}", token=GUARD))
        self.assertEqual((status, payload["code"]), (409, core.CODE_NO_TRANSPORT))

    @defer.inlineCallbacks
    def test_without_a_guard_token_the_routes_do_not_exist(self):
        self.state.guard_token = None
        status, _, _ = yield self.send(raw_http("POST", f"/internal/v1/sessions/{SID}/disconnect",
                                                body=b"{}", token=GUARD))
        self.assertEqual(status, 401)
