# Phase 12 Specification — Implement and Test the Intent-Aware Reward Function

> **Historical (Phase 12 v1, READY) — superseded by `PHASE12_V2_SPECIFICATION.md` under the 2026-11-21 reconstruction (D-211–D-232, `docs/RECONSTRUCTION_PLAN.md`).**

## 1. Objective

Implement and validate the intent-aware reward function for the existing tabular Q-learning agent.

The reward function must encourage useful intelligence collection and appropriate deception behavior while discouraging unnecessary resource consumption, repeated low-value activity, risky behavior, and unbounded session duration.

Phase 12 builds directly on the Phase 11 implementation.

The result must be a deterministic, bounded, explainable, and testable reward calculation that can be used by the existing Q-learning agent and offline simulator.

## 2. Dependencies

Phase 12 depends on:

- Completed Phase 11 Observation Builder and 144-state encoder.
- Existing nine-action registry.
- Existing tabular Q-learning agent and Bellman update.
- Existing Phase 11 reward interface.
- Existing scripted attacker simulator.
- Existing Phase 11 decisions and architecture.

Before implementation, inspect the actual Phase 11 reward interface, simulator, action registry, and Q-table implementation. Reuse them rather than creating duplicate components.

## 3. Reward Function

Preserve the seven reward components from the original project proposal:

1. Engagement reward.
2. New command activity / novelty reward.
3. Intent value reward.
4. Phase alignment reward.
5. IoC matching reward.
6. Risk penalty.
7. Resource-overhead penalty.

The proposed complete function is:

R = w1 × R_engagement
  + w2 × R_command_activity
  + w3 × R_intent_value
  + w4 × R_phase_alignment
  + w5 × R_ioc_match
  - w6 × C_risk
  - w7 × C_overhead

Each component must be calculated separately before calculating the total reward.

The initial values below are taken from the original project proposal. They are experimental starting values, not validated optimal parameters.

### 3.1 Engagement reward

Original proposal:

- Maximum dwell-time reference: 300 seconds.
- Maximum engagement bonus: +10.
- Weight: w1 = 1.0.

Proposed calculation:

R_engagement = min(dwell_time / 300, 1.0) × 10

Requirements:

- Reward must be bounded.
- Long sessions must not produce unlimited reward.
- Repeated calculation across multiple steps must not repeatedly award the entire cumulative dwell-time bonus.
- Use an incremental or equivalent cumulative-budget approach so the total engagement reward per episode cannot exceed its defined cap.
- Session termination and safety conditions must be respected.

### 3.2 New command activity / novelty reward

Original proposal:

- Novelty bonus: +2 for a new command type.
- Maximum cumulative novelty bonus: +20.
- Weight: w2 = 0.8.

Requirements:

- Calculate novelty from a newly observed command type or behavior.
- Do not use raw command count as the novelty measure.
- Count a command type only once per episode.
- Cap cumulative novelty rewards.
- Repeated commands must not generate additional novelty rewards.
- Repeated no-value output must receive an appropriate penalty.

### 3.3 Intent value reward

Use the original proposal's initial values:

| Intent | Proposed value |
|---|---:|
| Execution | +5 |
| Persistence | +4 |
| Discovery | +3 |
| Defense Evasion | +2 |
| Other | +1 |
| Harmless | 0 |
| Impact | 0 |

Initial weight: w3 = 1.2.

Requirements:

- Preserve the seven project labels.
- Support multi-label classification.
- Never interpret classifier failure or unavailable classification as Harmless.
- Never treat fallback rule scores as calibrated probabilities.
- Avoid repeatedly rewarding the same intelligence across multiple steps.
- Do not reward dangerous behavior merely because its intent has intelligence value.
- A hard safety trigger must never be overridden by a positive intelligence reward.
- Impact must not receive a positive intent bonus.

The exact multi-label aggregation and reward eligibility rules must be reviewed before implementation.

### 3.4 Phase alignment reward

Original proposal:

- Aligned action: +3.
- Misaligned action: -1.
- Weight: w4 = 0.5.

Requirements:

