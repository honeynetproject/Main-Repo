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

## Stage 2 run — simulator ladder [SIM] (2026-11-26)

Every number in this section is **[SIM]**: simulator personas written by the project, rule-fallback classification.
It says nothing about live attackers or about live learning.

**Sequence.** Every step was guarded by the pins:

| Step | Commit |
|---|---|
| Addendum 1 pinned (code hashes, plan, configurations) | `3b5fe02` |
| Training | `6b45e47` |
| S2 selection | `2b86710` |
| Candidate pinned as addendum 2 (seed 8, table `5c786a87…`), before S3a/S3b were read | `60db90c` |
| One-shot confirmation (marker written first) | `bad047f` |

Wall-clock: training 9 min 46 s (5 workers, peak memory about 36 MB per process), selection 1 min 26 s, confirmation
5 min 2 s.

**Training** (`mc_v2_train.json`). Seeds 0–9 at train positions 400000–699999, 30,000 episodes each, all 300,000
episodes applied (no discard). Each table took about 224,000–228,000 updates and reached 160–165 states, with epsilon
at 0.05. The last curve point (val 0–279, reporting only) ran 7.13 to 7.53; seeds 1 and 5 were lowest (7.13, 7.29).

**Selection on S2** (`mc_v2_selection.json`, val 100000–100999, rule-v2 mean 7.456). Eight of the ten tables have a
one-sided lower bound above −0.05; seeds 1 (−0.33) and 5 (−0.19) do not. The highest S2 mean is seed 8: +0.058
against rule-v2, 95 % interval [+0.044, +0.071].

**Confirmation** (`mc_v2_confirmation.json`). The candidate minus each comparator, paired over the same 1,400 persona
instances:

| Set | vs rule-v2 (95 % CI; one-sided 95 % LB) | Non-inferiority, delta 0.05 | Superiority vs rule-v2 | vs Random | vs Static-A | vs v1 simulator table |
|---|---|---|---|---|---|---|
| S3a in-range (val 110000–111399) | **+0.061** ([+0.046, +0.079]; LB +0.048) | **PASS** | SUPERIOR | +1.71 SUPERIOR | +1.50 SUPERIOR | +0.41 |
| S3b out-of-range (heldout 120000–121399) | **+0.055** ([+0.032, +0.076]; LB +0.036) | **PASS** | SUPERIOR | +1.82 SUPERIOR | +1.76 SUPERIOR | +0.49 |

Rule-v2 means were 7.400 (S3a) and 8.291 (S3b). **Simulator gate (Revision 3 §4.2): PASS on both sets.**

**Per family, candidate minus rule-v2** (mean, one-sided 95 % LB):

| Family | S3a | S3b |
|---|---|---|
| P1 | 0.000 | −0.026 (LB −0.087) |
| P2 | −0.014 (LB −0.043) | 0.000 |
| P3 | +0.126 | +0.358 |
| P4 | +0.054 | +0.041 |
| P5 | +0.139 | +0.108 |
| P6 | +0.077 | **−0.129 (LB −0.190)** |
| P7 | +0.032 | +0.030 |

The candidate is behind the rule on P6 out-of-range, slightly behind on P1 out-of-range, and slightly behind on P2
in-range.

**Variability, reported separately (Revision 3 §8.2):**
- **Training-seed spread (minus rule-v2):**

  | Set | Mean over 10 tables | SD | Range |
  |---|---|---|---|
  | S3a | −0.008 | 0.119 | −0.274 to +0.061 |
  | S3b | −0.043 | 0.117 | −0.343 to +0.055 |

  Seeds 1 and 5 are clearly worse on both sets, as they were on S2.
- **Recipe-level 95 % interval** (two-level bootstrap over tables and instances): S3a [−0.087, +0.051], S3b
  [−0.121, +0.013]. The recipe as such is not shown to reach parity; the chosen table is.
- **Selection effect** (S2 difference minus S3 difference): candidate −0.003 (S3a) and +0.003 (S3b); the average over
  the 10 tables is −0.012 and +0.023. No winner's-curse inflation is visible for the candidate.

**Action use of the candidate:**

| Set | Forced No-op share | Unforced decisions: largest action share | Entropy |
|---|---|---|---|
| S3a | 0.53 | 0.58 | 1.46 bits |
| S3b | 0.40 | 0.72 | 1.14 bits |

**Reading.** The selected agent-v2 table is non-inferior to `cdp-rule-v2`, and in fact slightly better, on fresh
in-range and out-of-range simulator personas. That matches the exploratory expectation of parity plus a few
hundredths. It beats Random and Static-A by about 1.5 to 1.8 per session, and beats the v1 simulator table by about
0.4 to 0.5.

