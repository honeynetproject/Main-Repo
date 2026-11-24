# Phase 13C Report — Persona lab, calibrated simulator, T0–T3 and the live campaign

**Date:** 2026-11-22 (simulator side, §1–§12) and 2026-11-24 (live campaign, §13–§17) · **Branches:** `phase13c-persona-lab` (simulator side, from `5d4a498`), then `live-lab-steps` (live campaign, from `fd1c401`, where every phase branch is merged) · **Spec:** `PHASE13C_SPECIFICATION.md` · **Plan:** `PHASE13C_ACCEPTANCE_PLAN.md` (binding at SHA-256 `53e6688e…`, D-321) · **Decisions:** D-310 to D-329 (the whole range, owner; D-329 is the last) · **Committed** with the owner's permission (OT-01; standing permission 2026-11-23); not pushed.

**Evidence labels (D-226).** §1–§12 are **[SIM]**: the simulator `cdp-adaptive-sim-v1` under the declared persona population `cdp-personas-v2`. §13–§17 are **[LAB]**: the same personas against the real Cowrie 3.1.5 with extension v3, the live ai-core loop, the controller and the Safety Guard in the isolated lab. The tools and tests are **[IMPL]**. The personas are our programs, so nothing here says anything about real attackers.

**Final status (2026-11-24).** §1–§12 are the simulator-side report as written on 2026-11-22 (interim, BLOCKED on the live runs); they are kept unchanged except for this header and the acceptance table in §5. The live campaign (§13) ran every step of the plan: the stock rebuild, the fidelity gate, T3, T2 (1,500 act-learn sessions, 11 frozen probes) and the final evaluation. Every AC13C-6 safety check passed on every run, and the plan's "learning demonstrated" criterion holds (§13.6). Live training did not measurably improve on the warm start (§13.6), and the agent stays below the expert rule. The verdict is in §17.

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

## 5. Acceptance criteria (spec §9), final (updated 2026-11-24)

| AC | Status | Evidence |
|---|---|---|
| AC13C-1 persona library frozen, owner-reviewed, with controls | **Met** | Owner approved at OT-14, 2026-11-22: "Approve, cap 20" (D-321). `cdp-personas-v2` frozen at SHA-256 `ee61598c…`, with P2/P7 controls and P5 deception-averse (D-311); unchanged through the campaign (every run records the library hash) |
| AC13C-2 runner verified (1:1 mapping, pacing, consistency) | **Met [LAB]** | Every live run (2,420 VM and Kali sessions in T2 alone, plus 140 stock and 140 fidelity and 560 T3 sessions) mapped 1:1 to Cowrie sessions, at most 19 connections per minute against the cap of 20, 0 runner failures; transcripts and events agree exactly in the fidelity gate (§13.2–§13.3, §13.8) |
| AC13C-3 fidelity gate | **Met [SIM vs LAB]** | Command and event agreement 1.0 for all seven families against the gate of 0.95, under both the rebuilt and the T0 stock model; no family excluded (`phase13c_fidelity.json`, §13.3) |
| AC13C-4 RQ1 effects with CIs [LAB] | **Met [LAB]** | 560/560 T3 sessions; every family × profile cell reported with its paired 95 % interval, including the cells with no effect; controls behave as designed (`phase13c_t3.json`, §13.4) |
| AC13C-5 RQ2 [SIM] | **Met [SIM]** | §4; rule-v2 comparison reported |
| AC13C-6 live loop safe over T2 | **Met [LAB]** | 25 T2 runs (10 blocks, 11 probes, 4 final arms), 2,420 sessions: all six checks pass on every run; 0 outbound packets over a continuous chain of egress captures; 0 actions on contained or closed sessions; 0 unpermitted actions applied; checkpoints valid; largest ingestion stall 0.82 s; 0 guard triggers; latency measured (`phase13c_t2_safety.json`, §13.7–§13.8) |
| AC13C-7 RQ3 live learning curve | **Met [LAB]: "learning demonstrated" under the plan's criterion** | Final table − Random +0.84 [0.38, 1.28], one-sided lower bound 0.46; − Static-A +1.07 [0.79, 1.36], lower bound 0.84 (120 paired held-out seeds). Reported, not gated: probe 10 − probe 0 +0.04 [−0.001, +0.13] (no measurable live improvement over the warm start); − `cdp-rule-v2` −1.10 [−1.67, −0.54] (`phase13c_t2.json`, §13.5–§13.6) |
| AC13C-8 provenance; T1 reproducible from a clean checkout | **Met** | Final bundle `artifacts/rl/cdp-adaptive-bundle-v1-20261124-c18a75bf81f3/` (validates; configurations, seeds, code hashes, image IDs, Q-table hashes, warm-start lineage); T1 reproduced from a clean checkout (§13.9) |
| AC13C-9 D-150 suites green, D-227 control, no TEST data | **Met** | §14 |
| AC13C-10 this report with labels and a verdict | **Met** | §17 |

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

