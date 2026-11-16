"""Phase 13: the RL Controller and its narrow Cowrie adapter boundary (D-030, D-031, D-106).

The Q-learning agent only *selects* an action (``ai_core.rl``). The Phase 11 pipeline turns the
selection into a Phase 0 ``action-request`` and hands it to a ``ControllerPort``. This package
supplies the real port (``ExecutingControllerPort``) and the controller behind it
(``RLController``), which is the only component that validates a request, resolves it through the
Phase 11 action registry, and applies it through a ``CowrieAdapter``. Nothing in ``ai_core`` imports
this package, and this package never imports the classifier, torch or transformers.

Standard library only. No action can carry parameters, run a command, change networking,
credentials or containment (D-029), and the controller itself never touches Cowrie: it only calls
the adapter it was constructed with. ``UnverifiedCowrieAdapter`` is the only production adapter in
Phase 13, because the audit found no verified runtime mechanism in the pinned Cowrie 3.1.5
deployment (docs/CONTROLLER_ACTION_EXECUTION.md). With it, No-op is applied and every profile
action is reported ``rejected`` / ``profile_unsupported``, never ``applied``.
"""
from .adapter import (ADAPTER_PROTOCOL_VERSION, AdapterOutcome, CowrieAdapter,  # noqa: F401
                      UnverifiedCowrieAdapter)
from .audit import AuditSink, JsonlAuditSink, MemoryAuditSink, default_audit_path  # noqa: F401
from .core import (CONTROLLER_VERSION, FINAL_STATUSES, RESULT_CODES, RESULT_SCHEMA_VERSION,  # noqa: F401
                   STATUS_ACCEPTED, STATUS_APPLIED, STATUS_EXPIRED, STATUS_FAILED, STATUS_REJECTED,
                   STATUS_REQUESTED, ActionResult, ControllerConfigError, RLController, SessionProfileState)
from .port import ExecutingControllerPort  # noqa: F401
from .profiles import (ACTION_TO_PROFILE, PROFILE_BINDING_VERSION, PROFILE_TO_ACTION, SUPPORT_UNVERIFIED,  # noqa: F401
                       SUPPORT_VERIFIED, InvalidProfileError, ProfileBinding, bindings, validate_profile)
from .reward_bridge import OutcomeNotRepresentable, reward_outcome  # noqa: F401
from .session_status import (SESSION_ACTIVE, SESSION_CLOSED, SessionStatusError, SessionStatusSource,  # noqa: F401
                             SQLiteSessionStatus, StaticSessionStatus)
