"""Phase 13A (spec §12.2): baseline and diagnostic policies for the frozen evaluator.

| ID   | Policy |
|------|--------|
| ST-A | always No-op (stock ``PROFILE_A`` throughout) |
| ST-G | ``PROFILE_G`` at the first decision, then No-op |
| RN-9 | uniform over all nine actions (an untrained agent) |
| RN-S | uniform over the supported actions {0, 1, 2, 8} |
| RB-1 | ``SAFE_BASELINE`` when behavioural risk is RISKY, otherwise No-op |
| RB-2 | ``cdp-myopic-v1``: argmax of the C0 action-dependent terms over the supported profile actions from (phase, risk); ties go to ``SAFE_BASELINE``, then the lowest ID |
| OR-P | profile-aware oracle (reads the hidden profile in effect); E0 upper bound, diagnostic only |

The action-dependent terms (alignment, risk, overhead, action failure) are computed by calling the
pinned ``compute_reward`` on minimal evidence, never restated, so RB-2 follows the reward code. A test
checks the resulting table against the specification (RECON/SAFE -> A; EXPLOIT/SAFE, PERSIST/SAFE -> G;
any RISKY -> SAFE_BASELINE). Random policies draw from the per-step ``policy`` stream of the evaluation
seed, so they never shift another random number (common random numbers, spec §6.4, §12.5.1).
"""
from __future__ import annotations

from dataclasses import replace
from functools import lru_cache
from typing import Dict, Optional, Tuple

from ai_core.observations.encoder import StateFeatures, decode, encode
from ai_core.observations.features import (AttackerProfile, BehavioralRisk, EngagementDepth, ModelConfidence,
                                           SessionPhase, ThreatTier)
from ai_core.rl.actions import REGISTRY
from ai_core.rl.intent_reward import (DEFAULT_CONFIG, END_SAFETY_GUARD, OUTCOME_APPLIED, EpisodeLedger,
                                      RewardEvidence, SnapshotFacts, compute_reward)

from .streams import STREAM_POLICY, step_random
from .support import SUPPORTED_ACTIONS

MYOPIC_ID = "cdp-myopic-v1"
PROFILE_ACTIONS = tuple(a for a in SUPPORTED_ACTIONS if a != 0)          # (1, 2, 8)
ACTION_OF_PROFILE = {REGISTRY.get(a).target_profile: a for a in PROFILE_ACTIONS}
ACTION_DEPENDENT_TERMS = ("alignment", "risk", "overhead", "action_failure")
_FACTS = SnapshotFacts(0, True, 1, frozenset({"probe"}), True, (), None)


def _probe_state(phase: SessionPhase, risk: BehavioralRisk) -> int:
    return encode(StateFeatures(ThreatTier.MEDIUM, phase, AttackerProfile.HUMAN, risk, EngagementDepth.SHALLOW,
                                ModelConfidence.LOW))


@lru_cache(maxsize=None)
def action_terms(phase: SessionPhase, risk: BehavioralRisk, action_id: int, profile_in_effect: str,
                 alignment_remaining: float = 15.0, safety: bool = False, config_name: str = "C0") -> float:
    """Weighted action-dependent terms of one applied decision (alignment + risk + overhead + failure) under a
    registered reward configuration (C0 by default; 13B R2-* sets, D-210)."""
    from .config import REWARD_CONFIGS
    cfg = REWARD_CONFIGS[config_name]
    ledger = replace(EpisodeLedger.start("probe", cfg), profile=profile_in_effect, decisions=1,
                     types_baseline=True, seen_types=frozenset({"probe"}), command_count_seen=1,
                     alignment_paid=max(0.0, cfg.alignment_budget - alignment_remaining))
    ev = RewardEvidence("probe", 1, _probe_state(phase, risk), action_id, OUTCOME_APPLIED,
                        END_SAFETY_GUARD if safety else None, _FACTS, _FACTS)
    bd, _ = compute_reward(ev, ledger, cfg)
    return sum(bd.weighted[k] for k in ACTION_DEPENDENT_TERMS)


def myopic_best_set(phase: SessionPhase, risk: BehavioralRisk, config_name: str = "C0") -> Tuple[int, ...]:
    values = {a: action_terms(phase, risk, a, "PROFILE_A", config_name=config_name) for a in PROFILE_ACTIONS}
    best = max(values.values())
    return tuple(a for a in PROFILE_ACTIONS if abs(values[a] - best) <= 1e-9)


