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

## Stage 2 tooling — the simulator ladder, no runs (2026-11-26)

| File | Content |
|---|---|
| `ai_core/adaptive/store_mc.py` | The table file `cdp-adaptive-qtable-v2` (D-339): the v1 fields with the agent-v2 versions and `AgentConfigMC`, plus `applied_episodes` (at most 4,096) and `journal_seq` from Revision 3 §7.4 (empty and 0 for simulator tables). It was moved forward from Stage 1c because the ladder must save tables, and the v1 store would label them agent-v1. v1 and v2 tables refuse each other |
| `scripts/adaptive_v2/ladder.py` | `cdp-mc-v2-ladder-v1` with five commands: `addendum1`, `train`, `select`, `pin-candidate`, `confirm`. The plan constants are the pre-registered ones (§2, §5); a test checks them against the pinned seed-allocation evidence |

**What the commands do**
- **Training:** each seed's epsilon goes from 1.0 to 0.05, reaching the floor at 60 % of the expected updates, as T1 did.
  The step size is 1/(1+N)^0.9.
- **Learning curves:** every 1,500 episodes on val 0–279, the T1 curve set, which is already used. The curves are for
  reporting only and never select.
- **Selection:** the frozen rule of Revision 3 §8.2, with the strict boundary of E8.
- **Confirmation:** writes its marker before reading S3a and S3b, and refuses a second run. It evaluates all K
  tables, rule-v2, Random, Static-A and the v1 simulator table (bundle `46792148…`), and gates only the candidate.
  It reports:
  - the labels of §4.3;
  - per-family results;
  - training-seed spread, the selection effect and the recipe-level two-level bootstrap.
- **Guards:** `train`, `select` and `confirm` refuse unless:
  - the Stage 0 pins still match;
  - addendum 1 is pinned and unchanged;
  - every code file it lists still has its pinned SHA-256.

  `confirm` also needs the pinned candidate (addendum 2), and checks that its table matches.

**Not run.** Addendum 1 was not written, because writing it pins the code. It is the first step of the Stage 2 run, so
any later code change (for example in Stage 1c) is captured at run time instead of breaking a pin.

**Estimated cost of the Stage 2 run**, measured at about 51 ms per simulated episode on this VM (6 cores):

| Step | Episodes | Estimated time |
|---|---|---|
| Training, five workers | about 356,000 | about 1 h |
| Selection | 11,000 | about 10 min |
| Confirmation | about 39,000 | about 35 min, plus the bootstraps |

**Tests.** `tests/unit/test_adaptive_store_mc.py` (10) and `tests/unit/test_adaptive_ladder.py` (14). They use only
train-split positions 900000 and above; a test asserts these never meet a pre-registered range. They cover:
- the store: round trip, mutual refusal between v1 and v2, the 4,096-entry tail, and malformed documents;
- the plan against the seed allocation;
- the epsilon schedule;
- deterministic training that writes v2 tables;
- the selection rule at its boundary, and the labels;
- toy-scale selection and the one-shot confirmation, with the marker written only after the argument checks;
- the pin guards (missing addendum, changed addendum, broken Stage 0 pin).

**Regression** (`scripts/regression_v2.py`, D-150 form, 2026-11-26) passed:

| Check | Result |
|---|---|
| D-227 byte-identity control | OK |
| `.venv` | 2504 passed, 57 skipped, 0 failed, 0 errors, 0 blocked opens |
| `.venv-ml` | 2622 passed, 3 skipped, 0 failed, 0 errors, 0 blocked opens |

No file under `docs/phases/evidence/` was created or changed.

### Not yet done (later stages, each needs its own go-ahead)

- **2 (run):** `ladder.py addendum1`, then `train`, `select`, `pin-candidate`, `confirm`.
- **1c:** persistence:
  - additive schema version 4;
  - checkpoints and rollback for `store_mc` tables (the table file itself exists since Stage 2 tooling);
  - the update journal and recovery, with R1–R9 and C0–C12;
  - orchestrator and service wiring.
- **Later stages:** the bundle (Stage 3) and every live stage.

## Status

Stages 1a, 1b and the Stage 2 tooling are complete [IMPL]; no simulator run has been made. Phase 11 v3 is **BLOCKED** on the owner's go-ahead for the next stage (D-336).
