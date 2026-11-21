"""Pure behaviour core of the CDP deception extension ``cdp-cowrie-ext-v3`` (D-217 to D-220, D-233 to D-240).

Standard library only, with no Twisted and no Cowrie import, so three places run exactly this code:
- the repository tests, in the plain venvs;
- the Cowrie image, where the file is copied next to the plugin as ``cowrie.output.cdpdeception_core``;
- the Phase 13C simulator, which imports it so that simulated and real responses cannot drift apart (D-226).

It holds, per behaviour module of ``docs/DECEPTION_ACTIONS.md`` §3:
- the frozen parameters (OI-R3, D-234);
- the decision of which module answers a command under a profile (``decide``);
- the response text of every module (network offline/simulate, package installs, friction, templates);
- the per-session state: delay budget, simulated files, consistency digests, telemetry caps;
- the content loader, which checks every file of ``content/`` against its manifest hash and the address allowlist.

Nothing here opens a network connection, runs a process, touches the host filesystem outside ``load_content`` (which only reads
the vetted content directory) or interprets attacker input: attacker text is only parsed, normalised and capped.
The module source contains no network import, and a repository test enforces that.
"""
from __future__ import annotations

import hashlib
import ipaddress
import json
import random
import re
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import Callable, Dict, FrozenSet, Iterable, List, Mapping, Optional, Sequence, Tuple

CORE_VERSION = "cdp-deception-core-v1"
CATALOGUE_VERSION = "cdp-actions-v2"
EVENTS_VERSION = "cdp-deception-events-v1"
CONTENT_VERSION = "cdp-deception-content-v1"

# ---- catalogue (docs/DECEPTION_ACTIONS.md §2, D-217) --------------------------------------------------------------
SAFE_BASELINE = "SAFE_BASELINE"
PROFILES: Tuple[str, ...] = (SAFE_BASELINE, "PROFILE_A", "PROFILE_B", "PROFILE_C", "PROFILE_D", "PROFILE_E",
                             "PROFILE_F", "PROFILE_G")
STOCK_PROFILE = "PROFILE_A"          # a session without a registry entry behaves as PROFILE_A (§2)
ACTION_TO_PROFILE: Mapping[int, str] = MappingProxyType({i + 1: p for i, p in enumerate(PROFILES)})
ACTION_CODES: Mapping[int, str] = MappingProxyType({
    0: "NO_OP", 1: "RETURN_TO_SAFE_PROFILE", 2: "PROFILE_A_DEFAULT", 3: "PROFILE_B_HIGH_ENGAGEMENT",
    4: "PROFILE_C_DELAYED_RESPONSE", 5: "PROFILE_D_DECOY_RICH", 6: "PROFILE_E_INFORMATIVE_BREADCRUMBS",
    7: "PROFILE_F_CONTROLLED_FRICTION", 8: "PROFILE_G_CONTEXTUAL_RESPONSES"})
PROFILE_FAMILY: Mapping[str, str] = MappingProxyType({
    SAFE_BASELINE: "SAFE", "PROFILE_A": "BASELINE", "PROFILE_B": "ENGAGE", "PROFILE_C": "FRICTION",
    "PROFILE_D": "LURE", "PROFILE_E": "LURE", "PROFILE_F": "FRICTION", "PROFILE_G": "ENGAGE"})

M_NET_DENY, M_NET_OFFLINE, M_NET_SIMULATE = "M-NET-DENY", "M-NET-OFFLINE", "M-NET-SIMULATE"
M_EXEC_SIMULATE, M_PKG_SIMULATE, M_DELAY = "M-EXEC-SIMULATE", "M-PKG-SIMULATE", "M-DELAY"
M_DECOY, M_BREADCRUMB, M_FRICTION, M_TEMPLATES = "M-DECOY", "M-BREADCRUMB", "M-FRICTION", "M-TEMPLATES-CTX"
MODULES: Tuple[str, ...] = (M_NET_DENY, M_NET_OFFLINE, M_NET_SIMULATE, M_EXEC_SIMULATE, M_PKG_SIMULATE, M_DELAY,
                            M_DECOY, M_BREADCRUMB, M_FRICTION, M_TEMPLATES)
PROFILE_MODULES: Mapping[str, Tuple[str, ...]] = MappingProxyType({        # §4 profile composition
    SAFE_BASELINE: (M_NET_DENY,),
    "PROFILE_A": (M_NET_OFFLINE,),
    "PROFILE_B": (M_NET_SIMULATE, M_EXEC_SIMULATE, M_PKG_SIMULATE),
    "PROFILE_C": (M_NET_OFFLINE, M_DELAY),
    "PROFILE_D": (M_NET_OFFLINE, M_DECOY),
    "PROFILE_E": (M_NET_OFFLINE, M_BREADCRUMB),
    "PROFILE_F": (M_NET_OFFLINE, M_FRICTION),
    "PROFILE_G": (M_NET_OFFLINE, M_TEMPLATES)})
NET_MODE: Mapping[str, str] = MappingProxyType({p: ("deny" if p == SAFE_BASELINE else "simulate" if p == "PROFILE_B"
                                                    else "offline") for p in PROFILES})

# ---- telemetry (§5, D-220; pkg_simulated added by D-236) ------------------------------------------------------------
EV_PROFILE_APPLIED = "cdp.deception.profile_applied"
EV_NET_BLOCKED = "cdp.deception.net_blocked"
EV_DOWNLOAD_SIMULATED = "cdp.deception.download_simulated"
EV_EXEC_SIMULATED = "cdp.deception.exec_simulated"
EV_PKG_SIMULATED = "cdp.deception.pkg_simulated"
EV_DELAY_APPLIED = "cdp.deception.delay_applied"
EV_DECOY_ACCESS = "cdp.deception.decoy_access"
EV_LURE_FOLLOWED = "cdp.deception.lure_followed"
EV_FRICTION = "cdp.deception.friction"
EV_TEMPLATE_SERVED = "cdp.deception.template_served"
EV_INCONSISTENCY = "cdp.deception.inconsistency"
EVENT_FIELDS: Mapping[str, Tuple[str, ...]] = MappingProxyType({
    EV_PROFILE_APPLIED: ("previous_profile", "action_id"),
    EV_NET_BLOCKED: ("tool", "mode", "host"),
    EV_DOWNLOAD_SIMULATED: ("tool", "url", "host", "path", "size"),
    EV_EXEC_SIMULATED: ("path", "source_url"),
    EV_PKG_SIMULATED: ("manager", "packages"),
    EV_DELAY_APPLIED: ("delay_ms", "budget_left_ms", "budget_exhausted"),
    EV_DECOY_ACCESS: ("decoy_id", "path", "operation"),
    EV_LURE_FOLLOWED: ("lure_id", "host", "tool"),
    EV_FRICTION: ("operation_class", "tool"),
    EV_TEMPLATE_SERVED: ("template_id",),
    EV_INCONSISTENCY: ("command_class", "previous_profile")})
COMMON_EVENT_FIELDS = ("profile", "decision_id", "extension_version")
EVENT_IDS: Tuple[str, ...] = tuple(EVENT_FIELDS)

# ---- frozen parameters (OI-R3, D-234) -----------------------------------------------------------------------------
DELAY_MIN_MS = 500
DELAY_MAX_MS = 2000
DELAY_CAP_MS = 3000                   # hard per-command bound; the uniform draw never exceeds DELAY_MAX_MS
DELAY_BUDGET_MS = 90000               # per session; equals deploy/policy/permitted_actions.json delay_budget_ms
PLACEHOLDER_MAX_BYTES = 65536
CONSISTENCY_WINDOW = 512
MAX_SIMULATED_FILES = 64
EVENT_CAP_PER_ID = 200
EVENT_CAP_TOTAL = 1000
DEDUPE_KEYS_CAP = 2048
PENDING_EVENTS_CAP = 32
URL_MAX = 512
HOST_MAX = 253
PATH_MAX = 512
PKG_NAME_MAX = 64
PKG_MAX = 8
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9._+-]{0,31}$")
PKG_RE = re.compile(r"^[A-Za-z0-9._+-]{1,64}$")
SAFE_TOKEN_RE = re.compile(r"^[A-Za-z0-9_.:/@+-]{1,64}$")
EGRESS_TOOLS = ("wget", "curl", "tftp", "ftpget", "nc")
EGRESS_MODULES: FrozenSet[str] = frozenset(f"cowrie.commands.{t}" for t in EGRESS_TOOLS)
# Wrapper commands that dispatch to another command through getCommand: the dispatched command is delayed, the
# wrapper is not, so `sudo ls` costs one delay, not two (D-234).
DELAY_EXEMPT_MODULES: FrozenSet[str] = frozenset({"cowrie.commands.sudo", "cowrie.commands.busybox",
                                                 "cowrie.commands.bash"})
