# Phase 9 — Implement the ClassifierRouter and Rule-Based Fallback

**Project:** Autonomous Cyber Deception Platform Using Reinforcement Learning for Adaptive Honeynet Orchestration  
**Phase:** 9  
**Part:** DistilBERT, fallback and five-command policy    
**Dependencies:** Phase 7 session reconstruction and Phase 8 model contract / inference package are complete and accepted.    
**Status:** Verified 2026-11-08 — evidence in `docs/phases/PHASE9_REPORT.md` (READY, limitations L1–L9)

---

## 1. Purpose

Implement a single **ClassifierRouter** that provides a stable classification interface to the rest of AI Core. It must use the already-trained model when the model is available and its output is valid. It must route to a deterministic rule-based fallback when model loading or inference fails.

Model unavailability must become a controlled degraded mode, not a system-wide failure. The Event Normalizer, Session Manager, dashboard, Controller, and independent Safety Guard must not stop simply because the classifier cannot load or return a valid prediction.

The completed phase must provide:

- One common classification interface.
- A validated model-inference path that reuses the Phase 8 artifacts and preprocessing contract.
- A deterministic, documented rule-based fallback.
- A common, traceable result structure for model and fallback outcomes.
- Explicit distinction between a valid `Harmless` prediction, an uncertain prediction, and a genuine inference failure.
- Automated tests demonstrating normal operation, fallback operation, and recovery.

## 2. Governing references and precedence

Read these files before implementation:

1. `CLAUDE.md`
2. `docs/PROJECT_CONTEXT.md`
3. `docs/ARCHITECTURE.md`
4. `docs/DECISIONS.md`
5. `docs/Autonomous_Cyber_Deception_Full_Implementation_Playbook.docx` — master implementation reference.
6. `docs/phases/PHASE7_SPECIFICATION.md` and the accepted Phase 7 implementation/tests.
7. `docs/phases/PHASE8_SPECIFICATION.md` and the accepted Phase 8 implementation/tests.
8. The generated Phase 8 model contract, recommended path: `docs/MODEL_CONTRACT.md`.
9. Any existing classification-result schema, model adapter, API schema, and related tests in the repository.

The implementation playbook remains the governing phase reference. This specification makes Phase 9 actionable; it does not authorize changes to the approved architecture, trained model, labels, or upstream schemas.

If the playbook, Phase 8 model contract, `DECISIONS.md`, and repository implementation conflict, do not silently choose one. Record the exact conflict and evidence, identify its impact, and request a decision before implementing a change that alters an approved contract.

## 3. Entry gate — verify Phase 7 and Phase 8 readiness

Do not begin Phase 9 implementation until the following have been verified:

### Phase 7 prerequisites

- The Event Normalizer and Session Manager have passed their acceptance criteria.
- The Session Manager exposes the accumulated session text / `full_session` in the training-compatible form established by Phase 8.
- Session identity is based on Cowrie's session ID.
- The session input can be retrieved consistently while a session is still active and is updated as new command events arrive.

### Phase 8 prerequisites

- A completed `MODEL_CONTRACT.md` (or equivalent approved document) exists.
- The actual input representation and exact preprocessing are known from the training code and saved artifacts.
- The model checkpoint and all required tokenizer/vectorizer/configuration/label artifacts are identified and loadable in the intended Ubuntu/AI Core runtime.
- The actual label order, output dimensions, multi-label/single-label semantics, score conversion, and thresholds are established.
- A reusable Phase 8 model loader/inference adapter exists and has passed reference comparisons against the original training pipeline.
- CPU inference has been tested in the intended runtime.

If any critical Phase 8 item is missing, ambiguous, or failed, Phase 9 is **BLOCKED**. Do not compensate by guessing preprocessing, fabricating scores, creating a replacement model, or hard-coding a different label map.

## 4. Scope

### 4.1 In scope

- Audit and reuse the Phase 8 model-loading and inference implementation.
- Implement the `ClassifierRouter` interface.
- Implement a deterministic rule engine for explicit observable command patterns and event/session conditions.
- Validate model outputs before returning them.
- Route genuine model failures to the fallback.
- Represent uncertain or ambiguous outcomes without confusing them with inference failures.
- Return consistent result information regardless of which classification path was used.
- Record classification method, status, model version, latency, rule evidence, and failure reason where applicable.
- Add structured, privacy-conscious logging and automated tests.
- Verify that normalizer, dashboard, controller, and independent safety/containment functionality remain operational when model inference is unavailable.

