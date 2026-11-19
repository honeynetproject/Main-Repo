"""Pure logic of the CDP Cowrie control extension ``cdp-cowrie-ext-v2`` (D-129, D-130, D-134, D-171).

This module has no Twisted and no Cowrie import, so the repository tests run it in the plain
venvs, and the image copies it next to the plugin as ``cowrie.output.cdpcontrol_core``. It holds:

- the pinned facts a running Cowrie must match before the hook is installed (the SHA-256 of
  ``HoneyPotBaseProtocol.getCommand`` at tag v3.1.5 and the 15-name egress deny set);
- the per-session profile registry (liveness-based expiry, no TTL; D-130, design v3 section 2.4);
- profile resolution for ``SAFE_BASELINE`` and ``PROFILE_G``, with the fail-closed rule that a
  resolution error can never let a suppressed egress command run;
- request validation, token comparison and the global unauthenticated-failure limiter (D-134);
- the static ``/health`` metadata, including the running Cowrie's version string.

Python 3.9+ (the image runs Python 3.13). Standard library only.
"""
from __future__ import annotations

import ast
import hashlib
import hmac
import importlib
import json
import os
import re
from dataclasses import dataclass, replace
from pathlib import Path
from types import MappingProxyType
from typing import Callable, Dict, FrozenSet, List, Mapping, Optional, Tuple

EXTENSION_VERSION = "cdp-cowrie-ext-v2"        # v2 (D-171): SAFE_BASELINE also denies by resolved command class
TEMPLATE_SET_VERSION = "cdp-g-templates-v1"
BASE_IMAGE_DIGEST = "sha256:797d45ca8823d313bec0994232b982f3b99412d4e68e234608d6c1f78d32e3fe"   # D-060/D-129
COWRIE_VERSION_PINNED = "3.1.5"
# SHA-256 of the source of HoneyPotBaseProtocol.getCommand at tag v3.1.5, computed by
# function_source_sha256() (AST segment of the function, decorators included). D-129.
PINNED_GETCOMMAND_SHA256 = "65b935bac63e94e05be01894d5fbef89c43d77de0992f7c47499e0ad3fd1c1d1"

# The registry profiles and the action -> profile mapping of ai_core/rl/actions.py (D-103). Restated
# here because the image cannot import ai_core; tests/unit/test_cowrie_extension_core.py asserts equality.
PROFILES: Tuple[str, ...] = ("SAFE_BASELINE", "PROFILE_A", "PROFILE_B", "PROFILE_C", "PROFILE_D", "PROFILE_E",
                             "PROFILE_F", "PROFILE_G")
ACTION_TO_PROFILE: Mapping[int, str] = MappingProxyType({i + 1: p for i, p in enumerate(PROFILES)})
SUPPORTED_PROFILES: FrozenSet[str] = frozenset({"SAFE_BASELINE", "PROFILE_A", "PROFILE_G"})       # D-130
STOCK_PROFILE = "PROFILE_A"

# The five Cowrie 3.1.5 command modules that open real network connections (design v3 section 6.2).
EGRESS_MODULES: FrozenSet[str] = frozenset({"cowrie.commands.wget", "cowrie.commands.curl", "cowrie.commands.tftp",
                                            "cowrie.commands.ftpget", "cowrie.commands.nc"})
PINNED_SAFE_BASELINE_DENY: FrozenSet[str] = frozenset({
    "wget", "/usr/bin/wget", "dget", "/usr/bin/dget", "curl", "/usr/bin/curl", "tftp", "/usr/bin/tftp",
    "ftpget", "/usr/bin/ftpget", "nc", "/bin/nc", "/usr/bin/nc", "netcat", "/bin/netcat"})

# Profile G: template name -> the command names it answers (bare name and registered full path).
PROFILE_G_TEMPLATES: Mapping[str, Tuple[str, ...]] = MappingProxyType({
    "uptime": ("uptime", "/usr/bin/uptime"), "w": ("w", "/usr/bin/w"), "last": ("last", "/usr/bin/last"),
    "dmesg": ("dmesg", "/bin/dmesg"), "lscpu": ("lscpu", "/usr/bin/lscpu"), "nproc": ("nproc", "/usr/bin/nproc")})
MAX_TEMPLATE_BYTES = 65536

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


class _Deny:
    """Sentinel: resolve to Cowrie's own "command not found"."""
    __slots__ = ()

    def __repr__(self) -> str:
        return "DENY"


DENY = _Deny()


class ExtensionError(Exception):
    pass


class TemplateError(ExtensionError):
    pass


class RequestError(ExtensionError):
    def __init__(self, code: str, detail: str):
        super().__init__(detail)
        self.code = code
        self.detail = detail


# ---- pinned facts ---------------------------------------------------------------------------------

