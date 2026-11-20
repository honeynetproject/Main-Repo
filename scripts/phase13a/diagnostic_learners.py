"""Phase 13A diagnostic learners L_p, L_b and L_pb (spec §9 item 4, D-206). Diagnostic only.

Tabular Q-learning over (``cdp-state-v1`` state, hidden value). The hidden value is:
- for L_p, the profile in effect (H_p);
- for L_b, the three budget-exhausted flags (H_b);
- for L_pb, both.

Training uses the runner's environment, support model, reward, schedules and ε-greedy selection over all nine
actions with random tie-breaking, exactly as the pinned agent does. The pinned agent itself cannot be used,
because its table has exactly 144 rows.

The tables are never saved as ``cdp-qtable``, never deployed and never offered as the policy (§9 item 5). For the
same reason this module lives in ``scripts/``, outside ``ai_core/rl_training``: that package must never reimplement
selection or updates (RT-12; ``test_rl_training_agent_adapter.py``).

The frozen decision function is greedy over the supported actions in rows that are covered (spec §11.5: 100
visits, 30 per supported action). Uncovered rows use ``cdp-fallback-v1`` for the state.
"""
from __future__ import annotations

import random
from pathlib import Path
from typing import Dict, Mapping, Tuple

from ai_core.rl.actions import N_ACTIONS

from ai_core.rl_training.config import resolve_config, run_id_for
from ai_core.rl_training.policies import Policy
from ai_core.rl_training.policy_table import PROPOSED_K_MIN, PROPOSED_N_MIN, fallback_action
from ai_core.rl_training.runner import REWARD_CONFIGS, ROOT, build_classification, build_environment, build_outcomes
from ai_core.rl_training.schedules import alpha_for, epsilon_at
from ai_core.rl_training.stepping import EpisodeRun, budget_state
from ai_core.rl_training.support import SUPPORTED_ACTIONS

FORMAT = "cdp-13a-diagnostic-learner-v1"
KINDS = ("L_p", "L_b", "L_pb")
FLAGS = ("alignment_exhausted", "novelty_exhausted", "engagement_exhausted")


def hidden(kind: str, run: EpisodeRun) -> Tuple:
    """The hidden value the learner observes, before the run's next decision."""
    b = tuple(bool(budget_state(run.ledger, run.reward_config)[k]) for k in FLAGS)
    return {"L_p": (run.profile_in_effect,), "L_b": b, "L_pb": (run.profile_in_effect, *b)}[kind]


class Learner:
    def __init__(self, kind: str, seed: int):
        if kind not in KINDS:
            raise ValueError(f"unknown diagnostic learner {kind!r}")
        self.kind, self.seed = kind, seed
        self.q: Dict[Tuple, list] = {}
        self.n: Dict[Tuple, list] = {}
        self._rng = random.Random(f"cdp-13a-diagnostic:{kind}:{seed}")

    def _row(self, key) -> list:
        if key not in self.q:
            self.q[key], self.n[key] = [0.0] * N_ACTIONS, [0] * N_ACTIONS
        return self.q[key]

    def select(self, key, epsilon: float) -> int:
        row = self._row(key)
        if self._rng.random() < epsilon:
            return self._rng.randrange(N_ACTIONS)
        best = max(row)
        ties = [a for a in range(N_ACTIONS) if row[a] == best]
        return ties[0] if len(ties) == 1 else ties[self._rng.randrange(len(ties))]

    def update(self, key, a: int, reward: float, next_key, terminal: bool, alpha: float, gamma: float) -> None:
        row = self._row(key)
        target = reward if terminal or next_key is None else reward + gamma * max(self._row(next_key))
        row[a] += alpha * (target - row[a])
        self.n[key][a] += 1

    def to_doc(self) -> dict:
        rows = [{"state_id": s, "hidden": list(h), "q": self.q[(s, h)], "visits": self.n[(s, h)]}
                for s, h in sorted(self.q, key=repr)]
        return {"format": FORMAT, "kind": self.kind, "seed": self.seed, "rows": rows,
                "note": "diagnostic learner (spec §9); never cdp-qtable, never deployed"}


def train(config: Mapping, kind: str, *, root: Path = ROOT) -> Learner:
    """Train ``kind`` on the episodes of ``config`` (an E1 training configuration; its hard cap is the budget)."""
    cfg = resolve_config(config)
    env = build_environment(cfg, run_id_for(cfg), build_classification(cfg, root))
    outcomes, rc, lrn = build_outcomes(cfg), REWARD_CONFIGS[cfg["reward"]["config_name"]], cfg["learning"]
    learner = Learner(kind, cfg["seeds"]["master_seed"])
    for ep in range(cfg["budget"]["hard_cap_episodes"]):
        eps = epsilon_at(lrn["epsilon"], ep)
        run = EpisodeRun(env, ep, outcomes, rc)
        key = (run.current.build.state_id, hidden(kind, run))
        while not run.done:
            a = learner.select(key, eps)
            tr = run.decide(a)
            nxt = None if tr.next_state_id is None else (tr.next_state_id, hidden(kind, run))
            learner.update(key, a, tr.reward, nxt, tr.terminal, alpha_for(lrn["alpha"], learner.n[key][a]),
                           lrn["gamma"])
            key = nxt
    return learner


class DiagnosticPolicy(Policy):
    """The frozen decision function of a trained diagnostic learner (evaluation only)."""

    def __init__(self, doc: dict, policy_id: str = None):
        if doc.get("format") != FORMAT:
            raise ValueError("not a diagnostic learner document")
        self.kind, self.id = doc["kind"], policy_id or doc["kind"]
        self._rows = {(r["state_id"], tuple(r["hidden"])): (r["q"], r["visits"]) for r in doc["rows"]}

    def covered(self, key) -> bool:
        q_v = self._rows.get(key)
        return q_v is not None and sum(q_v[1]) >= PROPOSED_N_MIN and all(q_v[1][a] >= PROPOSED_K_MIN
                                                                         for a in SUPPORTED_ACTIONS)

    def decide(self, state_id, step, episode_index, run=None):
        key, fb = (state_id, hidden(self.kind, run)), fallback_action(state_id)
        if not self.covered(key):
            return fb
        q = self._rows[key][0]
        best = max(q[a] for a in SUPPORTED_ACTIONS)
        return fb if q[fb] == best else min(a for a in SUPPORTED_ACTIONS if q[a] == best)   # policy_table's tie rule

    def coverage(self) -> dict:
        keys = list(self._rows)
        return {"rows_visited": len(keys), "rows_covered": sum(self.covered(k) for k in keys)}
