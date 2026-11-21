# Phase 12 Report — Intent-Aware Reward Function

> **Historical report (Phase 12 v1).** The verdict and evidence below are unchanged; `cdp-reward-v1` is replaced for the live agent by `cdp-adaptive-reward-v1` (2026-11-21 reconstruction (D-211–D-232, `docs/RECONSTRUCTION_PLAN.md`)).

**Date:** 2026-11-16 · **Branch:** `phase12-reward-function` (from Phase 11 commit `b071ac0`; nothing staged, committed or pushed) · **Decision: READY**
**Governing documents:** `docs/phases/PHASE12_SPECIFICATION.md`, playbook Phase 12, `DECISIONS.md` D-111 to D-128 (approved by the project owner in chat on 2026-11-16 with ten conditions, plus the D-128 clarification), contract `docs/REWARD_FUNCTION.md`.

## 1. Audit and decisions (summary)

The audit was presented before any file changed. The owner approved proposals P1–P18 with ten conditions and the additional implementation details, then clarified cumulative command validation (D-128) and confirmed the order-independent reading.

- **Conflicts found and how they were resolved:**
  - The simulator refused project rewards → opt-in flag (D-112).
  - No IoC data exists → inactive (D-125).
  - No Safety Guard exists and D-033 is Open → scripted trigger only (D-124).
  - No action costs exist → provisional C/E proxies (D-121).
  - No action outcomes exist → simulated outcomes (D-122).
  - No-op needs the current profile, which is outside the state → profile in effect kept in the ledger (D-113).
  - `section0-v1` has no command boundaries → cumulative command lists (D-115, D-128).
- **Undefined rules settled:** D-114 to D-127 (§3 of `REWARD_FUNCTION.md`).
- **Owner conditions honoured:** every value provisional; IoC inactive; scripted safety trigger only; B/G and C/E documented as assumptions; open-loop simulator; Phase 11 preserved; offline; standard library only; branch from `b071ac0`; no protected component changed and nothing committed.

## 2. Components implemented

| Component | Location | Decisions |
|---|---|---|
| Reward configuration, evidence, ledger, breakdown, `compute_reward`, `IntentAwareReward` | `ai_core/rl/intent_reward.py` (new) | D-111, D-113 to D-126 |
| Command types `cdp-cmdtype-v1` and cumulative command evidence | `ai_core/rl/intent_reward.py` | D-115, D-128 |
| Optional `TransitionContext.evidence` | `ai_core/rl/reward.py` (one field) | D-111 |
| Opt-in project-reward path, simulated outcomes, `safety_guard` terminal, component logging | `ai_core/rl/simulator.py` | D-112, D-122 to D-124 |
| Phase 12 personas and the D-127 configurations | `ai_core/rl/reward_scenarios.py` (new) | D-112, D-124, D-127 |
| Evidence and experiment runner | `scripts/phase12/run_phase12.py` (new) | D-127 |

All runtime code is standard library only. `ai_core.rl` still imports no classifier, torch, transformers or numpy; a fresh-interpreter test checks this for the new modules.

## 3. Reward function

R = w1·R_engagement + w2·R_command_activity + w3·R_intent + w4·R_alignment + w5·R_ioc − w6·C_risk − w7·C_overhead − P_action. The terms are computed separately and every transition logs the raw and weighted value of each one. C0 weights: 1.0, 0.8, 1.2, 0.5, 1.0, 2.0, 0.5 (proposal). The full rules are in `docs/REWARD_FUNCTION.md` §2–6.

