"""HTTP control endpoint of the CDP Cowrie extension v3 (D-134; design v3 section 3.4; D-233).

Twisted only (no Cowrie import), so the trial tests in ``cdpcontrol_trial.py`` run both in the image
build and in a plain Twisted environment. Verified against Twisted 26.10.0, the version Cowrie
3.1.5 pins:

- request and header lines are capped by ``LineReceiver.MAX_LENGTH`` (16,384 bytes) and a malformed
  request line is answered ``400`` and closed by Twisted itself;
- ``_ControlChannel`` tightens ``totalHeadersSize`` to 4,096 bytes and keeps ``abortTimeout``;
- ``_ControlRequest.gotLength`` runs as soon as the headers are parsed, before any body byte is
  buffered. It authenticates first (``401``); then a transfer coding (Twisted passes ``length=None``
  only for ``Transfer-Encoding: chunked``) gets ``411``, a POST without ``Content-Length`` gets
  ``411``, and a declared length above ``MAX_BODY_BYTES`` gets ``413``. ``request.method`` is not set
  yet at that point (Twisted sets it in ``requestReceived``), so the method is read from the
  channel, which parsed the request line first. Twisted's own ``gotLength`` would otherwise spill a
  body of 100,000 bytes or more, or one without a length, to a temporary file on the reactor
  thread; the override never calls it. ``handleContentChunk`` counts bytes for clients that lie;
- ``ControlSite`` enforces the 5 s idle timeout and the 16-total / 4-per-peer connection caps;
- the global unauthenticated limiter: once 10 failures fall in 10 s, further unauthenticated
  requests are closed without a reply for 60 s. It is consulted only after a request has failed
  authentication, so authenticated requests never touch it.

Methods other than GET, HEAD and POST are answered ``501`` by Twisted (``server.supportedMethods``);
HEAD is served as GET. ``405`` therefore never occurs.

The handlers perform only dictionary operations, a small JSON parse and a constant-time compare; after a
successful apply the plugin's ``on_applied`` callback emits ``cdp.deception.profile_applied`` and applies
pending D/E filesystem overlays (D-219, D-220). ``/health`` adds the per-module health of extension v3.

Phase 14 (D-175): an optional second token, the Safety Guard's, authorizes exactly two routes and nothing else:
``POST /internal/v1/sessions/{id}/disconnect`` (closes one live session's SSH transport) and
``GET /internal/v1/sessions/{id}/live``. The controller's token gets ``403`` on the disconnect route, and the
guard's token gets ``403`` everywhere else, so the RL controller can never contain and the guard can never change
a deception profile (D-029, D-032, D-036).
"""
from __future__ import annotations

import io
import time
from typing import Callable, Dict, Optional

from twisted.internet import endpoints
from twisted.web import http, resource, server

try:
    from . import cdpcontrol_core as core
except ImportError:  # imported as a top-level module in the repository tests
    import cdpcontrol_core as core  # type: ignore[no-redef]

MAX_HEADERS_BYTES = 4096
MAX_BODY_BYTES = core.MAX_BODY_BYTES
IDLE_TIMEOUT_S = 5
ABORT_TIMEOUT_S = 15
MAX_CONNECTIONS = 16
MAX_PER_PEER = 4
HEALTH_PATH = b"/internal/v1/health"
SESSIONS_PREFIX = b"/internal/v1/sessions/"
_REASONS = {401: b"Unauthorized", 411: b"Length Required", 413: b"Payload Too Large"}
_PHRASES = {403: b"Forbidden", 409: b"Conflict", 422: b"Unprocessable Content", 503: b"Service Unavailable"}
PRINCIPAL_CONTROL, PRINCIPAL_GUARD = "control", "guard"
GUARD_ROUTES = ((b"POST", b"disconnect"), (b"GET", b"live"), (b"HEAD", b"live"))


