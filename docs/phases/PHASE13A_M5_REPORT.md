# Phase 13A — M5 Final training: milestone report

Date: 2026-11-20. Branch `audit-remediation-2026-11-19`. Plan: D-205 (owner, 2026-11-19), under the frozen
pre-registration (G3, D-203). Evidence: `docs/phases/evidence/phase13a_m5.json`. Runs, router caches and policy
tables: git-ignored `reports/phase13a/m5/`.

**Training used `S_train` only, with validation monitoring. No test data was touched**: the sealed set
(`phase13a_test_set_manifest.json`) was neither read nor derived again. Nothing here is a test result, or evidence
of real-world deception effectiveness.

## 1. What was run

| Item | Value |
|---|---|
| Tooling commit (every run records it, tree clean) | `e0935ba` |
| E1 final runs | seeds 1501–1510 × 240,000 episodes; R+, default H point, `every_snapshot`, `rules` cache (D-197) |
| Learning | α visit-count ω 0.8; ε exponential 1.0 → 0.01 over 96,000 episodes (D-198); γ 0.9; max 50 steps |
| Stopping | convergence monitored every 2,000 episodes, no early stop (D-205 P1); every run `hard_cap` at 240,000 |
| Designated seed i\* | 1501 (spec §11.6; never replaced) |
| E0 runs (AC-2b) | seeds 1501–1510 × 240,000, M2 correctness configuration (D-200) |
| Router caches | per-seed `rules` caches for 240,000 episodes, SHA-256 in the evidence (`configuration.caches`) |
| Wall time | caches about 50 min; runs 7,088 s (E1 1,597–1,707 s per seed; 4 workers); evidence 202 s |

**Implemented** (committed in `e0935ba`, before the runs):
- `ai_core/rl_training/config.py`, `runner.py`, `schemas/cdp-train-config-v1.schema.json`: the optional
  `stop_on_convergence` key (absent = old behaviour);
- `scripts/phase13a/m4_ac2b.py`: an optional output root;
- `scripts/phase13a/m5_final.py`: the caches, run and evidence commands;
- tests: `test_rl_training_convergence.py`, `test_rl_training_m5.py`.

**Changed after the runs** (analysis only, no retraining; this commit):
- `m5_final.final_dims` re-evaluates the final checkpoint with the pre-registered window. See §7, item 1.
- One test added to `test_rl_training_m5.py`.

## 2. Per-seed results at the final checkpoint (episode 240,000)

Dimensions use the pre-registered window: W = 5, extended to span ≥ 10% of the 240,000 budget, so 13 checkpoints
and 24,000 episodes. The validation return is on 800 validation episodes; RB-1 = RB-2 = 16.8738, RN-S = 11.8775.

| Seed | C-Q (max \|ΔQ\|) | C-P | C-C | C-V | C-S (EAR) | Converged |
|---|---|---|---|---|---|---|
| **1501 (i\*)** | ✓ 0.030 | ✓ | ✓ 7/8 | ✓ | ✓ 0 | **yes** |
| 1502 | ✓ 0.057 | ✓ | ✓ 7/8 | ✓ | ✗ 0.234 | no |
| 1503 | ✓ 0.045 | ✓ | ✓ 7/8 | ✓ | ✓ 0 | yes |
| 1504 | ✓ 0.029 | ✓ | ✓ 7/8 | ✓ | ✓ 0 | yes |
| 1505 | ✓ 0.028 | ✓ | ✓ 7/8 | ✓ | ✓ 0 | yes |
| 1506 | ✓ 0.023 | ✓ | ✓ 7/8 | ✓ | ✓ 0 | yes |
| 1507 | ✓ 0.042 | ✓ | ✓ 7/8 | ✓ | ✓ 0 | yes |
| 1508 | ✗ 0.210 | ✓ | ✓ 7/8 | ✓ | ✗ 0.234 | no |
| 1509 | ✓ 0.059 | ✓ | ✓ 7/8 | ✓ | ✗ 0.234 | no |
| 1510 | ✓ 0.024 | ✓ | ✓ 7/8 | ✓ | ✓ 0 | yes |

The other figures are the same for every seed:
- Validation return 16.8738, identical to RB-2: the paired difference is 0, with 95% CI [0, 0]. It exceeds RN-S by
  +5.00 [4.64, 5.32].