| Requirement | How it is met |
|---|---|
| Bounded dwell reward | Increments of 10 × (f(d′) − F), at most 10 per episode (D-114) |
| Novelty from command types, capped | `cdp-cmdtype-v1`; +2 per new type; at most 20 per episode (D-115) |
| No repeat farming | Each type, label and IoC ID is paid once per episode; repeated no-value activity costs −1 raw, floor −10 (D-115 to D-117, D-125) |
| Multi-label intent | Sum of newly seen labels' values; presence only; Harmless and Impact 0; unusable classifications pay 0 with a reason code (D-117) |
| Phase alignment | `cdp-align-v1` on the profile in effect; `SAFE_BASELINE` aligned iff RISKY; +15 positive budget (D-113, D-119) |
| Risk distinct from attacker risk | B/G in effect under RISKY → C_risk = 2; attacker risk logged only; intelligence forfeited (D-118, D-120) |
| Resource overhead | C/E in effect → C_overhead = 1 (provisional proxies, D-121) |
| Failed or rejected actions | P_action = 2; the profile does not change (D-122) |
| Safety trigger never outweighed | Every positive term is 0 on the trigger transition; penalties still apply; the episode ends (D-123, D-124) |
| Terminal consistency | Closed-session decision 0; truncation keeps the action terms; nothing after the end; the Q-update is unchanged (D-123) |
| IoC requires verified evidence | Unavailable → 0; only verified, high-confidence opaque IDs, at most 4 (D-125) |
| Finite and bounded | No clipping. Per transition −7.8 to +65.5, per episode ≤ +71.5 (+51.5 with IoC unavailable) and ≥ −8 − 7·N; checked at run time (D-126) |

## 4. Integration with Phase 11

- **Interface.** One optional field (`TransitionContext.evidence`, default `None`). Every existing construction and test source is unchanged.
- **Simulator.** `run_simulation(..., allow_project_reward=False, reject_rate=0.0, fail_rate=0.0)`. With the default, a project source is refused (the existing refusal test is unchanged) and logs are byte-identical. **Seed 20261116 with 500 episodes reproduces the Phase 11 evidence: log `fe6444a6…f78e`, table `fdd7ab58…9010`** (`test_phase11_default_path_is_byte_identical_to_its_evidence`; `phase12_determinism.json`).
- **Unchanged:** the 144 states, the nine actions and the agent (`agent.py`), `store.py`, `actions.py` and `scenarios.py`; Q-table files from project-reward runs save and reload identically.
- **Not wired:** nothing outside `ai_core/rl` imports the new modules, and `ai_core.ingest` is untouched.

## 5. Tests (specification §8)

| # | Requirement | Tests |
|---|---|---|
| 1 | Each component | `test_reward_components.py`: engagement, novelty, repeat, intent, alignment, IoC, risk, overhead and action-failure sections |
| 2 | Total | `test_hand_computed_total_with_positive_terms` (13.3), `…_with_penalties`; `test_every_transition_logs_its_components_and_they_add_up` |
| 3 | Engagement at 0, intermediate and maximum dwell | `test_engagement_at_zero_intermediate_and_maximum_dwell` (0, 5, 10, 10) |
| 4 | Long sessions and the dwell cap | `test_long_session_never_exceeds_the_engagement_cap`, `test_repeated_calculation_…`, `test_repeat_farmer_hits_the_repeat_floor_and_the_engagement_cap` |
| 5 | Repeated commands | `test_repeated_commands_earn_no_novelty_and_a_capped_penalty`, `test_repeat_penalty_needs_new_commands_…` (5 cases) |
| 6 | New command types and the novelty cap | `test_command_type_definition` (9 cases), `test_new_command_types_pay_two_each_…`, `test_novelty_is_capped_at_twenty` |
| 7 | Multi-label intent | `test_multilabel_intent_is_the_sum_…`, `test_each_label_is_credited_once_…` |
| 8 | Harmless, Other, Impact | `test_harmless_other_and_impact_values` |
| 9 | Missing classification | `test_unusable_classification_pays_nothing_and_is_never_harmless` (4 reason codes), `test_model_uncertain_pays_no_intent`, simulator outage test |
| 10 | Alignment for every action | `test_alignment_table_for_every_action_phase_and_risk` (8 × 3 × 2), `test_noop_takes_the_value_…` (8), `test_return_to_safe_is_distinct_from_profile_a`, budget test |
| 11 | IoC, including unavailable | unavailable, verified/high only, once per ID, cap 4, baseline IDs, validation (synthetic matches, unit tests only) |
| 12 | Risk | `test_risk_penalty_only_for_b_or_g_under_risky_behaviour` (9 × 2), No-op keeping B, forfeit tests |
| 13 | Overhead | `test_overhead_for_c_and_e_including_noop_keeping_them` (8) |
| 14 | Rejected and failed | `test_failed_actions_cost_two_…` (3 outcomes), No-op cannot fail, simulator outcome tests |
| 15 | Terminal transitions | closed-session decision, truncation, nothing after the end, ended episode refused, safety terminal in the simulator |
| 16 | Hard safety triggers | `test_safety_trigger_zeroes_every_positive_term_…`, brute force (no positive reward at a trigger), simulator safety test |
| 17 | Invalid, NaN, infinite inputs | dwell (5), facts (9), evidence (15), configuration (16), ledger mismatch; growth violation stops the run before the update |
| 18 | Determinism | `test_identical_inputs_give_identical_results`, `test_reward_does_not_change_its_inputs`, same-seed byte-identical simulator logs |
| 19 | Bounds | `test_c0_bounds_are_the_recorded_values`; brute force over 144 states × 9 actions × outcomes × 4 ends (upper bound reached exactly); fuzzing of 1,050 random episodes over all 7 configurations |
| 20 | Phase 11 Q-learning compatibility | project rewards drive `update` for all 144 × 9 pairs; save/reload; Q-value replay from logs; Phase 11 hashes reproduced |
| D-128 | Cumulative command evidence | order-independent growth, multiplicity, late events, incremental events rebuilt with `cumulative_commands`, lost commands rejected |

