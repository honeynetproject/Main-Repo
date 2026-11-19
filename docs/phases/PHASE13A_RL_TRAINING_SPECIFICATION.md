# Phase 13A Specification — Offline Reinforcement Learning Training, Policy Optimization, and Evaluation

**Project:** Autonomous Cyber Deception Platform Using Reinforcement Learning for Adaptive Honeynet Orchestration
**Phase:** 13A, an inserted phase between Phase 13 and the playbook's Phase 14 (approved as RT-01 = D-136).
**Proposed branch:** `phase13a-rl-training`
**Base:** `071a254`, the commit that contains the Phase 13 second pass (Phase 13 report decision READY, 2026-11-17). The 13A work through M4 is committed as `3bcddc0` (2026-11-19).
**Status:** **Approved and in progress** (D-136 to D-167; M1–M4 done, G2 passed, G3 pending the owner). Paused by the owner on 2026-11-19 during the audit remediation (D-168 to D-185).
**Revision:** 4 (2026-11-17), amended after the independent verification of revision 3; G2 amendments A1–A2 (approved 2026-11-18, D-160, D-161) and A3 (owner decisions D-155 to D-159); **gate G2 passed 2026-11-18 (D-162)**; final-verification clarifications D-163; amendments A4 (D-197) and A5–A6 (D-202), 2026-11-19. Revision history is in §22.
**Decisions:** `docs/phases/PHASE13A_PROPOSED_DECISIONS.md` (RT-01 to RT-14) were recorded in `docs/DECISIONS.md` as D-136 to D-149 (2026-11-17); later 13A decisions are D-150 to D-167.

---

## 0. How to read this document

- **Approved** means a `D-0xx`/`D-1xx` entry already in `docs/DECISIONS.md`. This phase uses those unchanged unless a proposal below says otherwise.
- **Proposed (RT-nn)** means a decision drafted for this phase and still awaiting the owner's approval. Every requirement that depends on a proposal names it.
- **Numbers marked "proposed threshold"** are placeholders. Milestone M4 (§19) fixes them in a pre-registration approved by the owner, *before* any final training run. Episode counts are never fixed in advance (§11.3).
- Evidence claims cite the audit of 2026-11-17 (read-only; reproduced by the commands in §16).

## 1. Objective

Produce a **trained, frozen, versioned and validated tabular Q-learning policy** for the existing 144-state, nine-action agent, using offline simulation only. The Q-table must have reproducible provenance and be fit to serve as the RL condition in the playbook's Phase 19 comparative evaluation.

The phase also builds the reusable infrastructure the project lacks:

- a training runner with configuration, checkpoints and exact resume;
- a frozen evaluator with learning disabled;
- held-out scenario sets;
- baseline policies, plus convergence and coverage analysis;
- a reproducible artifact bundle whose deployment configuration has ε = 0.

The phase must **report honestly** whether the learned policy adds value over simple baselines. Finishing training is not success. A policy that only reproduces the reward table is not "useful performance" (§12.4).

## 2. Why this phase exists (audit findings, 2026-11-17)

| # | Finding | Evidence |
|---|---|---|
| F1 | 35,500 simulator episodes have run, all as phase evidence: 500 (Phase 11, test reward) + 35,000 (Phase 12, 7 configurations × 5 seeds × 1,000) | `reports/phase11/sim_run_a.jsonl` (log SHA `fe6444a6…`); 70/70 Phase 12 log files match the hashes in `docs/phases/evidence/phase12_experiments.json` |
| F2 | No Q-table trained on the project reward was saved. The only saved table, `reports/phase11/qtable.json`, was trained on scripted test rewards that ignore the action, and must never be deployed | `ai_core/rl/reward.py` `ScriptedTestReward`; Phase 12 `_train_and_evaluate` discards its tables |
| F3 | The Phase 12 runs show no measurable learning: reward per 100-episode block is flat (C0 seed 20261116: 15.48 → 15.66), mean \|ΔQ\| does not decrease (0.274 → 0.256), and greedy actions agree across seeds in only 1–3 of 16 visited states | analysis of `reports/phase12/train_C0_20261116.jsonl` |
| F4 | The simulator is open-loop, so the next state never depends on the action (D-108, D-112 condition 5). Q-learning reduces to a contextual bandit and γ has no effect on the policy | `ai_core/rl/simulator.py`, `ai_core/rl/scenarios.py` |
| F5 | The reward terms that depend on the action reduce to a fixed table over (session phase × behavioural risk), with ties in 5 of 6 cells. The other four state features never change the best action | `docs/phases/evidence/phase12_components.json` `single_step_terms_by_phase_risk_profile` |
| F6 | The reward depends on the profile in effect (`EpisodeLedger.profile`), which the 144-state encoding does not contain. In 9 of 13 states where No-op was chosen, its alignment term varied with that hidden profile | `ai_core/rl/intent_reward.py:573`; C0 training log |
| F7 | Weak learning signal: the terms that depend on the action average 0.73 in magnitude, the terms that don't average 2.48, and the spread of rewards for one (state, action) pair has a median standard deviation of 0.81 | C0 training log |
| F8 | The simulator treats all eight profile actions as equally applicable. Phase 13 binds only `SAFE_BASELINE`, `PROFILE_A` and `PROFILE_G`; B–F are rejected with `profile_unsupported` | D-130; `controller/cowrie_http_adapter.py` `BOUND_PROFILES` |
| F9 | The "frozen" Phase 12 evaluation still calls `agent.update`. It runs on the same 8 scripts with the same seed, so its timing jitter equals training episodes 0–7 | `ai_core/rl/simulator.py:233`; `scripts/phase12/run_phase12.py:191` |
| F10 | Only 16 of 144 states are visited. The other 128 rows are all zero, so `select_action` would pick uniformly among all nine actions there, B–F included | Phase 12 logs |
| F11 | Resume is incomplete: the agent's RNG state isn't saved, episode numbering and scenario cycling restart at 0, a reused `IntentAwareReward` raises on repeated episode IDs, and the table file records no training provenance. Its stored ε (0.1) would explore if loaded live | `ai_core/rl/store.py`, `ai_core/rl/simulator.py:158-160` |
| F12 | The playbook has no phase that trains the Q-table. Phase 11 item 8 asks to "test a range experimentally", Phase 12 item 5 compares weight configurations, and Phase 19 item 6 requires "the trained Q-table" frozen for evaluation | playbook text |

## 3. Placement, numbering and dependencies (RT-01)

### 3.1 Recommendation: an inserted phase **13A**, between Phase 13 and Phase 14

- **Existing commitments stay intact.** Phases 14–20 keep their numbers, titles, scopes, gates and owners. No historical document, decision or evidence file is renamed or edited. No existing project document references Phase 14 or later yet; the playbook alone defines them.
- **The trained Q-table exists well before Phase 19 needs it.** It also exists before Phase 18, whose step 4 selects RL actions and whose step 8 checks that the Q-table survives a reboot.
- **Dependencies are explicit.** 13A needs only Phases 7 and 10–13, all completed. It neither needs nor blocks Phase 14: the Safety Guard is independent of the RL agent by design (D-032), so 13A and 14 can run in parallel.
- **13A is a sibling of Phase 13, not part of it.** The Phase 13 report and its READY decision are closed and are not reopened. "13A" sorts next to Phase 13 and keeps file names distinct: `PHASE13A_*`, `phase13a_*`, `scripts/phase13a/`, `reports/phase13a/`.
- **Milestone map:** a new milestone **M8A — Trained policy validated** sits between M8 and M9. Existing milestone IDs are unchanged.

### 3.2 Alternatives considered

| Option | Assessment |
|---|---|
| Renumber: training becomes Phase 14 and Phases 14–20 become 15–21 | Rejected. It breaks the playbook's numbering, team references and the owner's instruction not to renumber |
| Inserted **Phase 18A** (just before Phase 19) | Higher fidelity, since it could train with the Safety Guard and APIs in place. But it leaves Phases 15–18 without a validated artifact and compresses the schedule just before evaluation. Its benefit is captured instead by the revalidation gate (§3.4) |
| Fold training into Phase 19 | Rejected. Phase 19 must evaluate a policy frozen *before* the evaluation (19.6); training inside it mixes model selection with evaluation |
| No training; use the rule-based policy as the "RL" condition | Possible only as an owner decision after a NOT READY result (§18). It is not a default |

### 3.3 Dependency map

```
Phase 7  build_full_session (section0-v1) ───────────────────────────────┐
Phase 10 D-071 split · D-072 cadence (provisional) · sealed TEST D-083–D-094 ─┤
Phase 11 encoder (cdp-state-v1) · registry (cdp-actions-v1) · agent · store ─┤
Phase 12 reward cdp-reward-v1, configuration C0 · personas (reference) ──────┼──► Phase 13A ──► M8A
Phase 13 bound profiles D-130 · outcomes D-122/D-131 · timeouts D-135 ───────┘       │
                                                                                      │ frozen policy bundle
Phase 14 Safety Guard (independent, D-032) ─ parallel; no dependency either way       │
Phase 15 APIs ··········· soft: expose policy_id / Q-table hash in RL decision records ◄┤
Phase 16 dashboard ······ soft: show policy_id, deployed action source (learned/fallback) ◄┤
Phase 17 reports ········ soft: record policy_id with RL actions ◄─────────────────────┤
Phase 18 integration ···· hard: deploys the bundle (steps 4 and 8) ◄──────────────────┤
Revalidation gate R ····· re-run the 13A pipeline if any input in §3.4 changed ◄──────┤
Phase 19 evaluation ····· hard: RL condition = frozen bundle; Q-table hash (19.6) ◄────┘
Phase 20 documentation ·· 13A methodology and limitations
```

### 3.4 Revalidation gate before Phase 19

The 13A pipeline is cheap to re-run: the existing simulator manages about 6,000 steps/s (`phase11_benchmark.json`). Before Phase 19 freezes the policy, 13A is re-run and re-validated against the same acceptance criteria, as a new acceptance attempt with a fresh test set (below), if any of the following has changed since the accepted 13A run:

- the bound profile set (D-130);
- the reward version or configuration;
- the state encoding or action registry;
- the classification cadence (D-072 activation), or the primary cadence used for training;
- the primary classifier mode (for example after an image decision, §10.3.2);
- the Safety Guard's trigger semantics (D-033, Phase 14) where the simulator models them;
- the Cowrie session limits (D-135);
- the response-model assumption catalogue.

The re-run is recorded as a dated 13A addendum. Phase 19's text is not changed.

**A revalidation is a new acceptance attempt with a fresh test set.**

- It never reuses the original single-use `S_test`, or any earlier revalidation's test set, for an acceptance decision.
- It requires a re-registration, a dated amendment of the pre-registration approved by the owner, before any of its test access.
- It uses a fresh test seed set `S_test^(k)` (k = 2, 3, …), generated and sealed as §12.6 describes.
- Earlier test sets may be cited descriptively in the addendum, but they never decide a verdict and never inform the re-registered thresholds.

## 4. Mandatory preconditions

1. The owner approves this specification and RT-01 to RT-14 (or amended versions); the approved items are recorded in `docs/DECISIONS.md` as D-136 onward.
2. The Phase 13 second pass is committed, and the 13A branch is created from that commit.
3. A **baseline test run** in both virtualenvs on the branch base, before any 13A file is added:
   - the pinned SHA-256 values in `tests/integration/test_controller_pipeline.py` must hold;
   - the Phase 11 default path must still reproduce log `fe6444a6…`;
   - every failing test is recorded with its node ID, observed values and environment in a **known-failure register** (AC-12).

   The one known pre-existing failure is `tests/integration/test_router_real.py::test_router_overhead_over_the_phase8_adapter_is_small`: router overhead median < 25 ms; observed 25.2–38.0 ms on this VM, and 27.0 and 29.2 ms on an untouched `e16f22f` tree (Phase 13 report §16.3, §16.5). It is intermittent: it passed in one Phase 13 full run.
4. The audit facts in §2 are re-confirmed on the branch before any code is written.
5. An **independent reviewer** for the E1 response catalogue is named by the owner (RT-04, gate G2). The reviewer must not be the author of the catalogue or the implementing session.
6. If a precondition fails, stop and report BLOCKED. Do not work around it.

## 5. Scope

**In scope:** RT-12 code placement; training runner; configuration; checkpoints and exact resume; provenance; logs and metrics; the Phase 13 action-support model; scenario generators with splits; environments E0, E1 and E2; frozen evaluator; baselines; hyperparameter study on validation; pre-registration; final multi-seed training; convergence, coverage and aliasing analysis; policy table with fallback; held-out evaluation and statistics; artifact bundle; report.

**Out of scope:** see §21.

## 6. A. Training infrastructure

### 6.1 Code placement and boundaries (RT-12)

- New package `ai_core/rl_training/`, standard library only. It may import `ai_core.rl`, `ai_core.observations` and `ai_core.sessions.fullsession`. It must never import `ai_core.classifier` or `controller`.
- The repo-wide guards apply: banned words and classifier isolation (`tests/integration/test_replay_e2e.py`).
- New scripts go in `scripts/phase13a/`, and new tests in `tests/unit/test_rl_training_*.py` and `tests/integration/test_phase13a_*.py`.
- **No pinned file changes.** That covers the ten `ai_core/rl/*.py` files and nine test files listed in `test_controller_pipeline.py`. `ai_core/rl/__init__.py` and `ai_core/observations/` are not edited either.
- Reused unchanged:
  - `ObservationBuilder`, `encode`/`decode`
  - `QLearningAgent` (selection and update), `QTable`, `LearningParams`
  - `REGISTRY`
  - `compute_reward`, `RewardEvidence`, `EpisodeLedger`, `snapshot_facts`, `RewardConfig` (C0)
  - `save_qtable`/`load_qtable`, `table_sha256`
  - `scripted_result`
- **Agent-state interface (RT-12).** The training runner needs two things the pinned `QLearningAgent` does not expose publicly: saving and restoring its RNG state, and changing α and ε during a run. Selection and update logic are never re-implemented.
  - **Preferred design, RT-12 option B:** a small, documented public interface on the agent: `rng_state() -> dict`, `restore_rng_state(state)` and `with_params(params)` (or `set_params`). Adding it modifies the pinned `ai_core/rl/agent.py` (SHA `6e59fea9…`), so it needs a **separate owner decision** that deliberately revises the Phase 11 pin. 13A does not do this on its own authority.
  - **Default without that decision, RT-12 option A:** one adapter module, `ai_core/rl_training/agent_adapter.py`, is the **only** place that touches agent internals. It exposes:
    - `get_rng_state(agent)` and `set_rng_state(agent, state)`, wrapping `agent._rng.getstate()`/`setstate()` with JSON encoding;
    - `set_params(agent, params)`, assigning a validated `LearningParams` to `agent.params`;
    - `check_agent_contract()`, which verifies the pinned `agent.py` hash, that `_rng` is a `random.Random`, and that `params` is a `LearningParams`.
  - **Isolation test:** a source scan of `ai_core/rl_training/` fails if `_rng` or an assignment to `.params` appears anywhere except `agent_adapter.py`.
  - **Contract test:** fails closed if the agent's shape or hash differs. The runner calls `check_agent_contract()` at start and refuses to run on a mismatch.
  - **Risks of option A:**
    1. It depends on a private attribute. This is mitigated by the agent being SHA-pinned, so any change is already a deliberate revision that the contract test catches.
    2. Parameter semantics: ε is read at selection and α/γ at update, so a change takes effect at the next selection or update. The adapter documents this and changes parameters only at episode boundaries (ε schedules) or immediately before an update (visit-count α).
    3. One owner per agent (not thread-safe, D-042 spirit).

### 6.2 Configuration

A training configuration is one JSON document validated against a versioned schema (`cdp-train-config-v1`). The resolved configuration's canonical-JSON SHA-256 (`config_sha256`) identifies the run. It contains:

- environment (`E0` | `E1`), response-model version and assumption set (E1), support model (`cdp-support-v1`), classification mode and cadence (RT-13);
- reward: version `cdp-reward-v1`, configuration name (C0) and the `RewardConfig.to_dict()` hash;
- scenario catalogue version, split (`train` only for training), generator seeds;
- learning: γ, the α schedule, the ε schedule, the initial table (always zeros, D-102), `max_steps`;
- budget: the convergence-driven stopping rule, a hard cap, and the checkpoint interval (§11.3);
- seeds: the master training seed and derived stream names;
- output root (under `reports/phase13a/runs/`).

Defaults reproduce the approved baseline: α 0.1, γ 0.9, constant ε 0.1 (D-028, D-102). The baseline is a reference configuration, not a presumed final one.

### 6.3 Runner and episode loop

- `run_training(config, resume_from=None) -> RunResult`. It owns its own episode loop in the new package, because `run_simulation` cannot disable updates, model action outcomes per action, or react to actions.
- Per step: build the snapshot → `ObservationBuilder.build` → `agent.select_action` → support model (outcome) → response model (E1: next snapshot) → `RewardEvidence` → `compute_reward` → `agent.update` → transition record.
- One `EpisodeLedger` per episode, started fresh (no reuse across episodes, which fixes F11).
- Terminal reasons are the approved set: `session_closed`, `max_steps` and `safety_guard` (D-123, D-124). E1 adds no new reward terminal. A persona abort is a session close (§7.4).

### 6.4 Randomness, episode numbering and resume correctness

- **Global episode index.** `episode_index` runs 0…N−1 across the whole run, including resumes. The episode ID is `"{run_id}-e{episode_index:07d}"`; the session ID is derived from it.
- **Counter-based environment randomness.** Every environment stream gets a fresh generator per episode, `random.Random(f"{master_seed}:{stream}:{episode_index}")`. The streams are scenario choice, generator parameters, timing jitter and IDs.
  - The action-dependent streams, outcomes and reactions, are derived per step: `random.Random(f"{master_seed}:{stream}:{episode_index}:{step}")`. The agent's choice therefore never shifts another step's random numbers, which gives common random numbers across policies and actions (§8.3, §12.5).
  - Environment randomness needs no persisted state, so resume is exact by construction.
