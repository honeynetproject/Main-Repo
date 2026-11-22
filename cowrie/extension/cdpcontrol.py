"""Cowrie output plugin ``cowrie.output.cdpcontrol`` — the CDP per-session deception extension v3 (D-129, D-233).

Loaded by ``cowrie.core.output.load_plugins`` from the ``[output_cdpcontrol]`` section. ``start()``:
1. checks the control token (no token, no plugin);
2. loads and verifies the deception content (``content_path``; every file's SHA-256 against its manifest);
3. hashes every pinned Cowrie internal from the running classes and the 15-name egress deny set;
4. installs the ``getCommand`` hook (when its pin and the deny set match) and the friction redirect hook (when the
   M-FRICTION pins match). If the ``getCommand`` hook cannot be installed, the egress classes are removed from the
   shared command table instead, so no session can reach the network through them (D-218);
5. derives module health: *applicable* modules (pins and content verified, hook installed) and *verified* ones (also
   listed in ``lab_verified_modules``, D-233). The endpoint applies applicable profiles; ``/health`` reports
   verified profiles as ``supported_profiles``, the only ones the controller binds;
6. serves the token-authenticated control endpoint on ``listen_endpoints``.

``write(event)`` tracks session connect/close and counts ``cowrie.command.input`` (the switch limit's command
count and the consistency rule's command line). A 60 s sweep purges entries whose transport is gone. Nothing here
ends, blocks or contains a session; the only close route is the guard-token route of the endpoint (D-175).

Configuration (image-level ``/etc/cowrie/cowrie.cfg`` from ``cowrie/config/cowrie.cfg``; every option can be
overridden by ``COWRIE_OUTPUT_CDPCONTROL_<OPTION>``):

    [output_cdpcontrol]
    enabled = true
    listen_endpoints = tcp:2224:interface=172.28.0.10
    content_path = cdp/content
    lab_verified_modules =      ; empty until the owner's lab verification passes (OT-09, D-233)
    token =                     ; COWRIE_OUTPUT_CDPCONTROL_TOKEN (>= 32 characters)
    guard_token =               ; COWRIE_OUTPUT_CDPCONTROL_GUARD_TOKEN: Safety Guard disconnect only (D-175)
"""
from __future__ import annotations

import importlib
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
    from . import cdpdeception_core as dc
except ImportError:  # pragma: no cover - top-level import in the repository
    import cdpcontrol_core as core  # type: ignore[no-redef]
    import cdpcontrol_hook as hook  # type: ignore[no-redef]
    import cdpcontrol_http as control_http  # type: ignore[no-redef]
    import cdpdeception_core as dc  # type: ignore[no-redef]

SECTION = "output_cdpcontrol"
SWEEP_INTERVAL_S = 60.0