STD_BIN_DIRS = ("/bin/", "/usr/bin/", "/sbin/", "/usr/sbin/", "/usr/local/bin/", "/usr/local/sbin/")
FAKE_RESOLVE_NET = ipaddress.ip_network("203.0.113.0/24")    # Profile B's simulated DNS answers (D-237)
# Content may name only these addresses. The honeypot's own and the client's addresses enter templates through
# placeholders filled from stock Cowrie's values (kippoIP, clientIP), never as literals.
ALLOWED_CONTENT_NETS = tuple(ipaddress.ip_network(n) for n in (
    "192.0.2.0/24", "198.51.100.0/24", "203.0.113.0/24",      # documentation ranges: lures and simulated answers
    "127.0.0.0/8", "0.0.0.0/32"))                             # loopback, wildcard
NETMASK_OCTETS = frozenset({0, 128, 192, 224, 240, 248, 252, 254, 255})


class DeceptionError(Exception):
    pass


class ContentError(DeceptionError):
    pass


# ---- small normalisers ------------------------------------------------------------------------------------------------

def printable(text, limit: int) -> str:
    """Attacker-influenced text made safe to echo or log: printable ASCII only, capped (never raises)."""
    s = "".join(ch if 32 <= ord(ch) < 127 else "?" for ch in str(text))
    return s if len(s) <= limit else s[:limit]


def command_name(cmd) -> Optional[str]:
    """The family name of a command word (``ps``, ``/usr/bin/ps`` -> ``ps``), or None.

    A relative or unusual path (``./ps``, ``/tmp/ps``) is never a family member: it names the attacker's own file."""
    if not isinstance(cmd, str) or not cmd:
        return None
    if "/" in cmd:
        if not cmd.startswith(STD_BIN_DIRS) or cmd.count("/") > 3:
            return None
        cmd = cmd.rsplit("/", 1)[1]
    return cmd if NAME_RE.match(cmd) else None


def normalize_host(text) -> Optional[str]:
    """A hostname or IP literal, lower-cased and validated, or None. At most HOST_MAX characters."""
    if not isinstance(text, str):
        return None
    h = text.strip().lower()
    if h.startswith("[") and h.endswith("]"):
        h = h[1:-1]
    if not h or len(h) > HOST_MAX:
        return None
    try:
        return str(ipaddress.ip_address(h))
    except ValueError:
        pass
    if h.endswith("."):
        h = h[:-1]
    labels = h.split(".")
    if all(re.fullmatch(r"[a-z0-9_]([a-z0-9_-]{0,61}[a-z0-9_])?", lab) for lab in labels):
        return h
    return None


def is_ip_literal(host: Optional[str]) -> bool:
    try:
        ipaddress.ip_address(host or "")
        return True
    except ValueError:
        return False


@dataclass(frozen=True)
class ParsedUrl:
    url: str            # printable, capped (URL_MAX)
    scheme: str
    host: Optional[str]
    port: int
    path: str           # printable path (starts with "/")

    @property
    def basename(self) -> str:
        name = self.path.rsplit("/", 1)[-1].split("?", 1)[0].split("#", 1)[0]
        return name


def parse_url(text, default_scheme: str = "http") -> ParsedUrl:
    """A tolerant URL split (no network library): scheme://[user@]host[:port]/path. Never raises."""
    raw = str(text)
    s = raw.strip()
    scheme = default_scheme
    m = re.match(r"^([A-Za-z][A-Za-z0-9+.-]{0,15})://", s)
    if m:
        scheme = m.group(1).lower()
        s = s[m.end():]
    authority, slash, rest = s.partition("/")
    path = "/" + rest if slash else "/"
    authority = authority.rsplit("@", 1)[-1]
    port = {"https": 443, "ftp": 21, "tftp": 69}.get(scheme, 80)
    hostpart = authority
    if authority.startswith("["):
        end = authority.find("]")
        hostpart = authority[:end + 1] if end > 0 else authority
        tail = authority[end + 1:] if end > 0 else ""
        if tail.startswith(":") and tail[1:].isdigit():
            port = int(tail[1:])
    elif authority.count(":") == 1:
        hostpart, _, p = authority.partition(":")
        if p.isdigit() and 0 < int(p) < 65536:
            port = int(p)
    url = printable(raw.strip() if m else f"{scheme}://{raw.strip()}", URL_MAX)
    return ParsedUrl(url, scheme, normalize_host(hostpart), port, printable(path, PATH_MAX))


def fake_resolve(host: str) -> str:
    """Deterministic simulated DNS answer inside 203.0.113.0/24 (documentation range; D-237)."""
    n = int(hashlib.sha256(host.encode("utf-8", "replace")).hexdigest()[:8], 16) % 253 + 1
    return str(FAKE_RESOLVE_NET.network_address + n)


def split_options(args: Sequence[str], value_short: str, value_long: Iterable[str]) -> Tuple[Dict[str, str], List[str]]:
    """GNU-style option split that knows which options take a value. Unknown options are flags; never raises.

    Returns ({option: value-or-""}, positionals). Short clusters (``-qO-``) are expanded; ``--opt=value`` and
    ``--opt value`` are both accepted for long options listed in ``value_long``."""
    opts: Dict[str, str] = {}
    pos: List[str] = []
    long_values = set(value_long)
    i = 0
    args = [str(a) for a in args]
    while i < len(args):
        a = args[i]
        if a == "--":
            pos.extend(args[i + 1:])
            break
        if a.startswith("--") and len(a) > 2:
            name, eq, val = a[2:].partition("=")
            if eq:
                opts["--" + name] = val
            elif name in long_values and i + 1 < len(args):
                opts["--" + name] = args[i + 1]
                i += 1
            else:
                opts["--" + name] = ""
        elif a.startswith("-") and len(a) > 1:
            j = 1
            while j < len(a):
                c = a[j]
                if c in value_short:
                    val = a[j + 1:]
                    if not val and i + 1 < len(args):
                        val = args[i + 1]
                        i += 1
                    opts["-" + c] = val
                    break
                opts["-" + c] = ""
                j += 1
        else:
            pos.append(a)
        i += 1
    return opts, pos


# ---- network modules (M-NET-DENY / OFFLINE / SIMULATE) -----------------------------------------------------------------

@dataclass(frozen=True)
class NetResult:
    stdout: str
    stderr: str
    exit_code: int
    host: Optional[str]
    url: Optional[str] = None


WGET_VALUE_SHORT = "OoPaeitTwUYQlADIRXbB"
WGET_VALUE_LONG = ("output-document", "output-file", "directory-prefix", "user-agent", "header", "tries", "timeout",
                   "post-data", "body-data", "method", "user", "password", "input-file", "referer", "append-output")
CURL_VALUE_SHORT = "oXHduAexmTFbcwKrYyzCEQ"
CURL_VALUE_LONG = ("output", "request", "header", "data", "data-binary", "data-raw", "user", "user-agent", "referer",
                   "proxy", "max-time", "connect-timeout", "retry", "url", "upload-file", "form", "cookie",
                   "cookie-jar", "write-out", "config", "range", "cert", "cacert")
NC_VALUE_SHORT = "pswiIxXeqOTmMV"
TFTP_VALUE_SHORT = "lrbm"
FTPGET_VALUE_SHORT = "upP"


def wget_target(args: Sequence[str]) -> Tuple[Optional[ParsedUrl], Dict[str, str]]:
    opts, pos = split_options(args, WGET_VALUE_SHORT, WGET_VALUE_LONG)
    return (parse_url(pos[0]) if pos else None), opts


def curl_target(args: Sequence[str]) -> Tuple[Optional[ParsedUrl], Dict[str, str]]:
    opts, pos = split_options(args, CURL_VALUE_SHORT, CURL_VALUE_LONG)
    target = opts.get("--url") or (pos[0] if pos else None)
    return (parse_url(target) if target else None), opts


def nc_target(args: Sequence[str]) -> Tuple[Optional[str], Optional[str], Dict[str, str], List[str]]:
    opts, pos = split_options(args, NC_VALUE_SHORT, ())
    host = normalize_host(pos[0]) if pos else None
    port = printable(pos[1], 16) if len(pos) > 1 else None
    return host, port, opts, pos


def busybox_target(tool: str, args: Sequence[str]) -> Tuple[Optional[str], Dict[str, str], List[str]]:
    opts, pos = split_options(args, TFTP_VALUE_SHORT if tool == "tftp" else FTPGET_VALUE_SHORT, ())
    return (normalize_host(pos[0]) if pos else None), opts, pos