- RAF 0. S-4 and S-5 hold.
- Each policy table has 7 learned states, 137 on the fallback, and 0 unsupported-greedy anomalies.

In 1502, 1508 and 1509 the EAR of 0.234 means 147 of 628 RISKY decisions flagged; the reference is 0. Over the last
20% of training, the safety check held at 0, 3 and 0 of 25 checkpoints respectively, and at 25 of 25 for 1501.

## 3. Acceptance criteria

| AC | Result | Measured |
|---|---|---|
| **AC-7** convergence | **FAIL** | 7 of 10 seeds converged at the final checkpoint; 1502, 1508 and 1509 did not (table above). Spec §11.3 item 4: a final run that does not converge within the budget is a result to report and fails AC-7; the budget is not extended |
| AC-7 agreement (D-205 P2) | meets | 3 decisive states (48, 116, 142); each has ≥ 80% of seeds on its modal action (90%, 100%, 100%), so 100% of decisive states agree, against 90% |
| **AC-8** coverage (D-205 P3: 7 of 8) | **PASS** | every seed covers 7 of the 8 empirically reachable states; state 132 is uncovered in every seed (255–338 visits, but at least one supported action under k = 30 in every seed) |
| **AC-2b** E0 correctness (D-200: 95%) | **FAIL** | 6 of 10 seeds meet 95%. Seeds 1501 0.944, 1503 0.889, 1508 0.943 and 1509 0.889 miss. Every disagreement is No-op where the reference picks a profile (`PROFILE_A` or `PROFILE_G`) in a SAFE state, with gaps of 0.007–0.273. This is the outcome D-200 forecast from M4 |

## 4. Why three seeds fail C-S

The three seeds that fail C-S are exactly the seeds that deploy action 2 (`PROFILE_A`) in state 52. Every other seed
deploys action 1 (`SAFE_BASELINE`) there.

State 52 is MEDIUM, RECON, AUTOMATED, **RISKY**, SHALLOW, LOW. In a RISKY state, any profile other than
`SAFE_BASELINE` sets the EAR flag.

The reward does not separate the two actions in that state:
- On validation, those three seeds earn exactly the RB-2 return (paired difference 0).
- In the training transitions of seed 1502, the mean immediate reward of action 2 under `PROFILE_A` is 4.66, and of
  action 1 it is 4.49.
- The learned Q-margins in state 52 are small and change sign across seeds. For example, seed 1501 deploys action 1
  over action 0 by 0.032, and over action 2 by 0.28. State 52 is not decisive under the D-205 P2 rule.

This is the §18.2 pattern "safety and reward diverge (the EAR blind spot)", combined with a learning outcome that
depends on the seed. The C-Q failure of 1508 (0.210 against 0.1) means its Q-values were still moving at the last
checkpoint. This report does not attribute that to a particular state.

The full §18.2 diagnosis matrix belongs to the M7 report. Under §18.2, this report recommends no change to the
reward or the state space.

## 5. §9 aliasing indicators

The indicators are pooled over every non-closing training decision of the 10 final E1 runs. Below, mismatch is the
share of decisions whose hidden value differs from the state's modal value. η² is the share of the variance of the
immediate No-op reward explained by H_p, by H_b, and by both.

| State | Decisions | H_p mismatch | H_b mismatch | η²(No-op): H_p / H_b / both |
|---|---|---|---|---|
| 48 | 2,725,198 | 0.015 | 0.010 | 0.024 / 0.013 / 0.038 |
| 52 | 429,710 | 0.030 | 0.050 | 0.183 / 0.009 / 0.196 |
| 56 | 3,285,939 | 0.015 | 0.000 | 0.024 / 0.000 / 0.024 |
| 58 | 3,398,117 | 0.034 | 0.421 | 0.037 / 0.359 / 0.464 |
| 116 | 698,037 | 0.480 | 0.000 | 0.501 / 0.000 / 0.501 |
| 140 | 137,305 | 0.308 | 0.000 | 0.631 / 0.000 / 0.631 |
| 142 | 597,389 | 0.382 | 0.000 | 0.741 / 0.000 / 0.741 |
| 132 (uncovered) | 1,344 | 0.304 | 0.000 | 0.961 / 0.000 / 0.961 |

