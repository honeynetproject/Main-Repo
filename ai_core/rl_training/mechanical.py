"""Phase 13A (D-139, spec §7.4 item 1): the E1 mechanical layer ``cdp-mechanical-v1`` (category E).

The response class of each command under the profile it executes under (the effective profile of
``cdp-apply-timing-v1``):

* ``egress_not_found``: ``SAFE_BASELINE`` and one of the 15 registered egress names (D-130; Phase 13 lab
  B1-B6: "command not found", ``cowrie.command.failed``);
* ``template``: ``PROFILE_G`` and one of the six template commands (bare name or registered path; D-130,
  lab L3.G);
* ``stock``: everything else (``PROFILE_A`` is stock Cowrie 3.1.5).

A command line is split the way the shell splits it (``;``, ``&&``, ``||``, ``|``, ``&``); command substitutions
(``$(...)`` and backticks) run their inner commands first; ``exec``, ``sudo`` and ``busybox`` run the command that
follows them, and ``bash -c "..."``/``sh -c "..."`` run their quoted argument. ``nohup`` and ``env`` never run their
argument in Cowrie 3.1.5 (lab B14), so they stay stock. Each segment's command name (its first word) is classified.
These are the forms the Phase 13 lab exercised (B1-B14, L4).

``egress_not_found`` means "the egress program does not run" (suppressed). The message the persona sees depends on
the invocation route (lab B1-B13): the shell prints "command not found", ``busybox`` prints "applet not found",
and ``sudo`` prints its own usage error. Personas never use the ``sudo``/``busybox``/``sh -c`` routes; they matter
only for the lab replay (V5).

**Invocation routes (V5 only; they never change a response class).** ``routes`` reports how Cowrie reaches each
segment, from the lab's JSONL events:
* ``shell``: resolved by Cowrie's own shell (plain segments, substitutions, ``exec``); a suppressed segment logs
  ``cowrie.command.failed`` on that input (lab B1-B7, B11's nested ``exec nc``);
* ``shell_c``: inside ``sh -c``/``bash -c``; Cowrie logs the argument as a separate, nested
  ``cowrie.command.input`` event, which then follows these same rules, and the outer line has no failed event of its
  own (lab B8, B9, B11);
* ``wrapper``: after ``sudo`` or ``busybox``, which run the target themselves; no Cowrie event is logged (lab B12,
  B13); the only evidence of suppression is the lab's terminal-output verdict.

Known limitation: commands inside a script file are not modelled. Personas do run script files (the payload step,
for example ``./a.sh``); such a line is not an egress name, so its class is ``stock`` under every profile. Cowrie
would suppress an egress command inside the script under ``SAFE_BASELINE`` and log each script line as a nested
input (lab B10), but a persona's payload has no defined contents, so nothing inside it is classified.
The name sets are restated here because this package cannot import the Cowrie extension; a test (V1) asserts they equal ``cowrie/extension/cdpcontrol_core.py``'s pinned
``PINNED_SAFE_BASELINE_DENY`` and ``PROFILE_G_TEMPLATES``, and that the classes match the lab outputs.
The layer models response *classes*, not full Cowrie output (spec §7.6).
"""
from __future__ import annotations

import re
from typing import List, Tuple

MECHANICAL_ID = "cdp-mechanical-v1"
STOCK, EGRESS_NOT_FOUND, TEMPLATE = "stock", "egress_not_found", "template"
CLASSES = (STOCK, EGRESS_NOT_FOUND, TEMPLATE)
EGRESS_NAMES = frozenset({
    "wget", "/usr/bin/wget", "dget", "/usr/bin/dget", "curl", "/usr/bin/curl", "tftp", "/usr/bin/tftp",
    "ftpget", "/usr/bin/ftpget", "nc", "/bin/nc", "/usr/bin/nc", "netcat", "/bin/netcat"})
TEMPLATE_COMMANDS = {"uptime": ("uptime", "/usr/bin/uptime"), "w": ("w", "/usr/bin/w"), "last": ("last", "/usr/bin/last"),
                     "dmesg": ("dmesg", "/bin/dmesg"), "lscpu": ("lscpu", "/usr/bin/lscpu"),
                     "nproc": ("nproc", "/usr/bin/nproc")}
TEMPLATE_NAMES = frozenset(n for names in TEMPLATE_COMMANDS.values() for n in names)
_SPLIT = re.compile(r"\s*(?:&&|\|\||;|\||&)\s*")
_SUBST = re.compile(r"\$\(([^()]*)\)|`([^`]*)`")
_SHELL_C = re.compile(r"^(?:/bin/|/usr/bin/)?(?:bash|sh)\s+-c\s+(?:\"([^\"]*)\"|'([^']*)'|(\S+))\s*$")
_WRAPPERS = ("exec", "sudo", "busybox", "/bin/busybox")
_PROGRAM_WRAPPERS = ("sudo", "busybox", "/bin/busybox")     # run the target themselves (lab B12, B13)
_SEVERITY = {STOCK: 0, TEMPLATE: 1, EGRESS_NOT_FOUND: 2}
SHELL, SHELL_C, WRAPPER = "shell", "shell_c", "wrapper"
ROUTES = (SHELL, SHELL_C, WRAPPER)
_ROUTE_RANK = {SHELL: 0, SHELL_C: 1, WRAPPER: 2}