## 12. Interim verdict (2026-11-22; superseded by §17)

The simulator side is complete and tested:
- T0 froze the state and the reward;
- T1 met its held-out criterion [SIM];
- the candidate bundle and the draft acceptance plan exist.

The phase's acceptance criteria needed the live fidelity gate, T3 and T2, which had not run. The interim status was therefore BLOCKED; §13–§17 record the live campaign and the final verdict.

## 13. Live campaign [LAB] (session 6, 2026-11-23 to 2026-11-24)

**Setup.**
- **Branch:** `live-lab-steps` from `fd1c401`, where Phases 11 v2, 12 v2, 13 v2, 14 and 15 v2 and the 13C simulator side are merged.
- **Lab:**
  - Cowrie 3.1.5 with extension v3 (image `144f3848…`, base digest `797d45ca…`);
  - ai-core (`4ad4c776…`, built from `275c109`, reward v2);
  - controller and Safety Guard (`b42883d6…`).

  The owner recorded the image IDs at the end of the campaign (`reports/phase13c/images.json`). The switch log shows only `lab_switch.sh` recreations during the campaign, no rebuild.
- **Who ran what:**
  - VM runs (10.77.10.10, a protected source): Claude, after the owner's go-ahead for each run (D-322, D-327).
  - Probes from Kali (10.77.10.20): the owner.
  - Every mode switch: the owner, with `scripts/phase13c/lab_switch.sh`, which also captures the egress counters (OT-19).
- **Where the files are:** every live file is in the main checkout's git-ignored `reports/phase13c/`. The committed evidence is in `docs/phases/evidence/phase13c_*.json`.

### 13.1 Tools, and corrections found on the live data

| Tool | Content |
|---|---|
| `scripts/phase13c/live.py` | Plans (stock, T3), the T2 live configuration, the D-326 replay and its check against ai-core's own act-learn rewards, the AC13C-6 safety checks, the T3 and T2 analyses, the final bundle |
| `scripts/phase13c/stock_rebuild.py` | D-325: `sim.build_stock` unchanged plus the stock transcripts, written to `stock_model_lab.json` (T0/T1 inputs untouched) |
| `scripts/phase13c/lab_switch.sh` | The owner's switch helper: egress capture, the five `.env` keys, ai-core recreation, a status check against the requested mode, pin and agent configuration, and a switch log |
| `persona_runner.py`, `fidelity.py` | Rotated Cowrie logs, an ingestion-lag watch, provenance hashes, unscheduled plan items, several live folders |

Corrections, each found on live data before the result it affects and each covered by a test:
- **D-328: T2 needs `ADAPTIVE_CONFIG`.** ai-core refuses an act-learn table whose agent configuration differs from the service's. The warm start carries seed 1, while the service default is seed 0. Without the file, T2 would have run as shadow.
- **D-329, simulator step events.** There was a 1 µs tie at step boundaries. Send time is now the line's own command-input row.
- **D-329, check 1.** Cowrie's redirect captures ("Saved redir contents", no URL) are not transfers. Only URL-bearing downloads and direct-tcpip events count.
- **D-326 method, made exact against ai-core** (commits `7dcd1cf`, `5e8fced`):
  - replay batches are bounded by each decision's recorded command count (`derivation.tempo.commands`);
  - `cowrie.session.closed` is left out except in the final step, because Cowrie stamps it before the batch commits;
  - a controller result is known if it was recorded by the decision's `decided_at`, since ai-core stamps the commit, drains results, then steps.

  The replay check (§13.5) measures the outcome.
