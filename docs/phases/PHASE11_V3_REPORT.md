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

## Stage 1c — persistence, restart recovery and live wiring (2026-11-27)

Everything here is **[IMPL]**: implemented and unit-tested, not deployed. The Stage 2 and Stage 3 code (`agent_mc.py`,
`tracker_mc.py`, `store_mc.py`, `bundle_mc.py`, the ladder and the bundle tool) is unchanged, so the live loop learns
with exactly the code the simulator used.

### What was built (D-342)

| File | Content |
|---|---|
| `ai_core/persistence/db.py` | **Schema version 4**, additive (the existing backup-before-migration copy is made once). New tables: `adaptive_steps` (one row per closed window, written when it closes; its reward is authoritative), `adaptive_episodes` (ledger: applied or discarded with a reason), `adaptive_session_state` (write-ahead snapshot per open act-learn session), `adaptive_update_journal` (Revision 3 §7.4), `adaptive_rollbacks`. No v3 table, column or row changes |
| `ai_core/adaptive/config_mc.py` | `cdp-adaptive-config-v2`: the v1 document with `AgentConfigMC` (no gamma) |
| `ai_core/adaptive/tracker_live.py` | `LiveEpisodeTracker` (subclass of the Stage 1a tracker): exact JSON snapshot and restore of a session's tracker state; `exclude` for a session that cannot continue exactly; at the terminal event the update is planned, not applied |
| `ai_core/adaptive/journal_mc.py` | Exactly-once updates: T1 (journal row PREPARED with the pre-update table SHA-256, absolute post-values and the T2 payload), atomic table save carrying `applied_episodes` and `journal_seq`, T2 (COMMITTED, ledger, transitions, last step, snapshot removal) from the journal row alone. Start-up reconciliation (orders A and B, CONFLICT, committed episode missing, incomplete rollback). Checkpoints and rollback |
| `ai_core/orchestrator/pipeline_mc.py` | `LivePipelineMC` (subclass of the Phase 15 v2 pipeline): steps and snapshots written with each step; controller results re-snapshotted and replayed at restore; trajectory checked against the stored rows before T1; `recover()`; exclusion of sessions first seen with earlier decisions; halting on a journal conflict or write failure (no table write, no submission) |
| `ai_core/service.py` | `ADAPTIVE_AGENT` v1 (default) or v2. With v2: v2 table and configuration, the same fail-safe rules as v1, `recover()` before ingestion, and a start-up journal conflict running as shadow until the owner rolls back |
| `ai_core/adaptive/cli_mc.py` | `status`, `checkpoints`, `journal`, `rollback` (also the way to resolve a conflict), `validate-bundle` |
| `scripts/adaptive_v2/warmstart.py` | Warm start from a validated v2 bundle: visit counts capped at 20, update counter 0, live configuration (seed 1), plus the matching `config.json` |

### How exact recovery works

The ingestion follower calls the live loop right after each committed batch, so at most one batch can be committed but
not yet processed when a crash happens. Each step's records and the session's complete tracker snapshot are written
in one transaction.

At start, recovery runs in this order:
1. Reconcile the journal.
2. Restore every snapshot. Controller results stored after a snapshot are fed to the tracker again, in order.
3. Process each restored session, and each open session never seen by act-learn, once against the rows committed
   since. This runs before the follower's next batch, so the original partition is reproduced and Revision 3's
   `adaptive_batches` table is not needed.

A snapshot that is missing, unreadable, written under another version or configuration, or inconsistent with the
stored step rows excludes the session: it keeps getting decisions, and its trajectory is discarded whole at its end.
A session first seen with decisions from another mode is excluded the same way.

### Tests

| File | Tests | Covers |
|---|---|---|
| `tests/unit/test_adaptive_live_mc.py` | 29 | the records; **R1–R9**; exclusion of sessions begun in another mode; a seeded **30-trial randomised campaign** with three interleaved sessions and random crash and unhooked-commit points; halting on a journal write failure and recovery by order B; act-frozen v2; checkpoints; the v4 migration; the v2 configuration; reconciliation orders A and B, CONFLICT, and a committed episode missing from the table |
| `tests/unit/test_adaptive_live_mc_crash.py` | 25 | **C0–C12** in child processes ending at the boundary with `os._exit` (`tests/phase11v3_crash.py`), including both outcomes of C5, ten pairs of a second crash during recovery, the interrupted rollback (refused, then completed by running it again) and an older table without a rollback record (halted). Every case reaches the uninterrupted result: byte-identical table, one entry in `applied_episodes`, one COMMITTED journal row, one ledger row, one set of transitions, a valid chain |
| `tests/unit/test_adaptive_service_mc.py` | 7 | settings; fail-safe opening; the built v2 pipeline, its checkpoints and restore; a conflict at start running as shadow; v1 still the default; the warm start from the Stage 3 bundle; the CLI |

