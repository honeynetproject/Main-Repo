# Phase 11 Specification

> **Historical (Phase 11 v1, READY) — superseded by `PHASE11_V2_SPECIFICATION.md` under the 2026-11-21 reconstruction (D-211–D-232, `docs/RECONSTRUCTION_PLAN.md`).** Its results and decisions stand as history; the 144-state space and the offline-only scope no longer govern new work.
## Observation Builder and Q-Table

**Project:** Autonomous Cyber Deception Platform Using Reinforcement Learning for Adaptive Honeynet Orchestration  
**Phase:** 11  
**Status:** Proposed specification — requires repository audit and approval  
**Primary components:** Observation Builder, State Encoder, Q-Learning Agent, Q-table persistence, Scripted Simulator

---

## 1. Objective

Phase 11 establishes the foundation of the platform's reinforcement-learning system.

It converts classifier predictions and session behavior into a structured observation, maps that observation into a discrete state, and allows a tabular Q-learning agent to select an action.

The phase must integrate with the existing Phase 7–10 implementation without changing completed functionality.

### Expected pipeline

```text
Cowrie Events
     |
     v
Event Normalizer
     |
     v
Session History
     |
     v
DistilBERT / ClassifierRouter
     |
     v
Observation Builder
     |
     v
State Encoder
     |
     v
Q-Learning Agent
     |
     v
Action Selection
     |
     v
RL Controller
```

The RL Controller remains responsible for validating and executing actions.

---

## 2. Scope

Phase 11 includes:

1. Observation Builder.
2. Six-feature state representation.
3. Deterministic state encoding and decoding.
4. Validation of all 144 possible states.
5. Nine-action registry.
6. Epsilon-greedy action selection.
7. Tabular Q-learning update.
8. Q-table persistence.
9. Offline scripted attacker simulator.
10. Automated testing and documentation.

### Out of scope

- Phase 12 reward-function implementation.
- DistilBERT training or fine-tuning.
- Changes to the original dataset or its labels.
- Changes to the Phase 9 classifier.
- Changes to Cowrie's core implementation.
- Firewall and containment implementation.
- Direct execution of actions by the RL agent.
- DQN or other neural reinforcement-learning algorithms.

---

## 3. State Space

The state representation consists of six discrete features.

| Feature | Values | Count |
|---|---|---:|
| Threat Tier | LOW, MEDIUM, HIGH | 3 |
| Session Phase | RECON, EXPLOIT, PERSIST | 3 |
| Attacker Profile | AUTOMATED, HUMAN | 2 |
| Behavioral Risk | SAFE, RISKY | 2 |
| Engagement Depth | SHALLOW, DEEP | 2 |
| Model Confidence | LOW, HIGH | 2 |

Total state combinations:

**3 × 3 × 2 × 2 × 2 × 2 = 144 states.**

The six-feature schema must not be changed without explicit approval.

---

## 4. Feature Derivation

The Observation Builder derives the six features from the classifier output and normalized session information.

### 4.1 Threat Tier

Initial risk thresholds:

- LOW: R < 0.3
- MEDIUM: 0.3 ≤ R < 0.7
- HIGH: R ≥ 0.7

The risk calculation must be documented and must distinguish threat risk from classifier confidence.

A high probability for Harmless must not automatically produce HIGH threat risk.

Missing or invalid predictions must be handled safely.

### 4.2 Session Phase

Use the established mapping:

| Predicted label | Phase |
|---|---|
| Discovery | RECON |
| Execution | EXPLOIT |
| Impact | EXPLOIT |
| Persistence | PERSIST |
| Defense Evasion | PERSIST |
| Other | Preserve previous reliable phase or documented fallback |
| Harmless | Preserve previous reliable phase or documented fallback |

Multi-label predictions must be handled deterministically.

### 4.3 Attacker Profile

Values:

- AUTOMATED
- HUMAN

Initial heuristic:

`command_rate > 10 commands/minute`

This is a behavioral heuristic, not proof of attacker identity.

