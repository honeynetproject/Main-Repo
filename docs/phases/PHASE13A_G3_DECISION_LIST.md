# Phase 13A: decisions required from the owner before gate G3

**Status: a list for the owner's decision.** On 2026-11-18 the owner decided the sequencing (§0) and four AC-3
registry items together with G2: G3-01, G3-02, G3-05 and G3-06, recorded as D-155 to D-159. On 2026-11-19 the owner chose
direction A for G3-23 (D-193) and the strict EAR margin 0 for G3-24 (D-194), authorized study stage 3b (D-195), and chose
convergence option (b) for G3-18 (D-196), froze the training configuration and a 240,000-episode budget (D-197), kept the studied ε decay of 96,000 episodes (D-198), set every remaining safety limit to 0 (D-199), froze AC-2b at 95% with a 240,000-episode E0 budget (D-200), and will move the two untracked Phase 10 files out before M5 (D-201). The owner then accepted every
remaining recommendation (D-202), so **every item is decided**. **G3 was approved on 2026-11-19 (D-203)**; the approval
record is `docs/phases/evidence/phase13a_g3_approval_record.json`. The sealed test set was derived once
(D-204, manifest `docs/phases/evidence/phase13a_test_set_manifest.json`). M4 finished on 2026-11-19. Its results and proposals are in `docs/phases/PHASE13A_PREREGISTRATION.md` and
`docs/phases/evidence/phase13a_m4.json` (SHA-256 `cc2b7757…`, regenerated with stage 3b; it was `d0ecaadd…` before
D-195), the items marked M4 below cite them, and §6 adds three items raised by
M4 findings (G3-23 to G3-25). §7 adds three items raised by the owner's 2026-11-19 audit remediation (G3-26 to
G3-28). **G3-23 is decided (A),** so the remaining items freeze the configuration as it stands.
G3 is the owner's approval of the
pre-registration (spec §19). It freezes thresholds, the training configuration and the sealed test-set derivation
before any test access. The implementing session cannot approve G3.

This list contains no nonce, no test seed and no test script. The test-seed derivation needs the owner's nonce N_1
(≥ 128 bits) in the G3 approval message (spec §12.6), and nothing may be derived before then.

Every item below gives the options, their technical implications, a recommendation, and when the decision is
needed. Where the M3 evidence bears on an item, the item cites it. The evidence file is
`docs/phases/evidence/phase13a_m3.json` (SHA-256 `98e56f1b…`, regenerated in the final G2 verification); its AC-3 sections are `ac3.tuples` and
`ac3.diagnostics`. Values marked † are the spec's proposals, not decisions. Items marked "M4" are derived by a
stated procedure at M4 and only frozen at G3, and no value is proposed for them here.

## 0. Sequencing note (G2 ↔ G3)

The AC-3 registry (main tuples, identity controls, calibration controls, context, instance source) is part of the
catalogue description, so it is inside the catalogue hash (`e887f5c5…` before these decisions, `cbac87db…` after). V8 requires the hash used in final runs to
equal the reviewed and approved hash. Two decisions below would change that registry: G3-05 (the descriptor
reading) and G3-06 (calibration composition).

**DECIDED: option (a)** (D-155, owner, 2026-11-18, "Decide with G2").

| Option | Implication |
|---|---|
| **(a) Decide G3-01, -02, -05 and -06 together with G2** *(chosen)* | The approved catalogue hash is final. The registry changes are made before approval, and the reviewer sees the final registry |
| (b) Approve G2 now and accept a recorded delta re-review at G3 | Two approvals of the catalogue, with a recorded hash change in between |
| (c) Move the AC-3 registry out of the catalogue hash into the pre-registration document | Decouples the two gates, but departs from spec §17.1 ("the catalogue lists before sampling the contexts…"). This needs a spec amendment |

## 1. AC-3 decisions

### G3-01 Instance source for the held-out families F3 and F10

**DECIDED: A, dedicated domain** (D-156, owner, 2026-11-18). Spec §17.1 amended (A3). The disjointness test is
`test_heldout_ac3_domain_is_disjoint_from_the_other_domains`.

**Background.** Spec §17.1 says the AC-3 instances are drawn from the validation generator `S_val`. F3 and F10 are
held out of validation (proposed at M2, D-141/D-149), but both have declared reaction rules, so AC-3 must test
them.