class ControlState:
    """Everything the endpoint reads: the registry, the token, health facts, counters and the apply callback."""

    def __init__(self, *, registry: core.Registry, token: str, info: Optional[dict] = None,
                 clock: Callable[[], float] = time.monotonic, guard_token: Optional[str] = None,
                 transport_finder: Optional[Callable[[str], object]] = None,
                 health_extra: Optional[Callable[[], dict]] = None,
                 on_applied: Optional[Callable[[str, "core.ApplyResult", dict], None]] = None):
        self.registry = registry
        # Re-audit R-04 (D-189): finds a live session's SSH transport among the reactor's connections when the
        # session never ran a command (the plugin passes core.find_transport_by_id over reactor.getReaders).
        self.transport_finder = transport_finder
        self.token = core.check_token_config(token)
        self.guard_token = core.check_token_config(guard_token) if guard_token else None
        if self.guard_token is not None and core.token_ok("Bearer " + self.guard_token, self.token):
            raise core.ExtensionError("the guard token must differ from the control token")
        self.guard_disconnects = 0
        self.info = dict(info or {})
        self.clock = clock
        self.limiter = core.UnauthLimiter(clock=clock)
        self.health_extra = health_extra          # v3 (D-233): modules, pins, content, profiles; from the plugin
        self.on_applied = on_applied              # v3 (D-220): profile_applied telemetry and D/E overlays
        self.hook_installed = False
        self.resolve_errors = 0
        self.callback_errors = 0
        self.unauthorized_total = 0
        self.rejected_total = 0
        self.refused_connections = 0

    @property
    def hook_ok(self) -> bool:
        return self.hook_installed and self.resolve_errors == 0

    def health(self) -> dict:
        d = dict(self.info)
        extra = {}
        if self.health_extra is not None:
            try:
                extra = dict(self.health_extra())
            except Exception:  # noqa: BLE001 - a broken health source reports nothing as supported
                extra = {"health_extra_error": True}
        d.update(extra)
        if not self.hook_ok:                      # fail closed: nothing applicable or supported without the hook
            d["applicable_profiles"] = []
            d["supported_profiles"] = []
        d.setdefault("applicable_profiles", [])
        d.setdefault("supported_profiles", [])
        d.update({"instance_id": self.registry.instance_id, "hook_ok": self.hook_ok,
                  "hook_installed": self.hook_installed, "resolve_errors": self.resolve_errors,
                  "callback_errors": self.callback_errors,
                  "unauthorized_total": self.unauthorized_total, "rejected_total": self.rejected_total,
                  "refused_connections": self.refused_connections, "limiter": self.limiter.to_dict(),
                  "guard_enabled": self.guard_token is not None, "guard_disconnects": self.guard_disconnects})
        d.update(self.registry.stats())
        return d


class _ControlRequest(server.Request):
    """Authenticates and bounds the body as soon as the headers are parsed (before buffering)."""
    _rejected = False
    _authenticated = False
    _principal = None
    _received = 0

    def _state(self) -> ControlState:
        return self.channel.site.state

    def _reject(self, status: int, *, reply: bool = True) -> None:
        self._rejected = True
        self.content = io.BytesIO()
        self._state().rejected_total += 1
        if reply:
            self.channel.transport.write(b"HTTP/1.1 %d %s\r\nConnection: close\r\nContent-Length: 0\r\n\r\n"
                                         % (status, _REASONS[status]))
        self.channel.loseConnection()

    def gotLength(self, length):
        state = self._state()
        presented = self.requestHeaders.getRawHeaders(b"authorization")
        if presented and core.token_ok(presented[0], state.token):
            self._principal = PRINCIPAL_CONTROL
        elif presented and state.guard_token is not None and core.token_ok(presented[0], state.guard_token):
            self._principal = PRINCIPAL_GUARD
        if self._principal is None:
            already_held = state.limiter.throttled()                 # decided before this failure is counted
            state.unauthorized_total += 1
            state.limiter.record_failure()
            return self._reject(401, reply=not already_held)          # while held: close without a reply
        self._authenticated = True
        command = getattr(self.channel, "_command", None)            # parsed from the request line (Twisted 26.10.0)
        if length is None:                                           # a transfer coding, e.g. chunked
            return self._reject(411)
        if length > MAX_BODY_BYTES:
            return self._reject(413)
        if command == b"POST" and not self.requestHeaders.hasHeader(b"content-length"):
            return self._reject(411)
        self.content = io.BytesIO()

    def handleContentChunk(self, data):
        if self._rejected:
            return
        self._received += len(data)
        if self._received > MAX_BODY_BYTES:
            self._reject(413)
            self.channel.transport.abortConnection()
            return
        self.content.write(data)

    def requestReceived(self, command, path, version):
        if self._rejected:
            return
        server.Request.requestReceived(self, command, path, version)


