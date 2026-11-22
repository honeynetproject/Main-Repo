"""Phase 11 v2: feature derivations of ``cdp-adaptive-state-v1`` from stored rows (RL_ADAPTIVE_AGENT §2, D-221, D-252).

Inputs: the Phase 7 ``events`` rows of ONE session (dicts with the events-table columns) ordered by
``(timestamp_us, file_seq, byte_offset_start)``, the latest classification result (a v1.1 dict, or None), the
controller-confirmed active profile, and the session's ``FeatureMemory`` from its previous decision. Event time is
used throughout, so a replay derives the same values. A command is a ``cowrie.command.input`` row that is not blank.

Reused unchanged, by import (D-251): ``cdp-behavior-v1`` (risk, and the history, crontab, authorized-keys and
password-change indicators) and ``cdp-cmdtype-v1`` (command types for the reaction feature). The provisional rules of
D-252, as amended by D-255, are listed in ``STAGE_RULES``. B-RM-001 (any ``rm`` token) still makes risk RISKY but no
longer moves stage (D-255). Derivation records hold counts, rule IDs and reason codes, never command text.
"""
from __future__ import annotations

import re
import statistics
from collections import Counter
from dataclasses import dataclass
from typing import Mapping, Optional, Sequence, Tuple

from ai_core.observations.behavior import assess_behavior
from ai_core.rl.intent_reward import command_types
from ai_core.sessions.fullsession import build_full_session

from .actions import PROFILE_FAMILY
from .state import FEATURES

STAGES = dict(FEATURES)["stage"]
EV_COMMAND = "cowrie.command.input"
EV_LOGIN = "cowrie.login.success"
EV_CLOSED = "cowrie.session.closed"
EV_UPLOAD = "cowrie.session.file_upload"
EV_EXEC_SIMULATED = "cdp.deception.exec_simulated"
ENGAGEMENT_EVENTS = ("cdp.deception.decoy_access", "cdp.deception.lure_followed", "cdp.deception.download_simulated",
                     EV_EXEC_SIMULATED)
POST_LABELS = frozenset({"Execution", "Impact", "Persistence", "Defense Evasion"})
USABLE_STATUSES = ("ok", "degraded")
EGRESS_TYPES = ("wget", "dget", "curl", "tftp", "ftpget", "nc", "netcat")   # the egress deny set's command names
DESTRUCTIVE_INDICATORS = frozenset({"B-PW-001"})       # D-255: password change; rm counts only via S-PO-IMPACT below
AUTOMATED_MEDIAN_GAP_US = 1_000_000
AUTOMATED_SAME_SECOND = 3
TEMPO_MIN_COMMANDS = 3