### 4.2 Out of scope

Do not implement the following in Phase 9:

- Model retraining, fine-tuning, changing architecture, or replacing the trained model.
- Rewriting the Phase 8 preprocessing pipeline or model contract.
- Prefix-policy evaluation or choosing a five-, ten-, or fifteen-command inference checkpoint; this is Phase 10.
- Observation Builder or the six-feature RL state encoder; this is Phase 11.
- Q-learning, reward calculation, action selection, or controller action execution.
- Containment decisions, session termination, or IP blocking.
- A separate CTI Engine, external threat-intelligence integration, or additional ML model.
- Unrelated changes to Cowrie, Docker Compose, deployment, dashboard, or repository architecture.

The ClassifierRouter returns classification information. It does not make RL decisions or execute any response action.

## 5. Required interface

The implementation playbook specifies one interface:

```python
classify(session_id, command_text, metadata)
```

Use this interface unless the repository already has an approved typed equivalent; do not create a competing public interface.

### Input semantics

- `session_id`: the authoritative Cowrie session ID from Phase 7. It is a correlation identifier, not a label or feature.
- `command_text`: the complete accumulated session text supplied for classification, constructed using the exact Phase 8 model contract. Do not assume it is only the most recent command. The caller's checkpoint/frequency policy is outside Phase 9.
- `metadata`: a typed, documented object containing only the contextual fields that the implementation genuinely needs. Inspect existing Phase 7 and shared schemas before adding fields. Do not pass fabricated values or unneeded raw event payloads.

Input validation must reject or explicitly handle a missing session ID, invalid types, malformed text, and empty input. Empty input must never be silently classified as `Harmless`.

### Model integration

- Reuse the Phase 8 loader/adapter and the exact preprocessing in `MODEL_CONTRACT.md`.
- Load the model once during AI Core/router initialization, not on every call to `classify()`.
- Validate the returned output against the Phase 8 model contract before accepting it.
- Do not duplicate the tokenizer, vectorizer, text cleaner, label map, threshold logic, or model-loading implementation.
- If a Phase 8 adapter error occurs, preserve the underlying failure category for routing and diagnostics without exposing sensitive raw text in logs.

## 6. Common classification-result contract

Every call must return a typed, serializable result conforming to the repository's approved shared classification schema.

At minimum, the result must communicate:

| Required information | Meaning |
|---|---|
| Session identity | The originating `session_id`. |
| Labels | The predicted project label(s), in the frozen model/project label mapping. Multiple labels must be supported where the trained task is multi-label. |
| Score information | Per-label model scores/probabilities only when produced by the validated model pipeline; otherwise identify that scores are heuristic or omit them. |
| Rule evidence | Explicit matched rule IDs/reasons and relevant safe evidence for fallback or supplementary rule results. |
| Classification method | Whether the result came from the trained model, rule fallback, model plus supplementary rule evidence, or no available classifier. |
| Status | Whether the result is valid, uncertain, degraded/fallback, unavailable, or invalid due to input, using the repository's established enum/schema where one exists. |
| Model version | The model/checkpoint identity when model inference was used; clearly indicate unavailable/not applicable for pure fallback. |
| Latency | Measured classification latency and documented units. Include the route used where possible. |
| Failure reason | A structured failure category/message when model loading or inference failed; null/not applicable for a normal valid model result. |

**Schema rule:** Inspect the repository for an already-frozen classification-result schema first. Reuse it. If no approved schema exists, present a proposed schema and enum values during the audit and obtain approval before freezing a new shared contract. Do not silently create field names or status values that conflict with Phase 0/API contracts.

### Result semantics that must be preserved

