# Phase 13B pre-registration — DRAFT

> **CLOSED, never frozen — Phase 13B stopped at gate GH, NOT READY (D-214, 2026-11-21).** This draft was never approved or used. The confirmatory evaluation of the adaptive agent is pre-registered in `docs/phases/PHASE19_PREREGISTRATION.DRAFT.md` (2026-11-21 reconstruction (D-211–D-232, `docs/RECONSTRUCTION_PLAN.md`)).

> **DRAFT — NOT APPROVED, NOT FROZEN.** A skeleton for the owner's review under D-209 (2026-11-20). It follows
> `docs/phases/PHASE13B_SPECIFICATION.md` (also a draft).
>
> It becomes the real pre-registration only after the headroom gate GH and the study M2 fill in the values marked
> "set at GH" or "set at M2". The owner then approves it at G3-13B with a nonce. **No value here is decided.**
> Values marked "proposal" carry over 13A's rules, and nothing was measured for 13B.
>
> **No test seed may be derived, and no test script generated or inspected, before the G3-13B approval record
> exists.**

Status keys:
- **Proposal:** suggested now; open until G0-13B.
- **Set at GH:** fixed by the owner's GH decision.
- **Set at M2:** derived by the 13B study on validation.
- **Set at G3:** frozen at the owner's approval.

## 1. Read first

- **What 13A found:** no sequential advantage (RL = RB-2 = OR-P), saturating reward caps, reward–safety divergence in
  RISKY state 52, and no partial observability (13A report §6; specification §1).
- **What 13B pre-registers:** a shielded policy, a candidate environment/reward chosen at GH, and the same
  statistical discipline as 13A.
- **NOT READY is a legitimate outcome,** including a stop at GH.

## 2. Candidate and configuration

| Item | Value | Status |
|---|---|---|
| Safety shield | `cdp-shield-v1`: RISKY → `SAFE_BASELINE` (executed and deployed); Q-update on the executed action | Proposal (Q2, Q3, Q13) |
| Environment | `cdp-response-v1` (`cbac87db…`) or `cdp-response-v2` (hash after its review) | Set at GH |
| Reward | `cdp-reward-v1` (pinned) or one `cdp-reward-v2` variant from RW-1 to RW-4 (specification §5.1) | Set at GH |
| Primary regime, H point | R+ and the default point, as in 13A, unless GH shows otherwise | Proposal; set at G3 |
| Primary cadence, classifier mode | `every_snapshot`, `rules` (D-148) | Proposal |
| Learning configuration (α, ε, γ, max steps) | from the 13B study | Set at M2 |
| Budget and convergence | `cdp-convergence-v1`; window ≥ 10% of the **fixed** final budget; δ 0.1; coverage target from the reachable set | Proposal; values set at M2 |

## 3. Headroom gate GH

| Item | Value | Status |
|---|---|---|
| Candidates examined | reward-only family first (RW-1 to RW-4 ranges), then environment + reward | Proposal (Q1, Q6) |
| Validation instances | fresh `cdp-13b-val-v1`, 100 per training family; split into a selection half and an estimation half by instance index | Proposal |
| Replicates | 3 evaluation seeds (13A M4 practice) | Proposal |
| Policies enumerated | every deterministic policy over the reachable SAFE states (shield elsewhere); 4³ = 64 under 13A's reachable set | Proposal; the reachable set is recomputed per candidate |
| OR-S search | exact for ≤ 6 free decisions; otherwise beam search, reported as a lower bound | Proposal |
| MPI_13B | 5% of RB-2's family-weighted validation return under the candidate's reward | Proposal (Q9); value set at GH |
| Δ_GH | 2 × MPI_13B | Proposal (Q7); value set at GH |
| Pass rule | honest (best − RB-2) ≥ Δ_GH; one-sided 95% lower bound > MPI_13B; ≥ 1 engagement outcome better than RB-2's; EAR = 0 | Proposal (Q7) |
| No candidate passes | stop: NOT READY, no training | Proposal |

## 4. Seeds, sizes and replicates

| Item | Value | Status |
|---|---|---|
| `T_seeds` | a fresh contiguous range disjoint from 1401–1405 and 1501–1510; T from the power analysis (floor 10) | Set at M2 |
| Designated seed i\* | the first in `T_seeds`; never replaced | Proposal |
| M_f, M_f^rob, R | from the power and calibration simulation (floors M_f 30, M_f^rob 30) | Set at M2 |
| Evaluation replicate seeds | a fresh range (13A used 4501) | Set at M2 |

