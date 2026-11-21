# Phase 11 Report — Observation Builder and Q-Table

> **Historical report (Phase 11 v1).** The verdict and evidence below are unchanged. The work it reports is superseded for the live agent by Phase 11 v2 (2026-11-21 reconstruction (D-211–D-232, `docs/RECONSTRUCTION_PLAN.md`)).

**Date:** 2026-11-16 · **Branch:** `phase11-observation-qtable` (from `37fc367`; nothing staged, committed or pushed) · **Decision: READY**
**Governing documents:** `docs/phases/PHASE11_SPECIFICATION.md`, playbook Phase 11, `DECISIONS.md` D-095 to D-110 (approved by the project owner in chat on 2026-11-16, with conditions), contract `docs/RL_OBSERVATION_QLEARNING.md`.

## 1. Audit findings (summary)

The audit was presented before any file was changed, and the owner approved it with eight conditions plus four clarifications. Every condition is reflected in D-095 to D-110.

- **Reused:**
  - the Phase 7 session row (timing, command count, `full_session`);
  - the Phase 9 result contract v1.1, taken as a dict;
  - the Phase 0 `observation` and `action-request` schemas;
  - `STATE_DIR` from compose;
  - the Phase 9 test fakes.
- **Conflicts found and how they were resolved:**
  - The classifier-isolation guard → the new packages read the result dict, and the guard is unchanged (D-105).
  - There is no Controller yet → a recording port only (D-106).
  - The Phase 10 report requires an explicit "unknown" state, but the 144 states have no such value → D-101.
  - The live checkpoint policy is undecided → Phase 11 stays offline (D-107).
  - Phase 0 action names differ from DECISIONS → DECISIONS meanings, with the Phase 0 names kept as aliases (D-103).
  - Risk, confidence, behaviour, duration, ε and tie rules were undefined → D-095 to D-102.
  - Cowrie download event names are unverified → command tokens only (D-100, D-109).

## 2. Components implemented

| Component | Location | Decisions |
|---|---|---|
| Six feature rules (each a separate pure function) | `ai_core/observations/features.py` | D-095–D-099 |
| Behavioural indicators `cdp-behavior-v1` (token-based) | `ai_core/observations/behavior.py` | D-100, D-109 |
| Observation Builder (result-dict validation, unknown handling, carry-over) | `ai_core/observations/builder.py` | D-096, D-101, D-105 |
| Deterministic encoder/decoder `cdp-state-v1` | `ai_core/observations/encoder.py` | D-102 |
| Nine-action registry `cdp-actions-v1` | `ai_core/rl/actions.py` | D-103, D-029 |
| ε-greedy agent and Bellman update | `ai_core/rl/agent.py` | D-102, D-110 |
| Q-table persistence `cdp-qtable` v1 | `ai_core/rl/store.py` | D-104 |
| Reward interface and test sources (no project reward) | `ai_core/rl/reward.py` | D-108 |
| Action request and controller port (recording only) | `ai_core/rl/controller_port.py` | D-106 |
| Decision pipeline (builder → encoder → agent → port) | `ai_core/rl/pipeline.py` | D-105–D-107 |
| Offline simulator and scripted personas | `ai_core/rl/simulator.py`, `scenarios.py` | D-108 |
| Evidence script | `scripts/phase11/run_phase11.py` | — |

All runtime code is standard library only, so it runs in the stdlib-only `ai-core` image.

## 3. Six-feature state schema

