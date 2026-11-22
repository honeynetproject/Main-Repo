"""Phase 13: the RL Controller (D-030, D-031, D-103, D-110; specification sections 3.1, 3.2, 3.4, 3.5).

Lifecycle of one request (``RLController.submit``):

    requested -> accepted -> applied | failed
              -> rejected            (malformed, unknown, unsupported, unknown session, fail-closed state)
              -> expired             (request too old, or the session already closed)

The controller re-validates every request itself (it does not trust the caller), answers a repeated
idempotency key with the stored result without touching the adapter, resolves the action through
the Phase 11 registry, applies only a profile whose binding the adapter has verified, records the
request and the final result separately, and tracks each session's active profile apart from the
Q-table. No-op keeps the active profile and never calls the adapter. Return-to-safe-profile selects
``SAFE_BASELINE``, which is neither No-op nor ``PROFILE_A``. A rejected, failed or expired request
never changes the active profile; a failure that may have left Cowrie half-changed triggers one
restore of the last valid profile, and if that fails the session is marked uncertain and only
No-op and Return-to-safe-profile are accepted for it until the baseline is restored (fail closed).

Nothing here blocks, disconnects or contains anything (D-029): the only operation the controller
can perform is ``adapter.apply_profile(session_id, profile)``.

Phase 13 v2 (D-224, D-239): constructed with the ``cdp-actions-v2`` registry (``ai_core.adaptive.actions``, D-283), the
controller also enforces the permitted-action policy (``controller.policy``; no policy means No-op only), the per-session
switch limit and Profile C's delay budget, with the result codes ``not_permitted``, ``switch_limit`` and
``delay_budget_exhausted``. Both limits are checked against the extension's own read-back of the session
(``adapter.session_info``: commands and seconds since the last profile change, delay spent); when that read-back is
unavailable a profile change is ``rejected / adapter_unavailable`` (fail closed). The v1 registry path is unchanged.

Durability and memory (audit F-10, D-172): with a ``store`` (``controller.store.SqliteControllerStore``)
every final result, each live session's profile state and the adapter instance are persisted and
reloaded at start-up, so a retried idempotency key is answered from the store after a restart and
is never applied twice. In memory, the result list is bounded and the key/decision indexes keep only
entries younger than the replay window (max request age + clock skew + 60 s): an older request is
``expired`` before it can reach the adapter, so pruning cannot cause a second application. A session
reported closed is evicted from memory and from the store: when a request for it arrives, and by ``evict_closed``,
which the service's worker runs when idle (re-audit R-08, D-281).

Phase 15 v2 (D-283): besides the v1.0 action-request, the controller accepts schema 2.0 (``ActionRequestV2``), whose
``state_id`` is a ``cdp-adaptive-state-v1`` state (0..539). The state ID is only validated and recorded, never used
to decide.
"""
from __future__ import annotations

import re
import threading
import time
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import Callable, Dict, List, Mapping, Optional, Tuple

from ai_core.rl.actions import EFFECT_NONE, EFFECT_SET_PROFILE, PROFILES, REGISTRY, SAFE_BASELINE, ActionRegistry
from ai_core.rl.controller_port import ActionRequest, ActionRequestError
from ai_core.rl.intent_reward import DEFAULT_CONFIG

from ai_core.adaptive import actions as actions_v2           # the canonical cdp-actions-v2 registry (D-283)
from ai_core.adaptive.state import validate_state_id as validate_v2_state

from .adapter import (CODE_ADAPTER_ERROR, CODE_ADAPTER_TIMEOUT, CODE_ADAPTER_UNAVAILABLE, CODE_SESSION_NOT_FOUND,
                      AdapterOutcome, UnverifiedCowrieAdapter)
from .audit import AuditSink, MemoryAuditSink, safe_code
from .policy import PermittedActionPolicy, noop_only
from .profiles import ProfileBinding, bindings, check_supported, validate_profile
from .session_status import SESSION_ACTIVE, SESSION_CLOSED, SESSION_CONTAINED, SESSION_STATUSES

CONTROLLER_VERSION = "cdp-controller-v1"
CONTROLLER_VERSION_V2 = "cdp-controller-v2"      # the same controller constructed with the cdp-actions-v2 registry
RESULT_SCHEMA_VERSION = "1.0"          # phase0_contracts/schemas/action-result.schema.json
REQUEST_SCHEMA_VERSION_V2 = "2.0"      # phase0_contracts/schemas/action-request-v2.schema.json (D-283)

STATUS_REQUESTED = "requested"
STATUS_ACCEPTED = "accepted"
STATUS_APPLIED = "applied"
STATUS_REJECTED = "rejected"
STATUS_FAILED = "failed"
STATUS_EXPIRED = "expired"
FINAL_STATUSES = (STATUS_APPLIED, STATUS_REJECTED, STATUS_FAILED, STATUS_EXPIRED)   # == intent_reward.OUTCOMES
REQUEST_STATUSES = (STATUS_ACCEPTED, STATUS_REJECTED, STATUS_EXPIRED)