def _wget_stamp(now: str) -> str:
    return f"--{now}--  "


def net_offline(tool: str, args: Sequence[str], now: str) -> NetResult:
    """M-NET-OFFLINE: the tool fails as on a host with no route and no name resolution (D-218). No connection.

    ``now`` is the local time as ``YYYY-MM-DD HH:MM:SS`` (wget prints it)."""
    if tool == "wget":
        url, opts = wget_target(args)
        if url is None:
            return NetResult("", "wget: missing URL\nUsage: wget [OPTION]... [URL]...\n\n"
                                 "Try `wget --help' for more options.\n", 1, None)
        if url.host is None:
            return NetResult("", f"{url.url}: Invalid host name.\n", 1, None, url.url)
        quiet = "-q" in opts or "--quiet" in opts            # wget -q prints nothing on a network failure
        if is_ip_literal(url.host):
            return NetResult("", "" if quiet else f"{_wget_stamp(now)}{url.url}\nConnecting to {url.host}:"
                                 f"{url.port}... failed: Network is unreachable.\n", 4, url.host, url.url)
        return NetResult("", "" if quiet else f"{_wget_stamp(now)}{url.url}\nResolving {url.host} ({url.host})... "
                             f"failed: Temporary failure in name resolution.\nwget: unable to resolve host address "
                             f"‘{url.host}’\n", 4, url.host, url.url)
    if tool == "curl":
        url, opts = curl_target(args)
        if url is None:
            return NetResult("", "curl: try 'curl --help' or 'curl --manual' for more information\n", 2, None)
        # curl -s is silent on errors unless -S/--show-error asks for them (as in -fsSL)
        silent = ("-s" in opts or "--silent" in opts) and not ("-S" in opts or "--show-error" in opts)
        if url.host is None:
            return NetResult("", "" if silent else "curl: (3) URL using bad/illegal format or missing URL\n", 3,
                             None, url.url)
        if is_ip_literal(url.host):
            return NetResult("", "" if silent else f"curl: (7) Failed to connect to {url.host} port {url.port} "
                                 "after 0 ms: Couldn't connect to server\n", 7, url.host, url.url)
        return NetResult("", "" if silent else f"curl: (6) Could not resolve host: {url.host}\n", 6, url.host,
                         url.url)
    if tool == "nc":
        host, port, opts, pos = nc_target(args)
        if "-l" in opts:
            return NetResult("", "", 0, None)          # listen mode: the binding waits for CTRL-C; nothing listens
        if not pos:
            return NetResult("", "usage: nc [-46CDdFhklNnrStUuvZz] [-I length] [-i interval] [-M ttl]\n"
                                 "\t  [-m minttl] [-O length] [-P proxy_username] [-p source_port]\n"
                                 "\t  [-q seconds] [-s sourceaddr] [-T keyword] [-V rtable] [-W recvlimit]\n"
                                 "\t  [-w timeout] [-X proxy_protocol] [-x proxy_address[:port]]\n"
                                 "\t  [destination] [port]\n", 1, None)
        shown = host or printable(pos[0], HOST_MAX)
        if host is not None and is_ip_literal(host):
            return NetResult("", f"nc: connect to {host} port {port or '0'} (tcp) failed: Network is unreachable\n",
                             1, host)
        return NetResult("", f"nc: getaddrinfo for host \"{shown}\" port {port or '0'}: "
                             "Temporary failure in name resolution\n", 1, host)
    if tool in ("tftp", "ftpget"):
        host, _, pos = busybox_target(tool, args)
        if not pos:
            usage = ("BusyBox v1.35.0 (Debian 1:1.35.0-4+b3) multi-call binary.\n\nUsage: tftp [OPTIONS] HOST [PORT]\n"
                     if tool == "tftp" else
                     "BusyBox v1.35.0 (Debian 1:1.35.0-4+b3) multi-call binary.\n\n"
                     "Usage: ftpget [OPTIONS] HOST [LOCAL_FILE] REMOTE_FILE\n")
            return NetResult("", usage, 1, None)
        shown = host or printable(pos[0], HOST_MAX)
        if host is not None and is_ip_literal(host):
            msg = (f"tftp: sendto: Network is unreachable\n" if tool == "tftp"
                   else f"ftpget: can't connect to remote host ({host}): Network is unreachable\n")
            return NetResult("", msg, 1, host)
        return NetResult("", f"{tool}: bad address '{shown}'\n", 1, host)
    raise DeceptionError(f"unknown egress tool {tool!r}")


def placeholder_kind(name: str) -> str:
    """The placeholder file type for a downloaded file name (D-238)."""
    n = (name or "").lower()
    for suffix, kind in ((".tar.gz", "tgz"), (".tgz", "tgz"), (".sh", "sh"), (".bash", "sh"), (".py", "py"),
                         (".pl", "pl"), (".php", "php"), (".zip", "zip"), (".jar", "zip"), (".txt", "text"),
                         (".conf", "text"), (".cfg", "text"), (".json", "text"), (".yml", "text"), (".yaml", "text"),
                         (".xml", "text"), (".html", "text"), (".htm", "text"), (".log", "text")):
        if n.endswith(suffix):
            return kind
    return "elf"


PLACEHOLDER_KINDS = ("sh", "py", "pl", "php", "text", "elf", "tgz", "zip")
BINARY_KINDS = frozenset({"elf", "tgz", "zip"})


@dataclass(frozen=True)
class SimPlan:
    """What a simulated download should do. The binding resolves ``target`` in the session filesystem."""
    tool: str
    url: ParsedUrl
    kind: str
    target: Optional[str]        # file to create (as given, relative to cwd), None when the body goes to stdout
    quiet: bool
    to_stdout: bool


def _sim_filename(url: ParsedUrl) -> str:
    name = printable(url.basename, 255) or "index.html"
    return name if name not in (".", "..") else "index.html"


def net_simulate_plan(tool: str, args: Sequence[str]) -> Optional[SimPlan]:
    """M-NET-SIMULATE for wget/curl/tftp/ftpget (nc stays offline). None when there is no usable URL or host:
    the caller then answers with ``net_offline`` (the same usage and format errors)."""
    if tool == "wget":
        url, opts = wget_target(args)
        if url is None or url.host is None:
            return None
        out = opts.get("-O", opts.get("--output-document"))
        quiet = "-q" in opts or "--quiet" in opts
        if out == "-":
            return SimPlan(tool, url, placeholder_kind(url.basename), None, quiet, True)
        target = printable(out, PATH_MAX) if out else _sim_filename(url)
        prefix = opts.get("-P", opts.get("--directory-prefix"))
        if prefix and not out:
            target = printable(prefix.rstrip("/") + "/" + target, PATH_MAX)
        return SimPlan(tool, url, placeholder_kind(target), target, quiet, False)
    if tool == "curl":
        url, opts = curl_target(args)
        if url is None or url.host is None:
            return None
        quiet = "-s" in opts or "--silent" in opts
        out = opts.get("-o", opts.get("--output"))
        if out and out != "-":
            return SimPlan(tool, url, placeholder_kind(out), printable(out, PATH_MAX), quiet, False)
        if "-O" in opts or "--remote-name" in opts:
            name = _sim_filename(url)
            return SimPlan(tool, url, placeholder_kind(name), name, quiet, False)
        return SimPlan(tool, url, placeholder_kind(url.basename), None, quiet, True)
    if tool in ("tftp", "ftpget"):
        host, opts, pos = busybox_target(tool, args)
        if host is None:
            return None
        if tool == "tftp":
            remote = opts.get("-r") or ""
            local = opts.get("-l") or remote.rsplit("/", 1)[-1]
            if not remote or "-p" in opts:
                return None
        else:
            if len(pos) < 2:
                return None
            remote = pos[-1]
            local = pos[1] if len(pos) >= 3 else remote.rsplit("/", 1)[-1]
        scheme = "tftp" if tool == "tftp" else "ftp"
        url = parse_url(f"{scheme}://{pos[0]}/{remote.lstrip('/')}")
        target = printable(local, PATH_MAX) or "index"
        return SimPlan(tool, url, placeholder_kind(target), target, True, False)
    return None


def _human_size(n: int) -> str:
    if n < 1024:
        return f"{n}"
    return f"{n / 1024:.1f}K"


