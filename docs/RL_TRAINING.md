# RL Training Contract (Phase 13A)

> **Historical contract (Phase 13A, verdict NOT READY, D-209) — superseded by the 2026-11-21 reconstruction (D-211–D-232, `docs/RECONSTRUCTION_PLAN.md`).** `ai_core/rl_training/` stays frozen and tested so the 13A evidence remains reproducible; 13B's opt-in additions are frozen too (13B closed NOT READY, D-214). Training of the adaptive agent is specified in `docs/phases/PHASE13C_SPECIFICATION.md`. Nothing below was changed.

**Status:** Phase 13A complete (M1–M7, 2026-11-17 to 2026-11-20). Final verdict **NOT READY** (AC-2b, AC-6, AC-7, AC-13; `docs/phases/PHASE13A_REPORT.md`). The bundle `artifacts/rl/cdp-policy-20261120-341d1da74285/` is the designated seed's artifact for assessment only: not approved for deployment and not wired live (D-208).

**Governing documents:**
- `docs/phases/PHASE13A_RL_TRAINING_SPECIFICATION.md` (revision 4);
- decisions D-136 to D-167 in `docs/DECISIONS.md`;
- the E1 catalogue contract `docs/RL_RESPONSE_MODEL.md` (M3).

**Code:**
- `ai_core/rl_training/`: standard library only.
- `scripts/phase13a/`: the command line and the regression tooling.

## 1. Boundaries

- **Unchanged pinned code (D-147).** The Q-learning agent, state encoder, action registry and reward are the pinned Phase 11/12 code, and none of those files is edited. The SHA-256 pins are in `tests/integration/test_controller_pipeline.py`.
- **Isolated agent internals.** `agent_adapter.py` is the only module that touches `QLearningAgent._rng` or assigns `.params` (option A). It checks the pinned `agent.py` hash (`6e59fea9…`) and the attribute types, and fails closed. A source scan enforces the isolation.
- **Allowed imports.** The package imports only `ai_core.rl`, `ai_core.observations` and `ai_core.sessions.fullsession`. It never imports `ai_core.classifier` or `controller`.
- **Offline only.** Nothing else in `ai_core` imports the package, and it is not wired into ingestion, the controller or Cowrie.
- **Phase 11 wiring guard (D-151).** `test_phase11_is_not_wired_into_live_ingestion` exempts `ai_core/rl_training/` as it exempts `rl/` and `observations/`; its pin was revised deliberately. The guard's purpose (no RL in live ingestion) is kept by `test_rl_training_boundaries.py`, which fails if any other `ai_core` module imports this package.
- **Data.** Training data is synthetic only (D-149). The package reads no Phase 10 dataset, TEST partition, annotation or `private/` material, and a test scans its source for such references.
- **Wording of results.** Results are simulated evidence under the declared configuration, never evidence of real-world deception effectiveness.

## 2. Configuration `cdp-train-config-v1`

A configuration is one JSON document. `config.resolve_config` validates it strictly: unknown keys are errors, numbers are normalised to floats or ints, and defaults and derived fields are filled in. The result is the *resolved configuration*.

**Run identity.** `config_sha256` is the SHA-256 of the canonical JSON of the resolved configuration **without** `output` and `logging`. Those two only say where and how files are stored. The run ID is `run-<first 16 hex of config_sha256>`. The same configuration run into two directories, compressed or not, therefore has the same identity and identical log content.

**JSON Schema.** `ai_core/rl_training/schemas/cdp-train-config-v1.schema.json` describes the structure. The standard-library validator is authoritative and also enforces the cross-field rules marked † below. A test checks that the two agree.