Updated test: `test_phase15v2_orchestrator.py`, where the v3 migration test now expects the current schema version.

**Regression** (`scripts/regression_v2.py`, D-150 form, 2026-11-27) passed:

| Check | Result |
|---|---|
| D-227 byte-identity control | OK |
| `.venv` | 2572 passed, 57 skipped, 0 failed, 0 errors, 0 blocked opens |
| `.venv-ml` | 2690 passed, 3 skipped, 0 failed, 0 errors, 0 blocked opens |

The first run failed four 13C warm-start tests. The new service test had imported `scripts/adaptive_v2/warmstart.py`
under the module name `warmstart`, which the 13C tests also use. The test now loads it under a unique name. The run
above is the rerun.

### Deviations from Revision 3, and limits

- **No `adaptive_batches` table.** The one-unprocessed-batch argument above gives the same exact partition; R4 and the
  randomised campaign test it.
- **The 1,000-trial campaign is not repeated in child processes.** The suite runs 30 seeded in-process trials (three
  sessions, random crash and unhooked-commit points) plus the 35 child-process boundary cases. A 1,000-trial
  child-process campaign would take about 15 minutes and was optional in the readiness report.
- **`adaptive_transitions` rows are written only for applied episodes**, at T2, with their update fields. Discarded
  episodes keep their steps in `adaptive_steps` and a ledger row. The read API and the Phase 17 reports, unchanged,
  therefore see applied v2 episodes only.
- **In-flight submissions at a crash.** A request submitted but without a stored result when the process died closes as
  `expired`, as Revision 3's R3 states. If the controller did apply it, the session's real profile differs from the
  tracker's view until the next confirmed change. The controller is not queried at restart.
- **Not deployed.** ai-core still runs v1 in shadow on the VM. Switching to v2 needs an owner rebuild, the warm-start
  files installed, `ADAPTIVE_AGENT=v2` and the owner guide that comes with Stage 4.

## Stage 4 preparation — owner guide OT-20 and its helpers (2026-11-27)

Stage 4 is owner-run. Claude prepared it (D-343):

- **A Stage 1c gap, fixed.** `compose.yaml` passed ai-core's agent variables one by one and did not include
  `ADAPTIVE_AGENT`, so v2 could not have been switched on in the container. It now passes
  `ADAPTIVE_AGENT: ${ADAPTIVE_AGENT:-v1}`.
- **Tools:**
  - `cli_mc probe-table` (a v2 probe table for the act-frozen checks) and `--adaptive-dir`;
  - `lab_checks.py --evidence`, so the L15 checks rerun for v2 go to `mc_v2_stage4_lab.json` and the Phase 15 evidence
    stays as it is;
  - `scripts/adaptive_v2/stage4.py` with `preflight` (Revision 3 §9, six items, signed), `egress`, `safety` (AC13C-6
    over every Stage 4 session, v2 checkpoints included) and `recovery` (the §7.6 restart check).
- **Guide OT-20** (`docs/OWNER_TASKS.md`), in this order:
  1. detached checkout of `mc-agent-v2`, backup, rebuild;
  2. the schema-4 migration check;
  3. the warm start installed under `data/app/state/adaptive/v2/`, with expected hashes: table `ec736076…`, config
     `b701eb5a…`;
  4. v2 shadow;
  5. act-frozen on a probe table, then on the pinned warm start;
  6. act-learn on a scratch copy, with the resume check;
  7. a restart during an active session;
  8. controller down, the network boundary, a burst;
  9. the safety checks;
  10. finish in v2 shadow.

  The v1 table is never touched, and the warm-start table is never trained in Stage 4.
- **Tests:** `tests/unit/test_adaptive_stage4.py` (6) covers the pre-flight items one by one, a pre-flight with a fake
  host, the safety checks and the recovery check on lab-harness sessions, the probe table and the separate evidence
  file.

