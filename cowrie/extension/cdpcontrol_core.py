"""Pure control logic of the CDP Cowrie extension ``cdp-cowrie-ext-v3`` (D-129, D-134, D-171, D-217 to D-220, D-233).

No Twisted and no Cowrie import: the repository tests run it in the plain venvs, and the image copies it next to
the plugin as ``cowrie.output.cdpcontrol_core``. It holds:

- the pinned facts a running Cowrie must match (``PINS``: source hashes of every Cowrie internal the modules use,
  plus the 15-name egress deny set) and which module needs which pin (``MODULE_PINS``);
- module health: a module is *applicable* when the hook is installed, its pins match and its content verified; it is
  *verified* when it is also listed as lab-verified (``lab_verified_modules``, D-233). The extension applies
  applicable profiles (so the owner's lab tool can exercise them); the controller binds only verified ones;
- the per-session registry: the profile plus the module state of ``cdpdeception_core.DeceptionState``, the command
  count from ``cowrie.command.input`` events and the time of the last profile change (switch limit, D-224, D-239);
- request validation, token comparison and the unauthenticated-failure limiter (D-134), and the static health facts.

Python 3.9+ (the image runs Python 3.13). Standard library only.
"""
from __future__ import annotations

import ast
import hashlib
import hmac
import importlib
import json
import os
import random
import re
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Callable, Dict, FrozenSet, Iterable, List, Mapping, Optional, Tuple

try:
    from . import cdpdeception_core as dc
except ImportError:  # imported as a top-level module in the repository tests
    import cdpdeception_core as dc  # type: ignore[no-redef]

EXTENSION_VERSION = "cdp-cowrie-ext-v3"
EVENTS_VERSION = dc.EVENTS_VERSION
CATALOGUE_VERSION = dc.CATALOGUE_VERSION
BASE_IMAGE_DIGEST = "sha256:797d45ca8823d313bec0994232b982f3b99412d4e68e234608d6c1f78d32e3fe"   # D-060/D-129
COWRIE_VERSION_PINNED = "3.1.5"
# SHA-256 of the source of HoneyPotBaseProtocol.getCommand at tag v3.1.5 (AST segment, decorators included). D-129.
PINNED_GETCOMMAND_SHA256 = "65b935bac63e94e05be01894d5fbef89c43d77de0992f7c47499e0ad3fd1c1d1"

PROFILES: Tuple[str, ...] = dc.PROFILES
ACTION_TO_PROFILE: Mapping[int, str] = dc.ACTION_TO_PROFILE
STOCK_PROFILE = dc.STOCK_PROFILE
MODULES: Tuple[str, ...] = dc.MODULES
PROFILE_MODULES = dc.PROFILE_MODULES

EGRESS_MODULES: FrozenSet[str] = dc.EGRESS_MODULES
# Historical (extension v2, D-130): the six static Profile G names. v3 does not use it; it is kept only because the
# frozen Phase 13A response model (ai_core/rl_training/mechanical.py) restates it and its test compares the two.
PROFILE_G_TEMPLATES: Mapping[str, Tuple[str, ...]] = MappingProxyType({
    "uptime": ("uptime", "/usr/bin/uptime"), "w": ("w", "/usr/bin/w"), "last": ("last", "/usr/bin/last"),
    "dmesg": ("dmesg", "/bin/dmesg"), "lscpu": ("lscpu", "/usr/bin/lscpu"), "nproc": ("nproc", "/usr/bin/nproc")})
PINNED_SAFE_BASELINE_DENY: FrozenSet[str] = frozenset({
    "wget", "/usr/bin/wget", "dget", "/usr/bin/dget", "curl", "/usr/bin/curl", "tftp", "/usr/bin/tftp",
    "ftpget", "/usr/bin/ftpget", "nc", "/bin/nc", "/usr/bin/nc", "netcat", "/bin/netcat"})

