# Observation Builder and tabular Q-learning (Phase 11)

> **Historical contract — superseded for the adaptive agent by the 2026-11-21 reconstruction (D-211–D-232, `docs/RECONSTRUCTION_PLAN.md`).** This document specifies the Phase 11 v1 code (`ai_core/observations/`, `ai_core/rl/`, 144-state `cdp-state-v1`, offline agent), which stays frozen, pinned and tested as the basis of the Phase 13A/13B evidence. The live agent's contract is `docs/RL_ADAPTIVE_AGENT.md` (state `cdp-adaptive-state-v1`, D-221; online masked learner, D-216). Nothing below was changed.

**Code:** `ai_core/observations/` (features, behavioural indicators, builder, encoder) and `ai_core/rl/` (actions, agent, persistence, reward interface, controller port, pipeline, simulator)
**Contracts:** `phase0_contracts/schemas/observation.schema.json` v1.0 and `action-request.schema.json` v1.0; input is `classification-result.schema.json` v1.1
**Decisions:** D-095 to D-110 (`docs/DECISIONS.md`) · **Evidence:** `docs/phases/evidence/phase11_*.json` · **Date:** 2026-11-16

Phase 11 is **offline**. Nothing here is connected to `ai_core.ingest`, no classification cadence is activated (D-072 stays provisional), nothing writes to the Phase 7 database, and nothing reaches the Controller, Cowrie, the network or the host. All thresholds and weights are experimental starting parameters, not validated facts.

## 1. Interface

```python
from ai_core.classifier import ClassifierRouter, ClassificationMetadata   # caller side only
from ai_core.rl import DecisionPipeline, QLearningAgent, LearningParams

router = ClassifierRouter()
pipe = DecisionPipeline(QLearningAgent(LearningParams(), seed=7))     # recording controller port by default
row = get_session(conn, session_id)                                    # Phase 7 row, read only
result = router.classify(row["session_id"], row["full_session"], ClassificationMetadata.from_session(row))
decision = pipe.decide(row, result.to_dict())     # or pipe.decide(row, None) before the first classification
decision.build.observation.to_dict()              # Phase 0 observation v1.0
decision.build.derivation.to_dict()               # why each feature has its value
decision.request.to_dict()                        # Phase 0 action-request v1.0
decision.submission.status                        # always "requested" in Phase 11
```

| Piece | Module | Notes |
|---|---|---|
| `ObservationBuilder.build(session_row, classification, memory)` | `observations/builder.py` | Returns `BuildResult(observation, derivation, memory)`. Never raises on a bad classification; raises `ObservationInputError` for a structurally invalid session row |
| `encode(StateFeatures)` / `decode(state_id)` / `all_states()` | `observations/encoder.py` | `cdp-state-v1`, IDs 0–143 |
| `assess_behavior(full_session)` | `observations/behavior.py` | `cdp-behavior-v1` |
| `REGISTRY` (`ActionRegistry`) | `rl/actions.py` | Nine actions; `validate(action_id, parameters)` |
| `QLearningAgent.select_action(state)` / `.update(s, a, r, s', terminal)` | `rl/agent.py` | ε-greedy and Bellman update |
| `save_qtable` / `load_qtable` / `load_or_create` | `rl/store.py` | `cdp-qtable` v1 JSON |
| `RewardSource` and test sources | `rl/reward.py` | Interface and test sources. The project reward is `rl/intent_reward.py` (Phase 12, `docs/REWARD_FUNCTION.md`) |
| `ActionRequest`, `ControllerPort`, `RecordingControllerPort` | `rl/controller_port.py` | Phase 13 supplies the real port, `controller.ExecutingControllerPort` (`docs/CONTROLLER_ACTION_EXECUTION.md`); the default stays the recording port |
| `DecisionPipeline.decide(row, classification)` | `rl/pipeline.py` | Holds per-session carry-over in memory |
| `run_simulation(seed=..., episodes=...)` | `rl/simulator.py`, `rl/scenarios.py` | Offline scripted episodes |

