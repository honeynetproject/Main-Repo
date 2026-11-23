# Phase 12 v2 Report — Outcome-based reward `cdp-adaptive-reward-v2` (v1 at first writing)

**Date:** 2026-11-22 (addenda 2026-11-22 and 2026-11-23) · **Branch:** `phase12-v2-outcome-reward` (base `6db317a`; commit `7ad60ac`), integrated into `rl-adaptive-reconstruction` (`64f75da`; reward v2 and its calibration from `phase13c-persona-lab` `460e31f`, merged in `16b382f`) and into `phase15-v2-live-loop` (`d7ddfe4`, §14) · **Spec:** `PHASE12_V2_SPECIFICATION.md` · **Contracts:** `RL_ADAPTIVE_AGENT.md` §5; `DECEPTION_ACTIONS.md` §5 · **Decisions:** D-265 to D-268, D-319 · **Committed, not pushed** (OT-01).

Evidence labels (D-226): §1–§10 are **[IMPL]** (implemented and unit-tested). §11 adds **[SIM]** calibration evidence from the Phase 13C simulator, and §13–§14 re-check it. Nothing here is [LAB], and nothing is claimed about learning success or about attacker behaviour.

## 1. Summary

`ai_core/adaptive/reward.py` implements `cdp-adaptive-reward-v1` against the interface the Phase 11 v2 tracker calls:
- `REWARD_VERSION`, `RewardConfig` (`cdp-adaptive-reward-config-v1`, with SHA-256), `DEFAULT_CONFIG`;
- `WindowOutcome`, `SessionRewardState` (JSON round trip), `RewardBreakdown`;
- `compute_window_reward(events, outcome, state, config)`, a pure function with no database access.

The reward is computed only from what the attacker did inside the decision window:
- novelty, engagement, new IoCs and a bounded dwell increment;
- minus switch cost, action failure and inconsistency.

Every component is capped per window, and the positive ones also per session. Each component carries a reason code, and the bounds hold by construction: `bounds(config)`, plus a seeded property test. `ai_core/adaptive/reward_analysis.py` adds the run-report helpers.

The tracker now uses the real module by default in act-learn. Its interface test, which skipped until this module existed, runs and passes. At the opening decision the tracker now passes the session's earlier rows to the reward state (D-267, approved by you, §6).

**AC12v2-4 (calibration) is pending.** It needs the Phase 13C simulator (T0), which does not exist. The provisional §5 values are unchanged. Verdict: **BLOCKED**.

## 2. What was built

| File | Content |
|---|---|
| `ai_core/adaptive/reward.py` | Configuration and bounds; a copy of `cdp-cmdtype-v1` (`command_type`, `command_types`); IoC extraction from egress-command text (`network_iocs`, `normalize_host`, `in_deception_space`); the components, caps and reason codes; `SessionRewardState.new(start, history=())` (D-267) |
| `ai_core/adaptive/tracker.py` | Two lines (D-267): at the opening decision the reward state is created with the session's rows so far as its history |
| `tests/adaptive_fakes.py` | One line: the reward double's `new` accepts `history` |
| `docs/phases/evidence/phase11v2_state_gate.json` | Regenerated with `scripts/phase11v2/state_gate.py` (your approval): only the `tracker.py` code hash changed (`70e25ca8…` → `b7b431f3…`); every reachability figure is identical |
| `ai_core/adaptive/reward_analysis.py` | `action_frequency`, `collapse` (D-127 descriptors: count, distinct actions, largest share, entropy; no threshold), `component_shares` |
| `tests/unit/test_adaptive_reward.py` | 57 tests (§4) |
| `tests/unit/test_adaptive_reward_analysis.py` | 4 tests |
| `docs/RL_ADAPTIVE_AGENT.md` §5 | Status line; IoC row, dwell cap and bounds line made precise (D-265, D-266, D-267) |
| `docs/DECISIONS.md` | D-265 to D-268 |
| `CLAUDE.md` | The Phase 12 v2 row of the phase map |

The module is standard library only. It imports only `ai_core.sessions.fullsession` and `.agent` (for `REWARD_VERSION` and `canonical_json`). It does not import the v1 packages and its text never names them. `cdp-cmdtype-v1` is copied, and a test that imports the v1 module proves the copy gives identical output on a corpus.

## 3. Acceptance criteria

