# Phase 13C Report — Persona lab, calibrated simulator, T0 and T1 (interim)

**Date:** 2026-11-22 · **Branch:** `phase13c-persona-lab` (worktree), from `5d4a498` (Phase 11 v2, 12 v2 and 13 v2 merged) · **Spec:** `PHASE13C_SPECIFICATION.md` · **Decisions:** D-310 to D-324 (range D-310 to D-329, owner) · **Committed** on `phase13c-persona-lab` with the owner's permission (OT-01: "you can commit it when it's suitable", 2026-11-22); not pushed.

**Evidence labels (D-226).** Everything measured below is **[SIM]**: the simulator `cdp-adaptive-sim-v1` under the declared persona population `cdp-personas-v2`. The tools and tests are **[IMPL]**. There is no **[LAB]** result in this report: no persona has run against the real Cowrie yet. Nothing here says anything about real attackers.

**Interim status.** This section covers the simulator side: the persona lab, the simulator, the fidelity tooling, T0 and T1. The final verdict waits for the live runs: the stock rebuild, the fidelity gate, T3 and T2 (`PHASE13C_ACCEPTANCE_PLAN.md`). Status: **BLOCKED** on those runs and on the owner tasks they need (OT-12, OT-14; OT-10 and OT-11 for Kali-originated and act-learn traffic).

## 1. Summary

