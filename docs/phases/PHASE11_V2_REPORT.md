# Phase 11 v2 Report — Adaptive observation and online tabular Q-learning agent

**Date:** 2026-11-22 (addenda 2026-11-22 and 2026-11-23) · **Branch:** `phase11-v2-adaptive-agent` (base `3d2ec71`; commits `f2c3b84`, `1b69529`), integrated into `rl-adaptive-reconstruction` (`a5567f4`, `6db317a`; Phase 13C state gate merged in `16b382f`, §13) and into `phase15-v2-live-loop` (`d7ddfe4`, §15) · **Spec:** `PHASE11_V2_SPECIFICATION.md` · **Contracts:** `RL_ADAPTIVE_AGENT.md` §1–§4, §6; `DECEPTION_ACTIONS.md` §2, §5 · **Decisions:** D-250 to D-255, D-318 · **Committed, not pushed** (OT-18).

Evidence labels (D-226): §1–§11 are **[IMPL]** (implemented and unit-tested). §12 adds **[SIM]** simulator evidence for the state gate, and §15 re-checks it. Nothing here is [LAB], and nothing is claimed about learning success or about attacker behaviour.

## 1. Summary

`ai_core/adaptive/` now holds the agent the live loop will run. It covers:
- the `cdp-actions-v2` registry;
- the `cdp-adaptive-state-v1` features, encoder and derivation records;
- decision points and the permitted set P(s);
- the masked ε-greedy tabular Q-learner `cdp-adaptive-agent-v1` (it updates with the executed action);
- the per-session transition tracker, coded against the Phase 12 v2 reward interface;
- atomic, checksummed, versioned persistence with checkpoints, rollback and bundles;
- an operator CLI.

The D-227 regression entry point came first. The pinned guard was revised by route (a) (D-251). The D-150 suites are green in both venvs.

The state gate (AC11v2-5) is **PENDING**. The Phase 13C simulator does not exist. The sanitized lab capture reaches only 5 of 540 states, all RECON/SAFE. That cannot justify freezing the observation, so the phase ends **NOT READY** on that criterion alone. This does not block Phase 15 v2, which wires the code as it is under the provisional version name.

## 2. What was built

| Module | Content |
|---|---|
| `actions.py` | `cdp-actions-v2`: the same data and interface as `controller/actions_v2.py` on the Phase 13 v2 branch. IDs 0–8, profiles, families, no containment entry, no parameters |
| `state.py` | Six features, mixed radix (stage most significant), 0..539; encode, decode, validate, observation record |
| `features.py` | Stage (11 rule IDs, monotone), tempo, last reaction, engaged, profile family (confirmed profile only) and risk, from stored `events` rows. Reuses `cdp-behavior-v1` and `cdp-cmdtype-v1` by import (D-251). Derivation records hold counts, rule IDs and reason codes, never command text |
| `decision_points.py` | Opening decision and per-command-batch decisions; the switch-limit view; P(s) from the controller's published health (`mask`, `mask_when_risk_unknown`, `switch_limit`). Fail closed to {0}. No-op is always in P(s); the action that re-selects the active profile is removed (D-252) |
| `agent.py` | Sparse Q-table plus visit counts; ε-greedy over P(s) with seeded random tie-breaking; ε schedule; visit-count or constant α; γ; masked-max target; terminal target r; configuration SHA-256 |
| `tracker.py` | `step()` per touched session per committed batch, `record_result()`, `end()`. Executed-action resolution, row-order windows, terminal at close, containment or inferred timeout, the shadow/act-frozen/act-learn modes and a reward-version check (D-253) |
| `store.py` | `cdp-adaptive-qtable-v1` (atomic writes, payload checksum, version and config checks, file pin), checkpoints, rollback under a writer lock, `cdp-adaptive-bundle-v1` export and validation |
| `cli.py` | `status`, `checkpoints`, `rollback --to`, `validate-bundle`, `export` |
| `scripts/regression_v2.py` | D-227 entry point: both venvs in the D-150 form, a JUnit summary, the re-scoped byte-identity control and the model pin |
| `scripts/phase11v2/state_gate.py` | Interim state-gate evidence from the sanitized capture (deterministic; `--check`) |