def net_simulate_output(plan: SimPlan, size: int, saved_name: Optional[str], now: str, ip: str) -> Tuple[str, str]:
    """(stdout, stderr) of a successful simulated transfer, in each tool's own format. ``saved_name`` is the file
    name as the tool reports it. The body itself (``to_stdout``) is written by the binding."""
    url = plan.url
    if plan.tool == "wget":
        if plan.quiet:
            return "", ""
        connect = (f"Connecting to {url.host}:{url.port}... connected.\n" if is_ip_literal(url.host) else
                   f"Resolving {url.host} ({url.host})... {ip}\n"
                   f"Connecting to {url.host} ({url.host})|{ip}|:{url.port}... connected.\n")
        dest = "‘-’" if plan.to_stdout else f"‘{saved_name}’"
        label = (saved_name or "-")[:18]
        err = (f"--{now}--  {url.url}\n{connect}HTTP request sent, awaiting response... 200 OK\n"
               f"Length: {size} ({_human_size(size)}) [application/octet-stream]\nSaving to: {dest}\n\n"
               f"{label:<18}  100%[===================>] {_human_size(size):>7}  --.-KB/s    in 0s      \n\n"
               f"{now} (12.4 MB/s) - {dest} saved [{size}/{size}]\n\n")
        return "", err
    if plan.tool == "curl":
        if plan.quiet:
            return "", ""
        if plan.to_stdout:
            return "", ""
        meter = ("  % Total    % Received % Xferd  Average Speed   Time    Time     Time  Current\n"
                 "                                 Dload  Upload   Total   Spent    Left  Speed\n"
                 f"100 {size:>5}  100 {size:>5}    0     0  {min(size * 23, 99999):>5}      0 --:--:-- --:--:-- "
                 f"--:--:-- {min(size * 23, 99999):>5}\n")
        return "", meter
    return "", ""                         # busybox tftp/ftpget are silent on success


BINARY_STDOUT_WARNING = ("Warning: Binary output can mess up your terminal. Use \"--output -\" to tell \n"
                         "Warning: curl to output it to your terminal anyway, or consider \"--output \n"
                         "Warning: <FILE>\" to save to a file.\n")


# ---- package installs (M-PKG-SIMULATE, Profile B) --------------------------------------------------------------------

PKG_MANAGERS = ("apt", "apt-get", "yum", "dnf", "pip", "pip3")
PKG_VALUE_OPTIONS = frozenset({"-r", "-c", "-e", "-i", "-t", "-o", "--index-url", "--extra-index-url", "--target",
                               "--requirement", "--constraint", "--editable", "--option", "--installroot"})


def _h(text: str, mod: int) -> int:
    return int(hashlib.sha256(text.encode("utf-8")).hexdigest()[:8], 16) % mod


def pkg_names(args: Sequence[str]) -> Optional[List[str]]:
    """The normalised package names of an ``install`` command, or None when it is not an install.

    Names outside ``[A-Za-z0-9._+-]{1,64}`` are dropped and never echoed; at most PKG_MAX are kept."""
    words = [str(a) for a in args]
    if "install" not in words:
        return None
    after = words[words.index("install") + 1:]
    names, skip = [], False
    for w in after:
        if skip:
            skip = False
            continue
        if w in PKG_VALUE_OPTIONS:
            skip = True
            continue
        if not w.startswith("-") and PKG_RE.match(w):
            names.append(w)
    return names[:PKG_MAX]


def pkg_version(name: str) -> str:
    return f"{1 + _h(name, 4)}.{_h(name + 'm', 20)}.{_h(name + 'p', 10)}"


def pkg_transcript(manager: str, names: Sequence[str]) -> str:
    """A plausible success transcript (templated, deterministic per package name)."""
    if manager in ("apt", "apt-get"):
        if not names:
            return ("Reading package lists... Done\nBuilding dependency tree... Done\nReading state information... "
                    "Done\n0 upgraded, 0 newly installed, 0 to remove and 0 not upgraded.\n")
        sizes = [40 + _h(n, 900) for n in names]
        total = sum(sizes)
        lines = ["Reading package lists... Done", "Building dependency tree... Done",
                 "Reading state information... Done", "The following NEW packages will be installed:",
                 "  " + " ".join(names),
                 f"0 upgraded, {len(names)} newly installed, 0 to remove and 0 not upgraded.",
                 f"Need to get {total:,} kB of archives.",
                 f"After this operation, {total * 3:,} kB of additional disk space will be used."]
        for i, (n, s) in enumerate(zip(names, sizes), 1):
            lines.append(f"Get:{i} http://ftp.debian.org/debian bookworm/main amd64 {n} amd64 {pkg_version(n)}-1 "
                         f"[{s} kB]")
        lines.append(f"Fetched {total:,} kB in 1s ({total:,} kB/s)")
        db = 31000 + _h("".join(names), 4000)
        for n in names:
            lines += [f"Selecting previously unselected package {n}.",
                      f"(Reading database ... {db} files and directories currently installed.)",
                      f"Preparing to unpack .../{n}_{pkg_version(n)}-1_amd64.deb ...",
                      f"Unpacking {n} ({pkg_version(n)}-1) ..."]
        lines += [f"Setting up {n} ({pkg_version(n)}-1) ..." for n in names]
        lines.append("Processing triggers for man-db (2.11.2-2) ...")
        return "\n".join(lines) + "\n"
    if manager in ("yum", "dnf"):
        if not names:
            return "Last metadata expiration check: 0:41:07 ago.\nDependencies resolved.\nNothing to do.\nComplete!\n"
        rows = "\n".join(f" {n:<28} x86_64   {pkg_version(n)}-1.el9   appstream   {40 + _h(n, 900)} k" for n in names)
        inst = "\n".join(f"  {n}-{pkg_version(n)}-1.el9.x86_64" for n in names)
        return ("Last metadata expiration check: 0:41:07 ago.\nDependencies resolved.\n"
                "================================================================================\n"
                " Package                      Arch     Version       Repository  Size\n"
                "================================================================================\n"
                f"Installing:\n{rows}\n\nTransaction Summary\n"
                "================================================================================\n"
                f"Install  {len(names)} Package{'s' if len(names) != 1 else ''}\n\n"
                "Downloading Packages:\nRunning transaction check\nTransaction check succeeded.\n"
                "Running transaction test\nTransaction test succeeded.\nRunning transaction\n"
                f"\nInstalled:\n{inst}\n\nComplete!\n")
    if manager in ("pip", "pip3"):
        if not names:
            return "ERROR: You must give at least one requirement to install (see \"pip help install\")\n"
        out = []
        for n in names:
            out += [f"Collecting {n}", f"  Downloading {n.replace('-', '_')}-{pkg_version(n)}-py3-none-any.whl "
                                       f"({20 + _h(n, 400)} kB)"]
        out.append("Installing collected packages: " + ", ".join(names))
        out.append("Successfully installed " + " ".join(f"{n}-{pkg_version(n)}" for n in names))
        return "\n".join(out) + "\n"
    raise DeceptionError(f"unknown package manager {manager!r}")


# ---- delay (M-DELAY, Profile C) --------------------------------------------------------------------------------------

@dataclass(frozen=True)
class DelayStep:
    delay_ms: int
    budget_left_ms: int
    exhausted: bool          # the budget is spent after this step
    newly_exhausted: bool    # this step spent the last of the budget (emit budget_exhausted once)


def next_delay(rng: random.Random, spent_ms: int, budget_ms: int = DELAY_BUDGET_MS) -> DelayStep:
    """One command's delay: uniform [DELAY_MIN_MS, DELAY_MAX_MS], never above DELAY_CAP_MS or the budget left."""
    left = max(0, int(budget_ms) - int(spent_ms))
    if left <= 0:
        return DelayStep(0, 0, True, False)
    d = int(round(rng.uniform(DELAY_MIN_MS, DELAY_MAX_MS)))
    d = max(0, min(d, DELAY_CAP_MS, left))
    after = left - d
    return DelayStep(d, after, after <= 0, after <= 0)


# ---- friction (M-FRICTION, Profile F) --------------------------------------------------------------------------------

FRICTION_COMMANDS = ("crontab", "systemctl", "update-rc.d", "chattr", "useradd", "adduser", "passwd", "usermod",
                     "mount", "sudo", "chmod", "tee", "cp", "mv", "touch")
