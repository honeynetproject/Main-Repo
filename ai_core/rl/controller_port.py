"""Phase 11: the hand-off from the RL decision to the Controller (D-030, D-031, D-106).

The Controller (Phase 13) validates and applies actions; it does not exist yet. Phase 11 therefore
defines the request record (Phase 0 ``action-request`` v1.0) and a ``ControllerPort`` interface, and
ships only ``RecordingControllerPort``, an in-memory port that records each request with lifecycle
status ``requested``. Nothing in Phase 11 reports ``accepted`` or ``applied``; there is no network
client.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Dict, List, Mapping, Protocol, Tuple, runtime_checkable

from ai_core.observations.encoder import validate_state_id

from .actions import REGISTRY, ActionRegistry

ACTION_REQUEST_SCHEMA_VERSION = "1.0"     # phase0_contracts/schemas/action-request.schema.json
STATUS_REQUESTED = "requested"            # D-031 lifecycle; the only status Phase 11 can produce
MIN_IDEMPOTENCY_KEY_LEN = 8


class ActionRequestError(ValueError):
    pass


@dataclass(frozen=True)
class ActionRequest:
    decision_id: str
    idempotency_key: str
    session_id: str
    state_id: int
    action_id: int
    requested_at: str
    reason_codes: Tuple[str, ...] = ()
    parameters: Mapping = field(default_factory=dict)
    schema_version: str = ACTION_REQUEST_SCHEMA_VERSION

    def __post_init__(self):
        try:
            if str(uuid.UUID(self.decision_id)) != self.decision_id:
                raise ValueError
        except (ValueError, TypeError, AttributeError):
            raise ActionRequestError("decision_id must be a canonical UUID string") from None
        if not isinstance(self.idempotency_key, str) or len(self.idempotency_key) < MIN_IDEMPOTENCY_KEY_LEN:
            raise ActionRequestError("idempotency_key must be a string of at least 8 characters")
        if not isinstance(self.session_id, str) or not self.session_id:
            raise ActionRequestError("session_id must be a non-empty string")
        try:
            validate_state_id(self.state_id)
            REGISTRY.validate(self.action_id, self.parameters)
        except ValueError as e:
            raise ActionRequestError(str(e)) from None
        if not isinstance(self.reason_codes, tuple) or not all(isinstance(r, str) for r in self.reason_codes):
            raise ActionRequestError("reason_codes must be a tuple of strings")
        try:
            parsed = datetime.fromisoformat(self.requested_at)
        except (TypeError, ValueError):
            raise ActionRequestError("requested_at must be an ISO-8601 date-time") from None
        if parsed.tzinfo is None:
            raise ActionRequestError("requested_at must carry a timezone")
        if self.schema_version != ACTION_REQUEST_SCHEMA_VERSION:
            raise ActionRequestError("schema_version must be 1.0")

    def to_dict(self) -> dict:
        return {"schema_version": self.schema_version, "decision_id": self.decision_id,
                "idempotency_key": self.idempotency_key, "session_id": self.session_id,
                "state_id": self.state_id, "action_id": self.action_id, "parameters": dict(self.parameters),
                "reason_codes": list(self.reason_codes), "requested_at": self.requested_at}


@dataclass(frozen=True)
class SubmissionRecord:
    decision_id: str
    idempotency_key: str
    status: str
    port: str

    def to_dict(self) -> dict:
        return {"decision_id": self.decision_id, "idempotency_key": self.idempotency_key, "status": self.status,
                "port": self.port}


@runtime_checkable
class ControllerPort(Protocol):
    name: str

    def submit(self, request: ActionRequest) -> SubmissionRecord: ...


class RecordingControllerPort:
    """In-memory port: validates and records requests, applies nothing, reports ``requested``.
    A repeated idempotency key returns the first record and is not recorded twice."""
    name = "recording"

    def __init__(self, registry: ActionRegistry = REGISTRY):
        self._registry = registry
        self._requests: List[ActionRequest] = []
        self._by_key: Dict[str, SubmissionRecord] = {}

    def submit(self, request: ActionRequest) -> SubmissionRecord:
        if not isinstance(request, ActionRequest):
            raise ActionRequestError("submit() takes an ActionRequest")
        self._registry.validate(request.action_id, request.parameters)
        if request.idempotency_key in self._by_key:
            return self._by_key[request.idempotency_key]
        record = SubmissionRecord(request.decision_id, request.idempotency_key, STATUS_REQUESTED, self.name)
        self._requests.append(request)
        self._by_key[request.idempotency_key] = record
        return record

    @property
    def requests(self) -> Tuple[ActionRequest, ...]:
        return tuple(self._requests)