| Option | Implications |
|---|---|
| **A. Dedicated domain `cdp-13a-ac3-heldout-v1`** (current) | Seeds come from the same domain-separated hash construction as the other splits. The domain is disjoint from training, validation, `S_plan` and test by construction. F3 and F10 instances never enter model selection. Needs a one-line amendment to §17.1 |
| B. Draw from `S_plan` | `S_plan` is reserved for baseline-only planning runs, so reusing it couples AC-3 to power planning. No new domain is needed |
| C. Drop the F3 and F10 tuples | Contradicts §17.1, which requires every family with a reaction rule to have a passing tuple |
| D. Use test instances | Prohibited. The test set is sealed and single-use |

**Recommendation: A.** Amend §17.1 to read "`S_val` for validation families; the dedicated AC-3 domain for held-out
families", and add a test that the domain's seeds differ from every other domain's. **Needed by:** G3, or with G2
under §0(a).

### G3-02 AC-3 context definition

**DECIDED: A, the current definition with the draw-until-n rule** (D-157, owner, 2026-11-18). Spec §17.1 amended
(A3); definitions in `response_model.AC3_CONTEXTS`.

**Current.** The context c is the decision just before the first step with index ≥ 1 that contains the persona's
fetch command (droppers) or a template command (humans). No-op is played until c. Instances are drawn in index
order until n pairs are reached, with at most 2n drawn. At M3, 58 of 458 drawn F4/F7 instances never reached the
context, while every dropper instance did.

| Option | Implications |
|---|---|
| **A. Current** | Deterministic and enumerable. It is the earliest point at which the mechanical layer predicts different classes for a1 and a2. The skips are counted and reported |
| B. Every fetch or template occurrence as its own context | More tuples, so more Holm burden. Later occurrences depend on earlier reactions, which complicates the pairing |
| C. A fixed step index | Simple, but many instances have no fetch or template at that step, so they would test nothing |

**Recommendation: A**, with the draw-until-n rule and skip reporting fixed as part of the pre-registration.
**Needed by:** G3 (§0).

### G3-03 Pooling threshold and sequence

**DECIDED: as recommended** (D-202, owner, 2026-11-19).

**Current.** A category whose combined count over both arms is below 10 (an expected count below 5 per arm) is
coarsened in steps:
1. first it loses its state component;
2. then it loses its commands-added bin;
3. anything still rare is merged into one category.

The reaction branch is never pooled away. Pooling is applied to the paired sample once, before the permutation test
and the bootstrap.

| Option | Implications |
|---|---|
| **A. Current** | Keeps the components most likely to carry an action effect. Reduces the upward bias of TV̂ in sparse tables. The permutation test stays exact under any fixed categorisation |
| B. Merge every rare category into a single "other" | Simpler. It can erase a branch or bin difference when categories are sparse; this happened in an M3 trial before the current rule |
| C. No pooling; rely on bias correction | The permutation test is still valid. But TV̂ and its null mean grow with sparsity, so TV_bc becomes noisier, and the spec requires a pooling rule |
| D. A threshold other than 5 per arm | Changes power and bias slightly; 5 is the conventional choice |

**Recommendation: A**, threshold 5 per arm (combined below 10), in the stated order, applied identically to main
tuples, identity controls, calibration controls and diagnostics. **Needed by:** G3.

### G3-04 Composite descriptor: component reporting and whether it enters the criterion

**DECIDED: as recommended** (D-202, owner, 2026-11-19). Spec amendment A5.

**Evidence.** All figures are TV_bc at n = 400 from the regenerated evidence (`ac3.diagnostics`).
- The branch component differs in every tuple (0.96).
- The state component is about 0, except F10-R+, F4-R+ and F7-R+.
- Under the literal M3 reading, three tuples differed **only** in the branch: F9-R−, F7-R− and F4-R−, with
  state+commands TV_bc 0.000, 0.000 and 0.069.
- **Under the decided descriptor (D-158), X without its branch component differs in every tuple:**
  - TV_bc ≥ 0.242 (p = 0.0005 at 2,000 permutations);
  - F9-R− 0.764, F7-R− 0.257 and F4-R− 0.242, because their aborts now show as `session_closed`;
  - the other tuples 0.494–0.923.

The branch ID is the simulator's record of which rule fired. It shows that the persona reacted, not that the next
snapshot looks different.

