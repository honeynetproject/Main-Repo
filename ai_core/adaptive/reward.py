"""Phase 12 v2: the outcome-based reward ``cdp-adaptive-reward-v2`` (D-223; RL_ADAPTIVE_AGENT §5; D-265 to D-267;
D-319). Standard library only.

``compute_window_reward(events, outcome, state, config)`` is a pure function of one decision window: the stored
``events`` rows of one session inside the window (the tracker delimits and orders them, D-253), the controller
outcome of the decision, and the session's ``SessionRewardState``. It returns a ``RewardBreakdown`` (total, every
component, reason codes, version, configuration SHA-256) and the next state. No database access.

Components (``RewardConfig``; values frozen by the Phase 13C T0 calibration, OI-R2, D-319):
  + novelty     ``cdp-cmdtype-v1`` command types new to the session
  + engagement  new (event type, target) among decoy_access, lure_followed, exec_simulated. v2 (D-319, owner):
                download_simulated no longer counts; it is the honeypot's immediate answer to the attacker's own
                command, so a bot that never reacts earned it (T0: criterion C3)
  + ioc         new URLs and hosts named as the target of an egress command in its text, whatever mode answered it,
                and SHA-256s of uploaded files; the deception address space (D-237) is never an IoC, so lure contacts
                count under engagement only
  + dwell       the event-time increase over the window, capped per window and per session
  - switch cost, - action failure, - inconsistency
An item first seen in a window whose cap is used up is still marked seen: it never earns later. ``bounds(config)``
gives the bounds by construction. Only the switch and failure terms read the decision's outcome; nothing reads the
active deception (a static scan in the tests checks it). Reason codes carry counts, never attacker text.
"""
from __future__ import annotations

import hashlib
import ipaddress
import json
import math
import posixpath
import re
import shlex
from dataclasses import asdict, dataclass, fields, replace
from typing import FrozenSet, Iterable, Mapping, Optional, Sequence, Tuple

from ai_core.sessions.fullsession import build_full_session

from .agent import REWARD_VERSION, canonical_json

CONFIG_VERSION = "cdp-adaptive-reward-config-v1"
COMMAND_TYPE_VERSION = "cdp-cmdtype-v1"
COMPONENTS = ("novelty", "engagement", "ioc", "dwell", "switch_cost", "action_failure", "inconsistency")

EV_COMMAND = "cowrie.command.input"
EV_UPLOAD = "cowrie.session.file_upload"
EV_INCONSISTENCY = "cdp.deception.inconsistency"
ENGAGEMENT_TARGET = {"cdp.deception.decoy_access": "decoy_id", "cdp.deception.lure_followed": "lure_id",
                     "cdp.deception.exec_simulated": "path"}           # v2 (D-319): download_simulated removed

# The extension's egress tools with the short and long options that take a value, copied from its target parsers
# (cowrie/extension/cdpdeception_core.py, *_VALUE_SHORT and *_VALUE_LONG): the first positional is the target.
NET_TOOLS = {
    "wget": ("OoPaeitTwUYQlADIRXbB", frozenset({
        "output-document", "output-file", "directory-prefix", "user-agent", "header", "tries", "timeout", "post-data",
        "body-data", "method", "user", "password", "input-file", "referer", "append-output"})),
    "curl": ("oXHduAexmTFbcwKrYyzCEQ", frozenset({
        "output", "request", "header", "data", "data-binary", "data-raw", "user", "user-agent", "referer", "proxy",
        "max-time", "connect-timeout", "retry", "url", "upload-file", "form", "cookie", "cookie-jar", "write-out",
        "config", "range", "cert", "cacert"})),
    "nc": ("pswiIxXeqOTmMV", frozenset()),
    "tftp": ("lrbm", frozenset()),
    "ftpget": ("upP", frozenset()),
}
URL_TOOLS = frozenset({"wget", "curl"})
# shortcut: a wrapper's own option values (sudo -u root) are not skipped; add per-wrapper options if bots use them.
WRAPPERS = frozenset({"sudo", "busybox", "nohup"})
DECEPTION_NETS = tuple(ipaddress.ip_network(n) for n in ("192.0.2.0/24", "198.51.100.0/24", "203.0.113.0/24"))
DEFAULT_PORTS = {"http": 80, "https": 443, "ftp": 21, "tftp": 69}
HOST_MAX, URL_MAX = 253, 512
_LABEL = re.compile(r"[a-z0-9_]([a-z0-9_-]{0,61}[a-z0-9_])?")
_SHA256 = re.compile(r"[0-9a-f]{64}")
_OPERATOR_CHARS = frozenset(";&|()<>")


