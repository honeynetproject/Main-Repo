"""Phase 13A: training environments behind one step-wise interface.

An environment turns an episode index into an ``Episode``: the first snapshot, then
``advance(action_id, outcome)`` for each decision. ``advance`` receives the action and its outcome
so a closed-loop environment (E1, M3) can react; the open-loop environment here ignores both.

M1 provides ``Phase12ReferenceEnvironment`` over the eight Phase 12 reference scenarios
(``ai_core/rl/reward_scenarios.py``, catalogue ``phase12-reference-v1``). They are a regression and
compatibility set only, never held-out test scenarios (spec §10.1, D-141).

* ``compat=True`` reproduces ``ai_core/rl/simulator.run_simulation`` exactly: scenarios cycled in
  order, the run-level sequential generators ``"{seed}:jitter"`` and ``"{seed}:ids"``, and the
  Phase 12 episode and session IDs. The snapshot, facts and terminal logic below mirror that
  function line by line; the compatibility test (table ``b3adf597...``) guards the equivalence.
* ``compat=False`` uses counter-based streams (``streams.py``): the scenario, the timing jitter
  and the identifiers each come from a fresh per-episode generator, and IDs are derived from the
  run ID and the global episode index, so any episode can be regenerated without replaying the
  run (exact resume).

Everything is synthetic and benign (``example.invalid`` hosts) and nothing is executed. Times are
simulated; the environment touches no file, host or network.
"""
from __future__ import annotations

import random
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Optional, Sequence

from ai_core.observations.builder import BuildResult, ObservationBuilder, SessionMemory
from ai_core.rl.actions import REGISTRY
from ai_core.rl.intent_reward import (END_MAX_STEPS, END_SAFETY_GUARD, END_SESSION_CLOSED, IOC_UNAVAILABLE,
                                      SnapshotFacts, snapshot_facts)
from ai_core.rl.reward_scenarios import REWARD_SCENARIOS
from ai_core.rl.scenarios import Scenario
from ai_core.sessions.fullsession import RULE_ID

from .apply_timing import ApplyTiming
from .classification import SCRIPTED_EVERY_SNAPSHOT
from .streams import STREAM_IDS, STREAM_SCENARIO, STREAM_TIMING, episode_random

CATALOGUE_PHASE12_REFERENCE = "phase12-reference-v1"
BASE_TIME = datetime(2026, 1, 1, tzinfo=timezone.utc)     # the simulator's base time (simulated clock)


