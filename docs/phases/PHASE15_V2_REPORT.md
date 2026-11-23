# Phase 15 v2 Report — Live adaptive loop and inter-container APIs

**Project:** Autonomous Cyber Deception Platform — RL-driven adaptive honeypot (D-211)
**Phase:** 15 v2 (spec `docs/phases/PHASE15_SPECIFICATION.md` v2)
**Branch:** `phase15-v2-live-loop`, cut from `5d4a498`. That is `rl-adaptive-reconstruction` after the owner-requested merge of `phase13-v2-deception-layer` (`99b71f4`, D-244). Phases 11 v2 and 12 v2 were already merged.
**Date:** 2026-11-22. **Decisions:** D-275 to D-288. **Authorization:** D-212.
**Evidence labels:** §1–§4 are **[IMPL]**. §5 and the lab rows of §6 are **[LAB]**, from OT-11 (owner, 2026-11-22: run 1 at 12:14–13:04 UTC, step h at 13:37 UTC; commit `b875c10`; D-289). Nothing is **[SIM]**.

**Current status (2026-11-23): READY on `rl-adaptive-reconstruction`**, which `phase15-v2-live-loop` now equals, together with Phase 11 v2, 12 v2 (reward v2), 13C (simulator side) and 14. The running ai-core was rebuilt from `275c109` on 2026-11-23 and runs reward v2 with a fresh table (§11.4).

`docs/phases/PHASE15_REPORT.md` (2026-11-20, NOT READY) stays the historical assessment of the superseded RB-2 pipeline.

---

## 1. Summary

