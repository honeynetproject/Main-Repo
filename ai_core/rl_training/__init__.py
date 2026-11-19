"""Phase 13A: offline reinforcement-learning training infrastructure (D-136 to D-151).

Milestone M1: training configuration ``cdp-train-config-v1``, the episode runner with global episode
numbering, counter-based random streams, checkpoints with exact resume, transition/episode logs,
provenance manifests, the Phase 12 compatibility mode, and the single isolated agent adapter
(D-147, option A). Milestone M2: support model ``cdp-support-v1``, delayed-change semantics
``cdp-apply-timing-v1``, synthetic personas ``cdp-personas-v1`` with splits and leakage checks, the
open-loop environment E0, baselines, the policy table with ``cdp-fallback-v1``, the artifact validator
and fail-closed decision function, the frozen evaluator, safety metrics and the reward-identity checks.
Later milestones add the closed-loop environment E1 and router caches (M3), and the study,
pre-registration, final training, evaluation, bundle and report (M4-M7).

Standard library only. Imports ``ai_core.rl``, ``ai_core.observations`` and
``ai_core.sessions.fullsession``; never ``ai_core.classifier`` or the controller (D-147). Offline:
nothing in ``ai_core`` imports this package, and it is not wired into ingestion, the controller or
Cowrie. Contract: ``docs/RL_TRAINING.md``.
"""
from .agent_adapter import AgentContractError, check_agent_contract  # noqa: F401
from .config import (SCHEMA_ID, TrainingConfigError, check_capabilities, config_sha256,  # noqa: F401
                     default_config, resolve_config, run_id_for)
from .runner import RunError, RunResult, Runner, resume_latest, run_training  # noqa: F401
from .verify import COMPAT_ANCHOR, LogVerificationError, phase12_projection_sha256, verify_q_updates  # noqa: F401
