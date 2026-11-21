# Intent-aware reward function (Phase 12)

> **Historical contract — superseded for the adaptive agent by the 2026-11-21 reconstruction (D-211–D-232, `docs/RECONSTRUCTION_PLAN.md`).** `cdp-reward-v1` (D-111–D-128) stays frozen and pinned as the reward of the Phase 12 v1 code and of Phase 13A. Its profile–phase alignment table (D-119) and profile-only risk and overhead terms (D-120, D-121) made the optimal policy a lookup table (RB-2); the replacement is the outcome-based `cdp-adaptive-reward-v1` (D-223, `docs/RL_ADAPTIVE_AGENT.md` §5). Nothing below was changed.

**Code:** `ai_core/rl/intent_reward.py` (reward), `ai_core/rl/reward_scenarios.py` (personas and experiment configurations), `ai_core/rl/simulator.py` (opt-in Phase 12 path), `scripts/phase12/run_phase12.py` (evidence)
**Decisions:** D-111 to D-128 (`docs/DECISIONS.md`) · **Evidence:** `docs/phases/evidence/phase12_*.json` · **Date:** 2026-11-16

Phase 12 is **offline**. The reward feeds the Phase 11 Q-learning agent inside the scripted simulator only. It is not connected to `ai_core.ingest`, applies no deception action, implements no Safety Guard, and ships no IoC source.

**Every number here is provisional.** All weights, component values, caps, the alignment table and the provisional profile sets are experimental starting values, not validated or optimal values (D-111 condition 1). The seven weights and the values marked *proposal* come from the Phase 12 specification. The original proposal document is not in the repository, so the specification is their only recorded source. The other values were proposed in the Phase 12 audit and approved by the project owner.

## 1. Interface

```python
from ai_core.rl import IntentAwareReward, RewardConfig, run_simulation
from ai_core.rl.reward_scenarios import REWARD_SCENARIOS, EXPERIMENTS

src = IntentAwareReward(RewardConfig())            # C0, the baseline configuration
result = run_simulation(seed=20261116, episodes=1000, scenarios=REWARD_SCENARIOS,
                        reward_source=src, allow_project_reward=True)   # opt-in (D-112)
result.transitions[0]["reward_components"]         # the breakdown of one transition
```

| Piece | Notes |
|---|---|
| `compute_reward(evidence, ledger, config) -> (RewardBreakdown, EpisodeLedger)` | Pure function. Raises `RewardError` for invalid evidence, an ended episode, non-consecutive steps, or a total outside the bounds (a defect; never clipped) |
| `IntentAwareReward` | The Phase 11 `RewardSource` protocol. `name` is `cdp-reward-v1` and `is_project_reward` is `True`. It needs `ctx.evidence`, keeps one ledger per `episode_id`, and exposes `last_breakdown` |
| `RewardConfig` | Weights, values, caps, alignment table and provisional profile sets, validated. `DEFAULT_CONFIG` is C0 |
| `RewardEvidence`, `SnapshotFacts`, `IocEvidence` | Derived evidence for one transition: the decision snapshot (`before`) and the snapshot after the action (`after`) |
| `snapshot_facts(build, commands=..., previous_commands=...)` | Facts from a Phase 11 `BuildResult` and the snapshot's cumulative command list. Runs the D-128 growth check |
| `command_types`, `command_delta`, `cumulative_commands` | Command types (`cdp-cmdtype-v1`) and cumulative command evidence (D-115, D-128) |
| `TransitionContext.evidence` | The only Phase 11 interface change: one optional field (default `None`). Test sources ignore it |

**Boundary.** Standard library only. The module never imports `ai_core.classifier`, torch, transformers or numpy, and the guard tests are unchanged. Evidence carries derived values only: durations, counts, command types, labels, outcome and flags, never the session text. Breakdowns, ledgers and logs report *counts* of command types, never their text.

## 2. Formula

```
R = w1·R_engagement + w2·R_command_activity + w3·R_intent + w4·R_alignment + w5·R_ioc
    − w6·C_risk − w7·C_overhead − P_action
```

