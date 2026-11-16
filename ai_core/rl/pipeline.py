"""Phase 11: one decision for one session snapshot (offline; D-105, D-106, D-107).

    session row + classification dict
        -> ObservationBuilder (six features, D-095..D-101)
        -> state ID (cdp-state-v1)
        -> QLearningAgent.select_action
        -> ActionRequest (Phase 0 v1.0)
        -> ControllerPort.submit (Phase 11: the recording port, status "requested")

The pipeline holds each session's carry-over memory (last reliable phase and threat tier) in this
process only. It does not call the classifier: the caller passes ``router.classify(...).to_dict()``
(or ``None`` before the first classification), so no module here imports the classifier package.
It does not update the Q-table, because live rewards belong to Phase 12, and it is not connected
to ``ai_core.ingest`` (D-107).
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Callable, Dict, Mapping, Optional, Tuple

from ai_core.observations.builder import BuildResult, ObservationBuilder, SessionMemory, utc_now_iso

from .actions import REGISTRY, ActionRegistry
from .agent import QLearningAgent, Selection
from .controller_port import ActionRequest, ControllerPort, RecordingControllerPort, SubmissionRecord

IDEMPOTENCY_PREFIX = "cdp-dec-"


@dataclass(frozen=True)
class Decision:
    decision_id: str
    session_id: str
    build: BuildResult
    selection: Selection
    request: ActionRequest
    submission: SubmissionRecord

    @property
    def state_id(self) -> int:
        return self.build.state_id

    @property
    def action_id(self) -> int:
        return self.selection.action_id

    def to_dict(self, registry: ActionRegistry = REGISTRY) -> dict:
        spec = registry.get(self.selection.action_id)
        return {"decision_id": self.decision_id, "session_id": self.session_id,
                "observation": self.build.observation.to_dict(), "derivation": self.build.derivation.to_dict(),
                "state_id": self.state_id, "action_id": spec.action_id, "action_code": spec.code,
                "action_description": spec.description, "selection_mode": self.selection.mode,
                "q_values": list(self.selection.q_values), "tied_actions": list(self.selection.tied_actions),
                "action_request": self.request.to_dict(), "submission": self.submission.to_dict()}


def _new_uuid() -> str:
    return str(uuid.uuid4())


class DecisionPipeline:
    def __init__(self, agent: QLearningAgent, *, port: Optional[ControllerPort] = None,
                 builder: Optional[ObservationBuilder] = None, registry: ActionRegistry = REGISTRY,
                 id_factory: Callable[[], str] = _new_uuid, clock: Callable[[], str] = utc_now_iso):
        self.agent = agent
        self.port = port if port is not None else RecordingControllerPort(registry)
        self.builder = builder if builder is not None else ObservationBuilder(id_factory=id_factory, clock=clock)
        self.registry = registry
        self._id_factory = id_factory
        self._clock = clock
        self._memory: Dict[str, SessionMemory] = {}

    def memory(self, session_id: str) -> SessionMemory:
        return self._memory.get(session_id, SessionMemory())

    def forget(self, session_id: str) -> None:
        """Drop a session's carry-over (e.g. once it is closed and fully processed)."""
        self._memory.pop(session_id, None)

    def decide(self, session_row: Mapping, classification: Optional[Mapping] = None) -> Decision:
        sid = session_row.get("session_id") if isinstance(session_row, Mapping) else None
        build = self.builder.build(session_row, classification, self._memory.get(sid) if isinstance(sid, str) else None)
        sid = build.observation.session_id
        self._memory[sid] = build.memory
        selection = self.agent.select_action(build.state_id)
        decision_id = self._id_factory()
        spec = self.registry.validate(selection.action_id, {})
        reasons: Tuple[str, ...] = tuple(build.derivation.reason_codes) + (f"selection_{selection.mode}",
                                                                            f"action_{spec.code}")
        request = ActionRequest(decision_id=decision_id, idempotency_key=IDEMPOTENCY_PREFIX + decision_id,
                                session_id=sid, state_id=build.state_id, action_id=selection.action_id,
                                requested_at=self._clock(), reason_codes=reasons, parameters={})
        submission = self.port.submit(request)
        return Decision(decision_id, sid, build, selection, request, submission)
