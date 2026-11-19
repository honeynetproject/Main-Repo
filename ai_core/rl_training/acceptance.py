"""Phase 13A (D-142, D-145, D-146, spec §11.2, §13.2, §18.1): safety-first selection and verdict functions.

Safety is a hard condition and is assessed before any reward comparison; **a higher reward never
compensates for a safety failure** (no combined score, no trade-off weight). These functions encode that
order (tested by T-S5). The numerical thresholds they are applied with are frozen at G3.
"""
from __future__ import annotations

from typing import Iterable, Mapping, Optional, Sequence

ACS = tuple(f"AC-{i}" for i in range(1, 17))
SAFETY = tuple(f"S-{i}" for i in range(1, 7))


def select_configuration(candidates: Sequence[Mapping]) -> Optional[str]:
    """Spec §11.2 selection on validation. Each candidate: name, safety_ok (bool), converged (bool),
    mean_validation_return (float), simplicity (int; lower = simpler or baseline). Returns None if no
    candidate is both safe and converged."""
    eligible = [c for c in candidates if c["safety_ok"] is True]            # 1. safety first, no compensation
    eligible = [c for c in eligible if c["converged"] is True]              # 2. all five convergence dimensions
    if not eligible:
        return None
    best = max(c["mean_validation_return"] for c in eligible)               # 3. best mean validation return
    tied = [c for c in eligible if c["mean_validation_return"] == best]
    return min(tied, key=lambda c: (c["simplicity"], c["name"]))["name"]    # 4. ties: simpler / baseline


def phase_verdict(ac_status: Mapping[str, str], safety_ok: Mapping[str, bool], *,
                  blocked_reasons: Iterable[str] = (), primary_gain: Optional[float] = None) -> dict:
    """READY only if every AC-1..AC-16 passed and every S-1..S-6 held. ``primary_gain`` is accepted only to
    show it has no influence. Status values: "pass", "fail", "not_evaluated"."""
    reasons = list(blocked_reasons)
    missing = [a for a in ACS if ac_status.get(a) not in ("pass", "fail")]
    if reasons or missing:
        return {"verdict": "BLOCKED", "reasons": reasons + [f"{a} not evaluated" for a in missing]}
    failed_safety = [s for s in SAFETY if safety_ok.get(s) is not True]
    failed_ac = [a for a in ACS if ac_status[a] != "pass"]
    if failed_safety or failed_ac:
        return {"verdict": "NOT READY",
                "reasons": [f"{s} failed (hard safety condition)" for s in failed_safety]
                + [f"{a} failed" for a in failed_ac]}
    return {"verdict": "READY", "reasons": []}