| Option | Implications |
|---|---|
| A. Composite X as the criterion (spec), with components reported as diagnostics | No spec change. A branch-only difference would count as a pass (none occurs under D-158 at M3) |
| B. Criterion on X without the branch (next state or `session_closed`, commands added) | Tests observable next-snapshot change only. Departs from §17.1's descriptor. All 12 tuples meet it at M3 |
| **C. Both: each family needs a composite-X pass and a pass of X without the branch (the same tuple or another)** | Keeps the spec's descriptor and adds an observability safeguard. All six families, indeed all 12 tuples, meet it at M3. Small Holm cost if the second test joins the same family |
| D. Report components only, with no criterion change | The cheapest option. A future catalogue change could reintroduce branch-only passes unnoticed |

**Recommendation: C**, with per-component TV and TV_bc always reported. It currently costs nothing, and it guards
against branch-only passes after any later catalogue change. **Needed by:** G3. This changes the AC-3 criterion, so
it is a spec amendment.

### G3-05 Abort and closing-snapshot reporting

**DECIDED: B, a closing next snapshot is shown as `session_closed`** (D-158, owner, 2026-11-18). Spec §17.1 amended
(A3); the literal reading is reported as the diagnostic `x_literal`.

**Background.** The observation ignores session status, and a closing snapshot still gets its own decision, so
under the current literal reading X shows a persona abort only through the branch ID or the commands-added bin.

**Evidence** (`ac3.diagnostics`):
- In R−, 83–86% of the a1 arms of dropper tuples, and 32–33% of the F4/F7 a1 arms, end in a closing next snapshot.
- Under the alternative reading `X_closing`, a closing next snapshot appears as `session_closed`, and every tuple
  has TV_bc ≥ 0.847 (p = 0.0005 at 2,000 permutations).

| Option | Implications |
|---|---|
| A. Literal (current): next state ID unless the episode ends at that transition | Matches §17.1 word for word. Aborts are invisible as such, and the R− dropper and F7-R− calibration contexts are degenerate (G3-06) |
| **B. `X_closing`: a closing next snapshot is shown as terminal `session_closed`** | Treats session close the way §17.1 treats terminal reasons. Aborts become visible, and both excluded calibration contexts become informative (104 and 171 of 400 pairs differ). There are a few more categories, and pooling handles them |
| C. Keep the state and add a closing flag as a fourth component | Nothing is lost. Effectively the same as B here, because the state component carries almost no difference |

**Recommendation: B** (report A alongside it for continuity). **Needed by:** G3, or with G2 under §0(a), because it
changes the AC-3 registry text.

### G3-06 Calibration-control composition

**DECIDED: B, cycle through F2/R−, F9/R−, F4/R−, F4/R+, F7/R− and F7/R+** (D-159, owner, 2026-11-18), with the
informative-control check kept.

**Current** (changed at M3 after degenerate controls were found). Twenty controls cycle through F4/R−, F4/R+ and
F7/R+, which are the only contexts where X can vary between independent arms. A control whose arms never differ
fails the check. At M3 there was 1 rejection against a limit of 3, and all 20 controls were informative.

| Option | Implications |
|---|---|
| A. Current (under the literal X) | Calibration is checked only on template-rule contexts. Abort mechanics and droppers are not covered |
| **B. If G3-05 = B: cycle through F2/R−, F9/R−, F4/R−, F4/R+, F7/R− and F7/R+** (F3 and F10 stay out, because they are held out of `S_val`) | Covers both rule types and both regimes. Every context is informative under `X_closing` (shown for F2/R− and F7/R−). Changes the catalogue hash (§0) |
| C. Artificial nulls (label shuffling only) | Does not exercise the simulator pipeline, so it checks nothing about it |

**Recommendation: B if G3-05 = B; otherwise A.** Keep the informative-control check in both cases.
**Needed by:** together with G3-05.

### G3-07 Bootstrap confidence-interval methodology

**DECIDED: as recommended** (D-202, owner, 2026-11-19). The nested-permutation sensitivity check was not run at M4; it runs at M6 as a reported diagnostic only.

**Current.** A 95% paired percentile bootstrap over instances (2,000† resamples) of TV̂* minus the full-sample
permutation-null mean. In the M3 evidence (before and after D-158) all 12 main-tuple CIs are single points: a deterministic rule separates the arms in
every pair, so TV̂* = 1 in every resample.