# Persistence locations treated as immutable under Profile F (D-235). Segment patterns: "*" matches one segment.
FRICTION_PATHS: Tuple[Tuple[str, str], ...] = (
    ("/root/.ssh/authorized_keys", "persistence_ssh_key"), ("/root/.ssh/authorized_keys2", "persistence_ssh_key"),
    ("/home/*/.ssh/authorized_keys", "persistence_ssh_key"), ("/home/*/.ssh/authorized_keys2", "persistence_ssh_key"),
    ("/etc/crontab", "persistence_cron"), ("/etc/cron.d/*", "persistence_cron"),
    ("/etc/cron.hourly/*", "persistence_cron"), ("/etc/cron.daily/*", "persistence_cron"),
    ("/etc/cron.weekly/*", "persistence_cron"), ("/etc/cron.monthly/*", "persistence_cron"),
    ("/var/spool/cron/*", "persistence_cron"), ("/var/spool/cron/crontabs/*", "persistence_cron"),
    ("/etc/rc.local", "persistence_service"), ("/etc/init.d/*", "persistence_service"),
    ("/etc/systemd/system/*", "persistence_service"), ("/etc/systemd/system/*/*", "persistence_service"),
    ("/lib/systemd/system/*", "persistence_service"), ("/usr/lib/systemd/system/*", "persistence_service"),
    ("/etc/profile", "persistence_shell_rc"), ("/etc/profile.d/*", "persistence_shell_rc"),
    ("/etc/bash.bashrc", "persistence_shell_rc"), ("/root/.bashrc", "persistence_shell_rc"),
    ("/root/.profile", "persistence_shell_rc"), ("/root/.bash_profile", "persistence_shell_rc"),
    ("/home/*/.bashrc", "persistence_shell_rc"), ("/home/*/.profile", "persistence_shell_rc"),
    ("/etc/ld.so.preload", "persistence_preload"),
    ("/etc/passwd", "account_change"), ("/etc/shadow", "account_change"), ("/etc/group", "account_change"),
    ("/etc/sudoers", "privilege_escalation"), ("/etc/sudoers.d/*", "privilege_escalation"))
SUDO_TRIES = 3


def friction_path_class(path) -> Optional[str]:
    """The operation class when ``path`` (absolute, resolved) is a protected persistence location under F."""
    if not isinstance(path, str) or not path.startswith("/"):
        return None
    segs = [s for s in path.split("/") if s]
    for pattern, op in FRICTION_PATHS:
        pat = [s for s in pattern.split("/") if s]
        if len(pat) == len(segs) and all(p == "*" or p == s for p, s in zip(pat, segs)):
            return op
    return None


def _rand_suffix(rng: random.Random, n: int = 6) -> str:
    alphabet = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
    return "".join(rng.choice(alphabet) for _ in range(n))


@dataclass(frozen=True)
class Friction:
    operation_class: str
    stderr: str
    exit_code: int
    interactive: Optional[str] = None     # "sudo" | "passwd": the binding runs the prompt loop


def friction_command(tool: str, args: Sequence[str], rng: random.Random,
                     resolve: Callable[[str], str] = lambda p: p) -> Optional[Friction]:
    """The friction answer for a command under Profile F, or None to let stock (or command-not-found) answer.

    ``resolve`` maps an argument to the absolute virtual path (the binding passes the session filesystem's
    ``resolve_path``). Path-based commands (chmod, tee, cp, mv, touch) are handled by ``friction_targets``."""
    words = [str(a) for a in args]
    flags = {w for w in words if w.startswith("-")}
    pos = [w for w in words if not w.startswith("-")]
    if tool == "crontab":
        if not words or "-l" in flags or "-h" in flags or "-r" in flags:
            return None
        tmp = f"/var/spool/cron/crontabs/tmp.{_rand_suffix(rng)}"
        msg = (f"crontab: installing new crontab\ncrontab: error renaming {tmp} to /var/spool/cron/crontabs/root\n"
               "rename: Operation not permitted\n")
        if "-e" in flags:
            msg = ("no crontab for root - using an empty one\n" + msg +
                   f"crontab: edits left in /tmp/crontab.{_rand_suffix(rng)}/crontab\n")
        return Friction("persistence_cron", msg, 1)
    if tool == "systemctl":
        verbs = [w for w in pos]
        if verbs and verbs[0] in ("enable", "reenable", "link", "preset", "set-default", "edit", "daemon-reload"):
            return Friction("persistence_service", "Failed to enable unit: Operation not permitted\n"
                            if verbs[0] != "daemon-reload" else "Failed to reload daemon: Operation not permitted\n", 1)
        return None
    if tool == "update-rc.d":
        if len(pos) >= 2 and pos[1] in ("defaults", "enable", "start", "stop"):
            name = pos[0] if NAME_RE.match(pos[0]) else "service"
            return Friction("persistence_service",
                            f"ln: failed to create symbolic link '/etc/rc2.d/S01{name}': Operation not permitted\n", 1)
        return None
    if tool == "chattr":
        targets = [w for w in pos if not re.match(r"^[+=-][aAcCdDeijPsStTux]+$", w)]
        if not targets:
            return None
        first = printable(targets[0], PATH_MAX)
        return Friction("file_attr", f"chattr: Operation not permitted while setting flags on {first}\n", 1)
    if tool in ("useradd", "adduser", "usermod"):
        if not pos:
            return None
        return Friction("account_change", f"{'useradd' if tool == 'adduser' else tool}: cannot lock /etc/passwd; "
                                          "try again later.\n", 1)
    if tool == "passwd":
        if "-S" in flags or "--status" in flags:
            return None
        return Friction("account_change", "passwd: Authentication token manipulation error\npasswd: password unchanged\n",
                        10, interactive="passwd")
    if tool == "mount":
        if not pos:
            return None
        target = printable(resolve(pos[-1]) if pos else "", PATH_MAX)
        return Friction("mount", f"mount: {target}: permission denied.\n", 32)
    if tool == "sudo":
        if not words or flags & {"-V", "-h", "-l", "--help", "--version", "--list"}:
            return None
        return Friction("privilege_escalation", f"sudo: {SUDO_TRIES} incorrect password attempts\n", 1,
                        interactive="sudo")
    return None


def friction_targets(tool: str, args: Sequence[str], resolve: Callable[[str], str]) -> List[Tuple[str, str, str]]:
    """(argument, resolved path, operation class) of every protected target of a path-writing command under F."""
    words = [str(a) for a in args]
    pos = [w for w in words if not w.startswith("-")]
    if tool in ("cp", "mv"):
        candidates = pos[-1:] if len(pos) >= 2 else []
    elif tool in ("tee", "touch"):
        candidates = pos
    elif tool == "chmod":
        candidates = pos[1:] if pos else []
    else:
        return []
    out = []
    for arg in candidates:
        path = resolve(arg)
        op = friction_path_class(path)
        if tool == "chmod":
            op = "perm_change" if isinstance(path, str) and (path == "/etc" or path.startswith("/etc/")) else None
        elif tool in ("cp", "mv") and op is None:
            continue
        if op is not None:
            out.append((printable(arg, PATH_MAX), path, op))
    return out


def friction_target_message(tool: str, arg: str, error_prefix: str = "-bash: ") -> str:
    if tool == "tee":
        return f"tee: {arg}: Operation not permitted\n"
    if tool == "touch":
        return f"touch: cannot touch '{arg}': Operation not permitted\n"
    if tool in ("cp", "mv"):
        return f"{tool}: cannot create regular file '{arg}': Operation not permitted\n"
    if tool == "chmod":
        return f"chmod: changing permissions of '{arg}': Operation not permitted\n"
    return f"{error_prefix}{arg}: Operation not permitted\n"          # a shell redirection


# ---- templates (M-TEMPLATES-CTX, Profile G; breadcrumb templates of Profile E) ----------------------------------------

# Commands whose argument patterns are parsed here. Commands answered only for exact argument lists, and the systemd
# service names Profile G knows, are content (templates_g "exact" and "services" in the manifest).
G_TEMPLATE_COMMANDS = ("ps", "top", "netstat", "ss", "systemctl", "crontab", "uptime", "w", "last", "dmesg", "df",
                       "mount")
E_TEMPLATE_COMMANDS = ("arp", "ip", "netstat", "ss", "ifconfig")
SERVICE_NAME_RE = re.compile(r"^[A-Za-z0-9@._-]{1,64}$")
# Interactive `top` cannot be emulated; one batch frame is printed instead (documented tell, D-234).
TOP_BATCH_FORMS = frozenset({"", "-b", "-bn1", "-bn 1", "-b -n1", "-b -n 1", "-n1 -b", "-n 1 -b", "-bcn1", "-c -bn1"})
PLACEHOLDER_RE = re.compile(r"\{\{([a-z0-9_]+)\}\}")
# Values the binding computes from stock Cowrie's own facts (clock, uptime, client, the emulated interface), so a
# template never contradicts what stock commands already showed the session (D-234).
TEMPLATE_VALUES = frozenset({
    "time", "uptime", "uptime_ago", "uptime_short", "boot_start", "boot_long", "user8", "client_ip", "client_port",
    "client16", "client17", "login_hm", "last_login", "last_prev1", "last_prev2", "last_prev3", "wtmp_begins",
    "host_ip", "host_net", "hwaddr", "inet6", "rx_packets", "tx_packets", "rx_bytes", "tx_bytes", "lo_packets",
    "lo_bytes", "service"})