1. A valid model prediction of `Harmless` is a normal model result, not an error and not a reason to invoke fallback.
2. A valid model result may contain more than one attack-intent label, in accordance with the actual Phase 8 output semantics.
3. Model probabilities/scores must retain the meaning established in Phase 8. Do not call a heuristic fallback score a calibrated model probability.
4. Rule fallback outputs must be clearly marked as heuristic and accompanied by `rule_evidence`.
5. If the result is ambiguous, mark it `uncertain`; do not force a label merely to fill a field.
6. If no rule matches after a genuine model failure, return an uncertain/unavailable result according to the approved schema. **Never convert “no rule matched” into `Harmless`.**
7. If neither model nor rule engine can produce a valid classification, return an explicit unavailable/error result. Do not fabricate a prediction.

## 7. ClassifierRouter behaviour

Implement the routing logic as a clear, testable state machine or equivalent control flow.

### 7.1 Startup and initialization

1. Initialize the router without making AI Core dependent on successful model loading.
2. Attempt to initialize/load the Phase 8 model adapter once.
3. If the model loads and passes a startup validation/smoke check, mark it available.
4. If model loading fails, record a structured failure, mark the model `unavailable`, and initialize the deterministic rule fallback.
5. Do not stop the Event Normalizer, Session Manager, dashboard, Controller, or independent Safety Guard because of model-load failure.
6. If the rule engine also fails to initialize, expose classifier status as unavailable/degraded and preserve the rest of the application. Do not claim fallback readiness.
7. Expose an internal health/status representation so operators and tests can determine whether the model, fallback, or both are available.

### 7.2 Per-request routing

For each valid request:

1. Validate the request and session input.
2. If the model is available, call the Phase 8 adapter using the exact model contract.
3. Validate output structure, dimensions, label alignment, score semantics, finite values, and any other Phase 8 contract constraints.
4. If output is valid and unambiguous, return a model-based result.
5. If output is valid but ambiguous, represent it as `uncertain`. Rules may be run as supplementary evidence if this behaviour is documented and does not overwrite or misrepresent the model output.
6. Invoke the rule fallback on genuine model loading/inference failures, including:
   - model unavailable at startup;
   - model/checkpoint loading failure or corrupt/missing required artifact;
   - inference exception;
   - tokenization/vectorization failure;
   - inference timeout;
   - invalid output dimensions/shape;
   - missing/misaligned labels;
   - NaN, infinity, or otherwise invalid scores.
7. Return the common result structure with method, status, timing, model identity where relevant, and failure information.
8. Do not repeatedly reload the model on every request. Recovery/reinitialization must use an explicit, controlled lifecycle (for example, a service restart or a dedicated reload operation if one already exists and is approved).

### 7.3 Timeout handling

The playbook requires timeout behaviour to be tested. Implement a bounded inference timeout using a mechanism appropriate to the actual runtime. Do not assume that cancelling a Python thread stops the underlying model call. If safe cancellation cannot be guaranteed in the current process model, document the limitation and propose a safe process-level or service-level approach for approval. A timed-out request must route to fallback or return a controlled unavailable result, and must not leave the router falsely reporting that the prediction succeeded.

### 7.4 Failure isolation and recovery

- A classifier failure must not terminate the normalizer/session manager process or corrupt stored events/sessions.
- Fallback results must be distinguishable from model results in persistence and logs.
- A model recovery/restart test must demonstrate that the router can return to model-backed classification after a valid model becomes available through the supported lifecycle.
- Do not attempt uncontrolled repeated checkpoint loads or unbounded retries.
- Keep Safety Guard/containment evaluation independent of classifier availability. Do not implement containment inside the ClassifierRouter.

## 8. Rule-based fallback requirements

The fallback must be deterministic, explainable, local, and bounded.

### 8.1 Rule design

- Use explicit observable command patterns and event/session conditions that are relevant to the project's seven labels.
- Build rules from documented project requirements, inspected training examples/fixtures, and reviewable evidence. Do not invent broad rules solely to make every input receive a label.
- Each rule must have a stable rule ID, description, matching condition, intended label/evidence, and test cases.
- Rule matching must be deterministic: the same input and metadata must yield the same rule evidence and result.
- Support multiple matching rules/labels where justified by the multi-label project design; do not force a single label if evidence supports more than one.
- Handle rule priority/conflicts explicitly and document the rationale. Do not silently discard conflicting evidence.
- Rules may inspect command text and approved normalized metadata only. They must not execute commands, access external networks, alter Cowrie, modify firewall rules, or take response actions.
- Rules must be safe against malformed/untrusted command text and must have bounded processing cost for long input.