def function_source_sha256(path, class_name: str, func_name: str) -> Optional[str]:
    """SHA-256 of a method's source segment (AST lines, decorators included). None if absent."""
    src = Path(path).read_text(encoding="utf-8")
    lines = src.splitlines(keepends=True)
    for node in ast.walk(ast.parse(src)):
        if isinstance(node, ast.ClassDef) and node.name == class_name:
            for fn in node.body:
                if isinstance(fn, ast.FunctionDef) and fn.name == func_name:
                    start = (fn.decorator_list[0].lineno if fn.decorator_list else fn.lineno) - 1
                    segment = "".join(lines[start:fn.end_lineno])
                    return hashlib.sha256(segment.encode("utf-8")).hexdigest()
    return None


def compute_deny_set(command_table: Mapping[str, object]) -> FrozenSet[str]:
    """Every registered name whose command class comes from an egress module."""
    out = set()
    for name, cls in command_table.items():
        if getattr(cls, "__module__", None) in EGRESS_MODULES:
            out.add(name)
    return frozenset(out)


def is_egress_command(resolved) -> bool:
    """True when a resolved Cowrie command class comes from one of the egress modules (F-15)."""
    try:
        return getattr(resolved, "__module__", None) in EGRESS_MODULES
    except Exception:  # noqa: BLE001 - an unreadable object is treated as egress (fail closed)
        return True


def deny_set_matches(command_table: Mapping[str, object]) -> Tuple[bool, FrozenSet[str]]:
    computed = compute_deny_set(command_table)
    return computed == PINNED_SAFE_BASELINE_DENY, computed


# ---- health metadata ------------------------------------------------------------------------------

# A plausible version string: PEP 440 characters, short, matched in full (no trailing newline).
VERSION_RE = re.compile(r"[0-9A-Za-z][0-9A-Za-z.+!_-]{0,63}")
HEALTH_INFO_KEYS = ("extension_version", "template_set", "extension_commit", "base_image_digest", "cowrie_version",
                    "started_at", "pinned_getcommand_sha256")


def _version_text(value) -> Optional[str]:
    return value if isinstance(value, str) and VERSION_RE.fullmatch(value) else None


def cowrie_version(import_module: Callable[[str], object] = importlib.import_module) -> Optional[str]:
    """The running Cowrie's version string, or None when no plausible string can be read.

    Cowrie 3.1.5 generates ``src/cowrie/_version.py`` at build time (setuptools-scm ``version_file``),
    which sets ``__version__ = version = '3.1.5'``. Its package ``__init__`` then binds
    ``cowrie.__version__`` to that *module*, not to the string (``import cowrie._version as
    cowrie_version; __version__ = cowrie_version``). So the string is read from
    ``cowrie._version.__version__``. The package attribute is used only if it is itself a version
    string, as it would be in a Cowrie that binds the string. A module, tuple, number, empty or
    implausible string, or an import error gives None: nothing but a short string or None can reach
    ``/health``. The plugin lives inside the ``cowrie`` package, so the package is already imported
    when this runs.
    """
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
    """The static part of the ``/health`` response, built once by the plugin's ``start()``.

    Every value is a string or None (``HEALTH_INFO_KEYS``)."""
    env = os.environ if environ is None else environ
    return {"extension_version": EXTENSION_VERSION, "template_set": TEMPLATE_SET_VERSION,
            "extension_commit": env.get("CDP_EXTENSION_COMMIT"),
            "base_image_digest": env.get("CDP_BASE_IMAGE_DIGEST", BASE_IMAGE_DIGEST),
            "cowrie_version": cowrie_version(import_module), "started_at": started_at,
            "pinned_getcommand_sha256": PINNED_GETCOMMAND_SHA256}


# ---- templates ------------------------------------------------------------------------------------

def _check_template(name: str, data: bytes) -> bytes:
    if not data or len(data) > MAX_TEMPLATE_BYTES:
        raise TemplateError(f"template {name}: empty or larger than {MAX_TEMPLATE_BYTES} bytes")
    if not data.endswith(b"\n"):
        raise TemplateError(f"template {name}: must end with a newline")
    try:
        text = data.decode("ascii")
    except UnicodeDecodeError:
        raise TemplateError(f"template {name}: must be ASCII") from None
    if any((ord(c) < 32 and c not in "\n\t") or ord(c) == 127 for c in text):
        raise TemplateError(f"template {name}: control characters are not allowed")
    return data


def load_templates(directory) -> Mapping[str, bytes]:
    """Exactly the six Profile G templates, validated. Raises TemplateError otherwise."""
    directory = Path(directory)
    out: Dict[str, bytes] = {}
    for name in PROFILE_G_TEMPLATES:
        path = directory / f"{name}.txt"
        if not path.is_file():
            raise TemplateError(f"missing template {path.name}")
        out[name] = _check_template(name, path.read_bytes())
    extra = sorted(p.name for p in directory.glob("*.txt") if p.stem not in PROFILE_G_TEMPLATES)
    if extra:
        raise TemplateError(f"unexpected template files: {extra}")
    return MappingProxyType(out)


def template_hashes(templates: Mapping[str, bytes]) -> Dict[str, str]:
    return {name: hashlib.sha256(templates[name]).hexdigest() for name in sorted(templates)}


_G_LOOKUP: Mapping[str, str] = MappingProxyType({alias: name for name, aliases in PROFILE_G_TEMPLATES.items()
                                                 for alias in aliases})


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


