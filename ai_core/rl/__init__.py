"""Phase 11: nine-action registry, tabular Q-learning, Q-table persistence, the controller hand-off
and the offline scripted simulator. Phase 12: the intent-aware reward function (``intent_reward``,
D-111 to D-128) and its scripted personas and experiment configurations (``reward_scenarios``).

Standard library only; never imports ``ai_core.classifier`` (D-105). Offline: not connected to
``ai_core.ingest`` (D-107). See docs/RL_OBSERVATION_QLEARNING.md and docs/REWARD_FUNCTION.md.
"""
from .actions import (ACTIONS, N_ACTIONS, REGISTRY, SAFE_BASELINE, ActionRegistry, ActionSpec,  # noqa: F401
                      InvalidActionError)
from .agent import (LearningParams, QLearningAgent, QLearningValueError, QTable, Selection,  # noqa: F401
                    UpdateResult)
from .controller_port import (ActionRequest, ActionRequestError, ControllerPort, RecordingControllerPort,  # noqa: F401
                              SubmissionRecord)
from .intent_reward import (DEFAULT_CONFIG, REWARD_VERSION, EpisodeLedger, IntentAwareReward,  # noqa: F401
                            RewardBreakdown, RewardConfig, RewardEvidence, SnapshotFacts, compute_reward)
from .pipeline import Decision, DecisionPipeline  # noqa: F401
from .reward import (ConstantTestReward, RewardSource, ScriptedTestReward, TableTestReward,  # noqa: F401
                     TransitionContext)
from .simulator import SimulationResult, run_simulation  # noqa: F401
from .store import (QTableCorruptError, QTableIncompatibleError, QTableMissingError, QTableStoreError,  # noqa: F401
                    default_qtable_path, load_or_create, load_qtable, save_qtable, table_sha256)