def pin_targets() -> dict:
    """Pin name -> (running class, function name or None) for ``hook.verify_pins``; unimportable modules are left out
    (their pins then fail and the modules that need them become unverified)."""
    out = {"HoneyPotBaseProtocol.getCommand": (_protocol.HoneyPotBaseProtocol, "getCommand")}
    imports = {"fs": "cowrie.shell.fs", "events": "cowrie.core.events", "command": "cowrie.shell.command",
               "pipe": "cowrie.shell.pipe", "honeypot": "cowrie.shell.honeypot", "ssh": "cowrie.commands.ssh",
               "scp": "cowrie.commands.scp", "tee": "cowrie.commands.tee", "bash": "cowrie.commands.bash"}
    mods = {}
    for key, name in imports.items():
        try:
            mods[key] = importlib.import_module(name)
        except Exception:  # noqa: BLE001
            mods[key] = None
    spec = {"HoneyPotFilesystem.mkfile": ("fs", "HoneyPotFilesystem", "mkfile"),
            "HoneyPotFilesystem.mkdir": ("fs", "HoneyPotFilesystem", "mkdir"),
            "HoneyPotFilesystem.getfile": ("fs", "HoneyPotFilesystem", "getfile"),
            "HoneyPotFilesystem.file_contents": ("fs", "HoneyPotFilesystem", "file_contents"),
            "HoneyPotFilesystem._ensure_private_fs": ("fs", "HoneyPotFilesystem", "_ensure_private_fs"),
            "EventLog.dispatch": ("events", "EventLog", "dispatch"),
            "HoneyPotCommand.start": ("command", "HoneyPotCommand", "start"),
            "HoneyPotCommand.exit": ("command", "HoneyPotCommand", "exit"),
            "HoneyPotCommand.exec_command": ("command", "HoneyPotCommand", "exec_command"),
            "HoneyPotCommand.callLater": ("command", "HoneyPotCommand", "callLater"),
            "HoneyPotCommand.lineReceived": ("command", "HoneyPotCommand", "lineReceived"),
            "PipeProtocol._prepare_output_file": ("pipe", "PipeProtocol", "_prepare_output_file"),
            "PipeProtocol._setup_redirections": ("pipe", "PipeProtocol", "_setup_redirections"),
            "HoneyPotShell.command_not_found_message": ("honeypot", "HoneyPotShell", "command_not_found_message"),
            "Command_ssh": ("ssh", "Command_ssh", None), "Command_scp": ("scp", "Command_scp", None),
            "Command_tee.start": ("tee", "Command_tee", "start"), "Command_sh": ("bash", "Command_sh", None)}
    for pin, (key, cls_name, func) in spec.items():
        cls = getattr(mods.get(key), cls_name, None)
        if cls is not None:
            out[pin] = (cls, func)
    return out


