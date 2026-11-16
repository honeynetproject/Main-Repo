"""Phase 11: offline scripted attacker simulator (D-108), extended for the Phase 12 reward (D-112).

Runs repeatable Q-learning episodes over the scripted personas in ``scenarios.py``:

    scripted snapshot -> ObservationBuilder -> state ID -> agent.select_action
                      -> reward source -> agent.update -> transition log line

Reproducibility: three independent generators derived from ``seed`` drive the agent
(``random.Random(seed)``), the timing jitter and the observation/episode IDs, and all times are
simulated, so the same seed and inputs give byte-identical logs. Terminal reasons are
``session_closed`` (the script ended) and ``max_steps`` (cut short).

Phase 12 (D-112): with ``allow_project_reward=True`` the simulator also runs the project reward
(``intent_reward.IntentAwareReward``). It then builds the reward evidence for every transition from
the two observation builds it already makes and from the scripted step (cumulative command list,
D-128), draws simulated action outcomes from a fourth generator derived from the seed (D-122),
ends an episode at a scripted safety trigger with the terminal reason ``safety_guard`` (D-123,
D-124), and adds the reward breakdown to each log line. With the default (``False``) nothing
changes: a project reward source is refused and Phase 11 logs stay byte-identical.

The simulator is open-loop (D-112 condition 5): the scripts never react to the agent's actions.
It only computes in memory. It runs no commands and touches no host, network or Cowrie; it writes
one file, and only when ``log_path`` is given. Its Q-values are evidence that the mechanics work,
not of real-world effectiveness.
"""
from __future__ import annotations

import hashlib
import json
import math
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
from .intent_reward import (END_SAFETY_GUARD, IOC_UNAVAILABLE, OUTCOME_APPLIED, OUTCOME_FAILED, OUTCOME_REJECTED,
                            RewardEvidence, snapshot_facts)
from .reward import RewardSource, ScriptedTestReward, TransitionContext
from .scenarios import SCENARIOS, Scenario, scripted_result
from .store import table_sha256

TERMINAL_SESSION_CLOSED = "session_closed"
TERMINAL_MAX_STEPS = "max_steps"
TERMINAL_SAFETY_GUARD = END_SAFETY_GUARD          # Phase 12: scripted safety trigger (D-124)
BASE_TIME = datetime(2026, 1, 1, tzinfo=timezone.utc)
NOTE = ("Synthetic, open-loop scripted episodes with controlled test rewards. Evidence that the Phase 11 "
        "mechanics work, not of real-world deception effectiveness.")
NOTE_PHASE12 = ("Synthetic, open-loop scripted episodes with the Phase 12 reward (provisional experimental values; "
                "IoC evidence unavailable; scripted safety triggers; simulated action outcomes). Simulated "
                "experimental evidence, not of real-world deception effectiveness.")

REQUIRED_LOG_FIELDS = ("episode_id", "step", "state_id", "state_features", "action_id", "action_description",
                       "reward", "next_state_id", "previous_q", "updated_q", "terminal", "terminal_reason")