| Term | Raw value per transition | Per-episode limit | C0 weight | Decision |
|---|---|---|---:|---|
| R_engagement | 10 × (f(d′) − F), with f(d) = min(d / 300 s, 1) | 10 (cumulative cap) | w1 = 1.0 | D-114 |
| R_command_activity | +2 per new command type, plus −1 per repeated no-value transition | +20 novelty cap; −10 repeat floor | w2 = 0.8 | D-115, D-116 |
| R_intent | Sum of the values of newly seen labels | 15 (each label once) | w3 = 1.2 | D-117 |
| R_alignment | +3 aligned, −1 misaligned | +15 positive budget; misalignment not capped | w4 = 0.5 | D-119 |
| R_ioc | +5 per new verified high-confidence match | 4 matches (20) | w5 = 1.0 | D-125 |
| C_risk | 2 when the profile in effect is B or G **and** behaviour is RISKY | per transition | w6 = 2.0 | D-120 |
| C_overhead | 1 when the profile in effect is C or E | per transition | w7 = 0.5 | D-121 |
| P_action | 2 when the action was rejected, failed or expired (fixed, unweighted) | per transition | — | D-122 |

Every term is computed separately before the total. Each log line holds the raw and the weighted value of every term, the flags, the counts and the reason codes.

## 3. Evidence

**Profile in effect (D-113).** Alignment, risk and overhead are judged on the profile in effect *after* the action:
- an applied action 1–8 puts its target profile in effect;
- No-op keeps the profile in effect;
- a rejected, failed or expired action leaves it unchanged;
- re-selecting the profile already in effect counts as applied.

Every episode starts in `PROFILE_A`. The profile in effect lives in the ledger, not in the 144-state encoding, so the agent cannot observe it.

**Decision state.** The phase (alignment) and the behavioural risk (risk, forfeit, `SAFE_BASELINE` alignment) are those of the state in which the action was chosen, decoded from the state ID the agent used.

**Baseline rule (D-111).** Evidence already present at the episode's first decision is recorded as seen and never paid, because no action caused it. This covers the dwell time, command types, labels and IoC IDs. If the dwell time is unknown at that point, the first *known* dwell time becomes the baseline (D-114). If the command list is unavailable at the first decision, the first available list becomes the baseline and is not paid (reason `commands_baseline`).

**Cumulative command evidence (D-128).**
- The growth check runs only on cumulative snapshots: the complete list of a session's non-empty commands at one snapshot. In the simulator that is a scenario step's list; in a later live phase it would be the session's non-empty Phase 7 `get_commands` rows.
- *Growth* means every command of the previous cumulative snapshot is still present, compared by exact text and counted with multiplicity. Order is not required, because a late event can land before commands already seen.
- Only a snapshot that has lost a command is invalid. A snapshot with no new commands is valid.
- Incremental events that carry only new commands are never rejected: `cumulative_commands(previous, new_inputs)` rebuilds the cumulative list first, skipping empty inputs exactly as Phase 7 does (`command.strip() == ""`).

## 4. Components

**Engagement (D-114).** The dwell time is the D-098 session duration (`last_activity_at_utc − started_at_utc`, in integer µs, event time). F is the largest f already accounted for. Each transition pays 10 × max(0, f(d′) − F), then sets F = max(F, f(d′)). An unknown d′ pays 0 (`engagement_duration_unknown`), and a later known dwell catches up once, never twice. Once the 300 s reference is reached, nothing more is paid (`engagement_cap_reached`).

**Command type `cdp-cmdtype-v1` (D-115).**
- Each non-empty command is split on `;`.
- Each segment goes through Phase 7 `build_full_session`.
- The type is the part of the segment's first token after the last `/`.

So `cd /tmp; wget http://…` gives `cd` and `wget`, `/usr/bin/python3` gives `python`, and `!!` gives no type. Pipelines and `&&` lists are not split (a known limit, as in D-100).