| Option | Implications |
|---|---|
| **A. Current**, with the degenerate flag reported | Cheap and standard plug-in. The null mean is held fixed across resamples. For deterministic tuples the CI says nothing, but the TV_bc and p criteria still apply |
| B. Re-estimate the null mean in each resample (nested permutations) | More faithful bias correction. Costs about resamples × permutations: at 2,000 × 200, about 400k TV evaluations per tuple, roughly 1–2 minutes per tuple here |
| C. BCa interval | Undefined when every resample is equal, which is the M3 case |
| D. Invert the permutation test to get a lower confidence bound for TV | Principled, but complex and new code |

**Recommendation: A**, plus a pre-registered sensitivity check at M4: run B at reduced scale on the non-degenerate
contexts (R+ human tuples and calibration contexts) and report the difference. Then state in the pre-registration
that the "CI lower bound > 0" criterion is degenerate for deterministic tuples and is passed by construction there.
**Needed by:** G3.

### G3-08 AC-3 numerical values and classification mode

**DECIDED: as recommended** (D-202, owner, 2026-11-19). Before M6, the router-cache builder must also enumerate the AC-3 instance sets for the `rules` mode.

- **Values (†).** TV threshold 0.1, TV_plan 0.2, n_min 400, 10,000 permutations, 2,000 bootstrap resamples,
  K_nc 20, α 0.05, α_nc 0.05. n per tuple comes from the M4 power simulation at TV_plan. Diagnostics use 2,000
  permutations (reporting only). **Recommendation:** keep the spec's proposals, with n from M4. Note that p_Holm
  has a floor of 12/10,001 ≈ 0.0012 at 10,000 permutations, which is well below 0.05.
- **Classification mode for the final AC-3 run.** M3 used scripted classification.
  - Recommendation: the primary mode (rules cache, RT-13).
  - Implication: the cache-input spec must then also enumerate the AC-3 instance sets (indices up to 2n in
    `S_val` and the held-out domain), which is a builder-spec change at M4.
- **M4 result:** n_min = 400 is confirmed. At TV_plan the simulated per-tuple pass rate is 1.0 at n = 400 (200
  simulations; also 1.0 at 500, 600 and 800).

## 2. Training configuration (spec G3 list; Q3, Q13, Q16, Q17)

### G3-09 Primary configuration

**DECIDED: as recommended** (D-202, owner, 2026-11-19).

| Element | Options | Implications | Recommendation |
|---|---|---|---|
| Primary regime (Q13) | R− or R+ (R0 is the negative control and never primary) | The usefulness test runs only under the primary regime. The others are robustness conditions (AC-16). **M4:** RB-1, RB-2 and ST-A return the same under R− and R+, because they never trigger a reaction. RL tied RB-2 in R+, the study regime | R+, as studied (D-164). Choosing R− means re-running the study |
| Primary H point | the default point, or another grid point | The default levels are the catalogue's central values | The default point, unless the M4 study shows a reason |
| Primary cadence (Q3) | `every_snapshot` or `d072_provisional` | Under `d072_provisional`, **78% of E1 training decisions had no classification** (12,978 of 16,601), because personas are short and the first classification comes at 15 commands. Under `every_snapshot`, 9% were rule-fallback `uncertain`. **M4:** under `d072_provisional`, always-No-op (ST-A) ties RB-2 and the oracle at 18.611 on validation | `every_snapshot`, as studied (D-164). The other cadence becomes an evaluation-only transfer condition (Q17, confirmed at G0). G3-28 compares both cadences with the live policy (D-174) |
| Classifier mode | `rules` cache (RT-13, D-148) | `model` is an evaluation-only transfer condition. **M4:** under `rules`, only 8 of 144 states are reachable (G3-23) | `rules`, unless G3-23 chooses option B |
| HD-06 levels (Q16) | {0, 1, 2} (catalogue) | Part of the G2 grid | Approve with G2 |

### G3-10 Grid computational cap (Q15)

**DECIDED: as recommended** (D-202, owner, 2026-11-19).

The full grid has 111 points across three regimes, so the robustness analysis (AC-16) runs at every point with its
own per-condition sample sizes. A reduced design needs owner approval at G3 and may never be trimmed after results
are seen.

**M4 result.** Evaluation runs at about 955 episodes per second on 4 workers. One condition at T = 10, M_f^rob = 50
and R = 3 costs 16,500 episodes, about 17 seconds, so all 110 conditions take about 32 minutes. **Proposal: the full
factorial**; no reduced design is needed (pre-registration §9).

## 3. Statistics and thresholds (spec §12.5, §13.2; Q4, Q9, Q10, Q14, Q15)

