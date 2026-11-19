"""Phase 13A (D-138, D-139, spec §7.3-7.5): the closed-loop environment E1.

Each step of a persona instance is rendered when the previous decision has been made:

1. **Mechanical layer (E).** Every command runs under the effective profile of ``cdp-apply-timing-v1``
   (delay d = HD-06) and gets its response class from ``mechanical.py``.
2. **Reaction layer (S/H).** ``response_model.react`` sees only that class, the command and the persona's own
   state (circularity guard, V3). Reactions take effect within the step (next downloader, payload skipped,
   exploration commands, abort). An abort closes the session: the snapshot is the closing one.
3. **System limits (E, D-135).** Generated gaps stay under the idle limit; a snapshot that would fall after
   1,190 s is capped there and closes the session (applied at snapshot granularity, so every reachable text
   is enumerable).
4. **Safety trigger (H, D-124).** A scripted trigger fires only if the persona reaches its step.

Regime R0 has no reaction rules: E1 then renders exactly the E0 default path (V2). Every transition logs the
response classes and the IDs of the rules that fired (V4) and the regime.

``enumerate_paths`` renders every reachable variant of an instance (all regimes, every text-relevant H level,
both outcomes of every trigger and every probabilistic rule) for the router-cache builder.
"""
from __future__ import annotations

import random
import uuid
from dataclasses import dataclass
from datetime import timedelta
from typing import Iterable, List, Optional, Sequence, Tuple

from ai_core.observations.builder import ObservationBuilder, SessionMemory
from ai_core.rl.actions import REGISTRY
from ai_core.rl.intent_reward import (END_MAX_STEPS, END_SAFETY_GUARD, END_SESSION_CLOSED, IOC_UNAVAILABLE,
                                      snapshot_facts)
from ai_core.sessions.fullsession import RULE_ID, build_full_session

from . import mechanical, response_model as RM
from .apply_timing import ApplyTiming
from .classification import SCRIPTED_EVERY_SNAPSHOT
from .environments import BASE_TIME, Advance, Snapshot, _iso
from .personas import MAX_ELAPSED_S, PersonaInstance, classification_spec, command_labels
from .streams import STREAM_IDS, STREAM_REACTION, STREAM_SCENARIO, episode_random, step_random

E1_ID = "cdp-e1-v1"


@dataclass(frozen=True)
class BaseStep:
    elapsed_s: float
    added: Tuple[str, ...]
    spec: object
    kind: str
    trigger: bool


@dataclass(frozen=True)
class RenderedStep:
    index: int
    commands: Tuple[str, ...]             # cumulative non-empty commands at this snapshot
    executed: Tuple[str, ...]
    classes: Tuple[str, ...]
    profiles: Tuple[str, ...]
    fired: Tuple[str, ...]
    elapsed_s: float
    closing: bool
    trigger: bool
    spec: object


class LiveProvider:
    def __init__(self, timing: ApplyTiming, rng: random.Random):
        self.timing, self.rng = timing, rng
        self.chooser = RM.Chooser(rng.random)
        self.profiles: List[str] = []

    def command_class(self, command: str, state: RM.PersonaState) -> str:
        profile = self.timing.before_command()
        self.profiles.append(profile)
        return mechanical.response_class(command, profile)

    def delay(self, human: bool) -> float:
        lo, hi = RM.REACTION_DELAY_S["human" if human else "bot"]
        return self.rng.uniform(lo, hi)