**What this does not show:**
- Anything live: the old table's live gap to the rule (−1.10) was larger than its simulator gap, so a live result can
  differ.
- That every seed reaches parity: two of ten do not, which is why selection on S2 matters.
- Parity in every family: P6 out-of-range is worse.

## Stage 3 — bundle and validation (2026-11-26)

**Tooling** (commit `fa11885`, D-341). The Stage 2-pinned code is unchanged.
- `ai_core/adaptive/bundle_mc.py`: `cdp-adaptive-bundle-v2`, with export and validation. A bundle is a starting
  table (no applied episodes, `journal_seq` 0). v1 and v2 bundles refuse each other.
- `scripts/adaptive_v2/bundle.py`:
  - `export` refuses unless the confirmation passed for the pinned candidate and the table still has its pinned
    SHA-256.
  - `validate` runs the checks of Revision 3 §8.3.
- 7 tests (`tests/unit/test_adaptive_bundle_mc.py`). One of them shows the reproduction follows the training code path
  exactly.

**Bundle** `artifacts/rl/cdp-adaptive-bundle-v2-20261126-5c786a8782b9/`:
- table SHA-256 `5c786a8782b9729d4b64f7289edf44ac29e6f4c73160144b1e3769e52dadd15e` (seed 8);
- manifest SHA-256 `ecf6f2bf34da974d60e9eabeb65886541ae55ff0c8b4f661c221809fd1159b6d`.

The provenance records the Stage 2 code hashes, the persona set and train positions 640000–669999, all ten table
hashes, both addenda and the selection and confirmation evidence. The v1 bundles are unchanged.

**Validation** (`docs/phases/evidence/mc_v2_bundle_validation.json`), all checks pass:

| Check | Result |
|---|---|
| `validate_bundle` under v2 | pass |
| Refused by the v1 bundle validator; the v1 simulator bundle refused by the v2 validator (and still valid under v1) | pass |
| Finite values; states within 0..539 | pass (164 states) |
| Every Q value within [min(0, lowest observed return-to-go), max(0, highest)] | pass: Q from −0.78 to 10.60, observed returns-to-go from −1.41 to 16.81 |
| Determinism: seed 8 retrained with the same code path (3 min 17 s) | byte-identical table |

**Visit counts** (reported):

| Measure | Value |
|---|---|
| Cells visited | 782 |
| Cells with at least 20 visits (the warm-start cap) | 299 |
| Visits per state | min 1, median 137.5, max 41,480 |

**Warm start (reported, for the live stages).** With the visit cap of 20 (D-321) and step-size exponent 0.9, the first
live update of a capped cell moves Q by 1/21^0.9 = 6.5 % of the gap to the realised return (v1 with 0.8: 8.8 %).

**Pin for act-frozen runs.** `ADAPTIVE_QTABLE_SHA256=5c786a8782b9729d4b64f7289edf44ac29e6f4c73160144b1e3769e52dadd15e`.
Loading it live needs the agent-v2 service wiring of Stage 1c, which does not exist yet.

**Regression** (`scripts/regression_v2.py`, D-150 form, 2026-11-26) passed:

| Check | Result |
|---|---|
| D-227 byte-identity control | OK |
| `.venv` | 2511 passed, 57 skipped, 0 failed, 0 errors, 0 blocked opens |
| `.venv-ml` | 2629 passed, 3 skipped, 0 failed, 0 errors, 0 blocked opens |

The candidate-record test ran here, because the Stage 2 tables exist in this worktree.

## Not yet done (later stages, each needs its own go-ahead)

- **1c:** persistence and live wiring:
  - additive schema version 4;
  - checkpoints and rollback for `store_mc` tables;
  - the update journal and recovery, with R1–R9 and C0–C12;
  - orchestrator and service wiring, including loading a `cdp-adaptive-bundle-v2` table under `ADAPTIVE_QTABLE` and
    the warm-start tool for v2.

  The service wiring is needed before any live stage. The journal and recovery are needed before the live act-learn
  arms (stage 6).
- **4 to 7:** every live stage (owner rebuild, pre-flight, A/A, pilot, n addendum, live arms, confirmation).

## Status

Stages 1a, 1b, 2 and 3 are complete. The simulator gate passes [SIM] for seed 8, whose bundle is validated. Phase 11 v3 is **BLOCKED** on the owner's go-ahead for Stage 1c (D-336).