`ai_core/adaptive/__init__.py` is exactly the agreed one line, so the merge with Phase 12 v2 stays clean. `reward.py` is not written here (Phase 12 v2 owns it). The tracker takes the reward as an injected module, and `tests/adaptive_fakes.py` holds an interface double that has the right shape but is not the reward.

## 3. Acceptance criteria

| AC | Result | Evidence |
|---|---|---|
| AC11v2-1 package and guards | **Met** | 170 new tests (§4); guards extended (D-251): the wiring guard exempts `adaptive`, the pin is updated, the Safety Guard test includes `ai_core.adaptive`, and `test_adaptive_boundaries.py` adds stdlib-only, allowed-imports, fresh-interpreter `sys.modules` and "only the orchestrator imports both" checks |
| AC11v2-2 valid IDs, derivation records | **Met** | Bijection over all 540 states; invalid IDs and values refused; a record for every feature, without command text (`test_adaptive_state.py`, `test_adaptive_features.py`) |
| AC11v2-3 never outside P(s), reference update, executed action | **Met** | 6,000 randomized selections stay inside P(s); No-op-only gives No-op; Bellman update equals a hand computation (masked max, visit α, terminal); applied, rejected, failed, expired and no-result-yet resolution; terminals; interleaved sessions; replay convergence |
| AC11v2-4 persistence, rollback, bundles | **Met** | Round trip; checksum, version and structure rejection; a crash during fsync or rename keeps the old table and leaves no temporary file; checkpoint, rollback, and rollback refused under the writer lock; bundle export and validation, refused on any damage; CLI end to end |
| AC11v2-5 state gate | **Not met: PENDING** | `docs/phases/evidence/phase11v2_state_gate.json` and D-254: fixture reachability only, simulator gate pending, nothing frozen |
| AC11v2-6 D-150 green, D-227 control, v1 pins | **Met** | §4. `ai_core/rl/*` and `ai_core/observations/*` are untouched (the pin test passes); the only pin change is D-251's |
| AC11v2-7 this report | **Met** | — |

## 4. Tests actually run

D-150 form, through `scripts/regression_v2.py --venv-root ~/projects/Main-Repo` from the worktree. The worktree's `models/models/` holds symlinks to the real checkpoint and tokenizer only, nothing else from `models/`.

| Run | `.venv` | `.venv-ml` | Blocked opens |
|---|---|---|---|
| Baseline: untouched export of `3d2ec71` | 1810 passed, 57 skipped, 2 failed* | 1928 passed, 3 skipped, 2 failed* | 0 / 0 |
| Phase 11 v2, final | 1982 passed, 59 skipped, 0 failed, 0 errors | 2100 passed, 5 skipped, 0 failed, 0 errors | 0 / 0 |

\* Both baseline failures, in each venv, are `test_rl_training_convergence.py` tests that read the commit hash, which a plain export (no repository) does not have. They pass in the worktree.

- **The two new skips** activate after the merges: the registry-equality test against `controller/actions_v2.py` (Phase 13 v2) and the reward-interface test against `ai_core/adaptive/reward.py` (Phase 12 v2).
- **D-227 control:** passed. No tracked difference from `3d2ec71` in the seven re-scoped paths, no unexpected untracked file, and the checkpoint SHA-256 equals the pinned `d2087f59…`. `summary.json` reports `"ok": true` with exit status 0. Raw output is in the git-ignored `reports/regression_v2/final/`.
- **Other checks:** `python3 -m compileall -q ai_core controller safety_guard scripts tests` is clean.

## 5. State gate (interim)

