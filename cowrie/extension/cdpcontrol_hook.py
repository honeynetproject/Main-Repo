"""The per-session hooks of the CDP Cowrie extension v3 (D-129, D-171, D-218, D-233).

No Twisted and no Cowrie import: the classes are passed in, so the repository tests run this against stand-ins and
the image build runs it against the real Cowrie 3.1.5 classes.

``verify_pins`` hashes the source of every pinned Cowrie internal (``cdpcontrol_core.PINS``) from the running
classes. ``install`` replaces ``HoneyPotBaseProtocol.getCommand`` with a wrapper that runs Cowrie's own resolution
and then asks the *binder* (``cdpdeception_cowrie.Binder`` in the image) which class answers for this session.

Fail-closed rule (D-218, owner item 2): **no failure can let a stock egress class run.**
- the session lookup raises            -> egress classes denied, everything else stock, error reported;
- the binder raises                    -> egress classes denied, everything else stock, error reported;
- the binder returns an egress class   -> denied, error reported (an invariant the wrapper enforces itself);
- ``transportId`` absent               -> the binder answers as for PROFILE_A (network offline).

``install_redirect_hook`` wraps ``PipeProtocol._prepare_output_file`` for Profile F's friction on shell
redirections into persistence paths; any error there falls back to Cowrie's own behaviour, which is safe.
Errors are reported through ``on_error``; the plugin counts them and ``/health`` turns ``hook_ok`` false.
"""
from __future__ import annotations

import inspect
import weakref
from typing import Callable, Dict, Mapping, Optional, Tuple

try:
    from . import cdpcontrol_core as core
except ImportError:  # imported as a top-level module in the repository tests
    import cdpcontrol_core as core  # type: ignore[no-redef]

MARKER = "_cdpcontrol_wrapped"


def verify_pins(targets: Mapping[str, Tuple[object, Optional[str]]],
                expected: Mapping[str, Tuple[str, str, Optional[str], str]] = core.PINS) -> Dict[str, core.PinResult]:
    """Hash each pinned internal from its running class. ``targets`` maps a pin name to (class, function name or
    None for the whole class); a missing target, an unreadable source or an already wrapped method fails its pin."""
    out: Dict[str, core.PinResult] = {}
    for name, (_rel, cls_name, func, want) in expected.items():
        actual = None
        target = targets.get(name)
        if target is not None:
            cls, fname = target
            try:
                if fname is not None and getattr(getattr(cls, fname, None), MARKER, False):
                    actual = "wrapped"
                else:
                    path = inspect.getsourcefile(cls)
                    actual = core.function_source_sha256(path, cls_name, fname) if path else None
            except (OSError, TypeError, SyntaxError, UnicodeDecodeError):
                actual = None
        out[name] = core.PinResult(name, want, actual)
    return out


def deny_set_ok(base_cls) -> Tuple[bool, list]:
    ok, computed = core.deny_set_matches(getattr(base_cls, "commands", {}))
    return ok, sorted(computed)


def _deny_if_egress(resolved):
    return None if core.is_egress_command(resolved) else resolved


def install(base_cls, registry: "core.Registry", binder, on_error: Callable[[str, Optional[str]], None]):
    """Wrap ``base_cls.getCommand``; returns the original for ``uninstall``. Verify the pins first.

    ``binder.bind(proto, sid, cmd, paths, cwd, resolved)`` returns the class that answers (or None)."""
    original = base_cls.getCommand
    if getattr(original, MARKER, False):
        raise RuntimeError("getCommand is already wrapped")

    def getCommand(proto, cmd, paths, cwd):
        sid = None
        try:
            transport = proto.getProtoTransport()
            sid = getattr(transport, "transportId", None)
            if isinstance(sid, str) and sid:
                registry.touch(sid, weakref.ref(transport))
            else:
                sid = None
        except Exception as e:  # noqa: BLE001 - the session is unknown: deny egress, never raise into Cowrie
            on_error(f"session_lookup:{type(e).__name__}", None)
            return _deny_if_egress(original(proto, cmd, paths, cwd))
        resolved = original(proto, cmd, paths, cwd)       # Cowrie's own resolution; its errors stay stock
        try:
            result = binder.bind(proto, sid, cmd, paths, cwd, resolved)
        except Exception as e:  # noqa: BLE001 - fail closed for egress, stock for the rest
            on_error(f"bind:{type(e).__name__}", sid)
            return _deny_if_egress(resolved)
        if result is not None and core.is_egress_command(result):
            on_error("bind:egress_class_returned", sid)
            return None
        return result

    setattr(getCommand, MARKER, True)
    getCommand.__wrapped__ = original
    base_cls.getCommand = getCommand
    return original


def uninstall(base_cls, original) -> None:
    if getattr(base_cls.getCommand, MARKER, False):
        base_cls.getCommand = original


def install_redirect_hook(pipe_cls, binder, on_error: Callable[[str, Optional[str]], None]):
    """Wrap ``pipe_cls._prepare_output_file``: ``binder.redirect_refusal(pp, target)`` returns an error line to
    refuse the redirection (Cowrie then skips the command, as for its own redirection errors) or None."""
    original = pipe_cls._prepare_output_file
    if getattr(original, MARKER, False):
        raise RuntimeError("_prepare_output_file is already wrapped")

    def _prepare_output_file(pp, target, append):
        try:
            refusal = binder.redirect_refusal(pp, target)
        except Exception as e:  # noqa: BLE001 - friction is a deception, not a control: stock behaviour is safe
            on_error(f"redirect:{type(e).__name__}", None)
            refusal = None
        if refusal is not None:
            pp._emit_redirection_error(refusal)
            return None
        return original(pp, target, append)

    setattr(_prepare_output_file, MARKER, True)
    _prepare_output_file.__wrapped__ = original
    pipe_cls._prepare_output_file = _prepare_output_file
    return original


def uninstall_redirect_hook(pipe_cls, original) -> None:
    if getattr(pipe_cls._prepare_output_file, MARKER, False):
        pipe_cls._prepare_output_file = original


def purge_egress(base_cls) -> list:
    """Last-resort D-218 defence when the hook cannot be installed: remove every egress class from the shared command
    table, so no session can resolve one by name or by path (paths then fall through to Cowrie's file execution,
    which has no network). Returns the removed names."""
    table = getattr(base_cls, "commands", None)
    if not isinstance(table, dict):
        return []
    removed = sorted(name for name, cls in table.items() if core.is_egress_command(cls))
    for name in removed:
        del table[name]
    return removed