# Pins (stage-0 audit, D-233): name -> (source file relative to the cowrie package, class, function or None for the
# whole class, SHA-256 of the AST segment). Computed against the cowrie==3.1.5 wheel whose RECORD hashes all match
# (docs/phases/evidence/phase13v2_mechanism_audit.json); re-checked at runtime against the running classes.
PINS: Mapping[str, Tuple[str, str, Optional[str], str]] = MappingProxyType({
    "HoneyPotBaseProtocol.getCommand": ("shell/protocol.py", "HoneyPotBaseProtocol", "getCommand",
                                        PINNED_GETCOMMAND_SHA256),
    "HoneyPotFilesystem.mkfile": ("shell/fs.py", "HoneyPotFilesystem", "mkfile", "85512e18ef2dff6865d09cb3c509df9e04369ed9e72a29758017625cbe677ad3"),
    "HoneyPotFilesystem.mkdir": ("shell/fs.py", "HoneyPotFilesystem", "mkdir", "87a3406afae2dd25a2d3d988688377d8f11fd6cd33bea5ab14a80a0675541a9c"),
    "HoneyPotFilesystem.getfile": ("shell/fs.py", "HoneyPotFilesystem", "getfile", "57a3d2b313e20b18d2017dfa6af9d917a1f7997f8ce99b6438dfccc32e2401e0"),
    "HoneyPotFilesystem.file_contents": ("shell/fs.py", "HoneyPotFilesystem", "file_contents", "97a07a66e1ecf1e3c05ebe22553e72eecaebf014f6b84ab3a713652e1565bea8"),
    "HoneyPotFilesystem._ensure_private_fs": ("shell/fs.py", "HoneyPotFilesystem", "_ensure_private_fs", "263c8d1b0f1c29613eb23be6a6cfe8b54adc127cef09e26294b105522fee5bdc"),
    "EventLog.dispatch": ("core/events.py", "EventLog", "dispatch", "3e71c37bb52f7272386229ec4747b90a2ed1ac02938b2e5e2d773537943e3962"),
    "HoneyPotCommand.start": ("shell/command.py", "HoneyPotCommand", "start", "68f95a633a66ab301bd4da2e759e39fd2b3907248444662ec9a58c8ea4aec1b6"),
    "HoneyPotCommand.exit": ("shell/command.py", "HoneyPotCommand", "exit", "a2efbaa29a6d631b7d7f543775897532449e33ed3de7d34cd64546236a99aadb"),
    "HoneyPotCommand.exec_command": ("shell/command.py", "HoneyPotCommand", "exec_command", "6679ff98e763e0a8ab524a5b7c860809ce66da51fd0ad60d49c0296a88abc0bb"),
    "HoneyPotCommand.callLater": ("shell/command.py", "HoneyPotCommand", "callLater", "98d940d14566a0ccbec2710a690aab238e90b089f8d5fa1bcc93f1ab415f4a5d"),
    "HoneyPotCommand.lineReceived": ("shell/command.py", "HoneyPotCommand", "lineReceived", "3fc199a9d179d76e8c3260ae73e85ec4ff9982b80a1213eac3e937d81c54d835"),
    "PipeProtocol._prepare_output_file": ("shell/pipe.py", "PipeProtocol", "_prepare_output_file", "04190082ab56c49c0c23d3f4bb055d59e0d1270480ca2580c6e4ac4eb3662336"),
    "PipeProtocol._setup_redirections": ("shell/pipe.py", "PipeProtocol", "_setup_redirections", "873c8799a4e12b4d35a82ceae685c4930cf9ee92c64e4be6c4332cc5c21f3202"),
    "HoneyPotShell.command_not_found_message": ("shell/honeypot.py", "HoneyPotShell", "command_not_found_message",
                                                "856ae94ed7de02ccf83ac33ac5dc24018aeee36e3471a5e47414e67258fdb35d"),
    "Command_ssh": ("commands/ssh.py", "Command_ssh", None, "11e6b81bcd84e443e88a6cbe2476a23bbc5553217568b5da883b67b33e61d69f"),
    "Command_scp": ("commands/scp.py", "Command_scp", None, "91ac5a3e92b78b96d552683e2d0de054ec671145df28347098a3baa0d91ef1e7"),
    "Command_tee.start": ("commands/tee.py", "Command_tee", "start", "a3d833c3ebe62d4b85668dededce2ca2709a348162ee3787cd455813374c793f"),
    "Command_sh": ("commands/bash.py", "Command_sh", None, "8de27e1bc3dc3c460c842d3d30b2e247e19ef3f337caebb4041addf91ecaff63"),
})
GETCOMMAND_PIN = "HoneyPotBaseProtocol.getCommand"
_FS = ("HoneyPotFilesystem.mkfile", "HoneyPotFilesystem.mkdir", "HoneyPotFilesystem.getfile",
       "HoneyPotFilesystem.file_contents", "HoneyPotFilesystem._ensure_private_fs")