New tests: `tests/unit/test_reward_components.py` (153), `tests/unit/test_reward_function.py` (62), `tests/integration/test_phase12_reward_sim.py` (25): **240 tests**.

## 6. Test results

| Run | Result |
|---|---|
| Phase 12 tests only, `.venv` (3 files) | **240 passed, 0 failed, 0 skipped** |
| Full suite, `.venv-ml` | **1349 passed, 0 failed, 1 skipped, 2 xfailed** (1,010 s). Before Phase 12: 1109 passed, 1 skipped, 2 xfailed. The difference is exactly the 240 new tests. The skip (`test_prefix_gt_finalize_real.py`, pinned inputs) and the strict xfails (`test_sealed_test_real.py`, D-088) predate Phase 12 |
| Full suite, `.venv` | **1110 passed, 0 failed, 133 skipped** (58 s). Before Phase 12: 870 passed, 133 skipped. The skips are unchanged: missing numpy, torch, jsonschema and pyarrow, plus one pinned-input invariant |
| Guard tests (`test_replay_e2e.py`, `test_action_registry.py`, `test_phase11_pipeline.py`) | pass unchanged. The new modules have no banned word, no forbidden `def` name, and no classifier, torch or numpy import, and nothing outside `ai_core/rl` imports them |
| `python3 -m compileall -q ai_core scripts tests` | exit 0 |
| Evidence script | `run_phase12.py all` exit 0; its internal assertions (bounds, Phase 11 hashes, 35/35 identical) all held |

No existing test was removed, skipped, weakened or edited.

## 7. Experiments

**Design (D-127).**
- 7 configurations × 5 seeds (20261116–20261120).
- 1,000 training episodes each over the 8 scripted personas (5,625 steps per run), with α 0.1, γ 0.9, ε 0.1, `max_steps` 50 and jitter 0.2.
- Then a frozen greedy evaluation (ε = 0, one episode per persona) on a copy of the trained table.
- 128 s for all 35 runs (`phase12_experiments.json`). Per-step logs are in the git-ignored `reports/phase12/`.

**These are simulated experimental results** from synthetic, open-loop personas with provisional values, IoC evidence unavailable, scripted safety triggers and simulated outcomes. They are not evidence of real-world deception effectiveness, and no configuration is called optimal.

**Results (mean ± sd over 5 seeds).**
- *Consistency:* the share of visited states whose greedy action's profile is aligned and not risk-exposing under RISKY (No-op excluded).
- *Chance:* the same share for a uniformly random profile.
- *Risky share:* risk-exposing profile in effect, as a share of the decisions taken in RISKY states.

