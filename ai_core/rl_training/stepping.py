"""Phase 13A: one episode, decision by decision, shared by the training runner and the frozen evaluator.

``EpisodeRun.decide(action_id)`` applies, in order: the closing-decision rule (no outcome, D-123), the
outcome model, ``environment.advance``, ``RewardEvidence`` and ``compute_reward`` on this episode's own
fresh ``EpisodeLedger``. It never touches an agent: the runner selects and updates around it, the
frozen evaluator only selects. Both therefore see identical environment and reward semantics.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from ai_core.rl.intent_reward import EpisodeLedger, RewardBreakdown, RewardEvidence, compute_reward
from ai_core.rl.reward import checked_reward

from .environments import Advance, Snapshot

CODE_SESSION_CLOSED = "session_closed"
_EPS = 1e-9


def budget_state(ledger: EpisodeLedger, cfg) -> dict:
    """The reward ledger's hidden budget state before a transition (logged for the aliasing analysis, D-140)."""
    a_rem = max(0.0, cfg.alignment_budget - ledger.alignment_paid)
    n_rem = max(0.0, cfg.novelty_cap - ledger.novelty_paid)
    return {"alignment_remaining": a_rem, "novelty_remaining": n_rem, "engagement_paid": ledger.engagement_paid,
            "repeat_paid": ledger.repeat_paid, "alignment_exhausted": a_rem <= _EPS,
            "novelty_exhausted": n_rem <= _EPS, "engagement_exhausted": cfg.engagement_max - ledger.engagement_paid <= _EPS,
            "repeat_floor_reached": cfg.repeat_floor - ledger.repeat_paid <= _EPS}


@dataclass(frozen=True)
class StepResult:
    step: int
    current: Snapshot
    action_id: int
    outcome: Optional[str]
    outcome_code: Optional[str]
    advance: Advance
    breakdown: RewardBreakdown
    reward: float
    budget_before: dict
    timing_after: dict
    command_profiles: tuple
    response_classes: Optional[tuple] = None       # E1 (V4)
    fired_rules: Optional[tuple] = None

    @property
    def terminal(self) -> bool:
        return self.advance.terminal

    @property
    def next_state_id(self) -> Optional[int]:
        return None if self.advance.terminal else self.advance.next.build.state_id


class EpisodeRun:
    def __init__(self, env, episode_index: int, outcomes, reward_config):
        self.episode = env.begin(episode_index)
        self.episode_index = episode_index
        self.outcomes = outcomes
        self.reward_config = reward_config
        self.current: Snapshot = self.episode.first
        self.ledger = EpisodeLedger.start(self.episode.episode_id, reward_config)
        self.t = 0
        self.done = False

    @property
    def profile_in_effect(self) -> str:
        """The reward ledger's profile in effect (hidden from the agent; diagnostics and oracle only)."""
        return self.ledger.profile

    def is_closing_decision(self) -> bool:
        return self.episode.is_closing_decision()

    def decide(self, action_id: int) -> StepResult:
        if self.done:
            raise RuntimeError("the episode has ended")
        s = self.current.build.state_id
        if self.episode.is_closing_decision():
            outcome, code = None, CODE_SESSION_CLOSED
        else:
            outcome, code = self.outcomes.outcome(action_id, self.episode_index, self.t, self.ledger.profile)
        adv = self.episode.advance(action_id, outcome)
        nxt = adv.next
        budget = budget_state(self.ledger, self.reward_config)
        evidence = RewardEvidence(self.episode.episode_id, self.t, s, action_id, outcome, adv.reason,
                                  self.current.facts, None if nxt is None else nxt.facts)
        breakdown, self.ledger = compute_reward(evidence, self.ledger, self.reward_config)
        res = StepResult(self.t, self.current, action_id, outcome, code, adv, breakdown,
                         checked_reward(breakdown.total), budget, self.episode.timing.state.to_dict(),
                         self.episode.last_command_profiles, getattr(self.episode, "last_response_classes", None),
                         getattr(self.episode, "last_fired_rules", None))
        if adv.terminal:
            self.done = True
        else:
            self.current, self.t = nxt, self.t + 1
        return res