### 8.2 Fallback score semantics

- Prefer returning matched labels and `rule_evidence`.
- If the shared schema requires numeric values, mark them explicitly as heuristic/coarse rule scores and document their scale and meaning.
- Do not present rule scores as calibrated DistilBERT probabilities or compare them numerically with model probabilities unless a separately approved calibration method exists.
- A rule non-match means “no rule evidence found”; it does not prove the session is harmless.
- A fallback must not use an absence of malicious indicators as proof of `Harmless`.

### 8.3 Rule documentation

Create or update one rule catalogue at an appropriate existing path (recommended: `ai_core/...` implementation plus `docs/CLASSIFICATION_RULES.md` for the human-readable catalogue). Do not create duplicate rule catalogues if the repository already has one.

For each rule document:

| Field | Required content |
|---|---|
| Rule ID | Stable unique identifier. |
| Rule version | Version or revision. |
| Description | What observable behaviour it detects. |
| Pattern/condition | Exact matching logic or a precise description linked to code. |
| Label/evidence | Which project label(s) it supports and why. |
| Evidence source | Project fixture, captured event, or documented requirement supporting the rule. |
| Priority/conflicts | How overlapping matches are handled. |
| Limitations | Known false-positive/false-negative risks. |
| Tests | Positive, negative, and boundary test references. |

Do not overstate that a rule proves a real-world attacker tactic. Cowrie command activity is observed within an emulated honeypot shell.

## 9. Logging, privacy, and observability

Use structured logs. At minimum, record safe correlation and diagnostic fields such as:

- `session_id` or a safe correlation reference;
- classification method and status;
- model version when relevant;
- latency and timeout indicator;
- fallback rule IDs/evidence category;
- structured failure category and sanitized error summary.

Do not routinely log full `command_text`, complete `full_session`, credentials, or raw event payloads. Do not log model weights or dataset contents. Avoid dumping stack traces or exception messages if they may include sensitive input; retain detailed diagnostic information only in a controlled, sanitized form.

Failures must be observable without causing a log storm. Repeated identical failures should be rate-limited or aggregated if the existing logging framework supports it, without hiding the failure state.

## 10. Integration boundaries

The ClassifierRouter is an internal AI Core module.

- Phase 7 Session Manager supplies cumulative session text and metadata.
- The ClassifierRouter calls the Phase 8 model adapter and/or the deterministic rule engine.
- The ClassifierRouter returns a common typed result to its caller.
- Phase 11 Observation Builder will consume classifier output later; Phase 9 must not implement state encoding.
- The Controller and Safety Guard remain separate. The ClassifierRouter does not send action requests, block IPs, terminate sessions, or alter Cowrie.
- Follow the project's decision to use direct typed Python calls inside AI Core. Do not create a separate HTTP microservice for the router.

Do not assume a five-command classification checkpoint in this phase. Phase 10 will evaluate prefix quality and select the inference cadence based on evidence.

## 11. Automated test requirements

Use the repository's existing test conventions and fixtures. Use `pytest` if it is already the project standard or the playbook requires it. Include unit tests with controlled fakes/mocks and integration tests using the actual Phase 8 artifact where available.

At minimum, implement tests for:

### 11.1 Normal model operation

- Model loads once during initialization.
- A valid input is preprocessed by the Phase 8 adapter, not by a duplicate preprocessing implementation.
- Valid model output is returned with correct label order and output semantics.
- Multi-label output is preserved where supported by the model contract.
- A valid `Harmless` result is returned as a normal model result and does not trigger fallback.
- Latency and model version are populated correctly.
- Repeated classifications do not reload the checkpoint.

### 11.2 Model failure and fallback

- Model files missing.
- Corrupt/incompatible checkpoint.
- Required tokenizer/vectorizer or companion artifact missing.
- Model load exception.
- Inference exception.
- Tokenizer/vectorizer exception.
- Inference timeout.
- Invalid output dimensions/shape.
- Label count/order mismatch.
- NaN or infinite model output.
- Malformed input text.
- Empty session input.
- Very long session input, including Phase 8 truncation/length rules.
- Each genuine model failure invokes the fallback or produces a controlled unavailable result if fallback is unavailable.
- Fallback result is explicitly marked as heuristic and includes rule evidence.
- A rule non-match does not return `Harmless` by default.
- Multiple matching rules are represented according to the documented multi-label/conflict policy.
- A rule-engine exception is contained and does not crash the rest of AI Core.