- **Personas** (`scripts/phase13c/personas.py`, `cdp-personas-v2`): seven families with reaction rules. P2 and P7 are non-reactive controls; P5 is deception-averse. It is one standard-library file that also runs on Kali, and it is deterministic per seed. Seed sets are disjoint.
- **Simulator** (`scripts/phase13c/sim.py`): every deception answer comes from the extension's own core. Stock answers come from a labelled stock model. The unchanged `ai_core.adaptive` tracker, agent and reward run on Phase 7 rows. The controller and the timing are declared models built from lab measurements. One episode takes about 5 ms.
- **Live runner** (`scripts/phase13c/persona_runner.py`): built to the OT-12 command line and tested with fakes only. It types nothing the persona did not choose, paces at most 20 connections per minute, and records `guard_triggers`.
- **Fidelity tooling** (`scripts/phase13c/fidelity.py`): the plan (140 paired seeds), the simulator half, the live-half extraction and the comparison. The live half is pending.
- **T0** froze the state unchanged (D-318). It led to the reward `cdp-adaptive-reward-v2` with novelty weight 0.8 (D-319, both choices the owner's).
- **T1:** every agent seed learns.
  - The single held-out evaluation passes AC13C-5: the candidate beats Random by +1.34 and Static-A by +1.26.
  - It stays 0.49 below the expert rule `cdp-rule-v2`.
  - Candidate bundle: `artifacts/rl/cdp-adaptive-bundle-v1-20261122-46792148dfd5/`.

## 2. What was built

| File | Content |
|---|---|
| `scripts/phase13c/personas.py` | `cdp-personas-v2`: families P1–P7, observation tags, per-step random streams, seed sets (`train`, `val`, `heldout`, `fidelity`), declared parameter ranges (held-out outside training), `summary` and `show` commands |
| `scripts/phase13c/sim.py` | `cdp-adaptive-sim-v1`: `SimShell` (Cowrie session plus extension v3, transcribed from the binder), `VFS`, `StockModel`, `SimController` (D-239 order, policy file via `controller.policy`), `Policy` (Random, Static-A, statics, rule-v2, greedy), `run_episode` (poll batching, latency model, rule-fallback classification, the real tracker), `build-stock` |
| `scripts/phase13c/stock_model.json` | `cdp-sim-stock-v1`: Cowrie 3.1.5's command table and 19 static outputs (read as text from the pinned source), 16 lab outputs, 10 declared stand-ins, stock files and directories |
| `scripts/phase13c/persona_runner.py` | `run` and `map`; pty `ssh -tt`; prompt detection; `/proc` source port; pacer; join to Cowrie; guard records (read-only); fidelity schedules through the extension |
| `scripts/phase13c/fidelity.py` | `plan`, `sim`, `live`, `compare` |
| `scripts/phase13c/analysis.py` | Paired bootstrap, per-family summaries, forced and unforced collapse, component shares |
| `scripts/phase13c/train.py` | `t0` (and `--check`), `t1`, `heldout` (runs once), `bundle` |
| `ai_core/adaptive/agent.py`, `reward.py` | Reward v2 (D-319): `REWARD_VERSION` `cdp-adaptive-reward-v2`; engagement without `download_simulated`; novelty weight 0.8 |
| `scripts/phase13c/warmstart.py` | The approved warm start (D-321): bundle Q-values, visit counts capped at 20, live configuration `2f236868…`, update counter 0; writes `qtable.json` and a provenance record |
| `tests/unit/test_phase13c_*.py` | 55 test functions, 75 collected cases with parametrization (§6) |
| Evidence | `phase11v2_state_gate_sim.json`, `phase12v2_calibration.json`, `phase13c_t1.json`, `phase13c_heldout.json`, `phase13c_fidelity_plan.json` |
| Docs | `DECISIONS.md` D-310 to D-321; `RL_ADAPTIVE_AGENT.md` §2 and §5; `PHASE13C_ACCEPTANCE_PLAN.md` (approved at OT-14, D-321); `OWNER_TASKS.md` OT-12 and OT-14; addenda to `PHASE11_V2_REPORT.md` and `PHASE12_V2_REPORT.md` |

## 3. T0 [SIM]: the state gate and the reward calibration

**Setup:** 700 validation personas under each of ten policies: Random, Static-A, the eight static profiles and `cdp-rule-v2`. The criteria were fixed in `train.py` before the first run (D-314). The evidence is deterministic, and `train.py t0 --check` reproduces it.

**State gate (OI-R1, D-318), `phase11v2_state_gate_sim.json`:**
- **Random policy:** 4,935 decisions (7.05 per session) reaching 124 states. Across all policies, 133 states. Every value of every feature is visited.
- **Forecast for 1,500 live sessions:**
  - 83 states expected to get at least 10 visits, 61 at least 30;
  - 98.2 % of decisions fall in states expected to get at least 10 visits (criterion 90 %).
- **Result:** frozen unchanged.

**Reward calibration (OI-R2, D-319), `phase12v2_calibration.json`:**

| Run | Reward and values | C1 (no component above 70 %) | C2 (no collapse under random) | C3 (no gain on controls) |
|---|---|---|---|---|
| 1 | v1, provisional | Per family FAIL: novelty 0.81 (P2), 0.75 (P4), 0.93 (P6), 0.75 (P7) | Pass | FAIL: always-B +0.81 (P2), +1.04 (P7) |
| 2 | v1 without `download_simulated` (exploration) | — | — | Worst +0.21 |
| 3 | v1, novelty 1.0/0.8/0.7/0.6 | Pooled 0.73/0.68/0.65/0.62; P6 ≥ 0.89 always | — | — |
| **4 (frozen)** | **v2, novelty 0.8** | **Pooled 0.694, pass** (per family above 0.70: P2, P4, P6, P7, diagnostic) | **Pass:** unforced largest share 0.124, entropy 3.15 bits; forced No-op share 0.62 | **Pass:** worst +0.207 (static D and rule-v2 on P2) |

Run 4 uses configuration SHA-256 `985bd78c…`, with bounds −3.0 ≤ r ≤ +8.9 per window and at most 41 per session.

The owner chose both changes on 2026-11-22: "Reward v2" and "Pooled, novelty 0.8".

Mean validation return of each T0 policy under the frozen reward (all [SIM]):

| Policy | Mean |
|---|---|
| `cdp-rule-v2` | 7.43 |
| Static D | 7.21 |
| Static E | 6.45 |
| Static B | 6.28 |
| Static-A | 6.02 |
| Random | 5.87 |
| Static G | 5.89 |
| Static F | 5.81 |
| SAFE | 5.72 |
| Static C | 4.98 |

Each static profile helps the family it was built for:
- B for droppers: P1 10.2 vs 7.1 under Static-A;
- D for harvesters: P3 12.4 vs 3.2;
- E for operators: P4 10.6 vs 6.5.

Profile C drives the cautious operator away: P5 2.6 vs 8.4.

## 4. T1 [SIM]: pre-training, the held-out evaluation and the bundle

**Protocol (D-317):** fixed before the held-out run and not changed after the validation curves were seen.
- Five agent seeds, each trained for 30,000 episodes on its own training personas.
- ε from 1.0 to 0.05.
- A curve point every 1,500 episodes on 280 validation personas.

**Learning curves** (`phase13c_t1.json`):
- Every seed rises from 5.9–6.4 to 7.1–7.3 and plateaus after about 6,000 episodes.
- Validation baselines: Random 5.90, Static-A 6.06, `cdp-rule-v2` 7.47.
- Candidate: seed 2, the best final validation return.

**Held-out evaluation, run once** (`phase13c_heldout.json`, 1,400 held-out personas, paired bootstrap):

| Comparison | Mean difference | 95 % CI | One-sided 95 % lower bound |
|---|---|---|---|
| Candidate (7.94) vs Random (6.60) | +1.34 | [1.22, 1.46] | 1.24 |
| Candidate vs Static-A (6.68) | +1.26 | [1.17, 1.34] | 1.18 |
| Candidate vs `cdp-rule-v2` (8.43), reported, not gated | −0.49 | [−0.67, −0.30] | −0.65 |

- **AC13C-5: met [SIM].** All five seeds meet it, with differences between +1.13 and +1.34.
- **Per family vs the rule:**
  - ahead on P1 (+3.1), P5 (+2.7), P6 (+0.4) and P7 (+0.4);
  - behind on P2 (−0.7), P3 (−4.9) and P4 (−5.4).
- **On the controls** it gains nothing over Static-A: P2 −0.25, P7 −0.04.

**Why the agent trails the rule on harvesters and operators.** The opening decision is the same state for every session, because nothing has happened yet. The greedy table picks No-op there (140 of 140 validation sessions) and switches later, mostly to B, D or F, once the stage shows what is going on.
- Decoys and breadcrumbs pay only if they are in place before the commands that find them.
- The switch limit (2 commands and 5 s) delays every change.

This finding goes into T2's design (acceptance plan §10). It is not a defect in the learner.

**Collapse of the greedy candidate:** the largest share among unforced decisions is 0.87 (mostly No-op). This is flagged under the plan's 0.40 diagnostic: the policy does nothing until the state is informative.

**Bundle:** `artifacts/rl/cdp-adaptive-bundle-v1-20261122-46792148dfd5/`.
- `qtable.json` SHA-256 `46792148dfd51577…`; 151 states; 213,737 updates.
- The manifest records the versions, the configuration, the persona set, seeds and episodes, and the hash of every code file.
- `validate_bundle` passes.
- It becomes the Phase 19 candidate only after T2 (AC13C-8).

## 5. Acceptance criteria (spec §9), interim

| AC | Status | Evidence or what remains |
|---|---|---|
| AC13C-1 persona library frozen, owner-reviewed, with controls | **Met** | Owner approved at OT-14, 2026-11-22: "Approve, cap 20" (D-321). `cdp-personas-v2` frozen at SHA-256 `ee61598c…`, with P2/P7 controls and P5 deception-averse (D-311) |
| AC13C-2 runner verified (1:1 mapping, pacing, consistency) | **Partly** [IMPL] | Fake-driver tests pass: 1:1 mapping, pacing at most 20 per minute, no secret in any output. The live check is pending |
| AC13C-3 fidelity gate | **Pending** (live) | Plan and simulator half ready; stock rebuild first (plan §1) |
| AC13C-4 RQ1 effects with CIs [LAB] | **Pending** (T3) | — |
| AC13C-5 RQ2 [SIM] | **Met [SIM]** | §4; rule-v2 comparison reported |
| AC13C-6 live loop safe over T2 | **Pending** (T2) | Checks and stop rules in plan §8 |
| AC13C-7 RQ3 live learning curve | **Pending** (T2) | Criterion in plan §7.4 |
| AC13C-8 provenance; T1 reproducible from a clean checkout | **Partly** | Manifests, code hashes and seeds recorded. The clean-checkout reproduction needs the commit (OT-01) |
| AC13C-9 D-150 suites green, D-227 control, no TEST data | §6 | — |
| AC13C-10 this report with labels and a verdict | Interim | Final at the end of session 6 |

## 6. Tests actually run

D-150 form, run with `scripts/regression_v2.py --venv-root ~/projects/Main-Repo` from the worktree. The worktree's `models/models/` holds symlinks to the real checkpoint and tokenizer only. Raw output is in the git-ignored `reports/regression_v2/phase13c-sim/`.

| Suite | Passed | Skipped | Failed / errors | Blocked opens |
|---|---|---|---|---|
| `.venv` | 2,291 | 57 (torch, numpy, jsonschema and lab data absent by design) | 0 / 0 | 0 |
| `.venv-ml` | 2,409 | 3 | 0 / 0 | 0 |

- **D-227 control:** passed. The seven controlled paths are identical to `3d2ec71`, there is no unexpected untracked input, and the model SHA-256 matches its pin. `summary.json` has `"ok": true`.
- **Phase 13C tests:** 71 collected cases in four files at that run; all pass in both venvs, and the runner is tested with fakes only. The warm-start tests (4 more, five files in all) were added after OT-14; see §11.
- **Changed Phase 11/12 v2 tests** (reward v2): `test_adaptive_reward.py`, `test_adaptive_store.py` and the interface double `tests/adaptive_fakes.py`. They are green in both suites.
- **An earlier run failed** one Phase 9 router test because of the logging defect in §7 item 8. That run was stopped, the defect fixed, and a test added. The table above is the run on the final tree.
- **Other checks:**
  - `python3 -m compileall -q ai_core controller safety_guard scripts tests` is clean;
  - `train.py t0 --check` reproduces the T0 evidence byte for byte;
  - T1 was reproduced with identical Q-tables (D-320).

## 7. Decisions, conflicts and interpretations (none chosen silently)

1. **Decision range.** The brief named D-290 to D-309, which belongs to Phase 14 (D-290 to D-293 used). The owner assigned D-310 to D-329.
2. **Reward C3 vs the reward contract.** Phase 12 v2 §4 ("controls produce zero expected advantage") conflicted with the contract's accepted engagement bias. Measured, then put to the owner, who chose reward v2 (D-319).
3. **Reward C1 per family.** It cannot be met: P6 can only earn novelty. The owner chose the pooled reading with novelty 0.8 (D-319). The pooled margin is narrow (0.694 against 0.70).
4. **Marker commands.** The Phase 13 lab driver types `echo <marker>` after each command. Cowrie would log that as a command and the agent would count it, so the runner detects prompts instead (D-313).
5. **AC11v2-5's file name.** `phase11v2_state_gate.json` holds D-254's interim evidence and is unchanged. The simulator gate is in `phase11v2_state_gate_sim.json` (D-318).
6. **Merge note.** `phase15-v2-live-loop` imports `REWARD_VERSION` and the default configuration. After it merges with this branch, its tests that pin v1 or the old configuration need the same update. A table saved under v1 is refused by design.
7. **The lab login is `*`.** The lab transcripts show it (`id`, `crontab -l`), and the simulator uses the same account.
8. **A defect found by the first regression run.** `sim.py` set the classifier logger to ERROR for the whole process, which hid log records from a Phase 9 router test. It was fixed to restore the level (pinned by a test). T0 and T1 were rerun with identical results and identical Q-tables; only the `sim.py` hash in the provenance changed. The held-out evaluation was not repeated: it evaluated the same table (D-320).

## 8. Not done, and why

- **Every live run:**
  - the stock rebuild;
  - the fidelity gate's live half;
  - T3 and T2.

  They belong to session 6 and need OT-12 and OT-14 (and OT-10 and OT-11).
- **Ten `declared:` stock entries.** They are stand-ins until the runner's Profile A transcripts replace them (plan §1, step 1).
- **No T1 hyperparameter search.** The declared configuration was kept, so that the held-out result is not tuned.

## 9. Risks for the owner

- **Fidelity.** The stock model has gaps (declared entries; for example, whether `df` resolves to a static file or to "Exec format error"). Families whose reactions depend on stock answers may fail the gate. One fix round is allowed (plan §5).
- **Circularity.** The personas are our programs, and the agent learns their reaction rules. The held-out ranges and the controls limit this but cannot remove it.
- **Opening state.** The agent cannot tailor the first profile to the attacker (§4), so live learning may stay below the rule.
- **Masking.** Under random exploration, 62 % of decisions offer only No-op (switch limit), so live exploration is slower than it looks.
- **Burst bots** see deception late (L15-8), which the simulator models through its timing.

## 10. Owner tasks

- **OT-14: done** (2026-11-22, "Approve, cap 20", D-321). The plan is binding at SHA-256 `53e6688e…` and is not edited again; any change is a dated deviation.
- **OT-12: decided** (2026-11-22, "VM by Claude, plus Kali", D-322). Claude runs from the VM after your go-ahead for each run; you run the Kali probes and containment checks after OT-10.
- **OT-16: decided** (2026-11-22, "yes", D-323): TRAIN-split sequences may seed personas, TEST never. The owner then chose "keep v2 frozen" for Phase 13C (D-324).
- **OT-01:** the owner allowed the commit (2026-11-22). The branch is committed and not pushed.

## 11. Addendum, 2026-11-22: OT-14 approval and the warm start

- **OT-14:** the owner approved with "Approve, cap 20" (D-321).
  - The approval covers the plan at SHA-256 `53e6688ebac3…` and the persona library at `ee61598ca5de…`; both were checked unchanged when the approval was recorded.
  - The plan is now binding and is not edited again; a change is a dated deviation.
  - AC13C-1 is met.
- **Warm start** (plan §7.1–§7.2): `scripts/phase13c/warmstart.py` [IMPL].
  - It validates the bundle, copies its Q-values, caps every visit count at 20 (309 of the counts were higher), and sets the live configuration (SHA-256 `2f2368680b09…`) with the update counter at 0, so live ε starts at 0.2.
  - The resulting table (`reports/phase13c/warmstart/qtable.json`, git-ignored) is deterministic: SHA-256 `84faf1f946de…`, 151 states.
  - Installing it as `$STATE_DIR/adaptive/qtable.json` is a live step in session 6.
- **Tests:** four new warm-start tests, which bring the Phase 13C tests to 75 collected cases in five files. Full D-150 run on the final tree (`reports/regression_v2/phase13c-ot14/`):
  - `.venv`: 2,295 passed, 57 skipped;
  - `.venv-ml`: 2,413 passed, 3 skipped;
  - 0 failures, 0 errors, 0 blocked opens; the D-227 control passes.
- **Decided afterwards:** OT-12 (D-322: VM by Claude with a go-ahead per run, plus Kali by the owner) and OT-16 (D-323, yes).
- **Already done on `phase15-v2-live-loop`:** OT-11 (L15-1 to L15-8, D-289).
- **Partly done:** OT-10 run 3, recorded on that branch (`phase14_lab.json`, 2026-11-22).
  - L14-1 to L14-6, L14-7-before, L14-8 and `finish` passed.
  - `l14-7-after` produced no result: the helper captures the output of `sudo deploy/reboot_check.sh`, and the script stopped after its executor checks.
  - The executor's audit log (`/var/log/cdp-firewall/executor.jsonl`) shows the persisted Kali block restored at the reboot (15:59:35 UTC, `restored` [10.77.10.20], `missing` []) [LAB].
  - L14-7 has to be redone in order; `l14-8` and `finish` unblocked Kali before `l14-7-after` could check it.
  - Kali-originated runs wait for it.
- **T2 needs** this branch merged with `phase15-v2-live-loop` and the images rebuilt.

## 12. Verdict (interim)

The simulator side is complete and tested:
- T0 froze the state and the reward;
- T1 met its held-out criterion [SIM];
- the candidate bundle and the draft acceptance plan exist.

The phase's acceptance criteria need the live fidelity gate, T3 and T2, which have not run.

BLOCKED