_TEXT = ("HoneyPotCommand.exec_command", "HoneyPotShell.command_not_found_message")
MODULE_PINS: Mapping[str, Tuple[str, ...]] = MappingProxyType({
    dc.M_NET_DENY: (GETCOMMAND_PIN,),
    dc.M_NET_OFFLINE: (GETCOMMAND_PIN, "EventLog.dispatch"),
    dc.M_NET_SIMULATE: (GETCOMMAND_PIN, "EventLog.dispatch") + _FS,
    dc.M_EXEC_SIMULATE: (GETCOMMAND_PIN, "EventLog.dispatch", "Command_sh"),
    dc.M_PKG_SIMULATE: (GETCOMMAND_PIN, "EventLog.dispatch") + _TEXT,
    dc.M_DELAY: (GETCOMMAND_PIN, "EventLog.dispatch", "HoneyPotCommand.start", "HoneyPotCommand.exit",
                 "HoneyPotCommand.callLater", "HoneyPotCommand.lineReceived"),
    dc.M_DECOY: (GETCOMMAND_PIN, "EventLog.dispatch") + _FS,
    dc.M_BREADCRUMB: (GETCOMMAND_PIN, "EventLog.dispatch", "Command_ssh", "Command_scp") + _FS + _TEXT,
    dc.M_FRICTION: (GETCOMMAND_PIN, "EventLog.dispatch", "PipeProtocol._prepare_output_file",
                    "PipeProtocol._setup_redirections", "Command_tee.start") + _TEXT,
    dc.M_TEMPLATES: (GETCOMMAND_PIN, "EventLog.dispatch") + _TEXT,
})

REGISTRY_CAP = 10000
ORPHAN_BOUND_S = 24 * 3600.0
MAX_BODY_BYTES = 4096
MIN_TOKEN_LEN = 32
SAFE_ID_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,80}$")
UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")

CODE_SESSION_NOT_FOUND = "session_not_found"
CODE_UNSUPPORTED_PROFILE = "unsupported_profile"
CODE_INVALID_REQUEST = "invalid_request"
CODE_REGISTRY_FULL = "registry_full"
CODE_HOOK_UNAVAILABLE = "hook_unavailable"
CODE_NO_TRANSPORT = "no_transport_reference"
CODE_FORBIDDEN = "forbidden_for_this_token"


class ExtensionError(Exception):
    pass


class RequestError(ExtensionError):
    def __init__(self, code: str, detail: str):
        super().__init__(detail)
        self.code = code
        self.detail = detail


# ---- pinned facts ---------------------------------------------------------------------------------

def _segment_sha256(lines: List[str], node) -> str:
    start = (node.decorator_list[0].lineno if getattr(node, "decorator_list", None) else node.lineno) - 1
    return hashlib.sha256("".join(lines[start:node.end_lineno]).encode("utf-8")).hexdigest()


