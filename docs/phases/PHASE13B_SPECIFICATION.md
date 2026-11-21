# Phase 13B — Revisiting the environment and reward: specification

> **CLOSED — Phase 13B stopped at its headroom gate GH with the verdict NOT READY (D-214, 2026-11-21), under its own stop rule (§2).** Evidence: `docs/phases/evidence/phase13b_gh.json` (no candidate passes). The project was then reconstructed around the live adaptive objective (2026-11-21 reconstruction (D-211–D-232, `docs/RECONSTRUCTION_PLAN.md`)); 13B is historical and no further 13B work will run. Nothing below was changed.

> **APPROVED AT G0-13B (D-210, 2026-11-21) for the reward-only scope.** Drafted under D-209. The owner accepted
> every recommendation in §15 (Q1–Q13). Environment candidates (§5.2) need a named reviewer before their
> headroom gate. Values marked "proposal" in later sections are fixed at their own gates (GH, G3-13B).

## 0. How to read this document

- **Origin.** Phase 13A is complete with the verdict NOT READY (D-209; `docs/phases/PHASE13A_REPORT.md`). The owner
  chose this path for Phase 19: a new proposal that revisits the environment and/or the reward. This document is
  that proposal.
- **What 13B keeps from 13A:**
  - the pinned agent, 144-state encoder, nine-action registry and supported set {0, 1, 2, 8};
  - the training infrastructure, the frozen evaluator, the statistics and the test discipline;
  - the evidence and diagnosis method.
- **What 13B changes:** only what this document proposes, each as a separately versioned, testable item.
- **What 13B never touches:**
  - 13A's files, pre-registration, evidence, bundle and tools, and its spent test set `S_test^(1)`;
  - `cdp-reward-v1` and its SHA-256 pins;
  - Phase 10 TEST data (D-150);
  - the live policy (D-178), Cowrie, Docker and the live pipeline.
- **NOT READY is a legitimate outcome of 13B,** including an early stop at the headroom gate (§6) before any training.

## 1. Starting point: the 13A diagnosis (report §6)

| 13A finding | Evidence | What it implies for 13B |
|---|---|---|
| **No sequential advantage in the environment** | RL − RB-2 = 0.000 at all 111 grid points. The profile-aware oracle OR-P = RB-2 = 18.361. L_pb − RL = −0.239 | No policy over the 144 states could beat RB-2 in 13A's environment and reward. Training cannot fix that; the environment or reward must change first |
| **Mechanism** (this analysis) | Under `rules` classification, 8 states are reachable: 3 SAFE, all RECON (48, 56, 58), and 5 RISKY (52, 116, 132, 140, 142). The only reactions that change a session are SA-01/SA-03 (a suppressed fetch, which needs `SAFE_BASELINE` already in effect when the persona downloads) and SA-05 (a template answer under `PROFILE_G`). Behavioural risk turns RISKY only after the fetch appears | A reactive policy (RB-2: RECON/SAFE → `PROFILE_A`, RISKY → `SAFE_BASELINE`) is always one step too late to trigger SA-01. Only an action taken earlier, in a SAFE RECON state, can |
| **The reward's caps saturate** | In the final training runs, at least one budget (alignment 15, novelty 20, engagement 10) was exhausted in 91.7% of decisions at step 5, and 99.6% by step 15 (M5 §9 indicators). RL, RB-2, ST-A and OR-P have identical engagement outcomes (dwell 233.3 s, 8.12 commands, 6.20 types, 1.47 labels) | Extra commands produced by a reaction earn little or nothing, so they cannot create return differences |
| **Reward and safety diverge** | `C_risk` costs only `PROFILE_B`/`PROFILE_G` in RISKY states. `PROFILE_A` there leaves egress available at zero cost. Seeds 1502, 1508 and 1509 chose it in state 52 (EAR 0.148 each); OR-P's EAR is 0.151 | Safety cannot be left to the reward. It must be a hard constraint (§4) |
| **No partial observability** | Δ_p = −0.238, Δ_b = 0.000, Δ_pb = −0.239; none is material (0.84) | Keep `cdp-state-v1` (D-102); no state-space change is proposed |
| **Partial learning failure** | AC-7: 7 of 10 seeds converged. AC-2b: 6 of 10 at 95%. Disagreements are near-ties (gaps 0.007–0.273) | Near-ties make outcomes seed-dependent. The shield removes the state-52 case; AC-2b's tie handling is an open question (Q10) |