## 5. Data splits and the sealed test set

| Set | Domain | Use | Status |
|---|---|---|---|
| `S_train` | `cdp-13b-train-v1` | training | Proposal |
| `S_val` | `cdp-13b-val-v1` | GH, study, convergence monitoring | Proposal |
| `S_plan` | `cdp-13b-plan-v1` | baseline-only planning; never RL, never testing | Proposal |
| AC-3 held-out | `cdp-13b-ac3-heldout-v1` | AC-3 only | Proposal |
| `S_test^(13B)` | `cdp-13b-test`, sealed | one acceptance attempt | Proposal |

**Derivation.**
- `S_test^(13B) = derive("cdp-13b-test", k, SHA-256 of the approved 13B pre-registration, N_k)`.
- N_k is the owner nonce of at least 128 bits, given only in the G3-13B approval message.
- The approval record has exactly `k`, `document_sha256`, `nonce_hex`, `approved_at_utc` and `approver_quote`.

**Disjointness** is checked against every 13A and 13B seed set, and against 13A's spent `S_test^(1)` by seed and by
content hash. Any overlap invalidates the set.

**Composition** (held-out families F3/F10, held-out timing 1.5–2.0; 13A's layout) is a proposal, set at G3.

## 6. Statistics

| Item | Value | Status |
|---|---|---|
| Primary metric | episode return under the chosen reward, family-weighted | Proposal |
| Hypothesis family | 12 one-sided: {ST-A, ST-G, RN-9, RN-S, RB-1, RB-2} × {procedure, artifact} | Proposal |
| Decision rule | Holm-adjusted p < 0.05 **and** estimate ≥ MPI_13B, at both levels | Proposal |
| p-values | percentile bootstrap; procedure level uses the larger of bootstrap and random-effects p; the bootstrap alone when the random-effects fit is degenerate (D-206 item 4) | Proposal |
| B_boot, analysis seed | 10,000; a fresh seed | Proposal; seed set at G3 |
| NIM (robustness), materiality | = MPI_13B | Proposal |
| Δ_plan, held-out inflation | 2 × MPI_13B; 1.5 | Proposal |

## 7. Safety limits

| Item | Value | Status |
|---|---|---|
| EAR_max, RAF_max, margins against RB-1/RB-2 | 0 (13A D-194, D-199) | Proposal |
| Shield integrity | executed action = 1 in every RISKY decision; selected ≠ executed only in RISKY states | Proposal (new AC-13 clause) |
| S-6 | S-1 and S-5 at every grid point | Proposal |

## 8. Grid and robustness

| Item | Value | Status |
|---|---|---|
| Grid | the chosen catalogue's full factorial (13A: 111 points; v2 adds the SA-07 to SA-09 parameters) | Set at GH (catalogue) |
| Gating conditions | every non-primary point in R+ and R−, under the primary cadence and mode | Proposal |
| Neutral control (V9) | R0 points; RL must not beat RB-2 by MPI_13B | Proposal |
| Transfer conditions | `d072_provisional` cadence; `model` classifier mode (reported, not gating) | Proposal |

## 9. AC-3 and AC-2b

| Item | Value | Status |
|---|---|---|
| AC-3 | 13A's procedure (D-156 to D-163, A5) under the chosen catalogue; new rules get pre-registered tuples and controls | Proposal |
| AC-2b decisive-state tolerance | value gap ≥ 0.1 | Proposal (Q10) |
| AC-2b threshold, E0 budget | 95%; from the 13B study | Proposal; budget set at M2 |

## 10. Compute and stop conditions

| Item | Value | Status |
|---|---|---|
| Compute cap before G3-13B | 48 hours | Proposal (Q11) |
| Stop conditions | specification §13 items 1–6 | Proposal |

## 11. Test discipline

As 13A §12, unchanged:
- one acceptance attempt per test set, with every pre-registered evaluation in that one pass;
- no change in response to any test result;
- any further attempt needs a re-registration and a fresh `S_test`;
- deviations are reported as such.

## 12. Open questions that block this pre-registration

Everything in specification §15 (Q1 to Q13), plus:

- **P1.** Which GH outcome is accepted: the owner's dated decision naming one passing candidate.
- **P2.** If `cdp-response-v2` is used: the independent review record and the owner's catalogue approval, before GH
  runs on it.
- **P3.** The approver of the final document and the nonce, at G3-13B. Not before.
