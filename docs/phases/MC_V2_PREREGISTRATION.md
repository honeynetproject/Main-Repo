# Monte-Carlo agent v2: pre-registration v1 (Stage 0)

**Status: PINNED at Stage 0 on 2026-11-26.** Written by the implementing session under D-212 after the owner's
"Authorize Stage 0" (chat, 2026-11-26), given in reply to the implementation-readiness report of the same day. Nothing
has been implemented, trained, migrated, rebuilt or run live. This document authorises nothing beyond Stage 0; each later
stage needs its own go-ahead (Revision 3 §11, D-336).

**Baseline and precedence.** Revision 3 of the adoption plan is the implementation baseline, kept byte-identical as
`docs/phases/MC_V2_PLAN_REVISION3.md` (SHA-256 `21a8c1ce829dd5fe672bcd49f588eee078e392e484bb51d181425e834b38f503`).
It is not rewritten and there is no Revision 4. This pre-registration fixes the values Revision 3 left to Stage 0 and
records seven errata found by the readiness check; **where this document and Revision 3 differ, this document governs**,
and nowhere else. Everything not mentioned here (Revision 3 §2, §4.1 to §4.3, §4.5, §5 to §9, §11, §12) stands as written.

**Marks.** *Proposed value, taken as set* means Revision 3 proposed it, the readiness report repeated it, and the owner's
Stage 0 authorisation follows that report. The owner can supersede any such value with a dated entry **before the first
A/A or pilot session**; after any A/A, pilot or confirmation data exist it cannot change (Revision 3 §4.2.1).

No Phase 10 TEST data is read by anything in this document or its tooling (D-150).

---

## 1. Frozen elements (D-331)

Reward `cdp-adaptive-reward-v2` (configuration SHA-256 `985bd78ca8dab484e6aa59bb3d6b90694e120b994a4c092f3f97128d178b15cc`,
novelty 0.8), observation `cdp-adaptive-state-v1` (540 states), actions `cdp-actions-v2` (nine, no containment),
permitted-action policy `deploy/policy/permitted_actions.json` (SHA-256 prefix `dfa410c52593`; switch limit 2 commands and
5 s; delay budget 90 s), controller, Cowrie extension, Safety Guard, firewall executor and egress rule. v1 code, tables,
bundles (`c18a75bf…`, `46792148…`) and all 13A/13B/13C evidence are not modified.

## 2. Statistical design (D-332)

| Item | Value | Mark |
|---|---|---|
| Estimand, hypotheses, decision rules | Revision 3 §4.1 and §4.3 | Revision 3 |
| delta_sim (non-inferiority vs `cdp-rule-v2`, simulator gate, each of S3a and S3b) | **0.05** | proposed value, taken as set |
| delta_live (non-inferiority vs `cdp-rule-v2`, live) | **0.3**, justified in Revision 3 §4.2.1 | proposed value, taken as set |
| alpha (one-sided, every gated test) | 0.05; the live claim is an intersection of three one-sided tests, no adjustment | Revision 3 |
| Power | 0.80 for the live ACCEPT event (all three tests passing); see §3 | proposed value, taken as set |
| Interval | paired bootstrap, 10,000 resamples of persona instances, seeded, as `scripts/phase13c/analysis.py` | Revision 3 |
| Test boundary | PASS if the one-sided 95 % lower bound is **greater than** −delta (strict, live and simulator alike) | erratum E8, below |
| A/A size, pilot size | 100 and 200 persona instances | proposed value, taken as set |
| Minimum n, pair-loss allowance q | 120 and 0.10 | proposed value, taken as set |
| Feasibility cap | 1,200 paired sessions per arm; above it the live claim is not attempted and no looser margin is used | Revision 3 §4.2.1 |
| Drift rule | A/A mean difference above 0.1 in absolute value, or its interval excluding 0: arms interleaved by block in the confirmation; otherwise sequential | Revision 3 §4.5 |
| Training seeds K, selection rule | K = 10 (seeds 0 to 9); rule of Revision 3 §8.2 | Revision 3 |
| Step size | alpha = 1 / (1 + N(s,a))^0.9; epsilon schedule and seeded tie-breaking as v1; warm-start visit cap 20 | Revision 3 §5, §8.3 |

## 3. Errata that govern (the seven corrections of the readiness report, plus two clarifications)

**E1. Sample-size procedure.** For each live comparison c compute the normal-approximation size
n_c = ((z_a + z_b) · sigma_c / Delta_c)², z_a = 1.645, z_b = 0.842 (power 0.80). Then

    n_target = ceil20( max( 120, ceil( max_c n_c ) ) )
    n_run    = ceil20( n_target / (1 − q) ),   q = 0.10