class Renderer:
    def __init__(self, instance: PersonaInstance, regime: str, point: dict, max_steps: int):
        self.inst, self.regime, self.point, self.max_steps = instance, regime, point, max_steps
        steps = instance.scenario.steps[:max_steps]
        kinds = list(instance.step_kinds) + ["model"] * len(steps)
        self.base, prev = [], ()
        for i, st in enumerate(steps):
            cmds = tuple(st.commands or ())
            self.base.append(BaseStep(st.elapsed_s, cmds[len(prev):], st.classification, kinds[i], st.safety_trigger))
            prev = cmds
        all_cmds = tuple(steps[-1].commands or ()) if steps else ()
        self.state = RM.initial_state(instance.family, instance.seed, instance.branches, all_cmds)
        self.truncated = len(steps) < len(instance.scenario.steps)
        self.cumulative: Tuple[str, ...] = ()
        self.shift, self.b, self.emitted, self.done = 0.0, 0, 0, False

    def _runnable(self, bs: BaseStep) -> Tuple[str, ...]:
        if not self.state.skipping_payload:
            return bs.added
        return tuple(c for c in bs.added if not self.state.is_payload(c))

    def _has_next(self) -> bool:
        return any(self._runnable(bs) or not bs.added for bs in self.base[self.b:])

    def next_step(self, provider) -> Optional[RenderedStep]:
        if self.done:
            return None
        while self.b < len(self.base):
            bs = self.base[self.b]
            self.b += 1
            queue = list(self._runnable(bs))
            if bs.added and not queue:
                continue                                  # every command of this step was payload and is skipped
            executed, classes, fired, extra, aborted = [], [], [], 0.0, False
            while queue:
                c = queue.pop(0)
                cls = provider.command_class(c, self.state)
                executed.append(c)
                classes.append(cls)
                reaction, self.state = RM.react(self.regime, self.point, self.state, c, cls, provider.chooser)
                fired.extend(reaction.fired)
                if reaction.abort:
                    aborted = True
                    break
                if reaction.skip_payload:
                    queue = [x for x in queue if not self.state.is_payload(x)]
                if reaction.append:
                    queue = list(reaction.append) + queue
                    extra += sum(provider.delay(self.state.human) for _ in reaction.append)
            elapsed = bs.elapsed_s + self.shift + extra
            self.shift += extra
            limit = elapsed > MAX_ELAPSED_S
            elapsed = min(elapsed, MAX_ELAPSED_S)
            self.cumulative = self.cumulative + tuple(executed)
            closing = aborted or limit or (not self._has_next() and not self.truncated)
            self.done = closing or not self._has_next()
            modified = tuple(executed) != bs.added
            spec = bs.spec if not modified else self._spec(bs.kind, self.emitted)
            step = RenderedStep(self.emitted, self.cumulative, tuple(executed), tuple(classes),
                                tuple(getattr(provider, "profiles", ())), tuple(fired), round(elapsed, 6), closing,
                                bs.trigger, spec)
            if hasattr(provider, "profiles"):
                provider.profiles = []
            self.emitted += 1
            return step
        self.done = True
        return None

    def _spec(self, kind: str, t: int):
        labels = sorted({l for c in self.cumulative for l in command_labels(c)})
        rng = random.Random(f"{RM.CATALOGUE_ID}:spec:{self.inst.family}:{self.inst.seed}:{t}:{len(self.cumulative)}:"
                            f"{build_full_session(self.cumulative)}")
        return classification_spec(rng, kind, labels, t, self.inst.harmless_until)