| Field | Default | Rule |
|---|---|---|
| `schema` | required | `"cdp-train-config-v1"` |
| `compat_phase12` | `false` | Phase 12 compatibility mode (§8) |
| `environment.id` | `E0` | `E0` \| `E1` |
| `environment.scenario_catalogue` | `phase12-reference-v1` | `phase12-reference-v1` \| `cdp-personas-v1` |
| `environment.jitter` | `0.2` for `phase12-reference-v1`, null for `cdp-personas-v1` | [0, 1); must be null for personas, whose timing is part of each script † |
| `environment.response_model` | `null` | must be null until the response catalogue exists (M3) |
| `environment.apply_delay` | `0` | d of `cdp-apply-timing-v1`, int ≥ 0; must be 0 for `phase12-reference-v1` †. Grid levels are approved at G2 |
| `environment.families` | `null` | persona families for training; null = the proposed training families (all but F3, F10). Never a held-out family, and only for `cdp-personas-v1` † |
| `support_model.id` | `uniform-rates-v1` | `uniform-rates-v1` \| `cdp-support-v1` |
| `support_model.reject_rate`, `fail_rate` | `0.0` | [0, 1]; for `uniform-rates-v1` the sum is ≤ 1 †; `reject_rate` must be 0 for `cdp-support-v1` (it rejects exactly B–F) † |
| `support_model.expire_rate` | `0.0` | [0, 1]; sensitivity only, `cdp-support-v1` only † |
| `classification.mode` | `scripted` | `scripted` \| `router-cache`; router-cache needs a `variant` (`rules` \| `model`) and a 64-hex `cache_sha256` † |
| `classification.cadence` | `every_snapshot` | `every_snapshot` \| `d072_provisional` |
| `reward.version`, `config_name` | `cdp-reward-v1`, `C0` | only these (D-111, D-127). `config_sha256` is derived from `RewardConfig.to_dict()`; a given value must match † |
| `split` | `train` | training reads the training split only |
| `learning.gamma` | `0.9` | [0, 1] |
| `learning.alpha` | `{"kind": "constant", "value": 0.1}` | `constant` (value in (0, 1]) or `visit_count` (omega in (0, 1]; alpha = 1/(1+N(s,a))^omega) |
| `learning.epsilon` | `{"kind": "constant", "value": 0.1}` | `constant`, `linear_decay` or `exponential_decay`, with `start` ≥ `end`, `end` > 0 for an exponential decay †, and `decay_episodes` ≥ 1 |
| `learning.initial_table` | `zeros` | only `zeros` (D-102) |
| `learning.max_steps` | `50` | ≥ 1; truncations are counted |
| `budget.stopping_rule.kind` | `fixed_episodes` | `fixed_episodes` \| `convergence` |
| `budget.hard_cap_episodes` | required | ≥ 1 |
| `budget.checkpoint_interval` | `null` | null, or 1 to `hard_cap_episodes` † |
| `seeds.master_seed` | required | int ≥ 0; seeds the environment streams |
| `seeds.agent_seed` | `= master_seed` | int ≥ 0; seeds the agent's generator |
| `metrics.window_episodes` | `100` | episodes per learning-curve window |
| `logging.compress` | `false` | gzip the log segments (deterministic headers); not part of the run identity |
| `output.root` | `reports/phase13a/runs` | no `..`. Inside the repository it must be under `reports/phase13a/`; absolute paths outside the repository are allowed |

**Defaults.** The defaults reproduce the approved baseline (α 0.1, γ 0.9, constant ε 0.1; D-028, D-102). It is a reference configuration, not a presumed final one.

**Capability check.** `check_capabilities` refuses vocabulary that a later milestone implements, and names that milestone:

| Value | Milestone |
|---|---|
| `E1` | M3 |
| `router-cache` | M3 |
| `d072_provisional` | M3 |
| `convergence` | M4 |

**Final-bundle eligibility.** M1 configurations are never eligible for the final bundle. `final_bundle_eligibility` lists the reasons, and the manifest records them together with the git state.

## 3. Runner

`run_training(config, resume_from=None, stop_after_episode=None, git_info=None, runner_script=None)`:

- `Runner(...)` validates the configuration and checks capabilities, the agent contract and the source hashes.
- Per decision:
  1. `agent.select_action`
  2. the outcome model (the decision on a closing snapshot has no outcome, code `session_closed`, D-123)
  3. `environment.advance(action, outcome)`
  4. `RewardEvidence`
  5. `compute_reward` with a **fresh `EpisodeLedger` per episode**
  6. alpha set for this update (visit-count schedule)
  7. `agent.update`
  8. the transition record
- Epsilon changes only at episode boundaries, and alpha only immediately before an update, both through the adapter.
- Terminal reasons are the approved `session_closed`, `max_steps` and `safety_guard`.

**Transition record.** It has every Phase 12 field (§8), plus:
- `episode_index` and `global_step`;
- `outcome_code`;
- `profile_before` and `profile_after`;
- `budget_before`: the ledger's alignment and novelty budget remaining, engagement and repeat paid, and exhaustion flags at a tolerance of 1e-9, for the D-140 aliasing analysis;
- `bootstrap_action`, `bootstrap_value` and `unsupported_bootstrap`. The bootstrap action is the lowest-ID argmax over all nine actions of Q(s′) before the update. The unsupported flag is a diagnostic only (D-137).
- the E1 fields `response_classes`, `reaction_rule_ids` and `response_regime` (null in M1);
- the `alpha`, `gamma` and `epsilon` in effect.

Records contain no session or command text at all. Spec §6.7 would allow synthetic text, but none is logged: the reward breakdown carries counts, labels and reason codes only.

**Episode record.**
- episode index and ID, and scenario;
- steps, transitions, return and weighted components;
- terminal reason, final dwell and truncation flag;
- safety-trigger flag;
- profile timeline;
- unsupported selections, and rejected and failed outcomes;
- epsilon.

**Metrics** (`metrics.py`). Metrics are deterministic and saved in every checkpoint, so a resumed run ends with identical metrics:
- per-window mean return and mean |ΔQ|;
- counts of actions, selection modes, outcomes and terminal reasons;
- truncations and the unsupported-bootstrap share;
- greedy-action changes between checkpoints, over all nine actions.

Coverage, covered-pair |ΔQ|, the policy table and frozen validation metrics need M2 and the G3 thresholds.