`ceil20` rounds up to a multiple of 20 (the exact persona mix per block), so the run size is always a multiple of 20 and
the loss allowance is 1/(1 − q) = 1.111, not 1.10. A pair is dropped only for a technical failure fixed in advance
(session misaligned with its record, infrastructure or ingestion failure, a Safety Guard trigger), decided without
looking at returns; the analysis uses all complete pairs and reports how many were lost. The pinned script
(an addendum, §7) is the only way n is computed. Sessions and wall-clock for the whole live campaign are reported with
n (four arms, about 25 s per session): at the cap the arms alone take about 33 h, plus A/A (2 × 100) and pilot (2 × 200)
about 4 h. Reference values for non-inferiority against the expert, delta 0.3, true difference 0, power 0.80:

| Paired SD | n_target | n_run |
|---|---|---|
| 0.5 | 120 | 140 |
| 1.0 | 120 | 140 |
| 2.0 | 280 | 320 |
| 3.2 | 720 | 800 |

The cap binds only if sigma_UB exceeds about 3.97 (power 0.80, after the loss allowance).

**E2. Power for all three live comparisons.** n is the maximum over the three comparisons, so power covers each of them:

| Comparison | Planning effect | Planning paired SD | Source |
|---|---|---|---|
| Candidate minus Expert, non-inferiority | delta_live 0.3 against true difference 0 | pilot sigma_d, 90 % upper bound | the pilot (Revision 3 §4.4, §4.5) |
| Candidate minus Random, superiority | +0.84 | 2.52 | T2 final evaluation (`phase13c_t2.json`, n = 120, old one-step table), SD implied by the 95 % interval |
| Candidate minus Static-A, superiority | +1.07 | 1.57 | same |

The Random and Static-A planning effects are the old agent's observed effects, which are below the expert's (about
+1.94 and +2.17), so they are conservative. The required n for them is 56 and 14 at power 0.80 and they are 98 % and
about 100 % powered at the floor of 120. The pilot is not required to add Random or Static-A arms; if it does not, these
two planning pairs stand. The pinned script also prints the simulated power of the conjunction at n_target; if it is
below 0.80 at the pinned planning values, n is raised until it is not. If the old-agent effects were halved, the
conjunction at the n_target of the non-inferiority test would drop to about 0.56 to 0.74 (computed for paired SD 1 and 2),
which is why the planning values are pinned here.

**E3. Attribution of selected, executed and failed actions in a Monte-Carlo update.** (D-334)

1. A trajectory step is (s_t, a_exec_t, r_t, status_t, a_sel_t, explored_t, forced_t). The stored reward r_t is
   authoritative and never recomputed.
2. The Q cell credited is (s_t, a_exec_t). a_exec equals a_sel only when the controller result is `applied`; a selected
   No-op is executed No-op with status `noop`.
3. A `rejected`, `failed` or `expired` request is executed No-op with the failure penalty inside r_t (as in v1 and
   `RL_ADAPTIVE_AGENT.md`). The penalty therefore also enters the returns of earlier steps and the credited No-op cell.
   a_sel, the status and counters of failed attempts are stored for diagnostics only. No importance correction is
   applied (live rate in the 13C data: 13 of 11,686 transitions, 10 expired and 3 rejected).
4. A controller result that arrives after its window closed does not rewrite the closed step. The session's confirmed
   profile still moves, and a `late_applied` counter is kept (1 of 11,686 live).
5. Update: for t = 0 … T in forward time order, G_t = sum of r_k for k ≥ t (undiscounted); alpha is computed from the
   current N(s_t, a_exec_t); Q ← Q + alpha (G_t − Q); then N is incremented. Every visit counts. The agent's update counter
   (epsilon schedule) counts one per (s, a) update, as in v1.
6. Exploratory (epsilon) steps and steps with permitted set {No-op} are credited like any other step.
7. Shadow and act-frozen sessions create no trajectory and never write to the table.
8. Eligibility, discard reasons and the episode ledger follow Revision 3 §6 (E1 to E7 there, discard whole, never partial).

**E4. Seed allocation** (D-333): §5 below replaces Revision 3 §8.2 and §10 positions where they differ, and is checked by
`scripts/adaptive_v2/seed_allocation.py` (evidence `docs/phases/evidence/mc_v2_seed_allocation.json`, no overlaps found).