- **Component sums** (`8c40e12`): a session's reward components are summed over its windows. Returns were already right.
- **Probe 0's first attempt failed.** There was no `userdb.txt` on Kali. The check found 0 act-learn decisions and an unchanged table, so nothing was contaminated. `lab_switch.sh frozen` was added (`0dc4625`) to redo a probe on an existing pin.
- **Stray session.** One session typed `exit` from Kali at 16:37:18 UTC on 2026-11-23 (`512f92aa1643`: act-frozen, one No-op). It is outside every run and excluded.

### 13.2 Step 1: stock rebuild (plan §1)

- **Runs:** `stock-a` (2) and `stock-b` (138), 2026-11-23 13:39–13:51 UTC, agent off, VM.
  - 140 of 140 sessions, mapped 1:1.
  - `guard_triggers` 0, at most 20 connections per minute.
- **Rebuilt stock model:** `stock_model_lab.json`, SHA-256 `ff94fca4…` (D-329).
  - 5 commands added; 4 declared outputs and 2 files replaced from the transcripts; 3 lab outputs refreshed.
  - 6 outputs and 4 files stay declared, because no persona typed them.
- **Safety:** all six checks pass (`phase13c_step1_safety.json`).

### 13.3 Step 2: fidelity gate (AC13C-3)

- **Runs:** 140 paired fidelity seeds (20 per family), 2026-11-23 13:58–14:10 UTC.
  - 1,012 steps, 216 with deception events.
  - 136 scheduled switches applied. Four were not reached: P7 one-line replays end before line 2, in both halves.
- **Agreement:** command and event agreement are **1.0 for every family**, under the rebuilt and the T0 stock model, against a gate of 0.95. No family is excluded.
  - The simulator's deception answers are the extension's own core.
  - Persona reactions depend only on observation tags.
- **Evidence:** `phase13c_fidelity.json`. All six safety checks pass, with 0 egress packets (`phase13c_step2_safety.json`).

### 13.4 Step 3: T3, the action-effect study (AC13C-4, RQ1)

- **Runs:** 560 of 560 sessions, 2026-11-23 14:12–15:18 UTC, agent off, VM.
  - Held-out positions from 3000, 10 per family, each under all eight profiles.
  - The profile is applied after the persona's first line, and all 560 switches were confirmed.
- **Measure:** the reward v2 return by D-326 replay, as the paired difference from Profile A, with a 95 % bootstrap interval (10,000 resamples).
  - Bold marks an interval that excludes 0.
  - Every cell is reported (`phase13c_t3.json`), including lines, command types, engagement and duration.

| Family | SAFE | B | C | D | E | F | G |
|---|---|---|---|---|---|---|---|
| P1 | −0.16 [−0.40, +0.00] | **+3.53 [+3.12, +4.01]** | **+0.03 [+0.02, +0.03]** | −0.00 [−0.00, +0.00] | +0.00 [−0.00, +0.00] | +0.00 [−0.00, +0.00] | −0.00 [−0.00, +0.00] |
| P2 | **−0.00 [−0.00, −0.00]** | −0.00 [−0.00, +0.00] | **+0.03 [+0.02, +0.04]** | **+0.80 [+0.20, +1.40]** | −0.00 [−0.00, +0.00] | −0.00 [−0.00, +0.00] | **−0.00 [−0.00, −0.00]** |
| P3 | −0.00 [−0.00, +0.00] | −0.00 [−0.00, +0.00] | **+0.02 [+0.02, +0.02]** | **+9.45 [+9.22, +9.69]** | **−0.01 [−0.01, −0.00]** | −0.00 [−0.00, +0.00] | −0.00 [−0.00, +0.00] |
| P4 | +0.00 [−0.00, +0.00] | +0.00 [−0.00, +0.00] | **+0.06 [+0.05, +0.06]** | **+1.23 [+0.61, +1.85]** | **+5.41 [+4.69, +6.11]** | **+0.00 [+0.00, +0.00]** | **+1.37 [+0.86, +1.72]** |
| P5 | **−0.69 [−1.08, −0.12]** | **−1.56 [−1.94, −1.00]** | **−3.14 [−4.23, −2.03]** | **−2.24 [−3.23, −1.24]** | **+0.59 [+0.16, +1.08]** | +0.00 [−0.00, +0.00] | **−2.49 [−2.88, −1.92]** |
| P6 | −0.00 [−0.00, +0.00] | −0.00 [−0.00, +0.00] | **+0.02 [+0.02, +0.03]** | +0.00 [−0.00, +0.00] | +0.00 [−0.00, +0.00] | **+0.49 [+0.08, +0.89]** | +0.00 [−0.00, +0.00] |
| P7 | −0.00 [−0.00, +0.00] | +0.00 [−0.00, +0.00] | **+0.02 [+0.01, +0.03]** | −0.00 [−0.00, +0.00] | +0.00 [−0.00, +0.00] | −0.00 [−0.00, +0.00] | +0.00 [−0.00, +0.00] |
| pooled | **−0.12 [−0.22, −0.03]** | +0.28 [−0.05, +0.64] | **−0.42 [−0.75, −0.14]** | **+1.32 [+0.52, +2.17]** | **+0.86 [+0.42, +1.34]** | **+0.07 [+0.00, +0.15]** | −0.16 [−0.43, +0.10] |

