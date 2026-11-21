# Phase 12 v2 Specification — Outcome-based reward from live telemetry

**Project:** Autonomous Cyber Deception Platform — RL-driven adaptive honeypot (D-211)
**Phase:** 12 v2 (re-specified 2026-11-21, D-213). The Phase 12 v1 specification and report and `cdp-reward-v1` (`ai_core/rl/intent_reward.py`, pinned) stay as history.
**Status:** specification. Authorized under D-212.
**Contract:** `docs/RL_ADAPTIVE_AGENT.md` §5.

---

## 1. Objective

Implement `cdp-adaptive-reward-v1` (D-223). It is computed for each decision window only from what the attacker did **after** the action:
- novelty, deception engagement, new IoCs and bounded dwell;
- minus switch cost, action failure and inconsistency.

Components are logged separately and the reward is bounded by construction. It must contain no lookup of "right" profiles, nothing that depends on the profile alone, and nothing that rewards or penalizes containment.

## 2. Why v1 is replaced

`cdp-reward-v1` paid a hand-written profile–phase alignment table (D-119), plus risk and overhead terms that depended on the profile alone (D-120, D-121). The optimal policy was therefore computable without learning, and it was RB-2. In 13A, RL tied RB-2 at every grid point, and the 13B headroom gate found no reward-only fix. An outcome-based reward makes the value of an action depend on the attacker's actual response, which the agent must learn.

## 3. Scope

- `ai_core/adaptive/reward.py`: window extraction from stored events (event time; window bounds from the tracker); the components and caps of the contract; per-session caps; per-window and per-session bounds; a reason code for every component; a version string.
- The IoC registry per session: URLs and hosts normalized, upload hashes; no attacker text beyond the normalized forms.
- Reward configuration `cdp-adaptive-reward-config-v1`: weights and caps in one JSON object identified by SHA-256. The values are provisional until frozen (OI-R2).
- Analysis helpers for run reports: action frequency per state, collapse checks, component shares.

## 4. Calibration (OI-R2)

Weights and caps are tuned only in the Phase 13C simulator, on validation personas, against the pre-declared criteria below. They are then frozen in the Phase 13C acceptance plan and later in the Phase 19 pre-registration.

The criteria:
- no single component dominates more than 70% of the absolute return in any persona family;
- no action collapse under a random policy;
- non-reactive control personas produce zero expected advantage for any policy.

Every calibration run is logged; no value is changed after any held-out evaluation.

## 5. Out of scope

- The agent and the state (Phase 11 v2).
- Live wiring (Phase 15 v2).
- Any change to `cdp-reward-v1` or its pins.

## 6. Tests

- Each component on hand-built event sequences.
- Caps per window and per session.
- Bounds by construction (property test over random sequences).
- Rejected, failed and expired requests yield the failure penalty and no switch cost.
- An inconsistency event is penalized.
- Events outside the window are ignored.
- Replay gives identical values.
- No reference to profile identity outside the switch and failure terms (a static scan of the module).

## 7. Acceptance criteria

1. **AC12v2-1** The reward is implemented to the contract, with all tests passing.
2. **AC12v2-2** The bounds are proven by construction and tested.
3. **AC12v2-3** Components are logged per transition, and the analysis helpers exist.
4. **AC12v2-4** The calibration evidence (`phase12v2_calibration.json`, [SIM]) is produced once the Phase 13C simulator exists, and the values are frozen by a dated decision.
5. **AC12v2-5** The D-150 suites are green, and the v1 pins are untouched.
6. **AC12v2-6** `PHASE12_V2_REPORT.md` with its verdict.

## 8. Owner involvement

Approving the frozen values (part of the Phase 13C acceptance plan, OT-14) and the commits (OT-01).