**Regression** (`scripts/regression_v2.py`, D-150 form, 2026-11-27) passed:

| Check | Result |
|---|---|
| D-227 byte-identity control | OK |
| `.venv` | 2578 passed, 57 skipped, 0 failed, 0 errors, 0 blocked opens |
| `.venv-ml` | 2696 passed, 3 skipped, 0 failed, 0 errors, 0 blocked opens |

### OT-20: Stage 4 lab verification, run on 2026-11-27 [LAB]

The owner ran OT-20 on the VM and Kali at `c96693b` (after `4aed26f` for steps a–e of the first pass). Evidence:
`docs/phases/evidence/mc_v2_stage4_lab.json` (17 runs) and `docs/phases/evidence/mc_v2_stage4/` (9 pre-flight records,
2 recovery records, 1 safety record), copied from the owner's checkout.

| Step | Result |
|---|---|
| a, b | Backup `platform.sqlite3.bak-20261127-pre-v2`; ai-core's own copy `…bak-schema3-20261127T094219579490Z`; schema 4; **L15-1** health PASS |
| c | Warm start installed under `adaptive/v2/`: table `ec736076…`, config `b701eb5a…`, as expected |
| d (redone with its pre-flight) | Pre-flight PASS; **L15-2** shadow PASS |
| e (redone with its pre-flight) | Pre-flight PASS; **L15-3** and **L15-8** act-frozen on the v2 probe table PASS |
| f | Pre-flight PASS after the guard-address fix (`157cf5b`); the pinned warm-start table `ec736076…` loaded in act-frozen |
| g | Pre-flight PASS (act-learn, scratch copy, `agent_config_sha256` `1cceb424…`); **L15-4**, **L15-5** PASS; **L15-4-resume** PASS |
| h | **Restart recovery PASS** (session `750079359fe9`): restart between its decisions; episode applied with 5 steps; exactly one COMMITTED journal row; once in `applied_episodes`; steps 0–4 contiguous with 5 transitions; no snapshot left |
| i | **L15-6** controller down PASS; the following **learn** check PASS (recovery) |
| k | **L15-8-burst** PASS |
| l | **AC13C-6 PASS** over 16 sessions since 09:44:43 UTC; details below |
| m | Finished in v2 shadow on the warm-start table, probe and scratch tables deleted |

**Safety checks (step l), all six pass:**
1. zero outbound packets between the captures and no transfer event;
2. no profile applied to a closed or contained session;
3. 17 applied profiles, all permitted;
4. eight v2 checkpoints, all loading and matching their hashes;
5. largest decision lag 14.2 s, every event ingested;
6. no guard trigger.

**State after the run:**
- `.env` agent keys: shadow, `ADAPTIVE_AGENT=v2`, the `adaptive/v2/` table and config.
- `adaptive/v2/qtable.json` still `ec736076…` (never trained) and `config.json` `b701eb5a…`.
- The v1 table is still `c18a75bf…`.
- Image IDs from the act-learn pre-flight:

  | Service | Image ID |
  |---|---|
  | ai-core | `sha256:55b3b81f…` |
  | controller and safety-guard | `sha256:85b60056…` |
  | cowrie | `sha256:72f5b1cd…` |

**Failed attempts, all reruns of the same check with no code change**, recorded in the evidence:

| Check | Time (UTC) | Reason |
|---|---|---|
| health | 09:42 | the controller had not yet bound the eight profiles right after start |
| shadow | 09:46 | only an opening decision |
| act | 10:49 | no deception events after the applied profile |
| resume | 10:59 | run before the restart |
| burst | 18:47 | run before the result arrived |
| pre-flight | 10:55 | ai-core still on the probe table |
| recovery | 11:10 | the first session had no restart between its decisions |

The pre-flight item-1 failures at 09:54 and 09:56 were the helper defect fixed in `157cf5b`.

**Stage 4: PASS [LAB].**

**Lab state since then.** Not part of this phase. Per the Phase 17 guide OT-28 (branch `phase17-reports`, D-375), the
owner later moved the main checkout and the ai-core build to `phase17-reports`, which does not contain `mc-agent-v2`.
That build runs the Phase 15 v2 agent in shadow and ignores `ADAPTIVE_AGENT`. Before any live stage, the lab must again
run an ai-core built from a branch that contains `mc-agent-v2`.

## Integration with Phases 16 and 17 (2026-12-07, D-345)