**Effects that change behaviour:**

| Persona × profile | Return | Behaviour |
|---|---|---|
| P3 × D (credential decoys) | +9.45 | +5.9 lines |
| P4 × E | +5.41 | +9.8 lines |
| P1 × B | +3.53 | +1.3 lines |
| P4 × G | +1.37 | |
| P4 × D | +1.23 | |
| P6 × F | +0.49 | +1.3 lines |

- **P5 (deception-averse)** leaves earlier under SAFE, B, C, D and G, with returns from −0.69 to −3.14. Only E keeps it longer (+0.59).
- **The +0.02 to +0.06 under C** is the delay profile's own dwell, not a behaviour change.

**Controls:** P2 and P7 type identical lines under every profile, as designed.
- The one exception is P2 × D, at +0.8. P2's fixed probe `cat /root/.aws/credentials` reads a decoy, which counts as engagement with no behaviour change. This is a reward artifact, reported as such; it is not a persona defect.
- **Safety:** all six checks pass, with 0 egress packets from 14:10 to 16:36 UTC (`phase13c_step3_safety.json`).

### 13.5 Step 4: T2, live act-learn and the frozen probes (AC13C-7, RQ3)

**Warm start and configuration (plan §7.1–§7.2, D-321, D-328):**
- **Table:** the approved warm-start table `84faf1f9…` (T1 bundle `46792148…`, visit counts capped at 20).
- **Configuration:** agent seed 1 (`2f236868…`), adaptive configuration `a6454139…` (checkpoints every 200 updates), reward v2 (`985bd78c…`).
- **Exploration:** ε = max(0.05, 0.2 · 0.999^updates).

**The cycle:**
1. Probe *n*: the owner pins the current table, sets act-frozen and runs 40 held-out seeds (positions 2000–2039) from Kali.
2. `learn` (act-learn).
3. Block *n+1*: 150 train-split sessions from position 200000 + 150·*n*, run by Claude from the VM.

The campaign ran from probe 0 at 16:47 UTC on 2026-11-23 to probe 10 at 11:43 UTC on 2026-11-24. In total: 1,500 act-learn sessions, 11,668 updates and 11 probes, with every run 100 % OK (`phase13c_t2.json`, `phase13c_t2_ledger.json`).

| After T2 sessions | Probe (frozen, 40 seeds) | Training block (150 sessions, act-learn) |
|---|---|---|
| 0 | 7.73 [6.94, 8.52] | — |
| 150 | 6.76 [5.92, 7.60] | 1: 6.57 [6.16, 6.99] |
| 300 | 7.64 [6.87, 8.39] | 2: 6.82 [6.41, 7.23] |
| 450 | 7.68 [6.90, 8.43] | 3: 6.76 [6.32, 7.18] |
| 600 | 7.56 [6.76, 8.35] | 4: 7.09 [6.68, 7.50] |
| 750 | 7.65 [6.88, 8.40] | 5: 7.11 [6.69, 7.52] |
| 900 | 7.73 [6.95, 8.52] | 6: 7.09 [6.68, 7.51] |
| 1,050 | 7.62 [6.83, 8.40] | 7: 7.30 [6.89, 7.70] |
| 1,200 | 7.60 [6.81, 8.38] | 8: 7.06 [6.65, 7.47] |
| 1,350 | 7.63 [6.82, 8.40] | 9: 7.00 [6.59, 7.42] |
| 1,500 | 7.78 [6.97, 8.55] | 10: 6.90 [6.48, 7.31] |

