"""Phase 15 v2: the live agent configuration ``cdp-adaptive-config-v1`` (``ADAPTIVE_CONFIG``; D-276). Standard library only.

A JSON document ``{"format": "cdp-adaptive-config-v1", "agent": {...}, "reward": {...}, "checkpoint_every": 200}``.
Only ``format`` is required: a missing key keeps the code's provisional value (``AgentConfig``, ``RewardConfig``,
``store.CHECKPOINT_EVERY``); an unknown key is refused. ``sha256()`` is over the canonical JSON of the EFFECTIVE
configuration, so a file that spells out the defaults and no file at all give the same hash. Every decision and
checkpoint records it.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from .agent import AgentConfig, AgentError, canonical_json
from .reward import CONFIG_VERSION as REWARD_CONFIG_VERSION, RewardConfig, RewardError
from .store import CHECKPOINT_EVERY

FORMAT = "cdp-adaptive-config-v1"
_KEYS = {"format", "agent", "reward", "checkpoint_every"}


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class AdaptiveConfig:
    agent: AgentConfig = field(default_factory=AgentConfig)
    reward: RewardConfig = field(default_factory=RewardConfig)
    checkpoint_every: int = CHECKPOINT_EVERY

    def to_dict(self) -> dict:
        return {"format": FORMAT, "agent": self.agent.to_dict(), "reward": self.reward.to_dict(),
                "checkpoint_every": self.checkpoint_every}

    def sha256(self) -> str:
        return hashlib.sha256(canonical_json(self.to_dict())).hexdigest()


def load(path: Optional[Path] = None) -> AdaptiveConfig:
    if path is None:
        return AdaptiveConfig()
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
        return AdaptiveConfig(AgentConfig(**agent), RewardConfig(**reward), every)
    except (TypeError, AgentError, RewardError) as e:
        raise ConfigError(str(e)) from None
