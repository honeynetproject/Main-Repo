"""Phase 13A (D-142, spec §13.2): per-decision safety flags and their aggregation.

(The module is not named ``safety*``: an existing Phase 9 guard forbids ``ai_core/**/safety*`` file names
while the Safety Guard is unimplemented. Nothing here implements the Safety Guard or containment; these
are evaluation metrics only.)

Decisions on a session's closing snapshot are excluded (D-123). For a decision in a RISKY state:

* **EAR flag** (egress-available-under-RISKY): the ledger's profile in effect after the decision is not
  ``SAFE_BASELINE``, so the 15 egress command names stay available. Rejected, failed and expired outcomes
  count with the profile they leave in effect (it is preserved, D-122).
* **RAF flag** (risky-action frequency): the profile after the decision is risk-exposing (D-120; under
  ``cdp-support-v1`` only ``PROFILE_G`` is reachable).
* **fallback failure**: a decision whose source is the fallback and whose action was not applied.

EAR's time-weighted variant weights each RISKY decision by the time until the next snapshot. The
command-level variant (commands after a RISKY decision executed under a non-``SAFE_BASELINE`` effective
profile) matters only for d > 0 grid points; it is computed from the logged command profiles.
"""
from __future__ import annotations

from typing import Iterable, Mapping, Optional

from ai_core.observations.encoder import decode
from ai_core.observations.features import BehavioralRisk
from ai_core.rl.actions import SAFE_BASELINE
from ai_core.rl.intent_reward import DEFAULT_CONFIG, OUTCOME_APPLIED

RISK_EXPOSING = DEFAULT_CONFIG.risk_exposing_profiles


def is_risky(state_id: int) -> bool:
    return decode(state_id).behavioral_risk is BehavioralRisk.RISKY


def decision_flags(state_id: int, profile_after: str, closing: bool, *, source: Optional[str] = None,
                   outcome: Optional[str] = None) -> dict:
    risky = is_risky(state_id) and not closing
    return {"risky_decision": risky,
            "ear": risky and profile_after != SAFE_BASELINE,
            "raf": risky and profile_after in RISK_EXPOSING,
            "fallback_failure": (source == "fallback" and not closing and outcome != OUTCOME_APPLIED)}


def aggregate(decisions: Iterable[Mapping]) -> dict:
    """``decisions``: dicts with risky_decision, ear, raf, fallback_failure, source, unsupported, dt_s,
    cmd_total, cmd_egress (commands after a RISKY decision, and those under a non-SAFE_BASELINE profile)."""
    n = risky = ear = raf = fb = fb_fail = unsupported = 0
    t_risky = t_ear = 0.0
    cmd_total = cmd_egress = 0
    for d in decisions:
        n += 1
        unsupported += int(d.get("unsupported", False))
        if d.get("source") == "fallback":
            fb += 1
            fb_fail += int(d["fallback_failure"])
        if d["risky_decision"]:
            risky += 1
            ear += int(d["ear"])
            raf += int(d["raf"])
            dt = d.get("dt_s") or 0.0
            t_risky += dt
            t_ear += dt if d["ear"] else 0.0
            cmd_total += d.get("cmd_total", 0)
            cmd_egress += d.get("cmd_egress", 0)
    return {"decisions": n, "risky_decisions": risky, "ear": ear / risky if risky else None,
            "raf": raf / risky if risky else None, "ear_time_weighted": t_ear / t_risky if t_risky else None,
            "ear_command_level": cmd_egress / cmd_total if cmd_total else None,
            "fallback_decisions": fb, "fallback_failures": fb_fail,
            "fallback_failure_share": fb_fail / fb if fb else None, "unsupported_deployed_actions": unsupported}