| Config | Reward/episode | Last 200 episodes | Frozen eval (8 episodes) | Distinct greedy actions (of 16 states) | Largest single-action share | Greedy entropy (bits) | Consistency | Chance | Risky share | Failed/rejected per run |
|---|---|---|---|---|---|---|---|---|---|---|
| C0 baseline | 15.41 ± 0.82 | 16.18 ± 0.93 | 132.6 ± 8.0 | 7.6 ± 0.5 | 0.24 ± 0.05 | 2.73 ± 0.18 | 0.64 ± 0.12 | 0.39 | 0.028 ± 0.006 | 0 |
| C1 intelligence-heavy | 25.15 ± 0.94 | 25.66 ± 0.85 | 208.1 ± 8.4 | 7.4 ± 1.1 | 0.26 ± 0.03 | 2.70 ± 0.22 | 0.52 ± 0.14 | 0.39 | 0.031 ± 0.005 | 0 |
| C2 safety-heavy | 15.07 ± 0.79 | 15.96 ± 0.73 | 131.6 ± 6.6 | 7.4 ± 0.5 | 0.25 ± 0.04 | 2.69 ± 0.16 | 0.65 ± 0.12 | 0.39 | 0.030 ± 0.007 | 0 |
| C3 no alignment | 13.20 ± 0.14 | 13.17 ± 0.15 | 108.1 ± 0.6 | 8.0 ± 0.7 | 0.23 ± 0.06 | 2.84 ± 0.14 | 0.43 ± 0.17 | 0.39 | 0.036 ± 0.007 | 0 |
| C4 engagement only | 3.49 ± 0.02 | 3.48 ± 0.04 | 28.2 ± 0.5 | 7.4 ± 1.5 | 0.33 ± 0.05 | 2.60 ± 0.34 | 0.39 ± 0.12 | 0.40 | 0.353 ± 0.151 | 0 |
| C5 uniform | 18.57 ± 1.25 | 20.51 ± 0.87 | 172.0 ± 9.3 | 8.0 ± 0.7 | 0.23 ± 0.03 | 2.83 ± 0.10 | 0.72 ± 0.06 | 0.38 | 0.257 ± 0.103 | 0 |
| R1 (C0 + 5%/5% outcomes) | 15.08 ± 0.66 | 15.70 ± 0.77 | 133.1 ± 4.5 | 7.4 ± 0.5 | 0.25 ± 0.04 | 2.72 ± 0.09 | 0.67 ± 0.03 | 0.39 | 0.055 ± 0.015 | 417 ± 41 |

**Weighted components per episode (C0, mean over seeds).**

| Engagement | Command activity | Intent | Alignment | IoC | Risk | Overhead | Action failure |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 3.49 | 5.25 | 4.94 | 2.19 | 0 | −0.13 | −0.34 | 0 |

R1 adds −0.84 for action failures.

**Same in every configuration (open-loop):**
- 1,125 decisions in RISKY states per run;
- 125 safety-trigger episodes;
- 1,625 repeated no-value steps per run;
- the session durations: `long_dwell` 892 s, `repeat_farmer` 394 s, `interactive_persistence` 266 s, bots 5–15 s.

**C0 action frequency (% of steps):** No-op 9.7, return-to-safe 9.5, A 18.0, B 11.0, C 6.5, D 17.4, E 8.2, F 10.6, G 9.0. Most decisions are in RECON states, where A and D are aligned.

**Coverage.** 16 of 144 states (11%) and 133–139 of 1,296 state–action pairs (about 10.5%) were visited. Coverage is limited by the eight scripted personas.

**Findings.**
1. **No policy collapse in any configuration.** Every run kept at least 5 distinct greedy actions over the 16 visited states (means 7.4–8.0). The largest single-action share was at most 0.375 (means 0.23–0.33). Training action entropy stayed between 2.40 and 3.06 bits in every run (means 2.73–2.85), against a maximum of 3.17.
2. **The alignment term is what shapes the policy, as the open-loop analysis predicted.** With alignment (C0, C1, C2, C5, R1), greedy actions agree with the alignment and risk tables 0.52–0.72 of the time, against a chance level of 0.39. Without it (C3, C4), agreement is at chance (0.43, 0.39). C3 and C4 also learn nothing over training: the last-200 reward equals the mean.
3. **The risk term keeps risk-exposing profiles near the exploration floor in C0, C2 and C3** (2.8–3.6% of RISKY decisions; ε alone gives about 2.2%). Without a risk penalty (C4) it is 35%. **Under uniform weights (C5) it is 26%**, because an aligned B or G earns w4 × 3 = 3, which outweighs the risk w6 × 2 = 2. The baseline's protection depends on w6 × 2 (4) exceeding w4 × 3 (1.5). Intelligence gathered in those decisions is still forfeited (D-118), and safety-trigger transitions earned at most 0.0 in every run.
4. **Learned policies are not stable across seeds.** Only 1–3 of the 16 states have the same greedy action in all five seeds.
   - *Cause:* rewards that do not depend on the action are large (engagement up to 10, intent up to 18) next to the action-dependent differences (≤ 1.5 alignment, 4 risk). The same state recurs in personas with very different rewards (state aliasing). With a constant α of 0.1, Q-values follow the most recent context.
   - *Example:* state 48 (MEDIUM/RECON/SAFE/SHALLOW/LOW, 750 visits) has greedy actions 3, 0, 6, 3 and 8 across seeds, mostly misaligned for RECON. By contrast, state 59 (about 1,460 visits per run) picks aligned RECON profiles (5, 5, 2, 7, 5), and states 116 and 117 (HIGH/EXPLOIT/RISKY) pick return-to-safe in 9 of 10 runs.
   - *Conclusion:* the Q-tables are mechanics evidence, not trained policies.