| Feature | Values | Rule (summary) |
|---|---|---|
| Threat tier | LOW / MEDIUM / HIGH | R = max(w·p); weights Impact, Persistence, Defense Evasion 1.0, Execution 0.8, Discovery 0.5, Other 0.4, Harmless 0. **LOW R < 0.3, MEDIUM 0.3 ≤ R < 0.7, HIGH R ≥ 0.7.** Rule results use label presence |
| Session phase | RECON / EXPLOIT / PERSIST | Most advanced mapped label; Other and Harmless map to none; then last reliable phase, otherwise RECON |
| Attacker profile | AUTOMATED / HUMAN | Above 10 commands/minute over the event-time duration (exactly 10 is HUMAN); undefined is HUMAN |
| Behavioural risk | SAFE / RISKY | Any `cdp-behavior-v1` token indicator (an *attempt*, never a modification) |
| Engagement depth | SHALLOW / DEEP | DEEP iff ≥ 60 s AND ≥ 5 commands; unknown duration is SHALLOW |
| Model confidence | LOW / HIGH | HIGH iff model `ok` and the lowest predicted probability ≥ 0.7 |

**No usable classification** (none, rule-uncertain, failed, invalid) → threat is the last reliable tier, otherwise MEDIUM; phase as above; confidence LOW; `classification_available: false` plus a reason code. It is never read as Harmless.

## 4. Evidence for all 144 states

- **Encoding:** `state_id = ((((t·3+p)·2+a)·2+b)·2+e)·2+c`.
- **Tests:** `test_state_encoder.py` encodes all 3·3·2·2·2·2 = 144 combinations. Results:
  - the IDs are exactly 0–143, with no gaps or collisions;
  - every ID decodes back to its features and re-encodes to itself;
  - every state is checked against the written formula;
  - IDs −1, 144, `True`, `1.0` and `"3"` are rejected, as are plain strings and a value from the wrong enum (`ModelConfidence.LOW` given as a threat tier).
- **Schema:** `test_phase11_schemas.py` validates an observation for every one of the 144 states against `observation.schema.json` (`.venv-ml`).
- **Evidence file:** `phase11_states.json` lists all 144 states, with `unique_ids`, `ids_are_0_to_143` and `round_trip_all` all true.

## 5. Evidence for all nine actions

| ID | Code | Effect / target |
|---:|---|---|
| 0 | `NO_OP` | none |
| 1 | `RETURN_TO_SAFE_PROFILE` | `SAFE_BASELINE` |
| 2 | `PROFILE_A_DEFAULT_LOW_INTERACTION` | `PROFILE_A` |
| 3 | `PROFILE_B_HIGH_ENGAGEMENT` | `PROFILE_B` |
| 4 | `PROFILE_C_DELAYED_RESPONSE` | `PROFILE_C` |
| 5 | `PROFILE_D_DECOY_RICH` | `PROFILE_D` |
| 6 | `PROFILE_E_VERBOSE_OUTPUT_TELEMETRY` | `PROFILE_E` |
| 7 | `PROFILE_F_PERSONA_BANNER` | `PROFILE_F` |
| 8 | `PROFILE_G_CONTEXTUAL_RESPONSES` | `PROFILE_G` |

`test_action_registry.py` (29 tests) checks:
- the IDs, codes, effects and targets;
- names and descriptions against §4.2;
- the Phase 0 aliases, parsed from `rl-state-action.md`;
- that No-op, `SAFE_BASELINE` and `PROFILE_A` are three distinct outcomes;
- that audit logging is unchanged and `controller_support` is `not_implemented` for every action;
- that invalid IDs are rejected (−1, 9, `True`, `1.0`, `"1"`, `None`);
- that parameters or command strings are rejected for every action;
- that malformed registries are refused;
- **that containment is outside the action space:** the only effects are `none` and `set_profile`, and no code, profile or public function in `ai_core/rl` or `ai_core/observations` names block, terminate, disconnect, kill, contain or firewall.

## 6. Encoding and decoding results

Every check is deterministic and reversible. The same inputs always give the same ID, and `encode(decode(i)) == i` for i in 0..143. The encoding is versioned, and a saved Q-table with a different encoding is rejected as incompatible.

## 7. Q-learning implementation