- Evaluate whether the selected action is appropriate for the current session phase.
- Use the established nine-action registry and three session phases.
- Define an explicit action-to-phase alignment table.
- Do not invent undocumented action meanings or change action IDs.
- No-op must be evaluated according to whether maintaining the current profile is appropriate.
- Return-to-safe-profile must remain distinct from Profile A.

Claude must present the proposed alignment table during the audit if the existing project decisions do not already define it.

### 3.5 IoC matching reward

Original proposal:

- +5 per high-confidence IoC match.
- Weight: w5 = 1.0.

Requirements:

- Reward only verified, high-confidence matches.
- Reuse existing project IoC data or matching functionality if available.
- Do not fabricate IoCs or matches.
- Do not introduce external threat-intelligence services or network dependencies.
- Avoid repeatedly rewarding the same IoC match.
- If the existing system cannot provide reliable IoC evidence, report this limitation and propose a safe handling method before implementation.

### 3.6 Risk penalty

Original proposal:

- Risk penalty: 2 × indicator(risky_action_taken).
- Weight: w6 = 2.0.

Requirements:

- Distinguish attacker behavioral risk from risk introduced by the selected deception action.
- Define what constitutes a risky action using existing project evidence and action definitions.
- Prevent positive engagement or intelligence rewards from encouraging continued activity after a hard safety trigger.
- Do not allow the RL reward function to override containment or safety decisions.
- Keep containment outside the RL action space.

### 3.7 Resource-overhead penalty

Original proposal:

- High-resource action penalty: 1 × indicator(high_resource_action).
- Weight: w7 = 0.5.

Requirements:

- Define high-resource actions using documented action costs or available measurements.
- Do not invent resource measurements.
- Do not introduce unnecessary monitoring infrastructure.
- Keep the calculation deterministic and explainable.

## 4. Additional Reward Controls

The following controls are mandatory:

- Bound total episode reward.
- Cap engagement and novelty rewards.
- Penalize repeated no-value output.
- Penalize actions that fail, are rejected, or cannot be applied in the simulated environment.
- Do not reward repeated activity simply because it increases command count.
- Do not encourage the agent to prolong a session beyond its configured safety limits.
- Ensure all reward components and total rewards are finite numeric values.
- Define how missing or unavailable evidence is handled.
- Keep terminal transitions consistent with the existing Q-learning implementation.
- Do not award engagement or novelty bonuses for activity that occurs after an episode has terminated.

The reward function must remain separate from the Safety Guard and containment mechanism.

## 5. Initial Parameters and Experimentation

Use the original proposal's weights as the baseline configuration:

| Component | Initial weight |
|---|---:|
| Engagement | 1.0 |
| Command activity | 0.8 |
| Intent value | 1.2 |
| Phase alignment | 0.5 |
| IoC matching | 1.0 |
| Risk penalty | 2.0 |
| Resource overhead | 0.5 |

These values are experimental starting points.

Run fixed scripted episodes with several reward-weight configurations.

For each configuration, record:

- Total cumulative reward.
- Individual reward components.
- Reward per episode.
- Action selection frequency.
- State and action coverage.
- Repeated command activity.
- Session duration.
- Risk-related outcomes.
- Failed or rejected actions.

Inspect the results for policy collapse, such as repeatedly selecting one action regardless of the observed state.

Do not claim that a particular configuration is optimal merely because it produces the highest simulated reward.

## 6. Offline Simulation

Use the existing Phase 11 scripted attacker simulator.

Requirements:

- Use fixed random seeds.
- Keep attacker scenarios reproducible.
- Include different attacker behavior patterns.
- Run multiple reward configurations against comparable scripted episodes.
- Record complete transition and reward-component information.
- Verify that identical inputs and seeds produce identical results.
- Clearly identify simulated outcomes as experimental evidence.

Do not connect the reward function to live Cowrie sessions during this phase.

## 7. Integration Requirements

The Phase 12 reward implementation must integrate with the existing Phase 11 reward interface and Q-learning agent.

Requirements:

- Preserve the 144-state representation.
- Preserve all nine action IDs and meanings.
- Preserve the existing Q-learning update formula.
- Reuse the existing Q-table implementation.
- Ensure the reward supplied to the agent is finite and valid.
- Preserve terminal-transition behavior.
- Maintain compatibility with Phase 11 persistence and simulator functionality.