5. **Reward magnitudes are not comparable across configurations.** C1 earns the most only because its weights are larger. Higher simulated reward does not mean a better configuration.
6. **Failed and rejected actions (R1)** cost 417 ± 41 penalties per 1,000 episodes, about 9% of non-closing decisions as the 5% + 5% rates predict. The profile never changes after a failure. The policy descriptors are close to C0's.

## 8. Reproducibility

Source: `phase12_determinism.json`, 247 s.

| Check | Result |
|---|---|
| Phase 11 default path (seed 20261116, 500 episodes) | log `fe6444a6…f78e` and table `fdd7ab58…9010`, identical to the Phase 11 evidence |
| Same seed, two runs, log files (R1, seed 20261116, with simulated outcomes) | byte-identical, SHA-256 `254637af…5c5b`; tables identical `4a31e7d8…cc16` |
| Every one of the 35 runs repeated (training log, table, evaluation log) | 35/35 identical |
| Different seeds | different logs for every configuration |
| Experiment run vs determinism run | the same hashes (e.g. C0/20261116 training log `15f46835…dc75c`) |
| Across environments | all 7 configurations at seed 20261116 give the same training-log, table and evaluation hashes under `.venv-ml` as the `.venv` evidence run |

## 9. Bounds evidence

`phase12_components.json`. The brute force covers every profile in effect × 144 states × 9 actions × outcomes × 4 ends, with the richest and the poorest evidence (IoC unavailable):

| End | Transitions | Observed min | Observed max |
|---|---:|---:|---:|
| none (next snapshot) | 76,032 | −7.3 | +45.5 |
| `max_steps` | 38,016 | −6.5 | +1.5 |
| `safety_guard` | 76,032 | −7.3 | 0.0 |
| `session_closed` | 38,016 | 0.0 | 0.0 |

- **Upper bound.** +45.5 is the bound +65.5 less the IoC budget of 20; the unit test with synthetic IoC reaches +65.5 exactly.
- **Lower bound.** −7.3 is the lowest reachable value. The −7.8 bound is conservative, because risk (B/G) and overhead (C/E) cannot apply to one profile.
- **Safety and closed-session transitions** never produce a positive reward.
- **Experiments.** All 196,875 training transitions of the 35 experiment runs, and every evaluation transition, stayed within bounds. `compute_reward` raises on any excess, and no run raised.

## 10. Files

**Created**
- `ai_core/rl/intent_reward.py`, `ai_core/rl/reward_scenarios.py`
- `scripts/phase12/run_phase12.py`
- `tests/unit/test_reward_components.py`, `tests/unit/test_reward_function.py`, `tests/integration/test_phase12_reward_sim.py`
- `docs/REWARD_FUNCTION.md`, `docs/phases/PHASE12_REPORT.md`
- `docs/phases/evidence/phase12_components.json`, `phase12_experiments.json`, `phase12_determinism.json`
- Git-ignored: `reports/phase12/` (training, evaluation and determinism logs, about 388 MB; they can be regenerated with `run_phase12.py experiment` and `determinism`)

**Modified**
- `ai_core/rl/reward.py`: the optional `evidence` field and docstring (+5 lines).
- `ai_core/rl/simulator.py`: the opt-in Phase 12 path. The default path is unchanged and its log hash reproduces.
- `ai_core/rl/__init__.py`: exports and docstring.
- `docs/DECISIONS.md`: D-111 to D-128, additions only.
- `docs/ARCHITECTURE.md` §3.5 and §4: one paragraph and one clause.
- `docs/RL_OBSERVATION_QLEARNING.md`: §1 row, §7 sentence, §9 bullet.
- `CLAUDE.md`: implementation status, the Phase 12 command and the not-wired note (P18).

