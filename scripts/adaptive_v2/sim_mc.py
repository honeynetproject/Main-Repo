#!/usr/bin/env python3
"""MC agent v2, Stage 1b: the simulator runner for agent v2 (D-330, D-335, D-338). [IMPL]; every number it
produces is [SIM].

``run_episode`` runs one persona session through the unchanged 13C simulator ``cdp-adaptive-sim-v1``
(``scripts/phase13c/sim.py``) with the agent-v2 ``EpisodeTracker`` in place of v1's ``TransitionTracker``. ``sim.py``
is hash-pinned by the T0 evidence and is not edited: for the duration of one call the runner rebinds the module-level
name ``sim.TransitionTracker`` to a factory for ``EpisodeTracker`` and restores it afterwards, also on error.

* ``policy`` an ``AdaptiveAgentMC`` in ``act-learn``: the agent explores and learns once per eligible episode.
* ``policy`` a ``sim.Policy`` (Random, Static-A, rule-v2, static:<PROFILE>, greedy over a table) in ``act-learn``:
  rewards and the episode ledger are computed and no table is touched (``learn=False``).
* ``shadow`` and ``act-frozen`` pass through; they never compute rewards or learn.
* A v1 ``AdaptiveAgent`` is refused: v1 runs go through ``sim.run_episode`` directly, as in 13C.

The result is ``sim.run_episode``'s dictionary plus ``episode`` (the ledger entry of the terminal record, or None when
the session had no decision or no learning mode). Process-local and not thread-safe; the 13C tooling parallelises
with processes.
"""
from __future__ import annotations

import sys
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for p in (ROOT, ROOT / "scripts" / "phase13c"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))
import sim as S  # noqa: E402
from ai_core.adaptive.agent import AdaptiveAgent  # noqa: E402
from ai_core.adaptive.agent_mc import AdaptiveAgentMC  # noqa: E402
from ai_core.adaptive.tracker import TransitionTracker  # noqa: E402
from ai_core.adaptive.tracker_mc import EpisodeTracker  # noqa: E402

RUNNER_VERSION = "cdp-adaptive-sim-mc-runner-v1"
_V1_TRACKER = TransitionTracker


class RunnerError(ValueError):
    pass


@contextmanager
def episode_tracker(learn: bool):
    """Rebind ``sim.TransitionTracker`` to an ``EpisodeTracker`` factory for the duration of the block."""
    if S.TransitionTracker is not _V1_TRACKER:
        raise RunnerError("sim.TransitionTracker is already rebound (nested or concurrent runner call)")

    def factory(agent, *, mode, reward=None, reward_config=None):
        return EpisodeTracker(agent, mode=mode, reward=reward, reward_config=reward_config, learn=learn)

    S.TransitionTracker = factory
    try:
        yield
    finally:
        S.TransitionTracker = _V1_TRACKER


def run_episode(world, spec, *, policy, mode: str = "act-learn", reward_config=None, **kwargs) -> dict:
    if isinstance(policy, AdaptiveAgent) and not isinstance(policy, AdaptiveAgentMC):
        raise RunnerError("a v1 agent runs through sim.run_episode, not the agent-v2 runner")
    if mode == "none":
        raise RunnerError("mode 'none' has no tracker; use sim.run_episode")
    learn = mode == "act-learn" and isinstance(policy, AdaptiveAgentMC)
    with episode_tracker(learn):
        out = S.run_episode(world, spec, policy=policy, mode=mode, reward_config=reward_config, **kwargs)
    last = out["updates"][-1] if out["updates"] else None
    out["episode"] = last.get("episode") if last else None
    out["runner"] = RUNNER_VERSION
    return out