def function_source_sha256(path, class_name: str, func_name: Optional[str]) -> Optional[str]:
    """SHA-256 of a method's (or, with ``func_name=None``, a whole class's) source segment. None if absent."""
    src = Path(path).read_text(encoding="utf-8")
    lines = src.splitlines(keepends=True)
    for node in ast.walk(ast.parse(src)):
        if isinstance(node, ast.ClassDef) and node.name == class_name:
            if func_name is None:
                return _segment_sha256(lines, node)
            for fn in node.body:
                if isinstance(fn, ast.FunctionDef) and fn.name == func_name:
                    return _segment_sha256(lines, fn)
    return None


def compute_deny_set(command_table: Mapping[str, object]) -> FrozenSet[str]:
    """Every registered name whose command class comes from an egress module."""
    return frozenset(name for name, cls in command_table.items() if getattr(cls, "__module__", None) in EGRESS_MODULES)


def is_egress_command(resolved) -> bool:
    """True when a resolved Cowrie command class comes from one of the egress modules (F-15, D-218)."""
    try:
        return getattr(resolved, "__module__", None) in EGRESS_MODULES
    except Exception:  # noqa: BLE001 - an unreadable object is treated as egress (fail closed)
        return True


def deny_set_matches(command_table: Mapping[str, object]) -> Tuple[bool, FrozenSet[str]]:
    computed = compute_deny_set(command_table)
    return computed == PINNED_SAFE_BASELINE_DENY, computed


@dataclass(frozen=True)
class PinResult:
    name: str
    expected: str
    actual: Optional[str]

    @property
    def ok(self) -> bool:
        return self.actual is not None and self.actual == self.expected

    def to_dict(self) -> dict:
        return {"expected": self.expected, "actual": self.actual, "ok": self.ok}


@dataclass(frozen=True)
class ModuleHealth:
    module: str
    pin_ok: bool
    content_ok: bool
    applicable: bool          # the extension may apply profiles that use it
    verified: bool            # also lab-verified (D-233): the controller may bind it
    content_sha256: Optional[str]

    def to_dict(self) -> dict:
        return {"pin_ok": self.pin_ok, "content_ok": self.content_ok, "applicable": self.applicable,
                "verified": self.verified, "content_sha256": self.content_sha256}


def module_content_sha256(content, module: str) -> Optional[str]:
    sets = dc.SET_MODULES.get(module, ())
    if not sets or content is None:
        return None
    digests = [content.set_sha256(s) or "" for s in sets]
    return hashlib.sha256("|".join(digests).encode("ascii")).hexdigest()


def module_health(pins: Mapping[str, PinResult], content, *, hook_installed: bool,
                  lab_verified: Iterable[str]) -> Dict[str, ModuleHealth]:
    verified_set = frozenset(lab_verified)
    out = {}
    for module in MODULES:
        pin_ok = all(name in pins and pins[name].ok for name in MODULE_PINS[module])
        content_ok = dc.module_content_ok(content, module)
        applicable = bool(hook_installed and pin_ok and content_ok)
        out[module] = ModuleHealth(module, pin_ok, content_ok, applicable, applicable and module in verified_set,
                                   module_content_sha256(content, module))
    return out


def profiles_where(health: Mapping[str, ModuleHealth], attr: str) -> FrozenSet[str]:
    """Profiles all of whose modules have ``attr`` (``applicable`` or ``verified``) set."""
    return frozenset(p for p, mods in PROFILE_MODULES.items() if all(getattr(health[m], attr) for m in mods))


def parse_module_list(text) -> FrozenSet[str]:
    """``lab_verified_modules`` from the configuration: names separated by spaces or commas; unknown names ignored."""
    if not isinstance(text, str):
        return frozenset()
    return frozenset(w for w in re.split(r"[\s,]+", text.strip()) if w in MODULES)