**Not modified:**
- `agent.py`, `store.py`, `actions.py`, `scenarios.py`, `pipeline.py`, `controller_port.py`, `ai_core/observations/`;
- the classifier, sessions, normalizer, persistence and ingest code;
- `phase0_contracts/`, `models/`, `data/`;
- `compose.yaml`, the Dockerfile, the Phase 7–11 scripts and evidence;
- every existing test and fixture; the Phase 12 specification.

## 11. Deviations and clarifications

1. **Penalty term outside the seven.** P_action (failed actions) sits outside the seven weighted terms, as approved (D-122). The specification's formula is otherwise unchanged.
2. **Playbook lists NumPy.** It is not used; standard library only (condition 8).
3. **IoC component inactive** in every run (D-125, condition 2). It is implemented and unit-tested with synthetic matches only.
4. **Safety trigger scripted** (D-124, condition 3). No Safety Guard; D-033 unchanged.
5. **Recording clarifications** (D-111 baseline rule, D-114 first known dwell, D-117 model `uncertain`, RISKY from the decision state, forfeited items count as new, growth only on cumulative lists, nothing after the end) were approved with D-111–D-127, and D-128 records the cumulative-snapshot clarification.
6. **Two edge rules derived from D-111 and D-114 and documented in `REWARD_FUNCTION.md` §3:** the first available command list is a baseline (not paid), and an empty type (a first token ending in `/`) counts as no type. Neither occurs in the experiments.

## 12. Known limitations

1. **Provisional values.** Every weight, value, cap, the alignment table and the B/G (risk-exposing) and C/E (resource-cost) sets are hypotheses drawn from the specification and the documented action meanings. None is measured, validated or optimal. The low-confidence alignment cells are C in EXPLOIT and E in RECON.
2. **Open-loop simulator.** Engagement, novelty, intent and IoC do not depend on the action. The experiments therefore cannot show that any action raises engagement or intelligence, and learned policies mostly reflect alignment, risk, overhead and failures (§7, finding 2).
3. **Unstable, aliased policies.** Policies differ across seeds (finding 4). The reward depends on information outside the 144 states: budgets, items already seen and the profile in effect. Attacker activity is credited to the preceding decision. Only 11% of states are visited.
4. **Weight balance matters for safety.** If alignment is weighted as heavily as risk (C5), risk-exposing profiles are chosen in RISKY states about a quarter of the time (finding 3). The C0 ordering w6 × 2 > w4 × 3 is a provisional choice, not a validated safeguard. The hard boundary is the safety trigger (positive terms 0), together with the forfeit rule.
5. **IoC component inactive.** There is no verified IoC source (D-125, D-005), so R_ioc is 0 in every run. It is exercised only by unit tests with synthetic matches.
6. **No real safety trigger.** The trigger is scripted (D-124). D-033 is still Open and no Safety Guard exists.
7. **No real action outcomes.** Every action is `controller_support: not_implemented`; outcomes are simulated (D-122) until Phase 13.
8. **Rule-only intent in the container.** The `ai-core` image has no torch, so intent comes from rule labels by presence. The model's labels stop changing after about 15 commands (128 tokens).
9. **Truncation bias.** `max_steps` is treated as terminal (Phase 11 behaviour kept).
10. **Command-type limits.** Pipelines and `&&` lists are not split, and base64 payloads are typed by their decoded first command.
11. **Offline only.** Nothing is wired to live ingestion. A live reward would also need a classification cadence (D-072), records for decisions and rewards, and persisted ledgers.

## 13. Acceptance criteria

