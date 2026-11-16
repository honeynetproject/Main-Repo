"""Phase 13: the real ``ControllerPort`` for the Phase 11 pipeline (D-106).

``DecisionPipeline(agent, port=ExecutingControllerPort(controller))`` routes every decision through
the controller. The submission record carries the controller's *final* status (applied, rejected,
failed or expired), never ``accepted`` as ``applied`` (D-031). The agent and the pipeline never see
the adapter: the port holds the controller, and only the controller holds the adapter.
"""
from __future__ import annotations

from typing import Optional

from ai_core.rl.controller_port import ActionRequest, ActionRequestError, SubmissionRecord

from .core import ActionResult, RLController


class ExecutingControllerPort:
    name = "controller"

    def __init__(self, controller: RLController, *, episode_id: Optional[str] = None):
        if not isinstance(controller, RLController):
            raise TypeError("ExecutingControllerPort needs an RLController")
        self._controller = controller
        self.episode_id = episode_id

    @property
    def controller(self) -> RLController:
        return self._controller

    def submit(self, request: ActionRequest) -> SubmissionRecord:
        if not isinstance(request, ActionRequest):
            raise ActionRequestError("submit() takes an ActionRequest")
        result = self._controller.submit(request, episode_id=self.episode_id)
        return SubmissionRecord(request.decision_id, request.idempotency_key, result.status, self.name)

    def result(self, decision_id: str) -> Optional[ActionResult]:
        return self._controller.result(decision_id)