class RewardError(ValueError):
    pass


def _is_int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


@dataclass(frozen=True)
class RewardConfig:
    """``cdp-adaptive-reward-config-v1``: the values of RL_ADAPTIVE_AGENT §5 as frozen by D-319 (novelty 0.8; the
    rest unchanged from the provisional contract values). Penalties are magnitudes."""
    novelty_weight: float = 0.8               # D-319: 1.0 -> 0.8 (T0, pooled criterion C1)
    novelty_cap_window: int = 3
    novelty_cap_session: int = 15
    engagement_weight: float = 2.0
    engagement_cap_window: int = 2
    engagement_cap_session: int = 8
    ioc_weight: float = 1.0
    ioc_cap_window: int = 2
    ioc_cap_session: int = 8
    dwell_weight: float = 0.5
    dwell_window_s: float = 120.0
    dwell_cap_session_s: float = 1200.0       # D-266: Cowrie's 1200 s session limit (D-135) made an explicit cap
    switch_cost: float = 0.25
    action_failure: float = 1.0
    inconsistency_weight: float = 1.0
    inconsistency_cap_window: int = 2

    def __post_init__(self):
        for f in fields(self):
            v = getattr(self, f.name)
            if not (_is_int(v) if f.type == "int" else isinstance(v, (int, float)) and not isinstance(v, bool)) \
                    or not 0 <= v < math.inf:
                raise RewardError(f"{f.name} must be a finite non-negative {f.type}")
        if self.dwell_window_s < 1:
            raise RewardError("dwell_window_s must be at least 1 second")

    def to_dict(self) -> dict:
        return {"version": CONFIG_VERSION, **asdict(self)}

    def config_sha256(self) -> str:
        return hashlib.sha256(canonical_json(self.to_dict())).hexdigest()

    def dwell_us(self) -> Tuple[int, int]:
        """(window, session cap) in whole microseconds: event time is in microseconds."""
        return round(self.dwell_window_s * 1_000_000), round(self.dwell_cap_session_s * 1_000_000)


DEFAULT_CONFIG = RewardConfig()


def bounds(config: RewardConfig = DEFAULT_CONFIG) -> dict:
    """Bounds by construction. Per window, each positive term is a weight times a count capped per window (dwell: a
    fraction of at most 1); the negative terms are switch cost OR action failure (they exclude each other) plus the
    capped inconsistencies. Per session, the positive terms are also capped; the negative ones only per window."""
    c = config
    window_us, cap_us = c.dwell_us()
    return {"window_min": -(max(c.switch_cost, c.action_failure) + c.inconsistency_weight * c.inconsistency_cap_window),
            "window_max": (c.novelty_weight * c.novelty_cap_window + c.engagement_weight * c.engagement_cap_window
                           + c.ioc_weight * c.ioc_cap_window + c.dwell_weight),
            "session_max": (c.novelty_weight * c.novelty_cap_session + c.engagement_weight * c.engagement_cap_session
                            + c.ioc_weight * c.ioc_cap_session + c.dwell_weight * cap_us / window_us)}


# ---- cdp-cmdtype-v1: a copy of the v1 reward module's functions (a test proves identical behaviour) ---------------

def command_type(segment: str) -> Optional[str]:
    """``cdp-cmdtype-v1`` of one ``;``-segment: the part of its first ``section0-v1`` token after the last ``/``."""
    if not isinstance(segment, str):
        raise RewardError("a command segment must be a string")
    text = build_full_session([segment])
    if not text:
        return None
    kind = text.split(" ", 1)[0].rsplit("/", 1)[-1]
    return kind or None


def command_types(command: str) -> Tuple[str, ...]:
    """Types of one command input, in order: split on ``;`` (pipelines and ``&&`` lists are not split)."""
    if not isinstance(command, str):
        raise RewardError("a command must be a string")
    out = []
    for segment in command.split(";"):
        if segment.strip():
            kind = command_type(segment)
            if kind:
                out.append(kind)
    return tuple(out)


# ---- indicators -------------------------------------------------------------------------------------------------

def _printable(text: str) -> str:
    return "".join(ch if 32 <= ord(ch) < 127 else "?" for ch in text)


