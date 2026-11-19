"""Cowrie output plugin ``cowrie.output.cdpcontrol`` — the CDP per-session deception adapter (D-129).

Loaded by ``cowrie.core.output.load_plugins`` from the ``[output_cdpcontrol]`` section. ``start()``
installs the per-session hook on ``HoneyPotBaseProtocol.getCommand`` only after verifying that the
running Cowrie matches the pinned facts (the SHA-256 of that method's source at tag v3.1.5 and the
15-name egress deny set computed from the live command table), loads the Profile G templates, and
serves the token-authenticated control endpoint on the configured ``listen_endpoints``. Any
mismatch leaves the hook uninstalled and ``/health`` reports ``hook_ok: false``, so the controller
rejects every profile action instead of pretending.

The hook consults the registry for the session's profile: ``SAFE_BASELINE`` resolves the egress
names to Cowrie's own "command not found", ``PROFILE_G`` answers six names from static templates,
everything else is stock. A resolution error can never let a suppressed egress command run
(``cdpcontrol_core.safe_resolve``): it denies the egress name, counts the error, and ``hook_ok``
turns false. ``write(event)`` tracks ``cowrie.session.connect`` / ``cowrie.session.closed``; a
sweep purges entries whose transport is gone. Nothing here ends, blocks or contains a session.

Configuration (image-level ``/etc/cowrie/cowrie.cfg`` from ``cowrie/config/cowrie.cfg``; every option can be
overridden by ``COWRIE_OUTPUT_CDPCONTROL_<OPTION>``):

    [output_cdpcontrol]
    enabled = true
    listen_endpoints = tcp:2224:interface=172.28.0.10
    templates_path = cdp/templates/profile_g
    token =            ; set through COWRIE_OUTPUT_CDPCONTROL_TOKEN (>= 32 characters)
    guard_token =      ; optional, COWRIE_OUTPUT_CDPCONTROL_GUARD_TOKEN: Safety Guard disconnect only (D-175)
"""
from __future__ import annotations

import secrets
import time
from datetime import datetime, timezone

from twisted.internet import reactor, task
from twisted.logger import Logger

import cowrie.core.output
import cowrie.shell.protocol as _protocol
from cowrie.core.config import CowrieConfig

try:
    from . import cdpcontrol_core as core
    from . import cdpcontrol_hook as hook
    from . import cdpcontrol_http as control_http
except ImportError:  # pragma: no cover - top-level import in the repository
    import cdpcontrol_core as core  # type: ignore[no-redef]
    import cdpcontrol_hook as hook  # type: ignore[no-redef]
    import cdpcontrol_http as control_http  # type: ignore[no-redef]

SECTION = "output_cdpcontrol"
SWEEP_INTERVAL_S = 60.0