class ReactiveEpisode:
    """An E1 episode with the interface ``stepping.EpisodeRun`` expects (like ``environments.Episode``)."""

    def __init__(self, *, instance: PersonaInstance, regime: str, point: dict, episode_id: str, session_id: str,
                 start, max_steps: int, id_gen: random.Random, apply_delay: int, master_seed: int,
                 episode_index: int, classification=None):
        self.instance, self.regime, self.point = instance, regime, point
        self.scenario = instance.scenario
        self.episode_id, self.session_id, self._start = episode_id, session_id, start
        self.meta = {"family": instance.family, "instance_seed": instance.seed, "split": instance.split,
                     "script_sha256": instance.content_sha256, "timing_scale": instance.timing_scale,
                     "regime": regime, "h_point": dict(point)}
        self.timing = ApplyTiming(apply_delay)
        self._master, self._ep = master_seed, episode_index
        self._id_gen = id_gen
        self._clock_now = start
        self._builder = ObservationBuilder(id_factory=self._new_id, clock=lambda: _iso(self._clock_now))
        self._memory = SessionMemory()
        self._classification = classification or SCRIPTED_EVERY_SNAPSHOT
        self._cstate = self._classification.new_state()
        self._renderer = Renderer(instance, regime, point, max_steps)
        self._t = 0
        self._prev_commands: Optional[Tuple[str, ...]] = None
        self.last_command_profiles: tuple = ()
        self.last_response_classes: Optional[tuple] = None
        self.last_fired_rules: Optional[tuple] = None
        self.first_render = self._renderer.next_step(LiveProvider(self.timing, self._reaction_rng(0)))
        self.first = self._snapshot(self.first_render)
        self._current = self.first_render

    @property
    def truncated(self) -> bool:
        return self._renderer.truncated

    @property
    def n_steps(self) -> int:
        return self._renderer.emitted

    def _new_id(self) -> str:
        return str(uuid.UUID(int=self._id_gen.getrandbits(128), version=4))

    def _reaction_rng(self, step: int) -> random.Random:
        return step_random(self._master, STREAM_REACTION, self._ep, step)

    def _snapshot(self, r: RenderedStep) -> Snapshot:
        last_activity = self._start + timedelta(microseconds=round(r.elapsed_s * 1_000_000))
        text = build_full_session(r.commands)
        row = {"session_id": self.session_id, "started_at_utc": _iso(self._start),
               "last_activity_at_utc": _iso(last_activity), "command_count": len(r.commands), "full_session": text,
               "full_session_rule": RULE_ID, "status": "closed" if r.closing else "active"}
        cls = self._classification.result(self._cstate, session_id=self.session_id, full_session=text,
                                          count=len(r.commands), closing=r.closing, spec=r.spec, new_id=self._new_id)
        self._clock_now = last_activity
        build = self._builder.build(row, cls, self._memory)
        self._memory = build.memory
        facts = snapshot_facts(build, commands=r.commands, previous_commands=self._prev_commands, ioc=IOC_UNAVAILABLE)
        self._prev_commands = r.commands
        return Snapshot(build, facts)

    def is_closing_decision(self) -> bool:
        return self._current.closing

    def advance(self, action_id: int, outcome: Optional[str]) -> Advance:
        if self._current is None:
            raise RuntimeError("the episode has already ended")
        self.timing.on_decision(outcome, REGISTRY.get(action_id).target_profile)
        if self._current.closing:
            self._current, self.last_command_profiles = None, ()
            self.last_response_classes, self.last_fired_rules = (), ()
            self.timing.end_session()
            return Advance(None, True, END_SESSION_CLOSED)
        self._t += 1
        r = self._renderer.next_step(LiveProvider(self.timing, self._reaction_rng(self._t)))
        if r is None:                                     # truncated by max_steps
            self._current, self.last_command_profiles = None, ()
            self.last_response_classes, self.last_fired_rules = (), ()
            self.timing.end_session()
            return Advance(None, True, END_MAX_STEPS)
        self.last_command_profiles, self.last_response_classes, self.last_fired_rules = r.profiles, r.classes, r.fired
        snap = self._snapshot(r)
        self._current = r
        if r.trigger:
            self.timing.end_session()
            self._current = None
            return Advance(snap, True, END_SAFETY_GUARD)
        return Advance(snap, False, None)