# ---- health metadata ------------------------------------------------------------------------------

VERSION_RE = re.compile(r"[0-9A-Za-z][0-9A-Za-z.+!_-]{0,63}")
HEALTH_INFO_KEYS = ("extension_version", "events_version", "catalogue_version", "content_version", "extension_commit",
                    "base_image_digest", "cowrie_version", "started_at", "pinned_getcommand_sha256")


def _version_text(value) -> Optional[str]:
    return value if isinstance(value, str) and VERSION_RE.fullmatch(value) else None


def cowrie_version(import_module: Callable[[str], object] = importlib.import_module) -> Optional[str]:
    """The running Cowrie's version string, or None when no plausible string can be read.

    Cowrie 3.1.5 binds ``cowrie.__version__`` to the generated ``cowrie._version`` *module*, so the string is read
    from ``cowrie._version.__version__``; the package attribute is used only when it is itself a version string."""
    for name in ("cowrie._version", "cowrie"):
        try:
            value = getattr(import_module(name), "__version__", None)
        except Exception:  # noqa: BLE001 - an unreadable version is reported as None
            continue
        text = _version_text(value)
        if text is not None:
            return text
    return None


def health_info(*, started_at: str, environ: Optional[Mapping[str, str]] = None,
                import_module: Callable[[str], object] = importlib.import_module) -> Dict[str, Optional[str]]:
    """The static part of the ``/health`` response (strings or None only)."""
    env = os.environ if environ is None else environ
    return {"extension_version": EXTENSION_VERSION, "events_version": EVENTS_VERSION,
            "catalogue_version": CATALOGUE_VERSION, "content_version": dc.CONTENT_VERSION,
            "extension_commit": env.get("CDP_EXTENSION_COMMIT"),
            "base_image_digest": env.get("CDP_BASE_IMAGE_DIGEST", BASE_IMAGE_DIGEST),
            "cowrie_version": cowrie_version(import_module), "started_at": started_at,
            "pinned_getcommand_sha256": PINNED_GETCOMMAND_SHA256}


def delay_bounds() -> dict:
    return {"min_ms": dc.DELAY_MIN_MS, "max_ms": dc.DELAY_MAX_MS, "cap_ms": dc.DELAY_CAP_MS,
            "budget_ms": dc.DELAY_BUDGET_MS}


# ---- registry -------------------------------------------------------------------------------------

@dataclass(frozen=True)
class SessionProfile:
    profile: str
    decision_id: Optional[str]
    set_at: float
    instance_id: str


@dataclass(frozen=True)
class SessionView:
    session_id: str
    active_profile: str
    source: str                     # "stock" | "applied"
    decision_id: Optional[str]
    live: bool

    def to_dict(self) -> dict:
        return {"session_id": self.session_id, "active_profile": self.active_profile, "source": self.source,
                "decision_id": self.decision_id, "live": self.live}


@dataclass(frozen=True)
class ApplyResult:
    ok: bool
    code: str
    previous_profile: Optional[str]
    previous_source: Optional[str]
    active_profile: Optional[str]
    changed: bool = False


@dataclass
class _Live:
    connected_at: float
    state: dc.DeceptionState
    command_count: int = 0
    changed_at: Optional[float] = None          # monotonic time of the last profile change
    changed_at_count: Optional[int] = None      # command count at the last profile change
    previous_profile: Optional[str] = None      # profile before the last change