### 11.3 Uncertainty and result semantics

- A valid but ambiguous model prediction is marked uncertain.
- Optional supplementary rules do not overwrite or mislabel the original model output.
- Valid `Harmless` is not confused with inference failure.
- Fallback heuristic scores cannot be serialized as calibrated model probabilities.
- No label or score is fabricated when neither path can classify.

### 11.4 Availability, isolation, and recovery

- The application starts when model loading fails, provided the fallback is available.
- The normalizer/session persistence remains operational during model failure.
- Dashboard and Controller startup/health are not coupled to successful model initialization.
- Independent Safety Guard behaviour remains available when the classifier is unavailable.
- After a supported model restart/reinitialization, a valid model prediction can be produced again.
- Repeated model failures do not trigger unbounded reload loops or unbounded retries.

### 11.5 Privacy and observability

- Structured logs include the necessary method/status/timing/failure details.
- Logs do not contain the complete raw session text, passwords, or raw Cowrie event payloads.
- Failure reporting is informative and does not create an uncontrolled log flood.

## 12. Integration and regression validation

After unit tests pass, run an integration test using a real Phase 7 session snapshot and the real Phase 8 model artifact in the target Ubuntu/AI Core environment.

Verify both routing paths:

1. **Model available:** a known input produces a valid model-backed result that conforms to `MODEL_CONTRACT.md`.
2. **Model unavailable:** deliberately make the model unavailable in a controlled test configuration; the router returns a clearly marked fallback result while event ingestion and session persistence continue.

Then run regression tests for Phase 7 event ingestion/session construction and Phase 8 model reference inference. Do not alter real Cowrie logs or working deployment configuration to simulate a model failure. Use test configuration, fixtures, or an isolated test process.

Do not claim end-to-end platform readiness in Phase 9. The Observation Builder, Q-learning agent, Controller action application, and later integration phases are downstream work.

## 13. Required deliverables

At the end of Phase 9, provide:

1. ClassifierRouter implementation using the approved internal interface.
2. Reusable integration with the Phase 8 model loader/adapter.
3. Deterministic rule-based fallback implementation.
4. Human-readable rule catalogue, unless an existing maintained catalogue is already present.
5. Common classification-result schema or a verified implementation of the existing schema.
6. Structured logging and classifier health/status information.
7. Unit, negative, failure-path, recovery, and integration tests.
8. Test fixtures that do not expose credentials or unnecessary sensitive raw sessions.
9. Updated documentation describing routing, failure behaviour, rule semantics, and limitations.
10. A Phase 9 verification report with actual commands, test outcomes, evidence locations, and unresolved issues.

## 14. Acceptance criteria — mandatory release gate

Phase 9 may be marked **READY** only when all of the following are demonstrated:

- [ ] Phase 7 and Phase 8 entry gates are satisfied with evidence.
- [ ] One `classify(session_id, command_text, metadata)` interface (or approved typed equivalent) is used.
- [ ] The Phase 8 model adapter and exact training preprocessing are reused; there is no duplicate or divergent pipeline.
- [ ] Model loading happens once per initialization, not for every inference call.
- [ ] Model load failure does not stop the normalizer, dashboard, Controller, or independent Safety Guard.
- [ ] Model inference is used only when its output passes all validation checks.
- [ ] All required genuine model failure modes are routed to fallback or an explicit unavailable result.
- [ ] Rule fallback is deterministic, documented, bounded, and supported by positive/negative tests.
- [ ] Rule evidence and heuristic score semantics are clearly distinguished from model probabilities.
- [ ] Valid `Harmless`, uncertainty, inference failure, and no-rule-match cases are all distinguished correctly.
- [ ] No-rule-match never becomes an invented `Harmless` prediction.
- [ ] The common result conforms to the repository's approved schema and preserves required traceability fields.
- [ ] Model recovery/restart is tested.
- [ ] Real-artifact integration tests and Phase 7/8 regression tests pass, or any unavailable test is explicitly reported as a blocker.
- [ ] Privacy/logging tests show that raw full-session text and credentials are not exposed in routine logs.
- [ ] Final code review and Git diff review show no unrelated changes, secrets, or raw logs staged/committed.
- [ ] The verification report includes evidence; no test is marked passed unless it was actually run.