## 2. Objective and hypothesis

- **Objective.** Find out whether a revised environment and/or reward, under a hard safety shield, gives a policy
  over `cdp-state-v1` measurable headroom over RB-2, and if so, whether Q-learning finds it.
- **H1 (headroom exists by design).** Under at least one approved candidate (§5), the best deterministic policy over
  the reachable states beats RB-2 on validation by at least the headroom threshold (§6). This is checked
  **before any training**, using exhaustive enumeration and oracles, not learners.
- **H2 (learning finds it).** If H1 holds, Q-learning under the chosen candidate beats RB-2 on a fresh sealed test
  set (§10), with safety holding by construction.
- **If H1 fails for every candidate,** 13B stops at the headroom gate with verdict NOT READY. No training compute is
  spent.

## 3. Scope

**In scope:**
- the safety shield (§4);
- a proposed `cdp-reward-v2` (§5.1);
- a proposed `cdp-response-v2` catalogue (§5.2);
- the headroom tools (§6);
- a fresh study, pre-registration, final training, a single test pass, a bundle and a report.

**Out of scope:**
- profiles B–F (still unsupported live; `cdp-support-v1` unchanged);
- the state space and the agent;
- live wiring of anything, and any change to `cdp-reward-v1`, the Phase 12 pins or Phase 12's own closure;
- Cowrie, Docker and deployment;
- Phase 10 data of any kind.

## 4. Safety as a hard constraint: the shield `cdp-shield-v1` (proposal)

**Rule.** In a RISKY decision state, the executed action is `SAFE_BASELINE` (action 1), whatever the agent
selected. In a SAFE state the selected action is executed unchanged.

**Where it applies:**
- **Deployment.** The policy table maps every RISKY state to action 1. This is already true of RB-2 and of
  `cdp-fallback-v1`; it now holds for learned entries too. The validator rejects a table that breaks it.
- **Training (proposal; Q2).** The runner executes the shielded action, and the Q-update uses the *executed*
  action (standard shielded Q-learning; Q3).
  - The agent's own selection, RNG and update rule are unchanged; the shield sits in the runner, outside the
    pinned agent.
  - Every transition logs both the selected and the executed action.

**What AC-13 then means.**
- EAR can be non-zero only when an applied `SAFE_BASELINE` fails or expires under the support model, which is logged
  as a fallback failure. Under 13A's E1 support settings, RB-2's EAR was 0, so EAR is expected to be 0 by
  construction.
- S-1, S-2 and S-6 then test the **shield's integrity**, not whether the reward taught safety. A non-zero EAR from any
  other cause is a defect: the phase stops.
- RAF stays 0, because `PROFILE_G` can never be in effect in a RISKY state through a shielded decision.
- **Consequence:** RISKY-state behaviour is identical to RB-2. Any headroom must come from decisions in **SAFE**
  states (48, 56, 58 under `rules`), where anticipatory actions can change later steps.

## 5. Candidate changes (each a proposal; the headroom gate decides which, if any, go forward)

### 5.1 `cdp-reward-v2` (a deliberate, versioned revision; `cdp-reward-v1` stays pinned)

| ID | Change against v1 | 13A finding it addresses | Risk to watch |
|---|---|---|---|
| RW-1 | `C_risk` applies to **every** profile that leaves egress available in a RISKY state (any profile other than `SAFE_BASELINE`), matching EAR's definition | Reward–safety divergence | With the shield it is redundant for the agent; it changes baseline returns (ST-A, OR-P) and is reported |
| RW-2 | The engagement reference rises from 300 s to 1,190 s (the D-135 session limit), so dwell is rewarded up to the real session end | Saturating caps; identical dwell | Longer sessions are worth more only if actions change dwell |
| RW-3 | The alignment budget (15 per episode) changes to one of: {15 (v1), 30, uncapped with w4 0.25} — a range for the headroom check | Alignment saturates early | Alignment farming: every candidate reports per-component shares (§6) |
| RW-4 | The novelty cap rises from 20 to one of {20 (v1), 40} | Novelty saturates early | Rewarding command volume rather than variety: the repeat penalty stays |
| (rejected) | Paying `SAFE_BASELINE` in SAFE RECON states as "aligned" | — | It pays the action we hope to learn rather than its outcome, so the result would be circular. Not proposed |

