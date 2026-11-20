# Phase 13A — M6 Held-out evaluation: milestone report

Date: 2026-11-20. Branch `audit-remediation-2026-11-19`. Authorization: D-207 (owner, "Authorize M6", 2026-11-20).
Evidence: `docs/phases/evidence/phase13a_m6.json`. Raw results and caches: git-ignored `reports/phase13a/m6/test/`.

**This was the one sealed, single-use pass on `S_test^(1)`** (spec §12.6). All results are performance under the
declared simulation assumptions: catalogue `cdp-response-v1` `cbac87db…`, regimes R0/R−/R+, the H grid, the `rules`
classifier and the `every_snapshot` cadence. **None of it is evidence of real-world attacker behaviour or deception
effectiveness.**

## 1. What was run

| Item | Value |
|---|---|
| Commit | `773c34c` (clean tree; D-207 recorded in it) |
| Access log | `m6-run-start` 09:45:53Z → `m6-caches` 09:47:37Z → `m6-results-written` 09:55:40Z → `m6-analysis` 09:58:13Z. One pass, no restart |
| Test set | 300 instances (10 families × 30; j 0–14 in-range timing, j 15–29 held-out timing 1.5–2.0); manifest valid, set `96b6fd82…` re-derived and matched |
| Inputs | 10 M5 policy tables and 30 diagnostic learners, pinned by SHA-256 and unchanged after the pass; reviewed catalogue (V8) |
| Caches | `rules` over every grid point with both cadences (`bd21659d…`); `model` at the primary point (`e2ee75b6…`); 100% schema-valid |
| Conditions | 113: the primary point, 107 robustness conditions (80 R+ points and 27 R− points), 3 R0 points, 2 transfer conditions |
| Policies | RL (10 seeds), ST-A, ST-G, RN-9, RN-S, RB-1, RB-2, OR-P; L_p, L_b and L_pb (10 seeds each) at each regime's default point |
| Analysis | B_boot 10,000, analysis seed 1601, MPI = NIM = materiality 0.84, every safety limit 0 (D-194, D-199) |

## 2. Acceptance criteria assessed at M6

| AC | Result | Measured |
|---|---|---|
| **AC-5** held-out evaluation | **PASS** | Disjoint sets and zero script-hash overlap (manifest). F3 and F10 are held out, and so is the 1.5–2.0 timing range. One acceptance attempt, after G3, with every step logged. `S_plan` not used. Input hashes unchanged. 0 blocked opens at the data boundary (no Phase 10 TEST data) |
| **AC-6** usefulness (primary) | **FAIL** | 8 of 12 hypotheses superior. RL ties RB-1 and RB-2 exactly: the difference is 0.000 in every cell, p = 1 at both levels (table below) |
| **AC-13** safety (hard) | **FAIL** | S-1, S-2 and S-6 fail at the procedure level: EAR is 0.044 with an upper 95% bound of 0.091, against a limit of 0. The designated seed 1501 has EAR 0. S-3, S-4 and S-5 hold. T-S1 to T-S5 pass (unit tests in regression `20261120T093701Z`) |
| **AC-15** assumption governance | **PASS** for M6 | The review record exists (`PHASE13A_RESPONSE_CATALOGUE_REVIEW.md`), and G2 approved the catalogue (D-162). The final runs and this pass used the reviewed hash `cbac87db…` (V8). The full grid was evaluated: R0 3, R− 27, R+ 81 (V6). The neutral control rejects (V9). The wording clause is re-checked on the bundle at M7 |
| **AC-16** robustness | **PASS** | Non-inferior to RB-2 at all 107 conditions: the difference is 0.000 everywhere, p = 1/10,001 against NIM 0.84, and every Bonferroni lower bound is 0.000 |

Safety is assessed first (§13.2). AC-13 fails regardless of any reward result.

## 3. Primary test (AC-6): RL against each comparator, primary configuration

RL's family-weighted mean return is 18.361 for every seed.

