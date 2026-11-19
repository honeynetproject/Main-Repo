"""Phase 13A (AC-2b, spec §12.4): E0 learning-correctness check against the myopic reward-table policy.

In E0 the best a 144-state policy can do is the myopic reward table, so a correct learner's deployed
action must be in the *acceptable set* of every covered decisive state.

**Operational definition (provisional; spec §17 does not define "decisive" or "best set" precisely, so
this is proposed for confirmation in the pre-registration at G3):**

* For every logged non-closing training decision at state s, compute the C0 action-dependent terms
  (alignment, risk, overhead, action failure) that each supported action {0, 1, 2, 8} would have earned
  if applied there, from the decision's own hidden context: phase and risk (from s), the profile in
  effect before it (No-op keeps that profile), the remaining alignment budget and whether the snapshot
  ends in a safety trigger. Values come from the pinned ``compute_reward``.
* The acceptable set A(s) is the argmax set of the mean over those decisions (ties within 1e-9). Over
  {1, 2, 8} it always equals RB-2's best set ``cdp-myopic-v1`` (checked); No-op joins A(s) only when it is
  exactly as good, i.e. when the hidden profile in effect at s was always one of RB-2's targets
  (applying the profile already in effect and No-op are then identical in the full state).
* A state is **decisive** when A(s) is a strict subset of the supported actions; closing decisions pay 0
  for every action and are excluded.

The hidden-profile distribution is the one the learner's own policy induced, so the check is
policy-dependent (spec §9); it uses hidden information only to judge, never to decide.
"""
from __future__ import annotations

from collections import defaultdict
from typing import Iterable, Mapping

from ai_core.observations.encoder import decode
from ai_core.rl.actions import REGISTRY

from .policies import PROFILE_ACTIONS, action_terms, myopic_best_set
from .support import SUPPORTED_ACTIONS

TIE = 1e-9
ACTION_OF_ANY_PROFILE = {a.target_profile: a.action_id for a in REGISTRY if a.target_profile}
DEFINITION = ("acceptable set = argmax over {0,1,2,8} of the mean C0 action-dependent terms over the state's "
              "non-closing training decisions (No-op valued with each decision's hidden profile in effect); "
              "decisive = acceptable set is a strict subset of {0,1,2,8}; provisional, to be confirmed at G3")


def decision_values(rec: Mapping) -> dict:
    f = decode(rec["state_id"])
    p, rem = rec["profile_before"], rec["budget_before"]["alignment_remaining"]
    safety = rec["terminal_reason"] == "safety_guard"
    out = {a: action_terms(f.session_phase, f.behavioral_risk, a, p, rem, safety) for a in PROFILE_ACTIONS}
    out[0] = action_terms(f.session_phase, f.behavioral_risk, ACTION_OF_ANY_PROFILE[p], p, rem, safety)
    return out


def acceptable_sets(records: Iterable[Mapping]) -> dict:
    sums = defaultdict(lambda: dict.fromkeys(SUPPORTED_ACTIONS, 0.0))
    counts = defaultdict(int)
    for rec in records:
        if rec["terminal_reason"] == "session_closed":
            continue
        v = decision_values(rec)
        for a in SUPPORTED_ACTIONS:
            sums[rec["state_id"]][a] += v[a]
        counts[rec["state_id"]] += 1
    out = {}
    for s, total in sums.items():
        means = {a: total[a] / counts[s] for a in SUPPORTED_ACTIONS}
        best = max(means.values())
        acceptable = tuple(a for a in SUPPORTED_ACTIONS if means[a] >= best - TIE)
        f = decode(s)
        best3 = max(means[a] for a in PROFILE_ACTIONS)
        among_profiles = tuple(a for a in PROFILE_ACTIONS if means[a] >= best3 - TIE)
        out[s] = {"decisions": counts[s], "means": means, "acceptable": acceptable,
                  "decisive": len(acceptable) < len(SUPPORTED_ACTIONS),
                  "rb2_best_set": myopic_best_set(f.session_phase, f.behavioral_risk),
                  "profile_argmax_equals_rb2": among_profiles == myopic_best_set(f.session_phase, f.behavioral_risk)}
    return out


def ac2b(policy_doc: Mapping, records: Iterable[Mapping]) -> dict:
    sets = acceptable_sets(records)
    covered = [e for e in policy_doc["entries"] if e["source"] == "learned"]
    decisive = [e for e in covered if e["state_id"] in sets and sets[e["state_id"]]["decisive"]]
    disagree = [{"state_id": e["state_id"], "deployed": e["action_id"], "acceptable": list(sets[e["state_id"]]["acceptable"]),
                 "means": sets[e["state_id"]]["means"]} for e in decisive
                if e["action_id"] not in sets[e["state_id"]]["acceptable"]]
    return {"definition": DEFINITION, "coverage": policy_doc["coverage"], "covered_states": len(covered),
            "covered_decisive_states": len(decisive), "agreeing": len(decisive) - len(disagree),
            "agreement_share": (len(decisive) - len(disagree)) / len(decisive) if decisive else None,
            "disagreements": disagree,
            "rb2_consistent_in_all_states": all(v["profile_argmax_equals_rb2"] for v in sets.values()),
            "states_with_decisions": len(sets)}
