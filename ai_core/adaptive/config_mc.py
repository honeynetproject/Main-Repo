"""Agent v2: the live configuration ``cdp-adaptive-config-v2`` (``ADAPTIVE_CONFIG`` with ``ADAPTIVE_AGENT=v2``;
D-342). Standard library only.

The same document as ``cdp-adaptive-config-v1`` (``config.py``) with an ``AgentConfigMC`` in ``agent`` (no gamma):
``{"format": "cdp-adaptive-config-v2", "agent": {...}, "reward": {...}, "checkpoint_every": 200}``. Only ``format`` is
required, a missing key keeps the code's value and an unknown key is refused. The defaults are the live act-learn
values carried over from v1 (epsilon 0.2 -> 0.05, decay 0.999 per update; pre-registration §2) with the agent-v2 step
size exponent 0.9. ``sha256()`` is over the canonical JSON of the effective configuration.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from .agent import AgentError, canonical_json
from .agent_mc import AgentConfigMC
from .config import ConfigError
from .reward import CONFIG_VERSION as REWARD_CONFIG_VERSION, RewardConfig, RewardError
from .store import CHECKPOINT_EVERY

FORMAT = "cdp-adaptive-config-v2"
_KEYS = {"format", "agent", "reward", "checkpoint_every"}


@dataclass(frozen=True)
class AdaptiveConfigMC:
    agent: AgentConfigMC = field(default_factory=AgentConfigMC)
    reward: RewardConfig = field(default_factory=RewardConfig)
    checkpoint_every: int = CHECKPOINT_EVERY

    def to_dict(self) -> dict:
        return {"format": FORMAT, "agent": self.agent.to_dict(), "reward": self.reward.to_dict(),
                "checkpoint_every": self.checkpoint_every}

    def sha256(self) -> str:
        return hashlib.sha256(canonical_json(self.to_dict())).hexdigest()


def load(path: Optional[Path] = None) -> AdaptiveConfigMC:
    if path is None:
        return AdaptiveConfigMC()
    try:
        doc = json.loads(Path(path).read_bytes())
    except (OSError, ValueError) as e:
        raise ConfigError(f"{path}: {e}") from None
    if not isinstance(doc, dict) or doc.get("format") != FORMAT or set(doc) - _KEYS:
        raise ConfigError(f"not a {FORMAT} document (keys: {sorted(_KEYS)})")
    agent, reward = doc.get("agent", {}), doc.get("reward", {})
    every = doc.get("checkpoint_every", CHECKPOINT_EVERY)
    if not isinstance(agent, dict) or not isinstance(reward, dict):
        raise ConfigError("agent and reward must be objects")
    reward = dict(reward)
    if reward.pop("version", REWARD_CONFIG_VERSION) != REWARD_CONFIG_VERSION:
        raise ConfigError(f"reward version must be {REWARD_CONFIG_VERSION}")
    if not isinstance(every, int) or isinstance(every, bool) or every < 1:
        raise ConfigError("checkpoint_every must be a positive int")
    try:
        return AdaptiveConfigMC(AgentConfigMC(**agent), RewardConfig(**reward), every)
    except (TypeError, AgentError, RewardError) as e:
        raise ConfigError(str(e)) from None