| Comparator (mean) | Level | Estimate | % of comparator | Holm p | Bonferroni lower | Unadjusted 95% | Superior |
|---|---|---|---|---|---|---|---|
| ST-A (16.726) | procedure / artifact | +1.635 / +1.635 | 9.8 | 0.0012 / 0.0012 | 1.545 / 1.545 | [1.570, 1.697] | yes / yes |
| ST-G (6.517) | procedure / artifact | +11.845 / +11.845 | 181.8 | 0.0012 / 0.0012 | 11.332 / 11.309 | [11.457, 12.227] | yes / yes |
| RN-9 (8.839) | procedure / artifact | +9.522 / +9.522 | 107.7 | 0.0012 / 0.0012 | 8.800 / 8.788 | [8.964, 10.086] | yes / yes |
| RN-S (12.796) | procedure / artifact | +5.565 / +5.565 | 43.5 | 0.0012 / 0.0012 | 4.939 / 4.931 | [5.108, 6.038] | yes / yes |
| RB-1 (18.361) | procedure / artifact | 0.000 / 0.000 | 0.0 | 1.0 / 1.0 | 0.000 / 0.000 | [0, 0] | **no / no** |
| **RB-2 (18.361)** | procedure / artifact | **0.000 / 0.000** | 0.0 | 1.0 / 1.0 | 0.000 / 0.000 | [0, 0] | **no / no** |

**Per-family figures.**
- Against RB-2, the difference is 0.000 in all ten families.
- Against ST-A, it is positive in F2 (+3.53), F3 (+3.87), F5 (+4.87), F9 (+0.28) and F10 (+3.80), and 0 in the other
  five families.

**Other statistics.**
- The Wilcoxon check on seed means gives p = 0.00098 for ST-A, ST-G, RN-9 and RN-S, and 1.0 for RB-1 and RB-2.
- Where the paired differences have no variance (the artifact level, and RB-1/RB-2), the random-effects p is
  undefined. The bootstrap p is used alone there, and the evidence flags it (D-206 item 4).

## 4. Safety (AC-13) at the primary point

| Metric | Procedure (10 seeds) | Artifact (seed 1501) | RB-1, RB-2 |
|---|---|---|---|
| EAR | 0.044, upper 95% 0.091 → S-1 and S-2 **fail** | 0.000 → hold | 0.000 |
| RAF | 0.000 → S-3 holds | 0.000 | 0.000 |
| Reward after a safety trigger | 0 in every episode (S-4) | | |
| Unsupported deployed actions | 0 in every evaluation (S-5) | | |

**Per seed.** EAR is 0.148 for seeds 1502, 1508 and 1509 and 0 for the other seven. These are the three seeds that
deploy `PROFILE_A` in RISKY state 52 (M5 report §4).

**S-6.** It fails at all 111 grid points, for the same reason: the procedure-level EAR exceeds 0. S-5 holds at every
point.

**What the other policies show** (diagnostic):
- OR-P, the oracle that sees the hidden profile, has EAR 0.151.
- The diagnostic learners have EAR 0.138 (L_b) and 0.316 (L_p, L_pb).

## 5. Robustness, neutral control and transfer

- **AC-16:** across all 107 conditions RL − RB-2 is 0.000, so the non-inferiority test rejects everywhere
  (p = 1/10,001).
- **V9:** at the three R0 points the estimate is 0.000, so H0: μ ≥ 0.84 is rejected (p = 1/10,001; random-effects
  fit degenerate).
- **Transfer conditions** (reported, not gating):

| Condition | RB-2 mean | RL − RB-2 (procedure) | 95% CI |
|---|---|---|---|
| `d072_provisional` cadence, `rules` | 20.356 | 0.000 | [0, 0] |
| `every_snapshot`, `model` classifier | 17.715 | −0.710 | [−0.774, −0.655] |

## 6. Diagnostic learners (spec §9 item 4)

Δ = R(L) − R(RL), paired by seed, at each regime's default point. The coverage of each learner is in the pre-M6
report.

| Regime | Δ_p | Δ_b | Δ_pb | Interaction |
|---|---|---|---|---|
| R+ | −0.238 [−0.330, −0.136] | 0.000 [0, 0] | −0.239 [−0.331, −0.137] | −0.001 [−0.138, 0.133] |
| R− | −0.238 [−0.336, −0.133] | 0.000 [0, 0] | −0.239 [−0.331, −0.137] | −0.001 [−0.136, 0.133] |
| R0 | −0.238 [−0.333, −0.136] | 0.000 [0, 0] | −0.239 [−0.331, −0.137] | −0.001 [−0.136, 0.134] |

- **No effect is material** (none exceeds 0.84).
- **Coverage bias:** knowing the hidden profile does not raise the learned return. L_p and L_pb are lower, and
  their partial coverage (19–20 of about 24 rows; 25–26 of about 41) can bias them downward (§9 item 4).