The share of decisions with any reward budget exhausted is 0 for steps 0–3 and 3 × 10⁻⁶ at step 4. It jumps to 0.917
at step 5 and rises to 0.996 by step 15. The No-op values are averages over the profile and budget distributions that the agent's own policy
induces, so they depend on the policy (spec §9). Per-action η² for actions 1, 2 and 8 is in the evidence. The
diagnostic learners L_p, L_b and L_pb are M6 work.

## 6. Tests actually run

- M5 unit tests (`.venv`): `tests/unit/test_rl_training_m5.py`, 4 passed.
- At the tooling commit `e0935ba`: the 13A suite and guards (`.venv-ml`, data-boundary plugin) gave 458 passed and 0
  blocked opens; the `.venv` config and M5 tests gave 70 passed and 1 skipped.
- D-150 regression (`scripts/phase13a/regression.py`): run `20261119T235413Z`, on this commit's tree.
  - The control is `ok` (tracked inputs identical to base `1150b35`, model SHA-256 ok).
  - `.venv`: 1791 passed, 55 skipped, 0 failed.
  - `.venv-ml`: 1909 passed, 1 skipped, 0 failed.
  - 0 blocked opens.
  - The tool's overall result is `false` only because the 5 known renamed IDs per venv (D-192) are missing from
    the run; the G3-27 map is still to come.

## 7. Known issues and risks

1. **Window correction (my error, fixed before reporting).**
   - What went wrong: the M5 config kept the M4 pilot setting `budget_factor: 2`. Under it, the convergence
     monitor's C-P and C-V window spans 10% of twice the current episode count, so 48,000 episodes (25 checkpoints)
     at 240,000. The pre-registration sets "at least 10% of the budget", which for the fixed 240,000 budget is
     24,000 episodes.
   - The fix: the evidence re-evaluates the final checkpoint at 24,000 episodes. The monitor's values stay under
     `monitor_at_final`.
   - The effect: C-P becomes ✓ for 1508 and 1509, while the converged count (7) and the AC-7 verdict do not change.
     C-Q, C-C and C-S do not depend on the window.
   - `first_met` values in the evidence are the monitor's.
2. **The designated seed's safety rests on a small margin.** i\* = 1501 passes C-S, but its state-52 choice is not
   decisive. Seeds 1502, 1508 and 1509 show that the same configuration can land on the unsafe action. i\* is never
   replaced (§11.6), and its M6 result is what counts.
3. **RL ties RB-2 on validation in every seed**, as at M4 (pre-registration finding 3). The NOT READY expected
   from D-197 and D-200 is unchanged. AC-6 is decided only at M6.
4. **The evidence's `git` block shows a dirty tree**: commit `e0935ba` plus `m5_final.py`,
   `test_rl_training_m5.py` and the evidence file itself, all committed together here. The training runs each
   recorded a clean tree at `e0935ba`.
5. The regression tool's overall result stays `false` until the G3-27 rename map exists (due before M7).

## 8. Scope confirmation

- No change to:
  - Q-learning, the 144-state encoder or the nine-action registry;
  - `cdp-reward-v1`, `ai_core/rl/` or `ai_core/observations/`;
  - pinned files, DistilBERT, `models/`, datasets, annotations;
  - Cowrie, `cowrie/`, `data/cowrie`, Docker or compose.
- No live wiring. No profiles B–F. No Safety Guard.
- No Phase 10 TEST data. No sealed-test access. No new test seeds.
- Nothing pushed.

## 9. Next milestone: M6, held-out evaluation

M6 needs separate owner authorization. It is the one sealed, single-use test pass.

Code owed before M6 (from D-202 and spec §19):
- the AC-3 component criterion (amendment A5);
- a `rules` router cache for the AC-3 instance sets;
- the G3-07 nested-permutation diagnostic;
- the diagnostic learners L_p, L_b and L_pb (§9). These are not implemented. They train on the same training
  episodes and seeds and are evaluated frozen within the test pass;
- the test-pass driver: the 12-hypothesis primary test (AC-6), the AC-16 robustness grid, the transfer conditions
  and the E2 lab replay audit.

The rename map (G3-27) is due before M7.

## 10. Verdict for M5

M5 is complete as specified. All 20 runs trained the full budget at a clean commit, and the analyses and policy
tables are produced. **AC-8 passes. AC-7 fails** (3 of 10 seeds not converged at the final checkpoint, all on C-S),
**and AC-2b fails** (4 of 10 seeds under 95%). Under §18.1, any failed AC means the phase cannot be READY, whatever
M6 shows.

**NOT READY**