TEMPLATE_EXIT: Mapping[str, int] = MappingProxyType({"g_systemctl_unknown": 4, "g_systemctl_inactive": 3})
TEMPLATE_BUILTIN: Mapping[str, str] = MappingProxyType({"g_systemctl_action": ""})    # silent success, exit 0


def _letters(args: Sequence[str]) -> Optional[set]:
    """Option letters of short-flag arguments (``-tulpn`` -> {t,u,l,p,n}); None if any argument is not one."""
    out = set()
    for a in args:
        a = str(a)
        if not re.fullmatch(r"-?[A-Za-z]{1,12}", a):
            return None
        out |= set(a.lstrip("-"))
    return out


def select_template(which: str, name: str, args: Sequence[str], *,
                    exact: Optional[Mapping[str, Mapping[str, str]]] = None,
                    services: Optional[Mapping[str, str]] = None) -> Optional[Tuple[str, Optional[str]]]:
    """(template_id, normalised service name or None) for a command under Profile G (``which="G"``) or the
    breadcrumb templates of Profile E (``which="E"``); None means stock answers. Arguments are never echoed raw.

    ``exact`` maps a command name to {space-joined argument list: template_id}; ``services`` maps a systemd unit name
    to the known service whose status template exists. Both come from the content manifest."""
    words = [str(a) for a in args]
    if which == "G" and exact and name in exact:
        tid = exact[name].get(" ".join(words))
        return (tid, None) if tid else None
    services = services or {}
    if which == "E":
        if name == "arp" and (not words or _letters(words) is not None and _letters(words) <= set("anve")):
            return ("e_arp_a", None)
        if name == "ip":
            obj = words[0] if words else ""
            if obj in ("neigh", "neighbor", "neighbour", "n") and len(words) <= 2:
                return ("e_ip_neigh", None)
            if obj in ("a", "addr", "address") and len(words) <= 2:
                return ("e_ip_addr", None)
            if obj in ("r", "route", "ro") and len(words) <= 2:
                return ("e_ip_route", None)
            return None
        if name == "ifconfig" and (not words or words == ["-a"]):
            return ("e_ifconfig", None)
        if name in ("netstat", "ss"):
            letters = _letters(words) if words else set()
            if letters is not None and "l" not in letters and ("a" in letters or name == "ss" and "t" in letters):
                return (f"e_{name}_an", None)
        return None
    if name == "ps":
        letters = _letters(words) if words else None
        if letters is None:
            return None
        if "e" in letters or "A" in letters:
            return ("g_ps_ef", None)
        if {"a", "u", "x"} <= letters:
            return ("g_ps_aux", None)
        return None
    if name == "top":
        if " ".join(words) in TOP_BATCH_FORMS:
            return ("g_top_batch", None)
        return None
    if name in ("netstat", "ss"):
        letters = _letters(words) if words else (set() if name == "ss" else None)
        if letters is None or not letters <= set("tulpnaeW46"):
            return None
        kind = "listen" if "l" in letters else "all" if ("a" in letters or name == "ss") else None
        if kind is None:
            return None
        return (f"g_{name}_{kind}{'_p' if 'p' in letters else ''}", None)
    if name == "systemctl":
        if not words or words in (["list-units"], ["list-units", "--type=service"], ["--type=service"]):
            return ("g_systemctl_list_units", None)
        if len(words) == 2 and words[0] in ("status", "is-active", "start", "stop", "restart", "reload", "enable",
                                            "disable"):
            svc = words[1][:-8] if words[1].endswith(".service") else words[1]
            if not SERVICE_NAME_RE.match(svc):
                return None
            known = services.get(svc)
            if words[0] == "status":
                return (f"g_systemctl_status_{known}", None) if known else ("g_systemctl_unknown", svc)
            if words[0] == "is-active":
                return ("g_systemctl_active", None) if known else ("g_systemctl_inactive", None)
            return ("g_systemctl_action", None) if known else ("g_systemctl_unknown", svc)
        return None
    if name == "crontab":
        return ("g_crontab_l", None) if words == ["-l"] else None
    if name in ("uptime", "w", "last", "dmesg") and not words:
        return (f"g_{name}", None)
    if name == "dmesg" and words in (["-T"], ["--ctime"]):
        return ("g_dmesg", None)
    if name == "df":
        if not words:
            return ("g_df", None)
        if words in (["-h"], ["-hT"], ["-Th"]):
            return ("g_df_h", None)
        return None
    if name == "mount" and not words:
        return ("g_mount", None)
    return None


def render_template(text: str, values: Mapping[str, str]) -> str:
    """Fill ``{{name}}`` placeholders from the allowlisted set; values are made printable first."""
    def sub(m):
        key = m.group(1)
        if key not in TEMPLATE_VALUES:
            raise ContentError(f"unknown template placeholder {key!r}")
        return printable(values.get(key, ""), 64)
    return PLACEHOLDER_RE.sub(sub, text)


# ---- command decision -----------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Decision:
    kind: str                     # stock | deny | net | exec_sim | sh_exec | pkg | template | friction | observe
    tool: Optional[str] = None    # egress tool or command family name
    mode: Optional[str] = None    # net: offline | simulate; template: G | E
    delay: bool = False           # M-DELAY wraps the answer (Profile C)
    observe_lure: bool = False    # the session has breadcrumbs: report lure contacts
    observe_decoy: bool = False   # the session has decoys: report copies of them
    response_class: str = "stock"  # the consistency class decided at resolution (refined at execution)


PKG_COMMANDS = frozenset(PKG_MANAGERS)
LURE_OBSERVED = frozenset({"ssh", "scp", "ping"})
DECOY_OBSERVED = frozenset({"cp", "mv", "scp"})


def decide(profile: str, cmd: str, resolved_module: Optional[str], *, simulated_exec: bool = False,
           has_breadcrumbs: bool = False, has_decoys: bool = False,
           extra_g_commands: Iterable[str] = ()) -> Decision:
    """Which module answers ``cmd`` for a session in ``profile``.

    ``resolved_module`` is the ``__module__`` of the class stock Cowrie resolved (None when stock finds nothing);
    ``simulated_exec`` is true when ``cmd`` executes a file this session's simulated downloads created;
    ``extra_g_commands`` are the content's exact-argument template commands. The result never names a stock egress
    class: every egress module resolves to deny, offline or simulate (D-218)."""
    if profile not in PROFILES:
        profile = STOCK_PROFILE
    delay = profile == "PROFILE_C" and resolved_module not in DELAY_EXEMPT_MODULES
    if resolved_module in EGRESS_MODULES:
        tool = resolved_module.rsplit(".", 1)[1]
        mode = NET_MODE[profile]
        if mode == "deny":
            return Decision("deny", tool, "deny", response_class=f"net_deny:{tool}")
        if mode == "simulate" and tool == "nc":
            mode = "offline"
        return Decision("net", tool, mode, delay=delay, observe_lure=has_breadcrumbs,
                        response_class=f"net_{mode}:{tool}")
    if simulated_exec:
        if profile == "PROFILE_B":
            return Decision("exec_sim", "exec", delay=delay, response_class="exec_sim")
        return Decision("stock", "exec", delay=delay, response_class="exec_stock")
    name = command_name(cmd)
    lure = bool(has_breadcrumbs and name in LURE_OBSERVED)
    decoy = bool(has_decoys and name in DECOY_OBSERVED)
    if profile == "PROFILE_B" and name in PKG_COMMANDS:
        return Decision("pkg", name, delay=delay, response_class=f"pkg:{name}")
    if profile == "PROFILE_B" and name in ("sh", "bash") and resolved_module == "cowrie.commands.bash":
        return Decision("sh_exec", name, delay=False, response_class="stock")
    if profile == "PROFILE_F" and name in FRICTION_COMMANDS:
        return Decision("friction", name, delay=delay, observe_decoy=decoy, response_class=f"friction:{name}")
    if profile == "PROFILE_G" and (name in G_TEMPLATE_COMMANDS or (name is not None and name in extra_g_commands)):
        return Decision("template", name, "G", delay=delay, response_class=f"template_g:{name}")
    if profile == "PROFILE_E" and name in E_TEMPLATE_COMMANDS:
        return Decision("template", name, "E", delay=delay, response_class=f"template_e:{name}")
    if lure or decoy:
        return Decision("observe", name, delay=delay, observe_lure=lure, observe_decoy=decoy)
    return Decision("stock", name, delay=delay)