**Boundary (D-105).** Both packages are standard library only. They never import `ai_core.classifier`, torch, transformers or numpy, so the Phase 7 guard tests are unchanged. They take the classification as its v1.1 **dict**. The router is created and called by the caller (a test or `scripts/phase11/run_phase11.py`). `tests/integration/test_phase11_pipeline.py` checks in a fresh interpreter that importing both packages loads none of those modules.

## 2. Inputs

**Session row.** These fields of `ai_core.sessions.manager.get_session()` are used, and nothing is re-derived:

| Field | Use | If invalid |
|---|---|---|
| `session_id` | Correlation; must match the classification's | `ObservationInputError` |
| `command_count` | Non-empty commands (D-059): profile, depth | `ObservationInputError` |
| `full_session`, `full_session_rule` | Behavioural indicators; the rule must be `section0-v1` when text is present | `ObservationInputError` |
| `started_at_utc`, `last_activity_at_utc` | Duration = last − start, in integer µs (event time) | Missing or unparseable: documented defaults |

**Classification dict.** It is checked against the schema v1.1 rules the builder relies on. The builder then classifies it as one of:

| Result | Used as | Reason code when not usable |
|---|---|---|
| `distilbert*` with `ok` or `uncertain` and consistent scores | Model result (probabilities) | — |
| `rule_fallback` / `degraded` with 1/0 rule scores matching the labels | Rule result (label presence only) | — |
| `rule_fallback` / `uncertain` (no rule matched) | No usable classification | `classification_fallback_uncertain` |
| `none` / `failed` (any failure category) | No usable classification | `classification_failed` |
| `None` (not classified yet) | No usable classification | `classification_none` |
| Anything malformed or inconsistent (wrong schema version, another session's ID, labels not matching scores, NaN, Harmless in a rule result, ...) | No usable classification | `classification_invalid` |

## 3. Feature derivation

| Feature | Rule | Decision |
|---|---|---|
| **Threat tier** | Model result: R = max over all 7 labels of w × p. Rule result: R = max w over matched labels. Weights: Impact, Persistence, Defense Evasion 1.0 · Execution 0.8 · Discovery 0.5 · Other 0.4 · Harmless 0.0. **LOW R < 0.3 · MEDIUM 0.3 ≤ R < 0.7 · HIGH R ≥ 0.7.** Sub-threshold probabilities count (R is a risk, not a decision) | D-095 |
| **Session phase** | Active labels = predicted labels of a model `ok` or rule `degraded` result. Discovery→RECON; Execution, Impact→EXPLOIT; Persistence, Defense Evasion→PERSIST; Other and Harmless→none. Several: PERSIST > EXPLOIT > RECON. None mapped: last reliable phase, otherwise RECON | D-096 |
| **Attacker profile** | AUTOMATED iff duration > 0, count ≥ 1 and count/minute > 10, evaluated as `6·10⁶·count > duration_µs`; exactly 10/minute is HUMAN. Undefined (missing timestamps, duration ≤ 0, no commands): HUMAN plus `profile_rate_undefined`. A heuristic, not identity (UI: Automated-like / Interactive-like) | D-098 |
| **Behavioural risk** | RISKY iff a `cdp-behavior-v1` indicator matches whole tokens (section 4); otherwise SAFE | D-100, D-109 |
| **Engagement depth** | DEEP iff duration ≥ 60 s AND count ≥ 5; otherwise SHALLOW. Missing timestamps: SHALLOW plus `depth_duration_unknown` | D-099 |
| **Model confidence** | Model `ok`: HIGH iff the lowest predicted-label probability ≥ 0.7. Everything else (model `uncertain`, any rule result, failed, none): LOW | D-097 |

**Threat versus confidence.** These are separate quantities. Discovery 0.99 + Harmless 0.9 gives MEDIUM threat with HIGH confidence. Impact 0.75 + Harmless 0.55 gives HIGH threat with LOW confidence. Harmless 0.99 alone gives LOW threat with HIGH confidence. Harmless is an ordinary label: in the training data, 90% of the sessions labelled Harmless also carry an attack label (`CLASSIFIER_ROUTER.md` §3). It lowers nothing and raises nothing.

**No usable classification (D-101).** The threat tier is the session's last reliable tier (from an earlier model result or rule result), otherwise **MEDIUM**. The phase follows D-096, and confidence is LOW. The state is still one of the 144. The derivation says `classification_available: false` with the reason code, so the unknown case stays distinguishable. Harmless is never inferred.

**Carry-over.** `SessionMemory(last_reliable_phase, last_reliable_tier)` is returned by every build and held by `DecisionPipeline` per session, in memory only (`forget(session_id)` drops it).

## 4. Behavioural indicators (`cdp-behavior-v1`)

Indicators match whole tokens of the `section0-v1` text, case-sensitively. There is no substring matching (D-109). A `path` pattern matches a token equal to the name or ending in `/name`. A match records an **attempt** inside Cowrie's emulated shell, never a modification of any system. Cowrie event types are not used: the download/upload event names are unverified for the pinned image.

| ID | Attempt | Patterns (section0-v1 form) |
|---|---|---|
| B-DL-001 | Download/transfer tool | path `wget`, `curl`, `tftp`, `ftpget`, `scp` |
| B-EX-001 | Permission change | path `chmod` |
| B-RM-001 | File deletion | path `rm` |
| B-HI-001 | Shell-history tampering | sequences `history -c`, `unset HISTFILE`, `export HISTFILE` |
| B-PE-001 | Crontab modification | path `crontab` not followed by `-l` |
| B-PE-002 | SSH authorized-keys file referenced | path `.ssh/authorizedkeys` (cleaning removes `_`) |
| B-PW-001 | Password change | token `passwd` (so `/etc/passwd` does not match), path `chpasswd` |

Evidence returned is the rule's own pattern, never raw input. Known limits: a command that cleaning glues to other text (`echo x|chpasswd` becomes one token) is missed, and reading the authorized-keys file also counts. All 14 captured lab sessions are SAFE.

## 5. State encoding (`cdp-state-v1`)

```
state_id = ((((t*3 + p)*2 + a)*2 + b)*2 + e)*2 + c          0 <= state_id <= 143
t threat_tier LOW 0 MEDIUM 1 HIGH 2 · p session_phase RECON 0 EXPLOIT 1 PERSIST 2
a attacker_profile AUTOMATED 0 HUMAN 1 · b behavioral_risk SAFE 0 RISKY 1
e engagement_depth SHALLOW 0 DEEP 1 · c model_confidence LOW 0 HIGH 1
```

State 0 is LOW/RECON/AUTOMATED/SAFE/SHALLOW/LOW; state 143 is HIGH/PERSIST/HUMAN/RISKY/DEEP/HIGH. The full table is in `phase11_states.json`. Features must be members of their own enum. `ModelConfidence.LOW` is rejected as a threat tier even though both equal `"LOW"`. Changing the order or a value list is a new encoding version and makes saved Q-tables incompatible.

## 6. Action registry (`cdp-actions-v1`)

| ID | Code | Effect | Target profile | Phase 0 alias |
|---:|---|---|---|---|
| 0 | `NO_OP` | none (keep the exact current profile) | — | `NO_OP` |
| 1 | `RETURN_TO_SAFE_PROFILE` | set_profile | `SAFE_BASELINE` (restricted) | `RETURN_TO_SAFE_PROFILE` |
| 2 | `PROFILE_A_DEFAULT_LOW_INTERACTION` | set_profile | `PROFILE_A` | same |
| 3 | `PROFILE_B_HIGH_ENGAGEMENT` | set_profile | `PROFILE_B` | `PROFILE_B_HIGH_INTERACTION_AGGRESSIVE` |
| 4 | `PROFILE_C_DELAYED_RESPONSE` | set_profile | `PROFILE_C` (bounded delay; max set by the Controller) | same |
| 5 | `PROFILE_D_DECOY_RICH` | set_profile | `PROFILE_D` | same |
| 6 | `PROFILE_E_VERBOSE_OUTPUT_TELEMETRY` | set_profile | `PROFILE_E` (audit logging unchanged) | `PROFILE_E_VERBOSE_LOGGING` |
| 7 | `PROFILE_F_PERSONA_BANNER` | set_profile | `PROFILE_F` | `PROFILE_F_MISLEADING_BANNER` |
| 8 | `PROFILE_G_CONTEXTUAL_RESPONSES` | set_profile | `PROFILE_G` (allowlisted templates; set by the Controller) | `PROFILE_G_CUSTOM_COMMAND_RESPONSES` |

- No-op, `SAFE_BASELINE` and `PROFILE_A` are three distinct outcomes.
- No action takes parameters (`{}` only), so no action can carry a command string.
- Every action leaves audit logging unchanged.
- Every entry is `controller_support: not_implemented` until a profile key is bound to verified Cowrie behaviour. Phase 13 found no verified mechanism in the pinned deployment, so the flag stays.
- **Containment is not an action** (D-029). Nothing blocks a source IP, ends or disconnects a session, changes firewall rules, or requests or vetoes containment.

## 7. Q-learning

- Q-table 144 × 9, initialised to 0.0, with visit counts. α = 0.1, γ = 0.9, ε = 0.1 are configurable (`LearningParams`, validated: 0 < α ≤ 1, 0 ≤ γ ≤ 1, 0 ≤ ε ≤ 1). ε is constant in Phase 11; use ε = 0 for a frozen evaluation.
- **All nine actions are available in every state** (D-110). There is no masking.
- **Selection.** One `random()` draw. Below ε, explore: `randrange(9)`. Otherwise exploit: the highest Q-value, and ties are broken by `randrange(len(ties))`. The agent uses its own `random.Random(seed)`, never the global generator, so a fixed seed reproduces every choice. `greedy_action(s)` gives the deterministic lowest-ID best action for reporting.
- **Update.** `Q(s,a) ← Q(s,a) + α[r + γ·max_{a'∈all 9} Q(s',a') − Q(s,a)]`. A terminal transition uses target `r`. States and actions are validated. The reward must be a finite int or float (bool, NaN and ±inf are rejected). A non-finite result is rejected and the table is left unchanged.
- Rewards arrive through `update`'s argument. Phase 11 only defines `RewardSource` and test sources (`ScriptedTestReward`, `TableTestReward`, `ConstantTestReward`, all with `is_project_reward = False`). The project reward function is Phase 12: `intent_reward.IntentAwareReward` (`cdp-reward-v1`, D-111 to D-128, `docs/REWARD_FUNCTION.md`). It uses the same protocol plus the optional `TransitionContext.evidence` field, and the agent, its update and the Q-table are unchanged.
- The agent is not thread-safe: one owner (the single AI Core writer).

## 8. Persistence (`cdp-qtable` v1)

- **Location:** `$STATE_DIR/qtable.json`, default `data/app/state/qtable.json` (git-ignored; compose mounts it for ai-core).
- **Contents:** one JSON object with `format`, `format_version`, `state_encoding` (version, order, values), `actions` (registry IDs, codes, names, descriptions), `params`, `q_values` (144 × 9), `visit_counts`, `created_at_utc`, `updated_at_utc`, and `sha256` over the canonical JSON of the rest. Floats round-trip exactly. No session text or secrets are stored.
- **Writes:** temp file in the same directory, then flush, `fsync`, `os.replace` and a directory `fsync`. A failure leaves the previous file intact and removes the temp file. Invalid data (non-finite) is refused before the disk is touched. The file is created with mode 0600.
- **Loads:**
  - `QTableMissingError` for no file.
  - `QTableCorruptError` for an unreadable file, checksum mismatch, wrong shape, non-finite or wrongly typed values, or unexpected fields.
  - `QTableIncompatibleError` for a different format version, state encoding or action registry.
  - Nothing is repaired or reinitialised automatically. `load_or_create` returns a new table only when the file is missing, and writes nothing.

## 9. Simulator

- `run_simulation(seed, episodes, scenarios=SCENARIOS, params, max_steps=50, jitter=0.2, reward_source, agent, classify, log_path)`.
- **Personas** (`rl/scenarios.py`): `bot_recon_burst`, `bot_dropper`, `interactive_persistence`, `classifier_outage` (none, rule, rule-uncertain, failed), `impact_attempt`. Together they cover all seven labels and every result kind. Texts are synthetic, benign, `section0-v1` fixed points; hosts are `example.invalid`.
- **Open-loop:** the scripts do not react to actions.
- **Seeds:** three generators are derived from the seed (agent, timing jitter, IDs), and all times are simulated. The same seed gives byte-identical JSONL logs and an identical table.
- **Log fields:** each line has `episode_id`, `scenario`, `step`, `session_id`, `state_id`, `state_features`, `action_id`, `action_code`, `action_description`, `selection_mode`, `reward`, `reward_source`, `next_state_id` (null when terminal), `next_state_features`, `previous_q`, `target`, `updated_q`, `terminal`, `terminal_reason` (`session_closed` or `max_steps`), `classification_available` and `classification_reason`.
- **No side effects:** no commands, network, host, firewall or Cowrie. It writes one file, only when `log_path` is given.
- **Limits of the evidence:** simulated results show that the mechanics work. They are not evidence of real-world effectiveness.
- **Phase 12 options (D-112):** `allow_project_reward=True` runs the project reward, adding `outcome` and `reward_components` to each line, simulated outcomes (`reject_rate`, `fail_rate`) and the terminal reason `safety_guard` for a scripted trigger. With the default the simulator refuses a project reward, and Phase 11 logs stay byte-identical. See `docs/REWARD_FUNCTION.md` §7.

## 10. Evidence and commands

```bash
.venv/bin/python -m pytest -q tests/unit/test_observation_features.py tests/unit/test_observation_builder.py tests/unit/test_state_encoder.py tests/unit/test_action_registry.py tests/unit/test_qlearning.py tests/unit/test_qtable_store.py tests/unit/test_simulator.py tests/unit/test_phase11_schemas.py tests/integration/test_phase11_pipeline.py
./.venv-ml/bin/python -m pytest -q tests/unit/test_phase11_schemas.py tests/integration/test_phase11_real.py -s
./.venv-ml/bin/python scripts/phase11/run_phase11.py all     # states, simulate, replay (rules + auto), bench
```

| File | Content |
|---|---|
| `phase11_states.json` | All 144 states with features, round-trip checks, the action registry and rule versions |
| `phase11_simulator.json` | Same-seed byte-identical logs, different-seed difference, Q-table save/reload, run summary |
| `phase11_integration_rules.json`, `phase11_integration_distilbert.json` | Fixture replay through the rules-only and the real router; per-session features, state and action; Phase 7 store unchanged |
| `phase11_benchmark.json` | Latency of build, select, update, decide, save and load; simulator throughput |

## 11. Limitations

1. **Thresholds, weights and indicators are hypotheses.** They have not been calibrated against labelled prefixes or live traffic.
2. **The `ai-core` image has no torch,** so in the container every result is a rule result and model confidence is always LOW. Half of the state space (HIGH confidence) is reachable only with the model (`.venv-ml`).
3. **The model reads only the first 128 tokens,** so after about 15 commands threat, phase and confidence stop changing; only profile, risk and depth evolve. Early prefixes are often Harmless (Phase 10).
4. **Not connected to live ingestion.** A cadence decision (D-072 / Policy C) and records for predictions and decisions are needed first. Carry-over memory is per process and not persisted.
5. **Behavioural indicators are command-token only**, with the glued-token and read-also-counts limits above. Event-type indicators need the Cowrie event names verified first.
6. **No action is applied by default.** The recording port reports `requested`. Phase 13's `controller.ExecutingControllerPort` reports the controller's final status instead, but no profile has a verified Cowrie binding, so profile actions are rejected as `profile_unsupported` and only No-op is applied (`docs/CONTROLLER_ACTION_EXECUTION.md`).
7. **The simulator is synthetic and open-loop** with test rewards. Its Q-values are not a trained policy.