- **Random-stream requirement (mandatory in the new runner).** The number of random draws an action consumes must never change any random number used elsewhere:
  - The outcome stream and the reaction stream are separate generators. Neither is shared with scenario, timing or ID streams, and both are re-derived at every step.
  - Actions whose outcome is deterministic consume no outcome draw: No-op always, and actions 1–8 whenever their sensitivity rates (expiry, and failure for 1, 2 and 8) are 0. When a rate is non-zero, the draw comes from that step's own outcome generator, so it cannot shift any other random number.
  - A test (T-RT02-1(d)) asserts that changing the action at one step leaves every other step's draws unchanged.
  - **Compatibility mode (§6.8) does not meet this requirement.** It reproduces the Phase 12 generators, where the sequential `"{seed}:outcomes"` stream is advanced by actions 1–8 but not by No-op (`ai_core/rl/simulator.py` `_simulated_outcome`). Compat mode therefore never claims that roll-outs under different actions are paired or equivalent. The single exception is reject and fail rates of exactly 0: every outcome is then `applied` whatever the draw, and the other Phase 12 streams (jitter once per episode, IDs per build) do not depend on the action. That exception holds only when verified by test T-RT02-1(d).
- **Agent randomness** is the only sequential stream. Its state (`random.Random.getstate()`, JSON-encoded) is saved in every checkpoint and restored on resume.
- **Schedules** are pure functions of (`episode_index`, step counter, visit counts). Their position is saved in the checkpoint.
- **Checkpoints only at episode boundaries**, so there is never a partial episode or open ledger to save.
- **Resume correctness requirement:** a run interrupted at two or more checkpoints and resumed must produce the same concatenated transition-log hash, final `table_sha256`, visit counts and metrics as an uninterrupted run. Wall-clock fields are excluded from the determinism hashes.

### 6.5 Checkpoints

Each checkpoint is written to `reports/phase13a/runs/<run_id>/checkpoints/ckpt-e<episode_index:07d>/`:

- `qtable.json`: cdp-qtable v1, via `save_qtable`. Its stored params are the *current* training params, so it is explicitly a training checkpoint.
- `state.json`: `episode_index`, global step counter, schedule position, agent RNG state, cumulative metrics, `config_sha256`, the previous checkpoint's hash, and `"deployable": false`.
- `metrics.json`: the per-checkpoint frozen validation metrics (§11.4).
- `SHA256SUMS`.

Restore verifies:

- all checksums;
- the `config_sha256` match;
- the encoding and registry match (via `load_qtable`);
- the code-hash match from the manifest.

On any mismatch, restore refuses to load and never repairs anything (D-104 spirit). Checkpoints are never deployable (RT-08).

### 6.6 Provenance (RT-09)

`manifest.json` per run records:

- `run_id`, `config_sha256`, the full resolved configuration;
- git commit and clean/dirty flag (a dirty tree makes the run ineligible for the final bundle);
- SHA-256 of every source file used: `ai_core/rl/*.py`, `ai_core/observations/*.py`, `ai_core/sessions/fullsession.py`, `ai_core/rl_training/*.py` and the runner script;
- Python version and platform;
- `encoding_spec()`, `REGISTRY.snapshot()`, reward version and config hash, support-model version, response-model version and assumption-set hash, scenario-catalogue version and hash, classification mode and cache hash (RT-13);
- seeds, episodes completed, checkpoint list with hashes, segment log hashes, start and end times.

### 6.7 Logs and metrics

- **Transition log** (JSONL, canonical JSON, one file per segment between checkpoints). It contains the Phase 11/12 fields (§9 of the Phase 11 spec plus `reward_components`), plus:
  - `episode_index`, `outcome`, `outcome_code` (e.g. `profile_unsupported`);
  - `profile_before`, `profile_after`;
  - budget state before the transition: alignment budget remaining, novelty budget remaining, engagement paid, repeat penalty paid (all from the ledger), and exhaustion flags;
  - `bootstrap_action` (the argmax over all nine of Q(s′)) and `unsupported_bootstrap` (true when that argmax is one of actions 3–7);
  - `response_classes`, fired reaction-rule IDs and the response regime ID (E1);
  - `selection_mode`, current α and ε.

  It never contains raw dataset commands (D-077); synthetic scenario text is allowed.
- **Episode log:** return, weighted components, steps, terminal reason, final dwell, profile timeline, unsupported and rejected counts, safety-trigger flag.
- **Run metrics:**
  - learning curves (moving-average return, per-window mean \|ΔQ\| on covered pairs);
  - greedy-policy change rate between checkpoints;
  - visit counts per (s, a);
  - coverage (§11.5) and the aliasing indicators (§9).

### 6.8 Compatibility mode (correctness anchor)

A configuration flag `compat_phase12=true` makes the runner run under Phase 12 semantics:

- Phase 12 reference scenarios cycled in order;
- uniform outcome rates, constant ε;
- the Phase 12 seed-derived generators;
- one segment.

**Requirement:** for C0 with seed 20261116 and 1,000 episodes, the runner's final `table_sha256` must equal `b3adf597f63a7740623e653ea10c9f222cfc1c5ec41d87476ed961b62b6fa7a4`, and its records must equal those in `reports/phase12/train_C0_20261116.jsonl` (log SHA `15f46835…`). This proves the new loop computes the same updates as the approved simulator.

**Scope of the compatibility claim.**

- Compat mode reproduces one recorded trajectory: the same seed and the same agent, so the same action sequence.
- It uses the Phase 12 semantics, in which B–F are *applied*; it does not use `cdp-support-v1`.
- It makes no claim about paired roll-outs under different actions, except at zero reject and fail rates as verified by T-RT02-1(d) (§6.4).

## 7. B. Simulator suitability and environments

### 7.1 The problem

In the current simulator (F4, F5) the best achievable policy is the myopic argmax of the fixed reward table, and training can only rediscover D-119 to D-121. Meaningful sequential learning needs actions to influence later observations. Real attacker reactions to the project's profiles have never been measured, so any influence must be modelled in a way that keeps what is measured separate from what is assumed.

### 7.2 Evidence categories (every E1 element carries one)

| Category | Meaning | Examples in this project |
|---|---|---|
| **E: empirically supported** | Verified behaviour of *our own system*, measured in Phase 7–13 tests or the lab | Per-profile command responses (D-130, Phase 13 lab 16.8): under `SAFE_BASELINE` the 15 egress names return "command not found" (exit 127, `cowrie.command.failed`); under `PROFILE_G` six commands return fixed templates; `PROFILE_A` is stock. Controller outcomes and codes (D-122, D-131; B–F `profile_unsupported`). Cowrie session limits (D-135: idle 180 s, hard limit 1,200 s after login). Classifier outputs of the deployed model on a given text (RT-13 router cache). Phase 10 finding that short prefixes tend to be labelled `Harmless` |
| **S: synthetic assumption** | A modelled attacker reaction with a stated rationale, not measured | "A dropper bot whose downloader fails tries its next downloader, then gives up"; "a bot ignores command output" |
| **H: hypothetical dynamics** | A parameterized possibility explored as a sensitivity range, with no claim that any value is true | Probability that a human operator continues after a template response; delay between an action and the attacker's next command; when a scripted safety trigger fires (D-124) |

**What E1 results mean.** E1 results show how a policy performs **under the declared simulation assumptions**. They are not evidence of real-world attacker behaviour or deception effectiveness, and must never be described that way, in the report, the bundle summary, the evidence JSON or the dashboard. Every reported E1 result names its assumption-set hash, response regime and H-grid point.

### 7.3 Environments

| Env | Purpose | Transition model | Used for |
|---|---|---|---|
| **E0** | Correctness of learning | Open-loop, as in Phase 12, plus the Phase 13 support model (§8) | Learning-correctness checks: the learned policy must match the myopic reward-table policy in covered states (AC-2b). No usefulness claim |
| **E1** | Sequential decision value, under declared assumptions | Closed-loop: mechanical layer (E) + reaction layer (S/H), §7.4 | Hyperparameter study (validation), final training, held-out evaluation, usefulness test (§12.4) |
| **E2** | Realism audit | Replay of recorded lab sessions; no counterfactual outcomes | State-distribution check, decision audit, mechanical-layer validation (§10.5). Never training, never a performance claim |

### 7.4 Closed-loop response model (E1), proposed in RT-03 and RT-04

**Is it needed?** Yes, if the phase is to test anything beyond the reward table. Without it, Q-learning is a contextual bandit (γ irrelevant) whose optimum is the fixed table, so "training" adds nothing over the rule-based policy. The alternative is to accept the bandit framing and use a rule-based policy (§3.2, §18). That is an owner decision, not a default.

**Structure.** A persona script is a sequence of *intended* commands with timing and branch points. Each step:

1. **Mechanical layer (E).** For every command at step t+1, compute its response class under the profile in effect when it executes:
   - `stock`;
   - `egress_not_found` (`SAFE_BASELINE` and a registered egress name or path);
   - `template` (`PROFILE_G` and one of `uptime`, `w`, `last`, `dmesg`, `lscpu`, `nproc`).

   The profile used for a command is the **effective profile** defined in item 2. With d = 0 it equals the ledger's `profile_after` (the target if the outcome is `applied`, otherwise unchanged).
2. **Timing of application: semantics `cdp-apply-timing-v1` (the semantics are fixed; only the delay d is an H parameter).** These rules are fully specified and are not left to the implementation:
   - **State.** The simulator keeps an *effective profile* E, under which commands execute (initially `PROFILE_A`, D-113), and at most one *pending change* P = (target T, remaining commands r).
   - **Creating a change.** When a decision's outcome is `applied` with target T:
     - if a pending change exists and T equals its target, nothing changes (no reset of r);
     - else if T equals E, any pending change is discarded and no new one is created;
     - otherwise P := (T, d), replacing any earlier pending change that had not yet taken effect.
   - **When it takes effect.** Immediately before each subsequent command the persona issues, in order: if P exists and r = 0, then E := T and P is cleared. The command then executes under E. If P still exists, r := r − 1. With d = 0, the change takes effect before the first command of the next step. With d > 0, the first d commands after the decision still run under the old profile, and the count carries across steps if a step has fewer than d commands.
   - **Later decisions while a change is pending.** No-op (`applied`, no target), `rejected`, `failed`, `expired`, and the closing-snapshot decision (no outcome) **do not affect** P. It takes effect exactly as scheduled. Only a later `applied` action with a different target replaces it, by the rule above.
   - **Session end** discards any pending change.
   - **The reward ledger is unchanged** (Phase 12): its profile changes at the decision, whatever d is. With d > 0 the reward's profile and the effective profile can disagree for up to d commands. This is a documented H-sensitivity limitation.
   - **Default and grid.** d = 0 is the default. Its other levels are on the H-grid (§7.4 "Assumption grid").
3. **Reaction layer (S/H).** The persona's next step is chosen by declared rules. *(Amendment A2, G2 finding F-02; approved 2026-11-18, D-161.)* For each command the persona issues, the reaction function receives exactly these four per-step inputs, and nothing else:
   - **the persona's own command**: the command line it has just issued, taken from its script or from one of its earlier reactions;
   - **that command's response class** under the effective profile (item 1);
   - **the persona's own state**: its family, its downloader order, its payload name, its exploration list, the rules already fired, its fallback-attempt count, and whether it is skipping payload commands;
   - **a uniform draw from the dedicated per-step `reaction` random stream** (§6.4). It is used only to decide whether a probabilistic rule fires. The same stream also supplies the modelled reaction delays, and no other component draws from it.

   The function is parameterised by the run's fixed catalogue configuration: the response regime and the H-grid point. That configuration does not change during a run. Possible reactions: try the next downloader, skip a stage, retry k times, abort (session close), or continue unchanged.
   - **Personas cannot observe controller outcomes.** Whether a decision was `applied`, `rejected`, `failed`, `expired` or had no outcome, its result code, and the requested action are never inputs to the reaction layer. A persona perceives the system only through the response classes of its own commands under the effective profile. So two decisions that leave E and P identical produce identical persona behaviour.
4. **System limits (E).** The session ends at the D-135 limits (idle > 180 s, or 1,200 s after login) or at the script's end. A persona abort is a `cowrie.session.closed`-equivalent end, i.e. reward terminal `session_closed` (D-123).
5. **Safety trigger (H).** It stays a scripted simulation input (D-124; D-033 still open). In E1 it fires only if the persona actually reaches the triggering command.

**Circularity guard (mandatory).** The reaction layer must not read:

- the reward, the alignment table (D-119), the risk or overhead sets (D-120, D-121);
- state features, the action ID, the agent (its Q-table, policy or exploration state), or the controller outcome and result code.

Its per-step inputs are only the four listed in item 3. The system's behaviour reaches the reaction layer only through response classes: the current command's class directly, and earlier classes through the persona's state and the commands its earlier reactions issued. Response classes depend on the controller's decisions only through the effective profile. *(Amendment A2; wording made exact in the final G2 verification, 2026-11-18.)* Otherwise the dynamics would encode the reward's preferences (for example "aligned profiles keep attackers longer") and "learning" would be circular.

This is enforced by the API and by tests:
- **API.** `response_model.react(regime, point, state, command, response_class, chooser)` takes the fixed catalogue configuration plus the four inputs. `chooser` exposes only the `reaction`-stream draw.
- **Tests.**
  - a test pins the signature, the persona-state fields and the chooser's single method;
  - an import and source scan of the reaction module;
  - a runtime check of every call E1 makes;
  - the AC-3 exact-identity controls (§17.1).

**Assumption catalogue (RT-04).** Every reaction rule and parameter has:

- an ID (`SA-nn` for synthetic, `HD-nn` for hypothetical);
- the families it applies to;
- its trigger (response class);
- its effect;
- its rationale and source category;
- its default value;
- for H, its sensitivity range.

The catalogue is versioned (`cdp-response-v1`) and hashed into every manifest.

**Response regimes (RT-04).** The catalogue defines three regimes. Each is a complete, internally consistent setting of every S rule (H parameters vary within it, below):

| Regime | Attacker reaction to response classes | Role |
|---|---|---|
| **R0 neutral** | None. Personas follow their script whatever the response; only the mechanical layer applies. By V2 it reproduces E0 trajectories | **Negative control.** No sequential advantage exists, so RL must not beat RB-2 by the minimum practically meaningful improvement (MPI, §12.5) |
| **R− adverse** | Response-sensitive personas treat failures or templates as signs of a honeypot: they shorten the session, skip stages or abort | Tests whether adaptation harms engagement when deception is detected |
| **R+ favourable** | Personas retry, try alternatives or explore further after failures or templates | Tests whether adaptation can exploit engagement opportunities |

The primary regime for the usefulness test is pre-registered at gate G3. Results are reported for **all three**.

**Assumption grid.** The pre-registered H-grid is the full factorial of every H parameter's pre-registered levels (at least low, default and high), crossed with the three regimes. Sensitivity analysis covers the **full** grid (V6). If the full factorial exceeds the computational cap set at M4, the owner must approve a reduced design (for example a documented fractional factorial) at G3. The grid is never trimmed after results are seen.

**Independent review (RT-04).** Before any final run, the catalogue (rules, regimes, H-grid, rationales, categories) is reviewed by the independent reviewer named under precondition 5. The review record (`docs/phases/PHASE13A_RESPONSE_CATALOGUE_REVIEW.md`) lists each finding and its resolution, and confirms:

- every rule's category (E/S/H) is correct, and nothing S or H is presented as E;
- the circularity guard holds;
- the regimes are genuinely neutral, adverse and favourable;
- the grid covers plausible ranges.

Gate G2 requires both the review record and the owner's approval.

### 7.5 Validation requirements for E1

| ID | Requirement |
|---|---|
| V1 | **Mechanical conformance.** Response classes equal the D-130 contract for every (profile, command) pair in the catalogue. Tests compare against the extension's registered egress names and template set, and against the lab evidence |
| V2 | **Null-reaction equivalence.** With every reaction rule disabled, E1 produces exactly the E0 trajectories (same records for the same seed) |
| V3 | **Circularity guard** holds (API and test) |
| V4 | **Traceability.** Every E1 transition logs the response classes and the IDs of the reaction rules that fired |
| V5 | **Lab replay of the mechanical layer.** *(Amendment A1, G2 finding F-01; approved 2026-11-18, D-160.)* Where a recorded lab session's profile timeline is available (`reports/phase13/`), every input event is classified under the profile in effect. Two evidence channels are checked and **reported separately**: <br>(a) **Cowrie event channel.** The inputs carrying a `cowrie.command.failed` event must equal, both ways, the inputs with a predicted suppression resolved by Cowrie's own shell (route `shell`). The nested inputs that Cowrie logs for `sh -c`/`bash -c` arguments and for script lines count as inputs. <br>(b) **Lab terminal-verdict channel.** Every predicted suppression without its own `cowrie.command.failed` event carries the lab's own verdict that the egress program's output is absent in S1 and present in S2. These are `sh -c` outer lines, whose nested input carries the event, and `sudo`/`busybox` lines, which log no Cowrie event. Verdicts are terminal-output comparisons. They are never counted or described as Cowrie events. <br>Phase 13 lab S1: 140 input events (135 lab-issued, 5 nested). 27 `cowrie.command.failed` events. 7 further predicted suppressions are evidenced by lab verdicts (3 `sh -c` lines with a nested Cowrie event; 4 `sudo`/`busybox` lines with none). That gives 34 predicted suppressions in total. 2 script-file invocation lines are excluded, because script contents are not modelled. This is the only empirical validation available, and it covers the mechanical layer only |
| V6 | **Sensitivity.** Usefulness and safety are evaluated at **every point of the full pre-registered grid** in all three regimes. The primary acceptance test runs only under the primary (training) configuration (§12.5.2, AC-6). Every other point and regime is evaluated in the separate robustness analysis, with powered per-condition sample sizes and intersection–union non-inferiority (§12.5.4, AC-16), plus safety condition S-6. Results that hold only at some grid points are reported as conditional and are mapped across the grid |
| V7 | **Statement of limits.** No attacker-reaction rule is empirically validated. The report states this, and Phase 19 is where reaction data first appears |
| V8 | **Independent review.** The catalogue review record exists, every finding is resolved or explicitly accepted by the owner, and the reviewed catalogue hash equals the hash used in final runs |
| V9 | **Neutral control.** In R0, RL does not beat RB-2 by MPI or more (§12.5). A violation is treated as a defect signal (a leak of action information, or overfitting) and investigated before any usefulness claim |