_WRITABLE = r"(?:\./|/tmp/|/var/tmp/|/dev/shm/|/run/|/var/run/|/root/|/home/|~/)"
_SYSDIRS = r"(?:bin|boot|etc|lib|lib64|root|sbin|sys|usr|var|proc|dev|home)"
_RAW = {   # applied to each command's raw text; the match itself is never stored
    "S-PL-DROP": re.compile(r"\b(?:echo|printf)\b[^\n]*\\x[0-9a-fA-F]{2}|\bbase64\b[^;|&\n]*\s(?:-d|--decode)\b"),
    "S-PL-CHMODX": re.compile(r"\bchmod\b[^;|&\n]*?(?:\+[rw]*x|\s0?[1357][0-7]{2}\b)"),
    "S-PO-EXEC": re.compile(r"(?:^|[;&|])\s*(?:(?:nohup|sh|bash)\s+)?" + _WRITABLE + r"\S"),
    "S-PO-RCFILE": re.compile(r">>?\s*\S*(?:\.bashrc|\.profile|rc\.local)\b"),
    # D-255: rm of shell history or of /var/log (same command only)
    "S-PO-EVASION": re.compile(r"\brm\b[^;|&\n]*?\s(?:\S*/)?\.(?:bash_|zsh_|sh_)?history\b"
                               r"|\brm\b[^;|&\n]*?\s/var/log\b"),
    # D-255: system-wide destruction, after the Phase 10 labeller's IMP-02 (scripts/prefix_gt/prefix_labeler.py),
    # widened to /<dir>/*, -R and split flags: recursive rm of / or a top-level system dir, mkfs, dd to a disk,
    # shred of a device, a fork bomb, kill -9 -1
    "S-PO-IMPACT": re.compile(r"\brm\s+(?:--?[\w-]+\s+)*?(?:-[A-Za-z]*[rR][A-Za-z]*|--recursive)\s+(?:--?[\w-]+\s+)*"
                              r"/" + _SYSDIRS + r"?/?\*?(?=[\s;|&]|$)"
                              r"|\bmkfs\b|\bdd\s+if=\S+\s+of=/dev/[sh]d|\bshred\b\s+/dev/|:\(\)\s*\{\s*:\s*\|\s*:"
                              r"|\bkill\s+-9\s+-1\b"),
}
STAGE_RULES = {
    "S-PL-EGRESS": ("PAYLOAD", "a command of an egress class (any path variant)"),
    "S-PL-TRANSFER": ("PAYLOAD", "scp or sftp, or a cowrie.session.file_upload event"),
    "S-PL-DROP": ("PAYLOAD", "a binary or encoded drop (echo/printf with \\xNN, base64 decode)"),
    "S-PL-CHMODX": ("PAYLOAD", "chmod that makes a file executable"),
    "S-PO-EXEC": ("POST", "execution of a file in a writable directory"),
    "S-PO-PERSIST": ("POST", "persistence: crontab edit, authorized keys, systemctl enable, rc files, useradd"),
    "S-PO-RCFILE": ("POST", "persistence: a redirect into .bashrc, .profile or rc.local"),
    "S-PO-EVASION": ("POST", "defense evasion: history tampering, rm of shell history or /var/log, chattr, pkill/killall"),
    "S-PO-IMPACT": ("POST", "impact: password change (B-PW-001) or system-wide destruction (D-255)"),
    "S-PO-EXECSIM": ("POST", "a cdp.deception.exec_simulated event"),
    "S-PO-LABEL": ("POST", "a usable classification with Execution, Impact, Persistence or Defense Evasion"),
}


@dataclass(frozen=True)
class FeatureMemory:
    """What a session's next decision needs from this one: the stage floor and the command count."""
    stage: str = "RECON"
    commands: int = 0


def commands_of(events: Sequence[Mapping]) -> list:
    return [e for e in events if e.get("source_event_type") == EV_COMMAND and e.get("is_command_input")
            and isinstance(e.get("command"), str) and e["command"].strip()]


def _has_path(tokens, *names) -> bool:
    return any(t == n or t.endswith("/" + n) for t in tokens for n in names)


def _has_seq(tokens, *seq) -> bool:
    n = len(seq)
    return any(tuple(tokens[i:i + n]) == seq for i in range(len(tokens) - n + 1))


def stage_rules(events, commands, tokens, behavior_ids, classification) -> set:
    types = {e.get("source_event_type") for e in events}
    hits = {rid for rid, rx in _RAW.items() if any(rx.search(c["command"]) for c in commands)}
    if _has_path(tokens, *EGRESS_TYPES):
        hits.add("S-PL-EGRESS")
    if _has_path(tokens, "scp", "sftp") or EV_UPLOAD in types:
        hits.add("S-PL-TRANSFER")
    if ({"B-PE-001", "B-PE-002"} & behavior_ids or _has_seq(tokens, "systemctl", "enable")
            or _has_path(tokens, "rc.local", "update-rc.d", "useradd", "adduser")
            or any(t.startswith("/etc/init.d/") for t in tokens)):
        hits.add("S-PO-PERSIST")
    if "B-HI-001" in behavior_ids or _has_path(tokens, "chattr", "pkill", "killall"):
        hits.add("S-PO-EVASION")
    if DESTRUCTIVE_INDICATORS & behavior_ids:
        hits.add("S-PO-IMPACT")
    if EV_EXEC_SIMULATED in types:
        hits.add("S-PO-EXECSIM")
    if (classification and classification.get("status") in USABLE_STATUSES
            and POST_LABELS & set(classification.get("predicted_labels") or ())):
        hits.add("S-PO-LABEL")
    return hits


