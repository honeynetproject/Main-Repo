"""The Statistics screen's numbers (D-432). Standard library only; every value is counted from what the read API
returns (``/api/v1/sessions``, ``/api/v1/predictions``, ``/api/v1/detections``) and nothing is estimated.

The window is the newest sessions the API returns at most (``WINDOW``, the API's own limit); the screen says how many
that is and how many sessions the store holds in all. Model labels are known only for sessions among the newest
classifications the API returns, and the screen says for how many.
"""
from __future__ import annotations

from collections import Counter
from datetime import timedelta
from typing import Optional

from dashboard import attack, filters, format as fmt

WINDOW = 1000                    # the read API's maximum ``limit`` (ai_core/api/server.py MAX_LIMIT)
COMMAND_BINS = ((0, 0, "0"), (1, 4, "1-4"), (5, 14, "5-14"), (15, 29, "15-29"), (30, 59, "30-59"), (60, None, "60+"))
DURATION_BINS = ((0, 10, "<10 s"), (10, 60, "10-59 s"), (60, 300, "1-5 min"), (300, 1200, "5-20 min"), (1200, None, "20+ min"))
OUTCOMES = (("active", "Active"), ("closed", "Closed"), ("timed_out", "Timed out"), ("contained", "Contained"))
SEVERITY_TEXT = (("critical", "Critical"), ("high", "High"), ("medium", "Medium"), ("low", "Low"), (None, "No finding"))


def median(values) -> Optional[float]:
    v = sorted(values)
    if not v:
        return None
    mid = len(v) // 2
    return v[mid] if len(v) % 2 else (v[mid - 1] + v[mid]) / 2


def share(part: int, whole: int) -> str:
    """'42 of 120 (35 %)'; whole numbers only."""
    return f"{part:,} of {whole:,}" + (f" ({round(100 * part / whole)} %)" if whole else "")


def _bin(value, bins, inclusive: bool) -> Optional[str]:
    """The label of the bin ``value`` falls in; ``inclusive``: the upper bound belongs to the bin (whole counts)."""
    for lo, hi, label in bins:
        if value >= lo and (hi is None or (value <= hi if inclusive else value < hi)):
            return label
    return None


def heat(sessions: list, now) -> dict:
    """Sessions started per hour of each of the last seven days (UTC), oldest day first: the 3D and the flat view."""
    today = now.date()
    days = [today - timedelta(days=6 - i) for i in range(7)]
    index = {d: i for i, d in enumerate(days)}
    grid = [[0] * 24 for _ in days]
    for s in sessions:
        t = fmt.parse_time(s.get("started_at"))
        if t is not None and t.date() in index:
            grid[index[t.date()]][t.hour] += 1
    return {"kind": "heat", "rows": [d.strftime("%a %d").replace(" 0", " ") for d in days],
            "cols": [f"{h:02d}" for h in range(24)], "values": grid, "max": max((max(r) for r in grid), default=0),
            "total": sum(map(sum, grid)), "first": days[0].isoformat(), "last": days[-1].isoformat()}


def per_day(sessions: list, now, days: int = 14) -> list:
    today = now.date()
    counts = Counter(t.date() for t in (fmt.parse_time(s.get("started_at")) for s in sessions) if t is not None)
    return [((today - timedelta(days=days - 1 - i)).strftime("%b %d").replace(" 0", " "), counts.get(today - timedelta(days=days - 1 - i), 0))
            for i in range(days)]


def build(sessions: list, predictions: list, detections: Optional[dict], now, total=None) -> dict:
    ids = [s.get("session_id") for s in sessions]
    inside = set(ids)
    n = len(sessions)
    durations = [d for d in (filters.duration_of(s) for s in sessions) if d is not None and d >= 0]
    commands = [s.get("command_count") or 0 for s in sessions]
    latest = {sid: p for sid, p in fmt.latest_predictions(predictions).items() if sid in inside}
    model = Counter(label for p in latest.values() for label in p.get("predicted_labels") or ())
    items = [i for i in (detections or {}).get("items") or () if i.get("session_id") in inside]
    rules = Counter(label for i in items for label in i.get("labels") or ())
    severities = Counter(i.get("highest_severity") for i in items)
    severe = severities.get("high", 0) + severities.get("critical", 0)
    statuses = Counter(s.get("status") for s in sessions)
    cmd_bins = Counter(_bin(c, COMMAND_BINS, True) for c in commands)
    dur_bins = Counter(_bin(d, DURATION_BINS, False) for d in durations)
    med_d, med_c = median(durations), median(commands)
    figures = [("Sessions in view", f"{n:,}" + (f" of {total:,}" if total and total > n else "")),
               ("Median length", fmt.duration_text(med_d) if med_d is not None else "n/a"),
               ("Median commands", f"{med_c:g}" if med_c is not None else "n/a"),
               ("Typed a command", share(sum(1 for c in commands if c), n)),
               ("High or critical finding", share(severe, len(items)) if detections is not None else "needs the updated AI Core"),
               ("Classified by the model", share(len(latest), n))]
    label_top = max(list(model.values()) + list(rules.values()) + [0]) or 1
    tables = [("Sessions started per day", [{"Day": d, "Sessions": c} for d, c in per_day(sessions, now)]),
              ("Commands per session", [{"Commands": label, "Sessions": cmd_bins.get(label, 0)} for *_, label in COMMAND_BINS]),
              ("Session length", [{"Length": label, "Sessions": dur_bins.get(label, 0)} for *_, label in DURATION_BINS]),
              ("Attack labels", [{"Label": label, "Model": model.get(label, 0), "Technique rules": rules.get(label, 0)}
                                 for label in filters.LABELS if model.get(label) or rules.get(label)]),
              ("Outcome", [{"Outcome": text, "Sessions": statuses.get(k, 0)} for k, text in OUTCOMES]),
              ("Most severe finding", [{"Severity": text, "Sessions": severities.get(k, 0)} for k, text in SEVERITY_TEXT])]
    return {
        "n": n, "total": total, "capped": n >= WINDOW,
        "span": _span(sessions),
        "figures": figures,
        "heat": heat(sessions, now),
        "per_day": per_day(sessions, now),
        "model_labels": [{"Label": k, "Sessions": v} for k, v in sorted(model.items(), key=lambda kv: (-kv[1], kv[0]))],
        "rule_labels": [{"Label": k, "Sessions": v} for k, v in sorted(rules.items(), key=lambda kv: (-kv[1], kv[0]))],
        "label_top": label_top, "classified": len(latest), "rules_scanned": len(items),
        "commands_hist": [(label, cmd_bins.get(label, 0)) for *_, label in COMMAND_BINS],
        "duration_hist": [(label, dur_bins.get(label, 0)) for *_, label in DURATION_BINS],
        "outcomes": [{"Outcome": text, "Sessions": statuses.get(k, 0), "key": k} for k, text in OUTCOMES],
        "severity": [{"Severity": text, "Sessions": severities.get(k, 0), "kind": attack.SEVERITY_KIND.get(k, "neutral")}
                     for k, text in SEVERITY_TEXT],
        "detections_available": detections is not None,
        "tables": tables,
    }


def _span(sessions: list) -> str:
    stamps = sorted(t for t in (fmt.parse_time(s.get("started_at")) for s in sessions) if t)
    if not stamps:
        return ""
    return f"Started {fmt.when_text(stamps[0].isoformat())} to {fmt.when_text(stamps[-1].isoformat())} UTC"