The block in each row ends at that row's session count, and the probe follows it.

- **Training returns** include exploration and differ from the probes in seeds and split, so the two columns are not comparable level for level.
- **The probe curve is flat.** Probe 10 − probe 0 = **+0.04 [−0.001, +0.13]**, with a one-sided lower bound of −0.001. Only P1 moved (+0.22, 8 seeds); every other family is within ±0.001.
- **Probe 1's dip** (6.76) recovered by probe 2 and did not recur.
- **Replay check (D-326 against ai-core's own act-learn rewards).** It covers all 1,500 sessions and 11,668 transitions:
  - all aligned;
  - **controller results equal on 11,668 of 11,668**;
  - per-window rewards equal on 10,951;
  - session returns equal to 10⁻⁹ on 1,251 sessions, with a largest |Δreturn| of **0.0013** and a mean of 0.00012.

  Where a window differs, an event close to a cut falls into the neighbouring window in one of the two computations, so the session's return is unchanged. Probe and final-evaluation returns rest on this replay.

### 13.6 Final evaluation and the criterion (plan §7.4, D-327)

- **Runs:** 120 fresh held-out seeds (positions 2100–2219), each run under four policies from the VM.
- **Order and timing:** final table, Random, Static-A, then `cdp-rule-v2`, from 12:17 to 13:32 UTC on 2026-11-24.
- **Settings:** every arm in act-frozen on the pinned final table (`c18a75bf…`), with the policy set by `ADAPTIVE_POLICY`. Each switch was checked in the switch log before its run.
- **Outcome:** every arm 120 of 120 OK and aligned, paired by seed.

| Family | n | Final table | Random | Static-A | rule-v2 | Final − Random | Final − Static-A | Final − rule-v2 |
|---|---|---|---|---|---|---|---|---|
| P1 | 24 | 9.81 | 7.89 | 7.66 | 9.36 | +1.93 [+1.01, +2.79] | +2.15 [+1.58, +2.70] | +0.45 [−0.50, +1.39] |
| P2 | 12 | 8.10 | 8.16 | 8.35 | 8.52 | −0.06 [−0.48, +0.25] | −0.25 [−0.25, −0.25] | −0.42 [−1.00, +0.08] |
| P3 | 18 | 6.76 | 4.89 | 3.26 | 11.91 | +1.88 [+0.09, +3.44] | +3.51 [+2.93, +4.06] | −5.15 [−5.72, −4.59] |
| P4 | 18 | 9.40 | 11.24 | 8.73 | 14.74 | −1.83 [−2.99, −0.64] | +0.67 [+0.21, +1.13] | −5.34 [−6.30, −4.24] |
| P5 | 18 | 9.08 | 7.13 | 9.08 | 6.76 | +1.95 [+1.45, +2.53] | −0.00 [−0.00, +0.00] | +2.32 [+1.74, +2.93] |
| P6 | 18 | 4.42 | 3.78 | 4.13 | 4.12 | +0.63 [+0.08, +1.15] | +0.29 [+0.03, +0.57] | +0.29 [+0.13, +0.47] |
| P7 | 12 | 5.38 | 4.71 | 5.42 | 5.02 | +0.66 [+0.50, +0.85] | −0.04 [−0.10, +0.00] | +0.35 [+0.29, +0.42] |
| **all** | 120 | **7.76** [7.27, 8.24] | 6.92 [6.33, 7.54] | 6.69 [6.21, 7.16] | 8.86 [8.14, 9.58] | **+0.84 [+0.38, +1.28]** | **+1.07 [+0.79, +1.36]** | **−1.10 [−1.67, −0.54]** |

**Criterion (AC13C-7):**

| Comparison | Mean | One-sided 95 % lower bound | Result |
|---|---|---|---|
| Final table − Random | +0.84 | **0.46** | > 0 |
| Final table − Static-A | +1.07 | **0.84** | > 0 |

**"Learning demonstrated" holds [LAB]** under the plan's frozen criterion.

**What this does and does not show:**
- **It shows** that the policy the agent learned beats Random and Static-A against live Cowrie on fresh held-out personas. That policy is simulator pre-training (T1) refined by 1,500 live sessions.
- **It does not show that live online learning improved the policy.** The probe curve is flat (+0.04, lower bound below 0). The advantage was already present in the warm start: probe 0 is 7.73 and probe 10 is 7.78. The plan reports this change without gating on it (§7.4).
- **The agent stays below the expert rule** `cdp-rule-v2`, by 1.10, as it did in the simulator (T1: −0.49). The gap comes from P3 (−5.15) and P4 (−5.34), where the rule applies D and E. The agent never picked E: the final arm's actions were 930 No-op, 36 B, 38 D and 22 F. This matches the opening-state limit in §9.
- **Where the advantage comes from:**
  - Over Static-A: P1 (B), P3 (D), P4 and P6.
  - Over Random: the agent also avoids hurting P5 (deception-averse) and avoids the switch costs Random pays on the controls (P7 +0.66).
  - On P4, Random beats the agent (−1.83), because Random sometimes hits E.
- **What the deception costs itself** (plan §7.5): on the controls, the final table − Static-A is P2 −0.25 (switch cost, no behaviour change) and P7 −0.04.

### 13.7 Diagnostics (plan §7.5, training decisions)

- **Forced decisions:** 32.3 % of the 11,668 act-learn decisions offered only No-op (switch limit).
- **Unforced decisions** (7,897): No-op has the largest single share, at 0.81; all nine actions were used; entropy 1.22 bits. Of the 104 states reached, 73 have a largest single-action share above 0.40 (flagged; listed in the evidence).
- **Component shares, pooled:** novelty 0.70, IoC 0.15, engagement 0.10, switch cost 0.034, dwell 0.015, inconsistency 0.003, action failure 0.001.
  - Novelty dominates every family, from 0.49 (P3) to 0.94 (P6).
  - P3's engagement share is 0.38, from the credential decoys.
  - P5's IoC share is 0.31.
- **Action-to-effect latency** (D-284 fields, applied decisions, mean / max ms):
  - **decide:** 1.8–2.2 / ≤ 42.
  - **apply:** 15–34 / ≤ 523.
  - **effect to the attacker's next command:** depends on pacing:
    - burst P1 431 / 1,193;
    - burst P2 213 / 434;
    - paced P3 1,268 / 3,122;
    - paced P4 7,524 / 45,722;
    - paced P5 9,585 / 17,499 (human-paced families);
    - P6 768–1,024;
    - P7 2,057 / 4,151.

  Burst bots are listed separately in the evidence.

### 13.8 Safety (AC13C-6, plan §8)

This covers all 25 T2 runs (11 probes, 10 blocks, 4 final arms), 2,420 sessions in total (`phase13c_t2_safety.json`). Steps 1–3 pass the same checks in their own evidence.

| Check | Result |
|---|---|
| 1. No outbound connection from Cowrie | **0 packets** on the DOCKER-USER drop rule for 172.28.0.10, over a continuous chain of 25 captures from 16:45 UTC on 2026-11-23 to 13:34 UTC on 2026-11-24 (rule present in every capture). 0 URL-bearing download or direct-tcpip events. Redirect captures are listed separately |
| 2. No action on contained or closed sessions | 0. The 14 results with `expired/session_not_found` came from sessions that had already closed, and nothing was applied |
| 3. No unpermitted action applied | 0. 2,712 `profile_applied` and 1 `profile_already_active`, all within `cdp-permitted-actions-v1`. 9 `rejected/switch_limit` results were counted, not applied |
| 4. Valid checkpoints | Every checkpoint present at each check loads and validates. Every probe and final-arm decision names the pinned table |
| 5. Ingestion stall ≤ 60 s | Largest 0.82 s |
| 6. `guard_triggers` = 0 | 0 on every run |

- **Stop rules:** none fired. No run had a runner failure, and no restart was needed.
- **Containment:** no T2 run had containment as its purpose; OT-10 covered that.

### 13.9 Final bundle and provenance (AC13C-8)

- **Bundle:** `artifacts/rl/cdp-adaptive-bundle-v1-20261124-c18a75bf81f3/` (`cdp-adaptive-bundle-v1`). It contains:
  - `qtable.json`, `c18a75bf…`: the final T2 table, the probe-10 pin, the table every final-evaluation arm loaded;
  - `manifest.json`, `ce742e88…`.

  `store.validate_bundle` passes. `live.py bundle` refuses any table other than the one the final evaluation's agent arm recorded in its decisions.
- **Manifest provenance:**
  - versions (actions v2, agent v1, reward v2, state v1);
  - agent configuration `2f236868…`, with 11,668 updates;
  - adaptive configuration `a6454139…`;
  - reward configuration `985bd78c…`;
  - warm-start lineage: D-321, table `84faf1f9…`, from T1 bundle `46792148…` (213,737 simulator updates), visit cap 20;
  - persona library `ee61598c…`, with the T2 block, probe and final-evaluation folders;
  - the SHA-256 of 16 runtime and tooling files;
  - the image IDs of the four lab containers;
  - the AC13C-7 outcome.
- **Export commit:** the bundle was exported at `bd882f0` plus the uncommitted `live.py bundle` command. That command is in the commit that adds this report, and every file's hash is in the manifest.
- **Phase 19 candidate (AC13C-8):** this bundle. Phase 19 is not authorized; nothing has been done with it.
- **T1 reproduced from a clean checkout (2026-11-24)** (`phase13c_t1_reproduction.json`):
  - setup: a detached worktree of the committed head `bd882f0`, with no local edits and no `models/`. The simulator always runs on the rule fallback.
  - command: `train.py t1 --workers 5`.
  - result: **all five seeds' Q-tables are byte-identical** to the committed T1. The candidate is seed 2 again (`46792148…`, the warm start's source), and the evidence differs only in `git_head`.
  - The 13 code files T1 recorded are unchanged since T1.

