# Phase 13A — Proposed Decisions (RT-01 to RT-14)

**Status: PROPOSED — NOT APPROVED. None of these entries is approved, and none has been added to `docs/DECISIONS.md`.**
Drafted 2026-11-17 from the read-only RL audit of 2026-11-17 and `docs/phases/PHASE13A_RL_TRAINING_SPECIFICATION.md`.
**Revision 4 (2026-11-17):** amended after the independent verification of revision 3, alongside spec revision 4. RT-02, RT-04, RT-06, RT-10, RT-11 and RT-13 changed; RT-01, RT-03, RT-05, RT-07, RT-08, RT-09, RT-12 and RT-14 are unchanged. Revision history and the owner approval checklist are in sections D and E.

On approval, each accepted proposal becomes a dated entry in `docs/DECISIONS.md` §10, numbered from **D-136** (the register's last entry is D-135), in the register's format (§9: ID, old value, new value, reason/evidence, affected components, migration impact, approver). The owner may approve, amend or reject each proposal separately. Approval of the specification does not start implementation; that needs a separate explicit authorization (gate G0).

RT-01 to RT-10 are the ten topics the owner requested. RT-11 to RT-14 are additional decisions the specification depends on.

---

## A. Approved decisions this phase relies on (unchanged)

| Approved | Content used by 13A |
|---|---|
| D-026, D-027, D-029 | Tabular Q-learning, ε-greedy selection with the Bellman update; containment outside the action space |
| D-028 | α 0.1, γ 0.9 as the **approved baseline / experimental** values ("test parameter ranges and document results") |
| D-102 (as amended by D-110) | `cdp-state-v1` encoding; 144 × 9 table initialised to 0.0; random tie-breaking; seeded agent RNG; ε constant *in Phase 11* |
| D-110 | All nine actions available in every state; no masking; a controller rejection is an execution result |
| D-104 | `cdp-qtable` v1 file format; loading never repairs |
| D-111 to D-127 | `cdp-reward-v1`, its values and bounds; C0 as the baseline configuration (D-127); IoC unavailable (D-125); scripted safety trigger (D-124); P_action 2 for rejected, failed or expired actions (D-122); closing-snapshot decision pays 0 (D-123) |
| D-129, D-130, D-131 | Bound profiles `SAFE_BASELINE`, `PROFILE_A`, `PROFILE_G` and their definitions; closed-session results |
| D-135 | Cowrie session limits: idle 180 s; `interactive_timeout` 1,200 s acts as a hard limit after login |
| D-071, D-072 | Phase 10 data split; provisional, not activated, classification cadence |
| D-077, D-083 to D-094 | Raw attacker text stays in git-ignored `private/` directories; the sealed TEST set and its authorization chain |
| D-032, D-033 | Independent Safety Guard; containment triggers still **Open** |

## B. Approved decisions that specific proposals would amend (only if approved)

| Approved | Amended by | Nature |
|---|---|---|
| D-102 "ε is constant (no decay schedule in Phase 11)" | RT-11 | Allows ε and α schedules **for 13A training runs only**; the Phase 11 code and defaults are unchanged |
| D-108 / D-112 condition 5 "scripts never react to actions, and there is no attacker-response model" | RT-03, RT-04 | Adds a separate closed-loop environment (E1) in new code; the Phase 11/12 simulator and its evidence are unchanged |
| Playbook roadmap (no RL training phase) | RT-01 | Inserts Phase 13A and milestone M8A without renumbering anything |

---

## RT-01 — Training phase numbering and placement

- **Current state:** the playbook defines Phases 0–20. Phase 14 is the Safety Guard and firewall, and Phase 19 freezes "the trained Q-table" (19.6), but no phase trains it. No project document references Phase 14 or later.
- **Proposal:**
  - Insert **Phase 13A — Offline Reinforcement Learning Training, Policy Optimization, and Evaluation** after Phase 13 and before Phase 14, with a new milestone **M8A — Trained policy validated** between M8 and M9.
  - Phases 14–20 and milestones M0–M12 keep their numbers and content.
  - 13A depends on Phases 7 and 10–13. It has no dependency on Phase 14 in either direction (D-032).
  - Phase 18 (deploying the bundle) and Phase 19 (the RL condition) depend on the 13A bundle.
  - A **revalidation gate** re-runs 13A before Phase 19 if any input listed in spec §3.4 has changed.
  - Files use the `PHASE13A_`, `phase13a_` and `scripts/phase13a/` prefixes.
- **Alternatives:**
  1. Renumber to Phase 14 and shift 14–20 (rejected: breaks existing commitments).
  2. Phase 18A just before evaluation (rejected: leaves Phases 15–18 without a validated artifact; the revalidation gate captures its benefit).
  3. Train inside Phase 19 (rejected: mixes model selection with evaluation).
- **Rationale:** it keeps commitments and history intact, delivers the table before Phase 18 and 19 need it, and makes the dependencies explicit.
- **Affected:** roadmap documentation only. No code, and no historical document edited.
- **Migration:** none.

## RT-02 — Action-support semantics in training and evaluation

- **Current state:** the simulator treats all eight profile actions as applicable, with uniform reject/fail rates defaulting to 0. Phase 13 binds only `SAFE_BASELINE`, `PROFILE_A` and `PROFILE_G` (D-130); B–F are rejected with `profile_unsupported`.
- **Proposal, part A: training.**
  - The existing nine-action `QLearningAgent` is unchanged: `cdp-actions-v1`, 144 × 9 table, ε-greedy over nine, bootstrap over nine (D-102, D-110).
  - **B–F may be selected during training,** by exploration or exploitation; there is no masking.
  - **Support model `cdp-support-v1`, applied in precedence order** (spec §8.1):
    1. **Closing-snapshot decision**, for every action: **no outcome**, reward 0, terminal (D-123). Session closure takes precedence over profile support, so the support table is not consulted.
    2. *(Sensitivity only; rate 0 by default)* request expiry for actions 1–8: `expired`/`request_expired`, P_action 2.
    3. No-op: `applied`.
    4. Actions 3–7: `rejected`/`profile_unsupported`, profile preserved, P_action 2.
    5. Actions 1, 2, 8: `applied`, or `failed` at a sensitivity failure rate (expiry is rule 2).
  - **Live result codes:**
    - `session_closed` (Phase 7 reports the session closed) and `session_not_found` (the extension no longer holds it) both have status `expired`, and both are represented as the closing-snapshot decision: no outcome, reward 0 (D-131).
    - `expired`/`request_expired` is a non-applied outcome with P_action 2 (D-131).
    - The live controller checks request age first, then session status, both before profile support. So a B–F request on an ended session yields `request_expired` (if too old), `session_closed` or `session_not_found`, never `profile_unsupported`. On the closing-snapshot decision the reward bridge returns no outcome whatever the controller reports (D-123).
    - A live `expired` No-op cannot be represented by the Phase 12 reward (D-122), so the simulator never draws it. This is a documented simulation–live difference.
  - **The existing rejection penalty is kept:** P_action 2 (D-122), with the reward unchanged.
  - **Full-state reward identity.** In the full simulation state (decision state, reward ledger, effective profile and pending change, persona state, step index), compare B–F (non-applied) with No-op:
    - the resulting profile is identical;
    - the next full state is identical except the ledger's running totals;
    - the reward differs by **2 on non-closing decisions** and **0 on closing decisions**;
    - the continuation value differs by 2 · 1[non-closing].

    Tests use an absolute tolerance of **1 × 10⁻⁹**, because floating-point summation differs by up to about 4.4 × 10⁻¹⁶. The verification of revision 2 checked this against `compute_reward` over 2,031,840 transition pairs.
  - **No claim for the 144-state learner.** The agent's Q̂(s, a) averages its own bootstrapped targets, r + γ · max Q̂(s′, ·), over hidden state (profile, budgets, pending change, persona state, closing or not), under action-specific, policy-dependent sampling distributions (spec §8.1 gives the exact form). B–F are sampled mostly by exploration, and No-op mostly while greedy. So **Q̂(s, B–F) is not guaranteed to be below Q̂(s, No-op), and the nine-action and supported-action maxima need not coincide.** The claims "Q\*(s, B–F) = Q\*(s, No-op) − 2 for every 144-state observation" and "the maxima converge" are withdrawn.
  - **Personas cannot observe controller outcomes** (outcome, result code, requested action). They react only to the response classes of their own commands (spec §7.4 item 3).
  - **Delayed profile changes: `cdp-apply-timing-v1`** (spec §7.4 item 2). The semantics are fixed; only the delay d is an H parameter, default 0.
    - An applied change to a new target T creates a pending change that takes effect immediately before the (d+1)-th subsequent command, counting across steps.
    - Re-applying the pending target does not reset it. Applying the current effective profile discards it. A different applied target replaces it.
    - No-op, `rejected`, `failed`, `expired` and closing decisions **never affect** a pending change.
    - Session end discards it.
    - The reward ledger's profile still changes at the decision (Phase 12, unchanged).
  - **Random-stream requirement:**
    - In the new runner, outcome and reaction draws come from per-(episode, step) generators, and deterministic outcomes consume no draw, so an action never shifts any other random number.
    - Compat mode, which reuses the Phase 12 sequential outcome stream, makes no paired-roll-out claim, except at zero reject and fail rates as verified by a test.
  - **Unsupported bootstrapping is a reported diagnostic.** The share of updates whose nine-action maximum is attained by 3–7, and the distribution of Q̂(s, B–F) − Q̂(s, No-op), are reported against a pre-registered diagnostic ceiling. Neither a decline nor staying under the ceiling is an acceptance or convergence condition.
  - The supported set is restated in `ai_core/rl_training/`, which cannot import `controller`. A test asserts it equals `controller.cowrie_http_adapter.BOUND_PROFILES` and D-130.
  - "Full support" runs are allowed only as labelled counterfactual sensitivity analyses and never produce a deployable artifact.
- **Proposal, part B: deployment.**
  - The frozen **policy table selects only actions 0, 1, 2 and 8**. No unsupported action may be deployed, the validator rejects any other entry, and the frozen-evaluation unsupported-action rate must be 0.
  - **Relationship to D-110.** D-110 governs the *learning agent's* action space in training, and it is unchanged. The restriction applies to a different object: the deterministic policy table derived after training and used without learning. It is not per-state masking in the learning sense: the agent never sees it, the Q-table keeps nine columns, and the update is unchanged.
    - In the full state, an unsupported action is never better than No-op. The 144-state learner's estimates are not guaranteed to respect that, so the restriction is what guarantees that no stale or aliased B–F value is ever deployed.
    - **No claim is made that the Q-learning action space has changed.**
- **Tests** (spec §8.3):
  - **T-RT02-1:**
    - (a) enumerated full-state property test: closing difference 0; non-closing difference 2 within 1 × 10⁻⁹; ledgers equal except running totals; error symmetry; no outcome accepted on a closing decision;
    - (b) paired common-random-number roll-outs with identical subsequent observations and the expected return difference;
    - (c) learner-level Q̂ differences as **diagnostics only**;
    - (d) the random-stream requirement.
  - **T-RT02-2:** unsupported bootstrapping (target uses the max over nine; flag logged; replay check; no decline asserted).
  - **T-RT02-3:** training selection unchanged.
  - **T-RT02-4:** policy-table validation.
  - **T-RT02-5:** support-set source.
  - **T-RT02-6:** delayed-change semantics.
- **Alternatives:**
  1. Mask B–F in selection (rejected: contradicts D-110 and changes the algorithm).
  2. Drop B–F from the registry (rejected: changes `cdp-actions-v1`).
- **Rationale:** training mirrors what the real controller does, the existing penalty teaches avoidance without any algorithm change, the full-state identity is exact where it holds, and deployment can never issue an unsupported action whatever the learner's estimates.
- **Affected:** new `ai_core/rl_training/` only.
- **Migration:** none. When more profiles are bound later, `cdp-support-v2` plus revalidation.

## RT-03 — Open-loop versus closed-loop simulation

- **Current state:** D-108 and D-112 condition 5 say scripts are open-loop and there is no attacker-response model. In that setting the best policy is the myopic reward table and γ has no effect (audit F4, F5).
- **Proposal:** three environments, all in new code; the Phase 11/12 simulator is untouched.
  - **E0 (open-loop + `cdp-support-v1`)** is a *learning-correctness* test only.
  - **E1 (closed-loop)** has a mechanical layer of empirically supported system behaviour and a reaction layer of synthetic and hypothetical persona rules (RT-04). It is used for training, the study and the usefulness test.
  - **E2 (lab replay)** is a realism and decision audit only.
  - Every E1 element is labelled **E** (empirically supported), **S** (synthetic assumption) or **H** (hypothetical dynamics).
  - **E1 results demonstrate performance under the declared simulation assumptions, not real-world attacker effectiveness.** Every E1 statement names the catalogue hash, regime and grid point.
  - A **circularity guard** applies (kept): the reaction layer reads only command response classes, never the reward, the alignment, risk or overhead tables, state features or action IDs. *(G2 amendment A2, approved 2026-11-18, D-161: the per-step inputs are the persona's own command, its response class, the persona's own state and a dedicated `reaction`-stream draw; see spec §7.4 item 3.)*
  - **Strengthened E1 validation** (detailed in RT-04): independent catalogue review; neutral, adverse and favourable response regimes; full-grid sensitivity; the neutral negative control; the AC-3 statistical test (spec §17.1).
- **Alternatives:**
  1. Stay open-loop and accept a contextual bandit, whose outcome is RB-2 (an owner option; then RL training adds nothing over the rule).
  2. A learned attacker model from data (rejected: no attacker-response data exists; the 31 lab sessions are owner test traffic).
- **Rationale:** sequential value can be tested only if actions affect later observations. Separating E from S and H prevents assumptions from being reported as findings.
- **Affected:** amends D-112 condition 5 for the new E1 environment only.
- **Migration:** none for existing code and evidence.

## RT-04 — Synthetic attacker-response assumptions

- **Current state:** no attacker-response assumptions exist (D-112 condition 5).
- **Proposal:**
  - A versioned assumption catalogue **`cdp-response-v1`** (`docs/RL_RESPONSE_MODEL.md`). Each entry has: an ID (`SA-nn` synthetic, `HD-nn` hypothetical), the families it applies to, its trigger (response class `stock` | `egress_not_found` | `template`), its effect (next downloader, skip, retry k, abort = session close, continue), its rationale, its source category, its default and, for H entries, a sensitivity range.
  - **Mechanical facts (E)** come only from D-130, the Phase 13 lab evidence and D-135. Personas cannot observe controller outcomes; they react only to the response classes of their own commands (RT-02).
  - **Response regimes:**
    - **R0 neutral:** no reaction; it reproduces E0 and serves as the negative control, where RL must not beat RB-2 by MPI.
    - **R− adverse:** failures and templates shorten or abort sessions, i.e. deception is detected.
    - **R+ favourable:** retries and further exploration.

    Results are reported for all three. The primary regime (R− or R+) is pre-registered at G3. **All final policies are trained once, under the primary configuration: primary regime, H-point, cadence and classifier mode**, and the primary acceptance test is evaluated there. Every other regime and grid point is evaluation-only robustness (RT-10). The secondary cadence and classifier mode are evaluation-only, reported transfer conditions (RT-13).
  - **Full assumption grid:** the full factorial of every H parameter's pre-registered levels (at least low, default and high) × the three regimes. The H parameters include the application delay d of `cdp-apply-timing-v1` (default 0; RT-02). Sensitivity analysis covers every grid point, with per-condition sample sizes and multiplicity as RT-10 specifies. A reduced design needs the owner's approval at G3, and the grid is never trimmed after results are seen.
  - **Independent review:** a reviewer named by the owner, who is neither the catalogue's author nor the implementing session, reviews the rules, categories, regimes, grid and circularity guard. The review record is `docs/phases/PHASE13A_RESPONSE_CATALOGUE_REVIEW.md`, with every finding resolved or explicitly accepted by the owner.
  - **Validation:**
    - V1 mechanical conformance;
    - V2 null-reaction equivalence with E0;
    - V3 circularity guard;
    - V4 per-transition traceability of fired rules;
    - V5 replay of lab sessions with recorded profile timelines (mechanical layer only);
    - V6 sensitivity over the **full** pre-registered grid in all regimes;
    - V7 an explicit statement that no reaction rule is empirically validated;
    - V8 independent review complete, with the reviewed catalogue hash equal to the final-run hash;
    - V9 the neutral control holds.
  - **Gate G2** requires the review record **and** owner approval of the catalogue, regimes and grid before final runs.
  - Every report and manifest names the catalogue hash, regime and grid point.
- **Alternatives:** unlabelled scripted reactions (rejected: indistinguishable from findings).
- **Rationale:** makes every assumption reviewable, versioned and testable for sensitivity.
- **Affected:** new docs and code.
- **Migration:** a catalogue change means a new version and revalidation.

## RT-05 — State representation and partial observability (hidden active profile and budget state)

- **Current state:** the reward's `profile_after` depends on the ledger's hidden `profile_before` for No-op, rejected (3–7) and failed or expired outcomes. The episode budgets are also history-dependent. Neither is in `cdp-state-v1`. In the C0 log, the No-op alignment term varied with the hidden profile in 9 of 13 states.
- **Proposal:**
  - Keep `cdp-state-v1` (144 states, D-102) and all reward values unchanged, and document the problem as partially observable with two hidden components:
    - **H_p:** the active profile (A, S or G);
    - **H_b:** the reward-budget state (alignment, novelty and engagement caps exhausted or not: 8 combinations).
  - Measure both, **individually and combined**:
    - log `profile_before`, `profile_after` and budget state per transition;
    - compute per-state aliasing indicators separately for H_p and H_b (spec §9);
    - train **diagnostic, non-deployable** learners L_p (144 × 3), L_b (144 × 8) and L_pb (144 × 24) on identical episodes, evaluated frozen on the same held-out episodes;
    - report Δ_p, Δ_b, Δ_pb and the interaction Δ_pb − Δ_p − Δ_b with clustered CIs, per regime, plus each learner's coverage.
  - **The diagnostic learners are not a solution for the deployed agent's partial observability.** They only measure the value of the hidden information. They are never saved as `cdp-qtable`, never deployed, and never authorize a state change.
  - The **materiality threshold is an absolute value in reward units**, derived from validation data and frozen at G3 before any test access (proposed: equal to the MPI of RT-10). It is never derived from held-out test returns. If any Δ exceeds it, the report records the evidence and may raise a **separate** proposal for a future phase, for example `cdp-state-v2` using the controller-reported profile. Nothing is changed automatically.
- **Alternatives:**
  1. Add the profile to the state now (rejected: changes the approved 144-state space without approval).
  2. Change the No-op reward semantics (rejected: changes D-113/D-111 values).
- **Rationale:** quantifies the effect before anyone proposes changing an approved contract.
- **Affected:** analysis code only.
- **Migration:** none.

## RT-06 — Training, validation and test scenario splits; leakage prevention

- **Current state:** the 8 Phase 12 scripts serve as both training and evaluation, with identical jitter (audit F9).
- **Proposal:**
  - Parameterized synthetic persona families `cdp-personas-v1` (F1–F10, spec §10.1).
  - Disjoint generator seed sets `S_train`, `S_val`, `S_plan` (planning only: baseline policies, never RL, never testing) and `S_test`, and agent seeds `T_seeds` (count set by power and calibration, floor 10) disjoint from all of them.
  - **At least two held-out families** (proposed: F3 and F10) and one held-out timing range appear only in test.
  - Content hashes for every generated script, with zero overlap across splits (checked).
  - **Sealed, single-use test sets.**
    - `S_test^(k)` is derived deterministically from the SHA-256 of the approved (re-)registration document **and an owner nonce N_k**: at least 128 random bits that the owner generates at approval, gives only in the approval message, and that is recorded verbatim in the approval record. N_k is never part of the document being approved. The document's hash exists before approval, so without N_k anyone could compute the seeds early. With it, no one except the owner can compute them before approval. k = 1 is `S_test`.
    - No test seed or script may be derived, generated or inspected before the approval record containing N_k exists.
    - The scripts are generated once and their hashes are committed in a sealed manifest before any evaluation.
    - Each set is checked as disjoint from every seed set and script ever used.
    - Each set supports exactly one acceptance attempt, with an access log.
    - **A revalidation or any further acceptance attempt requires a re-registration and a fresh `S_test^(k)`. The original `S_test` is never reused for acceptance.**
  - The **Phase 10 TEST partition is excluded in full**, plus any text duplicate of a TEST session (D-087 rule).
  - The 31 closed lab sessions are **evaluation-only replay** (E2), from a read-only copy, never training data.
  - The 8 Phase 12 scenarios remain a regression and compatibility set only.
- **Alternatives:** random splits of a single fixed script set (rejected: too few scripts, so leakage is unavoidable).
- **Rationale:** gives independent held-out evaluation and generalization tests, and protects the sealed Phase 10 work.
- **Affected:** new code and data generation.
- **Migration:** none.

## RT-07 — Behaviour in unvisited and uncovered states, and hard safety acceptance

- **Current state:** 128 of 144 rows are all zero after Phase 12 runs. `select_action` would pick uniformly among nine actions, unsupported ones included, and `greedy_action` would pick action 0 by lowest ID.
- **Proposal (fallback kept as reviewed):**
  - The deployed decision function is a 144-entry **policy table** derived deterministically from the final Q-table and visit counts.
  - **Covered state** (proposed: ≥ 100 visits, and each supported action ≥ 30 times): the greedy action among supported actions {0, 1, 2, 8}. Ties prefer the fallback action, otherwise the lowest ID. A state whose overall greedy action is unsupported is recorded as an anomaly; its entry is still supported.
  - **Uncovered or unreachable state:** fallback **`cdp-fallback-v1`**: `SAFE_BASELINE` (1) if behavioural risk is RISKY, otherwise No-op (0).
  - Each entry records the deployed action, its source (`learned` | `fallback`), visits, Q-row and margin.
  - This is a frozen deployment rule, not masking (D-110 unchanged).
- **Safety is a hard acceptance condition** (spec §13.2, AC-13). It is evaluated before any reward comparison, and **a higher reward never compensates for a safety failure**: no combined score, and safety-first hyperparameter selection and verdict.
  - **S-1:** the egress-available-under-RISKY rate (EAR) is ≤ a pre-registered absolute ceiling **EAR_max** (owner-set at G3), tested on the upper 95% CI bound.
  - **S-2:** EAR is non-inferior to **RB-1 and RB-2**, which choose `SAFE_BASELINE` in every RISKY state, under identical outcome draws.
  - **S-3:** risky-action frequency (RAF) ≤ RAF_max, and non-inferior to RB-1 and RB-2.
  - **S-4:** reward after any safety trigger is 0.
  - **S-5:** zero unsupported deployed actions.
  - **S-6:** S-1 and S-5 hold at every point of the full grid.
- **Outcome handling:**
  - `rejected`, `failed` and `expired` preserve the profile in effect, pay P_action 2 (D-122), and are never retried or escalated within a decision.
  - A closed-session decision has no outcome (D-123, D-131).
  - Fallback failure preserves the profile, is logged (`fallback_failure`) and counted in EAR; the next RISKY decision requests `SAFE_BASELINE` again.
- **Missing, corrupt or invalid policy table:** fail closed. The validator rejects the bundle, no table is used (never a checkpoint, the Phase 11 table or a raw Q-table, and never repaired), `cdp-fallback-v1` runs for every state, and the mode `policy_unavailable:<cause>` is reported.
- **Tests:**
  - T-S1 all 144 states;
  - T-S2 every state × profile × action × outcome (`applied`, `rejected`, `failed`, `expired`, closed);
  - T-S3 fallback failure;
  - T-S4 fail-closed for each validator failure cause;
  - T-S5 no compensation in the verdict and selection functions.
- **Alternatives:**
  1. Always No-op in uncovered states (simpler, but leaves egress tools available under RISKY).
  2. RB-2 in uncovered states (uses the reward table as policy).
  3. Raw greedy (rejected: zeros lead to random or unsupported choices).
- **Rationale:** deterministic, supported-only, conservative under risk, and consistent with SAFE_BASELINE's purpose.
- **Affected:** artifact definition. A later live integration must use the policy table.
- **Migration:** none now.

## RT-08 — Deployment exploration setting (ε = 0)

- **Current state:** the `cdp-qtable` file stores the training params (ε 0.1 in the Phase 11 table). Loading a table with its stored params would explore live.
- **Proposal:**
  - Every deployable bundle has ε = 0.0 in both `qtable.json` params and `deployment.json` (`learning: false`).
  - An artifact validator rejects any other value.
  - Training checkpoints carry `"deployable": false`, live only under git-ignored `reports/phase13a/`, and are never copied to `artifacts/` or `data/app/state/`.
  - **Binding on later phases:** the live integration (Phase 15/18) must make decisions through the validated policy table and the reference decision function, including its fail-closed mode (RT-07), configured from `deployment.json`. It must never use a checkpoint or a table's stored params.
  - Live learning is out of scope until a separate decision.
- **Alternatives:** rely on the loader setting ε (rejected: there is no guard against using the training value by mistake).
- **Rationale:** protects against the training exploration rate being used live.
- **Affected:** artifact format (new files only); later integration phases.
- **Migration:** none.

## RT-09 — Training provenance and checkpoint requirements

- **Current state:** the table file has no training provenance, the RNG state isn't saved, episode numbering restarts on resume, and a reused reward ledger raises (audit F11).
- **Proposal:**
  - A versioned configuration (`cdp-train-config-v1`) identified by `config_sha256`.
  - A global episode index; per-episode environment generators derived from (master seed, stream, episode index); the agent RNG state saved in every checkpoint.
  - Checkpoints only at episode boundaries (`qtable.json`, `state.json`, `metrics.json`, `SHA256SUMS`). Restore refuses any mismatch (checksums, config, code hashes, encoding, registry) and never repairs.
  - **Resume equality** is required: an interrupted and resumed run equals an uninterrupted one.
  - A manifest with:
    - git commit and clean flag (dirty runs are ineligible for the final bundle);
    - SHA-256 of all source files used;
    - environment details;
    - encoding, registry, reward, support, response, scenario and classification-cache versions and hashes;
    - seeds, checkpoints and log hashes.
  - Run directories under git-ignored `reports/phase13a/runs/`. The frozen bundle is committed under **`artifacts/rl/<policy_id>/`** (proposed; alternative `docs/phases/evidence/phase13a_policy/`), with `SHA256SUMS`.
  - **Compatibility anchor:** compat mode must reproduce Phase 12 C0 seed 20261116 (table `b3adf597…`).
- **Alternatives:** extend the `cdp-qtable` format with provenance fields (rejected: changes a pinned Phase 11 contract, D-104).
- **Rationale:** exact reproducibility and an auditable link between the artifact and its inputs.
- **Affected:** new code and directories.
- **Migration:** none.

## RT-10 — Acceptance criteria for a trained policy

- **Current state:** no criterion exists for a trained policy. Phase 12 deliberately had no pass/fail threshold (D-127).
- **Proposal:** adopt spec §17 **AC-1 to AC-16** and the §18 verdict and diagnosis rules. In particular:
  - correct updates, including the compat anchor and E0 agreement with RB-2;
  - meaningful E1 transitions, by the AC-3 procedure (spec §17.1):
    - null hypothesis of identical next-snapshot distributions under two supported actions;
    - controlled paired sampling with the scenario instance as unit;
    - paired permutation test with TV as the statistic and Holm correction;
    - bias-corrected TV ≥ 0.1 with CI lower bound > 0;
    - n planned for ≥ 80% power at **TV_plan > 0.1** (proposed 0.2), floor 400;
    - exact-identity negative controls (TV = 0 exactly);
    - statistical calibration controls at nominal α = 0.05 with a binomial bound (≤ 3 rejections of 20);
  - action compatibility (AC-4), including the full-state identity, the paired roll-outs, delayed-change semantics and policy-table validation;
  - **an independent, sealed, single-use held-out test.** Every acceptance attempt, including a revalidation, uses a fresh sealed `S_test^(k)`, and the original `S_test` is never reused;
  - **usefulness, with RB-2 as the principal comparator (AC-6, primary acceptance test):**
    - **Family:** 12 one-sided hypotheses, 6 comparators (ST-A, ST-G, RN-9, RN-S, RB-1, RB-2) × 2 estimands (procedure level across seeds; artifact level for the designated seed).
    - **Decision:** Holm on one-sided bootstrap p-values (at the procedure level, the more conservative of the bootstrap and crossed random-effects p-values), and the point estimate ≥ **MPI**. Superiority is required for all 12. Intervals: Bonferroni-level simultaneous one-sided bounds (1 − 0.05/12) plus labelled unadjusted intervals; no "Holm-adjusted CI" is used.
    - **MPI:** an **absolute value in reward units**, proposed as 5% of RB-2's mean **validation** return under the primary conditions, computed at M4 and **frozen at G3 before any test access**. It is never derived from or revised after test results. The materiality threshold of RT-05 is likewise absolute and frozen at G3.
    - **Power:** simulated for the planned design (crossed seeds × scenarios × replicates, equal family weights, both estimands, Holm, MPI condition) at a **planning effect Δ_plan > MPI** (proposed 2 × MPI). There is no claim of 80% power at MPI. Held-out families are included through baseline-only runs on a separate planning seed set `S_plan`, with a pre-registered variance inflation (proposed 1.5).
    - **Sample sizes:** T, M_f and R are set by the power and small-seed calibration analysis. T ≥ 10 and M_f ≥ 30 are floors only. BCa intervals are descriptive; if simulated coverage at the planned T is below 93%, T is increased.
    - **Statistics:** the experimental unit is the (training seed, held-out scenario) cell; replicates are averaged and never counted as independent attacker observations; equal family weighting; crossed (pigeonhole) bootstrap; effect sizes with CIs. Significance alone is never sufficient.
    - **Training configuration:** all policies are trained once, under the pre-registered primary configuration (primary regime, H-point, cadence and classifier mode), and the primary test is evaluated under that same configuration. The designated seed is never replaced, including when it fails safety.
  - **robustness, separate from primary acceptance (AC-16):**
    - non-inferiority to RB-2 by an absolute margin NIM (proposed = MPI) at every non-primary grid point and regime, under the primary cadence and classifier mode;
    - the secondary cadence and secondary classifier mode are **reported transfer conditions** (effect sizes and CIs, no pass/fail): policies are not trained under them, and switching to either in deployment requires re-training and revalidation;
    - an intersection–union rule (each condition at one-sided α = 0.05);
    - per-condition sample sizes planned for ≥ 80% probability that all pass at zero true difference;
    - a reduced grid only with owner approval at G3;
    - the neutral control (R0) must show RL does **not** beat RB-2 by MPI;
  - convergence on all five dimensions, and cross-seed stability;
  - ≥ 95% coverage of reachable states;
  - fallback and fail-closed handling;
  - **hard safety (AC-13)**;
  - classifier compatibility (AC-14);
  - assumption governance (AC-15);
  - a validated ε = 0 bundle with reproducible provenance;
  - **no new regressions**, with known pre-existing failures (currently the Phase 9 latency test, 25.2–38.0 ms against a 25 ms target, also failing on the untouched `e16f22f` tree) documented and compared against an untouched base tree, never weakened (AC-12, spec §17.2).

  Thresholds marked † are fixed at pre-registration (gate G3). **NOT READY is a legitimate outcome:** if RL ties RB-2, the owner decides by a dated decision what Phase 19's adaptive condition is. The phase never forces READY.
  - The report must classify any shortfall by the spec §18.2 diagnosis matrix: lack of sequential advantage in the environment, limitations of the reward function, partial observability, assumption sensitivity, or failure of the learning process.
  - The report **does not automatically recommend** changing the reward, state space or algorithm.
- **Alternatives:** descriptive-only reporting as in Phase 12 (rejected: Phase 19 needs a validated artifact).
- **Rationale:** objective, pre-registered criteria tied to the owner's requirement that the policy show useful performance rather than reproduce the reward table, with thresholds fixed before any test access.
- **Affected:** the 13A report.
- **Migration:** none.

---

## Additional proposals

## RT-11 — Hyperparameter schedules and selection

- **Current state:** D-028 gives α 0.1 and γ 0.9 as a baseline "to test experimentally". D-102 fixes ε as constant in Phase 11.
- **Proposal:**
  - For 13A training runs only, allow:
    - α constant {0.05, 0.1, 0.2} or visit-count α = 1/(1+N(s,a))^ω, ω ∈ {0.6, 0.8};
    - ε constant 0.1 or decaying from {1.0, 0.3} to {0.01, 0.05} over a fraction {0.5, 0.8} of the budget;
    - γ ∈ {0, 0.5, 0.9}.
  - Selection on the **validation split only**:
    1. exclude any configuration failing a safety condition (no reward compensation);
    2. exclude any that is not converged;
    3. choose the best mean validation return;
    4. ties go to the simpler or baseline values.
  - **Convergence requires separate evidence on five dimensions,** all at the same final checkpoint (spec §11.4):
    - **C-Q, Q-value stability:** \|ΔQ\| < δ (decaying α) or checkpoint-averaged Q (constant α). The unsupported-bootstrap share is reported alongside as a **diagnostic** against its ceiling, not as part of the criterion (RT-02);
    - **C-P, policy stability;**
    - **C-C, state-action coverage;**
    - **C-V, validation performance:** plateau, better than RN-S, and non-inferior to RB-2;
    - **C-S, safety.**

    **A stable Q-table with inadequate coverage, poor policy performance or a safety failure is not converged.** It is reported as "stable but not converged".
  - The episode budget is derived from pilot convergence × a pre-registered safety factor (proposed 2), under a wall-clock cap. **No fixed episode count.**
  - The table is always initialised to 0.0 (no optimistic initialization).
  - **Seeds:** the number of final training seeds is set by the power and calibration analysis of RT-10 (floor 10). The designated seed i\* (the first in `T_seeds`) is never replaced, including when it fails safety or underperforms.
  - **Training configuration:** the study and the final training use the primary regime, H-point, cadence and classifier mode (RT-04, RT-13). Policies are trained once.
  - Schedules are implemented by replacing `agent.params` between episodes or updates, without changing the agent.
- **Alternatives:** keep the baseline only (rejected: the audit showed constant α and ε track noise).
- **Affected:** new code; amends D-102's constant-ε statement for 13A runs only.
- **Migration:** none.

## RT-12 — Code placement, pinned files and the agent-state interface

- **Current state:** ten `ai_core/rl/*.py` files and nine test files are SHA-pinned (`tests/integration/test_controller_pipeline.py`). `ai_core` must never import `controller`.
- **Proposal:**
  - New package `ai_core/rl_training/`: standard library only; imports `ai_core.rl`, `ai_core.observations` and `ai_core.sessions.fullsession`; never `ai_core.classifier` or `controller`; banned-word guard applies.
  - Scripts in `scripts/phase13a/`; the router-cache builder runs outside `ai_core`, in the torch-free `.venv` for the `rules` variant and in `.venv-ml` for the `model` variant (RT-13).
  - No pinned file, `ai_core/rl/__init__.py` or `ai_core/observations/` file is edited.
  - **Agent-state interface.** The runner needs RNG-state persistence and parameter updates. Selection and update are never re-implemented.
    - **Option B, preferred:** a small, documented public interface on `QLearningAgent` (`rng_state()`, `restore_rng_state(state)`, `with_params(params)` or `set_params`). It modifies the pinned `ai_core/rl/agent.py`, so it **requires a separate owner decision** deliberately revising the Phase 11 pin and its hash in `test_controller_pipeline.py`. This proposal does not make that change.
    - **Option A, default unless option B is separately approved:** confine all private access to **one adapter module**, `ai_core/rl_training/agent_adapter.py`. It exposes `get_rng_state`, `set_rng_state`, `set_params` and `check_agent_contract`, the last verifying the pinned `agent.py` hash and the attribute types.
      - An **isolation scan** fails if `_rng` or an assignment to `.params` appears anywhere else in `ai_core/rl_training/`.
      - The runner refuses to start if the contract check fails.
    - **Risks of option A:**
      1. Dependence on a private attribute. Mitigated by the SHA pin, since any agent change is already a deliberate revision caught by the contract test.
      2. Parameter-timing semantics: ε is read at selection and α/γ at update, so changes are made only at episode boundaries or immediately before an update.
      3. Single owner per agent.
- **Alternatives:** distribute direct attribute access across the package (rejected: hard to audit, and breaks silently).
- **Affected:** new code only.
- **Migration:** none.

## RT-13 — Classification inside training scenarios and cadence

- **Current state:**
  - The scripts supply hand-written classification results at every snapshot.
  - The live cadence is provisional and not activated (D-072).
  - **Current deployment (verified 2026-11-17):** the running `ai-core` container is stdlib-only, has no torch, and runs `python -m ai_core.ingest --follow`. Ingestion neither imports nor invokes the classifier. **So the current live pipeline produces no classification.** It is not running the rule fallback.
  - The fallback is what the router *would* select if wired into ingestion in this image, with `fallback_reason = model_runtime_missing`.
  - `compose.yaml` does not pass `MODEL_SHA256`.
- **Proposal:**
  - **Primary mode `router-cache`:** an offline script calls `ClassifierRouter.classify` once per distinct classification input of the synthetic catalogue and stores the router's own v1.1 result dicts. The cache key is SHA-256 of (`full_session`, `command_count_total`, `full_session_rule`, `commands_since_previous_classification`). The router health, build environment and versions go in the cache header and the manifest. The stdlib runner reads the cache, and a missing entry is an error, never a default.
  - **The cache must reproduce the router's classifier input contract and must never bypass the router or invent outputs.** Each aspect is verified (spec §10.3.1, AC-14):
    - **session and prefix construction:** Phase 7 `build_full_session` over cumulative non-empty commands, a `section0-v1` fixed point, with `command_count` as Phase 7 counts it;
    - **normalization and preprocessing:** none outside the router; router input checks and the model contract apply; invalid input is cached as the router's `failed`/`invalid_input`;
    - **routing and fallback:** only `ClassifierRouter.classify` with `ClassificationMetadata.from_session`, checked by a source scan; no loader, adapter or model calls;
    - **label and confidence semantics:** dicts stored verbatim, 100% schema-validated (v1.1), passed to the Observation Builder unchanged (`Harmless` ordinary, `rule_score` not a probability, failed results label-free);
    - **classification cadence:** applied by the runner per variant; the most recent result is carried between inputs;
    - **parity, on a pre-registered sample (proposed ≥ 500 per variant):** result-field parity (every field except `classification_id` and `latency_ms`, including `fallback_reason`), and derived-observation parity (features, state ID, derivation).
  - **Variant `rules` (recommended primary under the current architecture):**
    - built in the **torch-free `.venv`** (Python 3.14, the same runtime assumptions as the image);
    - the router finds the model runtime missing, and every non-failed entry must carry `method = rule_fallback` and `fallback_reason = model_runtime_missing`;
    - building it in `.venv-ml` with a missing model artifact yields `model_artifact_missing` and is **not permitted**.
  - **Variant `model` (evaluation-only transfer condition while `rules` is primary): a future torch-enabled deployment, not the current one.** The `rules`-trained policies are evaluated under it and reported; they are not trained under it.
    - Built in `.venv-ml` with the pinned checkpoint and `MODEL_SHA256`.
    - Before a `model`-trained policy can be deployed without mismatch, all of these are required:
      1. **separate owner approval** of the change to the stdlib-only image (D-063: an image change "needs separate approval"; D-061 and D-063 are still Pending);
      2. the pinned dependencies of `ai_core/requirements-classifier.txt` (torch 2.14.0 CPU, transformers 5.16.1, tokenizers 0.23.2, safetensors 0.8.0, numpy 2.5.2);
      3. the transformers cache in the `/tmp` tmpfs, with offline mode;
      4. `MODEL_SHA256` passed to the container;
      5. memory and latency checks in the container;
      6. an in-container parity test against the `model` cache.
    - **Making `model` primary requires that separate approval** before the relevant deployment work, and before G3 for 13A.
  - **Prerequisites for both variants:**
    - the router is wired into ingestion;
    - a classification cadence is activated (D-072).

    Until both are done, **neither variant may be described as matching live behaviour**, and results are labelled "classification as the router would produce it in mode X, once wired". Both are work for a later phase, not 13A.
  - **Impact of rules-only classification** (documented in spec §10.3.2):
    - the rules emit only Defense Evasion, Discovery, Execution and Persistence (never `Harmless`, `Impact` or `Other`), so the `Other` intent value is never earned and unmatched sessions are `uncertain`;
    - the threat tier is only MEDIUM or HIGH (LOW is unreachable);
    - model confidence is always LOW;
    - at most 48 of 144 states are reachable;
    - the Phase 10 "Harmless early" effect is absent;
    - **DistilBERT is excluded from the active RL loop.**
  - **Fallback mode `scripted`** (labelled synthetic): development only, unless the owner approves it for the final bundle.
  - Two cadences are defined, `every_snapshot` and `d072_provisional`. The owner chooses the primary at pre-registration. Training and the acceptance tests use only the primary cadence, and the other is an evaluation-only, reported transfer condition. Changing the primary cadence or classifier mode later means re-training through the revalidation gate.
  - `models/` is read-only and never modified.
- **Alternatives:** scripted scores only (rejected as primary: synthetic classifier behaviour); `model` as primary without the image decision (rejected: it would train on a classifier path the approved deployment does not have).
- **Affected:** new script and cache files (git-ignored).
- **Migration:** a model or rule change means a new cache and revalidation; switching the primary variant after an image decision means revalidation (spec §3.4).

## RT-14 — Dataset use in scenario generation

- **Current state:** the dataset has the D-071 TRAIN, VAL and TEST partitions. The sealed TEST sample and its pre-registration are unrun (D-083 to D-094).
- **Proposal:**
  - **v1 scenarios are synthetic only.**
  - Any dataset-derived scenario needs a separate owner approval, may use only the TRAIN or VAL partitions, keeps raw text in git-ignored `private/` directories (D-077), and is checked against the TEST partition by text hash.
  - The TEST partition and `data/annotations/` are never read by 13A.
  - The report notes the in-sample bias of classifier outputs on TRAIN-partition sessions if they are ever used.
- **Alternatives:** use the TRAIN partition now (deferred: needs leakage tooling and approval).
- **Affected:** none in v1.
- **Migration:** none.

---

## C. Summary for the owner

| ID | Topic | Proposed value (short) | Approved decisions touched |
|---|---|---|---|
| RT-01 | Numbering | Inserted Phase 13A + milestone M8A; no renumbering; revalidation gate before Phase 19 | roadmap only |
| RT-02 | Action support | Training: agent unchanged, B–F selectable; support precedence (closing decision first, then `profile_unsupported`); P_action 2 kept; full-state identity (2 non-closing, 0 closing; tolerance 1e-9); no 144-state Q̂ claim; personas blind to outcomes; delayed-change semantics; random-stream rule. Deployment: policy table uses only 0, 1, 2, 8 (not a change to the learning action space). Tests T-RT02-1 to T-RT02-6; bootstrap share diagnostic only | none (D-110, D-122, D-123, D-131 kept) |
| RT-03 | Open vs closed loop | E0 correctness, E1 closed-loop with E/S/H labels, E2 replay; circularity guard; E1 = performance under declared assumptions only | amends D-112 cond. 5 (new environment only) |
| RT-04 | Response assumptions | Catalogue `cdp-response-v1`; regimes R0/R−/R+; training once under the primary configuration (regime, H-point, cadence, classifier mode); full-grid sensitivity including the delay d; independent review; V1–V9; gate G2 = review + owner approval | amends D-112 cond. 5 |
| RT-05 | Partial observability | Keep 144 states; measure hidden profile and hidden budget state, individually and combined (L_p, L_b, L_pb); diagnostics are not a solution; absolute materiality threshold frozen at G3; separate proposal if material | none |
| RT-06 | Splits | Disjoint seeds (`S_train`, `S_val`, `S_plan`, `S_test`), held-out families; sealed single-use test sets derived from the approved document and an owner nonce supplied at approval; a fresh `S_test^(k)` for every revalidation; Phase 10 TEST fully excluded; lab = E2 only | none |
| RT-07 | Unvisited states and safety | Policy table; fallback `SAFE_BASELINE` if RISKY else No-op; hard safety S-1 to S-6 (EAR_max, RB-1/RB-2 comparison); outcome and fallback-failure handling; fail-closed on an invalid table; no reward compensation | none (D-110, D-122 kept) |
| RT-08 | Deployment ε | ε = 0 in table and deployment file; checkpoints non-deployable; later integration bound to the policy table, decision function and fail-closed mode | none |
| RT-09 | Provenance | Config hash, exact resume, manifest, checksums, compat anchor, bundle location | none (D-104 kept) |
| RT-10 | Acceptance | AC-1 to AC-16; primary test = 12 one-sided hypotheses (6 comparators × 2 estimands), Holm, point estimate ≥ absolute MPI frozen at G3 from validation; power at Δ_plan > MPI including held-out families; seeds by power and calibration; robustness separate (AC-16, intersection–union, over non-primary grid points and regimes); secondary cadence and classifier mode as reported transfer conditions; policies trained once under the primary configuration; sealed single-use tests; no new regressions; diagnosis matrix; NOT READY is legitimate | none |
| RT-11 | Schedules and convergence | α/ε/γ study on validation under the primary configuration; safety-first selection; five-dimension convergence (bootstrap share diagnostic only); convergence-derived budget; designated seed never replaced | amends D-102 (13A runs only) |
| RT-12 | Code placement and agent interface | `ai_core/rl_training/`; no pinned edits; option B public interface (separate decision) preferred; option A single isolated adapter as default | none (option B would need its own decision) |
| RT-13 | Classification | Live pipeline currently produces no classification; `rules` cache (torch-free `.venv`, `model_runtime_missing`) recommended primary; `model` cache = future torch image, evaluation-only transfer condition, needs separate image approval and listed prerequisites; training once under the primary cadence and mode; wiring and cadence activation required for both; rules-only impact documented | none (D-061, D-063, D-072 unchanged) |
| RT-14 | Dataset use | Synthetic only in v1; TEST partition never read | none |

---

## D. Revision history

| Rev. | Date | Change |
|---|---|---|
| 1 | 2026-11-17 | First draft: RT-01 to RT-14 |
| 2 | 2026-11-17 | Amended after an independent technical review; still **proposed, not approved**. RT-02 (training vs deployment, D-110 relationship, tests); RT-03 (E1 framing, strengthened validation); RT-04 (independent review, regimes R0/R−/R+, full-grid sensitivity, V8–V9); RT-05 (hidden profile and budget state, individual and combined; diagnostics are not a solution); RT-07 (hard safety S-1 to S-6, outcome and fallback-failure handling, fail-closed, no compensation); RT-08 (binding to the decision function); RT-10 (AC-1 to AC-15, hierarchical statistics, MPI, known-failure register, diagnosis matrix); RT-11 (safety-first selection, five-dimension convergence); RT-12 (option B preferred, option A isolated adapter); RT-13 (classifier compatibility, `model`/`rules` variants). Unchanged: RT-01, RT-06, RT-09, RT-14 |
| 3 | 2026-11-17 | Amended after the verification of revision 2; still **PROPOSED — NOT APPROVED**. RT-02: full-state reward identity (2 on non-closing, 0 on closing decisions; tolerance 1e-9); 144-state Q* and convergence-of-maxima claims withdrawn with the hidden-state/sampling explanation; support-model precedence with `session_closed`, `session_not_found` and `request_expired` distinguished; personas blind to controller outcomes; delayed-change semantics `cdp-apply-timing-v1`; T-RT02-1 rewritten and T-RT02-6 added; random-stream requirement and compat-mode limits; bootstrap share as a diagnostic. RT-04: training regime; d on the grid. RT-05: absolute materiality threshold. RT-06: `S_plan`; sealed single-use test sets and a fresh set for revalidation. RT-10: 12-hypothesis family, Holm on one-sided bootstrap p-values, Bonferroni-level bounds, absolute MPI from validation frozen at G3, Δ_plan > MPI, power including held-out families, seeds by power and calibration, equal family weights, robustness separated (AC-16), AC-3 power at TV_plan and defined negative controls; AC-1 to AC-16. RT-11: bootstrap diagnostic, seed rule, training regime. RT-12: cache build environments. RT-13: precise deployment facts (no live classification), `rules` built in `.venv` with `model_runtime_missing`, `model` as future deployment with prerequisites, wiring and cadence for both, `rules` recommended primary, rules-only impact. Unchanged in substance: RT-01, RT-03, RT-07, RT-08, RT-09, RT-14 |
| 4 | 2026-11-17 | Amended after the independent verification of revision 3; still **PROPOSED — NOT APPROVED**. RT-06: test seeds sealed with an owner nonce N_k supplied at approval (the document hash alone exists before approval); no seed or script derived before the approval record exists. RT-04, RT-10, RT-11, RT-13: policies trained once under the primary regime, H-point, cadence and classifier mode; the secondary cadence and classifier mode are evaluation-only, reported transfer conditions; AC-16 gates only non-primary grid points and regimes; switching the primary cadence or mode means revalidation. RT-02: the learner statement now refers to its own bootstrapped targets; the live check order (request age first, so `request_expired` is possible on an ended session) is stated. Unchanged: RT-01, RT-03, RT-05, RT-07, RT-08, RT-09, RT-12, RT-14. Editorial touch-up after the revision 4 verification (no requirement changed): the RT-10 training bullet names the full primary configuration |

## E. Owner approval checklist (revision 4)

Each item is a separate decision. Ticking an item approves that proposal only. Nothing here is approved until the owner says so in chat, and approved items are then recorded in `docs/DECISIONS.md` as D-136 onward (§9 format).

**Placement and scope**

- [ ] **RT-01:** Phase 13A inserted between Phase 13 and Phase 14; milestone M8A; no renumbering; revalidation gate before Phase 19 (Q1).
- [ ] **RT-12:** code placement in `ai_core/rl_training/`; no pinned edits; cache build environments. Choose: **option A** (single isolated adapter) or **option B** (public agent interface, which then needs a separate pin-revision decision) (Q6).
- [ ] **RT-14:** synthetic scenarios only in v1; Phase 10 TEST partition never read.

**Environment and assumptions**

- [ ] **RT-02:** training uses the unchanged nine-action agent; support precedence with the closing decision first and B–F otherwise rejected (P_action 2); full-state identity (2 non-closing, 0 closing) with no 144-state Q̂ claim; personas blind to controller outcomes; delayed-change semantics `cdp-apply-timing-v1` (grid levels of d, Q16); random-stream rule; deployment restricted to 0, 1, 2, 8 through the policy table; tests T-RT02-1 to T-RT02-6.
- [ ] **RT-03:** E0, E1 and E2 kept; E1 statements limited to performance under declared assumptions; circularity guard (Q2).
- [ ] **RT-04:** catalogue `cdp-response-v1`, regimes R0/R−/R+, training once under the primary configuration (regime, H-point, cadence, classifier mode), full-grid sensitivity, V1–V9. **Name the independent reviewer** (Q11). The primary regime is chosen at G3 (Q13).
- [ ] **RT-05:** keep 144 states; measure hidden profile and budget state, individually and combined; diagnostics are not a solution; the absolute materiality threshold is frozen at G3.
- [ ] **RT-13:** the live pipeline currently produces no classification. Router cache with fixed build environments: **confirm `rules` as primary** (torch-free `.venv`, `model_runtime_missing`) with `model` as an evaluation-only transfer condition, **or** approve separately, before G3, a torch-enabled image and make `model` primary (Q12). Confirm that the secondary cadence and classifier mode are reported transfer conditions, not separately trained and not acceptance-gating (Q17). Wiring and cadence activation are prerequisites for both. The primary cadence is chosen at G3 (Q3).

**Safety and deployment**

- [ ] **RT-07:** fallback (RISKY → SAFE_BASELINE, SAFE → No-op); hard safety S-1 to S-6; fail-closed; no reward compensation; designated seed never replaced. EAR_max, RAF_max and margins are set at G3 (Q4, Q5, Q9).
- [ ] **RT-08:** ε = 0 in the deployable bundle; checkpoints never deployable; later integration bound to the policy table and fail-closed mode.

**Training, evaluation and acceptance**

- [ ] **RT-06:** splits including `S_plan`; held-out families; sealed single-use test sets, with the **owner supplying a nonce in each approval message** that seals the test seeds; a fresh `S_test^(k)` for any revalidation; leakage checks; lab sessions as E2 only.
- [ ] **RT-09:** provenance, exact resume, compat anchor; **choose the bundle location** (Q7).
- [ ] **RT-11:** α/ε/γ study (amends D-102's constant ε for 13A runs only) under the primary configuration; safety-first selection; five-dimension convergence with the bootstrap share as a diagnostic; convergence-derived budget; seed count by power and calibration.
- [ ] **RT-10:** AC-1 to AC-16; RB-2 as principal comparator; training once under the primary configuration, with the secondary cadence and classifier mode as reported transfer conditions (Q17); the 12-hypothesis Holm family; an **absolute MPI** from validation frozen at G3 (Q10); **Δ_plan** and the held-out variance inflation (Q14); **NIM** and the robustness grid size (Q15); known-failure register; diagnosis matrix; NOT READY legitimate (Q8 decided only after a result).

**Process confirmations**

- [ ] The specification (revision 4) is approved as the basis for implementation, subject to the items above.
- [ ] Implementation is **separately authorized** (gate G0), after Phase 13 is committed, the baseline run and known-failure register are recorded, and the reviewer is named.
- [ ] Values deferred to gates G2 and G3 are confirmed to be decided there, not now: catalogue, regimes, grid (including d), MPI, materiality threshold, Δ_plan, NIM, EAR_max, RAF_max, margins, primary regime and point, cadence, classifier mode (unless decided now), T, M_f, M_f^rob, R, TV_plan, n_min, the calibration threshold, and the thresholds marked †.