class E1Environment:
    catalogue = "cdp-personas-v1"

    def __init__(self, *, master_seed: int, run_id: str, max_steps: int, regime: str, point: dict, apply_delay: int,
                 families: Optional[Sequence[str]] = None, instances: Optional[Sequence] = None, classification=None):
        from . import splits
        if families is not None and instances is not None:
            raise ValueError("give training families (None = the proposed training families) or an instance list")
        self.master_seed, self.run_id, self.max_steps = master_seed, run_id, max_steps
        self.regime, self.point, self.apply_delay = regime, RM.resolve_point(regime, point), apply_delay
        self.families = splits.training_families(families) if instances is None else None
        self.instances = tuple(instances) if instances is not None else None
        self.classification = classification
        self._splits = splits

    def instance(self, episode_index: int) -> PersonaInstance:
        if self.instances is not None:
            return self.instances[episode_index]
        family = self.families[episode_random(self.master_seed, STREAM_SCENARIO, episode_index)
                               .randrange(len(self.families))]
        return self._splits.training_instance(self.master_seed, episode_index, family)

    def begin(self, episode_index: int) -> ReactiveEpisode:
        return ReactiveEpisode(instance=self.instance(episode_index), regime=self.regime, point=self.point,
                               episode_id=f"{self.run_id}-e{episode_index:07d}",
                               session_id=f"{self.run_id}-s{episode_index:07d}",
                               start=BASE_TIME + timedelta(hours=episode_index), max_steps=self.max_steps,
                               id_gen=episode_random(self.master_seed, STREAM_IDS, episode_index),
                               apply_delay=self.apply_delay, master_seed=self.master_seed,
                               episode_index=episode_index, classification=self.classification)

    def describe(self) -> dict:
        from .personas import catalogue_sha256
        return {"environment": E1_ID, "catalogue": self.catalogue, "catalogue_sha256": catalogue_sha256(),
                "response_model": RM.CATALOGUE_ID, "response_catalogue_sha256": RM.catalogue_sha256(),
                "regime": self.regime, "h_point": dict(self.point), "apply_delay": self.apply_delay,
                "mechanical": mechanical.MECHANICAL_ID, "max_steps": self.max_steps,
                "mode": "training" if self.families is not None else "evaluation",
                "families": list(self.families) if self.families else None,
                "instances": len(self.instances) if self.instances is not None else None}


# ---- reachable-variant enumeration for the router-cache builder ---------------------------------------------

class _Forced:
    """Depth-first choice provider: replays a prefix of choices, then takes option 0 and records the branching."""

    def __init__(self, prefix: Sequence[int]):
        self.prefix, self.pos, self.options = list(prefix), 0, []
        self.chooser = self

    def _choose(self, n: int) -> int:
        k = self.prefix[self.pos] if self.pos < len(self.prefix) else 0
        self.options.append(n)
        self.pos += 1
        return k

    def command_class(self, command: str, state: RM.PersonaState) -> str:
        name = mechanical.command_name(mechanical.segments(command)[0]) if mechanical.segments(command) else ""
        if state.is_fetch(command):
            return (mechanical.STOCK, mechanical.EGRESS_NOT_FOUND)[self._choose(2)]
        if state.family in RM.TEMPLATE_REACTIVE and name in mechanical.TEMPLATE_NAMES:
            return (mechanical.STOCK, mechanical.TEMPLATE)[self._choose(2)]
        return mechanical.STOCK

    def fires(self, rule_id: str, p: float) -> bool:
        return bool(self._choose(2))

    def delay(self, human: bool) -> float:
        return 0.0


def _text_relevant_points() -> List[Tuple[str, dict]]:
    out = [("R0", {})]
    out.append(("R-", RM.default_point("R-")))                 # R- parameters are probabilities only
    for d1 in RM.H_PARAMS["HD-01"]["levels"]:
        for d3 in RM.H_PARAMS["HD-03"]["levels"]:
            out.append(("R+", {**RM.default_point("R+"), "HD-01": d1, "HD-03": d3}))
    return out