## 4. Randomness (spec §6.4)

- **Environment streams.** Each has a fresh generator per episode, `random.Random(f"{master_seed}:{stream}:{episode_index}")`, for the streams `scenario`, `generator`, `timing` and `ids`.
- **Action-dependent streams.** These are per step: `random.Random(f"{master_seed}:{stream}:{episode_index}:{step}")`, for the streams `outcome` and `reaction`.
- **Deterministic outcomes draw nothing.** That covers No-op, and any action when both rates are 0. An action therefore never shifts another random number, and any episode can be regenerated without replaying the run.
- **The agent's generator** is the only sequential stream. Its full Mersenne Twister state is saved in each checkpoint (`agent_adapter.get_rng_state`).
- **Compatibility mode** uses the Phase 12 sequential generators instead and claims none of the above.

## 5. Run directory, checkpoints and resume

```
<output.root>/<run_id>/
  config.json        resolved configuration + config_sha256 + run_id
  manifest.json      provenance (§6), updated at every checkpoint and at the end
  logs/transitions-e<first>-e<last>.jsonl[.gz]   one file per segment between checkpoints
  logs/episodes-e<first>-e<last>.jsonl[.gz]      episode log, segmented like the transitions
  checkpoints/ckpt-e<NNNNNNN>/{qtable.json, state.json, metrics.json, SHA256SUMS}
  SHA256SUMS         every file of a completed run
```

**Episode log.** It is segmented like the transition log, unlike the single `logs/episodes.jsonl` sketched in spec §14.1. That way a resume never has to truncate a file.

**Writing segments.** Each segment is written to a temporary file and renamed into place only at a checkpoint.

**Checkpoint contents.** `NNNNNNN` is the number of completed episodes. A checkpoint is written into a temporary directory and renamed:
- `qtable.json`: cdp-qtable v1 with the *training* params;
- `state.json`, with `"deployable": false` (D-143). It holds:
  - episode index and global step;
  - schedule position;
  - the agent generator state;
  - the metrics and the segment list with hashes;
  - `config_sha256`, the source hashes and the previous checkpoint's hash.

**Resume** (`resume_latest`). It continues in the same run directory, from the **latest** checkpoint only, after verifying:
- the checksums, configuration hash, source hashes, state encoding and action registry;
- that the checkpoint's params match its table;
- that every existing log segment matches the recorded hash and that no other segment exists.

Then it removes the run's own unfinished temporary segment and continues. Nothing is ever repaired or overwritten, and a new run into an existing directory is refused.

**Resume equality (AC-1(b)).** An interrupted and resumed run produces the same concatenated transition-log hash, episode-log hash, final `table_sha256` (values, visits, params) and metrics as an uninterrupted run. Wall-clock times appear only in the manifest.

## 6. Provenance (spec §6.6)

`manifest.json` records:
- the run ID, `config_sha256` and the resolved configuration;
- status;
- git commit, clean flag and dirty paths, supplied by `scripts/phase13a/run_phase13a.py`. The library reads no repository metadata itself, and without git information the run is ineligible.
- the SHA-256 of every source file used: `ai_core/rl/*.py`, `ai_core/observations/*.py`, `ai_core/sessions/fullsession.py`, `ai_core/rl_training/*.py` and its schema, and the runner script;
- the Python version and platform;
- the agent contract;
- contracts:
  - the state encoding and action registry;
  - the reward version and config hash;
  - the support model;
  - the response model (null in M1);
  - the scenario catalogue and its content hash;
  - the classification mode, cadence and cache hash;
- seeds;
- checkpoints with hashes, segments with file and line hashes, and the concatenated log hashes;
- the final table hash;
- the compatibility result;
- the final-bundle ineligibility reasons;
- resumes, and start, update and end times.

## 7. Verification (AC-2a)

`verify.verify_q_updates(records)` replays a run's records into a fresh zero table and checks every update **bit for bit**:
- `previous_q`;
- the bootstrap value and its argmax;
- target = r (terminal) or r + γ·bootstrap;
- updated = Q + α(target − Q), with the logged α and γ.

The replayed table and visit counts must equal the final checkpoint's table.

To verify a run:

```bash
python3 scripts/phase13a/run_phase13a.py verify <run_dir>
```

It also checks the run's `SHA256SUMS`.

## 8. Compatibility mode (spec §6.8)

**What it runs.** `compat_phase12: true` runs the Phase 12 semantics:
- the eight reference scenarios cycled in order;
- uniform outcome rates, with B–F *applied*;
- constant α and ε;
- the sequential generators `"{seed}:jitter"`, `"{seed}:ids"` and `"{seed}:outcomes"`;
- the Phase 12 episode and session IDs;
- one segment, with no resume.

**The anchor.** The runner records the SHA-256 of the Phase 12 projection of its log (`verify.PHASE12_RECORD_KEYS`). For C0, seed 20261116 and 1,000 episodes (`scripts/phase13a/configs/compat_c0_20261116.json`), the final table must be `b3adf597…` and the projected log `15f46835…`. Those are the approved Phase 12 values, and the runner reproduces both.