Handle missing timestamps and zero-duration sessions safely.

### 4.4 Behavioral Risk

Values:

- SAFE
- RISKY

Derive from documented observed behavior and event indicators.

Do not claim that an attacker command actually modified the host. Cowrie's shell is emulated.

### 4.5 Engagement Depth

Values:

- SHALLOW
- DEEP

Initial rule:

- SHALLOW if session duration < 60 seconds OR command count < 5.
- DEEP if session duration ≥ 60 seconds AND command count ≥ 5.

Test exact boundaries.

### 4.6 Model Confidence

Values:

- LOW
- HIGH

Initial threshold:

`0.7`

The implementation must inspect the actual Phase 9 classifier output contract before deciding how confidence is derived.

Do not confuse confidence with threat risk.

---

## 5. State Encoding

Implement a deterministic mapping between the six feature values and integer state IDs.

Valid state IDs:

`0–143`

Requirements:

- Every valid combination maps to one unique ID.
- Encoding is deterministic.
- Decoding reconstructs the original features.
- Invalid values and IDs are rejected.
- All 144 combinations are tested.
- Round-trip consistency is verified.

Document the encoding order.

---

## 6. Action Space

Preserve the established nine actions and their IDs.

| ID | Action | Description |
|---:|---|---|
| 0 | No-op | Keep current response profile |
| 1 | Return-to-safe-profile | Restore restricted baseline |
| 2 | Profile A | Default / low interaction |
| 3 | Profile B | High engagement |
| 4 | Profile C | Delayed response |
| 5 | Profile D | Decoy-rich |
| 6 | Profile E | Verbose output / telemetry |
| 7 | Profile F | Persona / banner |
| 8 | Profile G | Contextual command responses |

Requirements:

- Preserve action IDs.
- Validate every selected action.
- No-op and Profile A must remain distinct.
- Return-to-safe must restore the restricted baseline.
- Profile E must not disable audit logging.
- Profile G must use allowlisted response templates.
- No action may execute arbitrary shell commands.

### Containment boundary

Containment is not an RL action.

The agent must not directly:

- Block source IPs.
- Terminate sessions.
- Modify firewall rules.
- Override containment decisions.

These remain outside the agent under the existing containment architecture.

---

## 7. Tabular Q-Learning

Implement standard tabular Q-learning.

Expected Q-table dimensions:

`144 × 9`

Use the existing project persistence approach where possible.

### Initial parameters

| Parameter | Value |
|---|---:|
| Learning rate (α) | 0.1 |
| Discount factor (γ) | 0.9 |

Both must be configurable.

### Action selection

Implement epsilon-greedy selection:

- Exploration selects an allowed action.
- Exploitation selects an action with the highest Q-value.
- Ties follow a documented policy.
- Randomness must support reproducible tests.

### Q-learning update

Use:

`Q(s,a) ← Q(s,a) + α[r + γ max Q(s',a') − Q(s,a)]`

Requirements:

- Support terminal transitions.
- Validate states, actions, and numerical inputs.
- Prevent invalid values from entering the Q-table.
- Test positive, negative, and zero rewards.
- Verify updates against manually calculated reference examples.

**Important:** Phase 11 accepts a reward through an interface. It does not implement the actual project reward function. That belongs to Phase 12.

---

## 8. Q-Table Persistence

Persist:

- Q-table values.
- State definitions and encoding version.
- Action IDs and descriptions.
- Learning parameters.
- Schema/version metadata.

Verify:

- Save and reload.
- Mapping consistency.
- Missing-file handling.
- Corrupted-file handling.
- Incompatible-version handling.
- Safe writes that do not destroy valid data.

Do not store attacker credentials or other secrets.

---

## 9. Scripted Attacker Simulator

Implement an offline simulator for repeatable RL episodes.

It must:

1. Generate controlled session observations.
2. Encode observations into states.
3. Select actions through the Q-learning agent.
4. Accept controlled test rewards.
5. Update the Q-table.
6. Support terminal episodes.
7. Produce reproducible results using fixed seeds.