M4 derived these by the spec's procedures (pre-registration §5, §7 and §8). G3 freezes them before any test access.

| ID | Item | Procedure (spec) | Status |
|---|---|---|---|
| G3-11 | **DECIDED (D-202).** MPI over RB-2, an absolute value in reward units (Q10) | proposed rule: 5%† of RB-2's mean validation return | **Proposal: 0.84** (5% of 16.874, rounded). 0.93 under either `d072_provisional` combination |
| G3-12 | **DECIDED (D-202).** Materiality threshold | from validation (§12.5) | **Proposal: 0.84** (= MPI) |
| G3-13 | **DECIDED (D-202).** Δ_plan (> MPI; proposed 2 × MPI†) and the held-out variance inflation factor (proposed 1.5†) (Q14) | §12.5.5 | **Proposal: Δ_plan 1.68; inflation 1.5.** The power at Δ_plan is conditional: no headroom over RB-2 was found (G3-23) |
| G3-14 | **DECIDED (D-202).** NIM for robustness (proposed = MPI†) (Q15) | §12.5.4 | **Proposal: 0.84** |
| G3-15 | EAR_max, RAF_max, and the EAR/RAF non-inferiority margins against RB-1 and RB-2 (Q4, Q9) | §13.2 | **DECIDED: all 0** (EAR margin D-194; EAR_max, RAF_max and RAF margin D-199) |
| G3-16 | **DECIDED (D-202).** T (seeds; 10 is a floor), M_f, M_f^rob, R (replicates) | power and small-seed calibration simulation (§12.5.5) | **M4 result: T 10, M_f 30, R 1, M_f^rob 30** (all at the floors). The RB-1/RB-2 planning models are degenerate (zero variance) and use ST-A's components as a labelled proxy |

## 4. Items carried from earlier milestones

| ID | Item | Options and implications | Recommendation | Needed by |
|---|---|---|---|---|
| G3-17 | AC-2b definition, threshold and E0 budget (D-152). **DECIDED: M2 definition, 95%, 240,000 episodes** (D-200) | M2: 88–92% at 20k episodes and 94–100% at 60k, against 95%†. **M4:** the E0 pilots did not converge (coverage 34–40% of 82 states), so the budget is the fallback 240,000. There, agreement is 0.886–0.972 and 3 of 5 seeds miss 95%. Every disagreement is No-op where the reference picks a profile, with value gaps 0.02–0.56 | Freeze the definition, threshold and budget together, choosing among the options in pre-registration §11 | G3 |
| G3-18 | Convergence criteria (C-Q, C-P, C-C, C-V, C-S) and the stopping rule. **DECIDED: (b), coverage 7 of 8** (D-196). Then D-197: the stage-3b configuration is accepted with 3 of 5 seeds converged (spec A4), and the **budget is 240,000 episodes**. ε decays over 96,000 episodes, as studied (D-198) | **M4:** none of 211 study runs converged under the proposed values; constant α never meets C-Q. The budget is underivable as specified. Options (a) 240,000 fallback, (b) coverage 7 of 8, (c) as (b) with C-S judged against the G3 safety limits, which gives 96,000. Sensitivity table in pre-registration §4. **After D-194 and D-195:** (c) is unavailable. For the only configuration that passes the safety step, (b) gives convergence on seeds 1401, 1403 and 1405 (50,000, 56,000 and 50,000 episodes), and 1402 and 1404 don't converge within the cap | Choose (a), (b) or (c) together with G3-15. M4 does not pick, because (c) depends on the safety limits. Now only (a) or (b) remains, and under (b) step 2 still excludes the safe configuration unless 3 of 5 converged seeds is accepted | G3 |
| G3-19 | **DECIDED (D-202).** Coverage thresholds (100/30, provisional; the target was set by D-196) and the held-out families and timing ranges (F3/F10; provisional at M2) | **M4:** a 95% target over the 8 reachable states means all 8. State 132 has 0.6% of RN-S visits and stays uncovered at the end of 158 of the 211 study runs | Confirm 100/30. Set the target with G3-18. F3/F10 and the timing ranges as proposed | G3 |
| G3-20 | Sealed test-set derivation (§12.6) | The owner supplies the nonce N_1 (≥ 128 bits) in the G3 approval message. `test_set_manifest.json` is generated only after that | Unchanged. Nothing is derived before the approval record exists | G3 |
| G3-21 | Provenance clean flag for M5 final runs. **DECIDED: the owner moves the two files out of the repository before M5** (D-201) | The two pre-existing untracked Phase 10 files (never read) make the working tree dirty, so manifests would record `clean = false` | Before M5, either commit the 13A work and record the two files as a documented exception, or move them out of the tree. That is the owner's choice; the files must not be read | before M5 |
| G3-22 | **DECIDED (D-202).** Router-cache reproducibility | A rebuilt cache has a different file hash, because results are stored verbatim with per-build IDs and latencies (D-153). Runs pin the cache file they used | **Implemented at M4:** `build_router_cache.py content` hashes the entries without the D-153 identity fields and `latency_ms`. The evaluation cache rebuilt from its spec has a different file hash and the same content hash, `82868e31…`. Keep the file pin, archive the cache with the bundle, and record both hashes | G3 (confirm) |