def normalize_host(text) -> Optional[str]:
    """A lower-cased IP literal or hostname (at most 253 characters), else None. A number that is no valid IP (a
    port, a count) is no host."""
    if not isinstance(text, str):
        return None
    h = text.strip().lower()
    if h.startswith("[") and h.endswith("]"):
        h = h[1:-1]
    try:
        return str(ipaddress.ip_address(h))
    except ValueError:
        pass
    h = h[:-1] if h.endswith(".") else h
    if not h or len(h) > HOST_MAX or re.fullmatch(r"[0-9.]+", h) or not all(map(_LABEL.fullmatch, h.split("."))):
        return None
    return h


def in_deception_space(host: str) -> bool:
    """Lure and simulated-answer addresses and the reserved ``.internal`` names (D-237): never an attacker IoC."""
    if host == "internal" or host.endswith(".internal"):
        return True
    try:
        return any(ipaddress.ip_address(host) in net for net in DECEPTION_NETS)
    except ValueError:
        return False


def _url_iocs(text: str) -> Tuple[str, ...]:
    """``url:`` and ``host:`` of a URL target (no scheme: http, as wget and curl assume). Userinfo (it may hold a
    password), the fragment and a default port are dropped; scheme and host are lower-cased."""
    s = text.strip()
    m = re.match(r"([A-Za-z][A-Za-z0-9+.-]{0,15})://", s)
    scheme, rest = (m.group(1).lower(), s[m.end():]) if m else ("http", s)
    authority, _, path = rest.partition("/")
    hp = re.fullmatch(r"(\[[^\]]*\]|[^:]*)(?::(\d{1,5}))?", authority.rsplit("@", 1)[-1])
    host = normalize_host(hp.group(1)) if hp else None
    if host is None or in_deception_space(host):
        return ()
    port = "" if hp.group(2) is None or int(hp.group(2)) == DEFAULT_PORTS.get(scheme) else f":{int(hp.group(2))}"
    shown = f"[{host}]" if ":" in host else host
    return (f"url:{_printable(f'{scheme}://{shown}{port}/' + path.split('#', 1)[0])[:URL_MAX]}", f"host:{host}")


def _simple_commands(command: str):
    """The words of each simple command: ``;``, ``|``, ``&`` and parentheses separate commands; a redirection drops
    its target word. Unbalanced quotes fall back to whitespace words."""
    lex = shlex.shlex(command, posix=True, punctuation_chars=True)
    lex.whitespace_split, lex.commenters = True, ""
    try:
        words = list(lex)
    except ValueError:
        words = command.split()
    cmd, skip = [], False
    for w in words:
        if w and set(w) <= _OPERATOR_CHARS:
            if "<" in w or ">" in w:
                skip = True
            else:
                yield cmd
                cmd = []
        elif skip:
            skip = False
        else:
            cmd.append(w)
    yield cmd


def _target_args(args: Sequence[str], short: str, long: FrozenSet[str]) -> Tuple[Optional[str], list]:
    """The extension's option split: curl's ``--url`` value and the positionals."""
    url, pos, i = None, [], 0
    while i < len(args):
        a = args[i]
        if a == "--":
            pos += args[i + 1:]
            break
        if a.startswith("--") and len(a) > 2:
            name, eq, val = a[2:].partition("=")
            if not eq and name in long and i + 1 < len(args):
                i += 1
                val = args[i]
            if name == "url":
                url = val
        elif a.startswith("-") and len(a) > 1:
            for j, ch in enumerate(a[1:], 2):
                if ch in short:
                    if j == len(a) and i + 1 < len(args):
                        i += 1          # the value is the next word; otherwise the rest of the cluster is
                    break
        else:
            pos.append(a)
        i += 1
    return url, pos


def network_iocs(command: str) -> Tuple[str, ...]:
    """The indicators named as targets by the egress commands of one command input, in order (D-265)."""
    out = []
    for words in _simple_commands(command):
        while words and posixpath.basename(words[0]) in WRAPPERS:
            words = words[1:]
            while words and words[0].startswith("-"):
                words = words[1:]
        tool = posixpath.basename(words[0]) if words else None
        if tool not in NET_TOOLS:
            continue
        url, pos = _target_args(words[1:], *NET_TOOLS[tool])
        target = url or (pos[0] if pos else None)
        if not target:
            continue
        if tool in URL_TOOLS:
            out += _url_iocs(target)
        else:
            host = normalize_host(target)
            if host is not None and not in_deception_space(host):
                out.append(f"host:{host}")
    return tuple(out)