CODE_NO_OP = "no_op"
CODE_PROFILE_APPLIED = "profile_applied"
CODE_PROFILE_ALREADY_ACTIVE = "profile_already_active"
CODE_MALFORMED_REQUEST = "malformed_request"
CODE_DECISION_ID_REUSED = "decision_id_reused"
CODE_REQUEST_TIMESTAMP_INVALID = "request_timestamp_invalid"
CODE_REQUEST_EXPIRED = "request_expired"
CODE_SESSION_UNKNOWN = "session_unknown"
CODE_SESSION_CLOSED = "session_closed"
CODE_SESSION_STATUS_UNAVAILABLE = "session_status_unavailable"
CODE_SESSION_STATUS_INVALID = "session_status_invalid"
CODE_PROFILE_UNSUPPORTED = "profile_unsupported"
CODE_PROFILE_STATE_UNCERTAIN = "profile_state_uncertain"
CODE_ADAPTER_VERIFICATION_MISMATCH = "adapter_verification_mismatch"
CODE_SESSION_CONTAINED = "session_contained"     # re-audit R-06 (D-187): the Safety Guard contained the session
CODE_NOT_PERMITTED = "not_permitted"             # D-224: the permitted-action policy forbids the action
CODE_SWITCH_LIMIT = "switch_limit"               # D-224: too few commands or seconds since the last profile change
CODE_DELAY_BUDGET_EXHAUSTED = "delay_budget_exhausted"   # D-224: Profile C's per-session delay budget is spent
RESULT_CODES = (CODE_NO_OP, CODE_PROFILE_APPLIED, CODE_PROFILE_ALREADY_ACTIVE, CODE_MALFORMED_REQUEST,
                CODE_DECISION_ID_REUSED, CODE_REQUEST_TIMESTAMP_INVALID, CODE_REQUEST_EXPIRED, CODE_SESSION_UNKNOWN,
                CODE_SESSION_CLOSED, CODE_SESSION_STATUS_UNAVAILABLE, CODE_SESSION_STATUS_INVALID,
                CODE_PROFILE_UNSUPPORTED, CODE_PROFILE_STATE_UNCERTAIN, CODE_ADAPTER_ERROR, CODE_ADAPTER_UNAVAILABLE,
                CODE_ADAPTER_TIMEOUT, CODE_ADAPTER_VERIFICATION_MISMATCH, CODE_SESSION_NOT_FOUND,
                CODE_SESSION_CONTAINED, CODE_NOT_PERMITTED, CODE_SWITCH_LIMIT, CODE_DELAY_BUDGET_EXHAUSTED)
ROLLBACK_RESTORED = "restored"
ROLLBACK_FAILED = "failed"

PROFILE_SOURCE_ASSUMED = "assumed_initial"   # D-113's start-of-episode assumption, not an observation
PROFILE_SOURCE_APPLIED = "applied"           # last set by a verified adapter application
PROFILE_SOURCE_OBSERVED = "observed"         # corrected from the adapter's read-back of the previous profile
PROFILE_SOURCE_RESET = "reset_after_adapter_restart"   # D-129: the adapter backend restarted; nothing survived

DEFAULT_MAX_REQUEST_AGE_S = 60.0      # provisional operational parameter (report section 4)
DEFAULT_CLOCK_SKEW_S = 5.0
DEFAULT_ADAPTER_DEADLINE_S = 5.0
DEFAULT_MAX_RESULTS_IN_MEMORY = 10_000
MAX_CLOSED_STATES_IN_MEMORY = 1_000
REPLAY_WINDOW_MARGIN_S = 60.0
MAX_REASON_CODES = 32
SAFE_KEY_RE = re.compile(r"^[A-Za-z0-9_.:-]{8,120}$")
SAFE_UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


class ControllerConfigError(ValueError):
    """The controller was constructed with an unusable adapter, status source or parameter."""


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _safe(value, pattern: re.Pattern) -> Optional[str]:
    return value if isinstance(value, str) and pattern.match(value) else None


@dataclass(frozen=True)
class SessionProfileState:
    """The profile the controller believes is in effect for one session, kept apart from the Q-table."""
    session_id: str
    active_profile: str
    last_valid_profile: str
    source: str                      # PROFILE_SOURCE_ASSUMED | PROFILE_SOURCE_APPLIED
    uncertain: bool = False          # a failed restore: only No-op and Return-to-safe-profile accepted
    applied_count: int = 0
    last_decision_id: Optional[str] = None
    updated_at: Optional[str] = None
    adapter_instance: Optional[str] = None   # backend instance that holds this state (D-129 reconciliation)
    closed_at_adapter: bool = False          # the backend reported the session gone: expire without calling again

    def to_dict(self) -> dict:
        return {"session_id": self.session_id, "active_profile": self.active_profile,
                "last_valid_profile": self.last_valid_profile, "source": self.source, "uncertain": self.uncertain,
                "applied_count": self.applied_count, "last_decision_id": self.last_decision_id,
                "updated_at": self.updated_at, "adapter_instance": self.adapter_instance,
                "closed_at_adapter": self.closed_at_adapter}


