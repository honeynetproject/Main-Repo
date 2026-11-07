"""Phase 9: deterministic rule-based fallback.

Rules inspect ONLY the section0-v1 session text (the same text the model receives): tokens
separated by single spaces, already cleaned by Phase 7 (``ai_core.sessions.fullsession``).
Every rule is a fixed list of literal patterns; matching is plain substring search on the
space-padded text, so it is O(len(text)) per pattern, uses no regular expressions and cannot
backtrack. Rules never execute anything, never touch the network or the filesystem.

Semantics (docs/CLASSIFICATION_RULES.md):
* each rule supports exactly one label; all matching rules contribute (multi-label union);
* no rule suppresses another; evidence is returned sorted by rule id;
* there is no rule for Harmless: finding no indicator is not evidence of harmlessness;
* "matched" evidence is the rule's own pattern, never raw input.

Every rule in RULES was selected with scripts/phase9/rule_evidence.py; the measured precision and
support are in docs/phases/evidence/phase9_rule_evidence.json.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from typing import Iterable, Tuple

from ai_core.sessions.fullsession import clean_full_session

from .contract import LABELS
from .result import RuleEvidence

RULESET_NAME = "cdp-rules-v1"
KINDS = ("token", "prefix", "sequence", "substring")
MAX_PATTERN_LEN = 64
_RULE_ID = re.compile(r"^R-[A-Z]{2,4}-[0-9]{3}$")


class RuleSetError(ValueError):
    """The rule table is malformed; the fallback must not claim readiness."""


@dataclass(frozen=True)
class Rule:
    rule_id: str
    version: int
    label: str
    kind: str                    # token | prefix | sequence | substring
    patterns: Tuple[str, ...]    # literal patterns in section0-v1 (cleaned) form
    description: str
    technique: str               # ATT&CK reference or dataset-labelling note

    def needles(self) -> Tuple[str, ...]:
        """What is searched for in the space-padded text."""
        if self.kind in ("token", "sequence"):
            return tuple(f" {p} " for p in self.patterns)      # whole token(s), single-space separated
        if self.kind == "prefix":
            return tuple(f" {p}" for p in self.patterns)       # a token starting with p
        return self.patterns                                   # substring of any token

    def first_match(self, padded: str):
        for pattern, needle in zip(self.patterns, self.needles()):
            if needle in padded:
                return pattern
        return None

    def canonical(self) -> dict:
        return {"rule_id": self.rule_id, "version": self.version, "label": self.label, "kind": self.kind,
                "patterns": list(self.patterns)}


def _is_clean_token(tok: str) -> bool:
    return clean_full_session(tok) == [tok]


def validate_rules(rules: Iterable[Rule]) -> Tuple[Rule, ...]:
    rules = tuple(rules)
    if not rules:
        raise RuleSetError("empty rule set")
    seen = set()
    for r in rules:
        if not isinstance(r, Rule):
            raise RuleSetError(f"not a Rule: {type(r).__name__}")
        if not _RULE_ID.match(r.rule_id) or r.rule_id in seen:
            raise RuleSetError(f"invalid or duplicate rule id {r.rule_id!r}")
        seen.add(r.rule_id)
        if not (isinstance(r.version, int) and not isinstance(r.version, bool) and r.version >= 1):
            raise RuleSetError(f"{r.rule_id}: version must be an int >= 1")
        if r.label not in LABELS or r.label == "Harmless":
            raise RuleSetError(f"{r.rule_id}: label must be a non-Harmless project label")
        if r.kind not in KINDS:
            raise RuleSetError(f"{r.rule_id}: unknown kind {r.kind!r}")
        if not r.patterns or not isinstance(r.patterns, tuple):
            raise RuleSetError(f"{r.rule_id}: patterns must be a non-empty tuple")
        for p in r.patterns:
            if not isinstance(p, str) or not 1 <= len(p) <= MAX_PATTERN_LEN:
                raise RuleSetError(f"{r.rule_id}: pattern length must be 1..{MAX_PATTERN_LEN}")
            toks = p.split(" ")
            if r.kind == "sequence":
                ok = len(toks) >= 2 and all(_is_clean_token(t) for t in toks)
            elif r.kind == "token":
                ok = len(toks) == 1 and _is_clean_token(p)
            else:   # prefix / substring: must be producible by the cleaner, no whitespace
                ok = len(toks) == 1 and p == "".join(ch for ch in p if ch.isalnum() or ch in "/=-.") \
                    and p.isascii() and "=" not in p
            if not ok:
                raise RuleSetError(f"{r.rule_id}: pattern {p!r} can never occur in section0-v1 text as a {r.kind}")
        if not (isinstance(r.description, str) and r.description and isinstance(r.technique, str) and r.technique):
            raise RuleSetError(f"{r.rule_id}: description and technique are required")
    return rules


def ruleset_version(rules: Iterable[Rule]) -> str:
    blob = json.dumps([r.canonical() for r in sorted(rules, key=lambda r: r.rule_id)],
                      sort_keys=True, separators=(",", ":")).encode()
    return f"{RULESET_NAME}@sha256:{hashlib.sha256(blob).hexdigest()[:16]}"


class RuleEngine:
    """Immutable, thread-safe. Construction validates the table (RuleSetError if malformed)."""

    def __init__(self, rules: Iterable[Rule]):
        self.rules = tuple(sorted(validate_rules(rules), key=lambda r: r.rule_id))
        self.version = ruleset_version(self.rules)

    @classmethod
    def default(cls) -> "RuleEngine":
        return cls(RULES)

    def evaluate(self, text: str) -> Tuple[RuleEvidence, ...]:
        """Evidence for every matching rule, sorted by rule id. Empty tuple = no rule evidence
        (which is NOT evidence that the session is harmless)."""
        if not isinstance(text, str):
            raise TypeError("text must be str")
        padded = f" {text} "
        out = []
        for r in self.rules:
            m = r.first_match(padded)
            if m is not None:
                out.append(RuleEvidence(rule_id=r.rule_id, rule_version=r.version, label=r.label, matched=m))
        return tuple(out)


# ---- the rule catalogue (docs/CLASSIFICATION_RULES.md) --------------------------------------
# Exactly the candidates selected by scripts/phase9/rule_evidence.py (non-TEST precision >= 0.95,
# support >= 50, behaviourally plausible). Change a rule => bump its version, re-run the script.
def _r(rule_id, label, kind, patterns, description, technique, version=1) -> Rule:
    return Rule(rule_id, version, label, kind, tuple(patterns), description, technique)


RULES: Tuple[Rule, ...] = (
    # Persistence
    _r("R-PER-001", "Persistence", "token", ["crontab"], "Reads or edits the cron table.",
       "T1053.003 Scheduled Task/Job: Cron"),
    _r("R-PER-002", "Persistence", "substring", [".ssh"], "References an .ssh directory (SSH key planting).",
       "T1098.004 Account Manipulation: SSH Authorized Keys"),
    _r("R-PER-003", "Persistence", "substring", ["authorizedkeys"],
       "References authorized_keys (cleaned form 'authorizedkeys').",
       "T1098.004 Account Manipulation: SSH Authorized Keys"),
    _r("R-PER-004", "Persistence", "token", ["chpasswd"], "Changes account passwords in batch.",
       "T1098 Account Manipulation"),
    _r("R-PER-005", "Persistence", "token", ["passwd"], "Runs passwd (account password change).",
       "T1098 Account Manipulation"),
    # Discovery
    _r("R-DIS-001", "Discovery", "token", ["uname"], "Queries kernel/OS information.",
       "T1082 System Information Discovery"),
    _r("R-DIS-002", "Discovery", "token", ["lscpu"], "Queries CPU information.", "T1082 System Information Discovery"),
    _r("R-DIS-003", "Discovery", "substring", ["/proc/cpuinfo"], "Reads /proc/cpuinfo.",
       "T1082 System Information Discovery"),
    _r("R-DIS-004", "Discovery", "token", ["free"], "Queries memory information.", "T1082 System Information Discovery"),
    _r("R-DIS-005", "Discovery", "token", ["nproc"], "Queries the CPU count.", "T1082 System Information Discovery"),
    _r("R-DIS-006", "Discovery", "token", ["whoami"], "Queries the current user.", "T1033 System Owner/User Discovery"),
    _r("R-DIS-007", "Discovery", "token", ["w"], "Runs w (logged-in users).", "T1033 System Owner/User Discovery"),
    _r("R-DIS-009", "Discovery", "token", ["ifconfig", "netstat"], "Queries network configuration/connections.",
       "T1016 / T1049 Network Configuration / Connections Discovery"),
    _r("R-DIS-010", "Discovery", "token", ["ps"], "Lists processes.", "T1057 Process Discovery"),
    _r("R-DIS-011", "Discovery", "token", ["top"], "Lists processes interactively.", "T1057 Process Discovery"),
    _r("R-DIS-012", "Discovery", "token", ["ls"], "Lists files and directories.", "T1083 File and Directory Discovery"),
    _r("R-DIS-014", "Discovery", "substring", ["/proc/mounts"], "Reads the mount table.",
       "T1082 System Information Discovery"),
    _r("R-DIS-015", "Discovery", "token", ["which"], "Checks whether a tool is installed.", "T1518 Software Discovery"),
    # Execution
    _r("R-EXE-001", "Execution", "token", ["chmod"],
       "Changes file mode (in this data: making a dropped file executable).",
       "Dataset labelling: Execution. ATT&CK also lists chmod under T1222.002 (Defense Evasion)"),
    _r("R-EXE-002", "Execution", "token", ["nohup"], "Starts a process detached from the session.",
       "T1059.004 Command and Scripting Interpreter: Unix Shell"),
    _r("R-EXE-003", "Execution", "prefix", ["./"], "Runs a file from the current directory.",
       "T1059.004 / T1204 Execution of a local file"),
    # Defense Evasion
    _r("R-DEF-001", "Defense Evasion", "token", ["chattr"], "Changes file attributes (e.g. immutable flag).",
       "T1222.002 File and Directory Permissions Modification: Linux"),
    _r("R-DEF-002", "Defense Evasion", "substring", ["/dev/shm"], "Works in the memory-backed /dev/shm directory.",
       "T1564.001 Hide Artifacts (staging outside persistent storage)"),
)
