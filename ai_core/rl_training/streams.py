"""Phase 13A (spec §6.4): independent, counter-based random streams.

Every environment stream gets a fresh generator per episode,
``random.Random(f"{master_seed}:{stream}:{episode_index}")``, so environment randomness needs no
saved state and resume is exact by construction. The action-dependent streams (outcomes and
reactions) are derived per step, ``random.Random(f"{master_seed}:{stream}:{episode_index}:{step}")``,
so the number of draws one action consumes never changes any other random number (common random
numbers across policies and actions). String seeds are hashed with SHA-512 by ``random.Random``,
which is deterministic across processes (no dependence on PYTHONHASHSEED).

The agent's own generator is the only sequential stream; its state is saved in every checkpoint
(``agent_adapter``). Compatibility mode (§6.8) uses the Phase 12 sequential generators instead and
makes no claim of this property.
"""
from __future__ import annotations

import random

STREAM_SCENARIO = "scenario"      # which scenario / family an episode uses
STREAM_GENERATOR = "generator"    # generator parameters (M2 persona generators)
STREAM_TIMING = "timing"          # timing jitter
STREAM_IDS = "ids"                # observation and classification identifiers
STREAM_OUTCOME = "outcome"        # action outcomes (per step)
STREAM_REACTION = "reaction"      # persona reactions (per step, E1)
STREAM_POLICY = "policy"          # randomised baseline policies in the frozen evaluator (per step)

EPISODE_STREAMS = frozenset({STREAM_SCENARIO, STREAM_GENERATOR, STREAM_TIMING, STREAM_IDS})
STEP_STREAMS = frozenset({STREAM_OUTCOME, STREAM_REACTION, STREAM_POLICY})


def _int(value, what: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool):
        raise ValueError(f"{what} must be an int")
    return value


def episode_random(master_seed: int, stream: str, episode_index: int) -> random.Random:
    if stream not in EPISODE_STREAMS:
        raise ValueError(f"unknown episode stream {stream!r}")
    if _int(episode_index, "episode_index") < 0:
        raise ValueError("episode_index must be >= 0")
    return random.Random(f"{_int(master_seed, 'master_seed')}:{stream}:{episode_index}")


def step_random(master_seed: int, stream: str, episode_index: int, step: int) -> random.Random:
    if stream not in STEP_STREAMS:
        raise ValueError(f"unknown step stream {stream!r}")
    if _int(episode_index, "episode_index") < 0 or _int(step, "step") < 0:
        raise ValueError("episode_index and step must be >= 0")
    return random.Random(f"{_int(master_seed, 'master_seed')}:{stream}:{episode_index}:{step}")