@dataclass(frozen=True)
class ActionResult:
    """The controller's record of one request and its final outcome (action-result v1.0)."""
    decision_id: Optional[str]
    idempotency_key: Optional[str]
    session_id: Optional[str]
    episode_id: Optional[str]
    action_id: Optional[int]
    action_code: Optional[str]
    requested_profile: Optional[str]
    previous_profile: Optional[str]
    active_profile: Optional[str]
    request_status: str
    status: str
    result_code: str
    result_message: Optional[str]
    profile_applied: bool
    profile_changed: bool
    adapter_invoked: bool
    adapter_name: str
    adapter_version: str
    adapter_code: Optional[str]
    rollback: Optional[str]
    requested_at: Optional[str]
    received_at: str
    completed_at: str
    schema_version: str = RESULT_SCHEMA_VERSION
    controller_version: str = CONTROLLER_VERSION

    def __post_init__(self):
        if self.request_status not in REQUEST_STATUSES or self.status not in FINAL_STATUSES:
            raise ValueError("invalid lifecycle status")
        if self.result_code not in RESULT_CODES:
            raise ValueError("invalid result code")
        if self.status == STATUS_APPLIED and self.request_status != STATUS_ACCEPTED:
            raise ValueError("only an accepted request can be applied (D-031)")
        if self.status == STATUS_FAILED and self.request_status != STATUS_ACCEPTED:
            raise ValueError("only an accepted request can fail")
        if self.status == STATUS_REJECTED and self.request_status != STATUS_REJECTED:
            raise ValueError("a rejected request has request status rejected")
        if self.status == STATUS_EXPIRED and self.request_status not in (STATUS_EXPIRED, STATUS_ACCEPTED):
            raise ValueError("an expired request was either expired at validation or accepted and expired at the adapter")
        if self.profile_applied and self.status != STATUS_APPLIED:
            raise ValueError("profile_applied requires status applied")
        if self.profile_changed and not self.profile_applied:
            raise ValueError("the profile cannot change without being applied")
        if self.rollback not in (None, ROLLBACK_RESTORED, ROLLBACK_FAILED):
            raise ValueError("invalid rollback value")

    def to_dict(self) -> dict:
        return {"schema_version": self.schema_version, "controller_version": self.controller_version,
                "decision_id": self.decision_id, "idempotency_key": self.idempotency_key,
                "session_id": self.session_id, "episode_id": self.episode_id, "action_id": self.action_id,
                "action_code": self.action_code, "requested_profile": self.requested_profile,
                "previous_profile": self.previous_profile, "active_profile": self.active_profile,
                "request_status": self.request_status, "status": self.status, "result_code": self.result_code,
                "result_message": self.result_message, "profile_applied": self.profile_applied,
                "profile_changed": self.profile_changed, "adapter_invoked": self.adapter_invoked,
                "adapter_name": self.adapter_name, "adapter_version": self.adapter_version,
                "adapter_code": self.adapter_code, "rollback": self.rollback, "requested_at": self.requested_at,
                "received_at": self.received_at, "completed_at": self.completed_at}


@dataclass(frozen=True)
class ActionRequestV2(ActionRequest):
    """The v2 action-request (D-283): v1.0 with ``schema_version`` "2.0" and a ``cdp-adaptive-state-v1`` state ID. The
    pinned v1 class runs every other check (UUID, key, session, action and parameters, reason codes, timestamp)."""
    schema_version: str = REQUEST_SCHEMA_VERSION_V2

    def __post_init__(self):
        if self.schema_version != REQUEST_SCHEMA_VERSION_V2:
            raise ActionRequestError("schema_version must be 2.0")
        ActionRequest(**{**self.__dict__, "state_id": 0, "schema_version": "1.0"})
        try:
            validate_v2_state(self.state_id)
        except ValueError as e:
            raise ActionRequestError(str(e)) from None