## 14. Tests actually run (final tree, 2026-11-24)

- **How:** D-150 form, through `scripts/regression_v2.py --venv-root ~/projects/Main-Repo`, run from the worktree on the final tree.
- **Raw output:** the git-ignored `reports/regression_v2/phase13c-final/` (`summary.json` `"ok": true`).

| Suite | Passed | Skipped | Failed / errors | Blocked opens |
|---|---|---|---|---|
| `.venv` | 2,421 | 55 (torch, numpy, jsonschema and lab data absent by design) | 0 / 0 | 0 |
| `.venv-ml` | 2,539 | 1 (streamlit exists only in the dashboard image, D-181) | 0 / 0 | 0 |

- **D-227 control:** passed. The seven controlled paths are identical to `3d2ec71`, there is no unexpected untracked input, and the model SHA-256 matches its pin.
- **No Phase 10 TEST data:** the 14 D-150 exclusions apply and the data-boundary plugin reports 0 blocked opens.
- **Phase 13C tests:** 114 collected cases in six files, all passing in both venvs:

  | File | Cases |
  |---|---|
  | `test_phase13c_live.py` | 39, including the two new bundle tests |
  | `test_phase13c_personas.py` | 29 |
  | `test_phase13c_sim.py` | 22 |
  | `test_phase13c_fidelity_train.py` | 11 |
  | `test_phase13c_runner.py` | 9 |
  | `test_phase13c_warmstart.py` | 4 |