def enumerate_paths(instance: PersonaInstance, max_steps: int = 50,
                    points: Optional[Sequence[Tuple[str, dict]]] = None) -> List[Tuple[RenderedStep, ...]]:
    """Every reachable rendering of the instance: one tuple of steps per distinct path. ``points`` restricts the
    enumeration to the given (regime, resolved H point) pairs (for example a run's primary configuration);
    by default every regime and text-relevant H level is covered."""
    paths, seen = [], set()
    for regime, point in (points if points is not None else _text_relevant_points()):
        stack = [[]]
        while stack:
            prefix = stack.pop()
            prov = _Forced(prefix)
            r = Renderer(instance, regime, point, max_steps)
            steps = []
            while True:
                st = r.next_step(prov)
                if st is None:
                    break
                steps.append(st)
            key = tuple((s.commands, s.closing) for s in steps)
            if key not in seen:
                seen.add(key)
                paths.append(tuple(steps))
            for i in range(len(prefix), len(prov.options)):
                for alt in range(1, prov.options[i]):
                    stack.append([*(prefix[j] if j < len(prefix) else 0 for j in range(i)), alt])
    return paths


def classification_inputs(paths: Iterable[Sequence[RenderedStep]], cadence: str, rule: str = RULE_ID,
                          tokens=None) -> set:
    """Cache keys' inputs (full_session, count, rule, commands_since) reachable along the paths. For
    ``d072_provisional`` every snapshot is also included as if it were classified there (a session can close
    at any snapshot), so every possible key is covered; ``tokens`` is the token-count function (D-154)."""
    from .classification import D072_FIRST_AT, D072_MAX_TOKENS
    out = set()
    for path in paths:
        last = None
        for s in path:
            text, count = build_full_session(s.commands), len(s.commands)
            since = None if last is None else count - last
            if cadence == "every_snapshot":
                out.add((text, count, rule, since))
                last = count
                continue
            out.add((text, count, rule, since))                   # classified here (always at close)
            if last is None:
                if count >= D072_FIRST_AT or s.closing:
                    last = count
            elif s.closing or tokens(text) < D072_MAX_TOKENS:
                last = count
    return out


# ---- instance sets for cache building -----------------------------------------------------------------------

def spec_points(spec: dict) -> Optional[List[Tuple[str, dict]]]:
    """The cache spec's optional ``points``: [{"regime": ..., "point": {...}}], resolved against the catalogue."""
    pts = spec.get("points")
    if pts is None:
        return None
    return [(p["regime"], RM.resolve_point(p["regime"], p.get("point") or {})) for p in pts]


def iter_instance_set(spec: dict):
    """The instances of ``instance_set``, generated lazily (large training caches)."""
    from . import splits
    for t in spec.get("train", []):
        env = E1Environment(master_seed=t["master_seed"], run_id="enum", max_steps=50, regime="R0", point={},
                            apply_delay=0, families=t.get("families"))
        for i in range(t["episodes"]):
            yield env.instance(i)
    if spec.get("val_per_family"):
        yield from splits.materialize("val", splits.PROPOSED_TRAINING_FAMILIES, spec["val_per_family"])
    if spec.get("plan_per_family"):
        from .personas import FAMILIES
        yield from splits.materialize("plan", list(FAMILIES), spec["plan_per_family"])


def instance_set(spec: dict) -> List[PersonaInstance]:
    """Instances described by a cache-input spec: ``train`` = [{"master_seed", "episodes", "families"}],
    ``val_per_family``, ``plan_per_family``. Training instances are those ``E1Environment`` would generate."""
    from . import splits
    out: List[PersonaInstance] = []
    for t in spec.get("train", []):
        env = E1Environment(master_seed=t["master_seed"], run_id="enum", max_steps=50, regime="R0", point={},
                            apply_delay=0, families=t.get("families"))
        out.extend(env.instance(i) for i in range(t["episodes"]))
    if spec.get("val_per_family"):
        out.extend(splits.materialize("val", splits.PROPOSED_TRAINING_FAMILIES, spec["val_per_family"]))
    if spec.get("plan_per_family"):
        from .personas import FAMILIES
        out.extend(splits.materialize("plan", list(FAMILIES), spec["plan_per_family"]))
    return out