- **Selection:** with probability ε, a uniform choice over all nine actions; otherwise the highest Q-value, with ties broken at random. Each agent has its own seeded RNG, and the draw order is documented and tested. The global RNG is never used.
- **Update:** `Q ← Q + α(target − Q)`, with target `r` for a terminal step and `r + γ·max over all nine actions of Q(s′,·)` otherwise (D-110).
- **Reference values** worked out by hand:
  - terminal +1 from 0 → **0.1**;
  - −1 with Q = 0.5 and max Q(s′) = 2.0 → **0.53**;
  - 0 with Q = 0.2 and max 0.4 → **0.216**;
  - terminal −2 with Q = 0.3 → **0.07**;
  - a three-step sequence with α = 0.5 → **1.2**.
- **Validation:** NaN, ±inf, bool, string, `None` and overflowing rewards are rejected, and so is a non-finite result; the table and visit counts are unchanged after a rejection. Invalid states, actions, next states and terminal flags are rejected. Parameter ranges are validated.
- **Behaviour checks:** exploration is uniform over 9,000 draws; the exploration rate tracks ε; ties are uniform over the tied actions only; an all-zero table does not always pick No-op; the same seed gives the same choices and a different seed gives different ones.

## 8. Persistence results

`test_qtable_store.py` (34 tests) checks:
- **Round trip:** save and reload give exactly equal floats and visit counts, the same parameters and timestamps, and identical later selections.
- **Contents:** the file holds the encoding, registry and parameters, and no session or credential fields.
- **Missing file:** raises a typed error. `load_or_create` creates a table only when the file is missing and writes nothing.
- **20 corruption cases** are rejected and leave the file untouched:
  - truncated, not JSON, empty, not an object, non-ASCII bytes;
  - wrong format, checksum mismatch, bad checksum type, missing or extra field;
  - 143 rows, 8 columns, bool or string values, `1e400`, `NaN`;
  - negative visit counts, bad or extra parameters, empty timestamp.
- **6 incompatible cases** are rejected: format version 2 or 0, encoding version or order changed, action list or registry version changed, plus a renamed action in the registry.
- **Safe writes:**
  - A failed `os.replace` or `fsync` keeps the previous file and leaves no temp file.
  - Non-finite data is refused before the disk is touched.

`phase11_simulator.json` → `persistence.reload_identical: true` (file size 10,856 bytes).

## 9. Simulator results

The evidence run used seed 20261116, 500 episodes over 5 personas, and 2,200 steps with α 0.1, γ 0.9, ε 0.1 (`phase11_simulator.json`):

| Check | Result |
|---|---|
| Same seed, two runs: log bytes | identical (SHA-256 `fe6444a6…f78e` both) |
| Same seed: final table | identical (`fdd7ab58…9010` both) |
| Different seed | different log (`4a865bf5…12d9`) |
| Terminal reasons | `session_closed` 500 (`max_steps` tested separately) |
| Selection modes | exploit 1,957, explore 243 |
| Steps without a usable classification | 300, all logged with a reason code and confidence LOW |
| Distinct states visited | 12 (the personas are scripted; this is not coverage of the state space) |

- **Log fields:** every transition line has the spec §9 fields (`test_simulator.py`).
- **Q-values:** replaying the logged transitions on a fresh table reproduces every `previous_q`, `target` and `updated_q`, and the final table.
- **No side effects:** with sockets, `subprocess.Popen` and `os.system` patched to raise and the working directory empty, no file is written except the one log path given.
- **Rewards:** the simulator refuses a reward source that is not a test source.
- **Learning check:** with γ = 0, a table reward drives every well-visited state to the rewarded action.
- **Not effectiveness:** these are synthetic, open-loop episodes with test rewards. They are not evidence of real-world effectiveness.

## 10. Integration results

All integration is offline. The sanitized Phase 5/6 fixture (14 sessions) is replayed through Phase 7, classified by the Phase 9 router, and passed through the Phase 11 pipeline.