class Registry:
    """Per-session profiles keyed by Cowrie's ``transportId``. Single-threaded (reactor thread)."""

    def __init__(self, *, instance_id: str, clock: Callable[[], float], cap: int = REGISTRY_CAP,
                 orphan_bound_s: float = ORPHAN_BOUND_S):
        if not isinstance(instance_id, str) or not instance_id:
            raise ExtensionError("instance_id must be a non-empty string")
        self.instance_id = instance_id
        self._clock = clock
        self._cap = int(cap)
        self._orphan_bound = float(orphan_bound_s)
        self._live: Dict[str, float] = {}                     # sid -> connected_at
        self._entries: Dict[str, SessionProfile] = {}
        self._refs: Dict[str, Callable[[], object]] = {}      # sid -> weak reference callable
        self._last_event: Dict[str, float] = {}
        self.applied_total = 0
        self.purged_total = 0

    # -- events --------------------------------------------------------------------------------------
    def session_connected(self, sid: str, now: Optional[float] = None) -> None:
        if valid_session_id(sid):
            now = self._clock() if now is None else now
            self._live[sid] = now
            self._last_event[sid] = now

    def session_closed(self, sid: str) -> None:
        self._live.pop(sid, None)
        self._entries.pop(sid, None)
        self._refs.pop(sid, None)
        self._last_event.pop(sid, None)

    def event(self, sid: str, now: Optional[float] = None) -> None:
        if sid in self._live or sid in self._entries:
            self._last_event[sid] = self._clock() if now is None else now

    def touch(self, sid: Optional[str], ref: Optional[Callable[[], object]]) -> None:
        """Remember a weak reference to the session's transport the first time it runs a command."""
        if sid and ref is not None and sid not in self._refs and (sid in self._live or sid in self._entries):
            self._refs[sid] = ref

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

    def resolve(self, sid: Optional[str], cmd: str, deny: FrozenSet[str], templates: Mapping[str, bytes]):
        """None (stock), DENY, or the template bytes for this session and command name."""
        profile = self.profile_of(sid)
        if profile == "SAFE_BASELINE":
            return DENY if cmd in deny else None
        if profile == "PROFILE_G":
            name = _G_LOOKUP.get(cmd)
            return templates[name] if name is not None and name in templates else None
        return None

    # -- mutation ------------------------------------------------------------------------------------
    def apply(self, sid: str, profile: str, decision_id: Optional[str], now: Optional[float] = None) -> ApplyResult:
        if profile not in SUPPORTED_PROFILES:
            return ApplyResult(False, CODE_UNSUPPORTED_PROFILE, None, None, None)
        if sid not in self._live:
            return ApplyResult(False, CODE_SESSION_NOT_FOUND, None, None, None)
        previous = self.get(sid)
        if sid not in self._entries and len(self._entries) >= self._cap:
            return ApplyResult(False, CODE_REGISTRY_FULL, previous.active_profile, previous.source, None)
        now = self._clock() if now is None else now
        self._entries[sid] = SessionProfile(profile, decision_id, now, self.instance_id)
        self._last_event[sid] = now
        self.applied_total += 1
        return ApplyResult(True, "profile_applied", previous.active_profile, previous.source, profile)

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
    """The SSH transport whose ``transportId`` is ``sid`` among the reactor's open connections, or None.

    Re-audit R-04 (D-189): ``Registry.transport_of`` knows a session only after it ran a shell command, so sessions
    that never open a shell (``ssh -N -L`` port forwarding, connection floods) could not be closed. ``readers_source``
    is ``reactor.getReaders`` (Twisted ``IReactorFDSet``): each TCP connection's ``protocol`` is Cowrie's SSH
    transport (or a protocol wrapper around it), the same object ``getProtoTransport()`` returns in the hook. Any
    error, or a connection already closed, gives None. Pure lookup: nothing is changed here."""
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


def safe_resolve(registry: Registry, sid: Optional[str], cmd: str, deny: FrozenSet[str],
                 templates: Mapping[str, bytes]) -> Tuple[object, Optional[str]]:
    """Resolution that can never let a suppressed egress command run on a failure (owner item 2).

    Returns ``(decision, error)``. On any exception the decision is DENY for a name in the pinned
    deny set and None (stock) otherwise, and ``error`` names the exception for logging."""
    try:
        return registry.resolve(sid, cmd, deny, templates), None
    except Exception as e:  # noqa: BLE001 - fail closed, never raise into Cowrie
        return (DENY if cmd in PINNED_SAFE_BASELINE_DENY else None), f"{type(e).__name__}"


# ---- requests, token, limiter ----------------------------------------------------------------------

def valid_session_id(value) -> bool:
    return isinstance(value, str) and SAFE_ID_RE.match(value) is not None


def parse_apply_request(body: bytes) -> dict:
    """Validate the POST body: exactly decision_id, action_id, parameters, profile (+ optional previous)."""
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
    if profile not in SUPPORTED_PROFILES:
        raise RequestError(CODE_UNSUPPORTED_PROFILE, f"{profile} has no verified binding")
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
