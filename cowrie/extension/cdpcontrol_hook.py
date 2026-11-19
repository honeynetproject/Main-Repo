"""The per-session command-resolution hook of the CDP Cowrie extension (D-129, D-130).

No Twisted and no Cowrie import: the protocol class is passed in, so the repository tests run this
against a stand-in class and the image build runs it against the real
``cowrie.shell.protocol.HoneyPotBaseProtocol``.

``verify_pins`` checks that the running class matches the pinned facts (the SHA-256 of the
``getCommand`` source and the 15-name egress deny set computed from the live command table).
``install`` replaces ``getCommand`` on the class with a wrapper that resolves the session's profile
first. Fail-closed rule (owner item 2): **no failure can let a suppressed egress command run.**

- the session lookup raises            -> egress names DENY, others stock, error reported;
- the registry resolution raises       -> egress names DENY, others stock, error reported;
- ``transportId`` simply absent        -> stock (no session can hold a profile; Telnet is disabled);
- a template is missing                -> stock for that name (Profile G only; never an egress name).

Class-based egress denial (``cdp-cowrie-ext-v2``, audit F-15, D-171): the name check alone missed
path variants (``./wget``, ``/usr/bin/../bin/wget``, ``//usr/bin/wget``) that Cowrie's own
resolution maps to the same egress command classes. For a ``SAFE_BASELINE`` session the wrapper
therefore also runs the stock resolution and denies its result when the resolved command class comes
from an egress module (``core.is_egress_command``). The same applies when the session or its profile
cannot be determined (fail closed). Other profiles are unchanged.

Errors are reported through ``on_error``; the plugin counts them and ``/health`` turns
``hook_ok`` false, so the controller stops applying profiles.
"""
from __future__ import annotations

import inspect
import weakref
from typing import Callable, Mapping, Optional, Tuple

try:
    from . import cdpcontrol_core as core
except ImportError:  # imported as a top-level module in the repository tests
    import cdpcontrol_core as core  # type: ignore[no-redef]

MARKER = "_cdpcontrol_wrapped"


def verify_pins(base_cls, source_path: Optional[str] = None) -> Tuple[bool, str]:
    """(ok, reason). ``source_path`` defaults to the file that defines ``base_cls``."""
    if getattr(base_cls.getCommand, MARKER, False):
        return False, "getCommand is already wrapped"
    try:
        path = source_path or inspect.getsourcefile(base_cls)
        actual = core.function_source_sha256(path, base_cls.__name__, "getCommand") if path else None
    except (OSError, TypeError, SyntaxError, UnicodeDecodeError) as e:
        return False, f"cannot read the protocol source: {type(e).__name__}"
    if actual != core.PINNED_GETCOMMAND_SHA256:
        return False, f"getCommand source hash {actual} differs from the pin"
    ok, computed = core.deny_set_matches(getattr(base_cls, "commands", {}))
    if not ok:
        return False, f"egress deny set differs from the pin: {sorted(computed)}"
    return True, "pins verified"


def _fail_closed(cmd) -> object:
    return core.DENY if cmd in core.PINNED_SAFE_BASELINE_DENY else None


def install(base_cls, registry: "core.Registry", templates: Mapping[str, bytes],
            on_error: Callable[[str, Optional[str]], None]):
    """Wrap ``base_cls.getCommand``; returns the original for ``uninstall``. Call ``verify_pins`` first."""
    original = base_cls.getCommand
    if getattr(original, MARKER, False):
        raise RuntimeError("getCommand is already wrapped")
    deny = core.PINNED_SAFE_BASELINE_DENY

    def getCommand(proto, cmd, paths, cwd):
        sid = None
        uncertain = False
        try:
            transport = proto.getProtoTransport()
            sid = getattr(transport, "transportId", None)
            if isinstance(sid, str) and sid:
                registry.touch(sid, weakref.ref(transport))
            else:
                sid = None
        except Exception as e:  # noqa: BLE001 - the session is unknown: deny egress, never raise into Cowrie
            on_error(f"session_lookup:{type(e).__name__}", None)
            decision, uncertain = _fail_closed(cmd), True
        else:
            decision, error = core.safe_resolve(registry, sid, cmd, deny, templates)
            if error is not None:
                on_error(f"resolve:{error}", sid)
                uncertain = True
        if decision is core.DENY:
            return None                                   # Cowrie prints its own "command not found"
        if decision is not None:
            return proto.txtcmd(decision)                 # static response, arguments ignored
        resolved = original(proto, cmd, paths, cwd)
        if resolved is not None and core.is_egress_command(resolved):
            if uncertain:
                return None                               # fail closed: the profile is unknown
            try:
                safe = registry.profile_of(sid) == "SAFE_BASELINE"
            except Exception as e:  # noqa: BLE001
                on_error(f"profile_lookup:{type(e).__name__}", sid)
                return None
            if safe:
                return None                               # a path variant of a suppressed egress command (F-15)
        return resolved

    setattr(getCommand, MARKER, True)
    getCommand.__wrapped__ = original
    base_cls.getCommand = getCommand
    return original


def uninstall(base_cls, original) -> None:
    if getattr(base_cls.getCommand, MARKER, False):
        base_cls.getCommand = original