Every type not yet seen in the episode pays +2, up to 20. A repeated type never pays again. Types that match a `cdp-behavior-v1` indicator count like any other type. Without a command list there is no novelty and no repeat penalty (`commands_unavailable`), and novelty is never derived from the command count.

**Repeated no-value activity (D-116).** A transition is repeated no-value when the snapshot after the action added at least one non-empty command but brought no new type, no new label and no new IoC. Items forfeited under D-118 still count as new. It adds −1 raw to R_command_activity, down to −10 raw per episode (`repeat_no_value`, then `repeat_floor_reached`).

**Intent (D-117).** Labels come from the classification of the snapshot after the action:
- a model `ok` result: its `predicted_labels`;
- a rule-fallback `degraded` result: its labels, by presence only.

A model `uncertain` result pays 0 (`intent_no_predicted_labels`). Rule `uncertain`, `failed`, no classification and invalid results pay 0 with the builder's D-101 reason code. Harmless is never inferred.

Each label is credited once per episode, even if it disappears and comes back. Values are Execution 5, Persistence 4, Discovery 3, Defense Evasion 2, Other 1, Harmless 0 and Impact 0 (proposal). Probabilities and `rule_score` never scale the reward (D-015).

**Phase alignment `cdp-align-v1` (D-119), provisional.**

| Profile in effect | RECON | EXPLOIT | PERSIST |
|---|:-:|:-:|:-:|
| `PROFILE_A` default/low interaction | aligned | — | — |
| `PROFILE_B` high engagement | — | aligned | aligned |
| `PROFILE_C` delayed response *(EXPLOIT: low confidence)* | — | aligned | — |
| `PROFILE_D` decoy-rich | aligned | — | aligned |
| `PROFILE_E` verbose output *(RECON: low confidence)* | aligned | — | — |
| `PROFILE_F` persona/banner | aligned | — | — |
| `PROFILE_G` contextual responses | — | aligned | aligned |
| `SAFE_BASELINE` (action 1) | aligned iff RISKY | aligned iff RISKY | aligned iff RISKY |

"—" means misaligned. No-op takes the value of the profile it keeps. Aligned decisions pay +3 from a positive budget of 15 per episode; a partial remainder is paid, then 0 (`alignment_budget_spent`). Misaligned decisions pay −1, with no cap.

**IoC (D-125).** Evidence is `unavailable` in every Phase 12 run, experiment and evidence file, so R_ioc = 0 (`ioc_unavailable`). When a future verified source supplies evidence, only matches marked verified and in confidence category `high` count. Each opaque match ID pays +5 once per episode, up to 4 matches. No IoC data, matcher, feed or network service exists. Synthetic matches appear only in unit tests, labelled `synthetic-unit-test`.

**Risk (D-120).** C_risk = 2 when the profile in effect is `PROFILE_B` or `PROFILE_G` **and** the decision state's behavioural risk is RISKY. B and G are **provisional risk-exposing profiles: an assumption drawn from their documented meanings, not a measured outcome.** The attacker's behavioural risk on its own is logged (`attacker_risk`) but not penalised.

**Risk forfeit (D-118).** In the same condition, the transition's new command types, labels and IoC IDs are marked as seen but not paid. They are counted as `forfeited_*` and never paid later. Engagement, alignment and the penalties are unaffected.

**Overhead (D-121).** C_overhead = 1 on every transition in which `PROFILE_C` or `PROFILE_E` is in effect, including No-op keeping it. These are **provisional resource-cost proxies, not measurements.**

**Action outcome (D-122).** Outcomes are `applied`, `rejected`, `failed` and `expired`. A rejected, failed or expired action costs P_action = 2, and the profile does not change. No-op is always `applied`; evidence claiming otherwise is invalid. `requested`, or `accepted` without `applied`, never counts as applied.

## 5. Terminal transitions and the safety trigger