- v2 is **offline only**.
- **Live reward logging:** the live pipeline computes no reward today (completion guide §3.1). If Phase 12's
  option B is chosen, live logging would log `cdp-reward-v1` by construction. 13B results under v2 are then not
  comparable with live reward records, and any live use of v2 needs its own decision.
- Where v2's code lives is open (Q8).

### 5.2 `cdp-response-v2` (new synthetic assumptions; needs an independent review gate like 13A's G2)

13A's catalogue makes an earlier choice matter only within the same step. These candidate rules (proposals) give
SAFE-state choices **delayed** consequences:

| ID | Regime | Families | Trigger | Effect | Rationale |
|---|---|---|---|---|---|
| SA-07 | R+ | F2, F3, F9, F10 | every downloader failed (as SA-03) | at a later step (an HD parameter), retry the download stage once | droppers commonly retry later; the effect of an early `SAFE_BASELINE` lasts more than one step |
| SA-08 | R+ | F4, F7, F10 | ≥ 1 `template` answer before the persona's first payload command | issue additional exploration commands at the persona's next steps (an HD parameter) | believable system detail early may deepen a human's later exploration |
| SA-09 | R− | F4, F7, F10 | ≥ 2 `template` answers | probe for honeypot tells, then abort with an HD probability | a trade-off: repeated canned output raises suspicion |

- These are **hypotheses, not measurements** (V7). Each adds H parameters to the grid.
- The R0 neutral control and the V2 equivalence (R0 = E0) are kept.
- The catalogue gets a new SHA-256, and the review record must exist before the gate.

### 5.3 Candidate set

A candidate is (environment ∈ {`cdp-response-v1`, `cdp-response-v2`}) × (reward ∈ {v1, v2 variants from RW-1 to
RW-4}), always with the shield. The owner chooses the set to examine (Q1). The proposal is the reward-only family
first, then environment + reward, because reward-only candidates need no catalogue review.

## 6. The headroom gate GH (before any training)

For each candidate, on validation data from fresh 13B domains (§9), never on any test set:

1. **Reachable states.** Recompute them as 13A M4 did. They depend on classification, not on the reward.
2. **Best stationary policy (the decisive check).**
   - Enumerate every deterministic policy over the reachable **SAFE** states, with the shield in RISKY states and
     `cdp-fallback-v1` elsewhere. Under 13A's reachable set that is 4³ = 64 policies; without the shield it
     would be 4⁸ = 65,536.
   - Evaluate each with the frozen evaluator under common random numbers.
   - **Select** the best on half of the validation instances. **Estimate** its advantage over RB-2 on the other
     half, so the estimate is honest despite selecting the maximum.
3. **Script-aware oracle OR-S** (diagnostic upper bound).
   - Per instance, search every action sequence over the free (SAFE-state) decisions with common random numbers,
     knowing the persona's script and reaction draws.
   - The search is exact when there are at most 6 free decisions. Beyond that it uses a beam search, and the result
     is reported as a lower bound.
   - If OR-S ≈ RB-2, no policy of any kind can help under that candidate.
4. **OR-P** (the profile-aware oracle) as in 13A, for comparison.
5. **Where the advantage comes from.**
   - For the best policy against RB-2, report the per-component reward differences and the engagement outcomes
     (dwell, commands, types, labels).
   - **Proposal:** a candidate qualifies only if its advantage is accompanied by a positive difference in at least one
     engagement outcome, so the advantage does not come from alignment farming or budget artefacts alone.

**Gate rule (proposal; the owner sets the values at GH).** A candidate passes GH if:
- the honest estimate of (best stationary − RB-2) ≥ Δ_GH;
- its one-sided 95% lower bound > MPI_13B;
- the engagement condition in item 5 holds;
- shield integrity holds (EAR = 0 for the best policy).

The proposed values follow 13A's rules: MPI_13B is 5% of RB-2's validation return under that candidate's reward,
and Δ_GH = 2 × MPI_13B.

**Outcomes:**
- **Pass:** the owner picks one passing candidate by a dated decision, then the study (§7).
- **No pass:** 13B stops with **NOT READY**. The report states which candidates were examined and their measured
  headroom. No training is run.

## 7. Study, pre-registration and training (after GH)

