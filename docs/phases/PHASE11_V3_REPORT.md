# Phase 11 v3 Report — Monte-Carlo agent v2 (running record)

**Branch:** `mc-agent-v2` (base `cdc6746`). **Baseline:** Revision 3 (`docs/phases/MC_V2_PLAN_REVISION3.md`) as governed
by the pre-registration `docs/phases/MC_V2_PREREGISTRATION.md` (D-330 to D-336). Those two documents are the
specification of this phase; there is no separate specification file.

Evidence labels (D-226): everything below is **[IMPL]** (implemented and unit-tested). Nothing has been trained, run in
the simulator or run live, and nothing is claimed about learning success.

## Stage 0 — governance (2026-11-26, commit `c284ad6`)

Pre-registration v1 pinned (`docs/phases/evidence/mc_v2_prereg_pin.json`), decisions D-330 to D-336, Revision 3 kept
byte-identical, seed allocation checked (`scripts/adaptive_v2/seed_allocation.py`: 18 new ranges, 13 used ranges, no
overlap by persona seed).

## Stage 1a — the Monte-Carlo agent and episode tracker, in memory (2026-11-26)

### What was built

| Module | Content |
|---|---|
| `ai_core/adaptive/agent_mc.py` | `cdp-adaptive-agent-v2`. `AgentConfigMC` (no gamma; visit step size 1/(1+N)^0.9 by default). `AdaptiveAgentMC` subclasses v1's agent for selection, epsilon and tie-breaking, and refuses the one-step `update`. `plan_episode` (pure) gives per-step records and absolute post-values; `apply` writes them, is idempotent, and refuses a plan computed from another table state |
| `ai_core/adaptive/tracker_mc.py` | `EpisodeTracker` subclasses v1's `TransitionTracker`. A closed window becomes a trajectory step instead of an update. At the terminal event the trajectory is checked (E2, E3, E4, E6 of Revision 3 §6) and applied once, or discarded whole with a reason (`reward_unavailable`, `version_mismatch`, `sequence_broken`, `duplicate`). The terminal record carries the ledger entry (`applied`, `discarded`, `not_learning`) with the trajectory SHA-256, episode ID, contained flag, failed attempts and late results. `learn=False` keeps rewards and the ledger without touching the table, for simulator baselines |

Attribution is as pre-registered (§3 E3, D-334). The credited cell is (state, executed action). Failed, rejected or
expired requests are an executed No-op with their penalty in the reward. A late result never rewrites a closed step.
The update runs forward over the steps, reading alpha before N increments, every visit counted, one counter tick per step.

### What was not touched (D-335)

`agent.py`, `tracker.py`, `store.py`, `reward.py`, `features.py`, `state.py`, `decision_points.py`, `actions.py`,
`scripts/phase13c/*`, the orchestrator, the service, the database schema, the controller, the guard and Cowrie. The
T0 hash-pin tests (`test_t0_evidence_describes_the_current_code`, the state-gate test) pass unchanged.

### Tests

`tests/unit/test_adaptive_agent_mc.py` (24) and `tests/unit/test_adaptive_tracker_mc.py` (24) cover:
- the hand-computed every-visit update;
- exact suffix-sum targets;
- the alpha continuation from capped visit counts;
- plan purity, idempotent apply and stale-plan refusal;
- bad episodes;
- selection identical to v1 over 500 draws;
- the v1 store refusing an agent-v2 version;
- no update at window close and one update per episode;
- attribution for applied, rejected, failed, expired and missing results;
- late results;
- the three terminal reasons;
- interleaved sessions;
- shadow and act-frozen;
- each discard reason;
- the forced and explored flags;
- `learn=False`;
- determinism.

**Regression** (`scripts/regression_v2.py --venv-root <main checkout>`, D-150 form, 2026-11-26) passed:

| Check | Result |
|---|---|
| D-227 byte-identity control | OK; model SHA-256 OK |
| `.venv` | 2469 passed, 57 skipped, 0 failed, 0 errors, 0 blocked opens |
| `.venv-ml` | 2587 passed, 3 skipped, 0 failed, 0 errors, 0 blocked opens |

The banned-word, import-boundary and classifier-isolation guards cover both new modules and pass. The worktree's
`models/models/` holds two symlinks to the main checkout's checkpoint and tokenizer, as the other worktrees do.
Nothing in `models/` was modified.

## Stage 1b — the simulator runner (2026-11-26)

`scripts/adaptive_v2/sim_mc.py` (`cdp-adaptive-sim-mc-runner-v1`, D-338) runs one persona session through the
unchanged 13C simulator with `EpisodeTracker`.
- **Tracker swap:** `sim.py` is hash-pinned and not edited. For the duration of one call the runner rebinds
  `sim.TransitionTracker` to an `EpisodeTracker` factory and restores it on exit or error. A nested call is refused.
- **Policies:** an `AdaptiveAgentMC` in act-learn learns once per eligible episode. A `sim.Policy` (the baselines,
  or greedy over a table) computes rewards and the ledger with `learn=False`. Shadow and act-frozen pass through.
- **Refusals:** a v1 agent and mode `none` are refused; v1 runs keep using `sim.run_episode` directly.
- **Result:** the simulator's result plus `episode` (the ledger entry).

`tests/unit/test_adaptive_sim_mc.py` (11 tests, train-split positions 0–19 only) checks:
- the rebinding is restored, including after an error, and nesting is refused;
- one applied update per decision at the end of the episode, with the return equal to the ledger return;
- byte-identical tables from two training runs with the same seeds;
- for Random, Static-A and rule-v2: returns, selections, per-window rewards and executed actions are identical to the v1 tracker on the same personas;
- greedy evaluation leaves the table unchanged;
- shadow and act-frozen pass through;
- v1 runs still learn per window;
- `sim.py` still has the SHA-256 pinned in the T0 evidence.

The tests pass in both venvs. No training or evaluation run was made: those belong to Stage 2.

**Regression** (`scripts/regression_v2.py`, D-150 form, 2026-11-26) passed:

| Check | Result |
|---|---|
| D-227 byte-identity control | OK |
| `.venv` | 2480 passed, 57 skipped, 0 failed, 0 errors, 0 blocked opens |
| `.venv-ml` | 2598 passed, 3 skipped, 0 failed, 0 errors, 0 blocked opens |

### Not yet done (later stages, each needs its own go-ahead)

- **1c:** persistence:
  - additive schema version 4;
  - an agent-v2 table store, where the reverse version refusal is tested;
  - the update journal and recovery, with R1–R9 and C0–C12;
  - orchestrator and service wiring.
- **Later stages:** the simulator ladder, the bundle and every live stage.

## Status

Stages 1a and 1b are complete [IMPL]. Phase 11 v3 is **BLOCKED** on the owner's go-ahead for the next stage (D-336).