def _iso(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%S.%fZ")


@dataclass(frozen=True)
class Snapshot:
    build: BuildResult
    facts: SnapshotFacts


@dataclass(frozen=True)
class Advance:
    next: Optional[Snapshot]      # None when there is no next snapshot (closed session or truncation)
    terminal: bool
    reason: Optional[str]         # None, "session_closed", "max_steps" or "safety_guard"


class Episode:
    """One episode of a scripted scenario. ``advance`` must be called once per decision, in order.

    It also keeps the ``cdp-apply-timing-v1`` state (effective profile and pending change, delay ``d``)
    and the profile each newly issued command executes under. In the open-loop environments the
    observations never depend on it; the closed-loop mechanical layer (E1, M3) reads it."""

    def __init__(self, *, scenario: Scenario, episode_id: str, session_id: str, factor: float, start: datetime,
                 max_steps: int, id_gen: random.Random, apply_delay: int = 0, meta: Optional[dict] = None,
                 classification=None):
        self.scenario = scenario
        self.meta = dict(meta or {})
        self.timing = ApplyTiming(apply_delay)
        self.last_command_profiles: tuple = ()
        self.last_response_classes = None          # E1 only (V4); None in the open-loop environments
        self.last_fired_rules = None
        self._classification = classification or SCRIPTED_EVERY_SNAPSHOT
        self._cstate = self._classification.new_state()
        self.episode_id = episode_id
        self.session_id = session_id
        self._factor = factor
        self._start = start
        self._steps = scenario.steps[:max_steps]
        self._id_gen = id_gen
        self._clock_now = start
        self._builder = ObservationBuilder(id_factory=self._new_id, clock=lambda: _iso(self._clock_now))
        self._t = 0
        self._memory = SessionMemory()
        self.first = self._snapshot(0)

    @property
    def truncated(self) -> bool:
        return len(self._steps) < len(self.scenario.steps)

    @property
    def step(self) -> int:
        return self._t

    @property
    def n_steps(self) -> int:
        return len(self._steps)

    def _new_id(self) -> str:
        return str(uuid.UUID(int=self._id_gen.getrandbits(128), version=4))

    def _snapshot(self, t: int) -> Snapshot:
        step = self._steps[t]
        last_activity = self._start + timedelta(microseconds=round(step.elapsed_s * self._factor * 1_000_000))
        row = {"session_id": self.session_id, "started_at_utc": _iso(self._start),
               "last_activity_at_utc": _iso(last_activity), "command_count": step.command_count,
               "full_session": step.full_session, "full_session_rule": RULE_ID,
               "status": "closed" if t == len(self.scenario.steps) - 1 else "active"}
        cls = self._classification.result(self._cstate, session_id=self.session_id, full_session=step.full_session,
                                          count=step.command_count, closing=row["status"] == "closed",
                                          spec=step.classification, new_id=self._new_id)
        self._clock_now = last_activity
        build = self._builder.build(row, cls, self._memory)
        self._memory = build.memory
        commands = getattr(step, "commands", None)
        previous = getattr(self._steps[t - 1], "commands", None) if t > 0 else None
        facts = snapshot_facts(build, commands=commands, previous_commands=previous, ioc=IOC_UNAVAILABLE)
        return Snapshot(build, facts)

    def is_closing_decision(self) -> bool:
        """The decision taken on the scenario's real closing snapshot (D-123): no outcome, reward 0."""
        return self._t == len(self._steps) - 1 and not self.truncated

    def added_commands(self, t: int) -> tuple:
        """Commands newly issued at snapshot t (cumulative lists, D-128); () when unknown."""
        cmds = getattr(self._steps[t], "commands", None)
        if cmds is None:
            return ()
        prev = (getattr(self._steps[t - 1], "commands", None) or ()) if t > 0 else ()
        return tuple(cmds[len(prev):])

    def advance(self, action_id: int, outcome: Optional[str]) -> Advance:
        """Next snapshot. Open loop: the observations never depend on the action or outcome; only the
        apply-timing state does (it is not an input to anything observable here)."""
        t = self._t
        if t >= len(self._steps):
            raise RuntimeError("the episode has already ended")
        self._t = t + 1
        self.timing.on_decision(outcome, REGISTRY.get(action_id).target_profile)
        if t + 1 < len(self._steps):
            self.last_command_profiles = tuple(self.timing.run_commands(self.added_commands(t + 1)))
            nxt = self._snapshot(t + 1)
            if getattr(self._steps[t + 1], "safety_trigger", False):
                self.timing.end_session()
                return Advance(nxt, True, END_SAFETY_GUARD)
            return Advance(nxt, False, None)
        self.last_command_profiles = ()
        self.timing.end_session()
        return Advance(None, True, END_MAX_STEPS if self.truncated else END_SESSION_CLOSED)


class Phase12ReferenceEnvironment:
    catalogue = CATALOGUE_PHASE12_REFERENCE
    apply_delay = 0

    def __init__(self, *, master_seed: int, run_id: str, max_steps: int, jitter: float, compat: bool,
                 scenarios: Sequence[Scenario] = REWARD_SCENARIOS):
        if not scenarios or any(not s.steps for s in scenarios):
            raise ValueError("at least one scenario with at least one step is needed")
        if any(getattr(s.steps[0], "safety_trigger", False) for s in scenarios):
            raise ValueError("a safety trigger cannot fire on a scenario's first snapshot")
        self.master_seed, self.run_id, self.max_steps, self.jitter, self.compat = (master_seed, run_id, max_steps,
                                                                                    jitter, compat)
        self.scenarios = tuple(scenarios)
        if compat:
            self._jitter_gen = random.Random(f"{master_seed}:jitter")
            self._id_gen = random.Random(f"{master_seed}:ids")
            self._next_compat_episode = 0

    def begin(self, episode_index: int) -> Episode:
        if self.compat:
            # The sequential generators only reproduce Phase 12 when episodes run in order from 0.
            if episode_index != self._next_compat_episode:
                raise RuntimeError("compatibility episodes must run in order from 0 in one segment")
            self._next_compat_episode += 1
            scenario = self.scenarios[episode_index % len(self.scenarios)]
            factor = 1.0 + self._jitter_gen.uniform(-self.jitter, self.jitter)
            return Episode(scenario=scenario, episode_id=f"ep-{self.master_seed}-{episode_index:05d}",
                           session_id=f"sim-{self.master_seed}-{episode_index:05d}", factor=factor,
                           start=BASE_TIME + timedelta(hours=episode_index), max_steps=self.max_steps,
                           id_gen=self._id_gen)
        scenario = self.scenarios[episode_random(self.master_seed, STREAM_SCENARIO, episode_index)
                                  .randrange(len(self.scenarios))]
        factor = 1.0 + episode_random(self.master_seed, STREAM_TIMING, episode_index).uniform(-self.jitter, self.jitter)
        return Episode(scenario=scenario, episode_id=f"{self.run_id}-e{episode_index:07d}",
                       session_id=f"{self.run_id}-s{episode_index:07d}", factor=factor,
                       start=BASE_TIME + timedelta(hours=episode_index), max_steps=self.max_steps,
                       id_gen=episode_random(self.master_seed, STREAM_IDS, episode_index))

    def describe(self) -> dict:
        return {"catalogue": self.catalogue, "scenarios": [s.name for s in self.scenarios],
                "max_steps": self.max_steps, "jitter": self.jitter,
                "streams": "sequential (Phase 12 compatibility)" if self.compat else "counter-based per episode"}


class PersonaEnvironment:
    """Synthetic persona episodes (catalogue ``cdp-personas-v1``), open loop (E0).

    Training mode (``families``): episode i draws its family from the per-episode scenario stream and
    its instance from ``S_train`` (``splits.training_instance``). Evaluation mode (``instances``): episode
    i is ``instances[i]``, so every policy sees the same episodes (paired design, spec §12.1). Timing is
    part of each generated script; identifiers come from the per-episode ``ids`` stream."""
    catalogue = "cdp-personas-v1"

    def __init__(self, *, master_seed: int, run_id: str, max_steps: int, apply_delay: int = 0,
                 families: Optional[Sequence[str]] = None, instances: Optional[Sequence] = None, classification=None):
        from . import splits
        if families is not None and instances is not None:
            raise ValueError("give training families (None = the proposed training families) or an instance list")
        self.master_seed, self.run_id, self.max_steps, self.apply_delay = master_seed, run_id, max_steps, apply_delay
        self.families = splits.training_families(families) if instances is None else None
        self.instances = tuple(instances) if instances is not None else None
        self._splits = splits
        self.classification = classification

    def instance(self, episode_index: int):
        if self.instances is not None:
            return self.instances[episode_index]
        family = self.families[episode_random(self.master_seed, STREAM_SCENARIO, episode_index)
                               .randrange(len(self.families))]
        return self._splits.training_instance(self.master_seed, episode_index, family)

    def begin(self, episode_index: int) -> Episode:
        inst = self.instance(episode_index)
        meta = {"family": inst.family, "instance_seed": inst.seed, "split": inst.split,
                "script_sha256": inst.content_sha256, "timing_scale": inst.timing_scale}
        return Episode(scenario=inst.scenario, episode_id=f"{self.run_id}-e{episode_index:07d}",
                       session_id=f"{self.run_id}-s{episode_index:07d}", factor=1.0,
                       start=BASE_TIME + timedelta(hours=episode_index), max_steps=self.max_steps,
                       id_gen=episode_random(self.master_seed, STREAM_IDS, episode_index),
                       apply_delay=self.apply_delay, meta=meta, classification=self.classification)

    def describe(self) -> dict:
        from .personas import catalogue_sha256
        return {"catalogue": self.catalogue, "catalogue_sha256": catalogue_sha256(),
                "mode": "training" if self.families is not None else "evaluation",
                "families": list(self.families) if self.families is not None else None,
                "instances": len(self.instances) if self.instances is not None else None,
                "max_steps": self.max_steps, "apply_delay": self.apply_delay,
                "split_spec": self._splits.split_spec(), "streams": "counter-based per episode"}
