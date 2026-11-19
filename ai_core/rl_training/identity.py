"""Phase 13A (D-137, spec §8.1, §8.3): checks behind T-RT02-1 — the full-state reward identity.

(a) ``enumerate_identity``: for every full-state case (decision state x profile in effect x ledger budget
    state x end x next-snapshot evidence), compare each B-F action under each non-applied outcome with
    No-op: on a closing decision both totals are exactly 0; otherwise r(No-op) - r(B-F) = 2 within 1e-9;
    ``profile_after`` is equal; the ledgers are equal in every field except ``total`` and
    ``positive_total``; ``RewardError`` is raised for both or for neither; and ``RewardEvidence`` refuses
    any outcome on a closing decision, for every action (precedence rule 1).
(b) ``paired_rollout``: two episodes identical up to step t take No-op in one arm and a B-F action in the
    other at t, then follow the same observation-only reference policy; everything observable stays
    identical and the return difference is 2 * 1[decision t not closing].
(d) the random-stream requirement follows from the per-step generators (``streams.py``); ``paired_rollout``
    with non-zero sensitivity rates checks it (later outcomes identical).
"""
from __future__ import annotations

from dataclasses import fields, replace
from typing import Callable, Iterable, Optional, Sequence

from ai_core.observations.encoder import N_STATES
from ai_core.rl.intent_reward import (END_MAX_STEPS, END_SAFETY_GUARD, END_SESSION_CLOSED, EpisodeLedger, PROFILES,
                                      RewardError, RewardEvidence, SnapshotFacts, compute_reward)

from .stepping import EpisodeRun
from .support import UNSUPPORTED_ACTIONS

TOL = 1e-9
NON_APPLIED = ("rejected", "failed", "expired")
ENDS = (None, END_MAX_STEPS, END_SAFETY_GUARD, END_SESSION_CLOSED)
_BEFORE = SnapshotFacts(10_000_000, True, 2, frozenset({"uname", "id"}), True, ("Discovery",), None)
EVIDENCE = {
    "rich": SnapshotFacts(200_000_000, True, 6, frozenset({"uname", "id", "wget", "chmod", "crontab"}), True,
                          ("Discovery", "Execution", "Persistence", "Harmless"), None),
    "repeated": SnapshotFacts(40_000_000, True, 3, frozenset({"uname", "id"}), True, ("Discovery",), None),
    "unclassified": SnapshotFacts(40_000_000, True, 3, frozenset({"uname", "id", "ls"}), False, (),
                                  "classification_failed"),
    "commands_unavailable": SnapshotFacts(40_000_000, False, 0, frozenset(), True, ("Discovery",), None),
    "dwell_unknown": SnapshotFacts(None, True, 3, frozenset({"uname", "id", "w"}), True, ("Discovery",), None),
}


def budget_states(cfg) -> dict:
    """Ledger budget states (spec §8.3 T-RT02-1(a))."""
    def base(**kw):
        fields_ = {"decisions": 1, "types_baseline": True, "seen_types": _BEFORE.command_types,
                   "command_count_seen": _BEFORE.command_count, "engagement_fraction": 10 / cfg.engagement_reference_s,
                   "seen_labels": frozenset(_BEFORE.labels)}
        fields_.update(kw)
        return replace(EpisodeLedger.start("id", cfg), **fields_)
    return {"first_decision": EpisodeLedger.start("id", cfg), "fresh": base(),
            "alignment_partly_spent": base(alignment_paid=cfg.alignment_budget / 2.5),
            "alignment_fully_spent": base(alignment_paid=cfg.alignment_budget),
            "novelty_and_engagement_spent": base(novelty_paid=cfg.novelty_cap, engagement_paid=cfg.engagement_max,
                                                 engagement_fraction=1.0),
            "repeat_floor_reached": base(repeat_paid=cfg.repeat_floor)}


def _ledger_diff(a: EpisodeLedger, b: EpisodeLedger) -> list:
    return [f.name for f in fields(EpisodeLedger) if f.name not in ("total", "positive_total")
            and getattr(a, f.name) != getattr(b, f.name)]


def _reward(ev_args, ledger, cfg):
    try:
        return compute_reward(RewardEvidence(*ev_args), ledger, cfg), None
    except RewardError as e:
        return None, type(e).__name__


