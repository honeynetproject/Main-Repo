"""Phase 13A (D-146, spec §11.2): learning-rate and exploration schedules as pure functions.

* epsilon depends only on the global episode index: ``constant``, ``linear_decay`` or
  ``exponential_decay`` from ``start`` to ``end`` over ``decay_episodes`` episodes, then ``end``.
* alpha depends only on the visit count N(s, a) *before* the update: ``constant`` or
  ``visit_count`` with alpha = 1 / (1 + N)^omega.

Schedules are validated by ``config.validate_config``; the functions below assume valid input.
Changing alpha or epsilon is an amendment to D-102's constant epsilon for 13A training runs only.
"""
from __future__ import annotations

EPSILON_KINDS = ("constant", "linear_decay", "exponential_decay")
ALPHA_KINDS = ("constant", "visit_count")


def epsilon_at(schedule: dict, episode_index: int) -> float:
    kind = schedule["kind"]
    if kind == "constant":
        return float(schedule["value"])
    start, end, span = float(schedule["start"]), float(schedule["end"]), schedule["decay_episodes"]
    if episode_index >= span:
        return end                          # exactly the end value once the decay is over
    frac = episode_index / span
    if kind == "linear_decay":
        value = start + (end - start) * frac
    elif kind == "exponential_decay":
        value = start * (end / start) ** frac
    else:
        raise ValueError(f"unknown epsilon schedule {kind!r}")
    lo, hi = min(start, end), max(start, end)
    return min(max(value, lo), hi)          # guard against rounding just outside [end, start]


def alpha_for(schedule: dict, visits_before: int) -> float:
    kind = schedule["kind"]
    if kind == "constant":
        return float(schedule["value"])
    if kind == "visit_count":
        return 1.0 / (1.0 + visits_before) ** float(schedule["omega"])
    raise ValueError(f"unknown alpha schedule {kind!r}")


def alpha_is_constant(schedule: dict) -> bool:
    return schedule["kind"] == "constant"