def _raw(e: Mapping) -> Mapping:
    raw = e.get("raw_event")
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return {}
    return raw if isinstance(raw, Mapping) else {}


def _observe(events: Iterable[Mapping]):
    """What rows show: command types, engagement keys, IoCs (sets), the inconsistency count and the event times."""
    types, engagement, iocs, times, inconsistent = set(), set(), set(), [], 0
    for e in events:
        if not isinstance(e, Mapping):
            raise RewardError("every event must be a mapping (a Phase 7 events row)")
        kind, ts = e.get("source_event_type"), e.get("timestamp_us")
        if _is_int(ts):
            times.append(ts)
        if kind == EV_COMMAND:
            cmd = e.get("command")
            if e.get("is_command_input") and isinstance(cmd, str) and cmd.strip():
                types.update(command_types(cmd))
                iocs.update(network_iocs(cmd))
        elif kind in ENGAGEMENT_TARGET:
            target = _raw(e).get(ENGAGEMENT_TARGET[kind])
            engagement.add(kind.rsplit(".", 1)[1] + ":" + ("" if target is None else _printable(str(target))[:URL_MAX]))
        elif kind == EV_UPLOAD:
            h = _raw(e).get("shasum")
            if isinstance(h, str) and _SHA256.fullmatch(h.lower()):
                iocs.add("sha256:" + h.lower())
        elif kind == EV_INCONSISTENCY:
            inconsistent += 1
    return types, engagement, iocs, inconsistent, times


# ---- interface (called by the Phase 11 v2 tracker) ----------------------------------------------------------------

@dataclass(frozen=True)
class WindowOutcome:
    profile_changed: bool     # the decision applied a profile change
    action_failed: bool       # the request was rejected, failed or expired

    def __post_init__(self):
        if not (isinstance(self.profile_changed, bool) and isinstance(self.action_failed, bool)):
            raise RewardError("profile_changed and action_failed must be bools")
        if self.profile_changed and self.action_failed:
            raise RewardError("a failed request changes no profile")


def _action_terms(outcome: WindowOutcome, config: RewardConfig) -> Tuple[dict, list]:
    """The only terms that see the decision's outcome (D-223): an applied profile change costs, a failed request is
    penalized."""
    return ({"switch_cost": 0.0 - config.switch_cost if outcome.profile_changed else 0.0,
             "action_failure": 0.0 - config.action_failure if outcome.action_failed else 0.0},
            [f"R-SWITCH_COST={int(outcome.profile_changed)}", f"R-ACTION_FAILURE={int(outcome.action_failed)}"])


@dataclass(frozen=True)
class SessionRewardState:
    """Per session: credits used against the session caps, what has been seen (normalized forms only) and the event
    time up to which dwell has been credited."""
    novelty_used: int = 0
    engagement_used: int = 0
    ioc_used: int = 0
    dwell_used_us: int = 0
    last_activity_us: Optional[int] = None
    # shortcut: the seen sets grow with the distinct items of a session (bounded by Cowrie's 20-minute limit);
    # stop adding once a session cap is used up if persisted states ever get large.
    command_types: FrozenSet[str] = frozenset()
    engagement_keys: FrozenSet[str] = frozenset()
    iocs: FrozenSet[str] = frozenset()

    def __post_init__(self):
        if not all(_is_int(getattr(self, k)) and getattr(self, k) >= 0
                   for k in ("novelty_used", "engagement_used", "ioc_used", "dwell_used_us")):
            raise RewardError("used counters must be non-negative ints")
        if self.last_activity_us is not None and not _is_int(self.last_activity_us):
            raise RewardError("last_activity_us must be an int or None")
        for k in ("command_types", "engagement_keys", "iocs"):
            v = getattr(self, k)
            if not isinstance(v, frozenset) or not all(isinstance(x, str) for x in v):
                raise RewardError(f"{k} must be a frozenset of strings")

    @classmethod
    def new(cls, session_start_us: Optional[int] = None, history: Sequence[Mapping] = ()) -> "SessionRewardState":
        """The state before the session's first window. ``history`` holds the session's rows before that window
        (D-267): they are marked seen and move the dwell baseline, but earn nothing and use no cap."""
        if session_start_us is not None and not _is_int(session_start_us):
            raise RewardError("session_start_us must be an int or None")
        types, engagement, iocs, _, times = _observe(history)
        last = max([t for t in (session_start_us, *times) if t is not None], default=None)
        return cls(last_activity_us=last, command_types=frozenset(types), engagement_keys=frozenset(engagement),
                   iocs=frozenset(iocs))

    def to_dict(self) -> dict:
        d = asdict(self)
        return {k: sorted(v) if isinstance(v, frozenset) else v for k, v in d.items()}

    @classmethod
    def from_dict(cls, d: Mapping) -> "SessionRewardState":
        sets = ("command_types", "engagement_keys", "iocs")
        if not isinstance(d, Mapping) or set(d) != {f.name for f in fields(cls)} \
                or not all(isinstance(d[k], list) for k in sets):
            raise RewardError("a reward state needs exactly the SessionRewardState fields")
        return cls(**{k: frozenset(v) if k in sets else v for k, v in d.items()})