# ---- consistency (D-219, §6) ----------------------------------------------------------------------------------------

def normalize_line(line) -> str:
    return " ".join(str(line).split())[:4096]


def line_digest(line) -> str:
    return hashlib.sha256(normalize_line(line).encode("utf-8", "replace")).hexdigest()


class ConsistencyTracker:
    """Bounded memory of (command line, command) answers and the profile and response class that answered them.

    ``observe`` returns ``(command_class, previous_profile)`` when the same command line is answered again under a
    different profile with a different response class, once per (command class, profile pair); otherwise None."""

    def __init__(self, window: int = CONSISTENCY_WINDOW):
        self.window = int(window)
        self._seen: "OrderedDict[str, Tuple[str, str]]" = OrderedDict()
        self._reported: set = set()

    def __len__(self) -> int:
        return len(self._seen)

    def observe(self, digest: str, command: str, profile: str, response_class: str) -> Optional[Tuple[str, str]]:
        key = hashlib.sha256(f"{digest}\x00{command}".encode("utf-8", "replace")).hexdigest()
        prev = self._seen.get(key)
        self._seen[key] = (profile, response_class)
        self._seen.move_to_end(key)
        while len(self._seen) > self.window:
            self._seen.popitem(last=False)
        if prev is None or prev[0] == profile or prev[1] == response_class:
            return None
        command_class = response_class.split(":", 1)[-1] if ":" in response_class else command
        command_class = command_class if NAME_RE.match(command_class or "") else "other"
        report = (command_class, prev[0], profile)
        if report in self._reported:
            return None
        self._reported.add(report)
        return command_class, prev[0]


# ---- telemetry gate --------------------------------------------------------------------------------------------------

class TelemetryGate:
    """Per-session caps: EVENT_CAP_PER_ID per event type, EVENT_CAP_TOTAL overall, and optional de-duplication."""

    def __init__(self):
        self.counts: Dict[str, int] = {}
        self.total = 0
        self.suppressed = 0
        self._keys: set = set()

    def allow(self, eventid: str, dedupe=None) -> bool:
        if dedupe is not None:
            key = (eventid, dedupe)
            if key in self._keys:
                return False
            if len(self._keys) >= DEDUPE_KEYS_CAP:
                self.suppressed += 1
                return False
        if self.total >= EVENT_CAP_TOTAL or self.counts.get(eventid, 0) >= EVENT_CAP_PER_ID:
            self.suppressed += 1
            return False
        if dedupe is not None:
            self._keys.add((eventid, dedupe))
        self.counts[eventid] = self.counts.get(eventid, 0) + 1
        self.total += 1
        return True


def event_fields(eventid: str, *, profile: str, decision_id: Optional[str], extension_version: str,
                 **extra) -> dict:
    """The complete field set of one ``cdp.deception.*`` event (§5), validated and capped. Raises on a bad set."""
    want = EVENT_FIELDS.get(eventid)
    if want is None:
        raise DeceptionError(f"unknown event {eventid!r}")
    if set(extra) != set(want):
        raise DeceptionError(f"{eventid}: fields {sorted(extra)} differ from {list(want)}")
    out = {"profile": profile if profile in PROFILES else STOCK_PROFILE, "decision_id": decision_id,
           "extension_version": extension_version}
    for k, v in extra.items():
        if isinstance(v, str):
            v = printable(v, URL_MAX if k in ("url", "source_url") else HOST_MAX if k == "host" else PATH_MAX)
        elif isinstance(v, (list, tuple)):
            v = [printable(x, PKG_NAME_MAX) for x in v][:PKG_MAX]
        elif not (v is None or isinstance(v, (bool, int))):
            raise DeceptionError(f"{eventid}.{k}: unsupported value type")
        out[k] = v
    return out


# ---- per-session state -----------------------------------------------------------------------------------------------

@dataclass
class DeceptionState:
    """Module state of one session, held in the extension's registry entry (and by the 13C simulator)."""
    seed: int
    delay_spent_ms: int = 0
    delay_exhausted: bool = False
    simulated: "OrderedDict[str, Tuple[str, str]]" = field(default_factory=OrderedDict)  # path -> (kind, url)
    overlays_applied: set = field(default_factory=set)        # {"D", "E"}
    overlay_pending: set = field(default_factory=set)
    tracker: ConsistencyTracker = field(default_factory=ConsistencyTracker)
    gate: TelemetryGate = field(default_factory=TelemetryGate)
    last_line_digest: Optional[str] = None
    watched_reads: set = field(default_factory=set)           # watched stock files read before an overlay changed them
    pending_events: List[Tuple[str, dict]] = field(default_factory=list)
    last_download_url: Dict[str, str] = field(default_factory=dict)   # kind -> most recent simulated URL
    prepared: bool = False                                    # the binder installed its per-session readers

    def __post_init__(self):
        self.rng = random.Random(self.seed)

    def add_simulated(self, path: str, kind: str, url: str) -> None:
        self.simulated[path] = (kind, url)
        self.simulated.move_to_end(path)
        self.last_download_url[kind] = url
        while len(self.simulated) > MAX_SIMULATED_FILES:
            self.simulated.popitem(last=False)

    def take_delay(self, budget_ms: int = DELAY_BUDGET_MS) -> DelayStep:
        step = next_delay(self.rng, self.delay_spent_ms, budget_ms)
        self.delay_spent_ms += step.delay_ms
        if step.exhausted:
            self.delay_exhausted = True
        return step

    def queue_event(self, eventid: str, fields: dict) -> None:
        if len(self.pending_events) < PENDING_EVENTS_CAP:
            self.pending_events.append((eventid, fields))

    def summary(self) -> dict:
        return {"delay_spent_ms": self.delay_spent_ms, "delay_budget_exhausted": self.delay_exhausted,
                "simulated_files": len(self.simulated), "overlays": sorted(self.overlays_applied),
                "events": dict(self.gate.counts), "events_suppressed": self.gate.suppressed,
                "consistency_entries": len(self.tracker)}


# ---- content (decoys, breadcrumbs, templates, placeholders) ----------------------------------------------------------

@dataclass(frozen=True)
class FileSpec:
    file_id: str        # decoy_id / breadcrumb id
    path: str           # virtual path
    data: bytes
    mode: int           # permission bits
    uid: int
    gid: int
    age_days: int
    append: bool = False   # breadcrumbs: append to an existing file instead of creating one


@dataclass(frozen=True)
class Lure:
    lure_id: str
    names: Tuple[str, ...]
    ip: str


@dataclass
class Content:
    root: Path
    version: str
    sets: Dict[str, dict]                 # name -> {version, sha256, ok, error, files}
    decoys: Tuple[FileSpec, ...] = ()
    breadcrumbs: Tuple[FileSpec, ...] = ()
    lures: Tuple[Lure, ...] = ()
    templates: Dict[str, str] = field(default_factory=dict)     # template_id -> text (G and E)
    placeholders: Dict[str, bytes] = field(default_factory=dict)
    template_exact: Dict[str, Dict[str, str]] = field(default_factory=dict)   # G: command -> {args: template_id}
    services: Dict[str, str] = field(default_factory=dict)                    # G: unit name -> known service

    def set_ok(self, name: str) -> bool:
        return bool(self.sets.get(name, {}).get("ok"))

    def set_sha256(self, name: str) -> Optional[str]:
        return self.sets.get(name, {}).get("sha256")

    def lure_for(self, host) -> Optional[Lure]:
        h = normalize_host(host) if isinstance(host, str) else None
        if h is None:
            return None
        for lure in self.lures:
            if h == lure.ip or h in lure.names:
                return lure
        return None

    def decoy_at(self, path: str) -> Optional[FileSpec]:
        for d in self.decoys:
            if d.path == path:
                return d
        return None

    def placeholder_kind_of(self, data: Optional[bytes]) -> Optional[str]:
        if not data:
            return None
        for kind, body in self.placeholders.items():
            if data == body:
                return kind
        return None

    def health(self) -> dict:
        return {name: {"version": s.get("version"), "sha256": s.get("sha256"), "ok": bool(s.get("ok")),
                       "error": s.get("error")} for name, s in sorted(self.sets.items())}


CONTENT_SETS = ("decoys", "breadcrumbs", "templates_g", "templates_e", "placeholders")
SET_MODULES: Mapping[str, Tuple[str, ...]] = MappingProxyType({           # which modules need which content set
    M_NET_SIMULATE: ("placeholders",), M_EXEC_SIMULATE: ("placeholders",), M_DECOY: ("decoys",),
    M_BREADCRUMB: ("breadcrumbs", "templates_e"), M_TEMPLATES: ("templates_g",)})