| Router | Classification results | States | Phase 7 store |
|---|---|---|---|
| Rules only (`phase11_integration_rules.json`; `model_artifact_missing`) | 6 degraded, 2 rule-uncertain, 6 failed (`text_empty`: no commands) | 56 ×8, 58 ×3, 48 ×2, 136 ×1 | unchanged (DB fingerprint) |
| Real checkpoint (`phase11_integration_distilbert.json`; `RESCUED_checkpoint.pth`) | 8 `distilbert`/`ok`, 6 failed (`text_empty`) | 56 ×6, 58 ×2, 57 ×2, 59, 49, 0, 8 | unchanged |

- **Request status:** every action request is schema-valid and recorded with status `requested`.
- **Real model:** every session with commands gets `Discovery` (+ `Harmless`) or `Harmless`/`Other`. Threat comes out LOW or MEDIUM; phase RECON; confidence HIGH for 4 sessions and LOW for 4.
- **Rules vs model on one session:** the rules give Persistence for the `crontab -l` session (state 136, HIGH/PERSIST), while the model gives Discovery. The disagreement is expected (`CLASSIFICATION_RULES.md` §7).

`test_phase11_pipeline.py` (8 tests, no torch) additionally covers:
- multi-label model output → EXPLOIT/MEDIUM/HIGH;
- a model forward error routed to rule labels;
- an incomplete session decided before classification, mid-session and after close, with carry-over and `forget`;
- reproducibility with a fixed seed;
- router dicts left unchanged;
- that the two packages load no torch, transformers, numpy or `ai_core.classifier` (checked in a fresh interpreter);
- that no other `ai_core` module references the new packages (not wired into ingestion).

`test_phase11_real.py` runs the same path with the real checkpoint.

## 11. Tests

| Run | Result |
|---|---|
| Phase 11 tests only, `.venv-ml` (10 files, 373 tests) | **373 passed, 0 failed, 0 skipped** |
| Phase 11 tests only, `.venv` | **369 passed, 0 failed, 4 skipped** (`test_phase11_real.py`: no torch; 3 schema tests: no jsonschema) |
| Full suite, `.venv-ml` | **1109 passed, 0 failed, 1 skipped, 2 xfailed** (894 s). The skip and the xfails were there before Phase 11: the skip is `test_prefix_gt_finalize_real.py` (inputs differ from the pinned 2026-11-10 files) and the xfails are the strict `KNOWN_SHORTFALL` marks in `test_sealed_test_real.py` (D-088) |
| Full suite, `.venv` | **870 passed, 0 failed, 133 skipped** (28 s). The skips are missing optional dependencies: 4 Phase 11 (1 torch, 3 jsonschema) and 129 that were already skipping (83 numpy, 18 torch, 27 jsonschema, 1 pyarrow, 1 pinned-input invariant). Before Phase 11 the counts were 501 passed and 129 skipped; the 369 + 4 new tests account for the difference |
| Cross-environment reproducibility | the evidence simulation (seed 20261116, 500 episodes) recomputed under `.venv` gives the same log and table hashes as the `.venv-ml` evidence run |
| Guard tests (`test_replay_e2e.py`, unchanged) | pass in both environments; the new packages contain no banned word and import no classifier, torch, RL-pattern or controller-pattern modules |
| `python3 -m compileall -q ai_core scripts tests` | exit 0 |

No existing test was removed, skipped or weakened.

## 12. Performance

One run on the development VM (`phase11_benchmark.json`), excluding classifier inference:

| Operation | p50 | p95 |
|---|---|---|
| Observation build | 75 µs | 147 µs |
| Action selection | 4.3 µs | 7.6 µs |
| Q update | 4.1 µs | 6.7 µs |
| Full `decide` (build + select + request + port) | 106 µs | 197 µs |
| Q-table save (atomic, fsync) | 0.64 ms | 0.93 ms |
| Q-table load (checksum + validation) | 1.30 ms | 1.59 ms |