@dataclass(frozen=True)
class RewardBreakdown:
    total: float
    components: dict          # name -> float, in COMPONENTS order
    reason_codes: tuple
    version: str
    config_sha256: str


def compute_window_reward(events: Sequence[Mapping], outcome: WindowOutcome, state: SessionRewardState,
                          config: RewardConfig = DEFAULT_CONFIG) -> Tuple[RewardBreakdown, SessionRewardState]:
    if not (isinstance(outcome, WindowOutcome) and isinstance(state, SessionRewardState)
            and isinstance(config, RewardConfig)):
        raise RewardError("outcome, state and config must be this module's WindowOutcome, SessionRewardState and "
                          "RewardConfig")
    c = config
    types, engagement, iocs, inconsistent, times = _observe(events)
    comp, codes = {}, []

    def credit(name: str, new: set, used: int, cap_window: int, cap_session: int, weight: float) -> int:
        left = max(0, cap_session - used)
        n = min(len(new), cap_window, left)
        comp[name] = weight * n
        codes.append(f"R-{name.upper()}={n}")
        if n < len(new):
            codes.append(f"R-{name.upper()}-CAP-{'WINDOW' if cap_window <= left else 'SESSION'}")
        return used + n

    new_types, new_keys, new_iocs = types - state.command_types, engagement - state.engagement_keys, iocs - state.iocs
    novelty_used = credit("novelty", new_types, state.novelty_used, c.novelty_cap_window, c.novelty_cap_session,
                          c.novelty_weight)
    engagement_used = credit("engagement", new_keys, state.engagement_used, c.engagement_cap_window,
                             c.engagement_cap_session, c.engagement_weight)
    ioc_used = credit("ioc", new_iocs, state.ioc_used, c.ioc_cap_window, c.ioc_cap_session, c.ioc_weight)

    window_us, cap_us = c.dwell_us()
    base = state.last_activity_us if state.last_activity_us is not None else min(times, default=None)
    end = max(times, default=None)
    gain = max(0, end - base) if end is not None else 0
    dwell_us = min(gain, window_us, max(0, cap_us - state.dwell_used_us))
    comp["dwell"] = c.dwell_weight * dwell_us / window_us
    codes.append(f"R-DWELL={dwell_us // 1000}ms")
    if dwell_us < gain:
        codes.append(f"R-DWELL-CAP-{'WINDOW' if dwell_us == window_us else 'SESSION'}")

    terms, term_codes = _action_terms(outcome, c)
    comp.update(terms)
    codes += term_codes
    n = min(inconsistent, c.inconsistency_cap_window)
    comp["inconsistency"] = 0.0 - c.inconsistency_weight * n
    codes.append(f"R-INCONSISTENCY={n}")
    if n < inconsistent:
        codes.append("R-INCONSISTENCY-CAP-WINDOW")

    next_state = replace(state, novelty_used=novelty_used, engagement_used=engagement_used, ioc_used=ioc_used,
                         dwell_used_us=state.dwell_used_us + dwell_us,
                         last_activity_us=end if base is None else max(base, end) if end is not None else base,
                         command_types=state.command_types | types, engagement_keys=state.engagement_keys | engagement,
                         iocs=state.iocs | iocs)
    return (RewardBreakdown(math.fsum(comp.values()), comp, tuple(codes), REWARD_VERSION, c.config_sha256()),
            next_state)