**Limits of the claim.** It covers one recorded trajectory. It makes no claim about paired roll-outs under other actions, and it does not use `cdp-support-v1`.

## 9. Commands

```bash
python3 scripts/phase13a/run_phase13a.py compat
python3 scripts/phase13a/run_phase13a.py train scripts/phase13a/configs/dev_reference_m1.json [--stop-after N] [--out DIR]
python3 scripts/phase13a/run_phase13a.py resume scripts/phase13a/configs/dev_reference_m1.json
python3 scripts/phase13a/run_phase13a.py verify reports/phase13a/runs/<run_id>
python3 scripts/phase13a/run_phase13a.py evidence-m1      # -> docs/phases/evidence/phase13a_m1.json
python3 scripts/phase13a/run_phase13a.py evidence-m2      # -> docs/phases/evidence/phase13a_m2.json (about 8 min)
python3 scripts/phase13a/run_phase13a.py evidence-m2-budget   # appends AC-2b at 3x the E0 budget (about 11 min)
python3 scripts/phase13a/run_phase13a.py evidence-m3      # -> docs/phases/evidence/phase13a_m3.json (needs both virtualenvs)
python3 scripts/phase13a/run_phase13a.py evidence-m4      # -> docs/phases/evidence/phase13a_m4.json (summarises reports/phase13a/m4)
python3 scripts/phase13a/lab_replay_v5.py                 # V5 lab replay of the mechanical layer (counts only)
python3 scripts/phase13a/regression.py                    # D-150 regression check (both virtualenvs)
```

Router caches and the token table (§12.5):

```bash
.venv-ml/bin/python scripts/phase13a/build_router_cache.py tokens   SPEC.json TOKENS.sqlite
.venv/bin/python    scripts/phase13a/build_router_cache.py cache    SPEC.json RULES.sqlite --variant rules --tokens TOKENS.sqlite
MODEL_SHA256=d2087f59… .venv-ml/bin/python scripts/phase13a/build_router_cache.py cache SPEC.json MODEL.sqlite --variant model
.venv-ml/bin/python scripts/phase13a/build_router_cache.py validate CACHE.sqlite
.venv/bin/python    scripts/phase13a/build_router_cache.py parity   RULES.sqlite --tokens TOKENS.sqlite
.venv/bin/python    scripts/phase13a/build_router_cache.py content  CACHE.sqlite        # content hash (G3-22)
```

M4 study and planning (§13; outputs in the git-ignored `reports/phase13a/m4/`):

```bash
.venv/bin/python    scripts/phase13a/m4_study.py caches | reachable | stage 1|2|3 | bootstrap-share
.venv-ml/bin/python scripts/phase13a/m4_baselines.py tokens
.venv/bin/python    scripts/phase13a/m4_baselines.py cache | run
.venv/bin/python    scripts/phase13a/m4_variance.py reports/phase13a/m4/stage3.json
.venv/bin/python    scripts/phase13a/m4_ac2b.py reachable | pilot | budget
.venv-ml/bin/python scripts/phase13a/planning/power.py power --T 10 | robustness
.venv-ml/bin/python scripts/phase13a/planning/ac3_n.py
```

Every `run_phase13a.py` command runs in either virtualenv; `evidence-m3` calls the cache builder in each virtualenv as required.

## 10. Regression procedure (D-150)

`scripts/phase13a/regression.py`:

1. **Compensating control.** It checks:
   - the inputs of the excluded tests against `071a254`: tracked files with `git diff`, and untracked files limited to the pre-existing ones;
   - the model checkpoint SHA-256;
   - both virtualenvs' sorted `pip freeze --all` hashes.
2. **Test runs.** It runs the 13A regression set in `.venv` and `.venv-ml`, with the exclusions in `scripts/phase13a/regression_exclusions.txt` and the data-boundary plugin `scripts/phase13a/data_boundary_plugin.py` loaded. Any blocked open fails the run.
3. **Baseline comparison.** It checks that every test that passed in the compliant G0 baseline still passes.

The excluded tests are never edited, skipped, xfailed or re-thresholded; 13A simply does not run them.


## 11. M2: E0 environment, evaluation and safety

### 11.1 Support model `cdp-support-v1` (D-137, spec §8.1; `support.py`)

Outcomes mirror the controller, in precedence order:

1. **Closing-snapshot decision**, every action: no outcome, reward 0, terminal (handled by `stepping.EpisodeRun` before the model).
2. **Request expiry** for actions 1–8 (sensitivity `expire_rate`, default 0): `expired`/`request_expired`.
3. **No-op:** `applied`/`no_op`.
4. **B–F (3–7):** `rejected`/`profile_unsupported`, profile preserved, P_action 2.
5. **1, 2, 8:** `applied`/`profile_applied`, or `profile_already_active` when the target is already in effect (as `controller/core.py` reports), or `failed`/`adapter_error` at the sensitivity `fail_rate`.