The sanitized Phase 5/6 capture was replayed through Phase 7 ingestion, one batch per line, into the tracker in shadow mode:
- 13 sessions, 52 decisions (13 opening, 39 command);
- **5 of 540 states visited, and 5 of 54 behaviour combinations**;
- stage RECON 52/52, risk SAFE 52/52, tempo UNKNOWN 28 and INTERACTIVE_LIKE 24, last reaction NONE 14, PROGRESSED 34 and REPEATED 4;
- no stage rule fired.

`profile_family` and `engaged` cannot vary without a controller and extension v3. The visit distribution under learning and the coverage forecast need the simulator. This is fixture reachability, **not live coverage**. Verdict **PENDING** (D-254).

## 6. Conflicts and interpretations recorded (none chosen silently)

1. **Base commit.** The instruction named `3d2ec71`, but `rl-adaptive-reconstruction` is at `afad9d0` (Phase 13 v2 on top). I followed the instruction; OT-18 covers the merge (one expected conflict, at the end of `DECISIONS.md`). Phase 13 v2 leaves every D-227 path unchanged, so the control also passes on the merged tree.
2. **"`cdp-behavior-v1` destructive set"** (contract §2) does not exist in `behavior.py`. I read it as B-RM-001 plus B-PW-001 (D-252), so any `rm` gives POST. **Owner review requested** (OT-18, item 7). **Resolved by D-255** (§10).
3. **Same-profile action.** The contract treats it as a No-op; I remove it from P(s) instead (D-252), so no Q-value that can never be updated enters the masked max.
4. **D-236 `pkg_simulated`** (Phase 13 v2) is not counted for `engaged`: I kept the contract's four events.
5. **A blank Enter** is a decision point (it is a `cowrie.command.input`) whose reaction is NONE.
6. **D-228's import list did not include `ai_core.rl`**, while the spec said "imports only". This was resolved by D-251 route (a).

## 7. Not done, and why

- **Left to Phase 15 v2:**
  - live wiring: the orchestrator, the worker queue, `adaptive_decisions`/`adaptive_transitions`/`agent_checkpoints` rows, the API;
  - holding `WriterLock` in the live writer;
  - keeping pending transitions and the RNG state across an ai-core restart (a restart drops pending transitions).
- **Left to Phase 12 v2:** the reward values (`reward.py`).
- **Left to Phase 13C:** the simulator-based state gate and the freeze of `cdp-adaptive-state-v1`.
- **Skipped on purpose (ultra-lean scope):**
  - serializing tracker state;
  - a baseline-diff mode in `regression_v2.py` (it requires green instead);
  - pip-freeze hashing (D-227 does not list it).

## 8. Risks for the owner

- **The stage feature is coarse on real bot traffic.** With the contract's rules, a typical dropper (`cd /tmp; rm -rf x; wget …`) reaches POST at its first command through `rm`. The simulator gate should check whether that leaves stage informative. *(Addressed by D-255: such a dropper is now PAYLOAD; the simulator gate still has to show that stage is informative.)*
- **The switch-limit view uses event time.** The controller counts on the extension's monotonic clock, so the two can disagree near the limit. The result is then `rejected / switch_limit`: an executed No-op with a failure penalty, never an unsafe action.
- **The reward double is not `cdp-adaptive-reward-v1`.** No reward number in this phase means anything.

## 9. Owner tasks

OT-18 (`docs/OWNER_TASKS.md`): review, commit, merge and push. The destructive-set question was answered (D-255). No sudo, Docker, network or download was needed.

## 10. Addendum, 2026-11-22: D-255 (targeted impact rule)

The owner reviewed D-250 to D-254 and chose "Adopt targeted rule". The sections above are kept as written at the verdict; this addendum records the change.