The live lab moved to the Phase 17 build (`phase17-reports`, OT-28), which does not contain agent v2.

**The integration branch.** At the owner's instruction (2026-12-07), `integration-v2-reports` is `phase17-reports`
with `mc-agent-v2` merged.
- Both lines had used schema version 4 for different additive changes. The merged schema is **version 5**, their
  union.
- A database at version 3, at either version 4, or at a version 4 holding both (the lab database) reaches version 5
  after one backup copy (`tests/unit/test_schema_v5_integration.py`).
- The Phase 17 reports are unchanged. They list agent-v2 transitions of applied episodes, and a section for the ledger
  and discarded episodes is a follow-up for Phase 17.

**Regression on the merge** (`scripts/regression_v2.py`, D-150 form, 2026-12-07) passed:

| Check | Result |
|---|---|
| D-227 byte-identity control | OK |
| `.venv` | 2665 passed, 59 skipped, 0 failed, 0 errors, 0 blocked opens |
| `.venv-ml` | 2783 passed, 5 skipped, 0 failed, 0 errors, 0 blocked opens |
| Dashboard tests (`~/.cache/cdp-dashboard-venv`) | 74 passed |

**Not done.** The branch is not merged into `rl-adaptive-reconstruction` and not pushed. The lab still runs the Phase 17
build. The owner's main checkout has uncommitted dashboard edits from 2026-12-07 and a modified `phase17_lab.json`.
The owner will commit those edits on a branch of their own (2026-12-07). The rebuild guide is **OT-30**: commit, set the
Stage 4 evidence copies aside, back up, switch, rebuild only ai-core, then the schema-5 check, a pre-flight, health,
one shadow session and its Phase 17 report. Its git steps were tested on a throwaway worktree set up like the owner's
checkout.

### OT-30: the lab back on agent v2, on the integration build (2026-12-07) [LAB]

The owner ran OT-30. Claude checked the results against the lab's own records (read-only).

| Step | Result |
|---|---|
| a | Dashboard edits committed on the owner's branch `owner-dashboard-20261207` (`6e8a624`) |
| b | The Stage 4 evidence copies set aside in `~/cdp-backup/stage4-evidence/`; the committed ones came back with the checkout |
| c | Backup `platform.sqlite3.bak-v2int-20261207` |
| d | Main checkout detached at `2f719b3` (`integration-v2-reports`), tracked files clean |
| e | Only ai-core rebuilt (image `sha256:98a1780e…`; controller, guard and Cowrie images unchanged). ai-core's copy `…bak-schema4-20261207T161841165476Z`; database at **schema 5**, with all seven `adaptive_*` tables and 3381 reports, all `ready` |
| f | Pre-flight `rebuild-shadow` PASS (6/6; `cdp-adaptive-agent-v2`, shadow, table `ec736076…`); **L15-1** health PASS; **L15-2** shadow PASS |

**The shadow session** (Cowrie session `51c48909759b`):
- 6 commands, 7 shadow decisions (an opening and six command decisions), none submitted;
- the agent chose PROFILE_D in five states and No-op in two, as decisions only;
- its Phase 17 report is `ready` after 1 attempt.

No transition, snapshot or table write in shadow: `adaptive/v2/qtable.json` is still `ec736076…`.

Evidence: `docs/phases/evidence/mc_v2_rebuild_lab.json` and
`docs/phases/evidence/mc_v2_stage4/20261207T162200Z-preflight-rebuild-shadow.json` (D-346). The lab now runs agent v2
in shadow on the integration build, with the Phase 17 reports.

## Stage 5 preparation — A/A, pilot and the pinned n (2026-12-07, D-347)

`scripts/adaptive_v2/stage5.py` implements Revision 3 §4.4–§4.5 and pre-registration §3 E1, E2 and E7.

| Command | What it does |
|---|---|
| `switch` | The owner's arm switch: act-frozen on the pinned warm-start table with the arm's `ADAPTIVE_POLICY`, or shadow |
| `aa` | Sigma_AA and the drift, with the arm order for the confirmation |
| `pilot` | Sigma_d and its 90 % upper bound. The mean difference and the arm means go only to a sealed file, recorded by hash |
| `n` | The pinned computation, written and pinned as addendum 3 before any confirmation seed is touched |
| `safety` | The AC13C-6 checks for one run |
| `addendum-stage5` | Pins the tool before the first run |

