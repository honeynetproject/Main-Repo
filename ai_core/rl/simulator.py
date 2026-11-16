"""Phase 11: offline scripted attacker simulator (D-108).

Runs repeatable Q-learning episodes over the scripted personas in ``scenarios.py``:

    scripted snapshot -> ObservationBuilder -> state ID -> agent.select_action
                      -> controlled test reward -> agent.update -> transition log line

Reproducibility: three independent generators derived from ``seed`` drive the agent
(``random.Random(seed)``), the timing jitter and the observation/episode IDs, and all times are
simulated, so the same seed and inputs give byte-identical logs. Terminal reasons are
``session_closed`` (the script ended) and ``max_steps`` (cut short).

The simulator only computes in memory. It runs no commands and touches no host, network,
firewall or Cowrie; it writes one file, and only when ``log_path`` is given. Its Q-values are
evidence that the mechanics work, not of real-world effectiveness: the scripts are synthetic and
open-loop, and the rewards are test values (the project reward is Phase 12).
"""
from __future__ import annotations

import hashlib
import json
import random
import uuid
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Mapping, Optional, Sequence, Tuple

from ai_core.observations.builder import ObservationBuilder, SessionMemory
from ai_core.sessions.fullsession import RULE_ID

from .actions import REGISTRY
from .agent import LearningParams, QLearningAgent
from .reward import RewardSource, ScriptedTestReward, TransitionContext
from .scenarios import SCENARIOS, Scenario, scripted_result
from .store import table_sha256

TERMINAL_SESSION_CLOSED = "session_closed"
TERMINAL_MAX_STEPS = "max_steps"
BASE_TIME = datetime(2026, 1, 1, tzinfo=timezone.utc)
NOTE = ("Synthetic, open-loop scripted episodes with controlled test rewards. Evidence that the Phase 11 "
        "mechanics work, not of real-world deception effectiveness.")

REQUIRED_LOG_FIELDS = ("episode_id", "step", "state_id", "state_features", "action_id", "action_description",
                       "reward", "next_state_id", "previous_q", "updated_q", "terminal", "terminal_reason")


