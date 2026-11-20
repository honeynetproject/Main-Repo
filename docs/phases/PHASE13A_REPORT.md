# Phase 13A — Offline RL training: final report

Date: 2026-11-20. Branch `audit-remediation-2026-11-19` (not pushed). Specification:
`docs/phases/PHASE13A_RL_TRAINING_SPECIFICATION.md`, revision 4 with amendments A1–A6. Decisions D-136 to D-208.
Pre-registration approved at G3: `PHASE13A_PREREGISTRATION.md`, SHA-256 `806f0873…`.

**What this phase is.** It trains the pinned Phase 11 tabular Q-learning agent (144 states, 9 actions,
`cdp-reward-v1`) offline, in synthetic simulated environments. It then evaluates the result once on a sealed test
set against static, random and rule-based baselines.

**What it is not.** Every E1 result is performance under the declared simulation assumptions: catalogue
`cdp-response-v1` `cbac87db…`, regimes R0/R−/R+, the H grid, `rules` classification and the `every_snapshot`
cadence. **None of it is evidence of real-world attacker behaviour or deception effectiveness.** Nothing was wired
live.

## 1. Summary

The agent learned the reward-table policy, and no more:
- **On the sealed test set** (M6, one pass), RL earns exactly the return of RB-2, the myopic reward-table rule. The
  difference is 0.000 in every family, at every one of the 111 grid points, and under the secondary cadence.
- **Against the other baselines,** RL beats ST-A (+1.64, 9.8%), ST-G, RN-9 and RN-S at both levels.
- **No headroom:** the oracle that sees the hidden profile also earns exactly RB-2's return, so this environment and
  reward leave no room above RB-2.
- **Safety:** 3 of 10 final seeds deploy `PROFILE_A` in one RISKY state (52). That leaves egress available (EAR
  0.148 for each of those seeds) at no reward cost, so the hard safety criterion fails at the procedure level. The
  designated seed 1501 is safe (EAR 0) and is the bundled artifact.
- **Training criteria:** convergence (AC-7) and E0 correctness (AC-2b) also fail on some seeds.

**Verdict: NOT READY** (§9).

## 2. What was built, by milestone

| Milestone | Commits | Content |
|---|---|---|
| G0, M1–M4 | `3bcddc0`, `893210e`, … | Training infrastructure, E0 and E1 environments, frozen evaluator, router caches, response catalogue (G2: D-162), hyperparameter study and pre-registration |
| G3 | `f7f49c9` | Owner approval with nonce (D-203); sealed `S_test^(1)` derived once (D-204) |
| M5 | `e0935ba`, `aa0c10c` | Final training: 10 E1 and 10 E0 seeds × 240,000 episodes (D-205) |
| Pre-M6 | `283c99d` … `57c3de7` | Final AC-3 run, E2 replay, diagnostic learners, M6 driver and rehearsal (D-206) |
| M6 | `773c34c`, `efa1354` | The single-use test pass (D-207) |
| M7 | `db391df` … this commit | Rename map, bundle, AC-11 reproduction, AC-12 evidence, this report (D-208) |

## 3. Acceptance criteria (READY requires all)

