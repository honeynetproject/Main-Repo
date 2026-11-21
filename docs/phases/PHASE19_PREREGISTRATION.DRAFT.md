# Phase 19 Pre-registration — DRAFT (not frozen, not approved)

**Status:** draft written 2026-11-21 (D-226). It is frozen only at gate G19-PR of `PHASE19_SPECIFICATION.md`, after Phase 13C is READY and after the pilot power analysis, with reviewer sign-off (OI-R7) and owner approval with a nonce of at least 128 bits. Until then every value is a placeholder or proposal. **Phase 19 execution is not authorized (D-212).**

## 1. Hypotheses

- **H1 (primary):** on held-out persona seeds against the real Cowrie, the frozen learned policy C-RL yields a higher intelligence yield per session than each of C-STATIC-A, C-STATIC-BEST, C-RANDOM and C-RULE. The tests are one-sided paired Wilcoxon with Holm correction at α = 0.05.
- **H2 (secondary, descriptive):** C-RL-ONLINE's yield during the test is at least C-RL's, and its learning curve is reported.
- **H3 (safety, must hold):** zero outbound connections, zero actions on contained or closed sessions, zero unpermitted actions applied, in every condition.

## 2. Frozen artifacts (filled in at G19-PR)

| Item | Value |
|---|---|
| Agent bundle (Phase 13C) | `cdp-adaptive-bundle-v1` path and SHA-256: _TBD_ |
| State, reward and action versions | `cdp-adaptive-state-v1` (or its gate-frozen successor), `cdp-adaptive-reward-v1` configuration SHA-256 _TBD_, `cdp-actions-v2` |
| Extension | `cdp-cowrie-ext-v3`, image digest _TBD_, module content hashes _TBD_ |
| Controller policy | `cdp-permitted-actions-v1` SHA-256 _TBD_ |
| Persona library | `cdp-personas-v2` SHA-256 _TBD_; family list and mix _TBD_ |
| Expert rule | `cdp-rule-v2` exactly as in `docs/RL_ADAPTIVE_AGENT.md` §7 (or as amended before freezing) |
| Static-best profile | Chosen on Phase 13C validation data: _TBD_ |
| Model | `RESCUED_checkpoint.pth` SHA-256 `d2087f59…`, or the rule fallback if the default image is used (declared) |

## 3. Population, seeds, repetitions

- Fresh sealed seed set from domain `cdp-19-test` with the owner's nonce, derived once after G19-PR and disjoint from every Phase 13C seed set.
- Repetitions per condition and family: at least 30. Final n from the pilot power analysis (method: simulated paired-Wilcoxon power on Phase 13C validation outcome distributions; target power 0.8 at the minimal practical effect defined below).
- Minimal practical effect (proposal): +1.0 yield unit per session median paired difference. Final value _TBD_ at G19-PR.

## 4. Outcomes

- **Primary:** intelligence yield per session = distinct `cdp-cmdtype-v1` command types + distinct new IoCs (normalized URLs and hosts, upload hashes) + distinct deception-engagement events (event type, target).
- **Secondary:** listed in `PHASE19_SPECIFICATION.md` §4.

## 5. Procedure

1. Block-randomized, interleaved order of conditions per seed block. Each block uses one condition, with mode and policy switched by the owner per `OWNER_TASKS.md`.
2. The same runner configuration (concurrency, pacing) in every condition.
3. Exclusions, defined in advance only: a session lost to an infrastructure failure (Cowrie restart, runner crash) is re-run with the same seed once, and the loss is reported. No outcome-based exclusions.
4. Stop rules: a safety violation (H3) stops the campaign; the evaluation is then NOT READY.

## 6. Analysis

- Primary: Holm-corrected one-sided paired Wilcoxon tests with bootstrap CIs of the median paired difference.
- Per-family breakdowns; a control-family check (non-reactive families must show no significant difference, otherwise a confound is flagged).
- Every secondary metric is reported descriptively with CIs.

## 7. Deviations

Any deviation after freezing gets a dated entry in `DECISIONS.md` and is disclosed in the report.