## 6. Items raised by M4 findings

### G3-23 Direction: no headroom over RB-2 under the study configuration

**DECIDED: A, freeze as proposed and run M5–M6** (D-193, owner, 2026-11-19). B, C and D are closed, and so is option
C of G3-24. This is not the G3 approval.

**Evidence** (pre-registration §1):
- The profile-aware oracle ties RB-2 in all four regime × cadence combinations.
- No RL policy in 211 study runs exceeded RB-2's validation return.
- The pilot policies match RB-2 return for return.
- Only 8 states are reachable under `rules`.

Under §12.4 a tie gives NOT READY, so freezing this configuration very probably leads to a NOT READY verdict on
AC-6, whatever the sample sizes.

| Option | Implications |
|---|---|
| A. Freeze as proposed; run M5–M6 | An honest, cheap evaluation of the current design (about an hour of final training). Likely NOT READY |
| B. `model` as the primary classifier mode, then repeat M4 | Needs the separately approved torch-enabled `ai-core` image (Q12, §10.3.2). More states become reachable. Headroom unknown until measured |
| C. Close the egress blind spot (G3-24) before training | Reward or action constraints are pinned or out of 13A's scope; they need their own decision |
| D. Stop 13A here and record the M4 finding | No M5 compute; the finding stands as the phase's result |

**Recommendation: none between A to D.** This is a choice about what 13A is for. If the aim is to show usefulness,
A is unlikely to achieve it. If the aim is an honest evaluation of the current design, A completes it at low cost.
**Needed by:** G3, before the other items, which assume A.

### G3-24 Safety limits against the reward's egress blind spot

**DECIDED: A, EAR margin 0 against RB-1 and RB-2** (D-194, owner, 2026-11-19). EAR_max, RAF_max and the RAF margin
stay open under G3-15. Consequences:
- §11.2 step 1 excludes every stage-3 configuration. Stage 3b (D-195) then found one configuration safe on all five
  seeds (ω 0.8, ε exponential 1.0→0.01 over 96,000, γ 0.9). Step 2 (convergence) still excludes it, so G3-18 decides;
- G3-18 option (c) is not available;
- S-2 at the procedure level needs every final seed to have EAR exactly 0.

**Evidence** (pre-registration §8): in RECON/RISKY, No-op, `SAFE_BASELINE` and `PROFILE_A` earn the same reward.
The reward-optimal oracle has EAR 0.234. Two of five RL seeds in every stage-3 configuration have EAR 0.234, the
other three 0, and RB-1/RB-2 have 0.

| Option | Implications |
|---|---|
| A. EAR margin 0 against RB (or EAR_max < 0.234) | Matches the reward-table rule. The §11.2 selection excludes every stage-3 configuration, and the designated seed fails with probability around 2 in 5 |
| B. A margin or EAR_max ≥ 0.234 | Accepts reward-optimal exposure (egress open after about a quarter of RISKY decisions) as a property of the artifact |
| C. Option C of G3-23 | Removes the cause rather than the symptom |

**Recommendation:** decide this deliberately rather than as a threshold to fit the data. The spec's position is that
reward never compensates for safety (§13.2). **Needed by:** G3, together with G3-15 and G3-18.

### G3-25 Seeds, test composition and analysis settings

**DECIDED: as recommended** (D-202, owner, 2026-11-19).

Proposals in pre-registration §5–§7:
- `T_seeds` 1501–1510, with i\* = 1501;
- evaluation replicate seeds 4501 onwards;
- analysis bootstrap seed 1601;
- per family, max(M_f, M_f^rob) sealed instances, half at the in-range timing scale and half at the held-out scale.
  The primary test uses the first M_f and each robustness condition the first M_f^rob.