| AC | Result | Evidence |
|---|---|---|
| AC12v2-1 reward to the contract, tests passing | **Met** | Each component on hand-built rows; window and session caps; failed, rejected, expired and no-result requests pay the failure penalty and no switch cost (through the real tracker); inconsistency penalized and capped; rows outside the window ignored; replay identical, including a full fixture replay through the tracker; static scan |
| AC12v2-2 bounds by construction, tested | **Met** | `bounds()`: per window −3.0 ≤ r ≤ +9.5 (the contract's −3.25 is a valid, loose bound, D-266); per session, positive terms ≤ 44. Seeded property test: 6 configurations (default plus 5 random), more than 3,000 random windows (asserted). It checks the window bounds, the running session bound, every cap, that the components sum to the total, a reason code per component and the JSON round trip |
| AC12v2-3 components logged per transition, helpers exist | **Met** | The tracker's update record carries `reward_components`, `reason_codes`, `reward_version` and `reward_config_sha256` (checked with the real module); `reward_analysis.py` is tested on hand-built and on real tracker records |
| AC12v2-4 calibration evidence `phase12v2_calibration.json` [SIM], values frozen | **Not met: PENDING** | Needs the Phase 13C simulator and validation personas (spec §4, 13C T0). Nothing was calibrated on anything else; the values stay provisional (D-268) |
| AC12v2-5 D-150 green, v1 pins untouched | **Met** | §4; `ai_core/rl/intent_reward.py` and every pinned v1 file are untouched |
| AC12v2-6 this report | **Met** | — |

## 4. Tests actually run

D-150 form, run through `scripts/regression_v2.py --venv-root ~/projects/Main-Repo` from the worktree. The worktree's `models/models/` holds symlinks to the real checkpoint and tokenizer only.

| Run (final tree) | `.venv` | `.venv-ml` | Blocked opens |
|---|---|---|---|
| Phase 12 v2, final | 2216 passed, 57 skipped, 0 failed, 0 errors | 2334 passed, 3 skipped, 0 failed, 0 errors | 0 / 0 |

- **D-227 control:** passed. No tracked difference from `3d2ec71` in the seven re-scoped paths, no unexpected untracked file, and the checkpoint SHA-256 matches its pin. `summary.json` reports `"ok": true` with exit status 0. Raw output (JUnit XML, pytest logs) is in the git-ignored `reports/regression_v2/phase12v2-final/`.
- **Earlier runs.**
  - The first run had the D-267 tracker lines before the evidence was regenerated. `.venv` gave 1 failed, `tests/unit/test_adaptive_state_gate.py::test_committed_evidence_matches_a_fresh_run`, because the evidence pins the tracker's SHA-256. That run was stopped before `.venv-ml` finished.
  - With the tracker edit reverted, both suites were green: `.venv` 2215 passed, 57 skipped; `.venv-ml` 2333 passed, 3 skipped.
  - You then approved wiring it and regenerating the evidence. The table above is the run on the final tree (§6, item 2).
- **Skips.** The reward-interface test in `test_adaptive_boundaries.py`, which skipped until this module existed, now runs and passes. The remaining skips are the usual ones: torch, numpy or jsonschema absent from `.venv`, and owner-run lab data.

New tests (61), by group:
- interface, configuration and bounds: 10;
- `cdp-cmdtype-v1` parity: 1;
- novelty: 3;
- engagement: 3;
- IoC: 22, of which 17 are extraction cases;
- dwell: 2;
- switch, failure and inconsistency: 3;
- state and history: 2;
- the real tracker (default module, the five request outcomes, windows, the opening-batch history, replay): 9;
- the property test: 1;
- the static scan: 1;
- analysis: 4.

Two checks deserve a note:
- **Profile-identity scan.** The test walks the AST of `reward.py`: identifiers, attributes, import names, keywords and non-docstring strings. It asserts that profile identity (`profile`, `SAFE_BASELINE`) appears only inside `WindowOutcome` and `_action_terms`, the switch and failure terms. A self-check shows the scanner catches a profile read, a profile import and a profile-keyed lookup.
- **Byte-compile.** `python3 -m compileall -q ai_core controller safety_guard scripts tests` is clean.

## 5. Component definitions as implemented (D-265 to D-267)

| Component | As implemented |
|---|---|
| `novelty` | `cdp-cmdtype-v1` types of the window's non-blank `cowrie.command.input` rows that are new to the session; +1.0 each, at most 3 per window and 15 per session |
| `engagement` | New keys of the form event type + target: `decoy_id`, `lure_id`, `url` or `path`; +2.0 each, at most 2 per window and 8 per session. Other `cdp.deception.*` events are not engagement |
| `ioc` | The target of an egress command (wget, curl, tftp, ftpget, nc), read from the command text. A wget or curl target gives `url:` and `host:`. Uploaded-file SHA-256s also count. The deception address space never counts. +1.0 each, at most 2 per window and 8 per session |
| `dwell` | min(Δ, 120 s, session remainder) / 120 s × 0.5, where Δ is the event-time increase past what was already credited; at most 1,200 s per session (5.0) |
| `switch_cost` | −0.25 when the decision applied a profile change |
| `action_failure` | −1.0 when the request was rejected, failed or expired; it never comes with a switch cost |
| `inconsistency` | −1.0 per `cdp.deception.inconsistency`, at most 2 per window |

An item first seen in a window whose cap is used up is still marked seen, so caps cannot defer credit. Reason codes are `R-<COMPONENT>=<count>` for every component, plus `-CAP-WINDOW` or `-CAP-SESSION` when a cap clipped. They hold counts only. URLs are stored only in normalized form, with userinfo removed, and never appear in reason codes.

## 6. Conflicts and interpretations recorded (none chosen silently)

1. **IoC source (D-265, flagged for the owner).** Taking IoCs from telemetry would make the term depend on the profile:
   - deny mode (SAFE_BASELINE) emits `net_blocked` with `host=None`;
   - an offline `nc` to a lure host emits both `lure_followed` and `net_blocked.host`, which would count a lure contact twice.

   The command-text reading takes "(any mode)" literally. The cost is a second copy of the extension's value-option tables, which must be kept in step if the extension changes them.
2. **Opening window (D-267): a conflict, decided by you.** The fixed interface gave the reward only the rows inside each window. Two consequences followed:
   - commands typed in the opening batch (a fast bot can log in and run commands within one 1 s poll) counted as new in the next window;
   - the first window's dwell included the login time before the decision.

   `SessionRewardState.new` gained an optional `history`, and the tracker passes it at the opening decision (two lines). The Phase 11 v2 state-gate evidence (`docs/phases/evidence/phase11v2_state_gate.json`) pins the SHA-256 of `tracker.py`, and the brief forbade modifying evidence files. So the edit was reverted at first and the conflict was put to you. On your answer, "Wire it, regen evidence", the edit was re-applied and the evidence regenerated. Only the `tracker.py` code hash changed: shadow mode never calls the reward. `--check` passes, and the Phase 11 v2 tracker tests are unchanged and green.
3. **Bounds (D-266).** The contract's session dwell bound relied on Cowrie's timeout, so it is now an explicit 1,200 s cap. `WindowOutcome` refuses "changed and failed" together, because a failed request changes no profile.
4. **Your note about the guard test.** The brief said a pinned guard test fails any new `ai_core` file whose text names the v1 packages. In fact that test exempts `ai_core/adaptive/` (D-251), and `features.py` imports `cdp-cmdtype-v1` from the v1 module. As instructed, `reward.py` copies it instead and never names the packages. The parity test guards against drift.

## 7. Not done, and why

- **Calibration (AC12v2-4).** This waits for Phase 13C T0: random-policy calibration runs on validation personas in the calibrated simulator. It must then check the spec §4 criteria:
  - no component above 70% of the absolute return in any persona family (`component_shares`);
  - no action collapse under a random policy (`collapse`);
  - zero expected advantage for non-reactive control personas.

  It writes `docs/phases/evidence/phase12v2_calibration.json` [SIM], and a dated decision freezes the values or bumps the configuration version. No value may change after a held-out evaluation.
- **Collapse thresholds.** As in D-127, the helpers report descriptors without a pass/fail threshold; the Phase 13C acceptance plan (OT-14) sets the thresholds.
- **Live wiring** is Phase 15 v2's. When the tracker's session state is persisted, `SessionRewardState.to_dict()`/`from_dict()` are ready for it.

## 8. Risks for the owner

- **Engagement bias, by design.** Engagement events can occur only under the profile that produces them (§5, "known bias"). The analysis helpers exist to monitor this, and every 13C run report must include them.
- **Approximate IoC parsing.** Wrapper option values such as `sudo -u root wget …` are not skipped (marked `shortcut:` in the code), and only the five egress tools count, so ssh, scp and ping hosts are not IoCs. Lure contacts with those tools still count under engagement.
- **State size.** The sets of seen items grow with the distinct items of a session, bounded by Cowrie's 20-minute limit (marked `shortcut:`). This matters only once Phase 15 v2 persists the state.

## 9. Owner tasks

- Review D-265 (IoC source) (part of OT-14).
- Approve the commit (OT-01). Nothing is committed or pushed.

## 10. Verdict at first writing (2026-11-22)

Every criterion except AC12v2-4 was met with tests that were run. AC12v2-4 could not be met before the Phase 13C simulator existed. The verdict then was BLOCKED; §11 records what changed it.

## 11. Addendum, 2026-11-22: the Phase 13C T0 calibration (D-319) [SIM]

The sections above are kept as written. This addendum records the calibration that AC12v2-4 waited for.

- **Evidence** [SIM]: `docs/phases/evidence/phase12v2_calibration.json`, produced by `scripts/phase13c/train.py t0` on validation personas only. It is deterministic.
  - **Criteria** fixed before the first run (D-314):
    - C1: no component above 0.70 of Σ|component|;
    - C2: no collapse under a random policy (unforced decisions: largest share ≤ 0.40, entropy ≥ 0.75·log2(9) bits);
    - C3: no policy gains more than +0.25 over Static-A on the non-reactive controls P2 and P7.
  - **Calibration log** (every run in the evidence file):
    - **Run 1** (v1, provisional values): C1 per family failed (novelty 0.81 for P2, 0.75 for P4, 0.93 for P6, 0.75 for P7). C3 failed: always-Profile-B gained +0.81 on P2 and +1.04 on P7, because a fake `wget` success paid engagement to bots that never react.
    - **Run 2** (exploration, `download_simulated` removed): C3 worst +0.21.
    - **Run 3** (novelty weight grid): pooled novelty share 0.73, 0.68, 0.65 and 0.62 at weights 1.0, 0.8, 0.7 and 0.6. P6 stays at or above 0.89 at every weight, because novelty is the only reward it can ever earn.
- **Owner decisions, 2026-11-22:**
  - "Reward v2": engagement no longer counts `download_simulated`.
  - "Pooled, novelty 0.8": C1 is gated on the pooled validation population, and per-family shares are reported as a diagnostic.
- **Run 4, frozen** (D-319):
  - **Reward:** `cdp-adaptive-reward-v2`, configuration `cdp-adaptive-reward-config-v1` with SHA-256 `985bd78ca8dab484e6aa59bb3d6b90694e120b994a4c092f3f97128d178b15cc`. Novelty 0.8; every other value as in the contract.
  - **Bounds:** −3.0 ≤ r ≤ +8.9 per window; positive terms at most 41 per session.
  - **C1:** pooled 0.694, a pass with a narrow margin. Per family, P2, P4, P6 and P7 stay above 0.70 (diagnostic).
  - **C2:** pass. The largest share among unforced decisions is 0.124, entropy 3.15 bits; 62 % of decisions offer only No-op (the switch limit).
  - **C3:** pass. Worst +0.207, from always-D and rule-v2 on P2 (blind reads of a decoy path).
- **Code** [IMPL]:
  - `reward.py`: `ENGAGEMENT_TARGET` without `download_simulated`, and `DEFAULT_CONFIG.novelty_weight` 0.8.
  - `agent.py`: `REWARD_VERSION` is `cdp-adaptive-reward-v2`, so the tracker, tables and bundles refuse v1 breakdowns.
  - The interface double and the reward and store tests were updated: the counts stay the same and the weights are scaled. A test checks that `download_simulated` earns nothing.
  - The state feature `engaged` still counts `download_simulated`: it is an observation, not a payment.
- **Merge note:** `phase15-v2-live-loop` imports these values. After it merges, its tests that pin v1 or the old configuration need the same update.
- **AC12v2-4: met [SIM].** The calibration evidence exists and the values are frozen by a dated decision. C1 is applied pooled, an owner-approved deviation from the per-family wording.
- **AC12v2-5:** the D-150 suites on the Phase 13C tree are listed in `PHASE13C_REPORT.md` §6. The v1 pins are untouched.

## 12. Verdict after the calibration (2026-11-22)

All criteria were met with tests that were run. The values were calibrated in the simulator [SIM] and frozen (D-319). That verdict was written on `phase13c-persona-lab`; §13 re-checks it on the integration branch, and §14 brings the reward into the live loop.

## 13. Addendum, 2026-11-23: independent checkup on `rl-adaptive-reconstruction` (`b21c444`)

The owner asked for a checkup after Phase 13C. Everything below was re-run, not copied from §11.

- **Evidence complete:** `phase12v2_calibration.json` is labelled [SIM]. It ran on validation personas only. It holds the criteria fixed before the first run (D-314), the four-run calibration log, the frozen configuration and its SHA-256, the reward version and the code hashes.
- **Evidence matches the code:** all 13 code hashes in the evidence equal the files on `b21c444`.
- **The running code is the frozen reward:**
  - `REWARD_VERSION` is `cdp-adaptive-reward-v2` in both `reward.py` and `agent.py`;
  - `DEFAULT_CONFIG.config_sha256()` is `985bd78c…`;
  - `bounds()` gives −3.0 / +8.9 per window and 41 per session;
  - engagement counts `decoy_access`, `lure_followed` and `exec_simulated` only.
- **Evidence reproduces:** `scripts/phase13c/train.py t0 --check` reports "evidence matches" (47 s in `.venv`).
- **AC12v2-5 on the integration branch.** §11 listed the D-150 suites only for the 13C tree. On `b21c444` (D-150 form, `scripts/regression_v2.py`, raw output in git-ignored `reports/regression_v2/p12v2-checkup-b21c444/`):

  | | Passed | Skipped | Failures / errors | Blocked opens |
  |---|---|---|---|---|
  | `.venv` | 2295 | 57 | 0 / 0 | 0 |
  | `.venv-ml` | 2413 | 3 | 0 / 0 | 0 |

  The D-227 control passed.
- **Documents agree:** `RL_ADAPTIVE_AGENT.md` §5, the `CLAUDE.md` phase-map row, D-319 and §11.
- **Spec wording:** `PHASE12_V2_SPECIFICATION.md` §4 still says "in any persona family". The pooled reading is the owner-approved deviation recorded in D-319. Four families stay above 0.70 novelty share, reported as a diagnostic: P2 0.79, P4 0.71, P6 0.91, P7 0.72.
- **Gap found:** `phase15-v2-live-loop`, the branch with the live loop, still had reward v1: novelty 1.0, and `download_simulated` still counted as engagement. It did not contain the 13C merge. §14 closes this.

## 14. Addendum, 2026-11-23: integration into `phase15-v2-live-loop` (`d7ddfe4`)

- **Merge** (owner request): `d7ddfe4` merges `rl-adaptive-reconstruction` (`b21c444`) into `phase15-v2-live-loop`. The live loop now closes transitions with `cdp-adaptive-reward-v2` and the frozen configuration.
  - Conflicts were in documents only: `CLAUDE.md`, `DECISIONS.md`, `OWNER_TASKS.md` and the `RL_ADAPTIVE_AGENT.md` status line. Each row or line keeps the newer status from its side, both decision blocks are kept, and no decision ID is duplicated.
  - Per D-319's merge note, the one Phase 15 test that pinned reward v1 (`test_act_learn_records_transitions_across_batches_and_a_terminal_one_at_close`) now expects v2. The live loop's docstring and `ARCHITECTURE.md` §3.6 name v2.
- **No evidence-pinned file changed:**
  - Phase 15 added `ai_core/adaptive/baselines.py`, `config.py` and a CLI command, and touched none of the 13 files the calibration pins;
  - `train.py t0 --check` and `scripts/phase11v2/state_gate.py --check` both report "evidence matches" on the merged tree;
  - `python -m ai_core.adaptive.cli validate-bundle` accepts the 13C bundle `cdp-adaptive-bundle-v1-20261122-46792148dfd5` (151 states; versions match).
- **D-150 suites on the merged tree** (raw output in git-ignored `reports/regression_v2/merge-p15-rlrecon/`):

  | | Passed | Skipped | Failures / errors | Blocked opens |
  |---|---|---|---|---|
  | `.venv` | 2382 | 55 | 0 / 0 | 0 |
  | `.venv-ml` | 2500 | 1 | 0 / 0 | 0 |

  The D-227 control passed.
- **Consequences for the live steps:**
  - The ai-core image used in OT-11 was built from `phase15-v2-live-loop` before this merge (D-289), so it still computes reward v1. Live T2/T3 runs need an image built from `d7ddfe4` or later.
  - A table that the live loop saved with reward v1, such as the OT-11 act-learn scratch table, is refused by design (D-319).
- **Not done here:** `rl-adaptive-reconstruction` itself does not yet hold the Phase 14 and Phase 15 v2 commits; this merge went the other way.

## 15. Verdict

All criteria are met with tests that were run, on the integration branch (§13) and on the live-loop branch (§14). The values are calibrated in the simulator [SIM] and frozen (D-319). How the reward behaves on live traffic is measured in Phase 13C T2.

READY