def _iso(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _line(record: Mapping) -> bytes:
    return json.dumps(record, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False).encode() + b"\n"


def _rate(value, what: str) -> float:
    if not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(value) \
            or not 0.0 <= value <= 1.0:
        raise ValueError(f"{what} must be a number in [0, 1]")
    return float(value)


def _simulated_outcome(action_id: int, rng: random.Random, reject_rate: float, fail_rate: float) -> str:
    """D-122: No-op is always applied; actions 1-8 draw once from the outcomes generator."""
    if action_id == 0:
        return OUTCOME_APPLIED
    u = rng.random()
    if u < reject_rate:
        return OUTCOME_REJECTED
    if u < reject_rate + fail_rate:
        return OUTCOME_FAILED
    return OUTCOME_APPLIED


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
    is_project_reward: bool = False

    def summary(self) -> dict:
        actions = Counter(t["action_id"] for t in self.transitions)
        out = {"seed": self.seed, "episodes": self.episodes, "steps": len(self.transitions),
               "params": self.params.to_dict(), "reward_source": self.reward_source,
               "is_project_reward": self.is_project_reward,
               "action_counts": {str(a): actions.get(a, 0) for a in REGISTRY.ids},
               "selection_modes": dict(sorted(Counter(t["selection_mode"] for t in self.transitions).items())),
               "terminal_reasons": dict(sorted(Counter(e["terminal_reason"] for e in self.episode_summaries).items())),
               "distinct_states_visited": len({t["state_id"] for t in self.transitions}),
               "unknown_classification_steps": sum(1 for t in self.transitions if not t["classification_available"]),
               "log_sha256": self.log_sha256, "table_sha256": self.table_sha256,
               "note": NOTE_PHASE12 if self.is_project_reward else NOTE}
        if self.is_project_reward:
            out["outcomes"] = dict(sorted(Counter(str(t["outcome"]) for t in self.transitions).items()))
            out["total_reward"] = sum(e["total_reward"] for e in self.episode_summaries)
        return out


def run_simulation(*, seed: int, episodes: int, scenarios: Sequence[Scenario] = SCENARIOS,  # noqa: C901
                   params: LearningParams = LearningParams(), max_steps: int = 50, jitter: float = 0.2,
                   reward_source: Optional[RewardSource] = None, agent: Optional[QLearningAgent] = None,
                   classify: Optional[Callable[[Mapping], Optional[Mapping]]] = None,
                   log_path=None, allow_project_reward: bool = False, reject_rate: float = 0.0,
                   fail_rate: float = 0.0) -> SimulationResult:
    """Run ``episodes`` episodes, cycling through ``scenarios`` in order.

    ``classify(session_row) -> dict | None`` replaces the scripted classification (e.g. a real
    ClassifierRouter wrapped by an offline script). ``agent`` may be supplied to continue training
    an existing table; by default a new agent is seeded with ``seed``. ``allow_project_reward``,
    ``reject_rate`` and ``fail_rate`` are the Phase 12 options (D-112, D-122)."""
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
    if not isinstance(allow_project_reward, bool):
        raise ValueError("allow_project_reward must be a bool")
    reject_rate, fail_rate = _rate(reject_rate, "reject_rate"), _rate(fail_rate, "fail_rate")
    if reject_rate + fail_rate > 1.0:
        raise ValueError("reject_rate + fail_rate must not exceed 1")
    if any(getattr(s.steps[0], "safety_trigger", False) for s in scenarios):
        raise ValueError("a safety trigger cannot fire on a scenario's first snapshot (no decision precedes it)")
    reward_source = reward_source if reward_source is not None else ScriptedTestReward()
    project = getattr(reward_source, "is_project_reward", True) is not False
    if project and not allow_project_reward:
        raise ValueError("Phase 11 runs only with test reward sources (is_project_reward=False); "
                         "pass allow_project_reward=True to run the Phase 12 project reward")
    if not project and (reject_rate or fail_rate):
        raise ValueError("simulated action outcomes apply only with the Phase 12 project reward")
    agent = agent if agent is not None else QLearningAgent(params, seed=seed)
    params = agent.params
    jitter_rng = random.Random(f"{seed}:jitter")
    id_rng = random.Random(f"{seed}:ids")
    outcome_rng = random.Random(f"{seed}:outcomes")      # Phase 12 only; leaves the three generators above untouched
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

            def facts(t: int, build):
                """Phase 12 evidence for snapshot t; the D-128 growth check runs on cumulative lists."""
                commands = getattr(steps[t], "commands", None)
                previous = getattr(steps[t - 1], "commands", None) if t > 0 else None
                return snapshot_facts(build, commands=commands, previous_commands=previous, ioc=IOC_UNAVAILABLE)

            memory = SessionMemory()
            row, cls, clock_now[0] = snapshot(0)
            current = builder.build(row, cls, memory)
            memory, total = current.memory, 0.0
            current_facts = facts(0, current) if project else None
            components = Counter()
            last_dwell_us = current.derivation.duration_us
            for t in range(len(steps)):
                selection = agent.select_action(current.state_id)
                safety = False
                if t + 1 < len(steps):
                    row, cls, clock_now[0] = snapshot(t + 1)
                    nxt = builder.build(row, cls, memory)
                    memory = nxt.memory
                    last_dwell_us = nxt.derivation.duration_us
                    if getattr(steps[t + 1], "safety_trigger", False):
                        terminal, reason, next_sid, safety = True, TERMINAL_SAFETY_GUARD, None, True
                    else:
                        terminal, reason, next_sid = False, None, nxt.state_id
                else:
                    nxt, terminal, next_sid = None, True, None
                    reason = TERMINAL_SESSION_CLOSED if len(steps) == len(scenario.steps) else TERMINAL_MAX_STEPS
                evidence = outcome = next_facts = None
                if project:
                    if reason != TERMINAL_SESSION_CLOSED:
                        outcome = _simulated_outcome(selection.action_id, outcome_rng, reject_rate, fail_rate)
                    next_facts = facts(t + 1, nxt) if nxt is not None else None
                    evidence = RewardEvidence(episode_id, t, current.state_id, selection.action_id, outcome, reason,
                                              current_facts, next_facts)
                ctx = TransitionContext(episode_id, t, current.state_id, selection.action_id, next_sid, terminal,
                                        reason, scripted_reward=steps[t].test_reward, evidence=evidence)
                reward = reward_source.reward(ctx)
                upd = agent.update(current.state_id, selection.action_id, reward, next_sid, terminal)
                spec = REGISTRY.get(selection.action_id)
                record = {"episode_id": episode_id, "scenario": scenario.name, "step": t, "session_id": session_id,
                          "state_id": current.state_id, "state_features": current.features.to_dict(),
                          "action_id": spec.action_id, "action_code": spec.code,
                          "action_description": spec.description, "selection_mode": selection.mode,
                          "reward": upd.reward, "reward_source": reward_source.name,
                          "next_state_id": next_sid,
                          "next_state_features": None if (nxt is None or terminal) else nxt.features.to_dict(),
                          "previous_q": upd.previous_q, "target": upd.target, "updated_q": upd.updated_q,
                          "terminal": terminal, "terminal_reason": reason,
                          "classification_available": current.derivation.classification_available,
                          "classification_reason": current.derivation.classification_reason}
                if project:
                    breakdown = getattr(reward_source, "last_breakdown", None)
                    record["outcome"] = outcome
                    record["reward_components"] = None if breakdown is None else breakdown.to_dict()
                    if breakdown is not None:
                        components.update(breakdown.weighted)
                line = _line(record)
                log.update(line)
                if out is not None:
                    out.write(line)
                transitions.append(record)
                total += upd.reward
                current, current_facts = nxt, next_facts
                if safety:
                    break
            if project:
                summaries.append({"episode_id": episode_id, "scenario": scenario.name, "steps": len(steps),
                                  "transitions": t + 1, "total_reward": total, "terminal_reason": reason,
                                  "final_dwell_us": last_dwell_us,
                                  "weighted_components": {k: components.get(k, 0.0) for k in sorted(components)}})
            else:
                summaries.append({"episode_id": episode_id, "scenario": scenario.name, "steps": len(steps),
                                  "total_test_reward": total, "terminal_reason": reason})
    finally:
        if out is not None:
            out.close()
    return SimulationResult(seed, episodes, params, reward_source.name, tuple(transitions), tuple(summaries),
                            log.hexdigest(), table_sha256(agent.table, params), agent, project)