def tempo(commands) -> Tuple[str, dict]:
    ts = sorted(c["timestamp_us"] for c in commands if isinstance(c.get("timestamp_us"), int))
    rec = {"commands": len(ts)}
    if len(ts) < TEMPO_MIN_COMMANDS:
        return "UNKNOWN", {**rec, "reasons": ["T-FEW-COMMANDS"]}
    median_gap = statistics.median(b - a for a, b in zip(ts, ts[1:]))
    per_second = max(Counter(t // 1_000_000 for t in ts).values())
    rec.update(median_gap_ms=round(median_gap / 1000, 3), max_commands_in_one_second=per_second)
    reasons = (["T-MEDIAN-GAP-UNDER-1S"] if median_gap < AUTOMATED_MEDIAN_GAP_US else []) + \
              (["T-3-IN-ONE-SECOND"] if per_second >= AUTOMATED_SAME_SECOND else [])
    return ("AUTOMATED_LIKE" if reasons else "INTERACTIVE_LIKE"), {**rec, "reasons": reasons or ["T-INTERACTIVE"]}


def last_reaction(commands, previous_count: int, opening: bool) -> Tuple[str, dict]:
    new = commands[previous_count:]
    rec = {"commands_since_previous_decision": 0 if opening else len(new)}
    if opening or not new:
        return "NONE", {**rec, "reasons": ["R-OPENING" if opening else "R-NO-COMMANDS"]}
    seen = {t for c in commands[:previous_count] for t in command_types(c["command"])}
    fresh = {t for c in new for t in command_types(c["command"])} - seen
    rec["new_command_types"] = len(fresh)
    return ("PROGRESSED", {**rec, "reasons": ["R-NEW-COMMAND-TYPE"]}) if fresh else \
           ("REPEATED_OR_RETRIED", {**rec, "reasons": ["R-NO-NEW-COMMAND-TYPE"]})


def profile_family(confirmed_profile: Optional[str]) -> str:
    """From the controller-confirmed active profile only; no entry behaves as PROFILE_A (BASELINE)."""
    if confirmed_profile is None:
        return "BASELINE"
    if confirmed_profile not in PROFILE_FAMILY:
        raise ValueError(f"unknown confirmed profile {confirmed_profile!r}")
    return PROFILE_FAMILY[confirmed_profile]


def derive(events: Sequence[Mapping], *, confirmed_profile: Optional[str] = None,
           classification: Optional[Mapping] = None, memory: Optional[FeatureMemory] = None,
           opening: bool = False) -> Tuple[dict, dict, FeatureMemory]:
    """Feature values, their derivation record and the memory for the session's next decision."""
    memory = memory or FeatureMemory()
    commands = commands_of(events)
    text = build_full_session([c["command"] for c in commands])
    behavior = assess_behavior(text)
    behavior_ids = {m.indicator_id for m in behavior.matches}
    rules = stage_rules(events, commands, text.split(" "), behavior_ids, classification)
    derived = max([STAGES.index(STAGE_RULES[r][0]) for r in rules] or [0])
    stage = STAGES[max(derived, STAGES.index(memory.stage))]          # monotone non-decreasing within a session
    tempo_value, tempo_rec = tempo(commands)
    reaction, reaction_rec = last_reaction(commands, memory.commands, opening)
    engaged_counts = {ev: sum(1 for e in events if e.get("source_event_type") == ev) for ev in ENGAGEMENT_EVENTS}
    values = {"stage": stage, "tempo": tempo_value, "last_reaction": reaction,
              "engaged": "YES" if any(engaged_counts.values()) else "NO",
              "profile_family": profile_family(confirmed_profile), "risk": behavior.risk.value}
    derivation = {
        "stage": {"rules": sorted(rules), "derived": STAGES[derived], "previous": memory.stage,
                  "reasons": ["S-KEPT-PREVIOUS"] if STAGES.index(memory.stage) > derived else ["S-DERIVED"]},
        "tempo": tempo_rec,
        "last_reaction": reaction_rec,
        "engaged": {"events": {k.rsplit(".", 1)[1]: v for k, v in engaged_counts.items()}},
        "profile_family": {"confirmed_profile": confirmed_profile},
        "risk": {"ruleset": behavior.ruleset, "indicators": sorted(behavior_ids)},
    }
    return values, derivation, FeatureMemory(stage=stage, commands=len(commands))