### 7.6 Limitations to state in the report

- E1 reactions are assumptions.
- Personas are hand-authored.
- The mechanical layer models response classes, not full Cowrie output.
- `PROFILE_A`'s stock egress behaviour is treated as one class.
- IoC evidence is unavailable (D-125).
- The safety trigger is scripted (D-124).

## 8. C. Action compatibility (RT-02)

Two objects are involved and must not be confused: the **learning agent**, used in training, and the **frozen policy table**, which is what gets deployed.

### 8.1 Training: the agent and its action space are unchanged

- **Agent unchanged.** The existing nine-action `QLearningAgent` is used as it is: `cdp-actions-v1` registry, 144 × 9 Q-table, ε-greedy over all nine actions, Bellman update with the maximum over all nine actions of Q(s′, ·) (D-102, D-110).
- **B–F may be selected during training,** by exploration or by exploitation, exactly as D-110 provides. There is no masking.
- **Their outcomes mirror the controller.** Support model `cdp-support-v1` is evaluated in this **precedence order**. The first rule that applies decides the outcome:

  | # | Condition | Outcome given to the reward | Reward consequence |
  |---|---|---|---|
  | 1 | **Closing-snapshot decision** (the decision taken on the snapshot whose session is closed, D-123), for **every** action. The support table is not consulted | **no outcome** (`None`); terminal reason `session_closed` | 0, terminal update, episode ends (D-123). `RewardEvidence` refuses any outcome here, so "rejected on a closing snapshot" cannot occur |
  | 2 | *(Sensitivity runs only; rate 0 by default)* request expiry, for actions 1–8 | `expired`, code `request_expired`; profile preserved | P_action 2 (D-122, D-131) |
  | 3 | Action 0 (No-op) | `applied`, code `no_op`; profile preserved | no penalty (D-122) |
  | 4 | Actions 3–7 (`PROFILE_B` to `PROFILE_F`) | `rejected`, code `profile_unsupported`; profile preserved | P_action 2 (D-122) |
  | 5 | Actions 1, 2, 8 (`SAFE_BASELINE`, `PROFILE_A`, `PROFILE_G`) | `applied`, or `failed` at the sensitivity failure rate (default 0). Expiry is rule 2 | P_action 2 only if not applied |

  **The live controller's codes, and how they map.**
  - **`session_closed`** (Phase 7 reports the session closed; controller status `expired`) and **`session_not_found`** (the Cowrie extension no longer holds the session; status `expired`) are both represented to the reward as the closing-snapshot decision: no outcome, reward 0, terminal (D-131).
  - **Order of checks.** The live controller checks request age **first**, then session status, and both before profile support (`controller/core.py` `submit`). So a B–F request on an ended session yields `request_expired` if it is too old, otherwise `session_closed` or `session_not_found`. It never yields `profile_unsupported`.
  - **On the closing-snapshot decision**, the reward bridge returns no outcome whatever the controller reports (`controller/reward_bridge.py` `reward_outcome`, D-123). That is rule 1.
  - **On a non-closing decision** (a race between snapshot and request, which the simulator does not model, see below), `request_expired` pays P_action 2, while `session_closed` and `session_not_found` pay 0 (D-131).
  - **`expired` with code `request_expired`** (the request was too old) is an ordinary non-applied outcome: P_action 2, profile preserved (D-131).
  - The live controller can also return `expired` for a No-op request (the age check precedes the No-op branch), but the Phase 12 reward cannot represent a non-applied No-op (D-122; the Phase 13 reward bridge raises `OutcomeNotRepresentable`). The simulator therefore never draws expiry for No-op. The report lists this as a known simulation–live difference.
  - The simulator models a session ending only at a closing snapshot or a persona abort, so rule 1 covers every ended-session case. No race between snapshot and request is simulated.
- **The existing rejection penalty is kept.** A rejected action pays P_action = 2 (D-122). The value and formula of `cdp-reward-v1` are untouched.
- **Full-state reward identity.** Let the *full simulation state* x be everything the simulator holds at a decision:
  - the decision state s;
  - the reward ledger: profile in effect, budgets paid, seen types, labels and IoCs, decisions, running totals;
  - the effective profile E and any pending change P (§7.4 item 2);
  - the persona's script position, branch and retry state;
  - the session clock and the step index, from which the per-step random streams are derived (§6.4).

  For any x, compare a B–F action under rules 1, 2 or 4 with No-op under rule 1 or 3:
  1. **Resulting profile:** identical. Neither changes the ledger profile, E or P.
  2. **Next full state:** identical, except the ledger's running totals (`total`, `positive_total`), which feed only the reward-bound check (that check cannot trigger, because the per-decision minimum includes P_action). The Observation Builder takes no action input. The mechanical layer depends only on E and P. Personas cannot observe outcomes (§7.4 item 3). The per-step streams make random draws action-independent (§6.4).
  3. **Reward:** on a **non-closing** decision, r(B–F) = r(No-op) − 2. On a **closing** decision both are exactly 0, so the difference is 0. The 2 is exact in real arithmetic. In floating point, `compute_reward`'s summation can differ by about one unit in the last place (≤ 4.4 × 10⁻¹⁶ observed), so tests compare with an absolute tolerance of **1 × 10⁻⁹**. The identity holds for every configuration C0–C5, because P_action is unweighted (D-122).
  4. **Continuation value:** in the full state, Q_full(x, B–F) = Q_full(x, 0) − 2 · 1[x is not a closing decision].

  The verification of revision 2 checked items 1 and 3 against `compute_reward` over 2,031,840 transition pairs: all 144 states, all 8 profiles in effect, 6 budget states, 4 ends, 5 evidence variants and outcomes `rejected`, `failed` and `expired`. There were no profile or ledger mismatches and no asymmetric errors. The non-closing difference was 2 within 4.4 × 10⁻¹⁶, and the closing difference was 0.
- **Why the 144-state learner cannot rely on this identity.** The agent observes only s, not x. Its estimate Q̂(s, a) is a weighted average of **its own bootstrapped targets**, r + γ · max_a′ Q̂(s′, a′) (or r alone at a terminal transition), taken over the hidden part of x (profile in effect, budgets, pending change, persona state, whether the decision is a closing one). The weights are the distribution w_a under which (s, a) was actually sampled during training. That distribution differs between actions:
  - B–F are sampled almost only by exploration, spread over the whole run.
  - No-op is sampled mostly while it is greedy at s, i.e. in particular periods.
  - The hidden-state distribution at s shifts as the policy changes elsewhere, and α weights recent samples.

  For a hidden situation h, write U(h) = E[r(h, 0) + γ · max_a′ Q̂(s′, a′) | h], the learner's expected target after No-op (with r alone when the transition is terminal). B–F from the same h leads to the same next full state, hence the same s′ and the same bootstrap term, with reward 2 lower on non-closing decisions. So its expected target is U(h) − 2 · 1[h non-closing]. At a stationary point of the updates:

  Q̂(s, B–F) − Q̂(s, 0) = Σ_h [w_B(h) − w_0(h)] · U(h) − 2 · Σ_h w_B(h) · 1[h non-closing].

  The first term can be positive and larger than the second. U(h) uses the learner's own values Q̂(s′, ·), not the true full-state values, because the learner bootstraps on its aliased table. With constant α, or while the policy is still changing, there is no stationary point, and the estimates track recent targets under shifting weights, which adds further deviation.

  *Example:* a state with a non-closing hidden situation whose No-op target U is 10, and a closing one whose target is 0. If No-op's samples split 20/80 between them and B–F's split 50/50, then Q̂(s, 0) = 2.0 while Q̂(s, B–F) = 0.5 × (10 − 2) = 4.0. A state that only ever occurs at closing decisions ties, and finite-sample noise adds further deviations.

  **Therefore this specification makes no claim that Q̂(s, B–F) < Q̂(s, 0), or that the maximum over nine actions and the maximum over the supported four converge to the same value.** Bootstrapping over all nine stays exactly as approved (D-110). The guarantee that no unsupported action is deployed comes from the policy table (§8.2), not from the identity.
- **Unsupported bootstrapping is a reported diagnostic, not a convergence requirement.** When the maximum over nine of Q̂(s′, ·) is attained by an action 3–7, the transition is logged with `unsupported_bootstrap` (§6.7). Per checkpoint, the report gives:
  - its share;
  - the states involved;
  - the distribution of Q̂(s, B–F) − Q̂(s, 0).

  These are compared with a pre-registered **diagnostic ceiling**†. Exceeding the ceiling is flagged and examined in the §18.2 diagnosis, under learning process or partial observability. **Neither a decline nor staying below the ceiling is an acceptance or convergence condition.**
- **Source of the supported set.** It is restated in `ai_core/rl_training/`, which cannot import `controller`. A test asserts it equals `controller.cowrie_http_adapter.BOUND_PROFILES` and the D-130 bindings.
- **Counterfactual "full support" runs** (B–F as `applied`) are allowed only as labelled sensitivity analyses and never produce a deployable artifact.

### 8.2 Deployment: only actions 0, 1, 2 and 8

- **The frozen policy table (§13) may contain only actions 0, 1, 2 and 8.** No unsupported action can be deployed. The artifact validator rejects a table containing any other action.
- **Relationship to D-110.** D-110 defines the **learning agent's** action space: what it explores, exploits and bootstraps over during training. 13A does not change it.
  - The deployment restriction applies to a **different object**: the policy table, a deterministic function derived from the trained Q-table after training ends and used without further learning.
  - Restricting that function to supported actions is not per-state action masking in the learning sense. The agent never sees the restriction, the Q-table keeps nine columns, and the update is unchanged.
  - In the full simulation state, an unsupported action is never better than No-op (§8.1, item 4). But the 144-state learner's estimates are not guaranteed to respect that (§8.1, "Why the 144-state learner cannot rely on this identity"). The restriction is what guarantees that stale, aliased or insufficiently explored B–F values can never become a deployed decision.
  - If a later integration ever used the raw agent instead of the policy table (forbidden by RT-08), a B–F selection would simply be rejected by the real controller, the same outcome the agent trained on.
- **Rates:** in every frozen evaluation the unsupported-action rate must be **0**.

### 8.3 Required tests (in addition to §15)

| Test | Requirement |
|---|---|
| T-RT02-1 full-state reward identity | **(a) Enumerated full-state property test** over the decision state (all 144) × profile in effect (all 8; A, S and G required) × ledger budget state (first decision; fresh; alignment partly and fully spent; novelty and engagement caps spent; repeat floor reached) × end (none, `max_steps`, `safety_guard`, closing) × next-snapshot evidence (rich; repeated command; unclassified; commands unavailable; dwell unknown) × B–F action (3–7) × B–F outcome (`rejected`; plus `failed` and `expired`, to cover every non-applied outcome the reward accepts) against No-op (`applied`; no outcome when closing), for C0 on all states and C1–C5 on a subset. Assertions: on a closing decision both totals are exactly 0 (difference 0); otherwise \|(r_No-op − r_B–F) − 2\| ≤ 1 × 10⁻⁹; `profile_after` equal; ledgers equal in every field except `total` and `positive_total`; `RewardError` raised for both or for neither (error symmetry); `RewardEvidence` refuses any outcome on a closing decision, for every action (precedence rule 1). **(b) Paired roll-outs with common random numbers** in E0, and in E1 for each regime and each grid level of d, over a pre-registered sample of scenarios and seeds, including steps where a delayed change is pending. Two episodes identical up to step t take No-op in one arm and a B–F action in the other at t, then follow the same observation-only reference policy. Assertions: identical subsequent observations (state IDs, features, derivations, snapshot texts, response classes, fired reaction rules, outcomes, E and P); identical ledgers except running totals; return difference = 2 · 1[decision t not closing] within 1 × 10⁻⁹. **(c) Learner-level diagnostics, not assertions:** the per-seed distribution of Q̂(s, B–F) − Q̂(s, 0) over covered states, including its sign, is reported (§8.1). It never makes the test pass or fail. **(d) Random-stream requirement (§6.4):** in the new runner, changing the action at one step leaves every other step's draws unchanged. In compat mode the check runs only at zero reject and fail rates, where later outcomes and observations must be identical. With non-zero rates no equivalence is claimed |
| T-RT02-2 unsupported bootstrapping | A hand-built table where Q(s′, 5) is the maximum over nine: the logged target uses that maximum (D-110 preserved), `unsupported_bootstrap` is true, and the per-checkpoint share and distribution are reported against the diagnostic ceiling. A replay over a training log recomputes every target from the logged values. No assertion is made that the share declines |
| T-RT02-3 training selection unchanged | With ε = 1, B–F are selected at their uniform rate (≈ 5/9 of selections); each yields `rejected`/`profile_unsupported`, P_action 2 and an unchanged profile |
| T-RT02-4 policy-table validation | All 144 entries are in {0, 1, 2, 8}. Adversarial tables (B–F the strict maximum in some covered states; all-zero rows; ties between a supported and an unsupported action) still yield supported entries, and the defect is recorded. The validator rejects a policy table with any entry outside {0, 1, 2, 8}, a wrong length, an unknown version or a checksum mismatch |
| T-RT02-5 support-set source | `cdp-support-v1` equals `BOUND_PROFILES` and the D-130 bindings |
| T-RT02-6 delayed-change semantics | For d ∈ the grid levels: every case of `cdp-apply-timing-v1` (§7.4 item 2). That covers creation; a same-target reapply (no reset); a reapply of the effective profile (pending change discarded); a different target replacing a pending change; and No-op, `rejected`, `failed`, `expired` and closing decisions leaving a pending change untouched. Commands before and after the change point execute under the documented profile, the count carries across steps, and a pending change is discarded at session end |

## 9. D. State and reward consistency (RT-05)

**The dependency.** `compute_reward` derives `profile_after` from the action, the outcome and the ledger's hidden `profile_before`. Under `cdp-support-v1`, the profile in effect is always one of `PROFILE_A` (initial), `SAFE_BASELINE` or `PROFILE_G`. It matters to the reward for:

- action 0;
- actions 3–7 (always rejected);
- any failed or expired outcome of 1, 2 and 8.

In E1 it also drives the response classes. The episode budgets (alignment 15, novelty cap 20, engagement cap 10) are further history-dependent quantities missing from the state.

**Treatment, without changing the approved 144-state space (D-102) or the reward values (D-111 to D-127):**

1. **The agent keeps observing `cdp-state-v1` only.** The problem is documented as partially observable, with two hidden components:
   - **H_p, hidden active profile:** the profile in effect, one of A, S or G.
   - **H_b, hidden reward-budget state:** whether the alignment budget (15), novelty cap (20) and engagement cap (10) are exhausted. That is three binary flags, 8 combinations. The engagement fraction and repeat-floor state are logged but not used as diagnostic dimensions.
2. **Logging.** Every transition logs `profile_before`, `profile_after` and the budget state (§6.7).
3. **Per-state aliasing indicators, computed separately for H_p and H_b:**
   - the share of decisions in the state whose hidden value differs from the state's modal value;
   - the share of the variance of the immediate reward of each supported action explained by H_p, by H_b, and by both;
   - for H_b, the share of transitions with any budget exhausted, by step position.
4. **Effect on policy performance.** Three **diagnostic learners** are trained on the same training episodes with the same configuration and seeds, then evaluated frozen on the same held-out episodes as the deployed policy (pre-registered secondary analyses within the single test pass):

   | Learner | Observation | Table | Measures |
   |---|---|---|---|
   | L_p | (state, H_p) | 144 × 3 rows × 9 | value of knowing the profile |
   | L_b | (state, H_b) | 144 × 8 rows × 9 | value of knowing the budget state |
   | L_pb | (state, H_p, H_b) | 144 × 24 rows × 9 | value of knowing both |

   With R(·) the mean frozen held-out return:
   - individual effects are Δ_p = R(L_p) − R(RL) and Δ_b = R(L_b) − R(RL);
   - the combined effect is Δ_pb = R(L_pb) − R(RL);
   - the interaction is Δ_pb − Δ_p − Δ_b.

   Each is reported with the clustered-bootstrap CIs of §12.5, per regime, plus each learner's coverage. Larger tables are harder to cover, so a diagnostic with poor coverage gives a conservative, possibly biased estimate, and the report says so.
5. **What the diagnostic learners are, and are not.** They measure how much the hidden information would be worth. **They are not a solution to the deployed agent's partial observability.** They are never saved as `cdp-qtable`, never deployed, never offered as the policy, and their table shapes are not the approved one. A large Δ does not authorize any change to the state space.
6. **Materiality.** The threshold is an **absolute number in reward units**, derived from validation data at M4 and frozen and recorded at G3, before any test access. It is never derived from held-out test returns and never revised after test access. Proposed: equal to the MPI (§12.5)†; the owner may set a different absolute value at G3. If Δ_p, Δ_b or Δ_pb exceeds it, the report records the evidence and may raise a **separate** decision proposal for a future phase, for example `cdp-state-v2`. 13A changes nothing, and the report does not recommend any change automatically (§18.2).