The supported set {0, 1, 2, 8} is restated in this package, because it cannot import `controller`. A test asserts that it and the result codes equal the controller's (T-RT02-5). Deterministic outcomes draw nothing; a non-zero rate draws from that step's own generator. The simulator never draws an expired No-op, which the reward cannot represent (a documented simulation–live difference).

### 11.2 Delayed changes `cdp-apply-timing-v1` (spec §7.4 item 2; `apply_timing.py`)

Every episode keeps the effective profile E and the pending change P with delay d. Each transition logs `apply_state` and the profile each newly issued command executed under (`command_profiles`). In E0 nothing observable depends on them; the E1 mechanical layer (M3) will read them. T-RT02-6 covers every case for d = 0–3, since the grid levels are approved at G2.

### 11.3 Personas and splits (D-141, D-149; `personas.py`, `splits.py`)

**Personas.** `cdp-personas-v1` has ten synthetic, benign families, F1–F10, with `example.invalid` hosts only. Each instance is a deterministic function of (family, instance seed, timing range):
- texts are Phase 7 `build_full_session` of the cumulative commands;
- timing stays within the D-135 limits (gaps ≤ 175 s, end by 1,190 s);
- `branches` holds the branch metadata for E1;
- the scripted development classification has noise;
- each instance has a content hash covering commands, timing, classification spec and branches.

**Seed domains.** Seeds come from domain-separated SHA-256 derivations:
- `S_train` per (master seed, episode);
- `S_val` and `S_plan` per (family, j);
- `S_test^(k)` only via `load_approval_record` + `derive_test_instances`. These need the approved document's SHA-256 and the owner nonce (≥ 128 bits of lowercase hex). No approval record exists before G3, so no test seed or script exists.

**Proposed values.** The held-out families (F3, F10) and the timing-scale ranges (in-range 0.75–1.25, held-out 1.5–2.0) are proposals fixed at G3. `check_disjoint` checks seed values, content hashes and agent seeds across splits, and counts duplicates within each split.

### 11.4 Shared stepper and E0 (`stepping.py`, `environments.PersonaEnvironment`)

`EpisodeRun.decide(action)` applies, in order: the closing rule, the outcome model, `advance`, `RewardEvidence` and `compute_reward`, on a fresh ledger. The training runner selects and updates around it; the frozen evaluator only selects. Both therefore share identical semantics, and the compatibility anchor still reproduces after the refactor. E0 means `cdp-personas-v1` + `cdp-support-v1`, open loop.

### 11.5 Policies, policy table, validator and decision function

**Baselines** (`policies.py`): ST-A, ST-G, RN-9, RN-S, RB-1, RB-2 and OR-P.
- RB-2 is `cdp-myopic-v1`. Its action-dependent terms come from the pinned `compute_reward`, not a restated table, and a test checks them against the spec's mapping.
- The random baselines use the per-step `policy` stream.
- OR-P reads the hidden profile and is diagnostic only.

**Policy table** (`policy_table.py`, `cdp-policy-table-v1`, fallback `cdp-fallback-v1`):
- A covered state needs ≥ N_min visits, with each supported action ≥ k. The values 100 and 30 are proposed, so tables carry `"coverage": {"status": "provisional"}` until G3.
- A covered state takes the greedy supported action; ties prefer the fallback action, then the lowest ID. An overall unsupported greedy action is flagged as an anomaly.
- Any other state gets the fallback: `SAFE_BASELINE` if RISKY, otherwise No-op.

**Validator** (`validator.py`). Core bundle files are `qtable.json` (ε = 0), `policy_table.json`, `deployment.json` (`cdp-deployment-v1`) and `SHA256SUMS`. It reports the first failure cause from:

| Failure causes |
|---|
| `missing_file`, `invalid_json`, `checksum_mismatch` |
| `qtable_invalid`, `encoding_or_registry_mismatch`, `phase11_table` |
| `epsilon_not_zero`, `unknown_version` |
| `qtable_sha256_mismatch`, `policy_id_mismatch` |
| `wrong_length`, `unsupported_action` |
| `regeneration_mismatch` (the table must regenerate byte-identically, AC-10), `deployment_invalid` |

**Decision function** (`decision.py`). It loads through the validator. On any failure it runs `cdp-fallback-v1` for all 144 states and reports `policy_unavailable:<cause>`; no validation failure raises (T-S4).

### 11.6 Frozen evaluator and safety metrics (`evaluator.py`, `risk_metrics.py`, `acceptance.py`)

**Frozen evaluator.**
- It holds no agent and never updates.
- It hashes every Q-table it is given before and after, and raises on a change.
- The design is paired: one instance list and one evaluation seed for every policy, so draws are common random numbers.

**Reported metrics:**
- return, components and engagement outcomes;
- EAR, with its time-weighted and command-level variants, and RAF;
- reward after a safety trigger and the trigger transition's positive terms;
- fallback failures, unsupported deployed actions, rejection rate, fallback usage and action entropy.

