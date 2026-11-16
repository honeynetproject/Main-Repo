"""Phase 11: behavioural-risk indicators, rule set ``cdp-behavior-v1`` (D-100 as amended by D-109).

The indicators read only the tokens of the Phase 7 ``section0-v1`` ``full_session`` text (tokens are
separated by single spaces and already cleaned, so ``_`` and ``+`` are gone and trailing digits are
stripped). Matching is token-based and case-sensitive; there is no substring matching:

* ``token``    - a whole token equals the pattern;
* ``path``     - a whole token equals the pattern or ends with ``/`` + pattern (``/usr/bin/wget``);
* ``sequence`` - consecutive whole tokens equal the pattern's tokens;
* ``unless_next`` - a ``path`` match that does not count when the next token is the given exception.

A match means the attacker *attempted* the behaviour inside Cowrie's emulated shell. It is never
evidence that anything on a real system was modified. Cowrie event types are deliberately not used:
download/upload event names are unverified for the pinned image (D-100, open item 3).

Evidence returned to callers is the rule's own pattern, never raw session text.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, Sequence, Tuple

from .features import BehavioralRisk

BEHAVIOR_RULESET = "cdp-behavior-v1"
KINDS = ("token", "path", "sequence", "unless_next")


@dataclass(frozen=True)
class Pattern:
    kind: str
    tokens: Tuple[str, ...]          # one token, or several for "sequence"
    exception: Optional[str] = None  # "unless_next" only: the next token that cancels the match

    def label(self) -> str:
        text = " ".join(self.tokens)
        return f"{text} (not followed by {self.exception})" if self.kind == "unless_next" else text


@dataclass(frozen=True)
class Indicator:
    indicator_id: str
    category: str
    description: str
    patterns: Tuple[Pattern, ...]


def _path(*names: str) -> Tuple[Pattern, ...]:
    return tuple(Pattern("path", (n,)) for n in names)


INDICATORS: Tuple[Indicator, ...] = (
    Indicator("B-DL-001", "download_transfer", "attempted download or transfer tool",
              _path("wget", "curl", "tftp", "ftpget", "scp")),
    Indicator("B-EX-001", "permission_change", "attempted file permission change", _path("chmod")),
    Indicator("B-RM-001", "file_deletion", "attempted file deletion", _path("rm")),
    Indicator("B-HI-001", "history_tampering", "attempted shell-history tampering",
              (Pattern("sequence", ("history", "-c")), Pattern("sequence", ("unset", "HISTFILE")),
               Pattern("sequence", ("export", "HISTFILE")))),
    Indicator("B-PE-001", "crontab_modification", "attempted crontab modification",
              (Pattern("unless_next", ("crontab",), exception="-l"),)),
    Indicator("B-PE-002", "ssh_authorized_keys", "SSH authorized-keys file referenced",
              _path(".ssh/authorizedkeys")),
    Indicator("B-PW-001", "password_change", "attempted password change",
              (Pattern("token", ("passwd",)), Pattern("path", ("chpasswd",)))),
)


@dataclass(frozen=True)
class BehaviorMatch:
    indicator_id: str
    pattern: str          # the rule's own pattern, never raw input


@dataclass(frozen=True)
class BehaviorAssessment:
    risk: BehavioralRisk
    matches: Tuple[BehaviorMatch, ...]
    ruleset: str = BEHAVIOR_RULESET

    def to_dict(self) -> dict:
        return {"ruleset": self.ruleset, "risk": self.risk.value, "attempted": True,
                "matches": [{"indicator_id": m.indicator_id, "pattern": m.pattern} for m in self.matches]}


def _path_match(token: str, name: str) -> bool:
    return token == name or token.endswith("/" + name)


def _pattern_matches(p: Pattern, tokens: Sequence[str]) -> bool:
    if p.kind == "token":
        return p.tokens[0] in tokens
    if p.kind == "path":
        return any(_path_match(t, p.tokens[0]) for t in tokens)
    if p.kind == "sequence":
        n = len(p.tokens)
        return any(tuple(tokens[i:i + n]) == p.tokens for i in range(len(tokens) - n + 1))
    if p.kind == "unless_next":
        for i, t in enumerate(tokens):
            if _path_match(t, p.tokens[0]) and (i + 1 >= len(tokens) or tokens[i + 1] != p.exception):
                return True
        return False
    raise ValueError(f"unknown pattern kind {p.kind!r}")


def assess_behavior(full_session: Optional[str]) -> BehaviorAssessment:
    """RISKY iff at least one indicator matches the section0-v1 tokens; otherwise SAFE.

    ``None`` or ``""`` (a session without commands) is SAFE with no matches."""
    if full_session is None:
        full_session = ""
    if not isinstance(full_session, str):
        raise TypeError("full_session must be a str or None")
    tokens = full_session.split(" ") if full_session else []
    matches = []
    for ind in INDICATORS:
        for p in ind.patterns:
            if _pattern_matches(p, tokens):
                matches.append(BehaviorMatch(ind.indicator_id, p.label()))
                break   # one piece of evidence per indicator is enough
    return BehaviorAssessment(BehavioralRisk.RISKY if matches else BehavioralRisk.SAFE, tuple(matches))