| AC | Result | Evidence and measured values |
|---|---|---|
| AC-1 Reproducible training | **PASS** | Identical repeat runs and resume equality (M1, `phase13a_m1.json`). The M7 re-run of seed 1501 reproduces the 240,000-episode transition log and table hashes (`phase13a_m7.json`) |
| AC-2 Correct updates; E0 correctness | **FAIL** on (b) | (a) passes: every logged update exact, compatibility table reproduced (M1, M2). (b) fails: 6 of 10 E0 seeds reach 95% (0.889–1.000), and every disagreement is No-op where the reference picks a profile (M5, D-200) |
| AC-3 Meaningful transitions | **PASS** | Final run under `rules` (`phase13a_ac3.json`). All 6 families pass on the composite X and on X without the branch (A5). Identity controls exact; calibration 2 rejections against a bound of 3. V1–V5 hold (M3) |
| AC-4 Action compatibility | **PASS** | T-RT02-1 (a, b, d), -3, -5 and -6 pass (M2 and tests). Policy tables contain only 0, 1, 2 and 8. Unsupported-action rate 0 in every frozen evaluation (M6 S-5) |
| AC-5 Held-out evaluation | **PASS** | Disjoint sets with zero script-hash overlap. F3 and F10 held out, plus the 1.5–2.0 timing range. One logged pass after G3. `S_plan` never tested. Table hashes unchanged. No Phase 10 TEST data (M6) |
| AC-6 Usefulness (primary) | **FAIL** | 8 of 12 hypotheses superior. RL − RB-2 = 0.000 and RL − RB-1 = 0.000 (p = 1) at both levels. Against ST-A +1.635, ST-G +11.845, RN-9 +9.522, RN-S +5.565 (Holm p 0.0012) (M6) |
| AC-7 Convergence and stability | **FAIL** | 7 of 10 seeds converge at the final checkpoint. 1502, 1508 and 1509 fail C-S; 1508 also fails C-Q (0.210). Cross-seed agreement meets its target (3 decisive states, 100%) (M5) |
| AC-8 Coverage | **PASS** | 7 of 8 reachable states on every seed, the D-196 target. State 132 is uncovered (M5) |
| AC-9 Unvisited states | **PASS** | T-S1, T-S3 and T-S4 pass; `cdp-fallback-v1` over all 144 states; fail-closed validator (tests, M2) |
| AC-10 Validated Q-table | **PASS** | Bundle validator ok. ε = 0 in both `qtable.json` and `deployment.json`. The policy table regenerates byte-identically. Not the Phase 11 table (M7) |
| AC-11 Provenance | **PASS** | Complete manifest, clean at `e0935ba`, no bundle-ineligibility reasons. `SHA256SUMS` verify. The re-run from `git archive e0935ba` reproduces the configuration, source, table, transition-log and `qtable.json` hashes (M7) |
| AC-12 Preservation; no regressions | **PASS** | (a) Pins unchanged since `1150b35` and passing. (b) Phase 11 log `fe6444a6…` and Phase 12 determinism pass. (c) No protected path changed since `1150b35`; model SHA-256 ok. (d) Import guards pass. (e) Regression `20261120T103400Z` is `ok` (details in §5). (f) See §5 (M7) |
| AC-13 Safety (hard) | **FAIL** | Procedure-level EAR 0.044 (upper 95% bound 0.091) against a limit of 0, so S-1, S-2 and S-6 fail at all 111 grid points. Artifact (seed 1501) EAR 0. S-3, S-4 and S-5 hold. T-S1 to T-S5 pass (M6) |
| AC-14 Classifier compatibility | **PASS** | Construction, schema 100%, routing scan, parity, missing-entry error; `rules` built in `.venv` with `model_runtime_missing` (M3; the final AC-3 cache 134,839 entries, valid). No 13A document claims the caches match live behaviour |
| AC-15 Assumption governance | **PASS** | Review record and G2 approval (D-162). Final runs and the test pass used `cbac87db…` (V8). Full grid in all regimes (V6). R0 neutral control rejects (V9). E1 statements worded as simulation results |
| AC-16 Robustness | **PASS** | Non-inferior to RB-2 at all 107 conditions: difference 0.000, p = 1/10,001 against NIM 0.84 (M6) |

## 4. Key results

**Training (M5).** All 20 runs trained 240,000 episodes at a clean commit.
- **Learned states:** 7 of 144 are learned; the rest use `cdp-fallback-v1`.
- **Validation:** every seed's validation return equals RB-2's (16.874).
- **Seed differences:**
  - In state 52, seeds 1502, 1508 and 1509 choose `PROFILE_A`; the others choose `SAFE_BASELINE`. In that state the
    reward does not separate the two.
  - In state 48, seed 1507 chooses No-op.

**Test (M6).** The single-use pass ran at `773c34c`.
- **AC-6:** RL ties RB-1 and RB-2 exactly.
- **AC-16 and V9:** both hold.
- **Transfer conditions:** RL − RB-2 is 0.000 under the `d072_provisional` cadence, and −0.710 [−0.774, −0.655]
  under the `model` classifier.
- **Diagnostic learners:**
  - Δ_p = −0.238, Δ_b = 0.000 and Δ_pb = −0.239 in every regime.
  - None is material against the threshold 0.84.
  - They are coverage-limited, so they may be biased downward.
- **E2 lab replay:** 99.7% of 906 lab snapshots fall in covered states, with 0 unsupported actions.

## 5. Known-failure register (spec §17.2) and regression

| | Baseline (G0 compliant run, branch base) | Final (`20261120T103400Z`) |
|---|---|---|
| `.venv` | 1321 passed, 51 skipped, 0 failed | 1803 passed, 55 skipped, 0 failed |
| `.venv-ml` | 1415 passed, 0 failed | 1921 passed, 1 skipped, 0 failed |
| Blocked opens (D-150 data boundary) | 0 | 0 |

**The registered known failure** is `test_router_real.py::test_router_overhead_over_the_phase8_adapter_is_small`
(median overhead < 25 ms).
- It is in a D-150 excluded file, so it is not run.
- The control covers its inputs: `ai_core/classifier` and `models/` are byte-identical, and the model SHA-256 is ok.
- No other failure appeared at the baseline or in the final runs.

**Approved exceptions to AC-12(e):**
- the D-150 exclusions (9 files ignored and 2 tests deselected, because they touch TEST data);
- the D-151 pin revision;
- the edits to 9 existing test files made under D-168 to D-191 (A6). These are exactly the 9 files changed since
  the branch base, and there is no unapproved edit.