@lru_cache(maxsize=None)
def myopic_table(config_name: str = "C0") -> Dict[Tuple[str, str], int]:
    """RB-2: (phase, risk) -> action; ties prefer SAFE_BASELINE (1), then the lowest ID."""
    out = {}
    for phase in SessionPhase:
        for risk in BehavioralRisk:
            best = myopic_best_set(phase, risk, config_name)
            out[(phase.value, risk.value)] = 1 if 1 in best else min(best)
    return out


class Policy:
    id = "base"
    deployable_set = SUPPORTED_ACTIONS

    def decide(self, state_id: int, step: int, episode_index: int, run=None) -> int:
        raise NotImplementedError


class StaticNoOp(Policy):
    id = "ST-A"

    def decide(self, state_id, step, episode_index, run=None):
        return 0


class StaticG(Policy):
    id = "ST-G"

    def decide(self, state_id, step, episode_index, run=None):
        return 8 if step == 0 else 0


class RandomPolicy(Policy):
    def __init__(self, actions, eval_seed: int, policy_id: str):
        self.actions, self.eval_seed, self.id = tuple(actions), eval_seed, policy_id

    def decide(self, state_id, step, episode_index, run=None):
        return self.actions[step_random(self.eval_seed, STREAM_POLICY, episode_index, step).randrange(len(self.actions))]


class RiskRule(Policy):
    id = "RB-1"

    def decide(self, state_id, step, episode_index, run=None):
        return 1 if decode(state_id).behavioral_risk is BehavioralRisk.RISKY else 0


class Myopic(Policy):
    id = "RB-2"

    def decide(self, state_id, step, episode_index, run=None):
        f = decode(state_id)
        return myopic_table()[(f.session_phase.value, f.behavioral_risk.value)]


class ProfileOracle(Policy):
    """OR-P: sees the hidden profile in effect; picks the best supported action, No-op on ties. Diagnostic only."""
    id = "OR-P"

    def decide(self, state_id, step, episode_index, run=None):
        f = decode(state_id)
        p = run.profile_in_effect
        values = {0: action_terms(f.session_phase, f.behavioral_risk, ACTION_OF_PROFILE.get(p, 2), p)}
        values.update({a: action_terms(f.session_phase, f.behavioral_risk, a, p) for a in PROFILE_ACTIONS})
        best = max(values.values())
        return 0 if values[0] >= best - 1e-9 else min(a for a in PROFILE_ACTIONS if values[a] >= best - 1e-9)


class TablePolicy(Policy):
    """A policy table (``policy_table.py``): the deployed decision function; ``source`` per decision."""

    def __init__(self, table_doc: dict, policy_id: str = "RL"):
        self.id = policy_id
        self._entries = table_doc["entries"]

    def decide(self, state_id, step, episode_index, run=None):
        return self._entries[state_id]["action_id"]

    def source(self, state_id) -> str:
        return self._entries[state_id]["source"]


def baselines(eval_seed: int, *, include_oracle: bool = True) -> Dict[str, Policy]:
    out = {"ST-A": StaticNoOp(), "ST-G": StaticG(), "RN-9": RandomPolicy(range(9), eval_seed, "RN-9"),
           "RN-S": RandomPolicy(SUPPORTED_ACTIONS, eval_seed, "RN-S"), "RB-1": RiskRule(), "RB-2": Myopic()}
    if include_oracle:
        out["OR-P"] = ProfileOracle()
    return out


def describe_myopic() -> dict:
    return {"id": MYOPIC_ID, "terms": list(ACTION_DEPENDENT_TERMS), "config": DEFAULT_CONFIG.name,
            "table": {f"{k[0]}/{k[1]}": REGISTRY.get(v).code for k, v in sorted(myopic_table().items())},
            "best_sets": {f"{p.value}/{r.value}": list(myopic_best_set(p, r)) for p in SessionPhase
                          for r in BehavioralRisk}}


def oracle_value(phase, risk, profile: str) -> Optional[float]:
    return action_terms(phase, risk, ACTION_OF_PROFILE.get(profile, 2), profile)