- **Change** [IMPL]: `S-PO-IMPACT` is now B-PW-001 or system-wide destruction in one command. That second part is the Phase 10 labeller's IMP-02 rule, widened for `/<dir>/*`, `-R` and split flags. The `rm` part of `S-PO-EVASION` is now `rm` of shell history or `/var/log` in the same command. B-RM-001 still makes risk RISKY but no longer moves stage.
- **Tests:** `tests/unit/test_adaptive_features.py` now has 82 tests, with the new cleanup, stray-token, destruction, evasion and risk-without-stage cases. Final D-150 run after the change: `.venv` 2009 passed, 59 skipped; `.venv-ml` 2127 passed, 5 skipped; 0 failures, 0 errors, 0 blocked opens; D-227 control OK (`reports/regression_v2/d255/`).
- **Evidence:** `phase11v2_state_gate.json` was regenerated. Only its `features.py` hash changed: the fixture has no `rm`, so its reachability numbers (5 of 540) are unchanged.
- **Acceptance criteria and verdict:** unchanged.

## 11. Verdict at first writing (2026-11-22)

Every criterion except AC11v2-5 was met with tests that were run. AC11v2-5 could not be met before the Phase 13C simulator existed, and freezing the observation on 13 benign lab sessions would have been unjustified. The verdict then was NOT READY; §12 records what changed it.

## 12. Addendum, 2026-11-22: the Phase 13C state gate (D-318) [SIM]

The sections above are kept as written. This addendum records the simulator-based state gate that AC11v2-5 waited for.

- **Evidence** [SIM]: `docs/phases/evidence/phase11v2_state_gate_sim.json`, produced by `scripts/phase13c/train.py t0`. It is deterministic, and `--check` reproduces it.
  - **Setup:** 700 validation personas of `cdp-personas-v2` in `cdp-adaptive-sim-v1`, with the unchanged tracker, under a random policy and nine other policies.
  - **Reach:** 4,935 random-policy decisions (7.05 per session) reach 124 of 540 states; all policies together reach 133. Every value of every feature is visited, and 23 of 54 behaviour combinations occur.
  - **Forecast for a 1,500-session live budget:** 83 states expected to get at least 10 visits, 61 at least 30. 98.2 % of decisions fall in states expected to get at least 10 visits (criterion 90 %, fixed before the run, D-314).
- **Decision D-318:** `cdp-adaptive-state-v1` is frozen unchanged. OI-R1 is closed. The interim file `phase11v2_state_gate.json` (D-254) is unchanged and stays the fixture evidence.
- **Code:** no `ai_core/adaptive/` state, feature or tracker file changed. `agent.py` changed only its `REWARD_VERSION` constant for Phase 12 v2's reward v2 (D-319).
- **AC11v2-5: met [SIM].** Live coverage is measured in Phase 13C T2, not assumed from the simulator.
- **AC11v2-6:** the D-150 suites on the Phase 13C tree are listed in `PHASE13C_REPORT.md` §6.

## 13. Addendum, 2026-11-22: integration into `rl-adaptive-reconstruction`

Until this merge, the READY verdict existed only on `phase13c-persona-lab`. The integration branch still ended NOT READY, because it lacked the 13C commits that hold D-318 and its evidence.

- **Merge:** `16b382f` merges `phase13c-persona-lab` (`460e31f`, `226f3f0`) into `rl-adaptive-reconstruction`, with no conflicts. The branch was at 13C's branch point (`5d4a498`), so the merged tree is byte-identical to the 13C tip.
  - The merge brings the rest of the committed 13C simulator work too: personas, runner, simulator, T0/T1 and reward v2 (D-319).
  - Phase 13C itself stays **BLOCKED** on its live runs. This merge does not change that verdict.
- **The integration branch now holds every input of this report:**
  - Phase 11 v2: `f2c3b84`, plus D-255 in `1b69529`;
  - Phase 12 v2's reward: `7ad60ac`;
  - Phase 13 v2's controller registry: `5d4a498`;
  - the 13C state gate.