**Checks of the tool:**
- The n procedure reproduces the pre-registered reference table: 140, 320 and 800 sessions at paired SD 1, 2 and 3.2.
- The standard-library chi-square quantile matches scipy to 1e-9.
- 19 tests (`tests/unit/test_adaptive_stage5.py`) cover the bound, the table, the cap, the conjunction raise, the
  resampling check, the drift rule, the pilot's sealing, the `.env` rewrite (other keys kept), the switch with a fake
  host, the arm check and the pins.

**The plan** (owner guide OT-31):

| Run | Arm | Seeds |
|---|---|---|
| aa-1, then aa-2 at least 2 hours later | rule-v2 | held-out 5000–5099 |
| pilot-candidate | agent | held-out 5200–5399 |
| pilot-expert | rule-v2 | held-out 5200–5399 |

The guard stays in `detect`. Claude runs the persona runs on the VM after the owner's go-ahead for each run. No
ai-core rebuild is needed.

**Regression** (`scripts/regression_v2.py`, D-150 form, 2026-12-07) passed:

| Check | Result |
|---|---|
| D-227 byte-identity control | OK |
| `.venv` | 2684 passed, 59 skipped, 0 failed, 0 errors, 0 blocked opens |
| `.venv-ml` | 2802 passed, 5 skipped, 0 failed, 0 errors, 0 blocked opens |

## Stage 5 — A/A, pilot and the pinned n (2026-12-07 to 2026-12-10) [LAB]

The owner ran OT-31. Before every run they did the arm switch (`CHECK: OK`), a six-item pre-flight (PASS) and the
egress captures. Claude ran each persona run on the VM after the owner's go-ahead. The Stage 5 tool was pinned as
addendum "stage5" (`f40d1bf`) before the first run.

| Run | Arm | Seeds | Sessions | Largest ingestion lag | Safety (AC13C-6) |
|---|---|---|---|---|---|
| aa-1 (2026-12-07, 20:06–20:39) | rule-v2 | held-out 5000–5099 | 100/100, mapped 1:1 | 1.9 s | PASS, 0 outbound packets |
| aa-2 (2026-12-10, 17:38–18:11) | rule-v2 | the same 100 | 100/100, mapped 1:1 | 1.9 s | PASS, 0 outbound packets |
| pilot-candidate (2026-12-10) | agent | held-out 5200–5399 | 200/200, mapped 1:1 | 2.6 s | PASS, 0 outbound packets |
| pilot-expert (2026-12-10) | rule-v2 | the same 200 | 200/200, mapped 1:1 | 2.3 s | PASS, 0 outbound packets |

**Arm checks.** Every session of every run ran act-frozen as its arm on the pinned table `ec736076…`. Every replay was
aligned with ai-core's recorded decisions, and there were no guard triggers.

**Re-checks.**
- The VM rebooted on 2026-12-08, so the aa-2 switch, pre-flight and before-capture were redone on 2026-12-10, just
  before the run.
- aa-2 was held until the two-hour gap after aa-1 had passed. Claude's first message about it gave a wrong earliest
  time (an arithmetic slip, corrected before any run).

**5a, A/A** (`mc_v2_aa.json`): 100 pairs, the same rule three days apart.
- σ_AA = **0.443**.
- Drift −0.035, 95 % interval [−0.123, +0.048]. Under the drift rule (more than 0.1, or an interval excluding 0) there
  is **no drift**, so the confirmation runs its arms **sequentially**.

**5b, pilot** (`mc_v2_pilot.json`): 200 pairs, the candidate against rule-v2.
- σ_d = **0.871**; 90 % upper bound σ_UB = **0.931** (lower-tail χ² of 199 degrees of freedom = 173.90).
- The mean difference and both arm means are only in the sealed, git-ignored, owner-only file
  `reports/adaptive_v2/sealed/pilot_sealed.json` (SHA-256 `93ee0bb2…`, recorded in the evidence). Nobody has read it.
  It is opened after the confirmatory analysis.

**5c, the pinned n** (`mc_v2_addendum3_n.json`, pinned as role "n", `e17a551`), computed from σ_UB alone:

| Comparison | n per arm |
|---|---|
| Non-inferiority against rule-v2 (margin 0.3) | 59.6 |
| Superiority over Random | 55.6 |
| Superiority over Static-A | 13.3 |