class _ControlChannel(http.HTTPChannel):
    totalHeadersSize = MAX_HEADERS_BYTES
    abortTimeout = ABORT_TIMEOUT_S
    _peer_host: Optional[str] = None

    def connectionLost(self, reason):
        try:
            self.site.release(self._peer_host)
        finally:
            http.HTTPChannel.connectionLost(self, reason)


class ControlResource(resource.Resource):
    isLeaf = True

    def __init__(self, state: ControlState):
        resource.Resource.__init__(self)
        self.state = state

    def _json(self, request, status: int, payload: dict) -> bytes:
        request.setResponseCode(status, _PHRASES.get(status))
        request.setHeader(b"content-type", b"application/json")
        request.setHeader(b"connection", b"close")
        return core.encode_json(payload)

    def _session_route(self, path: bytes):
        if not path.startswith(SESSIONS_PREFIX):
            return None, None
        rest = path[len(SESSIONS_PREFIX):].split(b"/")
        if len(rest) != 2:
            return None, None
        try:
            sid = rest[0].decode("ascii")
        except UnicodeDecodeError:
            return None, None
        return (sid if core.valid_session_id(sid) else None), rest[1]

    def _forbidden(self, request) -> bool:
        """True (and 403 written) when this token may not use this route."""
        sid, leaf = self._session_route(request.path)
        guard_route = sid is not None and (request.method, leaf) in GUARD_ROUTES
        principal = getattr(request, "_principal", None)
        if principal == PRINCIPAL_GUARD and not guard_route:
            return True
        return principal == PRINCIPAL_CONTROL and leaf == b"disconnect"

    def _handle_guard_disconnect(self, request, sid: str) -> bytes:
        """D-175: close one live session's SSH transport for the Safety Guard. Nothing else is touched."""
        if not self.state.registry.is_live(sid):
            return self._json(request, 404, {"code": core.CODE_SESSION_NOT_FOUND})
        transport = self.state.registry.transport_of(sid)
        if transport is None and self.state.transport_finder is not None:
            try:
                transport = self.state.transport_finder(sid)      # R-04: a session that never ran a command
            except Exception:  # noqa: BLE001 - treated as "no transport"
                transport = None
        if transport is None:
            return self._json(request, 409, {"code": core.CODE_NO_TRANSPORT, "session_id": sid})
        try:
            transport.loseConnection()
        except Exception as e:  # noqa: BLE001 - reported, never raised into Twisted
            return self._json(request, 503, {"code": "close_failed", "detail": type(e).__name__})
        self.state.guard_disconnects += 1
        return self._json(request, 200, {"session_id": sid, "close_requested": True,
                                         "instance_id": self.state.registry.instance_id})

    def render_GET(self, request):
        if not getattr(request, "_authenticated", False):
            return self._json(request, 401, {})
        if self._forbidden(request):
            return self._json(request, 403, {"code": core.CODE_FORBIDDEN})
        if request.path == HEALTH_PATH:
            return self._json(request, 200, self.state.health())
        sid, leaf = self._session_route(request.path)
        if sid is not None and leaf == b"profile":
            info = self.state.registry.session_info(sid)
            if info is None:
                return self._json(request, 404, {"code": core.CODE_SESSION_NOT_FOUND})
            return self._json(request, 200, info)
        if sid is not None and leaf == b"live":
            return self._json(request, 200, {"session_id": sid, "live": self.state.registry.is_live(sid),
                                             "instance_id": self.state.registry.instance_id})
        return self._json(request, 404, {})

    def render_POST(self, request):
        if not getattr(request, "_authenticated", False):
            return self._json(request, 401, {})
        if self._forbidden(request):
            return self._json(request, 403, {"code": core.CODE_FORBIDDEN})
        sid, leaf = self._session_route(request.path)
        if sid is not None and leaf == b"disconnect":
            return self._handle_guard_disconnect(request, sid)
        if sid is None or leaf != b"actions":
            return self._json(request, 404, {})
        if not self.state.hook_ok:
            return self._json(request, 503, {"code": core.CODE_HOOK_UNAVAILABLE, "instance_id": self.state.registry.instance_id})
        try:
            payload = core.parse_apply_request(request.content.read())
        except core.RequestError as e:
            return self._json(request, 422, {"code": e.code, "detail": e.detail})
        result = self.state.registry.apply(sid, payload["profile"], payload["decision_id"])
        if not result.ok:
            status = {core.CODE_SESSION_NOT_FOUND: 404, core.CODE_REGISTRY_FULL: 503}.get(result.code, 422)
            return self._json(request, status, {"code": result.code, "instance_id": self.state.registry.instance_id})
        if self.state.on_applied is not None:
            try:
                self.state.on_applied(sid, result, payload)
            except Exception:  # noqa: BLE001 - telemetry or overlay failure never undoes the registry state
                self.state.callback_errors += 1
        claim = payload["previous"]
        body = {
            "session_id": sid, "previous_profile": result.previous_profile, "previous_source": result.previous_source,
            "previous_matches_claim": (claim is None) or (claim == result.previous_profile),
            "active_profile": result.active_profile, "applied": True, "changed": result.changed,
            "decision_id": payload["decision_id"], "extension_version": self.state.info.get("extension_version"),
            "extension_commit": self.state.info.get("extension_commit"),
            "instance_id": self.state.registry.instance_id, "hook_ok": self.state.hook_ok}
        info = self.state.registry.session_info(sid) or {}
        for key in ("command_count", "commands_since_change", "seconds_since_change", "delay_spent_ms",
                    "delay_budget_ms", "delay_budget_exhausted"):
            body[key] = info.get(key)
        return self._json(request, 200, body)