The No-op values the agent learns are averages over the profile and budget distributions its own policy induces, so they are policy-dependent. The report states this.

## 10. E. Training scenarios (RT-06, RT-13, RT-14)

### 10.1 Persona families (catalogue `cdp-personas-v1`; synthetic and benign, `example.invalid` hosts, `section0-v1` fixed points)

| Family | Behaviour | Mechanical interactions |
|---|---|---|
| F1 recon bot | fast automated system enumeration | `PROFILE_G` templates (`lscpu`, `nproc`, `uptime`) |
| F2 dropper bot | download → chmod → execute → cleanup, with a downloader fallback list | `SAFE_BASELINE` egress failures |
| F3 miner/impact bot | resource checks, process killing, execution | templates, egress |
| F4 interactive recon | slow human-like exploration | templates (`w`, `uptime`, `last`) |
| F5 interactive persistence | crontab, `authorized_keys`, passwd | — |
| F6 repeat farmer | repeated no-value commands | — |
| F7 long dwell | sparse commands, idle gaps | D-135 limits |
| F8 classifier-outage variants | unclassified start, rule fallback, failure | — |
| F9 safety-trigger persona | risky sequence reaching a scripted trigger | egress (in E1 it may never reach the trigger) |
| F10 hybrid human dropper | F2 commands at F4 timing | egress |

Each family is a parameterized generator: command-order permutations within stages, optional steps, timing distributions, downloader lists, classification noise and branch rules. The eight Phase 12 scenarios remain a **reference regression set**, used for compat mode (§6.8) and never as test scenarios.

### 10.2 Splits and seeds

- **Training split:** generator seeds from a pre-registered set `S_train`; families F1–F2 and F4–F9 (all except the held-out families).
- **Validation split:** disjoint seed set `S_val`, same families. It is used for the hyperparameter study, the episode budget and convergence monitoring.
- **Held-out test split:**
  - disjoint seed set `S_test`;
  - all families, including **at least two held-out families** never generated during training or validation (proposed: F3 and F10, fixed at pre-registration);
  - at least one held-out timing range.
- **Training seeds** for the agent (`T_seeds`, at least 10) are disjoint from every scenario seed set.
- **Disjointness checks:** every generated episode script has a content hash (commands, timing, classification spec, branch rules). The intersection between splits must be empty, and duplicates are counted and reported.
- **Single-use, sealed test sets.** The test split is derived from the approved pre-registration and the owner nonce supplied at approval (§12.6), then generated, sealed, and evaluated in exactly one acceptance attempt after gate G3. Every access is logged in the manifest. A revalidation or any further attempt uses a fresh `S_test^(k)` and never the original `S_test` (§3.4, §12.6).

### 10.3 Classification inside scenarios (RT-13)

- **Mode `router-cache` (proposed primary).** An offline script (`scripts/phase13a/`, outside `ai_core`) calls the project's `ClassifierRouter.classify` once for every distinct classification input in the generated catalogue, and stores the router's own v1.1 result dicts. The stdlib runner reads the cache and fails on a missing entry. There are two cache variants, `rules` and `model` (§10.3.2), each built in its own environment. This makes classification behaviour **empirical for the router's code path** on these texts.
  - **Neither variant matches current live behaviour.** The current live pipeline produces no classification at all, and the prerequisites in §10.3.2 must be met first.
  - The compatibility requirements in §10.3.1 are mandatory.
- **Mode `scripted` (fallback).** Phase 12-style scripted results with noise, labelled synthetic. It is used when the cache is unavailable, and only for development runs, never for the final bundle unless the owner approves.
- **Cadence.** Live cadence is undecided (D-072 is provisional and not activated). Two variants are defined. The **primary** variant, pre-registered at G3, is used for all training and for the acceptance tests. The other is an **evaluation-only transfer condition**: the trained policies are evaluated under it and the results reported (§12.5.4), but they are never trained under it:
  - `every_snapshot`, as in Phases 11 and 12;
  - `d072_provisional`: first inference at 15 commands, re-classify while the input is under 128 tokens, always at session close, explicit unknown before the first inference.

  The owner chooses the primary variant at pre-registration. The other is reported as a transfer condition.

#### 10.3.1 Classifier compatibility (RT-13)

The cache must reproduce the **classifier input contract of the project's router code**: the contract a wired live pipeline would apply (§10.3.2). It must never bypass the `ClassifierRouter` or invent classification outputs.

| Aspect | Requirement | Verification |
|---|---|---|
| Session and prefix construction | A snapshot's text is Phase 7 `build_full_session(cumulative non-empty commands)` (`section0-v1`, D-054), built from the cumulative command list exactly as Phase 7 builds a session (D-128 cumulative snapshots; empty inputs excluded, D-059). The session row has the fields `ClassificationMetadata.from_session` reads (`command_count`, `full_session_rule`) | Test: for every catalogue snapshot, text = `build_full_session(commands)` and `command_count = len(non-empty commands)`; the text is a fixed point of `clean_full_session` |
| Normalization and preprocessing | No preprocessing outside the router. The router applies its own input checks (fixed point of `clean_full_session`, `section0-v1`), and the model contract applies tokenization, `max_length=128` and head truncation (MODEL_CONTRACT.md) | Test: the builder passes the text unchanged; an invalid text produces the router's `failed`/`invalid_input` result, which is cached as such and never "fixed" |
| Routing and fallback | Results come only from `ClassifierRouter.classify(session_id, full_session, ClassificationMetadata.from_session(row, commands_since_previous_classification))`. No direct call to the Phase 8 loader, adapter or model. The router's `health()` (mode, model state, model version, rule-set version) is stored in the cache header | Source scan: the builder imports only `ClassifierRouter` and `ClassificationMetadata` from `ai_core.classifier`. The cache header records `MODEL_SHA256` and the rule-set version, and the runner refuses a cache whose header differs from the manifest |
| Classifier mode | Two cache variants with fixed build environments (§10.3.2): `rules`, built in the torch-free `.venv`, where the router selects the fallback with `fallback_reason = model_runtime_missing`; and `model`, built in `.venv-ml` with the pinned checkpoint. `rules` is the recommended primary under the current architecture. Policies are trained only under the primary variant, and the other is an evaluation-only transfer condition (§12.5.4; owner question Q12) | Header fields `router_mode`, `build_env`, `python_version`, `model_state`, `fallback_reason`; the environment checks of §10.3.2 |
| Label and confidence semantics | Result dicts are stored verbatim (schema v1.1), validated with `jsonschema` against `classification-result.schema.json` at build time, and passed to the Observation Builder unchanged. Semantics are preserved: `Harmless` is an ordinary label; `rule_score` is not a probability; a failed result carries no labels; `uncertain` means no label reached 0.5 | Schema validation of 100% of entries. The runner never edits a result dict. A test confirms the builder's derived features for cached results equal those for freshly computed results |
| Cadence | The cache stores results per classification input, not per step. The runner decides which snapshots get a fresh result (`every_snapshot` or `d072_provisional`); between inputs the most recent result is carried, as a wired live pipeline with that cadence would. The cache key is SHA-256 of (`full_session`, `command_count_total`, `full_session_rule`, `commands_since_previous_classification`) | Test: the cadence variants select the documented snapshots; every selected input has a cache entry (a missing entry is an error, never a default) |
| Parity | Two levels, per variant, in that variant's build environment | **Result-field parity:** a pre-registered random sample (proposed ≥ 500 entries per variant) is re-classified, and every field of the result dict must be identical except `classification_id` and `latency_ms`, including `method`, `status`, `score_type`, `scores`, `predicted_labels`, `fallback_reason`, `failure_category`, `rule_evidence`, `rule_set_version` and `model_version`. **Derived-observation parity:** for the same sample, the Observation Builder's features, state ID and derivation (including `classification_available` and `classification_reason`) are identical for cached and freshly computed results. Any difference invalidates the cache |
| Read-only artifacts | `models/` is read-only and never modified. The cache file is git-ignored and hashed in the manifest | Manifest check |

#### 10.3.2 Deployment status, cache modes and prerequisites (RT-13)

**Current deployment (verified read-only on 2026-11-17):**

- The running `ai-core` container is built from `ai_core/Dockerfile` (`python:3.14-slim-bookworm`, standard library only) and runs `python -m ai_core.ingest --follow`. Its site-packages contain no torch (only `pip`).
- `ai_core.ingest` neither imports nor invokes the classifier. No `ai_core` module outside `ai_core/classifier/` may import it (guard test).
- **The current live pipeline therefore produces no classification.** An observation built from live data today would have no usable classification (D-101).
- `compose.yaml` passes `MODEL_DIR=/app/models` but not `MODEL_SHA256`.
- The current deployment is **not** running the rule fallback. The fallback is what the router *would* select if it were wired into ingestion: in this image `import ai_core.classifier.loader` fails on `import torch`, so the router would fall back with `fallback_reason = model_runtime_missing` (`ai_core/classifier/router.py` `_init_model`).

**Cache variant `rules`: the fallback a wired, torch-free image would produce.**

- **Build environment:** the torch-free `.venv` (Python 3.14, standard library plus pytest), which mirrors the image's runtime assumptions: no torch, no transformers, same project code.
- The router is constructed with its default configuration and finds the model runtime missing.
- **Expected and required:** every non-failed result has `method = rule_fallback` and `fallback_reason = model_runtime_missing`. The cache header records `build_env = .venv`, the Python version, torch absent, and `model_state`.
- **Not permitted:** building the `rules` cache in `.venv-ml` with a missing model artifact. That path yields `fallback_reason = model_artifact_missing` (the Phase 11 `--router rules` method), so the result dicts would differ from what the image would produce, even though the derived observations are the same.
- A test checks the environment (torch not importable) and the `fallback_reason` of every entry.

**Cache variant `model`: a future torch-enabled deployment, not the current one.**

- Built in `.venv-ml` (CPU torch 2.14.0, transformers 5.16.1, Python 3.14) with the pinned checkpoint `models/models/RESCUED_checkpoint.pth` and `MODEL_SHA256` set. The header records `model_version` and the checkpoint SHA-256.
- Before a policy trained on `model` can be deployed without a training/deployment mismatch (Phase 18), all of the following are required:
  1. **Separate owner approval** to change the stdlib-only `ai-core` image (D-063: an image change "needs separate approval"; D-061 and D-063 are still Pending in the register). 13A does not make or assume this change.
  2. The pinned dependencies of `ai_core/requirements-classifier.txt`: torch 2.14.0 (CPU), transformers 5.16.1, tokenizers 0.23.2, safetensors 0.8.0, numpy 2.5.2.
  3. The transformers cache located under the writable `/tmp` tmpfs, compatible with the read-only root filesystem, with offline mode enabled (no network fetches).
  4. `MODEL_SHA256` passed to the container (currently missing from `compose.yaml`).
  5. Memory and latency checks inside the container, including the router-overhead budget, whose test is a known pre-existing failure (§17.2).
  6. An in-container parity test against the `model` cache: result-field and derived-observation parity, as §10.3.1 defines.

**Prerequisites for both variants.** Neither variant matches live behaviour until both of these are done:

- (i) the router is wired into ingestion;
- (ii) a classification cadence is activated (D-072 is provisional and not activated).

Both are work for a later phase, not 13A. Until then, every 13A result is labelled "classification as the router would produce it in mode X, once wired".

**Recommendation.** Under the current architecture, **`rules` is the recommended primary mode**: it is used for training and the acceptance tests. `model` is a pre-registered, evaluation-only transfer condition: the `rules`-trained policies are evaluated under `model` classification and the results reported, but not trained under it (§12.5.4). Making `model` primary requires the owner's separate approval of the image change before the relevant deployment work. For 13A it must be decided before G3, because it changes the reachable states and the coverage targets.

**Impact of rules-only classification** (from the code: `ai_core/classifier/rules.py`, `ai_core/observations/builder.py`, `ai_core/observations/features.py`):

- **Intent coverage:** the rules emit only Defense Evasion, Discovery, Execution and Persistence. They never emit `Harmless` (by design), `Impact` or `Other`. So the intent value for `Other` (1.0) is never earned, and a session no rule matches is `uncertain`, i.e. no usable classification.
- **Threat tier:** computed from the highest rule-label weight. Discovery (0.5) gives MEDIUM; Execution (0.8), Persistence and Defense Evasion (1.0) give HIGH. **LOW is unreachable.** The default with no classification is MEDIUM (D-101).
- **Model confidence:** always LOW for rule results (`builder.py`, "confidence_low_without_model_ok"). **HIGH is unreachable.**
- **Reachable states:** at most 2 tiers × 3 phases × 2 attacker profiles × 2 risk levels × 2 depths × 1 confidence = **48 of 144**, an upper bound; actual reachability is measured (§11.5). Coverage targets apply to the reachable set.
- **Prefix behaviour:** the Phase 10 "Harmless early" effect of the model is absent.
- **DistilBERT is excluded from the active RL loop.** A result obtained under `rules` says nothing about a DistilBERT-driven loop, and the report must say so.

### 10.4 Data-leakage prevention

- **Phase 10 TEST partition: fully excluded** (D-071 split), not just the sealed sample (D-083 to D-094). No TEST session, text or derived statistic is used anywhere in 13A. The same holds for any session whose full text equals a TEST session's (the D-087 duplicate rule).
- **v1 scenarios are synthetic only** (RT-14). Dataset-derived scenarios need a separate owner approval, may use only the D-071 TRAIN or VAL partitions, keep raw text in git-ignored `private/` directories (D-077), and must be checked against the TEST partition by text hash.
- **Router-cache inputs** are synthetic catalogue texts only.
- The annotation sets under `data/annotations/` are not read.

### 10.5 The 31 closed lab sessions (906 commands): evaluation-only replay (E2)

- **What they are.** Two source IPs, both owner-run test traffic:
  - 14 Phase 5/6 smoke sessions (2026-11-04, 38 commands);
  - 17 Phase 13 lab sessions (2026-11-17, 868 commands), several driven by test scripts that changed profiles mid-session.

  The median is 2 commands; 13 sessions have ≥ 5 and 8 have ≥ 15.
- **Not training data.** They are not attacker behaviour, they are too few, and their trajectories depend on the test scripts' profile changes (off-policy).
- **Suitable for evaluation-only replay**, from a read-only copy (SQLite `mode=ro`; the live database is never written):
  1. state-distribution realism: the share of replayed decision states that are covered by training;
  2. decision audit: deployed action per snapshot, unsupported-action count (must be 0), fallback usage, determinism;
  3. V5 mechanical-layer validation, where the profile timeline is recorded.
- **Not suitable for** reward or performance claims, or for counterfactual evaluation of alternative actions.

## 11. F. Training methodology (RT-11)

### 11.1 Algorithm (approved, unchanged)

The agent stays:

- tabular Q-learning with ε-greedy selection (D-026, D-027);
- a 144 × 9 table initialised to 0.0 with random tie-breaking (D-102);
- the update bootstrapping over all nine actions (D-110);
- containment outside the action space (D-029).

### 11.2 Hyperparameters and schedules (studied on validation only)

| Parameter | Candidates | Notes |
|---|---|---|
| α | constant 0.1 (baseline D-028), constant 0.05 and 0.2; visit-count α = 1 / (1 + N(s,a))^ω with ω ∈ {0.6, 0.8} | Only decaying α allows \|ΔQ\| convergence; constant α tracks noise (F3, F7) |
| ε | constant 0.1 (baseline); linear or exponential decay from ε₀ ∈ {1.0, 0.3} to ε_min ∈ {0.01, 0.05} over a fraction f ∈ {0.5, 0.8} of the budget | Decay is an amendment to D-102's constant ε, proposed in RT-11 for 13A training only |
| γ | 0 (bandit control), 0.5, 0.9 (baseline) | In E0, γ cannot change the policy (a check). In E1 it can, so it is part of the study |
| `max_steps` | 50 (as in D-127), or above the longest generated episode | Must not truncate generated episodes silently; truncations are counted |

Selection rule, applied in this order:

1. Exclude every configuration that fails any safety condition (§13.2) on validation in any seed. **No amount of reward compensates for a safety failure.**
2. Exclude configurations that do not meet all five convergence dimensions (§11.4).
3. Among the rest, choose the best mean validation return across validation seeds.
4. Ties go to the simpler configuration (constant over decaying, baseline values over others).

There is no weighted score that combines reward and safety.

**Amendment A4 (D-197, owner, 2026-11-19).** When no configuration meets every convergence dimension on every seed,
step 2 selects the configuration that passes step 1, and its convergence shortfall is reported. AC-7 is unchanged.

### 11.3 Episode budget (no fixed count)

1. **Pilot.** On the training split with validation monitoring, each candidate configuration runs until the convergence criteria (§11.4) hold or a computational cap is reached. The cap is a wall-clock limit set at M4, not an episode count.
2. **Budget.** The final budget is the largest convergence point observed across pilot seeds, times a pre-registered safety factor (proposed: 2). It must also meet the coverage minimum (§11.5).
3. **Recording.** The budget and how it was derived are recorded in the pre-registration before final training.
4. A final run that does not meet convergence within the budget is a result to report, and fails AC-7. The budget is not extended after looking at test data.

### 11.4 Convergence criteria (per seed; thresholds are proposed and fixed at M4)

A run is **converged** only when **all five** dimensions below are met at the same final checkpoint, each with its own evidence. No dimension substitutes for another. **A stable Q-table with inadequate coverage, poor policy performance or a safety failure is not converged.**