**E5. Implementation constraints from the existing code** (D-335).
(a) The T0 evidence tests pin the SHA-256 of `ai_core/adaptive/{agent,tracker,features,state,decision_points,reward}.py`,
`scripts/phase13c/{sim,train,personas,analysis}.py` and others. Those files are **not edited**; v2 lives in new modules
and the simulator runner rebinds `TransitionTracker` from a new module without editing `sim.py`. v2 has its own
configuration class (no `gamma`), so v1 tables, bundles and the `warmstart.py` configuration pin are unaffected.
(b) `adaptive_transitions` has NOT NULL `target`, `old_q`, `new_q`, `alpha`, `visits`, `updates` filled at window close;
a Monte-Carlo update happens at the terminal event, so those rows are written at episode apply (or step data goes in an
additional table). Existing columns are not altered.
(c) The persistence additions of Revision 3 §7 are an additive schema version 4 only. Because A/A, the pilot and the
live confirmation use frozen tables (no learning), the persistence work is needed before the live act-learn arms
(Revision 3 stage 6), not before the simulator ladder or those frozen stages.

**E6. Base.** Work is on branch `mc-agent-v2`, created from `cdc6746` (`rl-adaptive-reconstruction`).

**E7. Notation.** In sigma_UB = s · sqrt((m − 1) / chi2_{0.10, m−1}) the chi-square value is the lower 10th percentile of
the chi-square distribution with m − 1 degrees of freedom (1.07 for m = 200, 1.10 for m = 100).

**E8. Test boundary.** Revision 3 §4.3 wrote "LB > −delta" for the live test and "≥ −delta_sim" for the simulator gate.
Both are strict ("greater than"), with no tolerance.

## 4. What stays open until its stage (not needed for Stage 0)

| Item | Rule until decided |
|---|---|
| Safety Guard mode (`detect` or `enforce`) and who signs the pre-flight log | decided by the owner per live stage, in the pre-flight log (Revision 3 §9); `GUARD_MODE=detect` was the observed value on 2026-11-26 |
| Arm order in the confirmation | sequential unless the A/A drift rule says interleaved |
| Depth of crash recovery before the first live act-learn run | full design of Revision 3 §7 (journal, R1 to R9, C0 to C12) is the default; a reduced scope needs a dated owner decision before stage 6 |
| Superiority over the expert live | reported only (Revision 3 §4.4) |

## 5. Seed allocation (positions per split; D-333)

Positions are per split. Persona seeds are a SHA-256 of a split-specific domain, so `val`, `heldout` and `train` never
share a seed, even at equal positions. Used ranges are the 13 listed in the evidence file.

| Use | Split | Positions |
|---|---|---|
| Simulator training, seed k = 0 … 9 | train | 400000 + 30000·k, 30,000 each (400000 to 699999) |
| Simulator candidate selection S2 | val | 100000 to 100999 |
| Simulator confirmation, in-range S3a | val | 110000 to 111399 |
| Simulator confirmation, out-of-range S3b (sealed) | heldout | **120000 to 121399**, one-shot marker, never read before the run |
| Live frozen probes | heldout | 4000 to 4039 |
| Live A/A (burned after use) | heldout | 5000 to 5099 |
| Live pilot (burned after use) | heldout | 5200 to 5399 |
| Live confirmation (sealed) | heldout | 6000 to 7999 reserved; n_run from §3 E1 (at most 1,200 plus allowance, within the reserve) |
| Live training | train | 300000 to 399999 reserved |

Changes against Revision 3: S3b moved from 110000 (identical position numbers to S3a in another split; no seed
collision, but ambiguous for the marker and the pre-registration); simulator training moved from `seed × 30000`
(seeds 0 to 4 re-used the v1 T1 and audit MC training positions, seed 6 overlapped live T2 training 200000 to 201499).
Rules of Revision 3 §10 stand: no tuning, selection, margin or sample-size choice on a sealed set; sealed sets analysed
once by a script whose hash is recorded; the existing `train.py heldout` command and marker are not reused.

## 6. Stage gates and what each pins before it runs

| Stage | Pinned in an addendum before the first run of that stage |
|---|---|
| 1 (implementation) | nothing run; tests and scans as Revision 3 §11 |
| 2 (simulator ladder) | the simulator runner and analysis script hashes; the configuration SHA-256 of agent v2; the new one-shot marker path; then, before S3 is read, the candidate table SHA-256 |
| 3 (bundle) | bundle manifest and validation output |
| 4 to 7 (live) | pre-flight log (Revision 3 §9); for 5c the n computation (§3 E1) and its script hash before any confirmation seed is touched |

An addendum is a new file with its own SHA-256 in `docs/phases/evidence/mc_v2_prereg_pin.json`; the pinned documents
themselves are never edited.

## 7. Governance record

Decisions D-330 to D-336 (range D-330 to D-349 opened with the Stage 0 authorisation) record this pre-registration in
`docs/DECISIONS.md`. Pin file: `docs/phases/evidence/mc_v2_prereg_pin.json` (SHA-256 of this document, of the Revision 3
copy and of the seed-allocation evidence).