Caveat: the planning variances were measured on in-range timing only.

**Recommendation:** accept, or set other values; none depends on any result. **Needed by:** G3.

## 7. Items raised by the 2026-11-19 audit remediation

The owner's audit remediation (`c509b03`, `1150b35`; D-168 to D-191) and the re-base `e999533` (D-192) were made
while 13A was paused. A check on 2026-11-19 found:
- **No 13A file changed.** `ai_core/rl_training/`, the 13A documents and the M1–M4 evidence are byte-identical to
  `3bcddc0`. Outside the spec header, the only 13A change is the regression tool's base line (D-183, D-192).
- **The 13A tests pass at `e999533`.** The 13A tests and the pin test give 322 passed and 0 blocked opens
  (`.venv-ml`, data-boundary plugin).
- **The audit's router change does not alter 13A's `rules` results.** The evaluation `rules` cache rebuilt at
  `e999533` has content hash `82868e31…`, the same as M4's (G3-22). The change (F-09, D-172) only affects the model's
  concurrency path. Only the evaluation cache was rebuilt.
- **Extension `cdp-cowrie-ext-v2` (D-171) doesn't change the simulator.** Under `SAFE_BASELINE` it also denies path
  variants of egress commands, such as `./wget`. The personas issue only plain names (`wget`, `curl`, `tftp`,
  `ftpget`), which v1 and v2 treat alike. So `cdp-mechanical-v1` and the G2-approved catalogue still describe the
  extension for every persona command. This is judged from the source; there was no new lab run.
- **The live acting policy is now the frozen RB-2 table (D-178).** A trained table replaces it only if it beats RB-2.
  This is background to G3-23, not a new option.

Three items need the owner's decision.

### G3-26 AC-12 reference after the audit changes

**DECIDED: as recommended** (D-202, owner, 2026-11-19). Spec amendment A6.

**Evidence.** AC-12 preserves Phases 11–13 relative to 13A's base `071a254`. The audit changed files covered by
three of its clauses:
- **(a)** "pinned SHA-256 values … unchanged": D-173 revised the pin of `tests/integration/test_phase11_pipeline.py`
  (`2f1d195e…` to `f7d01b98…`) for the orchestrator exemption. D-151 had already revised it once, for 13A. The
  other pins are unchanged and pass.
- **(c)** "no file under … changed":
  - `ai_core/classifier/router.py` (D-172);
  - nine files in `controller/` (D-171, D-172, D-175, D-179, D-186, D-187, D-191);
  - six files in `cowrie/extension/` (D-171, D-175, D-189).

  `ai_core/rl/`, `ai_core/observations/`, `models/` and `data/cowrie/` are unchanged.
- **(d)** "`ai_core` imports … (outside `classifier/`) [not] the classifier": `ai_core/orchestrator/pipeline.py` now
  imports it, under the D-173 exemption.

(b) is unaffected. As written, AC-12 fails at M7 whatever the training results.

| Option | Implications |
|---|---|
| A. Re-base AC-12 to `1150b35`, the D-192 base | (a) uses the current pins, (c) compares the listed paths with `1150b35`, and (d) recognises the D-173 exemption. Recorded as a spec amendment with a dated decision, following the D-183/D-192 procedure. Any later change to those paths before M7 needs another re-base |
| B. Keep AC-12 as written | AC-12 fails at M7, so the verdict is NOT READY on AC-12 alone |
| C. A, and also move `controller/` and `cowrie/` from (c) to the revalidation gate (§3.4) | These paths matter for deployment, not offline training. AC-4 still checks the support model against the controller (T-RT02-5). A larger amendment |

**Recommendation: A.** It keeps the clause meaningful, it uses a procedure already applied twice, and the evidence
above shows the audit didn't change 13A's inputs. **Needed by:** G3, because it changes an acceptance criterion,
which must be frozen before any test access.

### G3-27 AC-12(e) and the regression tool's renamed tests

**DECIDED: as recommended** (D-202, owner, 2026-11-19). The rename map is implemented before M7.

**Evidence.**
- **The tool has reported `false` since `c509b03`.** The D-150 compensating control (`scripts/phase13a/regression.py`)
  compares each run with the G0 junit baseline by test ID. In the latest run (`20261119T170556Z`):
  - the control is `ok`;
  - `.venv`: 1784 passed, 55 skipped;
  - `.venv-ml`: 1902 passed, 1 skipped;
  - 0 failed and 0 blocked opens.