| End | Engagement, command activity, intent, IoC | Alignment, risk, overhead, P_action | Q-update |
|---|---|---|---|
| `session_closed`: the decision taken on the closing snapshot | 0 | 0 (nothing can be applied; not a failure) | terminal, target = r |
| `max_steps`: truncation | 0 (no next snapshot) | apply | terminal, target = r (Phase 11 behaviour kept; it biases values) |
| `safety_guard`: the transition into a scripted trigger | 0, and positive alignment is 0 too | misalignment, repeat penalty, risk, overhead and P_action apply | terminal, target = r |

Once an episode ends, its ledger is closed, and any further request for it raises `RewardError`.

**Safety trigger (D-124).** The trigger is a **scripted simulation input only**: a boolean on a Phase 12 scenario step. Nothing derives it from features, labels, risk, scores or thresholds. No Safety Guard is implemented, D-033 stays Open, and the agent cannot request or veto it (D-029).

## 6. Bounds and validation (D-126)

No clipping is applied: the bounds hold by construction. `RewardConfig.transition_bounds()`, `episode_positive_max()` and `episode_negative_min(N)` compute them for any configuration. `compute_reward` raises if a breakdown ever exceeds them.

| C0 bound | Value | Reached? |
|---|---:|---|
| Per transition, maximum | +65.5 | Yes, with synthetic IoC matches in a unit test. With IoC unavailable the highest reachable value is +45.5 |
| Per transition, minimum | −7.8 | No. The reachable minimum is −7.3, because risk (B/G) and overhead (C/E) cannot apply to the same profile |
| Per episode, maximum | +71.5 (+51.5 while IoC is unavailable) | — |
| Per episode, minimum | −8 − 7·N for N decisions | — |

**Invalid evidence raises `RewardError`:**
- NaN, ±inf, or a bool where a number is expected;
- a float dwell time, or negative durations or counts;
- unknown or repeated labels, unknown outcomes or ends;
- No-op not `applied`;
- a closed-session decision with an outcome;
- a truncated transition with a next snapshot;
- a command list that lost commands;
- an ended episode, or non-consecutive steps.

The simulator lets the error propagate, so the Q-table is never updated with an unchecked reward. Configuration values must be finite, weights and caps ≥ 0, Impact and Harmless worth 0, and profile names known.

**Missing evidence is not invalid.** The affected term pays 0 with its own reason code.

**Reason codes:**
- general: `baseline_at_first_decision`, `no_next_snapshot`, `closed_session_decision`
- engagement: `engagement_duration_unknown`, `engagement_baseline`, `engagement_cap_reached`
- command activity: `commands_unavailable`, `commands_baseline`, `novelty_cap_reached`, `repeat_no_value`, `repeat_floor_reached`
- intent: `intent_no_predicted_labels`, plus the builder's `classification_none`, `classification_failed`, `classification_fallback_uncertain`, `classification_invalid`
- IoC: `ioc_unavailable`, `ioc_unverified_or_not_high_ignored`, `ioc_cap_reached`
- risk and safety: `risk_forfeit`, `safety_trigger_positive_terms_zeroed`
- alignment and outcome: `alignment_budget_spent`, `action_rejected`, `action_failed`, `action_expired`

## 7. Simulator integration (D-112)

`run_simulation(..., allow_project_reward=False, reject_rate=0.0, fail_rate=0.0)`:

- **Default.** A project reward source is refused, and Phase 11 logs and tables are byte-identical: seed 20261116 with 500 episodes still gives log `fe6444a6…f78e` and table `fdd7ab58…9010`.
- **`allow_project_reward=True`.**
  - Evidence is built per transition from the two observation builds the simulator already makes and from the scenario step's cumulative command list.
  - Log lines gain `outcome` and `reward_components`.
  - Episode summaries hold `total_reward`, `transitions`, `final_dwell_us` and `weighted_components`.
  - A scripted trigger ends the episode with `safety_guard`.