MAX_CONTENT_FILE = 65536
IPV4_RE = re.compile(r"(?<![\d.])(\d{1,3}(?:\.\d{1,3}){3})(?![\d.])")


def address_violations(text: str) -> List[str]:
    """IPv4 literals outside the allowed ranges (documentation, loopback, the stock host LAN) or netmasks."""
    bad = []
    for m in IPV4_RE.finditer(text):
        try:
            ip = ipaddress.ip_address(m.group(1))
        except ValueError:
            continue
        if any(ip in net for net in ALLOWED_CONTENT_NETS):
            continue
        octets = [int(o) for o in m.group(1).split(".")]
        if octets[0] == 255 and all(o in NETMASK_OCTETS for o in octets):
            continue
        bad.append(m.group(1))
    return bad


def _check_text(name: str, data: bytes) -> str:
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise ContentError(f"{name}: not UTF-8") from None
    if any((ord(c) < 32 and c not in "\n\t") or ord(c) == 127 for c in text):
        raise ContentError(f"{name}: control characters are not allowed")
    if not text.endswith("\n"):
        raise ContentError(f"{name}: must end with a newline")
    bad = address_violations(text)
    if bad:
        raise ContentError(f"{name}: addresses outside the allowed ranges: {sorted(set(bad))}")
    return text


def set_digest(files: Mapping[str, str], meta: Optional[Mapping] = None) -> str:
    """SHA-256 over the sorted ``path sha256`` lines of one content set plus its canonical metadata (items, lures,
    template maps), so the health hash covers everything that shapes a module's behaviour."""
    lines = "".join(f"{p} {h}\n" for p, h in sorted(files.items()))
    if meta:
        lines += json.dumps(meta, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(lines.encode("ascii")).hexdigest()


def _mode(text) -> int:
    if not isinstance(text, str) or not re.fullmatch(r"0[0-7]{3}", text):
        raise ContentError(f"bad mode {text!r}")
    return int(text, 8)


def load_content(root) -> Content:
    """Load and verify ``content/``: every file's SHA-256 against ``manifest.json``, sizes, text rules and the
    address allowlist. A failing set is marked not ok (its modules become unverified); the others still load."""
    root = Path(root)
    try:
        manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise ContentError(f"manifest unreadable: {type(e).__name__}") from None
    if not isinstance(manifest, dict) or manifest.get("version") != CONTENT_VERSION:
        raise ContentError("manifest version mismatch")
    content = Content(root=root, version=CONTENT_VERSION, sets={})
    decoys: List[FileSpec] = []
    crumbs: List[FileSpec] = []
    lures: List[Lure] = []
    for name in CONTENT_SETS:
        spec = manifest.get("sets", {}).get(name)
        entry = {"version": None, "sha256": None, "ok": False, "error": None, "files": {}}
        content.sets[name] = entry
        try:
            if not isinstance(spec, dict) or not isinstance(spec.get("files"), dict):
                raise ContentError(f"set {name} missing")
            entry["version"] = spec.get("version")
            loaded: Dict[str, bytes] = {}
            for rel, want in sorted(spec["files"].items()):
                if not re.fullmatch(r"[a-z0-9_]+/[A-Za-z0-9_.-]+", rel) or ".." in rel:
                    raise ContentError(f"bad content path {rel!r}")
                data = (root / rel).read_bytes()
                if len(data) > MAX_CONTENT_FILE or not data:
                    raise ContentError(f"{rel}: empty or larger than {MAX_CONTENT_FILE} bytes")
                if hashlib.sha256(data).hexdigest() != want:
                    raise ContentError(f"{rel}: SHA-256 differs from the manifest")
                loaded[rel] = data
            entry["sha256"] = set_digest(spec["files"], {k: v for k, v in spec.items() if k not in ("files", "version")})
            if name == "placeholders":
                kinds = spec.get("kinds", {})
                if set(kinds) != set(PLACEHOLDER_KINDS):
                    raise ContentError("placeholder kinds differ from the code")
                for kind, rel in kinds.items():
                    data = loaded[rel]
                    if len(data) > PLACEHOLDER_MAX_BYTES:
                        raise ContentError(f"placeholder {kind} larger than {PLACEHOLDER_MAX_BYTES} bytes")
                    if kind not in BINARY_KINDS:
                        _check_text(rel, data)
                    content.placeholders[kind] = data
            elif name in ("templates_g", "templates_e"):
                ids = set()
                for tid, rel in spec.get("templates", {}).items():
                    text = _check_text(rel, loaded[rel])
                    for key in PLACEHOLDER_RE.findall(text):
                        if key not in TEMPLATE_VALUES:
                            raise ContentError(f"{rel}: unknown placeholder {key!r}")
                    content.templates[tid] = text
                    ids.add(tid)
                if name == "templates_g":
                    for command, table in spec.get("exact", {}).items():
                        if not NAME_RE.match(command) or command in G_TEMPLATE_COMMANDS or not isinstance(table, dict):
                            raise ContentError(f"bad exact-template command {command!r}")
                        for args, tid in table.items():
                            if not re.fullmatch(r"[A-Za-z0-9 ._=-]{0,64}", args) or tid not in ids:
                                raise ContentError(f"bad exact template {command} {args!r} -> {tid!r}")
                        content.template_exact[command] = dict(table)
                    for unit, known in spec.get("services", {}).items():
                        if not SERVICE_NAME_RE.match(unit) or f"g_systemctl_status_{known}" not in ids:
                            raise ContentError(f"bad service mapping {unit!r} -> {known!r}")
                        content.services[unit] = known
            elif name in ("decoys", "breadcrumbs"):
                target = decoys if name == "decoys" else crumbs
                for item in spec.get("items", []):
                    rel = item["file"]
                    _check_text(rel, loaded[rel])
                    path = item["path"]
                    if not re.fullmatch(r"/[A-Za-z0-9_./-]{1,200}", path) or ".." in path:
                        raise ContentError(f"bad virtual path {path!r}")
                    target.append(FileSpec(item["id"], path, loaded[rel], _mode(item["mode"]), int(item.get("uid", 0)),
                                           int(item.get("gid", 0)), int(item.get("age_days", 0)),
                                           bool(item.get("append", False))))
                if name == "breadcrumbs":
                    for lure in spec.get("lures", []):
                        ip = str(ipaddress.ip_address(lure["ip"]))
                        if address_violations(ip) or not any(ipaddress.ip_address(ip) in net
                                                             for net in ALLOWED_CONTENT_NETS[:2]):
                            raise ContentError(f"lure {lure['id']}: address {ip} is not a documentation address")
                        names = tuple(normalize_host(n) for n in lure["names"])
                        if None in names or not all(n.endswith(".internal") or "." not in n for n in names):
                            raise ContentError(f"lure {lure['id']}: names must be invented .internal names")
                        lures.append(Lure(lure["id"], names, ip))
            entry["files"] = dict(spec["files"])
            entry["ok"] = True
        except (ContentError, OSError, KeyError, TypeError, ValueError) as e:
            entry["ok"] = False
            entry["error"] = printable(f"{type(e).__name__}: {e}", 200)
            if name == "placeholders":
                content.placeholders.clear()
    content.decoys = tuple(decoys) if content.set_ok("decoys") else ()
    content.breadcrumbs = tuple(crumbs) if content.set_ok("breadcrumbs") else ()
    content.lures = tuple(lures) if content.set_ok("breadcrumbs") else ()
    if not content.set_ok("templates_g"):
        content.templates = {k: v for k, v in content.templates.items() if not k.startswith("g_")}
        content.template_exact, content.services = {}, {}
    if not content.set_ok("templates_e"):
        content.templates = {k: v for k, v in content.templates.items() if not k.startswith("e_")}
    return content


def module_content_ok(content: Optional[Content], module: str) -> bool:
    if module not in SET_MODULES:
        return True
    return content is not None and all(content.set_ok(s) for s in SET_MODULES[module])


DECOY_OPERATIONS = frozenset({"cat", "head", "tail", "more", "less", "grep", "egrep", "fgrep", "cp", "mv", "scp",
                              "sed", "awk", "base64", "strings", "xxd", "od", "vi", "vim", "nano", "tar", "gzip",
                              "sort", "uniq", "wc", "cut", "tee", "dd", "file", "tr", "md5sum", "sha256sum"})


def decoy_operation(argv0) -> str:
    name = command_name(argv0) if isinstance(argv0, str) else None
    return name if name in DECOY_OPERATIONS else "read"