- **The adaptive agent is the only live decision-maker in code.** The orchestrator decides at the opening batch after a login and at every committed batch with a command (D-222). It closes the pending transition with `cdp-adaptive-reward-v1` and updates the Q-table, in `act-learn` only. It selects from P(s), which comes from the controller's published policy and the session's switch state, and submits through a bounded worker queue. The RB-2 stage, `BOUND_ACTIONS` and the D-174 gate are gone from the live path (D-275).
- **Modes:** `off`, `shadow`, `act-frozen` and `act-learn`; `act` is a deprecated alias. **Policies:** `ADAPTIVE_POLICY`, with evaluation baselines in act-frozen. Configuration: `ADAPTIVE_QTABLE`, `ADAPTIVE_QTABLE_SHA256` (the act-frozen pin) and `ADAPTIVE_CONFIG`. Every failure falls back to shadow and writes nothing (D-276).
- **R-10 and R-08 are closed in code** (D-277, D-281). Request IDs, bounded retries and OpenAPI parity are in place in all three APIs (D-280, D-282). Schema v3 is additive, with an automatic pre-migration copy (D-278). The new read routes are `/agent/status`, `/agent/transitions` and `/agent/learning`, and the extended `/sessions/{id}/decisions` (D-279).
- **The controller uses the canonical registry** `ai_core.adaptive.actions`; `controller/actions_v2.py` is deleted. Requests use action-request schema 2.0, which carries v2 state IDs (D-283, owner's choice).
- **An in-process end-to-end test** shows the loop working against a fake Cowrie whose outputs depend on the applied profile. The agent applies PROFILE_D, the attacker's next command produces a decoy access, the reward's engagement term sees it, the Q-value moves, and a restart resumes from the shutdown checkpoint. This is [IMPL] evidence about the code, not about Cowrie or attackers.
- **The lab helper** `scripts/phase15v2/lab_checks.py` and the rewritten OT-11 guide are ready (D-285).

- **OT-11 passed L15-1 to L15-8 in the lab** [LAB], the scripted burst included (§5).

**Verdict: READY.** AC15-1 to AC15-10 are met (§6). This is a statement about the platform's mechanics, not about learning: no claim is made that the agent has learned anything (§9).

## 2. Precondition and merge

The brief required a branch with all three v2 results merged. `rl-adaptive-reconstruction` (`64f75da`) lacked `99b71f4`, the Phase 13 v2 READY commit (D-244). The owner asked Claude to merge it ("Merge it for me").
- `docs/phases/evidence/phase13v2_lab.json` was untracked in the working tree, byte-identical to the copy in `99b71f4` (SHA-256 `752f37cc…`), and was removed so the merge could add it.
- The only conflict was in `docs/DECISIONS.md`, where both sides had appended a section. It was resolved by keeping both, with D-244 placed before D-250. No row was changed.

Merge commit: `5d4a498`.

## 3. What was built

| Area | Files | Content |
|---|---|---|
| Orchestrator v2 | `ai_core/orchestrator/pipeline.py` (rewritten), `__init__.py` | `LivePipeline` v2 around `TransitionTracker`. `ControllerWorker`: one thread for all controller I/O, a bounded queue (64) and a health refresh every 5 s. Records, latency fields, finalization for the report service, act-learn saves and checkpoints, and a status snapshot built on the writer thread. `policy.py` (RB-2 loader) stays as the baseline-file loader only |
| Service wiring | `ai_core/service.py` | `ServiceSettings` for the new modes and settings. `open_agent` (fail-safe table and config loading, writer lock, empty table creation). `ReportService` wiring is byte-identical |
| Follower | `ai_core/normalizer/follower.py` | Optional `on_tick` in `run`, so controller results are written back on the only writer even when no log lines arrive |
| Agent package | `ai_core/adaptive/config.py`, `baselines.py`, `cli.py` | `cdp-adaptive-config-v1`; `static-a`, `random` and `rule-v2`; `probe-table` (a hand-made lab table) |
| Persistence | `ai_core/persistence/db.py` | Schema 3 (`adaptive_decisions`, `adaptive_transitions`, `agent_checkpoints`), with an automatic copy before migration |
| Read API | `ai_core/api/server.py` | `ROUTES` with a 404 gate, `X-Request-ID`, v2 decisions (legacy dashboard keys kept) and the three agent routes |
| AI Core → controller client | `ai_core/orchestrator/controller_client.py` | `X-Request-ID` (the decision ID for a submission), bounded transport-error retries, a 1 s health timeout |
| Controller | `controller/core.py`, `service.py`, `profiles.py`, `session_status.py`, `__init__.py`; `actions_v2.py` deleted | Canonical registry import, `ActionRequestV2`, `evict_closed` with an idle sweep in the worker, request IDs and their propagation to AI Core status lookups, `ROUTES` |
| Safety Guard | `safety_guard/service.py` | Request IDs and `ROUTES` |
| Contracts | `phase0_contracts/contracts/openapi.yaml`, `schemas/action-request-v2.schema.json` | Every implemented route, the agent routes, `ActionRequestV2`, `Limit` and `RequestId` |
| Deployment | `compose.yaml`, `.env.example` | The new ai-core keys; `FOLLOW_POLL_INTERVAL_S` 0.25 s |
| Lab | `scripts/phase15v2/lab_checks.py` | `health`, `shadow`, `act`, `learn --last-session`, `learn --resume-check` and `controller-down`. It runs itself inside ai-core and writes `docs/phases/evidence/phase15v2_lab.json` |
| Documents | `DECISIONS.md` (D-275–D-288), `OWNER_TASKS.md` (OT-07, OT-11, status), `RUNBOOK.md`, `RL_ADAPTIVE_AGENT.md` and `ARCHITECTURE.md` (status), `CLAUDE.md` | — |

## 4. Tests

### 4.1 Regression (D-150 form, D-227 control, both venvs)

`python3 scripts/regression_v2.py` (TMPDIR and `--basetemp` under `~/.cache`, removed afterwards). Two runs: one at the commit `b875c10` (`--out reports/regression_v2/phase15v2-final`), and one on the final tree after the OT-11 fixes (`phase15v2-ready`):

| Run | Result | Blocked opens |
|---|---|---|
| D-227 control | **ok**: the controlled inputs are identical to `3d2ec71`, no unexpected untracked input, and the model SHA-256 matches | — |
| `.venv` | `b875c10`: 2266 passed, 55 skipped, 0 failed. **Final tree: 2268 passed, 55 skipped, 2 deselected, 0 failed, 0 errors** (220 s) | **0** |
| `.venv-ml` | `b875c10`: 2384 passed, 1 skipped, 0 failed. **Final tree: 2386 passed, 1 skipped, 2 deselected, 0 failed, 0 errors** (249 s) | **0** |

`summary.json` reports `"ok": true` (git-ignored, under `reports/regression_v2/phase15v2-final/`). After the run `data/app/state/` was still empty (§7). `python3 -m compileall -q ai_core controller safety_guard scripts tests` is clean. No linter or type checker is configured.

### 4.2 New tests

| File | Tests | Covers |
|---|---|---|
| `tests/unit/test_phase15v2_orchestrator.py` | 18 | Decision points (opening, per batch, none without a command, none for closed or contained sessions); shadow never submits or learns; act-frozen submits and never learns; act-learn transitions across batches plus a terminal one at close; a rejected request is an executed No-op with the failure penalty; masking with the controller's mask, the switch limit and unreadable health; the worker queue (ingestion never waits; `queue_full`; `shutdown`); replay determinism; baselines; `ADAPTIVE_CONFIG` and its hash; fail-safe `open_agent`; start and shutdown checkpoints and resume; latency fields and eviction; the v3 migration (one backup, additive, idempotent); AC15-2 |
| `tests/unit/test_phase15v2_api.py` | 13 | Decision fields (features, P(s), selected and executed action, reward and components, latency; `accepted` never `applied`); the agent routes; read-only behaviour (501) and fail-closed tokens (401/503) on the new routes; request IDs in all three APIs, and propagation from the controller to AI Core; the retried POST; the status-lookup retry; OpenAPI parity for all three servers; every AI Core route served; the controller's idle eviction |
| `tests/unit/test_phase15v2_lab_checks.py` | 10 | The in-container checks against a database written by the real loop; the host side (the exact docker exec command, evidence, PASS/FAIL); no token printed; standard library only; every OT-11 command line runs; the burst check; a run from stdin, as inside ai-core (D-289) |
| `tests/integration/test_phase15v2_e2e.py` | 1 | The end-to-end loop with a fake extension whose outputs change per profile (§1) |
| `tests/unit/test_controller_unit.py` | +1 | `test_request_schema_2_0_carries_an_adaptive_state_id` |
| `tests/unit/test_phase13v2_scans.py` | +1 | `test_the_controller_imports_only_two_leaf_modules_of_ai_core_adaptive` |
| `tests/phase15v2_helpers.py` | — | Shared fakes: a controller with v2 masks, the `Lab` harness, preferring tables, the v2 controller service |

### 4.3 Adapted tests (each with its reason)

| Test | Change | Reason |
|---|---|---|
| `tests/integration/test_remediation_live_slice.py` (all four tests) | v2 controller (registry v2 plus the shipped policy); a login event in each session; decisions read from `adaptive_decisions`; act-frozen with a pinned table; results awaited on the idle tick; `test_live_slice_classifies_decides_applies_reports_and_serves` renamed `..._decides_applies_reports_and_serves`; unverified profiles now show P(s) = [0] instead of RB-2 fallback masking; controller down by replacing the worker's client | D-275 (no RB-2, no D-174 gate: the first decision comes at the opening, without classification), D-277 (asynchronous results), D-276 (act needs a pin). The report and API assertions are kept |
| `tests/unit/test_remediation_orchestrator.py::test_no_decision_before_the_first_usable_classification` | Now `test_the_opening_decision_needs_no_classification` | D-222 replaces the F-21/D-174 gate |
| `…::test_a_failing_session_never_stops_the_others` | Constructor and `_process_one` signature | v2 pipeline API |
| `…::test_act_mode_requires_a_controller` | Now `test_act_modes_require_a_controller` (act-frozen and act-learn; `act` is a settings alias) | D-276 |
| `…::test_service_settings_fall_back_safely` | The alias and fallback warnings | D-276 |
| `tests/unit/test_reaudit_fixes.py::test_r06_the_live_pipeline_makes_no_decision_for_a_contained_session` | Login events added; `adaptive_decisions`; counter `episodes_ended_contained` | D-222 (an episode starts at the login); containment is a terminal transition |
| `tests/integration/test_lab_reference_real.py::test_live_pipeline_runs_on_the_real_model_in_shadow_mode` (`.venv-ml`) | `STATE_DIR` in a temp directory; asserts on `adaptive_decisions` (state 0–539; No-op only without a controller) | D-275; see §7 on `STATE_DIR` |
| `tests/unit/test_controller_unit.py::test_malformed_requests_are_rejected_and_never_logged_verbatim` | Case `schema_version="2.0"` replaced by "3.0" and by "2.0 with state 540" | D-283: 2.0 is now a valid version |
| `tests/integration/test_controller_pipeline.py::test_controller_package_loads_no_ml_library_and_ai_core_never_imports_it` | The allowed-import regex adds `ai_core.adaptive` (narrowed by the scan test) | D-283 |
| `tests/unit/test_phase13v2_scans.py::test_controller_v2_modules_are_standard_library_only` | Checks `policy.py` only (`actions_v2.py` is gone) | D-283 |
| `tests/unit/test_adaptive_state.py::test_registry_equals_the_controller_copy` | Now `test_the_controller_uses_this_registry_itself` (identity) | D-283 |
| `tests/unit/test_phase13v2_controller.py` | Import line only | D-283 |

Unchanged on purpose: the RB-2 policy tests in `test_remediation_orchestrator.py`, which verify the baseline file (D-229); the pinned v1 files and tests; `scripts/phase13a/regression.py`; `ai_core/reports/` and `dashboard/`. All Phase 13A/13B documents and evidence are unchanged.

## 5. Lab checks (owner, OT-11 run 1, 2026-11-22) [LAB]

Evidence: `docs/phases/evidence/phase15v2_lab.json` (11 runs: 10 in run 1, then step h). Six Kali transcripts: transcript 1 is an extra shadow session at 12:40, before the second health run; transcripts 2–6 are, in order, shadow, act-frozen, act-learn, controller down and recovery, matched to the helper runs by time and session ID.

**Build.** Two builds of `b875c10`. The 12:12 UTC build ran the trial suites: `PASSED (successes=53)`. The 12:42 rebuild was fully cached. The running containers came from these builds; `ps` showed image IDs rather than names after the rebuild, which does not change the code.

**Database.** On its first start, ai-core copied the database to `platform.sqlite3.bak-schema1-20261122T121319020387Z` and migrated it from schema 1 straight to 3. The database had never been through the v2 migration, because the stack had never run. Your OT-07 copy `platform.sqlite3.bak-20261122` exists, but its hash output was not sent back.

| ID | Result | What the lab showed |
|---|---|---|
| L15-1 | **PASS** (third run) | All five services running, Cowrie healthy. AI Core and controller answer 200 with their token and 401 without; the guard answers 401 without. The controller is `cdp-controller-v2` with bindings v2, all eight profiles supported (**the D-244 activation is confirmed**), a valid policy, and a switch limit of 2 commands / 5 s. The two first runs failed in the helper itself (§7), and at 12:14 the guard was `restarting` |
| L15-2 | **PASS** | Session `7c4e6d2936f6`: an opening decision and five command decisions, none submitted, no transition, table unchanged. Selections vary (8, 3, 3, 0, 7, 1) because the empty table's ties are broken by the agent's RNG. Transcript: no decoy file |
| L15-3 | **PASS** | Session `4691195d9b65`: the opening decision selected action 5 and PROFILE_D was `applied`, with read-back PROFILE_D. The next decision had P(s) = {0} (switch limit); later ones excluded the active D and chose No-op (probe table). `profile_applied` carries the decision ID, followed by `decoy_access` and `net_blocked` of PROFILE_D. The table SHA-256 equals the pin. Transcript: `ls -la /root` shows `.aws`, `.ssh`, `.git-credentials`, `.my.cnf` and `.pgpass`; `cat /root/.aws/credentials` prints the `cdpdecoy` file; `wget` fails as offline. The confirmed profile entered the state (state 26 instead of 20: profile_family LURE) |
| L15-4 | **PASS** | Session `cc630e873709` (scratch table): SAFE_BASELINE applied at the opening, PROFILE_D applied after `ls -la /root`, PROFILE_G after `wget`. Six transitions with all seven components; the PROFILE_D transition earned engagement +2.0; the `wget` window earned ioc +2.0; the last transition is terminal (`session_closed`); ε 0.199. Transcript: `ls` showed no decoys and the next `cat` printed the decoy, an adaptation within the session |
| L15-4 resume | **PASS** | Shutdown checkpoint (6 updates, `2a64ebe6…`), then a start checkpoint with the same payload |
| L15-5 | **PASS** | No traceability gap in either act-learn session: every submitted decision has a result, every transition and `closed_by` resolves to a decision, every applied decision has its `profile_applied` event |
| L15-6 | **PASS** | Session `7cbdc82ab367` with the controller stopped: six decisions, all P(s) = {0}, none submitted, session ingested to its close, controller reported unreachable, AI Core healthy (D-287). Recovery (session `0b5cfe2e55ce`): P(s) full again; G, E and G applied; updates 13–18. Transcripts 5 and 6: no decoy (no PROFILE_D) |
| L15-7 | **PASS** | From Kali, only 2222 is open. 22, 2223, 2224, 8000, 8501, 9000 and 9100 are refused (the dashboard listens on the management NIC 10.77.20.10) |
| L15-8 | **PASS** (paced in run 1; burst in step h) | Seven applied decisions: Cowrie event → batch commit median 142 ms, p90 211 ms, max 267 ms (30 decisions, read-only from the database); commit → decision 1.3–9.7 ms; decision → applied 17–128 ms; the extension's `profile_applied` event about 6 ms before the controller's `completed_at`. So an attacker's command leads to the new profile in about 0.2–0.4 s; the human's next command came 4–29 s later. **Burst** (step h, session `a51093ad7038`, the six lines piped through `ssh -tt`): the whole session arrived in one ingestion batch, committed 239 ms after its last event. The only decision was the opening one: PROFILE_D, decided 1.5 ms later. When the controller reached the extension the session was already gone: `expired / session_not_found`. So nothing was applied, and the session ran entirely on stock Cowrie. **Finding:** a bot that sends its whole script at once finishes before any deception can apply; the opening decision needs at least one poll (≤ 0.25 s) plus the controller's round trip (ARCHITECTURE §4) |

## 6. Acceptance criteria

| Criterion | Status | Evidence |
|---|---|---|
| AC15-1 Typed internal calls; import guards (D-228) pass | **Met** [IMPL] | `test_adaptive_boundaries.py`, `test_replay_e2e.py`, `test_router_isolation.py`, the D-283 scan |
| AC15-2 The agent is the only live decision-maker; RB-2 and the D-174 gate are absent from the live path | **Met** [IMPL] | `test_rb2_bound_actions_and_the_d174_gate_are_absent_from_the_live_path` |
| AC15-3 Mode semantics tested and verified live | **Met** [IMPL] [LAB] | Mode tests §4.2; L15-2, L15-3, L15-4 |
| AC15-4 Read endpoints exist, have OpenAPI parity and are read-only | **Met** [IMPL] | `test_phase15v2_api.py` |
| AC15-5 Controller API: 202 then final, unpublished, validates, idempotent | **Met** [IMPL] [LAB] | Existing controller and live-slice tests; schema 2.0 test; L15-7 (9000 refused from Kali); L15-3 (applied only with read-back) |
| AC15-6 Every API fails closed without its token | **Met** [IMPL] | R-07 tests plus the new-route tests |
| AC15-7 Request IDs, bounded retries, correlation; R-10; R-08 | **Met** [IMPL] | §4.2 |
| AC15-8 One live session traced end to end; controller down and restart | **Met** [LAB] | L15-5 (two sessions, no gap), L15-6, L15-4 resume |
| AC15-9 T15 boundary holds; latency measured | **Met** [LAB] | L15-7; L15-8 for paced sessions and a scripted burst |
| AC15-10 D-150 suites green; D-227 control; evidence file; report | **Met** | §4.1; `docs/phases/evidence/phase15v2_lab.json`; this report |

## 7. Decisions, conflicts and points for the owner

- **Decisions D-275 to D-288** are in `docs/DECISIONS.md`.
- **Owner answers (2026-11-22):**
  - **D-283, schema 2.0 with state.** The pinned v1 `ActionRequest` caps `state_id` at 143, so most v2 decisions would have been rejected as malformed.
  - **D-279, accept the report gap.** `ReportService` reads `rl_decisions`, so reports list no v2 decisions until Phase 17 is authorized.
  - **D-286, scratch-table act-learn check.** OT-11's act-learn step verifies the mechanics on a throwaway table and is not the first learning run gated by D-254.
- **Resolved fail-closed, for review (D-287).** While the controller is down, P(s) is No-op only (D-252), so L15-6 shows decisions that were recorded but not submitted. `failed / controller_unreachable` appears only for a request already in flight. The spec text expected the latter for every decision.
- **One setting beyond the brief (D-276).** `ADAPTIVE_QTABLE_SHA256` holds the act-frozen pin, so pinning needs no rebuild.
- **Lab helper route (D-285).** The host's reach into `app_plane` could not be verified: the network did not exist yet, and the owner's account needs `sudo` for Docker. The helper keeps the OT-11 command lines and runs itself inside ai-core, so tokens never leave the containers.
- **Incident during this phase, fixed.** The first full test run, before the tests were adapted, called `ai_core.service.build` with the default `STATE_DIR`. It created `data/app/state/adaptive/` (an empty `qtable.json` and `.writer.lock`) in the repository's real state directory. Both were created at 10:26 on 2026-11-22 by that run, the directory did not exist before, and the table held 0 updates. They were deleted at once. Every test that calls `build` now passes a temporary `STATE_DIR`, and CLAUDE.md records the rule. `tests/conftest.py` is a D-227 controlled path, so no autouse fixture was added.

- **OT-11 run 1: two helper bugs (D-289).**
  - **First bug.** Inside ai-core the script arrives on stdin, so `__file__` is `<stdin>` under `/app`, and `parents[2]` raised `IndexError`. The first two health runs (12:14 and 12:24) failed for that reason. You patched it at 12:31 (fall back to `Path.cwd()`); the patch is kept and is now tested.
  - **Why the tests missed it.** My unit tests loaded the script from its real path, so they never ran it the way the lab does. A new test runs it from stdin at `/`.
  - **Second bug.** That new test found a crash on an unreachable API, now fixed.
- **Guard start-up crash, root cause (Phase 14 deployment; D-289).** The guard's log shows `PermissionError: … '/app/state/safety_guard/guard.sqlite3'` in a loop. Docker created the missing bind-mount source `data/app/state/safety_guard/` as root at the first `up` (12:13:15 UTC), and the guard runs as uid 1000. Its database dates from 12:20 UTC, and the directory is now owned by the owner's account with mode 750, which suggests (from the timestamps) that it was re-owned by hand. OT-11 step a and RUNBOOK §4 now create the directory as the owner before the first `up`. The guard's own lab verification is still OT-10.
- **The burst check's `ended_before_effect`** lists applied decisions whose effect no command saw. In step h nothing was applied, so the field is empty; the `expired / session_not_found` result code is what records that the session ended before the apply.
- **OT-11's step g expectation was wrong:** a `checkpoints` folder exists only after act-learn on the default table. Corrected in the guide.

## 8. Not done, and why

- **Fast-bot coverage:** the burst showed that a bot sending its script at once gets no deception at all (§5, L15-8). Deciding earlier, for example at the login event itself, is a design question for Phase 13C or a later decision, not a Phase 15 defect.
- **Persisting tracker state across an ai-core restart.** As in Phase 11 v2, a restart drops pending transitions, and a session active across it gets a new opening decision (D-275). The shutdown checkpoint keeps every learned value.
- **A trusted risk source for the controller** (Phase 13 v2, D-239, "may add"): not needed for the loop. The controller still applies the intersection of all levels, today all nine actions.
- **Reports and dashboard** (Phases 16–17): not authorized (D-212). The dashboard keeps working through the legacy keys of the decision rows.
- **Skipped on purpose** (ultra-lean scope): a separate health-poller thread (the worker refreshes health), a configurable queue size, and computed latency differences in the database (the helper computes them).

## 9. Risks for the owner

- **act-learn has no validated observation or reward yet.** The state gate (D-254) and the reward calibration (D-268) wait for Phase 13C. A learning run whose table is kept before then produces values that cannot be interpreted. OT-11 therefore uses a scratch table.
- **Burst bots outrun the loop.** An action takes effect on the first command after the extension applies it. With a 0.25 s poll plus the controller's round trip, a bot that sends its whole script in one burst may finish first. L15-8 measures this; nothing assumes it.
- **Request age.** The controller expires requests older than its maximum age. A long queue under a flood of sessions turns into `expired` results, which act-learn treats as failed: an executed No-op with the penalty (D-253).
- **Shared table, concurrent sessions.** Updates are serialized on the single writer thread. The order of updates follows the order of batches, as the spec intends (§10).

## 10. Verdict

**READY.** The implementation and its tests are complete ([IMPL]), and OT-11 passed L15-1 to L15-8 in the lab ([LAB]), the scripted burst included. AC15-1 to AC15-10 are met. READY means the live loop's mechanics work as specified. It says nothing about learning quality: the observation and the reward stay provisional until the Phase 13C gates (D-254, D-268), and no learning claim is made.

---

## 11. Addendum, 2026-11-23: integration and checkup

The sections above are kept as written at the verdict (2026-11-22, commit `1393db6`). This addendum records what changed around the live loop since then, and the checkup on the integrated tree.

### 11.1 Where Phase 15 v2 lives now

`phase15-v2-live-loop` and `rl-adaptive-reconstruction` point at the same commit. The merges were done in other sessions:
- Phase 13C's simulator side merged into `rl-adaptive-reconstruction` (`16b382f`, D-310 to D-324);
- that branch merged into `phase15-v2-live-loop` (`d7ddfe4`);
- the Phase 14 work and the 11 v2 and 12 v2 report checkups (`153dba8`, `32c16c6`) followed, and `rl-adaptive-reconstruction` was fast-forwarded to it.

Every phase this one depends on is now READY: 11 v2 (state gate met in the simulator, D-318), 12 v2 (reward frozen as v2, D-319), 13 v2 (D-244) and 14 (D-296).

### 11.2 What changed in the live loop's code

| Change | Commit | Effect on the live loop | Decision |
|---|---|---|---|
| R-09: delayed finalization | `c9ead18` | A closed session is finalized for the report service only 15 s after its close and once the guard has no `pending` status (regardless after 300 s); the closed-session sweep skips sessions its batch already processed. Reports appear up to about 15 s plus one batch later | D-292 |
| Reward v2 | `16b382f`, merged by `d7ddfe4` | act-learn transitions are closed with `cdp-adaptive-reward-v2`: novelty 0.8 instead of 1.0; `download_simulated` no longer earns engagement. `REWARD_VERSION` in `ai_core/adaptive/agent.py` is now `cdp-adaptive-reward-v2`, and so is the reward version in every Q-table, bundle and transition record | D-319 |
| Test follow-up | `d7ddfe4` | `test_act_learn_records_transitions_across_batches_and_a_terminal_one_at_close` expects `cdp-adaptive-reward-v2` | D-319 |

Nothing else in `ai_core/orchestrator/`, `ai_core/api/`, `ai_core/service.py`, `controller/` or `scripts/phase15v2/` changed after `1393db6`, apart from a docstring that now names reward v2.

### 11.3 Effect on the evidence

- **The [LAB] results in §5 were taken under reward v1** (`b875c10`, 2026-11-22).
- **What they verify still holds:** decision points, submission and read-back, mode semantics, transitions with all seven components, saving and resume, controller-down behaviour, traceability, the network boundary and latency. Reward v2 changes the reward's weights and one engagement source, not the loop.
- **What is v1-specific:** the reward *values* quoted in §5. Novelty there is 1.0 per new command type; under v2 it is 0.8. The engagement +2.0 for PROFILE_D's `decoy_access` would be the same under v2, because `decoy_access` still counts.
- **No lab re-run is needed for READY.** The first live run on a rebuilt ai-core will show v2 values.

### 11.4 Operational note: the live table written under reward v1

`data/app/state/adaptive/qtable.json` was created empty by OT-11's shadow step. It is stamped `cdp-adaptive-reward-v1` and has 0 updates, so nothing learned is in it.
- A Q-table refuses to load under a different reward version (D-253). So an ai-core built from `d7ddfe4` or later refuses this file.
- Per D-276, it then runs as **shadow**, with an empty in-memory table and nothing written, and logs `adaptive_agent ADAPTIVE_QTABLE_unusable … versions … differ`.
- `GET /api/v1/agent/status` shows `mode: shadow`, and `/api/v1/status` shows the requested mode.

Before the first start of the rebuilt ai-core, replace the file. Either:
- Phase 13C's live session installs the warm-start table as `$STATE_DIR/adaptive/qtable.json` (`PHASE13C_REPORT.md`); or
- move it aside, so ai-core creates a fresh v2 table at start:
  ```bash
  mv data/app/state/adaptive/qtable.json data/app/state/adaptive/qtable.reward-v1.json
  ```

The ai-core image itself must be rebuilt from `d7ddfe4` or later for the live loop to use reward v2 at all.

**Done on 2026-11-23 (owner) [LAB]:**
- The v1 table was moved aside to `data/app/state/adaptive/qtable.reward-v1.json`.
- `deploy/build.sh` was run from `275c109` (`reports/build/build-20261123T124911Z.log`, first line `commit=275c10901424`). The extension's trial suites ran in the Cowrie build: `PASSED (successes=53)`.
- ai-core was recreated with `up -d ai-core`. At start it created a fresh table: `qtable.json`, SHA-256 `e8b7d202…`, versions `cdp-adaptive-reward-v2` / `cdp-adaptive-state-v1` / `cdp-actions-v2` / `cdp-adaptive-agent-v1`, 0 updates.
- The log shows `ai-core service started mode=shadow requested=shadow policy=agent` and no `adaptive_agent` error.
- The controller and Safety Guard containers still run the image built from `c9ead18`. The rebuilt controller image differs only in its bundled `ai_core` copy (the reward module), which neither service uses; they pick it up at the next full `up -d`.

### 11.5 Checkup on the integrated tree

`python3 scripts/regression_v2.py` at `32c16c6` (the D-150 form, both venvs; TMPDIR and `--basetemp` under `~/.cache`):

| Run | Result | Blocked opens |
|---|---|---|
| D-227 control | **ok**: controlled inputs identical to `3d2ec71`, no unexpected untracked input, model SHA-256 matches | — |
| `.venv` | **2382 passed, 55 skipped, 2 deselected, 0 failed, 0 errors** (225 s) | **0** |
| `.venv-ml` | **2500 passed, 1 skipped, 2 deselected, 0 failed, 0 errors** (234 s) | **0** |

### 11.6 Verdict on `rl-adaptive-reconstruction` (2026-11-23)

The live loop's mechanics are unchanged and lab-verified, the tests pass on the integrated tree, and every dependency is READY. The reward the loop learns from is now the calibrated, frozen `cdp-adaptive-reward-v2`. As before, READY says nothing about learning quality: that is Phase 13C's live runs (T2, T3) and, later, Phase 19.

**READY**