Statistics with CIs are M4/M6 work. `acceptance.select_configuration` and `phase_verdict` apply safety first, with no compensation (T-S5). `risk_metrics` is not named `safety*`, because an existing guard forbids that name while the Safety Guard is unimplemented; it only computes metrics.

### 11.7 Reward identity (`identity.py`)

- **`enumerate_identity` (T-RT02-1(a)):** on closing decisions both totals are 0; otherwise the totals differ by exactly 2 within 1e-9. It also checks equal `profile_after`, ledgers equal except the running totals, error symmetry, and that the closing rule refuses any outcome.
- **`paired_rollout` (T-RT02-1(b), (d)):** No-op against B–F at step t, then the same observation-only reference policy. Observations, ledgers and later outcomes stay identical, and the return difference is 2·1[not closing].

### 11.8 AC-2b (E0 correctness; `correctness.py`): provisional definition

The spec does not define "decisive state" or "RB-2's best set" precisely. The proposal below needs confirming in the pre-registration:

- **Acceptable set** of a state: the argmax, over {0, 1, 2, 8}, of the mean C0 action-dependent terms over that state's non-closing training decisions. Each decision is valued with its own hidden profile in effect and its remaining alignment budget. Over {1, 2, 8} this always equals RB-2's best set, which is checked. No-op joins only when it is exactly as good.
- **Decisive state:** the acceptable set is a strict subset of the supported actions.
- **AC-2b** then asks for the deployed action to be in the acceptable set in ≥ 95%† of covered decisive states, for every seed.

The hidden-profile distribution is the learner's own (policy-dependent, spec §9), and the 144-state learner can misrank actions whose expected gap is small (spec §8.1). AC-2b results are reported as measured.

**M2 result and D-152.** The proposed 95% was not reached on every seed: 88.5 / 88.0 / 92.3% at 20,000 episodes and 100 / 94.3 / 97.1% at 60,000. Every disagreement was No-op versus the target profile, a hidden-profile aliasing effect that narrows with budget. By D-152, AC-2b is carried to M4/G3. M4 derives the E0 budget and proposes the definition and thresholds, G3 freezes them, and AC-2b is judged on the final seeds.


## 12. M3: closed-loop E1, response catalogue and router caches

The catalogue, the E1 step order, the regimes, the grid and the AC-3 registry are specified in `docs/RL_RESPONSE_MODEL.md`. This section covers how they plug into training.

### 12.1 Mechanical layer and E1 (`mechanical.py`, `e1.py`)

- **Mechanical layer.** `cdp-mechanical-v1` gives each command its response class (`stock`, `egress_not_found`, `template`) under the effective profile of `cdp-apply-timing-v1`.
- **`E1Environment`.** It renders each persona step after the previous decision: mechanical layer, then reaction layer, then the D-135 limits. It uses the same stepper (`stepping.EpisodeRun`), reward ledger, support model and streams as E0.
- **Regime R0.** R0 renders exactly the E0 default path. V2 checks record equality for the same seed at d = 0, 1, 2.
- **Records.** Each transition record adds `response_classes`, `reaction_rule_ids` and `response_regime` (V4).
- **Configuration.** `environment.id = "E1"`, `scenario_catalogue = "cdp-personas-v1"` and `environment.response_model = {"version": "cdp-response-v1", "regime": R0|R-|R+, "point": {...}}`. The point may set only that regime's active H parameters, at their registered levels. HD-06 is `environment.apply_delay`. The catalogue hash goes into the manifest's `contracts.response_model`.

### 12.2 Reaction layer (`response_model.py`)

- **Circularity guard (V3).** Besides the fixed regime and H point, `react` receives exactly four per-step inputs: the persona's own command, its response class, the persona's state, and a chooser over the dedicated `reaction` stream (spec §7.4 item 3, as amended in A2 for G2 finding F-02). It is enforced by a signature test, a pin on the state fields and chooser method, an import and source scan, and a runtime check of every call E1 makes.
- Reactions take effect within the step. An abort is a session close.
- Reaction content is deterministic once a rule fires, so `e1.enumerate_paths` can list every reachable snapshot text of an instance (at most 15 paths per instance in the M3 sets).

### 12.3 Classification sources (`classification.py`)

- **Modes.** `classification.mode` is `scripted` (development) or `router-cache` with `variant` `rules` (primary, RT-13) or `model` (evaluation-only transfer condition, D-148).
- **Cadences.** `cadence` is `every_snapshot` or `d072_provisional`. With `d072_provisional`:
  - the first classification is at 15 commands;
  - the text is re-classified while it is under 128 DistilBERT tokens, and always at close;
  - before the first classification the observation carries an explicit "unknown" (no classification available).
- **Inputs and pins.** A router-cache run pins `classification.cache_sha256`; `d072_provisional` also pins `token_table_sha256`. The file paths go in `inputs`, which is excluded from the run identity, like `output`. The cache and the token table are opened read-only, and a hash mismatch or a missing key stops the run (fail-closed).
- **Results.** Cached results are used verbatim, except for the identities re-bound per D-153.