The simulator runs at about 6,000 steps/s (500 episodes in 0.37 s). Phase 11 adds well under a millisecond to a decision, so the router's inference (Phase 8 p95 ≈ 119 ms) dominates.

## 13. Files

**Created**
- `ai_core/observations/`: `__init__.py`, `features.py`, `behavior.py`, `encoder.py`, `builder.py`.
- `ai_core/rl/`: `__init__.py`, `actions.py`, `agent.py`, `store.py`, `reward.py`, `controller_port.py`, `pipeline.py`, `scenarios.py`, `simulator.py`.
- `scripts/phase11/run_phase11.py`.
- Unit tests: `tests/unit/test_observation_features.py`, `test_observation_builder.py`, `test_state_encoder.py`, `test_action_registry.py`, `test_qlearning.py`, `test_qtable_store.py`, `test_simulator.py`, `test_phase11_schemas.py`.
- Integration tests: `tests/integration/test_phase11_pipeline.py`, `test_phase11_real.py`.
- Docs: `docs/RL_OBSERVATION_QLEARNING.md`, `docs/phases/PHASE11_REPORT.md`.
- Evidence: `docs/phases/evidence/phase11_states.json`, `phase11_simulator.json`, `phase11_integration_rules.json`, `phase11_integration_distilbert.json`, `phase11_benchmark.json`.
- Git-ignored outputs: `reports/phase11/` (simulator logs and the evidence Q-table).

**Modified**
- `docs/DECISIONS.md`: two dated sections, D-095–D-108 and D-109–D-110. Additions only.
- `docs/ARCHITECTURE.md`: implementation notes in §3.4 and §3.5, and one sentence at the end of §4.
- `CLAUDE.md`: implementation status and Phase 11 commands, after testing, as the owner allowed.

**Not modified:**
- the classifier, sessions, normalizer, persistence and ingest code;
- `phase0_contracts/`, `models/`, `data/`;
- every existing test and fixture;
- `compose.yaml`, the Dockerfile and the Phase 8–10 scripts;
- the spec file.

## 14. Deviations from the specification

1. **§4.4 "event indicators".** Behavioural risk uses command tokens only. Cowrie event-type indicators are excluded because their names are unverified (owner condition 1; D-100, D-109).
2. **§10 "Route actions through the RL Controller".** Actions go to a `ControllerPort`. The only implementation records them as `requested`, because the Controller is Phase 13 (D-106). Nothing is applied.
3. **§7 "existing persistence approach".** A checksummed JSON file in `STATE_DIR`, not SQLite, to keep the Phase 7 schema untouched (D-104).
4. **Integration is offline.** There is no wiring into `ai_core.ingest`, and D-072/Policy C is untouched (owner condition 2; D-107).
5. **§12 "Create or update the specification".** The spec text is not edited. The approved clarifications are D-095–D-110.
6. **The playbook lists NumPy.** It is not used; the runtime is standard library only, to match the `ai-core` image.

## 15. Remaining issues

1. **Thresholds, weights and indicators are uncalibrated hypotheses.** The rules and the model also disagree on the `crontab -l` session.
2. **The container has no torch**, so in deployment confidence is always LOW and the HIGH-confidence half of the state space can't be reached until a separate approval adds the model to the image.
3. **128-token truncation** freezes the model-derived features after about 15 commands. Early prefixes skew towards Harmless.
4. **Live wiring needs** a checkpoint/cadence decision, `predictions`/`rl_decisions` records, and persisted carry-over memory.
5. **Event-type behavioural indicators** need the Cowrie 3.1.5 event names verified (DECISIONS §8 item 3).
6. **No action is implemented** in Cowrie. The profile keys need Phase 13 behaviour and verification.
7. **Simulator Q-values are not a trained policy.** The Phase 12 reward and an evaluation design come first.
8. **Branch base.** This branch starts from the Phase 10 sealed-TEST branch (13 commits ahead of `main`, not pushed), so merging it would also carry that work.