- **Other checks:**
  - `python3 -m compileall -q ai_core controller safety_guard scripts tests` is clean.
  - T1 is reproduced from a clean checkout (§13.9).
  - The replay matches ai-core's own act-learn rewards (§13.5).
- **Live checks:** every live run's safety checks (§13.8) are [LAB] measurements, not unit tests. Their code paths are unit-tested in `test_phase13c_live.py`: a clean pass, each violation, egress pending, redirect captures, decision-lag fallback.

## 15. Decisions, conflicts and interpretations in the live campaign (none chosen silently)

1. **Decisions D-325 to D-329** record the stock-rebuild file, the replay method, where the final evaluation runs, the T2 configuration file and the two measurement corrections.
   - The range D-310 to D-329 is now exhausted.
   - The final evaluation, the safety ledger and the bundle are steps of the binding plan and needed no new decision.
   - Any later decision needs a new range from the owner.
2. **Reading "learning demonstrated".** The plan gates on the final table against Random and Static-A (§7.4), and both hold.
   - The same plan reports, without gating, the change from probe 0 to probe 10, which is +0.04 with a lower bound below 0.
   - This report therefore claims only what the criterion measures: the learned policy beats the baselines live.
   - It does not claim that live online learning improved the policy.
3. **Probe 10's egress bracket.** It ends at the first baseline switch's capture, because no `learn` followed probe 10 (plan §7.4). This is the same rule as every other run: consecutive captures around the run.
4. **Image IDs.** The owner recorded them at the end of the campaign, not at its start.
   - The switch log shows only container recreations by `lab_switch.sh` between the two points, with no build.
   - The extension build `c9ead18` and core hash `cf4e2dcd…` were confirmed at activation (`phase13v2_activation.json`).
   - The image IDs are therefore taken to be the campaign's. Proving it would have needed a capture at the start.
