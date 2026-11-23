# Phase 11 v2 Specification — Adaptive observation and online tabular Q-learning agent

**Project:** Autonomous Cyber Deception Platform — RL-driven adaptive honeypot (D-211)
**Phase:** 11 v2 (re-specified 2026-11-21, D-213). The Phase 11 v1 specification and report, and the v1 code (`ai_core/observations/`, `ai_core/rl/`, pinned), stay as history.
**Status:** specification. Authorized under D-212. Implemented 2026-11-22 on branch `phase11-v2-adaptive-agent` [IMPL]; report `PHASE11_V2_REPORT.md` (READY: the §3.3 state gate was met in the Phase 13C simulator [SIM] and `cdp-adaptive-state-v1` frozen unchanged, D-318; integrated in `rl-adaptive-reconstruction` `16b382f`). Implementation decisions: D-250 to D-255, D-318.
**Contract:** `docs/RL_ADAPTIVE_AGENT.md` §1–§4 and §6.

---

## 1. Objective

Build the agent the live loop will run:
- the reaction and behaviour extractor;
- the observation `cdp-adaptive-state-v1`, which covers attacker behaviour, active deception and reaction;
- the decision-point logic;
- an online, masked, tabular Q-learner with a delayed-reward transition tracker, executed-action updates, persistence, checkpoints, rollback and bundles.

All of it is a standard-library package `ai_core/adaptive/` that the orchestrator (Phase 15 v2), the simulator (Phase 13C) and frozen evaluation share.

## 2. Preconditions

1. D-227: the re-scoped regression entry point exists before the first `ai_core/` edit.
2. The action catalogue contract is frozen (`DECEPTION_ACTIONS.md`); extension code is not needed.
3. The D-150 test form.

## 3. Scope

### 3.1 Package `ai_core/adaptive/` (D-228)
| Module | Content |
|---|---|
| `actions.py` | `cdp-actions-v2` registry: IDs 0–8, codes, profiles, module lists, profile families. No containment entry. Parameters are never carried by an action |
| `features.py` | Stage, tempo, last-reaction, engaged and profile-family derivations from stored rows. Reuses v1 `cdp-behavior-v1` and `cdp-cmdtype-v1` helpers through imports only |
| `state.py` | `cdp-adaptive-state-v1` encoder and decoder, version, validation, derivation record |
| `decision_points.py` | Opening and per-batch decision detection; the switch-limit view; the permitted-set computation from the controller's published policy |
| `agent.py` | `cdp-adaptive-agent-v1`: sparse Q-table (state → nine values plus visits), ε-greedy over P(s), seeded RNG, α and ε schedules, update with the masked max |
| `tracker.py` | Per-session pending transitions; closes them at the next decision point or at terminal events; executed-action resolution from controller results; calls the reward (Phase 12 v2 interface) |
| `store.py` | `cdp-adaptive-qtable-v1` atomic persistence, checkpoints, rollback, `cdp-adaptive-bundle-v1` load and validate |
| `cli.py` | `status`, `checkpoints`, `rollback --to`, `validate-bundle`, `export` (read-only except rollback, which requires ai-core to be stopped) |

### 3.2 Guard tests (D-228, D-225)
- Extend the import guards: `ai_core.adaptive` never imports the classifier, `controller` or `ai_core.rl_training`.
- Only the orchestrator imports both the classifier and `ai_core.adaptive`.
- The Safety Guard independence test adds `ai_core.adaptive`.
- The banned-word scan covers the new package automatically.

### 3.3 State gate (OI-R1)
Before the first live learning run, measure reachability, visit distribution and the coverage forecast for live budgets, using the Phase 13C simulator once it exists; in its absence, use replayed lab logs. Freeze the features, cut-offs and any merges as `cdp-adaptive-state-v1` (or bump the version) by a dated decision.

## 4. Out of scope

- The reward values (Phase 12 v2; this phase only defines the reward interface).
- Live wiring (Phase 15 v2).
- Extension behaviour (Phase 13 v2).
- Any edit to the v1 pinned files.

## 5. Tests

Both venvs, D-150 form:
- encoder bijection over all states;
- feature boundaries and monotone stage;
- tempo with ties and out-of-order event times;
- last-reaction cases;
- profile family taken from the confirmed profile only;
- masking: never selects outside P(s), and No-op is always available;
- Bellman update against a reference;
- executed-action resolution for rejected, failed, expired and applied requests;
- terminal handling;
- the tracker for interleaved sessions;
- persistence round trip, checksum and version rejection, atomicity under simulated crash, checkpoint and rollback;
- bundle validation;
- determinism with seeds;
- replay convergence: the same events give the same decisions and the same table in act-learn with a fixed seed.

## 6. Acceptance criteria

1. **AC11v2-1** The package exists and passes all tests; the guard tests are extended and green.
2. **AC11v2-2** The state encoder only emits valid IDs; derivation records explain every feature.
3. **AC11v2-3** The agent never selects outside P(s); the update matches the reference; executed-action semantics are tested.
4. **AC11v2-4** Persistence is atomic, versioned and checksummed; rollback and bundle validation work.
5. **AC11v2-5** The state gate is completed with evidence `docs/phases/evidence/phase11v2_state_gate.json` and a dated decision.
6. **AC11v2-6** The D-150 suites are green, the D-227 control passes, and the v1 pins are untouched.
7. **AC11v2-7** `PHASE11_V2_REPORT.md` with its verdict.

## 7. Owner involvement

None beyond approving commits (OT-01).