## 16. Acceptance criteria

| ID | Requirement | Evidence | Result |
|---|---|---|---|
| P11-01 | Six features derived correctly | `test_observation_features.py` (114: all rules, exact boundaries); `test_observation_builder.py` (64) | PASS |
| P11-02 | All 144 states valid | `test_state_encoder.py`; `phase11_states.json`; schema check of all 144 observations | PASS |
| P11-03 | Encoding deterministic and reversible | `test_state_encoder.py` round trips, formula, determinism | PASS |
| P11-04 | Multi-label and fallback predictions handled | builder tests (multi-label, uncertain, degraded, rule-uncertain, failed, invalid, none); pipeline tests with fake multi-label, rules-only and forward-error routers; both replay evidence files | PASS |
| P11-05 | Nine actions registered and validated | `test_action_registry.py`; registry validation in pipeline, request and port | PASS |
| P11-06 | Containment outside the action space | registry effects and targets; function-name scan; no parameters; D-029/D-103 | PASS |
| P11-07 | Epsilon-greedy selection works | `test_qlearning.py` selection tests | PASS |
| P11-08 | Q updates match reference calculations | five hand-calculated references; replay of 2,200 logged updates | PASS |
| P11-09 | Q-table persistence works | `test_qtable_store.py` (34); evidence reload identical | PASS |
| P11-10 | Simulator reproducible | byte-identical logs and table for the same seed; differs for another seed | PASS |
| P11-11 | Transition logs complete | required-field test on every line; Q-value replay | PASS |
| P11-12 | Existing API contracts compatible | Phase 0 observation and action-request schema validation; v1.1 result dicts consumed unchanged and not mutated; scripted dicts schema-valid; existing Phase 9 schema tests pass | PASS |
| P11-13 | Required and regression tests pass | §11 | PASS |
| P11-14 | Documentation complete | `RL_OBSERVATION_QLEARNING.md`, `ARCHITECTURE.md` §3.4/3.5, `DECISIONS.md` D-095–D-110, this report, `CLAUDE.md` | PASS |
| P11-15 | No unauthorized changes to completed phases | `git status`/`git diff`: only additions to two docs (plus `CLAUDE.md`), all other files new; protected paths unchanged | PASS |

## 17. Commands

```bash
git switch phase11-observation-qtable
.venv/bin/python -m pytest -q -rs tests/unit/test_observation_features.py tests/unit/test_observation_builder.py tests/unit/test_state_encoder.py tests/unit/test_action_registry.py tests/unit/test_qlearning.py tests/unit/test_qtable_store.py tests/unit/test_simulator.py tests/unit/test_phase11_schemas.py tests/integration/test_phase11_pipeline.py
./.venv-ml/bin/python -m pytest -q -rs tests/unit/test_phase11_schemas.py tests/integration/test_phase11_pipeline.py tests/integration/test_phase11_real.py -s
./.venv-ml/bin/python scripts/phase11/run_phase11.py all
./.venv-ml/bin/python -m pytest -q -rs -p no:cacheprovider
.venv/bin/python -m pytest -q -rs -p no:cacheprovider
python3 -m compileall -q ai_core scripts tests
```

## 18. Decision

**READY.** All fifteen acceptance criteria are satisfied, each backed by implementation and by tests and evidence that were actually run, with 0 failures in both full regression suites. READY covers what the specification and the owner's conditions ask of Phase 11. It does **not** mean that:

- the platform adapts live sessions (Phase 11 is offline);
- any deception action has been applied (Phase 13);
- the thresholds are validated (they are experimental);
- the simulated Q-values are a useful policy (the Phase 12 reward and an evaluation come first).

The deviations in §14 are approved decisions, not open failures. Phase 12 has not been started.