class Registry:
    """Per-session profiles and module state keyed by Cowrie's ``transportId``. Single-threaded (reactor thread)."""

    def __init__(self, *, instance_id: str, clock: Callable[[], float], cap: int = REGISTRY_CAP,
                 orphan_bound_s: float = ORPHAN_BOUND_S, seed_fn: Optional[Callable[[str], int]] = None):
        if not isinstance(instance_id, str) or not instance_id:
            raise ExtensionError("instance_id must be a non-empty string")
        self.instance_id = instance_id
        self._clock = clock
        self._cap = int(cap)
        self._orphan_bound = float(orphan_bound_s)
        self._seed_fn = seed_fn or (lambda sid: random.SystemRandom().getrandbits(64))
        self._live: Dict[str, _Live] = {}
        self._entries: Dict[str, SessionProfile] = {}
        self._refs: Dict[str, Callable[[], object]] = {}      # sid -> weak reference callable (SSH transport)
        self._last_event: Dict[str, float] = {}
        self.applicable: FrozenSet[str] = frozenset()        # set by the plugin from module health
        self.applied_total = 0
        self.purged_total = 0

    # -- events --------------------------------------------------------------------------------------
    def session_connected(self, sid: str, now: Optional[float] = None) -> None:
        if valid_session_id(sid):
            now = self._clock() if now is None else now
            if sid not in self._live:
                self._live[sid] = _Live(now, dc.DeceptionState(seed=int(self._seed_fn(sid))))
            self._last_event[sid] = now

    def session_closed(self, sid: str) -> None:
        self._live.pop(sid, None)
        self._entries.pop(sid, None)
        self._refs.pop(sid, None)
        self._last_event.pop(sid, None)

    def event(self, sid: str, now: Optional[float] = None) -> None:
        if sid in self._live or sid in self._entries:
            self._last_event[sid] = self._clock() if now is None else now

    def command_input(self, sid: str, line, now: Optional[float] = None) -> None:
        """A ``cowrie.command.input`` event: the command Phase 7 counts (switch limit) and the consistency line."""
        live = self._live.get(sid)
        if live is None:
            return
        live.command_count += 1
        live.state.last_line_digest = dc.line_digest(line)
        self.event(sid, now)

    def touch(self, sid: Optional[str], ref: Optional[Callable[[], object]]) -> None:
        """Remember a weak reference to the session's transport the first time it runs a command."""
        if sid and ref is not None and sid not in self._refs and (sid in self._live or sid in self._entries):
            self._refs[sid] = ref

    def set_applicable(self, profiles: Iterable[str]) -> None:
        self.applicable = frozenset(p for p in profiles if p in PROFILES)

    # -- queries -------------------------------------------------------------------------------------
    def is_live(self, sid: str) -> bool:
        return sid in self._live

    def get(self, sid: str) -> Optional[SessionView]:
        if sid not in self._live:
            return None
        entry = self._entries.get(sid)
        if entry is None:
            return SessionView(sid, STOCK_PROFILE, "stock", None, True)
        return SessionView(sid, entry.profile, "applied", entry.decision_id, True)

    def entry(self, sid: Optional[str]) -> Optional[SessionProfile]:
        return self._entries.get(sid) if sid else None

    def state_of(self, sid: Optional[str]) -> Optional[dc.DeceptionState]:
        live = self._live.get(sid) if sid else None
        return live.state if live is not None else None

    def previous_profile_of(self, sid: Optional[str]) -> Optional[str]:
        live = self._live.get(sid) if sid else None
        return live.previous_profile if live is not None else None

    def session_info(self, sid: str, now: Optional[float] = None) -> Optional[dict]:
        """The ``/profile`` read-back with the v3 fields the controller's switch limit and delay budget use."""
        view = self.get(sid)
        if view is None:
            return None
        live = self._live[sid]
        now = self._clock() if now is None else now
        d = view.to_dict()
        d.update({"instance_id": self.instance_id, "command_count": live.command_count,
                  "commands_since_change": (None if live.changed_at_count is None
                                            else live.command_count - live.changed_at_count),
                  "seconds_since_change": (None if live.changed_at is None
                                           else round(max(0.0, now - live.changed_at), 3)),
                  "delay_spent_ms": live.state.delay_spent_ms, "delay_budget_ms": dc.DELAY_BUDGET_MS,
                  "delay_budget_exhausted": live.state.delay_exhausted,
                  "overlays": sorted(live.state.overlays_applied)})
        return d

    def transport_of(self, sid: str):
        """The live session's transport (weakly referenced once it ran a command), or None (D-175)."""
        ref = self._refs.get(sid)
        transport = ref() if ref is not None else None
        if transport is None or getattr(transport, "transport", object()) is None:
            return None
        return transport

    def profile_of(self, sid: Optional[str]) -> str:
        entry = self._entries.get(sid) if sid else None
        return entry.profile if entry is not None else STOCK_PROFILE

    # -- mutation ------------------------------------------------------------------------------------
    def apply(self, sid: str, profile: str, decision_id: Optional[str], now: Optional[float] = None) -> ApplyResult:
        if profile not in PROFILES or profile not in self.applicable:
            return ApplyResult(False, CODE_UNSUPPORTED_PROFILE, None, None, None)
        if sid not in self._live:
            return ApplyResult(False, CODE_SESSION_NOT_FOUND, None, None, None)
        previous = self.get(sid)
        if sid not in self._entries and len(self._entries) >= self._cap:
            return ApplyResult(False, CODE_REGISTRY_FULL, previous.active_profile, previous.source, None)
        now = self._clock() if now is None else now
        live = self._live[sid]
        changed = previous.active_profile != profile
        self._entries[sid] = SessionProfile(profile, decision_id, now, self.instance_id)
        if changed:
            live.changed_at, live.changed_at_count = now, live.command_count
            live.previous_profile = previous.active_profile
        overlay = {"PROFILE_D": "D", "PROFILE_E": "E"}.get(profile)
        if overlay and overlay not in live.state.overlays_applied:
            live.state.overlay_pending.add(overlay)
        self._last_event[sid] = now
        self.applied_total += 1
        return ApplyResult(True, "profile_applied", previous.active_profile, previous.source, profile, changed)

    def sweep(self, now: Optional[float] = None) -> List[str]:
        """Purge entries whose transport is gone, plus 24 h orphans without any reference or event."""
        now = self._clock() if now is None else now
        purged = []
        for sid in list(self._entries):
            ref = self._refs.get(sid)
            if ref is not None:
                transport = ref()
                if transport is None or getattr(transport, "transport", object()) is None:
                    purged.append(sid)
                continue
            last = self._last_event.get(sid)
            if last is None or (now - last) > self._orphan_bound:
                purged.append(sid)
        for sid in purged:
            self.session_closed(sid)
        self.purged_total += len(purged)
        return purged

    def stats(self) -> dict:
        return {"instance_id": self.instance_id, "live_sessions": len(self._live), "entries": len(self._entries),
                "applied_total": self.applied_total, "purged_total": self.purged_total, "cap": self._cap}