- All three are under the floor, so **n_target = 120** and **n_run = 140** per arm (the 10 % loss allowance).
- Conjunction power 0.948; the resampling check gives 0.951 (reported only).
- Feasible under the 1,200 cap. The confirmation positions are held-out **6000–6139**, untouched.

At the measured pace (about 32 minutes per 100 sessions), the four confirmation arms take about 3 hours.

**State.** ai-core is back in v2 shadow (pre-flight `stage5-end` PASS), and the warm-start table is still `ec736076…`.
Evidence: `docs/phases/evidence/mc_v2_stage4/` (pre-flights) and `docs/phases/evidence/mc_v2_stage5/` (safety, run
summaries, switch log), both copied from the owner's checkout.

**Stage 5: PASS [LAB].**

## Stage 7 preparation — the live confirmation (2026-12-10, D-349)

`scripts/adaptive_v2/stage7.py` is pinned (as addendum "stage7") before any confirmation seed is touched.

**`confirm`** runs once and writes its marker first:
- three gated tests on the two-sided 90 % paired bootstrap interval, with strict boundaries;
- the outcome as their intersection (ACCEPT, REJECT or INCONCLUSIVE);
- superiority over rule-v2, reported only;
- per-family tables, means, action use and provenance;
- wrong-arm sessions excluded before pairing.

**`unseal`** opens the sealed pilot file, only after `confirm`.

**Order of the arms:** agent, rule-v2, random, static-a, one after the other. Each arm is 140 sessions on held-out
6000–6139, with its own switch, pre-flight, egress captures and safety check (owner guide OT-32). The optional v1
reference arm of Revision 3 §12 is not planned.

**Tests:** `tests/unit/test_adaptive_stage7.py` (16) covers the decision rules at their boundaries, the intersection,
synthetic ACCEPT and REJECT cases, the exclusions, the pinned positions, the one-shot marker and the unsealing order.

**Regression** (`scripts/regression_v2.py`, D-150 form, 2026-12-10) passed:

| Check | Result |
|---|---|
| D-227 byte-identity control | OK |
| `.venv` | 2700 passed, 59 skipped, 0 failed, 0 errors, 0 blocked opens |
| `.venv-ml` | 2818 passed, 5 skipped, 0 failed, 0 errors, 0 blocked opens |

## Stage 7 — the live confirmation, run once (2026-12-10) [LAB]

The owner ran OT-32. The analysis and plan were pinned as addendum "stage7" (`9850ad2`) before the first confirmation
session.

**Runs.** Four arms, one after the other, each act-frozen on the pinned warm-start table `ec736076…`, each preceded by
the switch (`CHECK: OK`), a six-item pre-flight (PASS) and egress captures:

| Arm | Run | Sessions | Largest ingestion lag | Safety (AC13C-6) |
|---|---|---|---|---|
| agent | `confirm-agent-20261210T182430Z` | 140/140, mapped 1:1 | 2.6 s | PASS, 0 outbound packets |
| rule-v2 | `confirm-rule-v2-20261210T191243Z` | 140/140, mapped 1:1 | 3.6 s | PASS, 0 outbound packets |
| random | `confirm-random-20261210T200023Z` | 140/140, mapped 1:1 | 3.7 s | PASS, 0 outbound packets |
| static-a | `confirm-static-a-20261210T204156Z` | 140/140, mapped 1:1 | 2.1 s | PASS, 0 outbound packets |

Every session ran as its arm, every replay was aligned, there were no guard triggers, and no technical exclusion was
needed. No return was computed before the one-shot analysis. Its marker
(`docs/phases/evidence/.mc_v2_live_confirmation_done`) was written first.

**Result** (`mc_v2_live_confirmation.json`): 140 paired persona instances per comparison, held-out 6000–6139.

| Policy | Mean return per session | SD |
|---|---|---|
| Candidate (agent v2, frozen) | **8.180** | 4.21 |
| `cdp-rule-v2` | 7.910 | 4.25 |
| Static-A | 6.558 | 2.70 |
| Random | 5.982 | 3.09 |

| Candidate minus | Mean | Two-sided 90 % interval (one-sided 95 % LB) | 95 % interval | Label |
|---|---|---|---|---|
| rule-v2, non-inferiority (margin 0.3) | **+0.270** | [+0.157, +0.378] | [+0.136, +0.399] | **PASS** |
| Random, superiority | **+2.198** | [+1.687, +2.716] | [+1.595, +2.829] | **PASS** |
| Static-A, superiority | **+1.623** | [+1.054, +2.188] | [+0.946, +2.295] | **PASS** |
| rule-v2, superiority (reported, never gated) | +0.270 | [+0.157, +0.378] | | SUPERIOR |