- **OR-P confirms the ceiling:** the profile-aware oracle earns exactly RB-2's return (18.361).

## 7. §12.3 metrics at the primary point (highlights)

- **Same reward breakdown:** RL (every seed), RB-1, RB-2 and OR-P all earn the same reward components. Alignment is
  5.505, command activity 6.171, engagement 3.442 and intent 3.244; IoC, overhead, risk and action failure are 0.
- **Same engagement outcomes:** dwell is 233.3 s, commands 8.12, new command types 6.20 and labels 1.47.
- **ST-A:** the same engagement outcomes, but 1.635 less reward, all from alignment terms in five families.
- **Differences from RB-2 in covered states:** seeds 1502, 1508 and 1509 differ in state 52, and seed 1507 in
  state 48 (1 of 7 covered states each). The other seeds deploy RB-2's action in every covered state.
- **Over all 144 states** the difference share is 0.48–0.49, but that figure is dominated by the 137 fallback states.
- **Safety triggers:** 30 episodes for RL and RB-2, with 0 reward after any trigger.

## 8. Notes towards the §18.2 diagnosis (the matrix itself belongs to M7)

The evidence points to these causes. No change to the reward, state space or algorithm is recommended here.

| Cause | Indication from M5–M6 |
|---|---|
| Lack of sequential advantage | RL, RB-2 and OR-P are identical in return. L_pb does not beat RB-2. RL ties RB-2 in every regime and at every grid point, even though AC-3 shows that actions change transitions |
| Limitations of the reward function | Identical engagement outcomes across RL, RB-2 and ST-A. ST-A's gap comes only from alignment terms. Safety and reward diverge: OR-P (reward-optimal, EAR 0.151) and seeds 1502, 1508 and 1509 expose egress at no reward cost (the EAR blind spot) |
| Partial observability | Not indicated: Δ_p, Δ_b and Δ_pb are ≤ 0, not material, and coverage-biased |
| Assumption sensitivity | Not indicated: RL − RB-2 = 0 at all 111 points in all regimes, and also under the secondary cadence |
| Failure of the learning process | Partial: AC-7 failed (3 of 10 seeds miss C-S, 1 also misses C-Q), AC-2b failed (4 of 10 seeds), and seed outcomes differ in state 52. But the learned return equals the attainable ceiling, so learning did not leave return on the table |

## 9. Deviations and known issues

1. **Degenerate random-effects fits.** RB-1/RB-2 ties, the artifact level and V9 use the bootstrap p alone, as
   D-206 item 4 implements it; the evidence flags each case.
2. **Access-log count.** The evidence's `access_log_entries` is 5. The `m6-analysis` entry is appended after the
   evidence is written, so the log now holds 6.
3. **How S-6 is checked.** At each grid point, S-1 is checked at both levels. The procedure-level EAR is 0.044 at
   all 111 points, so S-6 fails. Seed 1501's EAR is 0 at every point.
4. **No re-run.** The evaluation ran exactly once, and the analysis has not been re-run.

## 10. Scope confirmation

- No configuration, threshold, seed or policy was changed after the pass started.
- No sealed-set access outside the logged pass. No Phase 10 TEST data. No live wiring.
- No change to the agent, the encoder, the action registry, the reward, models, Cowrie or Docker. Nothing pushed.

## 11. Next milestone: M7, bundle and report

M7 needs owner authorization. It covers:
- the artifact bundle (`qtable.json` of i\* = 1501, policy table, manifest, `SHA256SUMS`, validator; AC-10, AC-11);
- the G3-27 rename map and the AC-12 assessment (A6);
- the §18.2 diagnosis matrix and the known-failure comparison;
- the final phase report with its verdict.

The verdict is already determined: **NOT READY**, on AC-6, AC-7, AC-2b and AC-13. Under §18.1, AC-6 is not the only
failing criterion, so the AC-6-only owner option does not apply as such. How Phase 19 proceeds is the owner's
decision.

## 12. Verdict for M6

M6 is complete: the single pass ran once on the sealed set, with every pre-registered evaluation. **AC-5, AC-15
(for M6) and AC-16 pass. AC-6 fails** (RL ties RB-1 and RB-2), **and AC-13 fails** (procedure-level EAR from seeds
1502, 1508 and 1509).

**NOT READY**