def _walk(command_line: str, route: str) -> List[Tuple[str, str]]:
    """(segment, route) pairs in execution order; the single parser behind ``segments`` and ``routes``."""
    out: List[Tuple[str, str]] = []
    for m in _SUBST.finditer(command_line):                    # substitutions execute first
        out.extend(_walk(m.group(1) if m.group(1) is not None else m.group(2), route))
    for part in _SPLIT.split(_SUBST.sub(" ", command_line)):
        part = part.strip()
        r = route
        while part.split(" ", 1)[0] in _WRAPPERS and " " in part:
            if part.split(" ", 1)[0] in _PROGRAM_WRAPPERS:
                r = max(r, WRAPPER, key=_ROUTE_RANK.__getitem__)
            part = part.split(" ", 1)[1].strip()
        m = _SHELL_C.match(part)
        if m:
            out.extend(_walk(next(g for g in m.groups() if g is not None), max(r, SHELL_C, key=_ROUTE_RANK.__getitem__)))
        elif part:
            out.append((part, r))
    return out


def segments(command_line: str) -> Tuple[str, ...]:
    return tuple(seg for seg, _ in _walk(command_line, SHELL))


def routes(command_line: str) -> Tuple[Tuple[str, str], ...]:
    """(segment, route) for every segment, in the order of ``segments`` (V5 only)."""
    return tuple(_walk(command_line, SHELL))


def shell_c_arguments(command_line: str) -> Tuple[str, ...]:
    """The arguments of top-level ``sh -c``/``bash -c`` parts, which Cowrie logs as nested inputs (V5 only)."""
    out = []
    for part in _SPLIT.split(_SUBST.sub(" ", command_line)):
        part = part.strip()
        while part.split(" ", 1)[0] in _WRAPPERS and " " in part:
            part = part.split(" ", 1)[1].strip()
        m = _SHELL_C.match(part)
        if m:
            out.append(next(g for g in m.groups() if g is not None))
    return tuple(out)


def command_name(segment: str) -> str:
    return segment.split()[0] if segment.split() else ""


def segment_class(name: str, profile: str) -> str:
    if profile == "SAFE_BASELINE" and name in EGRESS_NAMES:
        return EGRESS_NOT_FOUND
    if profile == "PROFILE_G" and name in TEMPLATE_NAMES:
        return TEMPLATE
    return STOCK


def response_classes(command_line: str, profile: str) -> Tuple[str, ...]:
    """One class per shell segment of the command line."""
    return tuple(segment_class(command_name(s), profile) for s in segments(command_line))


def response_class(command_line: str, profile: str) -> str:
    """The line's class: ``egress_not_found`` if any segment is suppressed, else ``template`` if any segment
    is answered by a template, else ``stock``."""
    classes = response_classes(command_line, profile) or (STOCK,)
    return max(classes, key=_SEVERITY.__getitem__)


def failed_event_expected(command_line: str, profile: str) -> bool:
    """V5 only: whether Cowrie logs ``cowrie.command.failed`` on this input itself, i.e. a suppressed segment is
    resolved by Cowrie's own shell (route ``shell``)."""
    return any(r == SHELL and segment_class(command_name(seg), profile) == EGRESS_NOT_FOUND
               for seg, r in _walk(command_line, SHELL))


def describe() -> dict:
    return {"id": MECHANICAL_ID, "classes": list(CLASSES), "egress_names": sorted(EGRESS_NAMES),
            "template_names": sorted(TEMPLATE_NAMES), "split_operators": [";", "&&", "||", "|", "&"],
            "also": ["$(...) and backtick substitutions run first", "exec/sudo/busybox CMD runs CMD",
                     "bash -c/sh -c run their argument", "nohup and env never run their argument (stock)"],
            "egress_not_found_meaning": "the egress program does not run; the visible message depends on the route "
                                        "(shell: command not found; busybox: applet not found; sudo: its usage error)",
            "routes_v5_only": {"shell": "resolved by Cowrie's shell; cowrie.command.failed on this input",
                               "shell_c": "inside sh -c/bash -c; Cowrie logs the argument as a nested input event",
                               "wrapper": "after sudo/busybox; no Cowrie event (lab terminal-output verdict only)"},
            "limitation": "commands inside script files are not modelled (personas run payload scripts, class stock)",
            "category": "E", "source": "D-130; Phase 13 lab (reports/phase13/cowrie_lab_sessions.json, B1-B14, L3.G)"}
