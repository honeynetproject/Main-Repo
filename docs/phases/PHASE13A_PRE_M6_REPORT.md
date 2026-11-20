# Phase 13A — pre-M6 work: report

Date: 2026-11-20. Branch `audit-remediation-2026-11-19`. Plan and decisions: D-206 (owner, 2026-11-20).

**No test data was touched.** The sealed set was neither derived nor read, and the M6 pass (`m6_test.py run`) was
not run: it needs separate owner authorization.

| Commit | Content |
|---|---|
| `283c99d` | tooling (P1–P5) and D-206 |
| `6dc94dd` | final AC-3 and E2 evidence |
| `095bfae` | a metric fix found by the rehearsal |
| this commit | this report |

## 1. What was implemented, and where

| Item | Files | What it does |
|---|---|---|
| P1 Final AC-3 run | `ai_core/rl_training/ac3.py`, `e1.py`, `scripts/phase13a/run_phase13a.py evidence-ac3`, `build_router_cache.py` | **A5:** every tuple is also tested on X without its branch, in one Holm family of 24; each family needs both a composite pass and a no-branch pass. **G3-08:** the cache spec key `ac3_n` lists exactly the instances the suite can draw. **G3-07:** `nested_bootstrap_ci` (200 × 200), reported only |
| P2 Diagnostic learners | `scripts/phase13a/diagnostic_learners.py`, `m6_learners.py` | Tabular Q-learning over (state, H_p), (state, H_b) and (state, H_p, H_b), with the M5 configuration, caches and seeds. Its tables are never `cdp-qtable`. Uncovered rows use `cdp-fallback-v1` |
| P3 E2 replay | `scripts/phase13a/e2_replay.py` | Temporary copy of the raw Cowrie log, replayed into a temporary SQLite database. One snapshot per non-empty command, classified by `rules`, then decided by the 10 policy tables |
| P4/P5 M6 driver | `scripts/phase13a/m6_test.py` | `rehearse` on `S_val`; `run` as the single-use pass (clean tree, seal verified, inputs pinned by SHA-256, access log, refusal once results exist, results written by an atomic rename); `analyse` on the stored results. Analyses: safety S-1 to S-6 first, AC-6, AC-16, V9, transfer, learner effects, §12.3 metrics |
| Sealed-set loader | `run_phase13a.sealed_test_instances` | Re-derives the set and compares it with the committed manifest; the cache builder's `sealed_test` key uses it |

## 2. Results

**Final AC-3 run** (`phase13a_ac3.json`). Uses the primary `rules` cache: 134,839 entries, all schema-valid. Runtime
317 s.
- **AC-3 passes.** All six families with a reaction rule pass both the composite test and the no-branch test.
- Every one of the 24 tests has Holm p = 0.0024 (the floor, 24/10,001) and n = 400.
- The no-branch TV_bc is lowest for F4-R− (0.266) and F7-R− (0.272).
- The identity controls are exact. The calibration controls gave 2 rejections against a bound of 3.
- **G3-07:** on the 6 non-degenerate tuples and the 20 controls, the nested-permutation CIs move the lower bounds by
  at most 0.006 and the upper bounds by at most 0.014 compared with the plug-in CIs.

**E2 lab replay** (`phase13a_e2.json`). 31 sessions, 906 command snapshots; 9 sessions have no commands.
- **Covered:** 99.7% of snapshots are in states covered by training. The states visited are 116 (540), 48 (176),
  52 (90), 58 (73) and 56 (24); the uncovered ones are 136 (2) and 128 (1).
- **Decision audit:** 0 unsupported actions; every fallback decision follows `cdp-fallback-v1`; two passes are
  identical.
- **State 52:** the lab visits it 90 times. That is the state where seeds 1502, 1508 and 1509 deploy `PROFILE_A`
  (M5 report §4).

**Diagnostic learners** (`reports/phase13a/m6/learners/learners.json`, git-ignored; recorded at clean `6dc94dd`).
30 × 240,000 episodes, 16–22 minutes each.

| Learner | Rows visited | Rows covered (100 visits / 30 per supported action) |
|---|---|---|
| L_p | 24–25 | 19–20 |
| L_b | 14–17 | 11 |
| L_pb | 39–43 | 25–26 |

**Rehearsal on `S_val`** (`reports/phase13a/m6/rehearsal/evidence.json`, git-ignored). 30 instances per training
family, 113 conditions. About 8 minutes of evaluation and 2 minutes of analysis.
- **Pipeline:** the caches built and validated, and the inputs stayed unchanged.
- **AC-6:** RL beats ST-A, ST-G, RN-9 and RN-S, but ties RB-1 and RB-2 exactly (difference 0, p = 1).
- **Safety:** EAR is 0.075 at the procedure level, with an upper bound of 0.153, so S-1, S-2 and S-6 fail. The
  designated seed's EAR is 0.