class Output(cowrie.core.output.Output):
    """The plugin. Cowrie's base class calls ``start()`` from ``__init__``."""
    _log = Logger()

    def start(self) -> None:
        self.ports = []
        self._original_getcommand = None
        self._sweeper = None
        self.enabled = False
        started_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        instance_id = secrets.token_hex(8)
        self.registry = core.Registry(instance_id=instance_id, clock=time.monotonic)
        # Strings or None only; cowrie_version comes from cowrie._version (see core.cowrie_version).
        info = core.health_info(started_at=started_at)
        token = CowrieConfig.get(SECTION, "token", fallback="")
        try:
            core.check_token_config(token)
        except core.ExtensionError as e:
            self._log.error("cdpcontrol: not starting: {err}", err=str(e))
            return
        templates_path = CowrieConfig.get(SECTION, "templates_path", fallback="cdp/templates/profile_g")
        try:
            templates = core.load_templates(templates_path)
        except core.TemplateError as e:
            self._log.error("cdpcontrol: templates rejected, hook not installed: {err}", err=str(e))
            templates = None
        guard_token = CowrieConfig.get(SECTION, "guard_token", fallback="") or None

        def finder(sid):  # re-audit R-04 (D-189): sessions that never ran a command
            return core.find_transport_by_id(reactor.getReaders, sid)
        try:
            self.state = control_http.ControlState(registry=self.registry, token=token,
                                                   deny=core.PINNED_SAFE_BASELINE_DENY, templates=templates or {},
                                                   info=info, clock=time.monotonic, guard_token=guard_token,
                                                   transport_finder=finder)
        except core.ExtensionError as e:      # D-175: an unusable guard token disables only the guard routes
            self._log.error("cdpcontrol: guard token rejected, guard routes disabled: {err}", err=str(e))
            self.state = control_http.ControlState(registry=self.registry, token=token,
                                                   deny=core.PINNED_SAFE_BASELINE_DENY, templates=templates or {},
                                                   info=info, clock=time.monotonic)
        if templates is not None:
            self._install_hook()
        listen = CowrieConfig.get(SECTION, "listen_endpoints", fallback="tcp:2224:interface=127.0.0.1")
        self.site = control_http.build_site(self.state, reactor=reactor)
        for description in listen.split():
            d = control_http.listen(reactor, description, self.site)
            d.addCallbacks(self._listening, self._listen_failed, errbackArgs=(description,))
        self._sweeper = task.LoopingCall(self._sweep)
        self._sweeper.clock = reactor
        self._sweeper.start(SWEEP_INTERVAL_S, now=False)
        self.enabled = True
        self._log.info("cdpcontrol: started instance {iid} (hook_ok={ok})", iid=instance_id, ok=self.state.hook_ok)

    # ---- the hook ---------------------------------------------------------------------------------
    def _install_hook(self) -> None:
        base = _protocol.HoneyPotBaseProtocol
        ok, reason = hook.verify_pins(base)
        if not ok:
            self._log.error("cdpcontrol: hook not installed: {reason}", reason=reason)
            return
        state, log = self.state, self._log

        def on_error(kind, sid):
            state.resolve_errors += 1
            log.error("cdpcontrol: {kind} for session {sid}; fail-closed decision applied", kind=kind, sid=sid)

        self._original_getcommand = hook.install(base, self.registry, self.state.templates, on_error)
        self.state.hook_installed = True

    # ---- lifecycle --------------------------------------------------------------------------------
    def _listening(self, port):
        self.ports.append(port)
        self._log.info("cdpcontrol: control endpoint listening on {addr}", addr=str(port.getHost()))
        return port

    def _listen_failed(self, failure, description):
        self._log.error("cdpcontrol: cannot listen on {desc}: {err}", desc=description, err=failure.getErrorMessage())

    def _sweep(self) -> None:
        try:
            purged = self.registry.sweep()
            if purged:
                self._log.info("cdpcontrol: purged {n} closed session entries", n=len(purged))
        except Exception as e:  # noqa: BLE001
            self._log.error("cdpcontrol: sweep failed: {err}", err=repr(e))

    def write(self, event) -> None:
        try:
            sid = event.get("session")
            if not isinstance(sid, str):
                return
            eventid = event.get("eventid")
            if eventid == "cowrie.session.connect":
                self.registry.session_connected(sid)
            elif eventid == "cowrie.session.closed":
                self.registry.session_closed(sid)
            else:
                self.registry.event(sid)
        except Exception as e:  # noqa: BLE001
            self._log.error("cdpcontrol: event handling failed: {err}", err=repr(e))

    def stop(self) -> None:
        if self._sweeper is not None and self._sweeper.running:
            self._sweeper.stop()
        for port in self.ports:
            try:
                port.stopListening()
            except Exception:  # noqa: BLE001
                pass
        self.ports = []
        if self._original_getcommand is not None:
            hook.uninstall(_protocol.HoneyPotBaseProtocol, self._original_getcommand)
            self._original_getcommand = None
            if hasattr(self, "state"):
                self.state.hook_installed = False
