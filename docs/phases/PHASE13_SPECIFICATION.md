# Phase 13 Specification — RL Controller and Deception Action Execution

> **Historical (Phase 13, READY, `071a254`) — re-specified as `PHASE13_V2_SPECIFICATION.md` under the 2026-11-21 reconstruction (D-211–D-232, `docs/RECONSTRUCTION_PLAN.md`).** Its controller core and per-session extension mechanism are retained as the foundation; its three-profile scope (A, SAFE_BASELINE, G; B–F unsupported) is superseded by the action catalogue `cdp-actions-v2` (D-217).

**Project:** Autonomous Cyber Deception Platform Using Reinforcement Learning for Adaptive Honeynet Orchestration  
**Phase:** 13  
**Proposed branch:** `phase13-controller-action-execution`  
**Base:** The verified Phase 12 completion commit, which must descend from the approved Phase 11/12 history  
**Status:** Specification only — implementation requires explicit authorization

---

## 1. Objective

Implement the controller-mediated execution path for the nine actions already defined in Phase 11.

Phase 11 established the 144-state representation, nine-action registry, tabular Q-learning agent, and Q-table persistence. Phase 12 adds the intent-aware reward mechanism. Phase 13 makes the registered actions executable through a separate RL Controller and a controlled Cowrie integration.

The core separation must remain:

1. The Observation Builder produces the state.
2. The Q-learning agent selects an action.
3. The RL Controller validates the action and decides whether it may be applied.
4. A narrowly scoped Cowrie adapter applies the approved deception profile.
5. The controller records the requested, accepted/rejected, applied/failed outcome.

**The RL agent must never modify Cowrie directly.**

## 2. Mandatory Preconditions

Before implementation:

- Phase 12 must be completed and assessed `READY`.
- Phase 12 tests, experiment evidence, and final report must be available.
- Claude must inspect the actual repository state, Phase 11 action registry, Phase 12 decisions, and current Cowrie deployment.
- The Phase 13 branch must be created from the verified Phase 12 completion commit.
- If Phase 12 is `NOT READY` or `BLOCKED`, stop and report the dependency; do not implement Phase 13.
- Do not infer missing action semantics or invent profile behavior. Use the definitions and contracts already recorded in the repository. Identify any missing or contradictory definitions for user approval.

## 3. Scope

### 3.1 Controller action lifecycle

Implement a controller-owned lifecycle for every action request:

- Receive an action ID and the decision context required by the existing contracts.
- Validate action ID, state/context, current episode/session status, and request structure.
- Resolve the action through the existing action registry.
- Apply only an explicitly registered and allowlisted action.
- Return a structured result with a stable outcome status and reason.
- Record the request and outcome for audit and dashboard consumption.
- Handle duplicate requests idempotently where a stable request/transition identifier is available.
- Reject malformed, unknown, stale, or unsupported requests safely.
- Never silently convert an invalid action into another profile.

Use the existing nine action IDs and meanings without changing them:

| ID | Existing action |
|---:|---|
| 0 | No-op |
| 1 | Return-to-safe-profile |
| 2 | Profile A |
| 3 | Profile B |
| 4 | Profile C |
| 5 | Profile D |
| 6 | Profile E |
| 7 | Profile F |
| 8 | Profile G |

Do not add, remove, renumber, or redefine actions in this phase.

### 3.2 Profile application

Implement a controlled profile-application interface for the existing profiles.

- Read the actual profile definitions from the repository and approved decisions.
- Use an explicit allowlist mapping action IDs to profile identifiers and supported Cowrie settings/behaviors.
- Validate a profile before applying it.
- Make profile application deterministic and observable.
- Track the active profile separately from the Q-table state, using the existing controller/session lifecycle.
- No-op must preserve the current active profile.
- Return-to-safe-profile must select the already-defined safe baseline; do not treat it as No-op or Profile A.
- Reapplying the active profile should be idempotent.
- If application fails, report failure and preserve/restore the last known valid profile where technically possible.
- Do not claim that a profile was applied merely because it was requested or accepted.

Do not invent profile A–G behavior. If the repository does not contain enough concrete, testable profile definitions, stop before implementing Cowrie-specific changes and report exactly what is missing.

### 3.3 Cowrie integration