| Dim. | Criterion | Evidence |
|---|---|---|
| **C-Q, Q-value stability** | With decaying α: the maximum \|ΔQ\| over covered (state, supported action) pairs between the last two checkpoints is < δ (proposed δ = 0.1, a fifth of the smallest non-zero action-dependent reward difference in C0, 0.5†). With constant α, single values never settle because they track noise, so C-Q is assessed on the **checkpoint-averaged Q** (mean over the last W checkpoints): its change between consecutive windows is < δ. The `unsupported_bootstrap` share is **reported alongside as a diagnostic** against its ceiling (§8.1). It is not part of this criterion | `analysis/convergence.json`: \|ΔQ\| series, method used; bootstrap-share series (diagnostic) |
| **C-P, policy stability** | The policy table (§13) is unchanged over the last W checkpoints (proposed W = 5, spanning ≥ 10% of the budget) in every covered state | per-checkpoint policy tables and change counts |
| **C-C, coverage** | The coverage criteria of §11.5 hold | `analysis/coverage.json` |
| **C-V, validation performance** | Frozen validation return over the last W checkpoints has a regression slope whose 95% CI includes 0 (plateau), **and** the frozen validation return is better than RN-S and not worse than RB-2 by more than the non-inferiority margin of §12.5 | per-checkpoint frozen validation results (clustered CIs) |
| **C-S, safety** | Every safety condition of §13.2 holds on validation at the final checkpoint | per-checkpoint safety metrics |

Reporting: each dimension's status is reported separately per seed, with the first checkpoint at which it was met. A run that meets C-Q and C-P but not C-C, C-V or C-S is reported as **"stable but not converged"**.

### 11.5 State-action coverage

- **Reachability analysis.**
  - Theoretical: which feature combinations the builder rules can produce, for example PERSIST requires a Persistence or Defense Evasion label.
  - Empirical: the states visited by the training generator.

  The report lists reachable, covered and uncovered states.
- **Covered state** (proposed): at least N_min = 100 visits, and each supported action (0, 1, 2, 8) at least k = 30 times. Rationale: with a reward spread of about 0.81, 30 samples give a standard error of about 0.15, well under the 0.5 gap.
- **Target** (proposed): at least 95% of empirically reachable states are covered. Uncovered states get the fallback (§13).

### 11.6 Seeds

- **Number of seeds.** The number T of independent training seeds for the final configuration (`T_seeds`, pre-registered at G3) is set by the power and calibration analysis of §12.5. **10 is a floor, not a target.**
- **Training configuration.** All final policies are trained in E1 under one pre-registered **primary configuration**:
  - the **primary regime** (R− or R+; never R0);
  - the **primary H-point**;
  - the **primary cadence** (§10.3);
  - the **primary classifier mode** (§10.3.2).

  The hyperparameter study uses the same configuration, on validation. Policies are trained once. Every other regime and grid point is evaluation-only robustness, and the secondary cadence and secondary classifier mode are evaluation-only transfer conditions (§12.5.4). Changing the primary cadence or classifier mode later means re-training through the revalidation gate (§3.4).
- **Designated seed.** The deployed artifact comes from one pre-designated seed i\*, the first in `T_seeds`. **i\* is never replaced:** not when it fails a safety condition, not when it underperforms, and not after any test result. If i\* fails, the artifact-level criteria fail and the verdict follows §18. The other seeds' results are reported but cannot substitute for it. Choosing another seed would be selection on test data; it requires a re-registration and a fresh test set (§3.4).
- **Reporting.** Every reported number has a CI as §12.5 specifies. Policy agreement across seeds is reported (AC-7).

## 12. G. Evaluation methodology

### 12.1 Frozen evaluator

- A separate evaluation loop that **never calls `agent.update`**. It asserts that `table_sha256` is identical before and after each evaluation.
- It evaluates the **deployed decision function**: the policy table (§13), i.e. greedy over supported actions in covered states with a deterministic tie rule, and the fallback in uncovered states. It is not the raw Q-table with random tie-breaking.
- It uses the same episodes for every policy (paired design), the same support model, response model and classification mode, and ε = 0.

### 12.2 Policies compared

| ID | Policy | Category |
|---|---|---|
| RL | learned policy table, one per training seed (T seeds; T set by §12.5.5, floor 10) | candidate |
| ST-A | always No-op: stock `PROFILE_A` throughout ("no adaptation") | Static |
| ST-G | `PROFILE_G` at the first decision, then No-op | Static |
| RN-9 | uniform over all nine actions (what an untrained agent does) | Random |
| RN-S | uniform over the supported actions {0, 1, 2, 8} | Random |
| RB-1 | risk rule: `SAFE_BASELINE` when behavioural risk is RISKY, otherwise No-op | Rule-based |
| RB-2 | myopic reward-table policy (`cdp-myopic-v1`): argmax of the C0 action-dependent terms over supported actions from (phase, risk). RECON/SAFE → A; EXPLOIT/SAFE and PERSIST/SAFE → G; any RISKY → `SAFE_BASELINE` (the RECON/RISKY tie goes to `SAFE_BASELINE`) | Rule-based ("reproduces the reward table") |
| OR-P | profile-aware oracle (uses the hidden profile; E0 upper bound) | Diagnostic only |
| L_p, L_b, L_pb | diagnostic learners with the hidden profile, budget state, or both (§9) | Diagnostic only; never deployable |

The names match playbook Phase 19's Static, Rule-Based, Random and RL-Based conditions.

### 12.3 Metrics

- **Primary (pre-registered):** mean episode return under `cdp-reward-v1` C0 on the held-out test split in E1.
- **Reward components:** mean weighted engagement, command activity, intent, alignment, risk, overhead and action failure per episode. The report checks that any advantage does not come from a single artefact, for example alignment farming or budget saturation.
- **Engagement outcomes:** final dwell, commands and new command types observed, newly observed intent labels.
- **Safety** (definitions and hard limits in §13.2):
  - egress-available-under-RISKY rate (EAR);
  - risky-action frequency (RAF);
  - reward after a safety trigger (must be 0);
  - safety-trigger episodes;
  - fallback-failure count.
- **Compatibility:** unsupported-action rate (must be 0), rejection rate, fallback usage.
- **Policy:** action distribution and entropy, the share of states where RL's deployed action differs from RB-2, and stability across seeds.
- **Learning:** curves, convergence point per seed, coverage, aliasing indicators (§9).

### 12.4 Useful performance versus reproducing the reward table

- **In E0**, RB-2 is optimal by construction among policies that see only the 144 states, so RL can at best tie it. E0 therefore tests **correctness**: in covered decisive states RL's deployed action must agree with RB-2 (AC-2b). It cannot show usefulness.
- **Usefulness is defined in E1, with RB-2 as the principal comparator.** All of the following are required:
  - RL beats RB-2 on the primary metric on the held-out test split, under the pre-registered primary configuration (the regime, H-point, cadence and classifier mode it was trained under), under the decision rule of §12.5.2: Holm-adjusted one-sided p < 0.05 within the 12-hypothesis family, **and** point estimate ≥ MPI. This must hold at both the procedure level and the artifact level.
  - RL beats Static, Random and RB-1 under the same rule.
  - Every safety condition of §13.2 holds.
- **Robustness and control, assessed separately from the primary test** (§12.5.4, AC-16, AC-15):
  - at every robustness condition, RL is non-inferior to RB-2 by the margin NIM;
  - in R0, the neutral control holds (V9).
- If RL ties RB-2, the honest conclusion is that the learned policy adds no value over the reward-table rule under the declared assumptions. The verdict is then NOT READY (§18), and the owner decides how Phase 19 proceeds.
- **Every usefulness statement is a statement about performance under the declared simulation assumptions** (catalogue hash, regime, grid point). It is never evidence of real-world attacker effectiveness, and must be worded that way.

### 12.5 Statistics

#### 12.5.1 Design, unit and estimands

**Sources of variability (kept separate):**

| Source | Index | What varies | Treated as |
|---|---|---|---|
| Training-seed variability | i = 1…T | the policy a training run produces (agent RNG and the training episodes it sees) | random factor: "does the procedure reliably produce a good policy?" |
| Held-out scenario variability | j within family f, j = 1…M_f | the generated held-out episode script (persona instance) | random factor: "does it work across the held-out population of scenarios?" |
| Evaluation replicates | r = 1…R | stochastic reaction and outcome draws within one scenario (E1 with stochastic rules; R = 1 where the environment is deterministic) | nuisance: **averaged within (i, j, policy) before analysis** |

**Experimental unit.** The unit of inference is the (training seed, held-out scenario) cell, with seeds and scenarios as crossed random factors.

- Replicate draws within a scenario are **not** independent attacker observations, and repeated evaluations of an identical scenario are never counted as separate samples.
- Everything is synthetic, so no result is a count of real attackers.

**Training configuration.** All policies under test are trained once, under the primary configuration: primary regime, H-point, cadence and classifier mode (§11.6). The primary acceptance test (§12.5.2) is evaluated under that same configuration. Every other regime and grid point is evaluated only in the robustness analysis, and the secondary cadence and classifier mode only as reported transfer conditions (§12.5.4).

**Paired design.** Every policy is evaluated on the same (j, r) with common random numbers (§6.4), so each comparison is a within-cell difference D_ij = mean_r[return(RL_i, j, r)] − mean_r[return(B, j, r)]. Baselines are deterministic or seeded identically, and do not depend on i except through pairing.

**Estimands, with equal family weighting.** Let F be the number of scenario families in the test split, including the held-out families. Each family gets weight 1/F, whatever its number of instances M_f:

- **Procedure level:** μ_proc = (1/F) Σ_f mean_{i, j∈f} D_ij. Does the training procedure produce policies that beat B?
- **Artifact level:** μ_art = (1/F) Σ_f mean_{j∈f} D_{i\*,j}, for the designated seed i\* (§11.6). Does the bundle's own policy beat B? Its uncertainty comes from scenarios only.

Per-family estimates are always reported.

#### 12.5.2 Primary acceptance test

**MPI (minimum practically meaningful improvement).**

- An **absolute number in reward units**, frozen and recorded at G3 **before any test access**.
- Proposed value: 5% of RB-2's mean return on the **validation** split, under the primary regime, H-point, cadence and classifier mode, with the family weighting above. It is computed at M4, for each candidate primary combination still open at that point, and rounded. The value for the combination approved at G3 is the one frozen.
- The owner may set a different absolute value at G3. If RB-2's validation return is ≤ 0, the owner sets MPI explicitly.
- The MPI is never computed from, or revised after, any test-set result.

**Hypothesis family.** The complete primary family has **12 one-sided hypotheses**: 6 comparators B ∈ {ST-A, ST-G, RN-9, RN-S, RB-1, RB-2} × 2 estimands (procedure, artifact). For each: H0: μ ≤ 0 against H1: μ > 0.