- **Outcomes.** For each decision with action 1–8, one draw from `random.Random(f"{seed}:outcomes")` gives `rejected` with probability `reject_rate`, `failed` with probability `fail_rate`, and `applied` otherwise. The decision on a closed session has no outcome. The three Phase 11 generators are untouched.
- **Open-loop.** The scripts never react to the agent's actions.

## 8. Scenarios and experiment configurations

**Personas (`REWARD_SCENARIOS`).**
- The five Phase 11 personas, redeclared with cumulative command lists. Their text, counts, times and classifications equal the originals; a test checks this.
- `repeat_farmer`: the same two commands for 395 s, which reaches the repeat floor and the engagement cap.
- `long_dwell`: 900 s with few commands and an unclassified start.
- `risky_safety_trigger`: download, execute and persistence attempts, with a scripted trigger on the fourth snapshot.

All are synthetic, benign `section0-v1` fixed points with `example.invalid` hosts.

**Configurations (`EXPERIMENTS`, D-127).** Unlisted weights are as in C0.

| Name | Weights w1–w7 | Outcome rates |
|---|---|---|
| C0 baseline (proposal) | 1.0, 0.8, 1.2, 0.5, 1.0, 2.0, 0.5 | 0 |
| C1 intelligence-heavy | w2 1.6, w3 2.4 | 0 |
| C2 safety-heavy | w6 4.0, w7 1.0 | 0 |
| C3 no alignment | w4 0 | 0 |
| C4 engagement only | w1 1.0, others 0 | 0 |
| C5 uniform | all 1.0 | 0 |
| R1 | as C0 | 5% rejected, 5% failed |

Seeds 20261116 to 20261120. Each run trains for 1,000 episodes with α 0.1, γ 0.9, ε 0.1, `max_steps` 50 and jitter 0.2. A frozen greedy evaluation (ε = 0) then runs one episode per scenario on a copy of the trained table.

## 9. Commands

```bash
.venv/bin/python -m pytest -q tests/unit/test_reward_components.py tests/unit/test_reward_function.py tests/integration/test_phase12_reward_sim.py
.venv/bin/python scripts/phase12/run_phase12.py all     # components, experiment, determinism
```

| File | Content |
|---|---|
| `phase12_components.json` | C0 configuration and bounds; bounds of every configuration; worked examples; brute-force bounds over every profile × state × action × outcome × end; single-step terms by phase, risk and profile |
| `phase12_experiments.json` | Per configuration and seed: reward per episode and per scenario, weighted components, action frequencies, states and pairs visited, repeated-command steps, session duration, risk and safety outcomes, failed and rejected actions, frozen evaluation, greedy-policy descriptors, greedy policy by state across seeds |
| `phase12_determinism.json` | Phase 11 default path reproduced; byte-identical log files; every run repeated with identical log, table and evaluation hashes; different seeds differ |

Per-step logs go to the git-ignored `reports/phase12/`.

## 10. Limitations and assumptions

1. **Provisional values.** Every weight, value, cap, the alignment table and the B/G and C/E sets are hypotheses. The B/G and C/E sets are assumptions drawn from the documented action meanings, not measurements. No configuration is validated or optimal.
2. **Open-loop simulator.** Engagement, novelty, intent and IoC do not depend on the action, so learned policies mostly reflect alignment, risk, overhead and action failures. Simulated results show that the mechanics work; they are not evidence of deception effectiveness.
3. **The reward sees more than the state.** Budgets, seen items and the profile in effect are not in the 144 states, so Q-values average over histories.
4. **Credit assignment.** Attacker activity after a decision is credited to that decision, although the scripts do not react to it.
5. **IoC is inactive, and the safety trigger is scripted.** Both wait for a verified source and for D-033.
6. **Rule-only intent in the container.** The `ai-core` image has no torch, so intent comes from rule labels by presence. After about 15 commands the model's labels stop changing (128 tokens), so intent dries up.
7. **Truncation bias.** `max_steps` is treated as terminal, as in Phase 11.
8. **Command-type limits.** Pipelines and `&&` lists are not split, and base64 payloads are typed by their decoded first command (the `section0-v1` behaviour).