Each transition log must contain:

- Episode ID.
- Step number.
- State ID and features.
- Action ID and description.
- Reward.
- Next state ID.
- Previous Q-value.
- Updated Q-value.
- Terminal flag and reason.

The simulator must not execute real shell commands or modify the host or firewall.

Simulated results must not be presented as proof of real-world effectiveness.

---

## 10. Integration

Integrate with the existing Phase 9 classifier and the existing event/session pipeline.

Requirements:

- Follow existing API contracts.
- Preserve all seven project labels.
- Support multi-label predictions.
- Handle incomplete sessions.
- Handle unavailable classifier output.
- Support rule-based fallback output.
- Avoid duplicating session-history logic.
- Route actions through the RL Controller.
- Keep containment separate.

Any missing or conflicting interface must be reported before introducing a new contract.

---

## 11. Testing

Create automated tests covering:

### Observation Builder
- All six features.
- Threshold boundaries.
- Missing and invalid inputs.
- Multi-label predictions.
- Other and Harmless handling.
- Confidence and threat-risk separation.
- Zero-duration sessions.
- Missing timestamps.

### State Encoder
- All 144 combinations.
- Deterministic encoding.
- Reverse decoding.
- No collisions.
- Invalid values.
- Round-trip consistency.

### Action Registry
- All nine actions.
- Correct IDs and descriptions.
- No-op versus Profile A.
- Return-to-safe behavior.
- Invalid actions.
- Containment separation.

### Q-Learning
- Exploration and exploitation.
- Reproducible random seeds.
- Tie handling.
- Bellman update calculations.
- Terminal transitions.
- Invalid rewards and numerical values.

### Persistence and Simulator
- Save and reload.
- Corrupted and missing files.
- Incompatible versions.
- Repeatable episodes.
- Correct transition logs.
- No external side effects.

Run the existing project regression tests. Do not remove or weaken tests to obtain a passing result.

---

## 12. Documentation

Create or update:

- `docs/phases/PHASE11_SPECIFICATION.md`
- Relevant architecture documentation.
- Relevant API documentation.
- `docs/DECISIONS.md`, only for approved decisions.

Document the feature derivation, state encoding, action registry, Q-learning algorithm, persistence, simulator, integration, and known limitations.

---

## 13. Acceptance Criteria

Phase 11 is READY only when:

| ID | Requirement |
|---|---|
| P11-01 | Six features are derived correctly |
| P11-02 | All 144 states are valid |
| P11-03 | Encoding is deterministic and reversible |
| P11-04 | Multi-label and fallback predictions are handled |
| P11-05 | All nine actions are registered and validated |
| P11-06 | Containment remains outside the action space |
| P11-07 | Epsilon-greedy selection works |
| P11-08 | Q-learning updates match reference calculations |
| P11-09 | Q-table persistence works |
| P11-10 | Simulator produces reproducible episodes |
| P11-11 | Transition logs contain required information |
| P11-12 | Existing API contracts remain compatible |
| P11-13 | Required tests and regression tests pass |
| P11-14 | Documentation is complete |
| P11-15 | No unauthorized changes to completed phases |

---

## 14. Readiness Assessment

Use exactly one status:

**READY:** All acceptance criteria are satisfied and supported by implementation and test evidence.

**NOT READY:** Implementation exists, but one or more acceptance criteria fail.

**BLOCKED:** Required specifications, dependencies, or approvals are missing.

Passing unit tests alone does not establish READY status.

---

## 15. Final Report

Provide:

1. Audit findings.
2. Implemented components.
3. Six-feature state schema.
4. Evidence for all 144 states.
5. Evidence for all nine actions.
6. Encoding and decoding results.
7. Q-learning implementation.
8. Persistence results.
9. Simulator results.
10. Integration results.
11. Tests passed, failed, and skipped.
12. Performance measurements.
13. Files created and modified.
14. Deviations from the specification.
15. Remaining issues.
16. Evidence for each acceptance criterion.

Do not stage, commit, or push changes without authorization.