Integrate through a narrow adapter owned by the project, using a supported and verified mechanism for changing Cowrie deception behavior.

Before choosing the mechanism, inspect the installed Cowrie version, its extension/configuration model, container layout, and current deployment. Do not assume that changing a configuration file takes effect at runtime.

Requirements:

- Keep Cowrie and the controller inside the Ubuntu VM environment.
- Do not involve or modify the Windows host firewall.
- Do not execute attacker-supplied commands on the host or controller.
- Do not provide the RL agent with shell, Docker, filesystem, or unrestricted Cowrie administration access.
- Do not introduce arbitrary command execution as an action mechanism.
- Do not restart or recreate Cowrie as an unannounced side effect of a profile change.
- If a profile requires a restart or a mechanism that cannot be safely and reliably controlled, document it and stop for approval rather than implementing an unsafe workaround.
- Keep profile changes restricted to approved deception behavior; do not change networking, port exposure, credentials, host security settings, or containment rules.

### 3.4 Action outcomes and reward integration

Use the existing Phase 12 reward contract and evidence model.

Represent at least these distinct lifecycle outcomes, using repository-compatible names:

- `requested`
- `rejected`
- `failed`
- `applied`
- `no_op` (if needed to distinguish a successful no-op)

Rules:

- A request is not proof of application.
- Rejected, failed, or expired actions must be represented accurately for Phase 12 reward accounting.
- Do not double-count an outcome.
- Do not award successful-application semantics to a merely accepted request.
- Preserve the Phase 12 rule that simulated outcome rates are separate from real controller outcomes.
- Do not change the Phase 12 reward formula or its approved provisional values.

If Phase 12's current interfaces cannot represent the real controller outcome without changing protected behavior, stop and propose the smallest interface change for approval.

### 3.5 Safety boundaries

This phase is **not** the containment implementation.

- Do not implement IP blocking, firewall rules, session termination, process killing, host isolation, or other containment behavior.
- Do not modify D-033 or introduce a Safety Guard.
- Do not merge containment with deception-profile selection.
- Do not allow an RL action to disable, bypass, or weaken existing safety controls.
- Invalid or unavailable controller state must fail closed: reject the action and retain the last known valid profile.
- The controller must have a narrow allowlist and least-privilege access.

## 4. Interfaces and data contracts

Audit existing contracts before adding new ones. Reuse existing schemas and types wherever possible.

The controller result must expose enough structured information for tests, audit logs, Phase 12 reward integration, and a future dashboard. At minimum, capture:

- request/transition identifier;
- session and episode identifiers where available;
- action ID and resolved action name;
- requested profile and previously active profile;
- outcome status;
- reason/error code;
- whether the profile was actually applied;
- resulting active profile;
- request and completion timestamps;
- adapter/version information sufficient to interpret the result.

Do not log passwords, credentials, raw sensitive payloads, or unnecessary raw command content. Follow existing data-retention and sanitization decisions.

## 5. Testing and validation

Tests must cover the controller independently before any Cowrie integration test.

### Unit tests

- All nine action IDs resolve correctly.
- Unknown and malformed action IDs are rejected.
- No-op preserves the active profile.
- Return-to-safe-profile selects the defined safe baseline.
- Each profile action maps only to its approved profile.
- Reapplying a profile is idempotent.
- Invalid profile definitions are rejected.
- Adapter errors produce `failed`, not `applied`.
- Rejected/failed outcomes do not falsely update the active profile.
- Duplicate requests do not apply the same transition twice.
- Stale or closed-session requests are rejected.
- Logs/results are sanitized and structurally valid.
- No action can invoke containment or unrestricted command execution.

### Integration tests

- Agent action selection is passed to the controller without giving the agent direct Cowrie access.
- The controller validates and dispatches the selected action.
- The adapter applies a profile only through the verified supported mechanism.
- The resulting active profile matches the controller record.
- Failure paths preserve the last known valid profile.
- Phase 12 receives accurate action outcome evidence without changing its reward formula.
- No-op and safe-baseline behavior remain distinct.
- Existing Phase 11 and Phase 12 regression tests remain unchanged and pass.

### Cowrie VM tests

Only after unit and integration tests pass:

- Test in the isolated Ubuntu/Kali lab.
- Confirm the selected profile changes only the approved Cowrie deception behavior.
- Confirm the change is observable through a controlled test session.
- Confirm the profile can be returned to the safe baseline.
- Confirm controller or adapter failure does not expose host access or weaken isolation.
- Confirm no Windows host firewall changes occur.
- Record the Cowrie version, configuration, test procedure, logs, and results.

Do not use external targets or unauthorized systems.

## 6. Regression and compatibility requirements

- Preserve Phase 11's 144 states, nine action IDs, Q-learning algorithm, and Q-table persistence.
- Preserve Phase 12's reward formula, component definitions, ledger behavior, and evidence format.
- Do not retrain, replace, or modify DistilBERT.
- Do not change Phase 7–10 ingestion, normalization, classifier, or evaluation behavior.
- Do not modify the dataset or model artifacts.
- Do not change Docker networking or VM addressing unless a verified integration requirement is approved separately.
- Use standard-library dependencies unless the repository already has an approved dependency for the exact requirement.
- Run both established full regression suites and the phase-specific tests.
- Verify existing Phase 11/12 evidence and deterministic outputs remain reproducible where applicable.

## 7. Explicitly Out of Scope

- Implementing the dashboard.
- Implementing STIX/PDF reporting.
- Implementing or changing containment.
- Changing the state space, action space, or Q-learning algorithm.
- Retraining or changing DistilBERT.
- Adding new deception profiles or changing the meanings of A–G.
- Building a new attacker simulator.
- Introducing external CTI services.
- Adding unrestricted shell, Docker, firewall, or host-control capabilities.
- Refactoring unrelated modules or modifying protected earlier phases.

## 8. Documentation and evidence

Update only the relevant documentation:

- `ARCHITECTURE.md`: controller-mediated action execution path.
- `DECISIONS.md`: dated decisions only for changes explicitly approved within Phase 13.
- A Phase 13 report documenting implementation, test evidence, Cowrie integration results, limitations, and deviations.
- A controller/action execution contract document if no suitable existing document exists.

Record:

- changed files and rationale;
- action-to-profile mapping and its source in the existing project decisions;
- verified Cowrie integration mechanism and version;
- unit, integration, VM, and regression test results;
- action outcome examples;
- failure and rollback behavior;
- security boundary checks;
- unresolved issues and limitations.

Do not mark a profile as implemented unless its behavior was actually exercised and verified.

## 9. Acceptance criteria

Phase 13 can be marked `READY` only when all applicable criteria are supported by evidence:

1. The controller is the only component that applies actions.
2. The nine existing action IDs and meanings are preserved.
3. All actions have explicit, validated execution semantics; unsupported actions are clearly reported rather than falsely marked successful.
4. Profile application uses a verified, narrow, allowlisted Cowrie integration.
5. No-op, safe-baseline, and Profile A remain distinct.
6. Duplicate, invalid, stale, rejected, and failed requests are handled safely and accurately.
7. Actual application outcomes are recorded and correctly represented to Phase 12.
8. Failure preserves the last known valid profile where technically possible.
9. No containment, host firewall, or unrestricted host-control behavior is introduced.
10. Isolated Cowrie VM tests demonstrate the supported profile changes and safe return to baseline.
11. Phase 11 and Phase 12 regression tests pass.
12. Documentation and evidence are complete.

If the repository lacks approved profile definitions or Cowrie cannot safely support the required runtime behavior, the correct result is `BLOCKED` or `NOT READY`, with the exact missing evidence documented. Do not fabricate a `READY` result.

## 10. Implementation process

1. Audit Phase 12 completion and repository status.
2. Audit action definitions, profile semantics, controller interfaces, and Cowrie integration capabilities.
3. Report conflicts, missing decisions, and proposed minimal changes.
4. Wait for explicit user approval if any action semantics, profile behavior, interfaces, or safety boundaries need to change.
5. Create the Phase 13 branch from the verified Phase 12 completion commit.
6. Implement the smallest coherent change set.
7. Run unit tests, integration tests, isolated Cowrie VM tests, and full regression suites.
8. Inspect the final diff for scope violations and sensitive data.
9. Produce the evidence-backed Phase 13 report with `READY`, `NOT READY`, or `BLOCKED`.
10. Do not commit or push without explicit approval.

**Phase 13 must not begin implementation until Phase 12 is `READY` and the user explicitly authorizes Phase 13.**