### 12.4 Decisions recorded at M3

- **D-153: router-cache identity re-binding.** `session_id` and `classification_id` are re-bound to the episode when a cached result is read. `latency_ms` is kept as recorded. Parity compares every other field.
- **D-154: offline token counts.** The D-072 cadence needs DistilBERT token counts, which the torch-free `.venv` cannot compute. A token table (`truncation=False`) is built offline in `.venv-ml` from the same enumerated texts and pinned by hash.

### 12.5 Router caches and AC-14 (`scripts/phase13a/build_router_cache.py`)

- **Variants.** The `rules` cache is built in `.venv`, and the builder refuses to build it in `.venv-ml`. Every non-failed entry must be `rule_fallback` / `model_runtime_missing`. The `model` cache is built in `.venv-ml` with `MODEL_SHA256`; `models/` is read and never modified.
- **Isolation.** The builder classifies only through `ClassifierRouter.classify` with `ClassificationMetadata`; a test scans its imports from `ai_core.classifier`. It installs the D-150 data-boundary hook.
- **AC-14 checks.**
  - `validate` checks 100% of entries against the v1.1 schema (`.venv-ml`, jsonschema).
  - `parity` re-classifies a seeded sample live in the cache's own virtualenv and compares result fields (excluding `session_id`, `classification_id`, `latency_ms`) and the derived observation (`state_id`, features, derivation).
- **Storage.** Caches are git-ignored data under `reports/phase13a/`.

### 12.6 AC-3 (`ac3.py`)

- **What it implements.** Spec §17.1 with the registry in `response_model.py`:
  - 12 main tuples, 14 exact-identity controls and 20 calibration controls;
  - descriptor X with a closing next snapshot shown as `session_closed` (D-158), bias-corrected TV, paired permutation test, paired bootstrap CI, Holm, and the binomial calibration bound;
  - instance source (D-156), context and sampling (D-157), and calibration composition (D-159), all decided by the owner together with G2 (D-155).
- **Sampling and checks.**
  - Every tuple and control targets n ≥ n_min (enforced) with its own limit of 2n draws. Instances are drawn in index order, which is deterministic. Skips are reported by tuple, family and regime. A shortfall fails the tuple or control and makes `ac3_pass` false (D-157, D-163).
  - Every calibration control must be informative (at least one differing pair). A degenerate control fails AC-3 instead of counting as a non-rejection.
  - When a deterministic rule separates the arms in every pair (TV̂ = 1), every bootstrap resample gives the same value, so the CI is a single point at TV_bc (`ci_degenerate`).
  - **Diagnostics** (`ac3.diagnostics`, never a pass criterion): per-component TV (state, commands added, branch, state with bin, closing), closing-snapshot shares, and the literal M3 reading `x_literal`.
- **Still open for G3** (`docs/phases/PHASE13A_G3_DECISION_LIST.md`):
  - the pooling rule (G3-03);
  - whether descriptor components enter the criterion (G3-04);
  - the bootstrap method (G3-07);
  - the numerical values (G3-08, †).
- **M3 runs are provisional.** They use scripted classification and the proposed values. The M4 power simulation fixes n, and the final AC-3 run uses the primary classification mode.

### 12.7 Validation V1–V5 at M3

- **V1–V4** are covered by unit tests (`tests/unit/test_rl_training_e1.py`).
- **V5** is the lab replay (`scripts/phase13a/lab_replay_v5.py`), following spec §7.5 V5 as amended in A1 for G2 finding F-01.
  - **Cowrie event channel.** The `cowrie.command.failed` events are checked both ways against shell-route suppressions (`mechanical.failed_event_expected`).
  - **Lab terminal-verdict channel.** The lab's terminal-output verdicts must cover every predicted suppression without its own Cowrie event.
  - The two channels are reported separately, and verdicts are never counted as Cowrie events.
  - S1: 27 failed events; 7 verdict-evidenced suppressions (3 `sh -c` lines with a nested Cowrie event, 4 `sudo`/`busybox` lines with none); 34 in total.
  - Synthetic negative tests are in `tests/unit/test_rl_training_v5.py`.
- **V6, V8 and V9** belong to later gates and milestones. V7 is stated in every E1 note.
- **Evidence.** `docs/phases/evidence/phase13a_m3.json`.

### 12.8 Gate G2

- **G2 passed on 2026-11-18 (D-162).**
  - Catalogue `cdp-response-v1`, SHA-256 `cbac87dbcfbb0756d90575ba919ca1492a52a88c61199faf9c2af7ad3edf63ee`.
  - Regimes R0, R−, R+.
  - Grid of 111 points.
  - Amendments A1 and A2 (D-160, D-161).
  - Final-verification requirements D-163.
- Final runs must use exactly this hash. Any catalogue change needs a recorded re-review (V8).
- G3 items remain open (`docs/phases/PHASE13A_G3_DECISION_LIST.md`).

## 13. M4: study and pre-registration

### 13.1 Code added at M4