def _iso(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _line(record: Mapping) -> bytes:
    return json.dumps(record, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False).encode() + b"\n"


@dataclass(frozen=True)
class SimulationResult:
    seed: int
    episodes: int
    params: LearningParams
    reward_source: str
    transitions: Tuple[dict, ...]
    episode_summaries: Tuple[dict, ...]
    log_sha256: str
    table_sha256: str
    agent: QLearningAgent

    def summary(self) -> dict:
        actions = Counter(t["action_id"] for t in self.transitions)
        return {"seed": self.seed, "episodes": self.episodes, "steps": len(self.transitions),
                "params": self.params.to_dict(), "reward_source": self.reward_source, "is_project_reward": False,
                "action_counts": {str(a): actions.get(a, 0) for a in REGISTRY.ids},
                "selection_modes": dict(sorted(Counter(t["selection_mode"] for t in self.transitions).items())),
                "terminal_reasons": dict(sorted(Counter(e["terminal_reason"] for e in self.episode_summaries).items())),
                "distinct_states_visited": len({t["state_id"] for t in self.transitions}),
                "unknown_classification_steps": sum(1 for t in self.transitions if not t["classification_available"]),
                "log_sha256": self.log_sha256, "table_sha256": self.table_sha256, "note": NOTE}


def run_simulation(*, seed: int, episodes: int, scenarios: Sequence[Scenario] = SCENARIOS,
                   params: LearningParams = LearningParams(), max_steps: int = 50, jitter: float = 0.2,
                   reward_source: Optional[RewardSource] = None, agent: Optional[QLearningAgent] = None,
                   classify: Optional[Callable[[Mapping], Optional[Mapping]]] = None,
                   log_path=None) -> SimulationResult:
    """Run ``episodes`` episodes, cycling through ``scenarios`` in order.

    ``classify(session_row) -> dict | None`` replaces the scripted classification (e.g. a real
    ClassifierRouter wrapped by an offline script). ``agent`` may be supplied to continue training
    an existing table; by default a new agent is seeded with ``seed``."""
    if not isinstance(seed, int) or isinstance(seed, bool):
        raise ValueError("seed must be an int")
    if not isinstance(episodes, int) or isinstance(episodes, bool) or episodes < 1:
        raise ValueError("episodes must be an int >= 1")
    if not isinstance(max_steps, int) or isinstance(max_steps, bool) or max_steps < 1:
        raise ValueError("max_steps must be an int >= 1")
    if not (isinstance(jitter, (int, float)) and 0.0 <= jitter < 1.0):
        raise ValueError("jitter must be in [0, 1)")
    if not scenarios or any(not getattr(s, "steps", None) for s in scenarios):
        raise ValueError("at least one scenario is needed, and every scenario needs at least one step")
    reward_source = reward_source if reward_source is not None else ScriptedTestReward()
    if getattr(reward_source, "is_project_reward", True) is not False:
        raise ValueError("Phase 11 runs only with test reward sources (is_project_reward=False)")
    agent = agent if agent is not None else QLearningAgent(params, seed=seed)
    params = agent.params
    jitter_rng = random.Random(f"{seed}:jitter")
    id_rng = random.Random(f"{seed}:ids")
    clock_now = [BASE_TIME]

    def new_id() -> str:
        return str(uuid.UUID(int=id_rng.getrandbits(128), version=4))

    builder = ObservationBuilder(id_factory=new_id, clock=lambda: _iso(clock_now[0]))
    transitions, summaries, log = [], [], hashlib.sha256()
    out = open(Path(log_path), "wb") if log_path is not None else None
    try:
        for ep in range(episodes):
            scenario = scenarios[ep % len(scenarios)]
            episode_id = f"ep-{seed}-{ep:05d}"
            session_id = f"sim-{seed}-{ep:05d}"
            factor = 1.0 + jitter_rng.uniform(-jitter, jitter)
            start = BASE_TIME + timedelta(hours=ep)
            steps = scenario.steps[:max_steps]

            def snapshot(t: int):
                step = steps[t]
                last_activity = start + timedelta(microseconds=round(step.elapsed_s * factor * 1_000_000))
                row = {"session_id": session_id, "started_at_utc": _iso(start),
                       "last_activity_at_utc": _iso(last_activity), "command_count": step.command_count,
                       "full_session": step.full_session, "full_session_rule": RULE_ID,
                       "status": "closed" if t == len(scenario.steps) - 1 else "active"}
                if classify is not None:
                    cls = classify(row)
                elif step.classification is not None:
                    cls = scripted_result(session_id, step.command_count, step.classification, new_id())
                else:
                    cls = None
                return row, cls, last_activity

            memory = SessionMemory()
            row, cls, clock_now[0] = snapshot(0)
            current = builder.build(row, cls, memory)
            memory, total = current.memory, 0.0
            for t in range(len(steps)):
                selection = agent.select_action(current.state_id)
                if t + 1 < len(steps):
                    row, cls, clock_now[0] = snapshot(t + 1)
                    nxt = builder.build(row, cls, memory)
                    memory = nxt.memory
                    terminal, reason, next_sid = False, None, nxt.state_id
                else:
                    nxt, terminal, next_sid = None, True, None
                    reason = TERMINAL_SESSION_CLOSED if len(steps) == len(scenario.steps) else TERMINAL_MAX_STEPS
                ctx = TransitionContext(episode_id, t, current.state_id, selection.action_id, next_sid, terminal,
                                        reason, scripted_reward=steps[t].test_reward)
                reward = reward_source.reward(ctx)
                upd = agent.update(current.state_id, selection.action_id, reward, next_sid, terminal)
                spec = REGISTRY.get(selection.action_id)
                record = {"episode_id": episode_id, "scenario": scenario.name, "step": t, "session_id": session_id,
                          "state_id": current.state_id, "state_features": current.features.to_dict(),
                          "action_id": spec.action_id, "action_code": spec.code,
                          "action_description": spec.description, "selection_mode": selection.mode,
                          "reward": upd.reward, "reward_source": reward_source.name,
                          "next_state_id": next_sid,
                          "next_state_features": None if nxt is None else nxt.features.to_dict(),
                          "previous_q": upd.previous_q, "target": upd.target, "updated_q": upd.updated_q,
                          "terminal": terminal, "terminal_reason": reason,
                          "classification_available": current.derivation.classification_available,
                          "classification_reason": current.derivation.classification_reason}
                line = _line(record)
                log.update(line)
                if out is not None:
                    out.write(line)
                transitions.append(record)
                total += upd.reward
                current = nxt
            summaries.append({"episode_id": episode_id, "scenario": scenario.name, "steps": len(steps),
                              "total_test_reward": total, "terminal_reason": reason})
    finally:
        if out is not None:
            out.close()
    return SimulationResult(seed, episodes, params, reward_source.name, tuple(transitions), tuple(summaries),
                            log.hexdigest(), table_sha256(agent.table, params), agent)