def enumerate_identity(cfg, *, states: Iterable[int] = range(N_STATES), profiles: Sequence[str] = PROFILES,
                       budgets: Optional[Sequence[str]] = None, ends: Sequence = ENDS,
                       evidence: Optional[Sequence[str]] = None, actions: Sequence[int] = UNSUPPORTED_ACTIONS,
                       outcomes: Sequence[str] = NON_APPLIED) -> dict:
    ledgers = budget_states(cfg)
    budgets = list(budgets or ledgers)
    evidence = list(evidence or EVIDENCE)
    pairs = closing_pairs = errors_both = 0
    worst = 0.0
    failures = []
    for s in states:
        for prof in profiles:
            for bname in budgets:
                led0 = replace(ledgers[bname], profile=prof)
                step = led0.decisions
                for end in ends:
                    closing = end == END_SESSION_CLOSED
                    afters = [None] if end in (END_MAX_STEPS, END_SESSION_CLOSED) else [EVIDENCE[e] for e in evidence]
                    for after in afters:
                        noop = _reward(("id", step, s, 0, None if closing else "applied", end, _BEFORE, after), led0, cfg)
                        for a in actions:
                            if closing:
                                for bad in ("rejected", "applied"):                      # precedence rule 1
                                    try:
                                        RewardEvidence("id", step, s, a, bad, end, _BEFORE, after)
                                        failures.append(("closing_outcome_accepted", s, a, bad))
                                    except RewardError:
                                        pass
                            for o in ([None] if closing else outcomes):
                                bf = _reward(("id", step, s, a, o, end, _BEFORE, after), led0, cfg)
                                pairs += 1
                                if (noop[0] is None) != (bf[0] is None):
                                    failures.append(("error_asymmetry", s, prof, bname, end, a, o, noop[1], bf[1]))
                                    continue
                                if noop[0] is None:
                                    errors_both += 1
                                    continue
                                (bd0, l0), (bd1, l1) = noop[0], bf[0]
                                if closing:
                                    closing_pairs += 1
                                    ok = bd0.total == 0.0 and bd1.total == 0.0
                                    gap = abs(bd0.total - bd1.total)
                                else:
                                    gap = abs((bd0.total - bd1.total) - 2.0)
                                    ok = gap <= TOL
                                worst = max(worst, gap)
                                diff = _ledger_diff(l0, l1)
                                if not ok or bd0.profile_after != bd1.profile_after or diff:
                                    failures.append(("identity", s, prof, bname, end, a, o, bd0.total, bd1.total, diff))
    return {"config": cfg.name, "pairs": pairs, "closing_pairs": closing_pairs, "error_both": errors_both,
            "max_abs_deviation": worst, "failures": failures[:20], "failure_count": len(failures)}


def decisions_under(env, index: int, support, cfg, reference: Callable[[int, int], int]) -> int:
    """How many decisions an episode takes under the reference policy (to choose reachable steps t)."""
    run = EpisodeRun(env, index, support, cfg)
    while not run.done:
        run.decide(reference(run.current.build.state_id, run.t))
    return run.t + 1


def paired_rollout(env, index: int, t: int, bf_action: int, support, cfg,
                   reference: Callable[[int, int], int]) -> dict:
    """Arm 0 takes No-op at step t, arm 1 takes ``bf_action``; both otherwise follow ``reference(state_id, step)``."""
    arms = []
    for arm_action in (0, bf_action):
        run = EpisodeRun(env, index, support, cfg)
        trace, total, closing_at_t = [], 0.0, None
        while not run.done:
            s = run.current.build.state_id
            a = arm_action if run.t == t else reference(s, run.t)
            if run.t == t:
                closing_at_t = run.is_closing_decision()
            tr = run.decide(a)
            total += tr.reward
            nxt = tr.advance.next
            trace.append({"step": tr.step, "state_id": s, "features": tr.current.build.features.to_dict(),
                          "full_session_count": tr.current.facts.command_count,
                          "next": None if nxt is None else (nxt.build.state_id, nxt.facts),
                          "outcome": tr.outcome if tr.step != t else None, "end": tr.advance.reason,
                          "timing": tr.timing_after, "command_profiles": tr.command_profiles,
                          "profile_after": tr.breakdown.profile_after})
        arms.append({"trace": trace, "return": total, "ledger": run.ledger, "closing_at_t": closing_at_t})
    a0, a1 = arms
    if a0["closing_at_t"] is None:                       # the episode ended before step t: no pair formed
        return {"t": t, "bf_action": bf_action, "reached": False, "ok": None, "steps": len(a0["trace"])}
    same_obs = a0["trace"] == a1["trace"]
    diff = _ledger_diff(a0["ledger"], a1["ledger"])
    expected = 0.0 if a0["closing_at_t"] else 2.0
    return {"t": t, "bf_action": bf_action, "reached": True, "decision_t_closing": a0["closing_at_t"],
            "identical_observations": same_obs,
            "ledger_differences": diff, "return_difference": a0["return"] - a1["return"], "expected": expected,
            "ok": same_obs and not diff and abs((a0["return"] - a1["return"]) - expected) <= TOL,
            "steps": len(a0["trace"])}
