"""Phase 13A (D-147, RT-12 option A): the one place that touches ``QLearningAgent`` internals.

The training runner needs two things the pinned Phase 11 agent (``ai_core/rl/agent.py``) does not
expose publicly: saving/restoring its random generator, and changing alpha/epsilon during a run.
Selection and update are never re-implemented; this module only reads and replaces
``agent._rng``'s state and assigns a validated ``LearningParams`` to ``agent.params``.

A source scan (``tests/unit/test_rl_training_agent_adapter.py``) fails if ``_rng`` or an
assignment to ``.params`` appears anywhere else in ``ai_core/rl_training/``.

Parameter timing: the agent reads epsilon when it selects and alpha/gamma when it updates, so a
change takes effect at the next selection or update. The runner changes epsilon only at episode
boundaries and alpha only immediately before an update. One owner per agent (not thread-safe).
"""
from __future__ import annotations

import hashlib
import math
import random
from pathlib import Path
from typing import Optional

from ai_core.rl import agent as _agent_module
from ai_core.rl.agent import LearningParams, QLearningAgent

AGENT_SOURCE = "ai_core/rl/agent.py"
PINNED_AGENT_SHA256 = "6e59fea93d51d28e85b7ccf0103159757baee55fea6ac491b148c89da732d9cb"   # D-147, Phase 11 pin
RNG_STATE_FORMAT = "python-random-mt19937-v3"
_MT_WORDS = 625          # 624 state words plus the position index (random.Random.getstate, version 3)


class AgentContractError(RuntimeError):
    """The pinned agent's source or shape differs from what this adapter was written against."""


class RngStateError(ValueError):
    """A saved generator state is malformed."""


def agent_source_sha256() -> str:
    return hashlib.sha256(Path(_agent_module.__file__).read_bytes()).hexdigest()


def check_agent_contract(agent: Optional[QLearningAgent] = None) -> dict:
    """Fail closed unless ``agent.py`` is byte-identical to its pin and the attributes have the
    expected types. The runner calls this before it starts and refuses to run on a mismatch."""
    sha = agent_source_sha256()
    if sha != PINNED_AGENT_SHA256:
        raise AgentContractError(f"{AGENT_SOURCE} SHA-256 {sha} differs from the pinned {PINNED_AGENT_SHA256}; "
                                 "a change to the agent is a deliberate revision (D-147)")
    probe = agent if agent is not None else QLearningAgent(LearningParams(), seed=0)
    if not isinstance(probe, QLearningAgent):
        raise AgentContractError("not a QLearningAgent")
    if type(getattr(probe, "_rng", None)) is not random.Random:
        raise AgentContractError("QLearningAgent._rng is not a random.Random")
    if not isinstance(getattr(probe, "params", None), LearningParams):
        raise AgentContractError("QLearningAgent.params is not a LearningParams")
    return {"agent_source": AGENT_SOURCE, "agent_sha256": sha, "rng_type": "random.Random",
            "params_type": "LearningParams"}


def get_rng_state(agent: QLearningAgent) -> dict:
    """The agent generator's state as a JSON-compatible dict."""
    version, internal, gauss_next = agent._rng.getstate()
    return {"format": RNG_STATE_FORMAT, "version": version, "internal": list(internal), "gauss_next": gauss_next}


def _validated(state) -> tuple:
    if not isinstance(state, dict) or set(state) != {"format", "version", "internal", "gauss_next"}:
        raise RngStateError("an RNG state needs exactly format, version, internal and gauss_next")
    if state["format"] != RNG_STATE_FORMAT or state["version"] != 3 or isinstance(state["version"], bool):
        raise RngStateError("unsupported RNG state format or version")
    internal = state["internal"]
    if not isinstance(internal, list) or len(internal) != _MT_WORDS or not all(
            isinstance(w, int) and not isinstance(w, bool) and 0 <= w < 2 ** 32 for w in internal):
        raise RngStateError(f"internal must be {_MT_WORDS} unsigned 32-bit ints")
    if internal[-1] > 624:
        raise RngStateError("the position index must be at most 624")
    gauss = state["gauss_next"]
    if gauss is not None and (not isinstance(gauss, float) or not math.isfinite(gauss)):
        raise RngStateError("gauss_next must be None or a finite float")
    return 3, tuple(internal), gauss


def set_rng_state(agent: QLearningAgent, state: dict) -> None:
    """Restore a state produced by ``get_rng_state``. Validates before touching the agent."""
    agent._rng.setstate(_validated(state))


def set_params(agent: QLearningAgent, params: LearningParams) -> None:
    """Replace the agent's learning parameters (already validated by ``LearningParams``)."""
    if not isinstance(params, LearningParams):
        raise TypeError("params must be a LearningParams")
    agent.params = params