class ControlSite(server.Site):
    """``Site`` with the hardened channel and request classes and the connection caps."""
    protocol = _ControlChannel
    requestFactory = _ControlRequest

    def __init__(self, state: ControlState, *, idle_timeout: float = IDLE_TIMEOUT_S, abort_timeout: float = ABORT_TIMEOUT_S,
                 max_connections: int = MAX_CONNECTIONS, max_per_peer: int = MAX_PER_PEER, reactor=None):
        server.Site.__init__(self, ControlResource(state), timeout=idle_timeout, reactor=reactor)
        self.state = state
        self.noisy = False
        self._abort_timeout = abort_timeout
        self._max_connections = int(max_connections)
        self._max_per_peer = int(max_per_peer)
        self._per_peer: Dict[str, int] = {}
        self._total = 0

    @property
    def open_connections(self) -> int:
        return self._total

    def buildProtocol(self, addr):
        host = getattr(addr, "host", "?")
        if self._total >= self._max_connections or self._per_peer.get(host, 0) >= self._max_per_peer:
            self.state.refused_connections += 1
            return None
        channel = server.Site.buildProtocol(self, addr)
        channel.abortTimeout = self._abort_timeout
        channel._peer_host = host
        self._total += 1
        self._per_peer[host] = self._per_peer.get(host, 0) + 1
        return channel

    def release(self, host: Optional[str]) -> None:
        if host is None:
            return
        self._total = max(0, self._total - 1)
        n = self._per_peer.get(host, 0) - 1
        if n <= 0:
            self._per_peer.pop(host, None)
        else:
            self._per_peer[host] = n


def build_site(state: ControlState, **kw) -> ControlSite:
    return ControlSite(state, **kw)


def listen(reactor, description: str, site: ControlSite):
    """``serverFromString(reactor, "tcp:2224:interface=172.28.0.10").listen(site)`` → Deferred[IListeningPort]."""
    return endpoints.serverFromString(reactor, description).listen(site)