- **AC11v2-6 on the merged tree** (D-150 form, `scripts/regression_v2.py`, raw output in git-ignored `reports/regression_v2/merge_13c/`):

  | | Passed | Skipped | Failures / errors | Blocked opens |
  |---|---|---|---|---|
  | `.venv` | 2295 | 57 | 0 / 0 | 0 |
  | `.venv-ml` | 2413 | 3 | 0 / 0 | 0 |

  The D-227 control passed.
- **The two tests that waited for merges now run and pass in both venvs:**
  - `test_registry_equals_the_controller_copy` (Phase 13 v2);
  - `test_the_phase12_reward_module_fits_the_tracker_interface` (Phase 12 v2).
- **State-gate evidence reproduced on the merged tree:**
  - `scripts/phase11v2/state_gate.py --check` reports "evidence matches" (fixture, D-254);
  - `scripts/phase13c/train.py t0 --check` reports "evidence matches" (simulator, D-318; 53 s in `.venv`, where the router runs on its rule fallback).
- **Not on the integration branch yet:** Phase 14 (`phase14-ot10-reboot-fix`) and Phase 15 v2 (`phase15-v2-live-loop`). The live wiring of this package is therefore not part of this tree.
- **Branch copies:** the copy of this report on `phase11-v2-adaptive-agent` predates 13C and still ends NOT READY. This copy on `rl-adaptive-reconstruction` is authoritative.

## 14. Verdict on `rl-adaptive-reconstruction` (2026-11-22)

All criteria were met with tests that were run, on the integration branch `rl-adaptive-reconstruction` (§13). The state gate was met on simulator evidence [SIM], as the specification allows. §15 brings this package and its evidence together with the live wiring.

## 15. Addendum, 2026-11-23: integration into `phase15-v2-live-loop` (`d7ddfe4`)

§13 noted that the live wiring of this package (Phase 15 v2) was not on the integration branch. That gap is now closed from the other side: the live-loop branch now holds this package's final state and evidence.

- **Merge** (owner request): `d7ddfe4` merges `rl-adaptive-reconstruction` (`b21c444`) into `phase15-v2-live-loop`.
  - That branch is where `ai_core/orchestrator/` runs this package live (D-275 to D-289). It also carries the Phase 14 commits.
  - Conflicts were in documents only. Phase 12 v2's report §14 lists them.
- **This package is unchanged by the merge:**
  - Phase 15 added `ai_core/adaptive/baselines.py`, `config.py` and a CLI command (`probe-table`);
  - none of the state, feature, decision-point or tracker files changed;
  - the four hashes pinned by `phase11v2_state_gate.json` and the 13 pinned by `phase11v2_state_gate_sim.json` all match the merged tree.
- **State-gate evidence reproduced on the merged tree:**
  - `scripts/phase11v2/state_gate.py --check` reports "evidence matches" (fixture, D-254);
  - `scripts/phase13c/train.py t0 --check` reports "evidence matches" (simulator, D-318).
- **AC11v2-6 on the merged tree** (D-150 form, `scripts/regression_v2.py`, raw output in git-ignored `reports/regression_v2/merge-p15-rlrecon/`):

  | | Passed | Skipped | Failures / errors | Blocked opens |
  |---|---|---|---|---|
  | `.venv` | 2382 | 55 | 0 / 0 | 0 |
  | `.venv-ml` | 2500 | 1 | 0 / 0 | 0 |

  The D-227 control passed.
- **Report copy:** the main checkout held an uncommitted copy of §13 on `phase15-v2-live-loop`. It was identical to the version committed in `b21c444`, apart from one trailing blank line. It was restored before the merge, which brought that committed text in, so nothing was lost.
- **Not done here:** `rl-adaptive-reconstruction` itself does not yet hold the Phase 14 and Phase 15 v2 commits.

## 16. Verdict

All criteria are met with tests that were run: on `rl-adaptive-reconstruction` (§13), and on `phase15-v2-live-loop` together with the live wiring (§15). The state gate is met on simulator evidence [SIM], as the specification allows. Live coverage remains a Phase 13C T2 measurement.

READY