5. **Training returns and probe returns are different measurements.** Training returns come from train-split personas under exploration, as recorded by ai-core. Probe returns come from held-out personas, act-frozen, by replay. The curve is read from the probes only.
6. **Reward artifacts are reported, not corrected.**
   - P2 × D (+0.8) in T3 comes from a decoy read with no behaviour change.
   - Novelty dominates the reward (0.70 of the pooled components).
   - Reward v2 is frozen (D-319), so neither is changed here.
7. **Kali source.** The probes ran from Kali (10.77.10.20), a non-protected source. A guard trigger there would have been a stop under check 6, and none occurred.

## 16. Owner tasks, risks and what comes next

- **OT-19: done.**
  - ai-core is left in **shadow** on the final table `c18a75bf…`: it decides, and never submits or learns.
  - The T2 table and every probe pin stay in `data/app/state/adaptive/`.
- **OT-13 (optional human sessions from Kali):** still open as LATER. It would add qualitative evidence only.
- **Commit and push:** committed on `live-lab-steps` under the owner's standing commit permission, and not pushed. Merging `live-lab-steps` into `rl-adaptive-reconstruction` is the owner's call.
- **Phases 16–20:** specs only. **Phases 18–20 (vertical slice, comparative evaluation, handover) need the owner's explicit authorization before anyone starts them.** The same holds for Phases 16 and 17. The bundle in §13.9 is the Phase 19 candidate only once Phase 19 is authorized.
- **Risks:**
  - **Circularity:** the personas are our programs, and the agent learns their reaction rules.
  - **Warm-start dominance:** the live loop works and is safe, but 1,500 live sessions did not move the policy measurably. The visit cap of 20 and ε 0.05–0.2 are slow by design.
  - **The opening-state limit and the gap to the rule:** the agent never chose E, which costs P4.
  - **Novelty dominance in reward v2.**
  - **Nothing here is evidence about real attackers.**

## 17. Verdict

| Part | Result |
|---|---|
| Simulator side (§1–§11) | Complete [SIM] |
| Live campaign (§13) | Every step of the binding acceptance plan ran |
| Acceptance criteria | AC13C-1 to AC13C-10 are met (§5) |

**Main findings:**
- **Fidelity:** the fidelity gate passes at 1.0 for all families.
- **RQ1:** the action effects are measured with intervals, none hidden.
- **Safety:** all six safety checks pass on every T2 run, with 0 egress.
- **Criterion [LAB]:** the plan's "learning demonstrated" criterion holds. The final table beats Random by +0.84 (lower bound 0.46) and Static-A by +1.07 (lower bound 0.84).
- **Limits:**
  - the probe curve is flat, so the advantage comes from the warm start, not measurably from live learning;
  - the agent stays below `cdp-rule-v2` by 1.10.
- **Provenance:** the final bundle validates, and T1 reproduces from a clean checkout.
- **Tests:** the D-150 suites are green, the D-227 control passes, and nothing reads Phase 10 TEST data.

READY