- **Controls:** AC-16 is non-inferior at all 107 conditions, and V9 holds.
- **Transfer:** under the `model` classifier mode RL trails RB-2 by 0.69.
- **Learners:** Δ_p = −0.15 and Δ_b = 0.

These are validation numbers, used only to check the pipeline. They match M4 and M5 (RL ties RB-2; three seeds
expose egress in state 52).

## 3. Tests actually run

- 13A suite plus the guard tests (`.venv-ml`, data-boundary plugin, at the tooling commit): 351 passed, 0 blocked
  opens.
- New and changed tests (`.venv`): AC-3, diagnostic learners, M5 and M6, 28 passed. The M6 tests passed again after
  `095bfae`.
- `compileall` is clean.
- D-150 regression: run `20261120T093701Z`, at `095bfae`.
  - The control is `ok`: tracked inputs identical to `1150b35`, model SHA-256 ok.
  - `.venv`: 1800 passed, 55 skipped, 0 failed. `.venv-ml`: 1918 passed, 1 skipped, 0 failed.
  - 0 blocked opens.
  - The tool's overall result is `false` only because of the 5 known renamed IDs per venv (D-192, G3-27).

## 4. Deviations, known issues and risks

1. **The learner module moved to `scripts/`.** `test_rl_training_agent_adapter.py` forbids `ai_core/rl_training`
   from reimplementing selection or updates (RT-12). AC-12(e) forbids editing that test, so the module lives
   outside the package. D-206's file list was corrected before the commit.
2. **E2 command count.** The log holds 907 command rows: one empty command is not counted by the session's
   `command_count`. The replay uses non-empty commands only, which gives the spec's 906, and checks this per
   session. It also replays log generations oldest first, which avoids a rotation warning.
3. **Degenerate random-effects fits.** When the paired differences have no variance (for example RL against RB-2,
   exactly 0), the random-effects p is undefined. The procedure-level rule then uses the bootstrap p alone, and the
   evidence says so (`random_effects_degenerate`). For an exact tie this gives p = 1 (no superiority). For V9 it
   gives p = 1/10,001 (the neutral control rejects). This is how D-206 item 4 was implemented; it changes no frozen
   value.
4. **A figure in a commit message.** The `6dc94dd` message says the G3-07 CIs are "within 0.01". The upper bounds
   actually move by up to 0.014 (§2 gives the exact figures). History is not rewritten for this.
5. **Provenance of the AC-3 evidence.** Its `git` block lists one dirty path: the E2 evidence file, which was
   written before AC-3 finished. The code was clean at `283c99d`.
6. **Metric fix after the rehearsal** (`095bfae`): the share of states differing from RB-2 is now also reported
   over covered states. The rehearsal was re-analysed; evaluation code was unchanged.
7. **Not re-run:** the `rules` cache parity check (AC-14), because the builder's classification path is unchanged.
   The new caches pass the 100% schema validation.
8. **What the test pass is expected to show** (from M5 and the rehearsal): AC-13 fails at the procedure level,
   because seeds 1502, 1508 and 1509 leave egress available in state 52; and AC-6 fails against RB-1 and RB-2,
   because RL ties them. The phase verdict is already NOT READY (AC-7, AC-2b). M6 supplies the results that §18
   requires to be reported in full, and the evidence for the §18.2 diagnosis.

## 5. Scope confirmation

- No change to the agent, the encoder, the action registry, `cdp-reward-v1`, pinned files, models, datasets,
  annotations, Cowrie, Docker or compose.
- No existing test edited.
- No live wiring. No Phase 10 TEST data.
- No sealed-set access. Nothing pushed.

## 6. Next step: the M6 pass (needs owner authorization)

```bash
python3 scripts/phase13a/m6_test.py run
```

The command runs on a clean tree, once. It takes about 10–15 minutes, then writes
`docs/phases/evidence/phase13a_m6.json` and access-log entries. After that, the M6 report, then M7 (bundle,
diagnosis matrix, the G3-27 rename map, final report).

## 7. Verdict for the pre-M6 work

The pre-M6 work is implemented, run and verified on validation data: AC-3 passes under the primary mode, E2 is
complete, the learners are trained, and the rehearsal is clean. This verdict is about readiness for the M6 pass
only. The phase stays NOT READY on AC-7 and AC-2b (M5).

**READY**