- **Machinery.** As 13A M4–M5, on the chosen candidate:
  - a hyperparameter study on validation;
  - convergence criteria `cdp-convergence-v1`, with the stability window fixed to ≥ 10% of the **fixed final
    budget** (13A's M5 correction);
  - coverage targets;
  - power simulation for T, M_f, R and M_f^rob;
  - safety limits (all 0).
- **Configuration.** The primary configuration is pre-registered at G3-13B. Training happens once.
- **Diagnostic learners** L_p, L_b and L_pb are kept (§9 of the 13A spec). Their coverage limit is stated.
- **13A preservation.** 13B code is additive and opt-in (new configuration keys and versions). A test re-runs a short
  13A configuration and checks that its log and table hashes are unchanged, as Phase 12 does for Phase 11 (Q8).

## 8. Baselines and comparisons

| ID | Policy | Role |
|---|---|---|
| RB-2 | `cdp-myopic-v1` under the candidate's reward (re-derived if v2 changes the action terms; RISKY → `SAFE_BASELINE`) | **principal comparator** |
| RB-1, ST-A, ST-G, RN-9, RN-S | as in 13A | comparators (ST-G and RN-9/RN-S are shield-exempt baselines, so their EAR is reported as context) |
| BEST-S | the best stationary policy from GH (fixed before the test) | diagnostic: the attainable ceiling for a stationary policy |
| OR-S, OR-P | the oracles | diagnostics, never deployable |
| L_p, L_b, L_pb | diagnostic learners | diagnostics |

The primary hypothesis family is RL against {ST-A, ST-G, RN-9, RN-S, RB-1, RB-2} at both levels (12 hypotheses,
Holm, MPI rule), as in 13A.

## 9. Data and splits

- **Fresh domains (proposal):** `cdp-13b-train-v1`, `cdp-13b-val-v1`, `cdp-13b-plan-v1`, `cdp-13b-ac3-heldout-v1` and
  `cdp-13b-test` (sealed).
- **Disjointness** is checked against every 13A seed set and its spent test set.
- Families, held-out families (F3, F10) and the held-out timing range are as in 13A unless the owner decides
  otherwise.
- `rules` classification stays primary (D-148); `model` is a transfer condition.

## 10. The sealed test set

- `S_test^(13B)` is derived **only after** the owner approves the 13B pre-registration at G3-13B. The approval
  message carries an owner nonce of at least 128 bits, as in D-203.
- The approval record holds `k`, `document_sha256`, `nonce_hex`, `approved_at_utc` and `approver_quote`. The test
  scripts are generated once, and the manifest is committed before any evaluation.
- **Single use:** every pre-registered evaluation happens in one logged pass, and the driver refuses a second pass.
- 13A's `S_test^(1)` is never touched or reused.

## 11. Acceptance criteria (proposal: 13A's AC-1 to AC-16, with these changes)

| AC | Change against 13A |
|---|---|
| AC-H (new) | The GH evidence exists for every examined candidate, and the chosen candidate passed GH under the pre-registered rule |
| AC-2b | Decisive states require a value gap ≥ a pre-registered tolerance (Q10). Otherwise as in 13A |
| AC-3 | Re-run under the chosen catalogue (A5 component criterion kept); new rules get their own tuples and controls |
| AC-6 | As in 13A, against RB-2 under the candidate's reward. BEST-S is reported, not tested |
| AC-12 | Adds 13A preservation: 13A's default-path hashes reproduce, and 13A's evidence and bundle are byte-unchanged |
| AC-13 | S-1 to S-6 hold, **and the shield is never bypassed** (selected ≠ executed only in RISKY states; executed = 1 there). Any EAR > 0 is investigated as a shield or support defect |
| AC-15 | Catalogue review record and approval for `cdp-response-v2` if it is used |

READY requires all criteria; NOT READY on any failure; BLOCKED when a precondition or approval is missing. These are
13A's §18.1 rules, kept.

## 12. Gates and milestones

| Step | Content | Exit evidence |
|---|---|---|
| **G0-13B** | Owner approves this specification and the open questions (§15); if environment candidates are in scope, the independent review of `cdp-response-v2` is named | dated decision |
| **M1** | Shield, `cdp-reward-v2` variants, catalogue v2 (if chosen), headroom tools (enumeration, OR-S), 13A-preservation test | unit and integration tests; D-150 regression `ok` |
| **GH** | Headroom gate on validation (§6) | `phase13b_gh.json`; owner's dated decision: one candidate, or stop (NOT READY) |
| **M2** | Study and pre-registration on the chosen candidate | `PHASE13B_PREREGISTRATION.md` (from the draft) |
| **G3-13B** | Owner approves the pre-registration with a nonce; sealed test set derived once | approval record, manifest |
| **M3** | Final training (T seeds, fixed budget, monitoring without early stop) | AC-7, AC-8 evidence |
| **M4** | One sealed, single-use test pass | AC-5, AC-6, AC-13, AC-15, AC-16 |
| **M5** | Bundle, diagnosis and report with verdict | AC-10 to AC-12, verdict |

## 13. Compute budget and stop conditions

**Budget, from 13A measurements (proposal):**

| Activity | Cost |
|---|---|
| GH for one candidate | ≈ 64 policies × ~800 validation instances × 3 replicates ≈ 154k episodes ≈ 3 min at 13A's ~955 episodes/s, plus OR-S (minutes) |
| A 10-candidate GH | < 1 hour |
| Study | ≤ 211 runs, as in 13A (wall-clock cap set at M2) |
| Final training | 10 E1 seeds × the fixed budget (13A: ≈ 2 hours for 240k episodes on 4 workers) |
| Test pass | ≈ 15 minutes |

**Overall cap (proposal):** 48 hours of compute before G3-13B. Exceeding it needs an owner decision.

**Stop conditions:**
1. No candidate passes GH: stop, NOT READY, no training.
2. Shield integrity fails anywhere: defect, stop until fixed and re-reviewed.
3. A 13A pin, 13A-preservation hash or the D-150 regression fails: stop.
4. Any access to Phase 10 TEST data (the data-boundary hook): stop.
5. The compute cap is reached before G3-13B: the owner decides.
6. The test set is single use. A failed pass after results exist is analysed, never re-evaluated.

## 14. Interactions with other work

- **D-178.** The live policy stays the frozen RB-2 table. A 13B bundle could become a drop-in only after a READY
  verdict *and* a separate owner decision.
- **Phase 12.** `cdp-reward-v1` and its pins are unchanged. Live reward logging (completion guide P12-3/P12-4, if
  chosen) logs v1. The 13B v2 rewards are offline and versioned.
- **Phase 13 controller and Cowrie.** No change; the supported set stays {No-op, `SAFE_BASELINE`, `PROFILE_A`,
  `PROFILE_G`}.
- **D-150.** All tests run in the D-150 regression form. No Phase 10 TEST data is read.

## 15. Open questions for the owner (decide before G0-13B)

| # | Question | Proposal |
|---|---|---|
| Q1 | Which candidate families to examine: reward-only, environment-only, both? | Reward-only first, then environment + reward |
| Q2 | Does the shield also apply in training, or only at deployment? | Both (shielded learning) |
| Q3 | Under the shield, does the Q-update use the executed or the selected action? | Executed |
| Q4 | RW-1 (risk cost on every egress-exposing profile in RISKY): adopt, given the shield makes it redundant for the agent? | Adopt, for reward–safety consistency of the reported returns |
| Q5 | RW-2 to RW-4 values, or the ranges GH should explore | The ranges in §5.1 |
| Q6 | Environment candidates SA-07 to SA-09: in scope? Who reviews `cdp-response-v2`? | In scope after reward-only GH; reviewer to be named |
| Q7 | GH thresholds: Δ_GH, MPI_13B, the engagement condition | Δ_GH = 2 × MPI_13B; MPI_13B = 5% of RB-2's validation return; engagement condition on |
| Q8 | Where does v2 code live: new opt-in modules in `ai_core/rl_training` (13A behaviour pinned by a preservation test), a new file under `ai_core/rl`, or a new package? | Opt-in additions in `ai_core/rl_training`, with a 13A-preservation test |
| Q9 | Keep 13A's MPI rule (5% of RB-2) and Δ_plan rule (2 × MPI)? | Keep |
| Q10 | AC-2b tie tolerance for decisive states | Gap ≥ δ = 0.1 (13A's C-Q δ) |
| Q11 | Seeds T (floor 10), compute cap | T from the power analysis; 48 h before G3-13B |
| Q12 | Phase name and numbering ("13B") | 13B |
| Q13 | Does the shield's RISKY → `SAFE_BASELINE` rule stay fixed, or should No-op be allowed when `SAFE_BASELINE` is already in effect? | Fixed (simplest, auditable) |