A failed required test, missing real model artifact, unresolved Phase 8 contract, unvalidated rule output, or schema conflict means **NOT READY** or **BLOCKED**. Do not downgrade a failed criterion to a warning merely to pass the phase.

## 15. Mandatory self-evaluation and verification procedure

Claude Code must evaluate its own implementation before reporting completion. It must not treat code generation or a successful import as proof of correctness.

### Step A — Pre-implementation audit

- Inspect current repository status and relevant files.
- Verify Phase 7/8 acceptance evidence and the model contract.
- Identify existing code to reuse and exact files to create/modify.
- Identify dependency, schema, label-order, and failure-isolation risks.
- Present an implementation plan and stop for the user's approval before modifying files.

### Step B — Staged implementation

- Implement the model adapter integration, router, fallback, result handling, and tests in small reviewable stages.
- Run focused tests after each stage.
- Keep changes within Phase 9 scope.
- Do not alter approved schemas or upstream code without documenting the conflict and obtaining approval.

### Step C — Independent self-review

After implementation, inspect the resulting code as if reviewing another developer's pull request:

1. Trace one successful model-backed request end to end.
2. Trace each failure path from detection to fallback result.
3. Confirm valid `Harmless` does not invoke fallback.
4. Confirm ambiguous model output is not silently converted into a definitive label.
5. Confirm rule scores/evidence are never represented as calibrated model probabilities.
6. Confirm no-rule-match does not become `Harmless`.
7. Confirm model loading is not repeated per request.
8. Confirm fallback failure cannot crash the normalizer or unrelated services.
9. Confirm privacy-safe logging and no arbitrary execution/network behaviour in rules.
10. Review the complete Git diff for regressions, unrelated edits, secrets, and raw logs.

### Step D — Run and record tests

- Run all Phase 9 unit and integration tests.
- Run relevant Phase 7 regression tests.
- Run Phase 8 real-artifact reference tests.
- Run failure-injection tests for model unavailable/corrupt/timeout/invalid-output cases.
- Record the exact command, environment, exit code, pass/fail/skip count, and evidence path for each test group.
- If a test cannot run because an artifact, dependency, or environment is missing, identify it as `BLOCKED` and state what is needed. Do not replace it with a mock and call the real-artifact test passed.
- Fix discovered issues and rerun the affected tests. Report both the original failure and the final result; do not hide failures.

### Step E — Final readiness report

The final report must include:

- Summary of implemented behaviour.
- Files created/modified and why.
- Model and fallback routing flow.
- Result-schema description and compatibility evidence.
- Rule catalogue and known limitations.
- Tests executed, exact commands, outcomes, and evidence locations.
- Phase 7/8 regression results.
- Resource/latency observations if measured during integration.
- Known issues, skipped tests, blockers, and residual risks.
- A requirement-by-requirement acceptance checklist.
- Final status: **READY**, **NOT READY**, or **BLOCKED**.

Claude must use **READY** only if every mandatory acceptance criterion is verified. Otherwise, use **NOT READY** or **BLOCKED**, explain why, and list the remaining work. Do not declare Phase 9 ready based only on code completion, a passing subset of tests, or an unverified claim.

---

## 16. Claude Code execution instruction

When instructed to execute Phase 9:

1. Read `CLAUDE.md`, all project context/architecture/decision documents, the implementation playbook, the Phase 7 and Phase 8 specifications, the accepted implementation/tests for those phases, and the Phase 8 `MODEL_CONTRACT.md`.
2. Perform the pre-implementation audit described in Section 15, Step A.
3. Present the audit and implementation plan. **Do not modify files until the user explicitly approves the plan.**
4. After approval, implement Phase 9 in staged steps, perform all required tests and self-review, and deliver the final readiness report.
5. Do not begin Phase 10 or any downstream phase without a separate instruction.