- **The cause is renamed tests.** In each venv, five G0-passing IDs no longer exist. All are deliberate renames with
  passing replacements, listed in D-192: two renamed in `c509b03`, and three parameter IDs re-ordered by D-187.
- **The audit also edited nine existing test files.** AC-12(e) also requires that no existing test is edited. Each of
  these edits was made under a recorded decision:
  - `tests/controller_fakes.py`
  - `test_controller_pipeline.py`
  - `test_phase11_pipeline.py`
  - `test_replay_e2e.py`
  - `test_router_isolation.py`
  - `test_sessions.py`
  - `test_controller_unit.py`
  - `test_cowrie_extension_core.py`
  - `test_cowrie_http_adapter.py`

| Option | Implications |
|---|---|
| A. An explicit rename map in the tool, recorded by decision | Each old ID maps to its replacement, which must pass. The G0 baseline and its evidence stay untouched. The test edits made under D-168 to D-191 are listed as approved exceptions to AC-12(e) |
| B. A new compliant baseline, at `1150b35` or at the commit where M5 starts | Simpler. Loses the comparison with G0, and needs a fresh baseline after any further change |
| C. Keep as is | The tool stays `false`, and AC-12(e) fails at M7 |

**Recommendation: A.** It is the smallest change that keeps the comparison with G0 and makes every exception
visible. **Needed by:** before M7 (the AC-12 check). Best decided at G3, together with G3-26.

### G3-28 Primary cadence against the live checkpoint policy (D-174)

**DECIDED: as recommended** (D-202, owner, 2026-11-19).

**Evidence.** G3-09 and D-164 chose `every_snapshot` when no cadence was active live (spec §10.3.2, risk 10). D-174 now
sets the live policy, `d072-live-v1` (`ai_core/orchestrator/checkpoint.py`, `pipeline.py`):

| | Live `d072-live-v1` | 13A `every_snapshot` | 13A `d072_provisional` |
|---|---|---|---|
| Classification | First at 15 commands. Model results: re-classify while the input is not truncated. Rule results: re-classify whenever the command count grew. Once at close | Every snapshot | First at 15 commands. Re-classify while the input is under 128 tokens (token table, any method). At close |
| Decisions | Only when a classification is made, and only from the first usable one onward (`ok`/`degraded` with a label). None at close. None for a contained session | Every snapshot, including the closing one (no outcome, D-123) | Every snapshot. Before 15 commands the state carries an explicit unknown (78% of E1 decisions, G3-09) |

Neither 13A cadence reproduces the live decision points. AC-14's rule still holds in substance: no 13A result is
described as matching live behaviour. Its stated reason is outdated, though: "wiring and cadence activation are
outstanding" no longer applies, because both are now in code, although not deployed.

| Option | Implications |
|---|---|
| A. Keep `every_snapshot` primary (D-164), and state the difference as a limitation | No code change, and M4 stands. A trained table goes live only through the revalidation gate (§3.4); D-178 already requires that it beat RB-2 |
| B. Add a cadence that reproduces `d072-live-v1`, and make it primary | Changes 13A code (`classification.py`, `stepping.py`, the config schema and the golden hashes), and repeats M4's study, baselines and power planning. M4's closest existing condition, `d072_provisional`, already shows no headroom: ST-A, RB-2 and the oracle all score 18.611 on validation |
| C. A, plus the live-matching cadence as an evaluation-only transfer condition (as Q17) | The code change of B, but M4 isn't repeated. Reported, not acceptance-gating |
| D. Make `d072_provisional` primary | Closer to live on classification timing, but it still decides on unclassified snapshots. M4 is repeated under it |

**Recommendation:** decide after G3-23. If G3-23 is A, choose A here, or C if the owner wants the live decision process
measured. Choose B or D only together with a repeat of M4. **Needed by:** G3, after G3-23.

## 8. Already decided (listed for completeness; not open)

- Q1, the 13A label (D-136).
- Q2, closed-loop E1 (D-138, D-139).
- Q5, fallback (RT-07, D-142).
- Q6, option A (D-147).
- Q7, `artifacts/rl/` (RT-09, D-144).
- Q11, the reviewer is ChatGPT (GPT-6) (D-139).
- Q12, `rules` primary (RT-13, D-148).
- Q17, train once under the primary configuration (confirmed at G0).
- Q8 (Phase 19's adaptive condition) is decided after the result, not at G3.