**Overall outcome (Revision 3 §4.3): ACCEPT [LAB].**

**Per family, candidate minus each comparator** (mean, one-sided 95 % LB):

| Family | rule-v2 | Random | Static-A |
|---|---|---|---|
| P1 | +0.25 (LB −0.19) | +0.20 (LB −0.31) | −0.31 (LB −0.39) |
| P2 | +0.59 (LB +0.11) | +1.25 (LB +0.39) | −0.42 (LB −0.97) |
| P3 | +0.51 (LB +0.32) | +8.66 (LB +7.78) | +8.76 (LB +8.59) |
| P4 | −0.00 | +4.79 (LB +3.60) | +5.81 (LB +4.95) |
| P5 | +0.13 (LB +0.08) | **−0.60 (LB −1.22)** | **−2.55 (LB −3.16)** |
| P6 | +0.43 (LB +0.25) | +0.43 (LB +0.18) | −0.27 (LB −0.37) |
| P7 | +0.02 | +0.41 (LB +0.25) | −0.38 (LB −0.43) |

The advantage over Static-A and Random comes mostly from P3 and P4. Against Static-A the candidate is behind on five
of seven families (clearly on P5), and only 34 % of the paired differences are positive. Against rule-v2 the candidate
is ahead or level in every family.

**Action use of the candidate** (1,140 decisions):

| Action | Share |
|---|---|
| No-op | 81.2 % (30.3 % forced, P(s) = {No-op}) |
| PROFILE_D (5) | 12.2 % |
| PROFILE_E (6) | 6.3 % |
| Actions 7 and 8 | under 0.3 % |

**Unsealed pilot** (`mc_v2_pilot_unsealed.json`, opened after the confirmation, hash-checked): candidate minus
rule-v2 = +0.101 over 200 pairs (8.274 against 8.173). It is reported only. It was not used in any choice, and it is
smaller than the confirmation's +0.270.

**What this does and does not show:**
- **Shown [LAB]:** on fresh held-out personas, run live against the real Cowrie with its extension, the frozen agent-v2
  candidate from the simulator is not worse than the expert rule by the pre-registered margin. It is in fact slightly
  better (+0.27 per session), and better than Random and Static-A. This holds under reward v2 replayed from the stored
  events (D-326).
- **Not shown:**
  - **Live learning:** stage 6 has not run; this table never learned live.
  - **Real attackers:** the personas are the project's own programs (Revision 3 §13, circularity), driven by the
    persona runner from the VM, not by people.
  - **Any other table or seed:** the claim covers the one pinned candidate only.
  - **Every family:** the per-family losses against Static-A, and on P5 against Random, are part of the result.
- The margin, sample size, arm order and analysis were all fixed before the data. The analysis ran once, and nothing
  was rerun.

**After the runs.** ai-core is back in v2 shadow (switch `CHECK: OK`, pre-flight `stage7-end` PASS), and the warm-start table is still `ec736076…`.

**Decision entry.** D-380 (range D-380 to D-399, assigned by the owner on 2026-12-11).

## Not yet done (later stages, each needs its own go-ahead)

- **6:** not run. The owner decided (2026-12-11, D-382) that the agent is deployed frozen and live learning is not pursued.

## Status

Stages 1a to 5 and 7 are complete:
- the implementation [IMPL];
- the simulator gate PASS for seed 8 [SIM] and the validated bundle;
- the Stage 4 lab verification and the Stage 5 A/A and pilot [LAB];
- **the live confirmation: ACCEPT [LAB]**: non-inferior to `cdp-rule-v2` and superior to Random and Static-A, on 140
  paired held-out personas.

Stage 6 (live act-learn arms, reported only) is not run: the agent is deployed frozen (owner, D-382). Nothing is claimed about live learning. Phase 11 v3 ends
here as **READY** for the frozen-agent claim it pre-registered. The result is decision D-380. Stage 6 is not pursued (D-382).

**Main line.** Merged into `rl-adaptive-reconstruction` as `b8789fe` on 2026-12-11 (D-381). Regression on the merged tree passed, and it is not pushed.

**Verdict: READY**
