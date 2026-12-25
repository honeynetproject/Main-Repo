"""Session filters for the Sessions screen (D-431). Standard library only.

The filters combine (all that are set must hold) with the status tabs. They run in the dashboard on the sessions the read
API returns; the API is not changed and is asked for nothing new:

* attack type: a project label in the session's newest classification (``/api/v1/predictions``) or in the technique
  rules' labels (``/api/v1/detections``); "Not classified" means neither side has a label for it;
* duration: first to last event, as the list shows it;
* commands: the session's command count, at least and at most;
* date: the start day in UTC, from and to (both included);
* technique: an ATT&CK technique ID the rules found (the link from the Techniques screen).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from typing import Optional

from dashboard import format as fmt

LABELS = ("Defense Evasion", "Discovery", "Execution", "Harmless", "Impact", "Other", "Persistence")
UNCLASSIFIED = "unclassified"
DURATIONS = (("lt1m", "Under 1 minute", 0, 60), ("1to5m", "1 to 5 minutes", 60, 300),
             ("5to20m", "5 to 20 minutes", 300, 1200), ("gt20m", "20 minutes or more", 1200, None))
TECHNIQUE_RE = re.compile(r"^T\d{4}(?:\.\d{3})?$")
KEYS = ("type", "duration", "cmin", "cmax", "from", "to", "technique")
MAX_COMMANDS = 1_000_000


@dataclass
class Filters:
    type: Optional[str] = None
    duration: Optional[str] = None
    cmin: Optional[int] = None
    cmax: Optional[int] = None
    start: Optional[date] = None
    end: Optional[date] = None
    technique: Optional[str] = None
    problems: list = field(default_factory=list)

    @property
    def active(self) -> bool:
        return any(v is not None for v in (self.type, self.duration, self.cmin, self.cmax, self.start, self.end, self.technique))

    def args(self) -> dict:
        """The filters as query arguments (what the form sends), without the ones not set."""
        out = {"type": self.type, "duration": self.duration, "cmin": self.cmin, "cmax": self.cmax,
               "from": self.start.isoformat() if self.start else None, "to": self.end.isoformat() if self.end else None,
               "technique": self.technique}
        return {k: str(v) for k, v in out.items() if v is not None}


def _count(text: str, what: str, problems: list) -> Optional[int]:
    if not text:
        return None
    if not text.strip().isdigit() or int(text) > MAX_COMMANDS:
        problems.append(f"{what} must be a whole number from 0 to {MAX_COMMANDS:,}; it is ignored.")
        return None
    return int(text)


def _day(text: str, what: str, problems: list) -> Optional[date]:
    if not text:
        return None
    try:
        return date.fromisoformat(text.strip())
    except ValueError:
        problems.append(f"{what} must be a date (YYYY-MM-DD); it is ignored.")
        return None


def parse(args) -> Filters:
    """The filters in ``args`` (a mapping of query arguments). Values that are not understood are ignored and listed in
    ``problems``, so a bad bookmark shows every session with a note instead of failing."""
    problems: list = []
    kind = args.get("type") or None
    if kind not in (None, UNCLASSIFIED) + LABELS:
        problems.append("That attack type is not known; it is ignored.")
        kind = None
    dur = args.get("duration") or None
    if dur not in (None,) + tuple(k for k, *_ in DURATIONS):
        problems.append("That duration is not known; it is ignored.")
        dur = None
    cmin, cmax = _count(args.get("cmin", ""), "At least", problems), _count(args.get("cmax", ""), "At most", problems)
    if cmin is not None and cmax is not None and cmin > cmax:
        problems.append("At least is more than at most, so the two were swapped.")
        cmin, cmax = cmax, cmin
    start, end = _day(args.get("from", ""), "From", problems), _day(args.get("to", ""), "To", problems)
    if start and end and start > end:
        problems.append("From is after To, so the two were swapped.")
        start, end = end, start
    tech = (args.get("technique") or "").strip().upper() or None
    if tech and not TECHNIQUE_RE.match(tech):
        problems.append("That technique ID is not valid (T1234 or T1234.001); it is ignored.")
        tech = None
    return Filters(kind, dur, cmin, cmax, start, end, tech, problems)


def duration_of(s: dict) -> Optional[float]:
    return fmt.seconds_between(s.get("started_at"), s.get("ended_at") or s.get("last_activity_at"))


def apply(sessions: list, f: Filters, model_labels: dict, rule_labels: dict, techniques: dict) -> list:
    """The sessions (in their order) that pass every filter that is set. ``model_labels``, ``rule_labels`` and
    ``techniques`` map a session ID to its labels and technique IDs; a session missing from them has none."""
    lo_hi = next(((lo, hi) for k, _, lo, hi in DURATIONS if k == f.duration), None)
    out = []
    for s in sessions:
        sid = s.get("session_id")
        if f.type:
            labels = set(model_labels.get(sid) or ()) | set(rule_labels.get(sid) or ())
            if (f.type == UNCLASSIFIED and labels) or (f.type != UNCLASSIFIED and f.type not in labels):
                continue
        if lo_hi:
            d = duration_of(s)
            if d is None or d < lo_hi[0] or (lo_hi[1] is not None and d >= lo_hi[1]):
                continue
        n = s.get("command_count") or 0
        if (f.cmin is not None and n < f.cmin) or (f.cmax is not None and n > f.cmax):
            continue
        if f.start or f.end:
            t = fmt.parse_time(s.get("started_at"))
            if t is None or (f.start and t.date() < f.start) or (f.end and t.date() > f.end):
                continue
        if f.technique and f.technique not in (techniques.get(sid) or ()):
            continue
        out.append(s)
    return out


def chips(f: Filters) -> list:
    """One removable tag per filter that is set: (text, the query arguments without it)."""
    args = f.args()
    names = {k: t for k, t, *_ in DURATIONS}
    text = {"type": lambda v: "Attack type: " + ("not classified" if v == UNCLASSIFIED else v),
            "duration": lambda v: "Duration: " + names.get(v, v).lower(),
            "cmin": lambda v: f"At least {v} command{'' if v == '1' else 's'}",
            "cmax": lambda v: f"At most {v} command{'' if v == '1' else 's'}",
            "from": lambda v: f"From {v}", "to": lambda v: f"To {v}", "technique": lambda v: f"Technique {v}"}
    return [(text[k](v), {kk: vv for kk, vv in args.items() if kk != k}) for k, v in args.items()]
