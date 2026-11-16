"""Phase 11: Observation Builder and the six-feature, 144-state encoding.

Standard library only; never imports ``ai_core.classifier`` (D-105). See docs/RL_OBSERVATION_QLEARNING.md.
"""
from .behavior import BEHAVIOR_RULESET, INDICATORS, BehaviorAssessment, assess_behavior  # noqa: F401
from .builder import (BuildResult, ClassificationView, Observation, ObservationBuilder,  # noqa: F401
                      ObservationDerivation, ObservationInputError, SessionMemory, interpret_classification)
from .encoder import (ENCODING_VERSION, FEATURE_NAMES, FEATURES, N_STATES, StateEncodingError,  # noqa: F401
                      StateFeatures, all_states, decode, encode, encoding_spec, validate_state_id)
from .features import (LABELS, AttackerProfile, BehavioralRisk, EngagementDepth, ModelConfidence,  # noqa: F401
                       SessionPhase, ThreatTier)