Only modify Phase 11 components when a narrowly scoped change is necessary for reward integration. Explain and justify any such change.

## 8. Testing Requirements

Implement automated tests covering:

1. Each individual reward component.
2. Correct total reward calculation.
3. Engagement reward at zero, intermediate, and maximum dwell time.
4. Long sessions and dwell-time caps.
5. Repeated commands.
6. New command types and novelty caps.
7. Multi-label intent values.
8. Harmless, Other, and Impact handling.
9. Missing or unavailable classification.
10. Phase alignment for all relevant actions.
11. High-confidence IoC matches and unavailable IoC evidence.
12. Risk penalties.
13. Resource-overhead penalties.
14. Rejected and failed actions.
15. Terminal transitions.
16. Hard safety triggers.
17. Invalid, NaN, and infinite inputs.
18. Deterministic results under fixed inputs.
19. Reward bounds.
20. Compatibility with the Phase 11 Q-learning agent.

Run the complete existing regression suites after implementation.

Do not weaken or remove existing tests.

## 9. Deliverables

Expected deliverables:

- Actual intent-aware reward implementation integrated with the Phase 11 reward interface.
- Reward component unit tests.
- Reward integration tests.
- Fixed-seed experiment runner or extension to the existing simulator.
- Experiment logs in an appropriate reports directory.
- Evidence files containing reward-component and experiment results.
- `docs/REWARD_FUNCTION.md`.
- `docs/phases/PHASE12_REPORT.md`.
- Updated `docs/DECISIONS.md` for approved decisions only.
- Minimal architecture documentation updates if required.

Do not commit generated logs, raw session commands, credentials, or sensitive data.

## 10. Out of Scope

Phase 12 must not:

- Retrain or fine-tune DistilBERT.
- Change the seven classification labels.
- Modify the Phase 9 classifier or fallback behavior.
- Change the six state features or 144-state encoding.
- Change the nine action IDs or their meanings.
- Replace tabular Q-learning with DQN.
- Implement the Phase 13 Controller.
- Apply real deception actions to Cowrie.
- Implement or modify containment or firewall behavior.
- Connect the reward function to live ingestion.
- Change Docker Compose or the container architecture without an explicitly demonstrated and approved requirement.
- Claim the simulated Q-table is a validated production policy.

## 11. Decisions Required Before Implementation

During the initial repository audit, identify whether the existing project decisions fully define:

1. Multi-label intent reward aggregation.
2. When an intent reward is eligible.
3. Action-to-phase alignment.
4. Risky action identification.
5. High-resource action identification.
6. Penalties for failed, rejected, and repeated no-value actions.
7. Terminal outcome reward handling.
8. IoC evidence availability and confidence requirements.
9. Reward bounds and cumulative caps.

For any undefined item, provide a concise recommendation with its rationale and wait for explicit approval.

Do not silently invent reward rules or numerical values.

## 12. Acceptance Criteria

Phase 12 is READY only when:

- P12-01: All seven reward components are implemented.
- P12-02: The complete reward formula is correct.
- P12-03: Engagement reward is bounded.
- P12-04: Novelty is based on new command types or behaviors and is capped.
- P12-05: Repeated low-value activity is discouraged.
- P12-06: Dangerous behavior cannot gain an incentive to continue beyond safety limits.
- P12-07: Failed and rejected actions are penalized appropriately.
- P12-08: IoC rewards require verified evidence.
- P12-09: Total reward is finite and bounded.
- P12-10: Terminal transitions are handled correctly.
- P12-11: Fixed-seed experiments are reproducible.
- P12-12: Multiple reward configurations are compared.
- P12-13: Action frequency is inspected for policy collapse.
- P12-14: The existing Phase 11 Q-learning implementation remains compatible.
- P12-15: All new tests and existing regression suites pass.
- P12-16: Documentation and experiment evidence are complete.
- P12-17: No out-of-scope changes have been made.

Final readiness must be reported as READY, NOT READY, or BLOCKED, with evidence for each acceptance criterion.