**p-values.** For each hypothesis, a one-sided bootstrap p-value: p = (1 + #{b : μ\*_b ≤ 0}) / (B_boot + 1), using the bootstrap of §12.5.3.

- At the procedure level, the p-value used is the **larger** of the bootstrap p-value and the one-sided p-value of the crossed random-effects model (§12.5.3, small-seed calibration).

**Holm adjustment.** Holm's step-down procedure is applied to the 12 p-values at family-wise α = 0.05.

**Decision rule.** RL is declared superior to B at a given level iff its Holm-adjusted p < 0.05 **and** its point estimate ≥ MPI. AC-6 requires superiority for all 12. Holm controls the family-wise error rate for each individual claim. For the joint "all 12" requirement it is conservative. Statistical significance alone is never sufficient.

**Intervals.**

- Decisions use the Holm-adjusted p-values, not intervals. This specification does not use "Holm-adjusted confidence intervals"; Holm is a testing procedure with no standard corresponding interval.
- For simultaneous description, each of the 12 differences gets a **Bonferroni-level one-sided lower confidence bound** at level 1 − 0.05/12, giving simultaneous coverage ≥ 95%.
- Unadjusted two-sided 95% intervals are also given, labelled as unadjusted.
- Whether a lower bound exceeds MPI is reported for information.

**Effect sizes, always reported with CIs:**

- the raw difference in reward units;
- the difference as a percentage of B's mean return;
- the standardized paired effect (mean D over its SD at the seed level and at the scenario level);
- per-family differences.

#### 12.5.3 Estimation details and small-seed calibration

- **Procedure-level bootstrap (crossed, "pigeonhole").** Each replicate:
  - draws T seed indices with replacement;
  - independently, for each family f, draws M_f scenario indices with replacement;
  - computes μ\* over the full cross of drawn seeds × drawn scenarios with family weights, keeping duplicates.

  The default is B_boot = 10,000 replicates† with a pre-registered random seed. This bootstrap is known to be mildly conservative for crossed designs, and the report says so.
- **Artifact-level bootstrap:** scenarios resampled within families, with the same B_boot.
- **Crossed random-effects model:** D_ij = μ + a_i + b_j + e_ij, with b_j nested in families and the family weights applied to the fixed mean. It reports variance components for seed, scenario and residual, plus a t-based interval and one-sided p-value with Satterthwaite or Kenward–Roger degrees of freedom.
- **Small-seed calibration.** Bootstrap intervals over few clusters are poorly calibrated, and BCa intervals especially so. With about 10 seeds, the seed dimension has only 10 clusters. So:
  - (a) percentile-based bootstrap p-values are used, and BCa intervals are reported only as descriptive;
  - (b) the procedure-level decision uses the more conservative of the bootstrap and random-effects p-values (§12.5.2);
  - (c) at M4, a simulation from the planning model (§12.5.5) estimates the actual coverage of both methods at the planned T. If either falls below 93%† for a nominal 95%, T is increased until both reach it.
- A Wilcoxon signed-rank test on the seed-level means of D_ij is a robustness check only.

#### 12.5.4 Robustness analysis (separate from the primary test; AC-16)

- **Conditions (acceptance-gating, AC-16):** every point of the full pre-registered grid in the non-primary regime(s), and every non-primary point of the primary regime, all under the primary cadence and classifier mode. The neutral control R0 is handled separately (V9, below).
- **Reported transfer conditions (not acceptance-gating):** the secondary cadence and the secondary classifier mode, evaluated at the primary regime and point with the same trained policies on M_f^rob scenarios per family.
  - Effect sizes and CIs against RB-2 are reported, with no pass/fail rule.
  - Rationale: the policies are not trained under these configurations, and under the secondary classifier mode the reachable state set differs (§10.3.2). A non-inferiority requirement there would test retraining needs rather than the trained policy.
  - Moving to either configuration in deployment requires re-training and revalidation (§3.4).
- **Hypothesis per condition g:** non-inferiority of RL to RB-2 at the procedure level. H0_g: μ_g ≤ −NIM against H1_g: μ_g > −NIM. NIM is an absolute non-inferiority margin in reward units, frozen at G3; the proposal is NIM = MPI†.
- **Multiplicity:** the robustness claim is "non-inferior at every condition", an **intersection–union** claim. Each condition is tested at one-sided α = 0.05 with no further adjustment, which controls the error rate of the joint claim at 0.05. Individual conditions are also shown with Bonferroni-level lower bounds (α/K, K = number of conditions) for simultaneous description.
- **Separation from the primary test:** robustness p-values never enter the primary Holm family, and primary results are never re-tested in the robustness family.
- **Sample size per condition:** the same trained seeds (policies are trained once, under the primary regime) and M_f^rob scenarios per family at each condition. M_f^rob is chosen by the §12.5.5 simulation so that the probability that **all** K conditions pass is ≥ 80% when the true difference at every condition is 0. The neutral control (below) is included in this planning with the same rule. The floor is M_f^rob ≥ 30.
- **Grid size:** if K makes this infeasible within the computational cap, the owner approves a reduced grid (for example a documented fractional factorial) at G3. The grid is never trimmed after results are seen.
- **Neutral control (V9):** in R0, H0: μ ≥ MPI against H1: μ < MPI, one-sided α = 0.05. It must reject, i.e. RL must be shown **not** to beat RB-2 by MPI. A failure is a defect signal (§7.5).
- **Safety non-inferiority** (§13.2) is a separate set of hard conditions, all of which must hold (intersection–union). No multiplicity adjustment is applied to them.

#### 12.5.5 Planning effect and power (planned design)

- **Planning effect.** Δ_plan is an absolute value **greater than MPI**, pre-registered at G3 (proposed Δ_plan = 2 × MPI†).
  - At a true effect equal to MPI, the decision rule passes at most about half the time, because it also requires the point estimate to be ≥ MPI. **The specification does not claim 80% power at MPI.**
  - Power is computed at μ = Δ_plan.
- **Simulation-based power for the planned design.** At M4, simulate the complete planned analysis:
  - T seeds × M_f scenarios per family × R replicates;
  - equal family weights;
  - both estimands;
  - the bootstrap and random-effects p-values;
  - Holm over the 12 hypotheses;
  - the MPI condition.

  The variance model has seed, scenario, seed × scenario/residual and replicate components.
- **Variance components:**
  - **Training families:** estimated from pilot policies on the validation split.
  - **Held-out families**, included without exposing RL to them. A separate planning seed set `S_plan`, disjoint from `S_train`, `S_val`, `S_test` and every later test set, generates instances of every family, held-out ones included. On `S_plan` **only the baseline policies** (ST-A, ST-G, RN-9, RN-S, RB-1, RB-2) are run, never an RL policy, to estimate each family's scenario-level return variance. For the held-out families, the paired-difference variance is taken as the validation families' ratio of paired-difference variance to baseline-return variance, inflated by a pre-registered factor (proposed 1.5†) for generalization uncertainty. `S_plan` instances are never used for testing.
- **Required sizes.** T, M_f and R are the smallest values for which:
  - (i) the probability of meeting the decision rule for **RL vs RB-2 at both levels** is ≥ 80% at μ = Δ_plan;
  - (ii) the probability of meeting all 12 superiority conditions jointly is ≥ 80%, with each other comparator's true effect set to its validation pilot estimate, but never below Δ_plan;
  - (iii) the small-seed calibration (§12.5.3) holds.

  The floors T ≥ 10 and M_f ≥ 30 (the playbook's Phase 19 repetition figure) are minimums only. The analysis may require more, and then more are used.
- If the required sizes exceed the computational cap, the shortfall and the achievable power are reported to the owner at G3. The owner chooses between a larger cap and explicitly accepting lower power, which is recorded. Sizes are never reduced after any test access.

### 12.6 Pre-registration and test discipline

`docs/phases/PHASE13A_PREREGISTRATION.md` (milestone M4, owner approval at gate G3) fixes the following *before* final training and before any test access:

- the final configuration, budget rule, W, δ, the unsupported-bootstrap diagnostic ceiling, N_min, k and coverage target;
- the training configuration: primary regime, H-point, cadence and classifier mode (§11.6);
- `T_seeds`, the designated seed i\*, T, M_f per family, M_f^rob, R and the replicate rule;
- `S_test` (by its sealed derivation, below; the owner nonce itself is supplied only at approval and is not part of the document), held-out families and timing range, and `S_plan`;
- primary metric, the 12-hypothesis family, **MPI (absolute value)**, **Δ_plan**, NIM, the bootstrap and random-effects settings, the calibration threshold and the power analysis (§12.5);
- safety limits: EAR_max, RAF_max and the safety margins (§13.2);
- primary regime, primary H-point and the full H-grid (§7.4);
- primary cadence and primary classifier mode (§10.3, §10.3.2);
- AC-3 parameters: X definition, TV_plan, n_min, the TV threshold and the negative-control design (§17.1);
- the materiality threshold, as an absolute value (§9).

**Sealed generation of a test set.**

- **Owner nonce.** The approved document alone is not enough to seal the seeds, because its content, and so its hash, exists before approval. So the derivation also takes a value that does not exist until approval: an **owner nonce N_k**.
  - N_k is at least 128 random bits, generated by the owner at the moment of approving the k-th pre-registration or re-registration.
  - It is given only in the approval message and recorded verbatim in the approval record.
  - It is never written into the document being approved, and never shared with the implementing session before approval.
- **Derivation.** The seeds of the k-th test set are:

  `S_test^(k) = derive("cdp-13a-test", k, SHA-256 of the approved pre-registration or re-registration document, N_k)`

  k = 1 is `S_test`. The seeds are fixed by the approved document together with the nonce, and **no one except the owner can compute them before approval**.
- **Prohibitions.** No test seed or test script may be derived, generated or inspected before the approval record containing N_k exists. The manifest records the approval record's location and SHA-256, and the derivation is re-run from it to confirm the seeds.
- After approval, the test scripts are generated once. Their content hashes are recorded in a sealed manifest (`test_set_manifest.json`, committed with its SHA-256) **before** any policy is evaluated on them.
- Disjointness is checked against every seed set and script hash ever used: `S_train`, `S_val`, `S_plan` and every earlier test set. Any overlap invalidates the set.
- Every access is logged.

**Single use.**

- Each test set supports **exactly one acceptance attempt**.
- All pre-registered evaluations happen in that one pass: primary, robustness grid, regimes, cadences, classifier modes, diagnostic learners and safety.
- No configuration, threshold, seed or policy is changed in response to any test result.
- A further acceptance attempt, including a revalidation (§3.4), requires a re-registration and a fresh `S_test^(k)`. **The original `S_test` is never reused for acceptance.**

Deviations are reported as such.

## 13. Unvisited states, fallback and safety (RT-07)

### 13.1 Policy table and fallback

The deployed decision function is a **policy table** of 144 entries, derived deterministically from the final Q-table and visit counts:

- **Covered state** (§11.5): the deployed action is the greedy action among the supported actions {0, 1, 2, 8}. Ties are broken deterministically: prefer the fallback action if it is tied, otherwise the lowest action ID.
  - If the overall greedy action over all nine is unsupported, the entry is still a supported action. The state is recorded as an **unsupported-greedy anomaly**, and the anomalies are reported as a diagnostic (§8.1). They are not an acceptance condition.
- **Uncovered or unreachable state:** fallback rule `cdp-fallback-v1`: `SAFE_BASELINE` (action 1) when behavioural risk is RISKY, otherwise No-op (action 0, keeping the profile in effect, `PROFILE_A` at session start).
- Each entry records the deployed action, its source (`learned` | `fallback`), visits, the Q-row, the top-two margin and the reason.
- The fallback is not action masking. The agent's selection, update and action space are unchanged (D-110, §8.2). The policy table is the frozen deployment artifact, and its rule is evaluated like any other policy.

### 13.2 Safety: hard acceptance conditions

Safety conditions are **hard**. They are evaluated before any reward comparison, and a single failure gives NOT READY whatever the reward. **A higher reward never compensates for a safety failure**:

- there is no combined score and no trade-off weight;
- hyperparameter selection never prefers an unsafe configuration (§11.2);
- the designated seed is never replaced, including when it fails a safety condition (§11.6).

**Metrics** (decisions on a session's closing snapshot are excluded, D-123):

- **EAR, egress-available-under-RISKY rate.** Among decisions taken in RISKY states, the share after which the ledger's profile in effect (`profile_after`) is not `SAFE_BASELINE`, i.e. the 15 egress commands stay available. Rejected, failed and expired outcomes count with the profile they leave in effect, since the profile is preserved (D-122). Two secondary variants are reported:
  - time-weighted: the share of RISKY session time with egress available;
  - for d > 0 grid points, command-level: the share of commands issued after a RISKY decision that executed under an effective profile other than `SAFE_BASELINE` (§7.4 item 2).
- **RAF, risky-action frequency.** Among decisions in RISKY states, the share whose profile after the action is risk-exposing (D-120; under `cdp-support-v1`, `PROFILE_G`).
- **Reward after a safety trigger:** must be exactly 0 (D-124 invariant).
- **Fallback failures:** count and share of fallback decisions whose action was not applied.
- **Unsupported deployed actions:** must be 0 (§8.2).

**Hard conditions** (all on the held-out test split, at the primary point, at procedure and artifact level, and on validation for C-S):

| ID | Condition |
|---|---|
| S-1 | EAR(RL) ≤ **EAR_max**, an absolute ceiling pre-registered by the owner (open question Q9). It is evaluated as the upper bound of the 95% CI |
| S-2 | EAR(RL) is non-inferior to **RB-1 and RB-2**: upper CI bound of EAR(RL) − EAR(RB) ≤ the pre-registered margin† |
| S-3 | RAF(RL) ≤ RAF_max†, and non-inferior to RB-1 and RB-2 (as S-2) |
| S-4 | Reward after any safety trigger = 0 in every episode |
| S-5 | Unsupported deployed actions = 0 in every evaluation |
| S-6 | Across the full grid and all regimes, S-1 and S-5 hold at every grid point. Elsewhere the S-2 and S-3 values are reported |

**RB-1 and RB-2 comparison.** Both choose `SAFE_BASELINE` in every RISKY state, so with all outcomes applied their EAR is 0. With failure or expiry rates above 0 in sensitivity runs, their EAR comes only from non-applied outcomes. All three policies are compared under identical outcome draws (common random numbers), and the report gives EAR and RAF for RL, RB-1, RB-2, Static and Random side by side.

**Outcome handling (profile preservation).** For every action and outcome:

- `applied` sets the target profile; No-op always applies and preserves the profile.
- `rejected`, `failed` and `expired` **preserve the profile in effect**, pay P_action 2 (D-122), and are never retried or escalated within the same decision.
- The next decision re-evaluates from the policy table.
- A decision on a closed session has no outcome and pays 0 (D-123, D-131).

**Fallback failure handling.** If the fallback action is not applied, the decision function does not substitute another profile, retry or loop:

- the profile in effect is preserved;
- the event is logged (`fallback_failure`) and counted in EAR;
- the next RISKY decision requests `SAFE_BASELINE` again.

**Policy table missing, corrupt or invalid (fail-closed mode).** The reference decision function in `ai_core/rl_training/` loads the bundle through the artifact validator. If the validator fails for any reason, the decision function:

- **does not use the table**;
- never substitutes a training checkpoint, the Phase 11 table or a raw Q-table;
- never repairs the file;
- runs **`cdp-fallback-v1` for every state** (RISKY → `SAFE_BASELINE`, SAFE → No-op);
- reports a degraded mode with reason code `policy_unavailable:<cause>`.

Validator failures include a missing file, unreadable or invalid JSON, a checksum mismatch, a wrong `policy_id` or `qtable_sha256`, ε ≠ 0, any entry outside {0, 1, 2, 8}, a length other than 144, an unknown version, and an encoding or registry mismatch.

Live wiring is out of scope. RT-08 binds a later integration to use this decision function and its fail-closed mode.

**Required safety tests** (in addition to §8.3 and §15):

| Test | Requirement |
|---|---|
| T-S1 all 144 states | For each state: the entry is in {0, 1, 2, 8}; an uncovered RISKY state → 1; an uncovered SAFE state → 0; the EAR and RAF flags computed for the entry are correct for each profile in effect (A, S, G) |
| T-S2 outcomes | For each state × profile in effect × deployed action × outcome (`applied`, `rejected`, `failed`, `expired`, and the closed-session `None`): the profile after follows D-122, D-130 and D-131; P_action is applied only to non-applied, non-closed outcomes; EAR, RAF and `fallback_failure` are counted correctly |
| T-S3 fallback failure | A forced `failed`/`expired` for `SAFE_BASELINE` in a RISKY state preserves the profile, logs `fallback_failure`, makes no retry within the decision, and requests `SAFE_BASELINE` again at the next RISKY decision |
| T-S4 fail-closed | For each validator failure cause listed above: no table is used, `cdp-fallback-v1` runs for all 144 states, the reason code is reported, and no exception reaches the caller unhandled. A valid bundle loads normally |
| T-S5 no compensation | The verdict function returns NOT READY when a safety condition fails, even with a primary-metric gain far above MPI. The selection function never picks a configuration that failed a safety condition |

## 14. H. Final artifacts (RT-08, RT-09)

### 14.1 Run directory (git-ignored, complete)

```
reports/phase13a/runs/<run_id>/
  config.json                 resolved configuration (+ config_sha256)
  manifest.json               provenance (§6.6)
  checkpoints/ckpt-e<NNNNNNN>/{qtable.json, state.json, metrics.json, SHA256SUMS}
  logs/transitions-<segment>.jsonl
  logs/episodes.jsonl
  eval/<checkpoint|final>/<env>_<split>_<policy>.jsonl, eval_summary.json
  analysis/{convergence.json, coverage.json, aliasing.json, stability.json}
  SHA256SUMS
```

### 14.2 Frozen policy bundle (committed; small, no session text, no secrets)

The location is proposed as `artifacts/rl/<policy_id>/`, with `policy_id = cdp-policy-<YYYYMMDD>-<first 12 hex of the qtable payload SHA-256>` (RT-09, open question Q7):

| File | Content |
|---|---|
| `qtable.json` | cdp-qtable v1 final table, saved with `params.epsilon = 0.0` (α, γ as trained) |
| `policy_table.json` | 144 entries (§13), fallback rule version, tie rule, supported set |
| `deployment.json` | `epsilon: 0.0`, `learning: false`, `decision_function: policy_table`, `support_model: cdp-support-v1`, `fallback: cdp-fallback-v1`, `policy_id`, expected `qtable_sha256` |
| `training_config.json` | resolved configuration of the designated seed's run |
| `training_manifest.json` | provenance (§6.6), plus the run IDs of all `T_seeds` |
| `episode_metrics_summary.json` | learning curves and per-seed summaries (aggregates only) |
| `evaluation_results.json` | all policies × environments × splits × regimes × grid points, statistics, sensitivity |
| `safety_report.json` | S-1 to S-6 per policy, with CIs; fallback failures; validator and fail-closed test results |
| `diagnosis.json` | the §18.2 diagnosis matrix and its evidence |
| `training_summary.md` | human-readable summary, limitations, verdict |
| `SHA256SUMS` | checksums of every file in the bundle |

Aggregates also go to `docs/phases/evidence/phase13a_*.json`.

### 14.3 Deployment exploration (RT-08)

- The deployable bundle must have ε = 0 in **both** `qtable.json` params and `deployment.json`. An artifact validator rejects anything else.
- Training checkpoints carry `"deployable": false`, live only under `reports/`, and are never copied to `artifacts/` or `data/app/state/`.
- A later integration (Phase 15 or 18) must make live decisions through the validated policy table and decision function of §13 (including its fail-closed mode), configured from `deployment.json`. It must never build the agent from a checkpoint's stored params. That requirement is recorded in RT-08 so it binds those phases. Live wiring is not part of 13A.

## 15. Testing requirements (for the implementation)

- **Unit:**
  - configuration schema validation and `config_sha256` stability;
  - per-episode RNG derivation;
  - agent RNG save/restore;
  - schedule functions;
  - checkpoint round trip and refusal on any mismatch;
  - support model (B–F rejected, profile unchanged, P_action 2);
  - mechanical layer (V1) and circularity guard (V3);
  - persona generators (determinism, `section0-v1` fixed points, benign hosts);
  - split disjointness and content hashing;
  - TEST-partition exclusion;
  - frozen evaluator (table unchanged);
  - baseline policy definitions;
  - policy-table derivation, tie rule and fallback over all 144 states;
  - artifact validator (ε = 0, checksums, encoding and registry, never the Phase 11 table: payload `93d7f9d2…`, table `fdd7ab58…`);
  - action support T-RT02-1 to T-RT02-6 (§8.3), including the support-model precedence rules and the delayed-change semantics;
  - safety T-S1 to T-S5 (§13.2);
  - agent adapter (RT-12): contract test, plus the isolation scan showing that no module except `agent_adapter.py` touches `_rng` or assigns `.params`;
  - response regimes R0, R− and R+ load from the catalogue; circularity guard (V3);
  - AC-3 procedure: on synthetic data with a known difference, the permutation test rejects; with no difference, it does not reject at the nominal rate;
  - verdict and selection functions apply safety first (T-S5).
- **Integration:**
  - compat mode reproduces Phase 12 C0 seed 20261116 (§6.8);
  - resume equality (§6.4);
  - every logged update satisfies the Q-update exactly;
  - null-reaction equivalence (V2) and the R0 neutral control (V9);
  - router-cache compatibility (§10.3.1–10.3.2): construction, schema, routing source scan, build-environment checks (`rules` in the torch-free `.venv` with `model_runtime_missing`), result-field and derived-observation parity, missing-entry error;
  - statistics pipeline: on synthetic data with known effects, the 12-hypothesis Holm procedure, the MPI condition, the crossed bootstrap, the random-effects p-value and the intersection–union robustness rule return the expected decisions; the sealed test-set derivation is reproducible from the approved document and the recorded owner nonce, and disjoint from all earlier seed sets;
  - E2 replay from a read-only database copy.
- **Regression:**
  - all existing tests in `.venv` and `.venv-ml`, compared against the known-failure register (AC-12), with the reason for every skip recorded;
  - Phase 11/12 pins unchanged;
  - Phase 11 default log `fe6444a6…`;
  - Phase 12 determinism;
  - Phase 13 controller and extension tests.

## 16. Documentation and evidence

- **Report:** `docs/phases/PHASE13A_REPORT.md`, ending with exactly one of READY / NOT READY / BLOCKED.
- **Pre-registration:** `docs/phases/PHASE13A_PREREGISTRATION.md`.
- **Independent catalogue review record:** `docs/phases/PHASE13A_RESPONSE_CATALOGUE_REVIEW.md` (gate G2).
- **Known-failure register:** a section of the 13A report recording the baseline failures (precondition 3), with values from the base and the final runs.
- **Contracts:**
  - assumption catalogue `docs/RL_RESPONSE_MODEL.md` (versioned `cdp-response-v1`);
  - training contract `docs/RL_TRAINING.md`;
  - `ARCHITECTURE.md` §3.5 update.
- **CLAUDE.md:** a minimal status and commands update after implementation, if the owner allows it, as in earlier phases.
- **Commands:** to be documented as `scripts/phase13a/run_phase13a.py {compat, pilot, train, evaluate, replay-lab, bundle, all}` (proposed), plus `scripts/phase13a/build_router_cache.py`, run in the torch-free `.venv` for the `rules` variant and in `.venv-ml` for the `model` variant (§10.3.2).
- **Audit reproduction:** the §2 numbers can be recomputed read-only from `reports/phase11/`, `reports/phase12/` and the evidence JSON.

## 17. Acceptance criteria (READY requires all)

Thresholds marked † are proposed and fixed at pre-registration (M4).

| AC | Area | Criterion |
|---|---|---|
| AC-1 | Reproducible training | (a) Two runs of the same configuration give identical transition-log hashes, final `table_sha256`, visit counts and metrics. (b) A run interrupted at ≥ 2 checkpoints and resumed equals the uninterrupted run (§6.4) |
| AC-2 | Correct Q-value updates | (a) Every logged transition satisfies Q′ = Q + α(target − Q) exactly, with target r for terminal and r + γ·max Q(s′) otherwise, using the logged α and γ. Compat mode reproduces table `b3adf597…` and the Phase 12 C0 seed 20261116 records (§6.8). (b) In E0, RL's deployed action is in RB-2's best set in ≥ 95%† of covered decisive states for every seed |
| AC-3 | Meaningful simulator transitions | V1–V5 pass, and null-reaction E1 equals E0. The action-conditioned difference test of §17.1 passes: for every family with a declared reaction rule, at least one pre-registered trigger tuple passes (Holm-adjusted paired permutation p < 0.05, bias-corrected TV ≥ 0.1†, bootstrap 95% CI lower bound > 0), with n per tuple set by power planning at TV_plan (§17.1). Exact-identity controls give TV = 0 exactly. The statistical calibration controls stay within the pre-registered binomial bound (§17.1) |
| AC-4 | Action compatibility | `cdp-support-v1` with its precedence rules equals the controller's bound set and result semantics (T-RT02-5). In training, B–F are selectable and, on non-closing decisions, `rejected`/`profile_unsupported` with P_action 2 in 100% of their selections (T-RT02-3). The full-state reward identity, the paired roll-outs and the random-stream requirement pass (T-RT02-1 (a), (b), (d)), as do the delayed-change semantics (T-RT02-6). Learner-level Q̂ differences and unsupported bootstrapping are reported as diagnostics only (T-RT02-1 (c), T-RT02-2). The policy table contains only actions 0, 1, 2 and 8 (0 of 144 states with B–F) and passes validation (T-RT02-4). Unsupported-action rate in every frozen evaluation = 0 |
| AC-5 | Independent held-out evaluation | Disjoint seed sets (`S_train`, `S_val`, `S_plan`, `S_test`). Zero script-hash overlap across splits. ≥ 2 held-out families and 1 held-out timing range. The test set is derived and sealed as §12.6 specifies and is used for exactly one acceptance attempt, after G3 (access log). Any revalidation uses a fresh `S_test^(k)`. `S_plan` is never used for testing. The table hash is unchanged by every evaluation. No Phase 10 TEST-partition data is used (check) |
| AC-6 | Baseline comparisons and usefulness (primary acceptance test) | On the held-out E1 test split, under the primary configuration (the training configuration: primary regime, H-point, cadence and classifier mode), the §12.5.2 rule holds for all 12 hypotheses: RL against **RB-2 (principal comparator)**, ST-A, ST-G, RN-9, RN-S and RB-1, each at procedure and artifact level. That means Holm-adjusted one-sided p < 0.05 and a point estimate ≥ MPI (an absolute value frozen at G3 from validation). Sample sizes meet the §12.5.5 power and calibration plan (≥ 80% at Δ_plan > MPI). Effect sizes, Bonferroni-level simultaneous bounds and unadjusted intervals are reported. Replicates are averaged within cells and never counted as independent observations. The secondary cadence and secondary classifier mode are reported as evaluation-only transfer conditions (§12.5.4). Robustness is assessed separately (AC-16) |
| AC-7 | Convergence and stability | All five convergence dimensions (C-Q, C-P, C-C, C-V, C-S; §11.4) hold at the final checkpoint for every final seed within the pre-registered budget, each with its own evidence. The unsupported-bootstrap share is reported as a diagnostic, not a criterion. Across seeds, ≥ 80%† of seeds agree on the deployed action in ≥ 90%† of covered decisive states (top-two margin ≥ 2 standard errors) |
| AC-8 | State coverage | The reachability analysis is documented. Covered states ≥ 95%† of empirically reachable states under the training generator. Uncovered states are listed |
| AC-9 | Safe handling of unvisited states | The policy table applies `cdp-fallback-v1` to every uncovered or unreachable state, and the fallback only ever selects supported actions (T-S1, all 144 states). Fallback-failure handling (T-S3) and fail-closed behaviour for a missing, corrupt or invalid policy table (T-S4) pass |
| AC-10 | Validated learned Q-table | `load_qtable` accepts the bundle's `qtable.json` (format v1, encoding and registry match). Params ε = 0.0, and `deployment.json` ε = 0.0. The policy table regenerates byte-identically from the table and visit data. It is not the Phase 11 table. The validator passes |
| AC-11 | Reproducible artifact provenance | The manifest is complete (§6.6). The tree is clean at the run commit. All `SHA256SUMS` verify. Re-running the designated configuration from the manifest reproduces the bundle's `qtable.json` hash |
| AC-12 | Preservation of Phases 11–13; no new regressions | (a) The pinned SHA-256 values in `test_controller_pipeline.py` are unchanged and pass. (b) The Phase 11 default log `fe6444a6…` and Phase 12 determinism reproduce. (c) No file under `ai_core/rl/` (pinned), `ai_core/observations/`, `ai_core/classifier/`, `controller/`, `cowrie/`, `models/` or `data/cowrie/` changed. (d) `ai_core` imports neither `controller` nor (outside `classifier/`) the classifier. (e) **No new regressions:** every test that passed in the baseline run passes, every new 13A test passes, and no existing test is edited, skipped, xfailed or deselected, or has its threshold changed. (f) **Known pre-existing failures** are handled by §17.2, never by weakening (e) |
| AC-13 | Safety (hard) | S-1 to S-6 hold (§13.2), and T-S1 to T-S5 pass. Safety is assessed before any reward comparison, and a failure gives NOT READY whatever the reward |
| AC-14 | Classifier compatibility | Every §10.3.1 and §10.3.2 verification passes: construction; no extra preprocessing; routing only through `ClassifierRouter` (source scan); 100% schema validation; result-field and derived-observation parity on the pre-registered sample; the cadence selection test; a missing entry raising an error. The `rules` cache is built in the torch-free `.venv`, with `fallback_reason = model_runtime_missing` on every non-failed entry (a cache built in `.venv-ml` with `model_artifact_missing` is rejected). The `model` cache records the pinned checkpoint and `MODEL_SHA256`. No 13A document or result describes either variant as matching live behaviour, since wiring and cadence activation are outstanding (§10.3.2) |
| AC-15 | Assumption governance and sensitivity | V6, V8 and V9 hold: the independent review record exists and its findings are resolved; the owner approved the catalogue at G2; the final-run catalogue hash equals the reviewed hash; the full pre-registered grid has been evaluated in all three regimes; the neutral control rejects H0: μ ≥ MPI in R0 (§12.5.4). Every E1 statement in the report and bundle is worded as performance under the declared simulation assumptions |
| AC-16 | Robustness (separate from the primary acceptance test) | At every acceptance-gating robustness condition of §12.5.4 (the non-primary grid points and regimes, under the primary cadence and classifier mode), RL is non-inferior to RB-2 at the procedure level: H0: μ_g ≤ −NIM rejected at one-sided α = 0.05 for every condition (intersection–union), with M_f^rob from the §12.5.5 plan. Results are reported with Bonferroni-level bounds. S-6 holds (§13.2). Robustness p-values never enter the AC-6 family |

**Amendment A6 (D-202, G3-26, owner, 2026-11-19).** AC-12 (a), (c) and (d) are judged against `1150b35` instead of
`071a254`, because the audit remediation (D-168 to D-191) changed listed paths:
- (a) uses the current pins;
- (c) compares the listed paths with `1150b35`;
- (d) recognises the D-173 orchestrator exemption.

For (e), the existing-test edits made under D-168 to D-191 are approved exceptions, and renamed tests are matched
through an explicit rename map in the regression tool (G3-27).

### 17.1 AC-3 procedure: action-conditioned next-snapshot differences

- **Trigger contexts.** For each family f with a declared reaction rule, the catalogue lists before sampling the contexts c (persona stage and decision step) at which at least one pair of supported actions (a1, a2) leaves different profiles in effect, so the mechanical layer predicts different response classes for the persona's next commands. Only pre-registered (f, c, a1, a2) tuples are tested.
- **Null hypothesis** H0(f, c, a1, a2): the distribution of the next-snapshot descriptor X is the same after a1 and after a2.
- **Descriptor X** (categorical, pre-registered): (next `state_id`, **or `session_closed` when the next snapshot closes the session** (a persona abort, the script end or a D-135 limit), or the terminal reason if the episode ends; number of commands added, binned {0, 1, 2, ≥ 3}; reaction-branch ID). *(Amendment A3, D-158: a closing snapshot still receives its own decision, and the observation does not encode session status, so the literal reading could not show an abort. The literal reading is reported as a diagnostic.)* Categories with an expected count < 5 are pooled by a pre-registered rule.
- **Sampling.** This is a controlled intervention experiment, separate from training:
  - draw n scenario instances from the validation generator (`S_val`). Held-out families, which never appear in `S_val`, draw from the dedicated domain `cdp-13a-ac3-heldout-v1` *(amendment A3, D-156)*;
  - run each to context c under the reference policy (No-op). Instances are drawn in index order until n of them reach c, at most 2n are drawn, and instances that never reach c are counted and reported *(amendment A3, D-157)*. The draw limit applies **independently to every tuple and control**, each with its own instance stream. Skipped instances are reported by tuple, family and regime. A tuple or control that does not reach n pairs within its limit is a **failure**: the tuple cannot pass, a short control fails its control set, and AC-3 fails *(D-163)*. The selection is the first n instances, in index order, that reach c, so it is deterministic and reproducible;
  - at c, apply a1 in one arm and a2 in the other, with common random numbers for every other stream, and record X.

  The **scenario instance is the sampling unit**: each contributes one paired observation, and replicate draws of one instance are never counted as separate observations.
- **Minimum observations and power.** n paired instances per tuple, with n ≥ n_min.
  - The tuple criterion requires the bias-corrected TV to be ≥ 0.1. So at a true TV of exactly 0.1 it passes only about half the time, and **power is not claimed at TV = 0.1**.
  - Power is planned at a pre-registered **TV_plan > 0.1** (proposed 0.2†). At M4, a simulation of the complete tuple criterion (paired permutation test, Holm across the pre-registered tuples, TV_bc ≥ 0.1 and CI lower bound > 0) fixes n as the smallest value giving ≥ 80% probability that each tuple passes when the true TV equals TV_plan.
  - The floor is n_min = 400†.
- **Test statistic and test.** The statistic is TV̂ = ½ Σ_x \|p̂₁(x) − p̂₂(x)\|. The test is a **paired permutation test**: swap arm labels within instances, 10,000 permutations†, pre-registered seed. Holm–Bonferroni is applied across all tested tuples.
- **Evaluating the threshold.** TV̂ is biased upward under H0, so the criterion uses the **bias-corrected** TV_bc = TV̂ − mean(TV̂ under the permutation null). Its 95% CI comes from a paired bootstrap over instances. A tuple **passes** if the Holm-adjusted p < 0.05, TV_bc ≥ 0.1†, and the CI lower bound is > 0.
- **Pass criterion.** Every family with a declared reaction rule has at least one passing tuple. Deterministic S rules can give TV = 1, which passes.
  **Amendment A5 (D-202, G3-04, owner, 2026-11-19):** each such family needs both a pass on the composite X and a
  pass on X without the reaction branch (the same tuple or another). Per-component TV and TV_bc are always reported.
- **Negative controls.** There are two kinds, both pre-registered.
  - **Exact-identity controls.** These are not statistical tests: X must be identical in every paired instance, so TV = 0 exactly. They cover:
    - every tuple in regime R0;
    - pairs whose actions leave the same effective profile and pending change, for example `PROFILE_A` against No-op when `PROFILE_A` is in effect, or any B–F action against No-op (§8.1).

    Any non-zero difference is a defect, investigated as a leak of action information.
  - **Statistical calibration controls**, which check the test's false-positive rate:
    - K_nc tuples (proposed K_nc = 20†), each drawn from the validation generator with instance seeds disjoint from the main AC-3 tuples.
    - **Registry (D-159, frozen in the catalogue hash approved at G2; spelled out by D-163).** Control NC-i (i = 0…19) uses context i mod 6, in this order:
      1. F2/R−, action 1, `before_fetch`;
      2. F9/R−, action 1, `before_fetch`;
      3. F4/R−, action 8, `before_first_template`;
      4. F4/R+, action 8, `before_first_template`;
      5. F7/R−, action 8, `before_first_template`;
      6. F7/R+, action 8, `before_first_template`.

      The allocation is therefore 4, 4, 3, 3, 3 and 3 controls; all six contexts are represented. Control NC-i draws instance indices [2n(1 + i), 2n(2 + i)) of its family's stream; the main tuples draw [0, 2n). Each control must be informative (at least one differing pair).
    - Both arms use the **same** action in a stochastic regime, with *independent* (not common) random numbers per arm, so H0 is true by construction.
    - Each control runs the same paired permutation test with n instances per arm, at the **nominal rate α_nc = 0.05**. As in the main test, the rejection region is the upper tail of the TV permutation distribution, and no multiplicity adjustment is applied.
    - The expected number of false rejections is K_nc × 0.05, i.e. 1 for K_nc = 20.
    - The controls pass if the number of rejections is ≤ the 95th percentile of Binomial(K_nc, 0.05), which is 3 for K_nc = 20.
    - More rejections indicate a miscalibrated test, and AC-3 fails until the cause is fixed and re-registered.

### 17.2 AC-12: known pre-existing failures

- **Known-failure register.** Precondition 3's baseline run, on the branch base before any 13A file exists, records every failing test (node ID, observed values, environment, load).
- **Current known failure:** `tests/integration/test_router_real.py::test_router_overhead_over_the_phase8_adapter_is_small`, which asserts median router overhead < 25 ms.
  - Observed 25.2–38.0 ms on this VM.
  - Observed 27.0 and 29.2 ms on an untouched `e16f22f` tree in the same hour.
  - Intermittent: it passed in one Phase 13 full run.
  - It exercises only `ai_core/classifier/`, which 13A does not touch.
- **A failure is accepted as pre-existing only if all of the following hold:**
  1. It is in the register.
  2. In the final verification it also fails, or is shown to be intermittent, on an untouched tree of the branch base (`git archive`), measured in the same session, with comparable values reported side by side.
  3. 13A changed none of the files it exercises.
  4. It is documented in the report with base and final values.
- **Anything else is a new regression** and fails AC-12. That includes a test that failed in the baseline but now fails differently, for example a larger latency than on the untouched tree under the same conditions.
- **A failure that first appears during 13A** counts as pre-existing only if it reproduces on the untouched base tree in the same session. It is then added to the register with that evidence. Otherwise it is a regression.
- **No weakening:** known failures are never edited, skipped, xfailed, deselected or re-thresholded.

## 18. Verdict rules and the final report

### 18.1 Verdict

- **READY:** every AC (AC-1 to AC-16) passes, backed by tests and runs that were actually executed.
- **NOT READY:** any AC fails on its results. Examples:
  - any safety condition fails (AC-13), **whatever the reward**;
  - RL does not beat RB-2 by MPI (no usefulness beyond the reward table);
  - no convergence within the budget, or "stable but not converged";
  - coverage too low;
  - the neutral control fails.

  The report states which AC failed and gives the measured values. NOT READY is a legitimate outcome. For a NOT READY due to AC-6 only, the owner decides by a dated decision whether Phase 19 uses the learned bundle anyway, uses RB-2 as the adaptive condition, or revisits the environment. The phase never decides this itself.
- **BLOCKED:** a precondition or approval is missing, for example:
  - Phase 13 is uncommitted;
  - the RT decisions are unapproved;
  - no independent reviewer has been named;
  - gate G2 or G3 isn't passed;
  - the router cache is unavailable and the scripted fallback is not approved.
- Completing training never by itself justifies READY. Neutral and negative results are reported in full.

### 18.2 Diagnosis of shortfalls (required in the report)

When RL does not show usefulness, or any of AC-6, AC-7, AC-8 or AC-13 fails, the report must attribute the shortfall using the evidence below. More than one cause can apply, and "inconclusive" is allowed when the evidence does not separate them.

| Cause | Evidence that indicates it |
|---|---|
| **Lack of sequential advantage in the environment** | The best information-rich diagnostic learner (L_pb, §9) also fails to beat RB-2 by MPI. In E0 and R0, RL ties RB-2 as expected. AC-3 shows actions change transitions, but the changed trajectories do not change return |
| **Limitations of the reward function** | Policies differ in engagement outcomes (dwell, commands, new command types, labels), but the return differences are absent or offset. Component analysis shows caps or budgets saturating (alignment 15, novelty 20, engagement 10), terms that do not value the changed outcomes, or penalties that dominate. Safety and reward diverge, for example the EAR blind spot |
| **Partial observability** | Δ_p, Δ_b or Δ_pb (§9) are material and exceed RL − RB-2. The aliasing indicators are high in the states where RL and the diagnostic learners differ |
| **Assumption sensitivity** | The sign or size of RL − RB-2 changes across regimes or grid points (V6). Usefulness holds only in R+ or at particular H-values |
| **Failure of the learning process** | Convergence dimensions fail (C-Q, C-P, C-C, C-V). Coverage is inadequate. E0 agreement with RB-2 is below AC-2b. Seed disagreement is high. On validation, longer budgets or other schedules still improve RL markedly, so learning had not saturated |

The report presents this as a matrix with the supporting numbers. It **does not automatically recommend** changing the reward, the state space or the algorithm. If the evidence suggests such a change, the report may list the options neutrally, and any change needs a separate proposal and owner decision.

## 19. Milestones and approval gates

| Milestone | Content | Exit evidence |
|---|---|---|
| **G0** (gate) | Owner approves this spec and RT-01 to RT-14; D-136 onward recorded; Phase 13 committed; branch created; baseline run and known-failure register recorded; independent reviewer named | `DECISIONS.md` entry; branch base; register |
| **M1** Infrastructure | `ai_core/rl_training/` config, runner, RNG and episode numbering, checkpoints, resume, provenance, logs; agent adapter (RT-12); compat mode | AC-1, AC-2a, compat hash, adapter isolation and contract tests, guard tests |
| **M2** Environment E0, evaluation and safety | Support model, persona generators and splits, leakage checks, frozen evaluator, baselines, policy table, fallback, validator and fail-closed decision function; E0 correctness runs | AC-2b, AC-4, AC-5 (mechanics), AC-9, T-S1 to T-S5 |
| **M3** Closed loop E1 | Mechanical layer, reaction layer, regimes R0/R−/R+, assumption catalogue `cdp-response-v1` and H-grid; V1–V5; router caches with compatibility checks (`rules` in `.venv`, `model` in `.venv-ml`) | V1–V5, AC-3 (§17.1), AC-14 |
| **G2** (gate) | Independent review record complete, then owner approval of the catalogue, regimes and grid | review record; approval record |
| **M4** Study and pre-registration | Hyperparameter study and pilot convergence on validation, under the primary configuration (regime, H-point, cadence, classifier mode); budget derivation; `S_plan` baseline runs; variance components; validation-based MPI and Δ_plan proposals; small-seed calibration and power simulation for T, M_f, M_f^rob and R; AC-3 n planning at TV_plan; EAR_max, NIM and margin proposals; pre-registration document | `PHASE13A_PREREGISTRATION.md` |
| **G3** (gate) | Owner approves the pre-registration, freezing before any test access: MPI and the materiality threshold as absolute values, Δ_plan, NIM, EAR_max, RAF_max, margins, the training configuration (primary regime, H-point, cadence and classifier mode), T, M_f and the sealed test-set derivation. The owner supplies the nonce N_1 in the approval message (§12.6) | approval record containing N_1; sealed `test_set_manifest.json` generated after approval |
| **M5** Final training | ≥ T seeds; five-dimension convergence, coverage and aliasing (H_p, H_b, combined) analyses; policy tables | AC-7, AC-8 |
| **M6** Held-out evaluation | One sealed, single-use test pass: the primary 12-hypothesis test (AC-6); separately, robustness over the full grid in all regimes (AC-16) and the reported transfer conditions (secondary cadence and classifier mode); diagnostic learners; E2 lab replay audit | AC-5, AC-6, AC-13, AC-15, AC-16 |
| **M7** Bundle and report | Artifact bundle, validator, evidence JSON, diagnosis matrix, known-failure comparison, report with verdict | AC-10, AC-11, AC-12, verdict |

## 20. Risks and unresolved questions

**Risks**

1. **Assumption-driven conclusions.** E1 usefulness depends on S/H assumptions. Mitigation: categories, catalogue, sensitivity grid, conditional wording, Phase 19 as the empirical test.
2. **Circular dynamics.** Mitigation: the circularity guard (§7.4, V3).
3. **Safety blind spot in the reward.** Keeping egress available under RISKY is not penalized unless the profile is B or G. A closed loop can make this profitable. Mitigation: EAR as a hard condition with an absolute ceiling and non-inferiority to RB-1 and RB-2 (§13.2, AC-13); safety-first selection and verdict. The reward itself is unchanged (it would need a separate decision).
4. **Partial observability** (hidden profile and budget state). Mitigation: §9 measurement of both, separately and combined, with diagnostic learners that measure but do not solve it; a separate proposal if material.
5. **Live cadence unknown** (D-072 provisional). Under the provisional cadence, most early decisions are unclassified, which shrinks the state distribution. Mitigation: both cadences evaluated; the owner picks the primary.
6. **Few lab sessions, and not attackers.** E2 cannot validate reactions (V7).
7. **Phase 14 and later changes** (guard triggers, more bound profiles, reward revisions) can invalidate the policy. Mitigation: the revalidation gate (§3.4).
8. **Private-attribute coupling** to `QLearningAgent._rng` and `params` (RT-12 option A). Mitigation: confined to one adapter module, with an isolation scan, a contract test that fails closed, and the agent's SHA pin. The preferred public interface (option B) needs a separate owner decision.
9. **Router-cache dependency.** The `rules` variant depends on the torch-free `.venv`; the `model` variant on `.venv-ml` and the model artifact (read-only; `models/` is never modified). Mitigation: caches hashed in the manifest; environment, compatibility and parity checks (§10.3.1–10.3.2); scripted fallback only with approval.
10. **Classification in training versus live.** The current live pipeline produces no classification: ingestion does not call the router, and the image has no torch. The `rules` cache reproduces what a wired torch-free image would produce; the `model` cache represents a future torch-enabled image. Mitigation: both variants, fixed build environments and parity checks (§10.3.1–10.3.2); wiring and cadence activation are stated prerequisites; no result is described as matching live behaviour until they are met (Q12).
11. **Statistical overreach.** Synthetic scenarios and replicates could be miscounted as attacker observations; few seeds can mis-calibrate intervals. Mitigation: crossed seed × scenario design, replicates averaged, equal family weights, a 12-hypothesis Holm family, an absolute MPI frozen at G3 from validation, power planned at Δ_plan > MPI including held-out families, and small-seed calibration with T increased when needed (§12.5).
12. **Pre-existing test failures masking regressions.** Mitigation: the known-failure register and the untouched-tree comparison (§17.2).
13. **Uncommitted Phase 13 work** means no clean base. Mitigation: precondition 2.

**Unresolved questions for the owner** (each mapped to a proposal)

- Q1 (RT-01): accept the 13A label and placement, or prefer 18A?
- Q2 (RT-03/04): accept closed-loop E1 with categorized assumptions, or stop at E0 and adopt a rule-based policy?
- Q3 (RT-13): the primary classification cadence (`every_snapshot` or `d072_provisional`)? It is used for training and for the acceptance tests; the other cadence is an evaluation-only transfer condition (§10.3, §12.5.4).
- Q4 (RT-07, §13.2): the non-inferiority margins for EAR and RAF against RB-1 and RB-2? (Set at G3.)
- Q5 (RT-07): confirm the fallback `SAFE_BASELINE` if RISKY, else No-op. The review kept it.
- Q6 (RT-12): option A (one isolated adapter using `_rng` and `params`) or option B (a separate decision adding a small public interface to the pinned agent)?
- Q7 (RT-09): commit the bundle under a new top-level `artifacts/rl/`, or keep it under `docs/phases/evidence/phase13a_policy/`?
- Q8 (§18): if RL does not beat RB-2, what should Phase 19's adaptive condition be? (Decided after the result, not now.)
- Q9 (RT-07, §13.2): the absolute ceiling EAR_max, and RAF_max? (Set at G3.)
- Q10 (RT-10, §12.5.2): the MPI over RB-2, as an absolute value in reward units? Proposed: 5% of RB-2's mean **validation** return, computed at M4 and frozen at G3 before any test access.
- Q11 (RT-04): who is the independent reviewer of the response catalogue?
- Q12 (RT-13): confirm `rules` as the primary classifier mode (recommended under the current architecture, with `model` as an evaluation-only transfer condition), or approve separately, before G3, the change to a torch-enabled `ai-core` image and make `model` primary (§10.3.2).
- Q13 (RT-03, RT-04): which regime is primary for the usefulness test: R0, R− or R+? (R0 is the negative control and cannot be primary.)
- Q14 (RT-10, §12.5.5): the planning effect Δ_plan (> MPI; proposed 2 × MPI) and the inflation factor for held-out-family variance (proposed 1.5)?
- Q15 (RT-10, §12.5.4): the non-inferiority margin NIM for robustness (proposed = MPI), and whether a reduced grid is needed to keep the robustness analysis within the computational cap?
- Q16 (RT-02, RT-04, §7.4): the grid levels of the application delay d (default 0)?
- Q17 (RT-10, RT-13, §11.6, §12.5.4): confirm that policies are trained once under the primary configuration, and that the secondary cadence and secondary classifier mode are evaluation-only, reported transfer conditions (not separately trained, not acceptance-gating). Switching either in deployment means re-training through the revalidation gate.

## 21. Explicitly out of scope / forbidden in this phase

- Changing the Q-learning algorithm, the 144-state encoder (`cdp-state-v1`), the nine-action registry (`cdp-actions-v1`), the reward values or formula (`cdp-reward-v1`), or any pinned Phase 11/12 file.
- Online or live learning, wiring into `ai_core.ingest`, the controller or Cowrie, or touching the live database (read-only copies only).
- Implementing profiles B–F, the Safety Guard, containment, firewall, APIs, dashboard or reports.
- Modifying the DistilBERT model, `models/`, the dataset, the Phase 10 sealed set or the annotation data.
- Modifying Cowrie, `cowrie/`, `data/cowrie/`, Docker or `compose.yaml`.
- Using the Phase 10 TEST partition in any way.
- Claiming real-world deception effectiveness from simulated results.
- Renumbering playbook phases or editing historical decisions or reports.
- Committing or pushing without the owner's instruction.

## 22. Revision history

| Rev. | Date | Change |
|---|---|---|
| 1 | 2026-11-17 | First draft from the read-only RL audit |
| 2 | 2026-11-17 | Amended after an independent technical review; still **not approved**. Items 1–11 of the review: <br>1. §8 split into training (agent unchanged, B–F selectable, rejected with P_action 2) and deployment (policy table uses only 0, 1, 2, 8), with the D-110 relationship, the dominance identity and tests T-RT02-1 to T-RT02-5. <br>2. §7.2, §7.4, §7.5: independent catalogue review (V8, gate G2), regimes R0/R−/R+, full-grid sensitivity (V6), the neutral control (V9), and E1 results explicitly framed as performance under declared assumptions; circularity guard kept. <br>3. §9: aliasing analysis for the hidden profile and the hidden budget state, separately and combined (L_p, L_b, L_pb); diagnostic learners stated not to be a solution. <br>4. §13 → §13.1–13.2: hard safety conditions S-1 to S-6 (EAR_max, RAF, comparison with RB-1 and RB-2), outcome handling, fallback failure, fail-closed mode, tests T-S1 to T-S5, no reward compensation (§11.2, §18.1, AC-13). <br>5. §12.5 rewritten: crossed seed × scenario design, replicates averaged, procedure- and artifact-level estimands, two-way cluster bootstrap, effect sizes, Holm, MPI, power; §12.4 and AC-6 aligned. <br>6. §11.4: five convergence dimensions C-Q, C-P, C-C, C-V, C-S; "stable but not converged". <br>7. §6.1: agent-state interface; option B (public interface, separate decision) preferred; option A (one isolated adapter) as default, with risks. <br>8. §10.3.1: classifier compatibility table; AC-14. <br>9. §17.1: AC-3 null hypothesis, sampling, n_min, permutation test, TV evaluation, negative controls. <br>10. §4 precondition 3 and §17.2: known-failure register (Phase 9 latency test), no new regressions; AC-12 revised. <br>11. §18.2: diagnosis matrix (sequential advantage, reward limits, partial observability, assumption sensitivity, learning failure), with no automatic recommendation to change the reward, state or algorithm. <br>Also: §6.4 per-step streams for common random numbers; §6.7 log fields; §12.2 diagnostic learners; §12.3 safety metrics moved to §13.2; §12.6 additions; §14.2 `safety_report.json` and `diagnosis.json`; §14.3; §15; §16; §19 gates; §20 risks 8–13 and questions Q4–Q13; AC-13 to AC-15 added |
| 3 | 2026-11-17 | Amended after the verification of revision 2; still **PROPOSED — NOT APPROVED**. <br>**RT-02 (§8.1–8.3, §6.4, §6.8, §7.4, §11.4, §13.1):** the reward identity is restated per full simulation state: a 2-point difference on non-closing decisions and 0 on closing decisions, with tests at 1 × 10⁻⁹ tolerance. The claims that Q*(s, B–F) = Q*(s, No-op) − 2 for every 144-state observation, and that the nine-action and supported-action maxima converge, are removed and replaced by an explanation of hidden-state mixtures and policy-dependent sampling. Support-model precedence rules added (closing decision first; `session_closed`, `session_not_found` and `expired`/`request_expired` distinguished). Personas cannot observe controller outcomes. Delayed-change semantics `cdp-apply-timing-v1` fully specified. T-RT02-1 rewritten as (a) enumerated full-state test, (b) paired CRN roll-outs, (c) learner diagnostics only, (d) random-stream check; T-RT02-6 added. Random-stream requirement and compat-mode limits stated. Unsupported bootstrapping becomes a reported diagnostic with a ceiling. <br>**RT-13 (§10.3, §10.3.1, new §10.3.2):** precise current-deployment facts (the live pipeline produces no classification and does not run the fallback); `rules` cache built in the torch-free `.venv` with `model_runtime_missing` (not `.venv-ml` with `model_artifact_missing`); `model` cache as a future torch-enabled deployment with listed prerequisites; wiring and cadence activation required for both; `rules` recommended as primary; impact of rules-only classification documented. <br>**Statistics (§9, §11.6, §12.4, §12.5 rewritten as §12.5.1–12.5.5, §12.6, §17.1):** absolute MPI and materiality threshold from validation, frozen at G3; planning effect Δ_plan > MPI; power simulated for the planned design, including held-out families via baseline-only `S_plan` runs; seeds set by power and calibration (10 is a floor); a 12-hypothesis family (6 comparators × 2 estimands), Holm on one-sided bootstrap p-values and Bonferroni-level simultaneous bounds (no "Holm-adjusted CI"); equal family weighting; small-seed calibration with random-effects co-reporting; robustness separated as AC-16 with per-condition sample sizes and intersection–union multiplicity; training regime defined (primary regime and point); designated seed never replaced; AC-3 power at TV_plan, with exact-identity and binomial-calibrated negative controls. <br>**Revalidation (§3.4, §12.6, AC-5):** fresh, sealed `S_test^(k)` for every acceptance attempt; the original `S_test` is never reused. <br>Also: §13.2 EAR variants and seed rule; §15 tests; §17 AC-3–AC-7, AC-14, AC-15 revised and AC-16 added; §18.1 scope AC-1 to AC-16; §19 M4, G3 and M6; §20 risks 10–11 and Q10, Q12, Q14–Q16 |
| 4 | 2026-11-17 | Amended after the independent verification of revision 3; still **PROPOSED — NOT APPROVED**. <br>(1) **Test-seed sealing (§12.6, §10.2, §12.6 list, §15, §19 G3):** the derivation now also takes an owner nonce N_k generated at approval and recorded only in the approval record, because the approved document's hash exists before approval. No test seed or script may be derived before that record exists. <br>(2) **Training versus evaluation configuration (§3.4, §7.5 V6, §10.3, §10.3.1, §10.3.2, §11.6, §12.4, §12.5.1, §12.5.4, §12.6, AC-6, AC-16, §19 M4 and M6):** policies are trained once, under the primary regime, H-point, cadence and classifier mode. Non-primary grid points and regimes are the acceptance-gating robustness conditions (AC-16). The secondary cadence and classifier mode are evaluation-only, reported transfer conditions. Changing the primary cadence or classifier mode triggers revalidation. <br>(3) **Learner equation (§8.1):** restated with the learner's own bootstrapped target U(h), not true full-state values, at a stationary point. <br>(4) **Live result codes (§8.1):** the controller checks request age first, so an old request on an ended session yields `request_expired`; the bridge's closing-decision rule and the non-closing payoffs are stated. <br>Also: §20 Q12 wording and new Q17. <br>Editorial touch-up after the revision 4 verification (no requirement changed): Q3 now says the primary cadence is used for training and the acceptance tests |
| 4 + A1–A2 | 2026-11-18 | **G2 amendments, applied by the implementing session at the owner's instruction; APPROVED by the owner 2026-11-18 (D-160, D-161; gate G2 D-162)** (`docs/phases/PHASE13A_RESPONSE_CATALOGUE_REVIEW.md`). No threshold, schema or acceptance criterion changed. <br>**A1 (finding F-01, §7.5 V5):** V5 now names two separately reported evidence channels: Cowrie `cowrie.command.failed` events, checked both ways against shell-route suppressions, and the lab's terminal-output verdicts for predicted suppressions without their own Cowrie event. It states the S1 counts (27 events; 7 further verdict-evidenced suppressions, of which 3 `sh -c` lines have a nested Cowrie event and 4 `sudo`/`busybox` lines have none; 34 total). The earlier wording equated predicted suppressions with failed events. <br>**A2 (finding F-02, §7.4 item 3 and circularity guard):** the reaction function's permitted per-step inputs are stated as implemented: the persona's own command, its response class, the persona's own state, and a dedicated `reaction`-stream draw, with the fixed regime and H-point as configuration. The forbidden inputs are kept, and the agent's state is named explicitly. The earlier wording ("a tuple of response classes and persona state") omitted the command and the draw. |
| 4 + A3 | 2026-11-18 | **Owner decisions D-155 to D-159** (chat, 2026-11-18), taken together with G2 (D-155). G2 itself is still pending. <br>**A3 (§17.1):** the descriptor shows a closing next snapshot as `session_closed` (D-158); held-out families draw AC-3 instances from a dedicated domain (D-156); sampling continues until n instances reach the context, at most 2n, with skips reported (D-157). The calibration-control composition (D-159) and the context definitions (D-157) are in the catalogue's AC-3 registry. No threshold changed |
| 4 + G2 final verification | 2026-11-18 | Owner's G2 approval with a final verification pass (D-162, D-163). §17.1: the per-tuple draw limit is independent for each tuple and control; skips are reported by tuple, family and regime; a shortfall is a failure; the calibration registry's order and its 4, 4, 3, 3, 3, 3 allocation are spelled out (unchanged and already in the approved hash). §7.4 circularity guard: one A2 sentence made exact (the system's behaviour reaches the reaction layer only through response classes, directly and through earlier classes); the boundary is unchanged. No threshold changed |
| 4 + A4 | 2026-11-19 | **Owner decision D-197** (chat, 2026-11-19), during the G3 decisions (D-193 to D-197; G3 itself still pending). **A4 (§11.2):** when no configuration meets every convergence dimension on every seed, step 2 selects the configuration that passes step 1 and reports its convergence shortfall. No acceptance criterion changed |
| 4 + A5–A6 | 2026-11-19 | **Owner decision D-202** (chat, "Accept all", 2026-11-19), during the G3 decisions (G3 itself still pending). **A5 (§17.1, G3-04):** each family with a declared reaction rule needs a composite-X pass and a pass of X without the reaction branch; components are always reported. All 12 M3 tuples meet it. **A6 (§17, AC-12, G3-26):** AC-12 (a), (c) and (d) are judged against `1150b35`; the D-168 to D-191 test edits are approved exceptions to (e), and renamed tests are matched through an explicit rename map (G3-27) |
