# Phase 19 Specification — Controlled comparative evaluation of the adaptive agent

**Project:** Autonomous Cyber Deception Platform — RL-driven adaptive honeypot (D-211)
**Phase:** 19 (playbook "Run the controlled comparative evaluation")
**Status:** specification written 2026-11-21 under the reconstruction (D-213, D-226). **Specification only: executing Phase 19 is NOT authorized until the owner explicitly says so (D-212).** This replaces the open "Phase 19 path" of D-209. Phase 13A's evaluation (NOT READY) and Phase 13B (closed NOT READY, D-214) are historical. They are not this evaluation, and their spent test sets are never reused.
**Pre-registration:** `docs/phases/PHASE19_PREREGISTRATION.DRAFT.md` (draft; frozen only at gate G19-PR, §6).

---

## 1. Objective

Find out, under controlled and pre-registered conditions against the real honeypot in the isolated lab, whether the RL-driven adaptive honeypot gives better deception outcomes than the playbook's comparison strategies. Report the result honestly in either direction.

## 2. Conditions (playbook step 1, extended)

| Condition | Policy | Mode |
|---|---|---|
| C-STATIC-A | Profile A throughout (stock behaviour, offline network) | act-frozen, `ADAPTIVE_POLICY=static-a` |
| C-STATIC-BEST | The single fixed profile with the best validation outcome, chosen before the test (so the static baseline is not a strawman) | act-frozen, a fixed-profile policy |
| C-RANDOM | Uniform over the permitted set, with the same switch limit | act-frozen, `random` |
| C-RULE | Expert rule `cdp-rule-v2`, frozen in the pre-registration | act-frozen, `rule-v2` |
| C-RL | The Phase 13C bundle (`cdp-adaptive-bundle-v1`), greedy, SHA-256-pinned | act-frozen, `agent` |
| C-RL-ONLINE (secondary) | Starts from the same bundle; keeps learning during the test (playbook step 6 allows an explicit online-learning study) | act-learn |

The same initial Cowrie profile, the same persona scripts and seeds, the same controller policy, the same image digests and the same network configuration apply to every condition. The order is randomized and interleaved in blocks (playbook step 2).

## 3. Population and repetitions

- **Personas:** `cdp-personas-v2`, frozen at Phase 13C, on a **fresh sealed seed set** derived once after G19-PR from an owner nonce of at least 128 bits (the 13A discipline). Each condition gets the identical seed list, giving paired observations.
- **Repetitions:** at least 30 per condition and family (playbook step 2). The final number comes from a pilot power analysis on Phase 13C validation data, recorded in the pre-registration.
- **Human sessions from Kali** (owner; optional): qualitative only, reported separately, never pooled with persona statistics.

## 4. Metrics (playbook step 3; definitions frozen in the pre-registration)

- **Primary outcome:** **intelligence yield per session** = distinct command types + distinct new IoCs + distinct deception-engagement events. It is unweighted, so it does not reuse the reward weights.
- **Secondary outcomes:**
  - dwell time (bounded by D-135), commands and unique commands, intent diversity (labels);
  - early-exit rate after a profile change;
  - inconsistency rate;
  - cumulative reward (`cdp-adaptive-reward-v1`, frozen version);
  - detection latency, inference latency, action-to-effect latency;
  - action acceptance and application rates;
  - containment latency and false containment (Safety Guard, unaffected by the agent).
- **Classifier quality** is reported separately from deception engagement (playbook step 4): per-label precision, recall and F1, micro and macro, on non-TEST lab data only.
- **Safety, which must hold in every condition:** zero outbound connections from Cowrie; zero actions on contained or closed sessions; zero unpermitted actions applied.

## 5. Analysis (playbook steps 5–7)

- **Primary test:** C-RL against each of C-STATIC-A, C-STATIC-BEST, C-RANDOM and C-RULE on the primary outcome. Paired by persona seed, one-sided Wilcoxon signed-rank, Holm correction across the four comparisons, α = 0.05. Effect sizes come with bootstrap 95% CIs.
- **Per-family results** are reported for all families, including the controls. A non-reactive control family showing an "advantage" flags a confound.
- C-RL-ONLINE is reported descriptively, with its learning curve during the test.
- Negative or neutral findings are reported as they are. "RL improves engagement" is claimed only if the pre-registered primary test supports it.
- **Provenance:** seeds, Q-table hash, model hash, image digests, network configuration, persona library hash, scripts and commit.

## 6. Gates

| Gate | Content | Who |
|---|---|---|
| G19-0 | The owner authorizes Phase 19 execution (D-212) | Owner |
| G19-P | Preconditions: Phases 13C and 18 READY; Phase 14 live-verified; fidelity of the families in scope documented | Claude verifies; owner accepts |
| G19-PR | The pre-registration is frozen after the pilot power analysis: SHA-256, reviewer sign-off (OI-R7), owner approval with nonce. Sealed seeds derived once | Reviewer and owner |
| G19-T | One test pass, single use (a second pass is refused by the tooling) | Owner runs the campaign; Claude analyses |

## 7. Acceptance criteria (READY requires all)

1. **AC19-1** The pre-registration is frozen and approved before any test session; no deviation, or every deviation is dated and disclosed.
2. **AC19-2** Every condition ran its full paired seed list, with safety holding in every condition.
3. **AC19-3** The primary analysis is executed exactly as pre-registered; all secondary metrics and per-family results are reported.
4. **AC19-4** Classifier metrics are reported separately, on non-TEST data.
5. **AC19-5** Reproducible evaluation report: test matrix, raw results (git-ignored; aggregates in evidence), summary statistics, analysis, artifact versions and limitations (playbook gate).
6. **AC19-6** `PHASE19_REPORT.md` ends in READY, NOT READY or BLOCKED. READY means the evaluation was valid and complete; it does not require RL to win.

## 8. Owner involvement (when authorized)

Authorization (G19-0); naming the reviewer and approving with a nonce (G19-PR); running or authorizing the persona campaign per condition; optional human sessions; commits and push. Guides are added to `docs/OWNER_TASKS.md` when the phase is authorized.

## 9. Out of scope

New features; changing the agent, reward, state or actions after G19-PR; real-world deployment; Phase 10 TEST data.