def find_transport_by_id(readers_source: Callable[[], object], sid: str):
    """The SSH transport whose ``transportId`` is ``sid`` among the reactor's open connections, or None (R-04, D-189).

    Pure lookup over ``reactor.getReaders``; any error, or a connection already closed, gives None."""
    if not valid_session_id(sid):
        return None
    try:
        readers = list(readers_source())
    except Exception:  # noqa: BLE001 - a reactor without IReactorFDSet: no fallback lookup
        return None
    for reader in readers:
        try:
            proto = getattr(reader, "protocol", None)
            for candidate in (proto, getattr(proto, "wrappedProtocol", None)):
                if candidate is not None and getattr(candidate, "transportId", None) == sid:
                    if getattr(candidate, "transport", None) is None:
                        return None
                    return candidate
        except Exception:  # noqa: BLE001 - an unreadable connection object is skipped
            continue
    return None


# ---- requests, token, limiter ----------------------------------------------------------------------

def valid_session_id(value) -> bool:
    return isinstance(value, str) and SAFE_ID_RE.match(value) is not None


def parse_apply_request(body: bytes) -> dict:
    """Validate the POST body: exactly decision_id, action_id, parameters, profile (+ optional previous).

    Whether the profile can be applied (module health) is decided by ``Registry.apply``."""
    if not isinstance(body, (bytes, bytearray)) or len(body) > MAX_BODY_BYTES:
        raise RequestError(CODE_INVALID_REQUEST, "body too large")
    try:
        payload = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise RequestError(CODE_INVALID_REQUEST, "body is not JSON") from None
    if not isinstance(payload, dict):
        raise RequestError(CODE_INVALID_REQUEST, "body must be an object")
    required = {"decision_id", "action_id", "parameters", "profile"}
    if not required <= set(payload) or set(payload) - (required | {"previous"}):
        raise RequestError(CODE_INVALID_REQUEST, "unexpected or missing fields")
    did = payload["decision_id"]
    if not isinstance(did, str) or not UUID_RE.match(did):
        raise RequestError(CODE_INVALID_REQUEST, "decision_id must be a canonical UUID")
    action = payload["action_id"]
    if not isinstance(action, int) or isinstance(action, bool) or action not in ACTION_TO_PROFILE:
        raise RequestError(CODE_INVALID_REQUEST, "action_id must be an integer in 1..8")
    if payload["parameters"] != {}:
        raise RequestError(CODE_INVALID_REQUEST, "parameters must be an empty object")
    profile = payload["profile"]
    if not isinstance(profile, str) or profile not in PROFILES:
        raise RequestError(CODE_INVALID_REQUEST, "profile must be a registry profile")
    if ACTION_TO_PROFILE[action] != profile:
        raise RequestError(CODE_INVALID_REQUEST, "profile does not match action_id")
    previous = payload.get("previous")
    if previous is not None and previous not in PROFILES:
        raise RequestError(CODE_INVALID_REQUEST, "previous must be a registry profile or null")
    return {"decision_id": did, "action_id": action, "profile": profile, "previous": previous}