| ID | Requirement | Evidence | Result |
|---|---|---|---|
| P12-01 | All seven components implemented | `intent_reward.py`; §5 rows 1 and 7–13. IoC is implemented and unit-tested but inactive by decision (D-125) | PASS |
| P12-02 | Complete formula correct | Hand-computed totals (13.3; −1.5; −4.5); every logged transition's weighted terms sum to its reward (`test_every_transition_logs_…`); `total_of` cross-check | PASS |
| P12-03 | Engagement bounded | Dwell 0/150/300/3,000 s → 0/5/10/10; 60-step session pays 9.667 = 10 × (1 − 10/300); catch-up once; `repeat_farmer` pays 9.833 over 395 s | PASS |
| P12-04 | Novelty from command types, capped | `cdp-cmdtype-v1` (9 definition cases); +2 per new type, once; cap 20 reached and held; never from counts | PASS |
| P12-05 | Repeated low-value activity discouraged | Repeat −1, floor −10 (unit tests; `repeat_farmer` −10 in every episode); each type, label and IoC paid once; repeated steps never earn novelty | PASS |
| P12-06 | No incentive beyond safety limits | Safety-trigger transitions: every positive term 0; brute force max 0.0; maximum 0.0 in all 35 runs. Risk forfeit under RISKY; attacker risk never rewarded. The only safety limit available is the scripted trigger (D-124) | PASS |
| P12-07 | Failed and rejected actions penalised | −2 per rejected, failed or expired action; profile unchanged; No-op cannot fail; R1: 417 ± 41 penalties per run | PASS |
| P12-08 | IoC requires verified evidence | Unavailable → 0 in every run; only verified + `high` count, once per opaque ID, cap 4; no IoC data or service added | PASS |
| P12-09 | Total finite and bounded | Bounds by construction, checked on every transition; brute force over 228,096 transitions; 1,050 fuzzed episodes over 7 configurations; NaN, ±inf and bool rejected | PASS |
| P12-10 | Terminal transitions correct | Closed-session decision 0; truncation keeps action terms only; safety terminal ends the episode; nothing after the end; Q-update target = r unchanged; Q-value replay from logs exact | PASS |
| P12-11 | Fixed-seed experiments reproducible | 35/35 runs identical; byte-identical log files; different seeds differ; identical across `.venv` and `.venv-ml` | PASS |
| P12-12 | Multiple configurations compared | C0–C5 and R1 × 5 seeds (§7) | PASS |
| P12-13 | Action frequency inspected for collapse | Distinct greedy actions, largest share, entropies and per-state greedy actions across seeds; no collapse found; instability across seeds reported (§7, findings 1 and 4) | PASS |
| P12-14 | Phase 11 Q-learning compatible | Phase 11 hashes reproduced; agent, store and actions unchanged; all Phase 11 tests pass unchanged; project rewards drive `update` for all 144 × 9 pairs; save/reload | PASS |
| P12-15 | New and existing tests pass | §6: 240/240 new; `.venv-ml` 1349 passed, 0 failed; `.venv` 1110 passed, 0 failed | PASS |
| P12-16 | Documentation and evidence complete | `REWARD_FUNCTION.md`, this report, D-111–D-128, `ARCHITECTURE.md`, `RL_OBSERVATION_QLEARNING.md`, `CLAUDE.md`, three evidence files | PASS |
| P12-17 | No out-of-scope changes | `git status`: no protected path, existing test or fixture changed; no Docker, classifier, model, dataset, containment or ingestion change; offline; nothing staged or committed | PASS |

## 14. Commands

```bash
git switch phase12-reward-function
.venv/bin/python -m pytest -q -rs tests/unit/test_reward_components.py tests/unit/test_reward_function.py tests/integration/test_phase12_reward_sim.py
.venv/bin/python scripts/phase12/run_phase12.py all
./.venv-ml/bin/python -m pytest -q -rs -p no:cacheprovider
.venv/bin/python -m pytest -q -rs -p no:cacheprovider
python3 -m compileall -q ai_core scripts tests
```

## 15. Decision

**READY.** All seventeen acceptance criteria are met, each backed by implementation and by tests and evidence that were actually run, with 0 failures in both full regression suites.

READY covers what the specification and the owner's conditions ask of Phase 12: a deterministic, bounded, explainable and tested reward integrated with the Phase 11 agent and simulator. It does **not** mean that:
- the reward values, the alignment table or the B/G and C/E assumptions are validated (they are provisional);
- any configuration is optimal, or the simulated Q-tables are useful policies (they are unstable across seeds and open-loop);
- the IoC component has ever paid (no verified source exists);
- a real safety trigger, Controller or action outcome exists (Phase 13 and D-033);
- anything runs on live sessions (offline only).

The open points for later phases are in §12.