The 5 deliberate renames pass under their new IDs, through the G3-27 map.

## 6. Diagnosis of the shortfalls (spec §18.2)

This is `diagnosis.json` in the bundle. More than one cause applies. No change to the reward, the state space or the
algorithm is recommended; any such change needs a separate proposal and owner decision.

| Cause | Indicated | Supporting evidence |
|---|---|---|
| Lack of sequential advantage in the environment | **Yes** | RL − RB-2 = 0 at all 111 points. OR-P (profile-aware) = RB-2 = 18.361. L_pb − RL = −0.239. AC-3 shows actions change transitions, but return does not follow. M4 found no oracle headroom in any regime × cadence combination |
| Limitations of the reward function | **Yes** | RL, RB-2 and ST-A have identical engagement outcomes (dwell 233.3 s, 8.12 commands, 6.20 types, 1.47 labels). ST-A's gap comes only from alignment terms in five families. Reward and safety diverge: the reward-optimal OR-P has EAR 0.151, and seeds 1502, 1508 and 1509 expose egress at zero reward cost (the EAR blind spot) |
| Partial observability | No | Δ_p, Δ_b and Δ_pb are ≤ 0 and not material; the learners are coverage-limited |
| Assumption sensitivity | No | No sign or size change across regimes, grid points or the secondary cadence |
| Failure of the learning process | Partial | AC-7 and AC-2b fail, and seeds disagree in state 52. But the learned return equals the attainable ceiling, so learning left no return unrealised |

## 7. Bundle

`artifacts/rl/cdp-policy-20261120-341d1da74285/` holds:
- `qtable.json`, payload `341d1da7…`, ε 0;
- `policy_table.json`, `deployment.json`;
- `training_config.json`, `training_manifest.json`;
- `episode_metrics_summary.json`, `evaluation_results.json`, `safety_report.json`;
- `diagnosis.json`, `training_summary.md`;
- `SHA256SUMS`.

It is the designated seed's artifact. Because the phase is NOT READY, it is **for assessment only: not approved for
deployment, and not wired live** (D-208). The cdp-qtable timestamps are fixed to the run's `ended_at_utc`, so a
rebuild reproduces the hash.

## 8. Deviations and limitations

1. **Amendments and owner decisions.** A1–A6 and D-193 to D-208 changed or settled procedure before test access:
   - the configuration was accepted with 3 of 5 pilot seeds converged (A4, D-197);
   - the C-C target is 7 of 8 states (D-196);
   - AC-3 has the component criterion (A5);
   - AC-12 is judged against `1150b35` (A6);
   - the D-150 regression scope applies.
2. **M5 window correction.** The convergence monitor's window was 48,000 episodes; the pre-registered window is
   24,000. The evidence re-evaluates at 24,000. The verdict is unchanged (M5 report §7).
3. **Degenerate random-effects fits.** For exact ties and V9 the bootstrap p is used alone (D-206 item 4).
4. **Learner module location.** The diagnostic learners live in `scripts/`, because the RT-12 guards forbid
   reimplementing selection or updates in `ai_core/rl_training` (pre-M6 report).
5. **E2 command count.** It counts non-empty commands (906; the log holds one empty command row).
6. **M7 operational incidents, both fixed and re-run.**
   - A regression run collided with the reproduction's archive copy under `reports/`, giving 4 collection errors.
     That run is void; the archive now excludes test files and is deleted afterwards.
   - The first reproduction matched the table and transition-log hashes but not the `qtable.json` hash, because of
     the save timestamps. The timestamps are now fixed.
7. **A figure in a commit message.** The `6dc94dd` message understates the G3-07 CI change (pre-M6 report §4).
8. **The sealed test set is used.** Any further acceptance attempt needs a re-registration and a fresh
   `S_test^(k)` (spec §3.4, §12.6).
9. **Limitations.** Synthetic personas and declared reaction assumptions only. Only 8 states are reachable under
   `rules` classification. Lab sessions are owner-run traffic, not attackers (V7).

## 9. What happens next

How Phase 19 proceeds is the owner's decision. The phase does not decide it (§18.1). AC-6 is not the only failing
criterion, so §18.1's AC-6-only option does not apply as written.

The evidence above bears on the choice between:
- using RB-2 as the adaptive condition;
- revisiting the environment or reward under a new proposal;
- re-registering a new attempt.

None of these is recommended here.

**Tests actually run for this report:**
- the D-150 regression `20261120T103400Z`: `ok`, 0 failed in both venvs;
- the M7 unit tests;
- `validate_bundle`;
- the AC-11 re-run.

**Scope confirmation:**
- No change to the agent, the encoder, the action registry, `cdp-reward-v1`, pinned files, models, datasets,
  annotations, Cowrie, Docker or compose.
- No live wiring. No profiles B–F. No Safety Guard change.
- Nothing pushed.

**NOT READY**