- **`stats.py`** (standard library): Student t, the OLS slope CI, the paired, crossed ("pigeonhole") and artifact
  bootstraps, the crossed random-effects model with Satterthwaite df, and Holm. `scripts/phase13a/planning/stats_np.py`
  mirrors it in numpy for the simulations (D-167); a test checks that they agree.
- **`convergence.py`** (`cdp-convergence-v1`): the five dimensions of spec §11.4, each logged per checkpoint with
  its first-met checkpoint. The runner stops on convergence, the wall-clock cap or the episode cap, and a resumed run
  continues the monitor exactly (tested).
- **Config:** `budget.stopping_rule.kind = "convergence"` with its parameters, and `logging.transitions` (excluded
  from the configuration identity). The study runs log no transitions; M5 runs do.
- **Cache builder:** inputs are streamed one instance at a time, `points` restricts the regimes, and `content` gives
  a hash without the D-153 identity fields (G3-22).

### 13.2 Results (`docs/phases/evidence/phase13a_m4.json`)

These are on validation, `S_plan` and by simulation, under the D-164 study configuration (R+, default point,
`every_snapshot`, `rules`):

- **Study:** 211 distinct runs in three stages (D-165). Every run stopped at the 120,000-episode cap, and none met all
  five convergence dimensions. Under margin-0 safety the §11.2 selection rule selects no configuration.
- **Headroom:** the oracle ties RB-2 in all four regime × cadence combinations, and no RL run exceeded RB-2's
  validation return.
- **Reachable states:** 8 under `rules`.
- **Safety:** the reward-optimal oracle has EAR 0.234, and two of five RL seeds match it.
- **Baselines:** RB-2 scores 16.874 on validation, so the proposed MPI is 0.84.
- **Planning:** the power simulation gives T 10, M_f 30, R 1 and M_f^rob 30, all at the floors. The variance components show zero seed and
  replicate variance, and the RB comparators are degenerate.
- **AC-3:** n_min 400 is confirmed.
- **AC-2b:** the E0 budget falls back to 240,000 episodes, where agreement is 0.886–0.972.

The proposals, the options and the findings that need the owner are in
`docs/phases/PHASE13A_PREREGISTRATION.md` and items G3-23 to G3-25 of the G3 decision list.

## 14. M5–M7: final training, held-out evaluation, bundle

**M5** (D-205; `scripts/phase13a/m5_final.py`; `phase13a_m5.json`):
- 10 E1 seeds (1501–1510) and 10 E0 seeds × 240,000 episodes, monitored without early stop
  (`stop_on_convergence: false`).
- AC-8 passes. AC-7 fails: 7 of 10 seeds converge, and 1502, 1508 and 1509 fail C-S on state 52. AC-2b fails
  (6 of 10 seeds).

**Pre-M6** (D-206):
- The final AC-3 run passes under `rules` (A5; `phase13a_ac3.json`).
- The E2 lab replay is complete (`scripts/phase13a/e2_replay.py`; `phase13a_e2.json`).
- The diagnostic learners L_p, L_b and L_pb (`scripts/phase13a/diagnostic_learners.py`, `m6_learners.py`) live
  outside this package, because the RT-12 guards forbid reimplementing selection or updates here.

**M6** (D-207; `scripts/phase13a/m6_test.py`; `phase13a_m6.json`):
- One sealed, single-use pass at `773c34c`.
- AC-6 fails: RL ties RB-1 and RB-2 exactly.
- AC-13 fails: the procedure-level EAR is 0.044.
- AC-5, AC-15 and AC-16 pass.
- `m6_test.py run` refuses a second pass; `analyse` re-runs the analysis only.

**M7** (D-208; `scripts/phase13a/m7_bundle.py {repro, bundle, evidence}`; `phase13a_m7.json`):
- **Bundle:** `artifacts/rl/cdp-policy-20261120-341d1da74285/`, with the cdp-qtable timestamps fixed to the run's
  `ended_at_utc`.
- **AC-10:** validator ok.
- **AC-11:** a re-run of seed 1501 from `git archive e0935ba` reproduces the table, transition-log and `qtable.json`
  hashes.
- **AC-12:** the regression tool now holds the G3-27 rename map (`RENAMES`).

**Commands used** (D-208: the proposed unified `run_phase13a.py` commands were not built):
- `m5_final.py {caches, run, evidence}`;
- `run_phase13a.py evidence-ac3`;
- `.venv/bin/python scripts/phase13a/e2_replay.py`;
- `m6_learners.py`;
- `m6_test.py {rehearse, run, analyse}`;
- `m7_bundle.py {repro, bundle, evidence}`;
- `regression.py`.

## 15. Limits

- Every E1 result is performance under the declared simulation assumptions (catalogue `cdp-response-v1`
  `cbac87db…`, regimes, H grid, `rules` classification). It is never evidence of real-world attacker behaviour or
  deception effectiveness.
- The sealed test set `S_test^(1)` is used. Any further acceptance attempt needs a re-registration and a fresh
  test set (spec §3.4, §12.6).