class Output(cowrie.core.output.Output):
    """The plugin. Cowrie's base class calls ``start()`` from ``__init__``."""
    _log = Logger()

    def start(self) -> None:
        self.ports = []
        self._original_getcommand = None
        self._original_redirect = None
        self._sweeper = None
        self.enabled = False
        self.binder = None
        self.egress_fallback = None
        started_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        instance_id = secrets.token_hex(8)
        self.registry = core.Registry(instance_id=instance_id, clock=time.monotonic)
        info = core.health_info(started_at=started_at)
        token = CowrieConfig.get(SECTION, "token", fallback="")
        try:
            core.check_token_config(token)
        except core.ExtensionError as e:
            self._log.error("cdpcontrol: not starting: {err}", err=str(e))
            return
        content_path = CowrieConfig.get(SECTION, "content_path", fallback="cdp/content")
        try:
            self.content = dc.load_content(content_path)
        except dc.ContentError as e:
            self._log.error("cdpcontrol: content rejected, content modules unverified: {err}", err=str(e))
            self.content = None
        self.lab_verified = core.parse_module_list(CowrieConfig.get(SECTION, "lab_verified_modules", fallback=""))
        guard_token = CowrieConfig.get(SECTION, "guard_token", fallback="") or None

        def finder(sid):  # re-audit R-04 (D-189): sessions that never ran a command
            return core.find_transport_by_id(reactor.getReaders, sid)
        self.finder = finder
        kwargs = dict(registry=self.registry, token=token, info=info, clock=time.monotonic,
                      transport_finder=finder, health_extra=self._health_extra, on_applied=self._on_applied)
        try:
            self.state = control_http.ControlState(guard_token=guard_token, **kwargs)
        except core.ExtensionError as e:      # D-175: an unusable guard token disables only the guard routes
            self._log.error("cdpcontrol: guard token rejected, guard routes disabled: {err}", err=str(e))
            self.state = control_http.ControlState(**kwargs)
        self.pins = hook.verify_pins(pin_targets())
        self.deny_ok, self.deny_computed = hook.deny_set_ok(_protocol.HoneyPotBaseProtocol)
        self._install_hooks()
        self._refresh_health()
        listen = CowrieConfig.get(SECTION, "listen_endpoints", fallback="tcp:2224:interface=127.0.0.1")
        self.site = control_http.build_site(self.state, reactor=reactor)
        for description in listen.split():
            d = control_http.listen(reactor, description, self.site)
            d.addCallbacks(self._listening, self._listen_failed, errbackArgs=(description,))
        self._sweeper = task.LoopingCall(self._sweep)
        self._sweeper.clock = reactor
        self._sweeper.start(SWEEP_INTERVAL_S, now=False)
        self.enabled = True
        self._log.info("cdpcontrol: started instance {iid} (hook_ok={ok}, applicable={ap})", iid=instance_id,
                       ok=self.state.hook_ok, ap=sorted(self.registry.applicable))

    # ---- hooks and health -------------------------------------------------------------------------
    def _install_hooks(self) -> None:
        base = _protocol.HoneyPotBaseProtocol
        state, log = self.state, self._log

        def on_error(kind, sid):
            state.resolve_errors += 1
            log.error("cdpcontrol: {kind} for session {sid}; fail-closed decision applied", kind=kind, sid=sid)

        getcommand_ok = self.pins[core.GETCOMMAND_PIN].ok and self.deny_ok
        try:
            try:
                from . import cdpdeception_cowrie as binding
            except ImportError:  # pragma: no cover - top-level import outside the package
                import cdpdeception_cowrie as binding  # type: ignore[no-redef]
            self.binder = binding.Binder(self.registry, self.content, transport_finder=self.finder)
        except Exception as e:  # noqa: BLE001 - no binding: no hook (and the egress fallback below)
            log.error("cdpcontrol: binding unavailable: {err}", err=repr(e))
            self.binder = None
        if not getcommand_ok or self.binder is None:
            removed = hook.purge_egress(base)
            self.egress_fallback = {"purged": removed}
            log.error("cdpcontrol: hook not installed (getCommand pin {p}, deny set {d}); removed {n} egress command "
                      "names from the command table", p=self.pins[core.GETCOMMAND_PIN].ok, d=self.deny_ok, n=len(removed))
            return
        self._original_getcommand = hook.install(base, self.registry, self.binder, on_error)
        state.hook_installed = True
        if all(self.pins[n].ok for n in core.MODULE_PINS[dc.M_FRICTION]):
            import cowrie.shell.pipe as pipe
            self._original_redirect = hook.install_redirect_hook(pipe.PipeProtocol, self.binder, on_error)

    def _refresh_health(self) -> None:
        self.health = core.module_health(self.pins, self.content, hook_installed=self.state.hook_installed,
                                         lab_verified=self.lab_verified)
        if self._original_redirect is None:      # M-FRICTION needs its redirect hook
            h = self.health[dc.M_FRICTION]
            self.health[dc.M_FRICTION] = core.ModuleHealth(h.module, h.pin_ok, h.content_ok, False, False,
                                                           h.content_sha256)
        self.registry.set_applicable(core.profiles_where(self.health, "applicable"))

    def _health_extra(self) -> dict:
        return {"modules": {m: h.to_dict() for m, h in self.health.items()},
                "applicable_profiles": sorted(core.profiles_where(self.health, "applicable")),
                "supported_profiles": sorted(core.profiles_where(self.health, "verified")),
                "lab_verified_modules": sorted(self.lab_verified),
                "pins": {n: r.to_dict() for n, r in self.pins.items()},
                "deny_set_ok": self.deny_ok, "egress_fallback": self.egress_fallback,
                "content": self.content.health() if self.content is not None else None,
                "delay_bounds": core.delay_bounds(),
                "binder_errors": self.binder.errors if self.binder is not None else None}

    def _on_applied(self, sid, result, payload) -> None:
        if self.binder is not None:
            self.binder.on_applied(sid, result, payload)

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
            elif eventid == "cowrie.command.input":
                self.registry.command_input(sid, event.get("input", ""))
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
        if self._original_redirect is not None:
            import cowrie.shell.pipe as pipe
            hook.uninstall_redirect_hook(pipe.PipeProtocol, self._original_redirect)
            self._original_redirect = None
        if self._original_getcommand is not None:
            hook.uninstall(_protocol.HoneyPotBaseProtocol, self._original_getcommand)
            self._original_getcommand = None
            if hasattr(self, "state"):
                self.state.hook_installed = False
