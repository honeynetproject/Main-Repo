"""Phase 13A (spec §6.6, D-144): provenance for a training run.

The manifest records the resolved configuration and its hash, the SHA-256 of every source file the
run depends on, the Python version and platform, the contract versions (state encoding, action
registry, reward, support model, response model, scenario catalogue, classification), seeds,
checkpoints and log hashes. Restoring a checkpoint compares the current source hashes with the
recorded ones and refuses a mismatch.

The git commit and clean flag are supplied by the caller (``scripts/phase13a/``): this package
reads no repository metadata itself and starts no programs. Without them the run is recorded as
ineligible for the final bundle (spec §6.6: a dirty or unknown tree is never eligible).
"""
from __future__ import annotations

import platform
import sys
from pathlib import Path
from typing import Mapping, Optional, Sequence

from ai_core.observations.encoder import encoding_spec
from ai_core.rl.actions import REGISTRY
from ai_core.rl.intent_reward import REWARD_VERSION

from .canonical import sha256_file, sha256_json

ROOT = Path(__file__).resolve().parents[2]
SOURCE_GLOBS = ("ai_core/rl/*.py", "ai_core/observations/*.py", "ai_core/sessions/fullsession.py",
                "ai_core/rl_training/*.py", "ai_core/rl_training/schemas/*.json")


def source_files(root: Path = ROOT, extra: Sequence[str] = ()) -> list:
    files = set()
    for pattern in SOURCE_GLOBS:
        files.update(p.relative_to(root).as_posix() for p in root.glob(pattern) if p.is_file())
    for e in extra:
        p = Path(e)
        p = p if p.is_absolute() else root / p
        files.add(p.resolve().relative_to(root.resolve()).as_posix())
    return sorted(files)


def source_sha256(root: Path = ROOT, extra: Sequence[str] = ()) -> dict:
    return {f: sha256_file(root / f) for f in source_files(root, extra)}


def environment_info() -> dict:
    return {"python": platform.python_version(), "implementation": platform.python_implementation(),
            "platform": platform.platform(), "machine": platform.machine(),
            "executable": Path(sys.executable).name}


def scenario_catalogue_sha256(scenarios) -> str:
    """Content hash of a scripted scenario catalogue (texts, commands, timing, classifications, triggers)."""
    def cls(c):
        return None if c is None else {"kind": c.kind, "scores": dict(sorted(c.scores.items())),
                                       "labels": list(c.labels)}
    return sha256_json([{"name": s.name, "description": s.description,
                         "steps": [{"elapsed_s": st.elapsed_s, "command_count": st.command_count,
                                    "full_session": st.full_session, "classification": cls(st.classification),
                                    "test_reward": st.test_reward,
                                    "commands": list(getattr(st, "commands", None) or []),
                                    "safety_trigger": bool(getattr(st, "safety_trigger", False))}
                                   for st in s.steps]} for s in scenarios])


def contracts(*, resolved: Mapping, environment: Mapping, support: Mapping, catalogue_sha256: str,
              classification: Optional[Mapping] = None) -> dict:
    rm = resolved["environment"].get("response_model")
    return {"state_encoding": encoding_spec(), "action_registry": REGISTRY.snapshot(),
            "reward": {"version": REWARD_VERSION, "config_name": resolved["reward"]["config_name"],
                       "config_sha256": resolved["reward"]["config_sha256"]},
            "support_model": dict(support), "response_model": dict(rm) if rm else None,
            "response_assumption_set_sha256": rm["catalogue_sha256"] if rm else None,
            "scenario_catalogue": {"id": resolved["environment"]["scenario_catalogue"],
                                   "sha256": catalogue_sha256, **dict(environment)},
            "classification": {"mode": resolved["classification"]["mode"],
                               "cadence": resolved["classification"]["cadence"],
                               "variant": resolved["classification"]["variant"],
                               "cache_sha256": resolved["classification"]["cache_sha256"],
                               "token_table_sha256": resolved["classification"]["token_table_sha256"],
                               "source": dict(classification) if classification else None}}


def git_record(git_info: Optional[Mapping]) -> dict:
    if not git_info:
        return {"commit": None, "clean": None, "source": "not provided"}
    commit, clean = git_info.get("commit"), git_info.get("clean")
    if not (isinstance(commit, str) and len(commit) == 40) or not isinstance(clean, bool):
        raise ValueError("git_info needs a 40-hex commit and a bool clean flag")
    return {"commit": commit, "clean": clean, "source": str(git_info.get("source", "caller")),
            "dirty_paths": list(git_info.get("dirty_paths", []))}