def check_token_config(token) -> str:
    if not isinstance(token, str) or len(token) < MIN_TOKEN_LEN or not token.isprintable() or " " in token:
        raise ExtensionError(f"control token must be a printable string of at least {MIN_TOKEN_LEN} characters")
    return token


def token_ok(presented, expected: str) -> bool:
    """Constant-time comparison of an ``Authorization`` header value against ``Bearer <expected>``."""
    if isinstance(presented, bytes):
        try:
            presented = presented.decode("ascii")
        except UnicodeDecodeError:
            return False
    if not isinstance(presented, str):
        return False
    want = "Bearer " + expected
    return hmac.compare_digest(presented.encode("utf-8"), want.encode("utf-8"))


class UnauthLimiter:
    """Global limiter for unauthenticated failures (D-134): never consulted for authenticated requests."""

    def __init__(self, *, clock: Callable[[], float], window_s: float = 10.0, max_failures: int = 10,
                 hold_s: float = 60.0):
        self._clock = clock
        self._window = float(window_s)
        self._max = int(max_failures)
        self._hold = float(hold_s)
        self._failures: List[float] = []
        self._held_until: Optional[float] = None
        self.failures_total = 0

    def record_failure(self, now: Optional[float] = None) -> None:
        now = self._clock() if now is None else now
        self.failures_total += 1
        self._failures = [t for t in self._failures if now - t <= self._window] + [now]
        if len(self._failures) >= self._max:
            self._held_until = now + self._hold

    def throttled(self, now: Optional[float] = None) -> bool:
        now = self._clock() if now is None else now
        if self._held_until is not None and now < self._held_until:
            return True
        self._held_until = None
        return False

    def to_dict(self) -> dict:
        return {"failures_total": self.failures_total, "throttled": self.throttled()}


def encode_json(obj) -> bytes:
    return (json.dumps(obj, sort_keys=True, ensure_ascii=True, allow_nan=False, separators=(",", ":")) + "\n").encode("ascii")