class RLController:
    def __init__(self, adapter=None, *, session_status, audit: Optional[AuditSink] = None,
                 registry: ActionRegistry = REGISTRY, initial_profile: str = DEFAULT_CONFIG.initial_profile,
                 max_request_age_s: float = DEFAULT_MAX_REQUEST_AGE_S, clock_skew_s: float = DEFAULT_CLOCK_SKEW_S,
                 adapter_deadline_s: float = DEFAULT_ADAPTER_DEADLINE_S,
                 clock: Callable[[], datetime] = _utc_now, store=None,
                 max_results_in_memory: int = DEFAULT_MAX_RESULTS_IN_MEMORY,
                 policy: Optional[PermittedActionPolicy] = None):
        adapter = UnverifiedCowrieAdapter() if adapter is None else adapter
        for attr in ("name", "version", "mechanism"):
            if not safe_code(getattr(adapter, attr, None)):
                raise ControllerConfigError(f"adapter.{attr} must be a short safe code")
        if not callable(getattr(adapter, "supported_profiles", None)) or not callable(getattr(adapter, "apply_profile", None)):
            raise ControllerConfigError("adapter must provide supported_profiles() and apply_profile()")
        try:
            self._supported = check_supported(adapter.supported_profiles())
        except ValueError as e:
            raise ControllerConfigError(f"adapter claims an invalid profile: {e}") from None
        except Exception as e:  # noqa: BLE001 - an adapter whose support query fails cannot be configured
            raise ControllerConfigError(f"adapter.supported_profiles() failed: {type(e).__name__}") from None
        if not callable(getattr(session_status, "status", None)):
            raise ControllerConfigError("session_status must provide status(session_id)")
        try:
            self._initial_profile = validate_profile(initial_profile)
        except ValueError as e:
            raise ControllerConfigError(str(e)) from None
        for name, value in (("max_request_age_s", max_request_age_s), ("clock_skew_s", clock_skew_s),
                            ("adapter_deadline_s", adapter_deadline_s)):
            if not isinstance(value, (int, float)) or isinstance(value, bool) or not (0 < value < 86400):
                raise ControllerConfigError(f"{name} must be a number of seconds in (0, 86400)")
        self.v2 = actions_v2.is_v2(registry)
        if policy is not None and not self.v2:
            raise ControllerConfigError("a permitted-action policy applies only to the cdp-actions-v2 registry")
        if self.v2 and policy is not None and not isinstance(policy, PermittedActionPolicy):
            raise ControllerConfigError("policy must be a controller.policy.PermittedActionPolicy")
        self.policy: Optional[PermittedActionPolicy] = (
            (policy if policy is not None else noop_only("no policy supplied")) if self.v2 else None)
        self.controller_version = CONTROLLER_VERSION_V2 if self.v2 else CONTROLLER_VERSION
        self.adapter = adapter
        self.registry = registry
        self.audit: AuditSink = audit if audit is not None else MemoryAuditSink()
        self._session_status = session_status
        self._max_age = float(max_request_age_s)
        self._skew = float(clock_skew_s)
        self._deadline = float(adapter_deadline_s)
        self._clock = clock
        self._lock = threading.Lock()
        self._results: List[ActionResult] = []
        self._max_results = max(1, int(max_results_in_memory))
        self._by_key: Dict[str, ActionResult] = {}           # insertion-ordered: oldest first
        self._by_decision: Dict[str, ActionResult] = {}
        self._states: Dict[str, SessionProfileState] = {}
        self._closed_states: Dict[str, SessionProfileState] = {}   # bounded record of recently closed sessions
        self._adapter_instance: Optional[str] = None
        self._store = store
        self._replay_window_s = self._max_age + self._skew + REPLAY_WINDOW_MARGIN_S
        if store is not None:
            self._load_from_store()

    # ---- read side ------------------------------------------------------------------------------

    def _supported_now(self) -> frozenset:
        """The adapter's current verified set (design v3 3.6: it follows the extension's hook_ok).
        Any error or invalid answer counts as nothing supported (fail closed)."""
        try:
            return check_supported(self.adapter.supported_profiles())
        except Exception:  # noqa: BLE001
            return frozenset()

    @property
    def allowlist(self) -> Tuple[ProfileBinding, ...]:
        return bindings(self._supported_now(), self.adapter.name, self.adapter.mechanism, self.registry)

    @property
    def supported_profiles(self) -> frozenset:
        return self._supported_now()

    @property
    def results(self) -> Tuple[ActionResult, ...]:
        return tuple(self._results)

    def result(self, decision_id: str) -> Optional[ActionResult]:
        found = self._by_decision.get(decision_id)
        if found is None and self._store is not None:
            d = self._store.get_by_decision(decision_id)
            found = ActionResult(**d) if d else None
        return found

    # ---- durability (F-10) ---------------------------------------------------------------------

    def _load_from_store(self) -> None:
        for d in self._store.load_states():
            try:
                st = SessionProfileState(**d)
            except (TypeError, ValueError):
                continue
            if st.active_profile in PROFILES and st.last_valid_profile in PROFILES:
                self._states[st.session_id] = st
        inst = self._store.get_meta("adapter_instance")
        self._adapter_instance = inst if safe_code(inst) else None

    def _set_state(self, session_id: str, state: SessionProfileState) -> None:
        self._states[session_id] = state
        if self._store is not None:
            self._store.put_state(state.to_dict())

    def evict_closed(self) -> int:
        """Re-audit R-08 (D-281): drop the live state of every session the status source reports closed. A status
        that cannot be read keeps the state (eviction is housekeeping; the request path still fails closed)."""
        evicted = 0
        for sid in list(self._states):
            try:
                closed = self._session_status.status(sid) == SESSION_CLOSED
            except Exception:  # noqa: BLE001
                continue
            if closed:
                with self._lock:
                    self.forget_session(sid)
                evicted += 1
        return evicted

    def forget_session(self, session_id: str) -> None:
        """A closed session leaves the live state (memory and store); its last state stays readable in a
        bounded record of recently closed sessions."""
        st = self._states.pop(session_id, None)
        if st is not None:
            self._closed_states.pop(session_id, None)
            self._closed_states[session_id] = st
            while len(self._closed_states) > MAX_CLOSED_STATES_IN_MEMORY:
                del self._closed_states[next(iter(self._closed_states))]
        if self._store is not None:
            self._store.delete_state(session_id)

    def _stored_by_key(self, key: str) -> Optional[ActionResult]:
        found = self._by_key.get(key)
        if found is None and self._store is not None:
            d = self._store.get_by_key(key)
            found = ActionResult(**d) if d else None
        return found

    def _decision_seen(self, decision_id: str) -> bool:
        if decision_id in self._by_decision:
            return True
        return self._store is not None and self._store.get_by_decision(decision_id) is not None

    def _prune(self, now: datetime) -> None:
        for index in (self._by_key, self._by_decision):
            while index:
                first = next(iter(index.values()))
                try:
                    age = (now - datetime.fromisoformat(first.received_at)).total_seconds()
                except ValueError:
                    age = self._replay_window_s + 1
                if age <= self._replay_window_s:
                    break
                del index[next(iter(index))]

    def _remember(self, result: ActionResult) -> None:
        self._results.append(result)
        if len(self._results) > self._max_results:
            del self._results[0]

    def profile_state(self, session_id: str) -> SessionProfileState:
        return (self._states.get(session_id) or self._closed_states.get(session_id)
                or SessionProfileState(session_id, self._initial_profile, self._initial_profile, PROFILE_SOURCE_ASSUMED))

    def describe(self) -> dict:
        d = {"controller_version": self.controller_version, "result_schema_version": RESULT_SCHEMA_VERSION,
                "adapter": {"name": self.adapter.name, "version": self.adapter.version,
                            "mechanism": self.adapter.mechanism,
                            "cowrie_version": getattr(self.adapter, "cowrie_version", None)},
                "initial_profile": self._initial_profile, "initial_profile_source": PROFILE_SOURCE_ASSUMED,
                "adapter_instance": self._adapter_instance,
                "max_request_age_s": self._max_age, "clock_skew_s": self._skew,
                "adapter_deadline_s": self._deadline, "allowlist": [b.to_dict() for b in self.allowlist]}
        if self.v2:
            d["registry_version"] = actions_v2.REGISTRY_VERSION
            d["policy"] = self.policy.describe()
        return d

    # ---- the lifecycle --------------------------------------------------------------------------

    def submit(self, request, *, episode_id: Optional[str] = None) -> ActionResult:
        """Validate, resolve and (when allowed) apply one request. Never raises for a bad request."""
        with self._lock:
            return self._submit(request, episode_id)

    def _submit(self, request, episode_id) -> ActionResult:  # noqa: C901 - one check per block, in order
        received = self._clock()
        if episode_id is not None and not safe_code(episode_id):
            episode_id = None
        try:
            req = self._coerce(request)
        except ActionRequestError as e:
            return self._reject_malformed(request, episode_id, received, str(e))

        self._prune(received)
        stored = self._stored_by_key(req.idempotency_key)
        if stored is not None:
            self.audit.append({"record": "duplicate_request", "controller_version": self.controller_version,
                               "decision_id": req.decision_id, "idempotency_key": req.idempotency_key,
                               "original_decision_id": stored.decision_id, "received_at": _iso(received)})
            return stored
        self.audit.append({"record": "action_request", "controller_version": self.controller_version,
                           "received_at": _iso(received), "episode_id": episode_id, "request": req.to_dict()})
        spec = self.registry.get(req.action_id)
        state = self.profile_state(req.session_id)
        base = dict(decision_id=req.decision_id, idempotency_key=req.idempotency_key, session_id=req.session_id,
                    episode_id=episode_id, action_id=spec.action_id, action_code=spec.code,
                    requested_profile=spec.target_profile, previous_profile=state.active_profile,
                    active_profile=state.active_profile, profile_applied=False, profile_changed=False,
                    adapter_invoked=False, adapter_name=self.adapter.name, adapter_version=self.adapter.version,
                    adapter_code=None, rollback=None, requested_at=req.requested_at, received_at=_iso(received),
                    controller_version=self.controller_version)

        if self._decision_seen(req.decision_id):
            return self._finish(base, STATUS_REJECTED, CODE_DECISION_ID_REUSED,
                                "decision_id already used with another idempotency key")
        age = (received - datetime.fromisoformat(req.requested_at)).total_seconds()
        if age < -self._skew:
            return self._finish(base, STATUS_REJECTED, CODE_REQUEST_TIMESTAMP_INVALID,
                                "requested_at is in the future beyond the allowed clock skew")
        if age > self._max_age:
            return self._finish(base, STATUS_EXPIRED, CODE_REQUEST_EXPIRED,
                                f"request older than {self._max_age:g} s")
        try:
            status = self._session_status.status(req.session_id)
        except Exception:  # noqa: BLE001 - any source failure fails closed
            return self._finish(base, STATUS_REJECTED, CODE_SESSION_STATUS_UNAVAILABLE,
                                "session status source unavailable")
        if status is None:
            return self._finish(base, STATUS_REJECTED, CODE_SESSION_UNKNOWN, "session not found")
        if status == SESSION_CLOSED:
            self.forget_session(req.session_id)                 # F-10: closed sessions are evicted
            return self._finish(base, STATUS_EXPIRED, CODE_SESSION_CLOSED, "session already closed")
        if status == SESSION_CONTAINED:                       # re-audit R-06 (D-187): No-op included, nothing applies
            return self._finish(base, STATUS_REJECTED, CODE_SESSION_CONTAINED,
                                "session contained by the Safety Guard; deception actions are denied")
        if status != SESSION_ACTIVE or status not in SESSION_STATUSES:
            return self._finish(base, STATUS_REJECTED, CODE_SESSION_STATUS_INVALID, "unexpected session status")

        if state.closed_at_adapter:
            return self._finish(base, STATUS_EXPIRED, CODE_SESSION_NOT_FOUND,
                                "the adapter backend reported this session gone; not retried")
        if spec.effect == EFFECT_NONE:
            return self._finish(base, STATUS_APPLIED, CODE_NO_OP, "profile unchanged; adapter not invoked",
                                request_status=STATUS_ACCEPTED)
        if spec.effect != EFFECT_SET_PROFILE or spec.target_profile not in PROFILES:
            return self._finish(base, STATUS_REJECTED, CODE_MALFORMED_REQUEST, "unsupported action effect")
        profile = spec.target_profile
        if state.uncertain and profile != SAFE_BASELINE:
            return self._finish(base, STATUS_REJECTED, CODE_PROFILE_STATE_UNCERTAIN,
                                "profile state uncertain after a failed restore; only Return-to-safe-profile is accepted")
        if self.v2:
            risk = self._risk_of(req.session_id)
            if spec.action_id not in self.policy.permitted_for(risk):
                why = self.policy.reason or f"action {spec.action_id} is not permitted at risk level {risk or 'unknown'}"
                return self._finish(base, STATUS_REJECTED, CODE_NOT_PERMITTED, f"{why} (policy {self.policy.version})")
        if profile not in self._supported_now():
            return self._finish(base, STATUS_REJECTED, CODE_PROFILE_UNSUPPORTED,
                                f"no verified binding for {profile} in adapter {self.adapter.name}")
        if self.v2:
            refused = self._v2_limits(base, state, profile)
            if refused is not None:
                return refused
        return self._apply(base, state, profile)

    # ---- Phase 13 v2 limits (D-224, D-239) ------------------------------------------------------

    def _risk_of(self, session_id: str) -> Optional[str]:
        """A trusted risk level from the session status source, or None (then the policy's intersection applies)."""
        getter = getattr(self._session_status, "risk", None)
        if not callable(getter):
            return None
        try:
            risk = getter(session_id)
        except Exception:  # noqa: BLE001 - an unusable source means "unknown", the most restrictive set
            return None
        return risk if risk in ("SAFE", "RISKY") else None

    def _session_info(self, session_id: str) -> Optional[dict]:
        getter = getattr(self.adapter, "session_info", None)
        if not callable(getter):
            return None
        try:
            info = getter(session_id, deadline_s=self._deadline)
        except Exception:  # noqa: BLE001
            return None
        if not isinstance(info, dict):
            return None
        for key in ("commands_since_change", "delay_spent_ms"):
            v = info.get(key)
            if v is not None and (not isinstance(v, int) or isinstance(v, bool) or v < 0):
                return None
        secs = info.get("seconds_since_change")
        if secs is not None and (not isinstance(secs, (int, float)) or isinstance(secs, bool) or secs < 0):
            return None
        if info.get("delay_budget_exhausted") not in (True, False, None):
            return None
        return info

    def _v2_limits(self, base: dict, state: "SessionProfileState", profile: str) -> Optional["ActionResult"]:
        """Profile C's delay budget and the switch limit, from the extension's read-back of the session."""
        changing = profile != state.active_profile
        if profile != "PROFILE_C" and not changing:
            return None                                     # idempotent re-application is never limited
        info = self._session_info(state.session_id)
        if info is None:
            return self._finish(base, STATUS_REJECTED, CODE_ADAPTER_UNAVAILABLE,
                                "session read-back unavailable: switch limit and delay budget cannot be checked")
        if info.get("session_not_found") is True:
            return None                                     # the apply reports it as expired / session_not_found
        observed = info.get("active_profile")
        if observed in PROFILES:
            changing = profile != observed
        if profile == "PROFILE_C":
            spent = info.get("delay_spent_ms")
            if info.get("delay_budget_exhausted") is True or (
                    isinstance(spent, int) and spent >= int(self.policy.delay_budget_ms or 0)):
                return self._finish(base, STATUS_REJECTED, CODE_DELAY_BUDGET_EXHAUSTED,
                                    f"Profile C delay budget spent ({spent} ms of {self.policy.delay_budget_ms} ms)")
        exempt = state.uncertain and profile == SAFE_BASELINE      # the fail-closed restore is never held back
        limit = self.policy.switch_limit
        if changing and not exempt and limit is not None:
            commands, seconds = info.get("commands_since_change"), info.get("seconds_since_change")
            if (commands is not None and commands < limit.min_commands) or (
                    seconds is not None and seconds < limit.min_seconds):
                return self._finish(base, STATUS_REJECTED, CODE_SWITCH_LIMIT,
                                    f"{commands} commands and {seconds} s since the last profile change; the switch "
                                    f"limit needs {limit.min_commands} and {limit.min_seconds:g} s")
        return None

    # ---- helpers --------------------------------------------------------------------------------

    def _coerce(self, request) -> ActionRequest:
        if isinstance(request, ActionRequest):
            fields = request.to_dict()
        elif isinstance(request, Mapping):
            fields = dict(request)
        else:
            raise ActionRequestError("a request must be an ActionRequest or a mapping")
        allowed = {"schema_version", "decision_id", "idempotency_key", "session_id", "state_id", "action_id",
                   "parameters", "reason_codes", "requested_at"}
        if set(fields) - allowed:
            raise ActionRequestError("unknown request fields")
        if "reason_codes" in fields:
            if not isinstance(fields["reason_codes"], (list, tuple)):
                raise ActionRequestError("reason_codes must be a list")
            fields["reason_codes"] = tuple(fields["reason_codes"])
        if fields.get("parameters", None) is None:
            fields["parameters"] = {}
        cls = ActionRequestV2 if fields.get("schema_version") == REQUEST_SCHEMA_VERSION_V2 else ActionRequest
        try:
            req = cls(**fields)
        except TypeError:
            raise ActionRequestError("missing request fields") from None
        if len(req.reason_codes) > MAX_REASON_CODES or not all(safe_code(r) for r in req.reason_codes):
            raise ActionRequestError("reason_codes must be at most 32 short safe codes")
        if not safe_code(req.session_id):
            raise ActionRequestError("session_id must be a short safe identifier")
        if not SAFE_KEY_RE.match(req.idempotency_key):
            raise ActionRequestError("idempotency_key must be a short safe identifier")
        return req

    def _reject_malformed(self, request, episode_id, received: datetime, why: str) -> ActionResult:
        fields = request if isinstance(request, Mapping) else getattr(request, "__dict__", {})
        if not isinstance(fields, Mapping):
            fields = {}
        action_id = fields.get("action_id")
        if not (isinstance(action_id, int) and not isinstance(action_id, bool) and 0 <= action_id < len(self.registry)):
            action_id = None
        result = ActionResult(
            decision_id=_safe(fields.get("decision_id"), SAFE_UUID_RE),
            idempotency_key=_safe(fields.get("idempotency_key"), SAFE_KEY_RE),
            session_id=fields.get("session_id") if safe_code(fields.get("session_id")) else None,
            episode_id=episode_id, action_id=action_id,
            action_code=self.registry.get(action_id).code if action_id is not None else None,
            requested_profile=None, previous_profile=None, active_profile=None,
            request_status=STATUS_REJECTED, status=STATUS_REJECTED, result_code=CODE_MALFORMED_REQUEST,
            result_message=why if (why.isprintable() and len(why) <= 200) else "malformed request",
            profile_applied=False, profile_changed=False, adapter_invoked=False,
            adapter_name=self.adapter.name, adapter_version=self.adapter.version, adapter_code=None, rollback=None,
            requested_at=None, received_at=_iso(received), completed_at=_iso(self._clock()),
            controller_version=self.controller_version)
        self._remember(result)
        if self._store is not None:
            self._store.put_result(result.to_dict())
        self.audit.append({"record": "action_result", "result": result.to_dict()})
        return result

    def _finish(self, base: dict, status: str, code: str, message: Optional[str], *,
                request_status: Optional[str] = None, **changes) -> ActionResult:
        base = dict(base, **changes)
        if request_status is None:
            request_status = STATUS_ACCEPTED if status in (STATUS_APPLIED, STATUS_FAILED) else status
        result = ActionResult(request_status=request_status, status=status, result_code=code, result_message=message,
                              completed_at=_iso(self._clock()), **base)
        self._remember(result)
        self._by_key[result.idempotency_key] = result
        self._by_decision.setdefault(result.decision_id, result)   # a reuse rejection never replaces the original
        if self._store is not None:
            self._store.put_result(result.to_dict())
        self.audit.append({"record": "action_result", "result": result.to_dict()})
        return result

    def _call_adapter(self, session_id: str, profile: str, previous: str,
                      decision_id: Optional[str] = None) -> Tuple[Optional[AdapterOutcome], str, bool]:
        """Returns (outcome or None, adapter code, timed out). Exceptions become adapter_error."""
        started = time.monotonic()
        try:
            out = self.adapter.apply_profile(session_id, profile, previous=previous, deadline_s=self._deadline,
                                             decision_id=decision_id)
        except Exception:  # noqa: BLE001 - an adapter failure is a failed action, never a crash
            return None, CODE_ADAPTER_ERROR, False
        timed_out = (time.monotonic() - started) > self._deadline
        if not isinstance(out, AdapterOutcome):
            return None, CODE_ADAPTER_ERROR, timed_out
        return out, out.code, timed_out

    def _reset_states_after_restart(self, previous: Optional[str], current: str, now: str) -> int:
        """D-129: the adapter backend restarted, so no previously applied profile can have survived."""
        reset = 0
        for sid, st in list(self._states.items()):
            if st.adapter_instance != current:
                self._set_state(sid, SessionProfileState(sid, self._initial_profile, self._initial_profile,
                                                        PROFILE_SOURCE_RESET, False, st.applied_count, st.last_decision_id,
                                                        now, None, False))
                reset += 1
        self.audit.append({"record": "adapter_instance_changed", "controller_version": self.controller_version,
                           "previous": previous, "current": current, "reset_sessions": reset, "at": now})
        return reset

    def _apply(self, base: dict, state: SessionProfileState, profile: str) -> ActionResult:
        base["adapter_invoked"] = True
        sid = state.session_id
        out, adapter_code, timed_out = self._call_adapter(sid, profile, state.active_profile, base["decision_id"])
        base["adapter_code"] = adapter_code
        now = _iso(self._clock())
        notes = []
        if out is not None and out.instance_id is not None:
            if self._adapter_instance is not None and out.instance_id != self._adapter_instance:
                self._reset_states_after_restart(self._adapter_instance, out.instance_id, now)
                notes.append(f"adapter_instance_changed={out.instance_id}")
            if self._adapter_instance != out.instance_id and self._store is not None:
                self._store.set_meta("adapter_instance", out.instance_id)
            self._adapter_instance = out.instance_id
            state = self.profile_state(sid)
            if state.adapter_instance != out.instance_id:
                state = replace(state, adapter_instance=out.instance_id)
                self._set_state(sid, state)
        if out is not None and out.observed_previous is not None and out.observed_previous != state.active_profile:
            # the backend is authoritative about what it held before this call (controller restart, drift)
            notes.append(f"observed_previous={out.observed_previous}")
            state = replace(state, active_profile=out.observed_previous, last_valid_profile=out.observed_previous,
                            source=PROFILE_SOURCE_OBSERVED, uncertain=False, updated_at=now)
            self._set_state(sid, state)
            base["previous_profile"] = out.observed_previous
        suffix = ("; " + "; ".join(notes)) if notes else ""
        if out is not None and out.ok and (out.observed_profile in (None, profile)):
            changed = profile != state.active_profile
            self._set_state(sid, replace(
                state, active_profile=profile, last_valid_profile=profile, source=PROFILE_SOURCE_APPLIED,
                uncertain=False, applied_count=state.applied_count + 1, last_decision_id=base["decision_id"],
                updated_at=now))
            code = CODE_PROFILE_APPLIED if changed else CODE_PROFILE_ALREADY_ACTIVE
            message = out.detail if out.detail else ("profile applied" if changed else "profile already active")
            if timed_out:
                message = f"{message} (adapter exceeded its deadline)"
            return self._finish(base, STATUS_APPLIED, code, message + suffix, active_profile=profile,
                                profile_applied=True, profile_changed=changed)
        if out is not None and not out.ok and out.code == CODE_SESSION_NOT_FOUND:
            # D-131: the backend no longer holds the session; it ended before the action could apply
            self._set_state(sid, replace(state, closed_at_adapter=True, updated_at=now))
            return self._finish(base, STATUS_EXPIRED, CODE_SESSION_NOT_FOUND,
                                (out.detail or "the adapter backend holds no such live session") + suffix,
                                request_status=STATUS_ACCEPTED, active_profile=state.active_profile)
        # ---- failure: the active profile does not change ------------------------------------------
        if out is None:
            code, message, uncertain = CODE_ADAPTER_ERROR, "adapter raised or returned an invalid outcome", True
        elif out.ok:
            code, message, uncertain = (CODE_ADAPTER_VERIFICATION_MISMATCH,
                                        f"adapter observed {out.observed_profile} instead of {profile}", True)
        else:
            code = adapter_code if adapter_code in (CODE_ADAPTER_UNAVAILABLE, CODE_ADAPTER_TIMEOUT) else CODE_ADAPTER_ERROR
            if timed_out and code == CODE_ADAPTER_ERROR:
                code = CODE_ADAPTER_TIMEOUT
            message, uncertain = (out.detail or "adapter reported failure"), out.state_uncertain
        rollback = None
        if uncertain:
            restore, _, _ = self._call_adapter(state.session_id, state.last_valid_profile, state.active_profile)
            if restore is not None and restore.ok and restore.observed_profile in (None, state.last_valid_profile):
                rollback = ROLLBACK_RESTORED
                self._set_state(state.session_id, replace(state, active_profile=state.last_valid_profile,
                                                         uncertain=False, updated_at=now))
            else:
                rollback = ROLLBACK_FAILED
                self._set_state(state.session_id, replace(state, active_profile=state.last_valid_profile,
                                                         uncertain=True, updated_at=now))
        elif state.session_id not in self._states:
            self._set_state(state.session_id, state)
        current = self._states[state.session_id]
        return self._finish(base, STATUS_FAILED, code, message + suffix, active_profile=current.active_profile,
                            rollback=rollback)
