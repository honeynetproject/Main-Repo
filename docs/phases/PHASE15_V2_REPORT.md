# Phase 15 v2 Report — Live adaptive loop and inter-container APIs

**Project:** Autonomous Cyber Deception Platform — RL-driven adaptive honeypot (D-211)
**Phase:** 15 v2 (spec `docs/phases/PHASE15_SPECIFICATION.md` v2)
**Branch:** `phase15-v2-live-loop`, cut from `5d4a498`. That is `rl-adaptive-reconstruction` after the owner-requested merge of `phase13-v2-deception-layer` (`99b71f4`, D-244). Phases 11 v2 and 12 v2 were already merged.
**Date:** 2026-11-22. **Decisions:** D-275 to D-288. **Authorization:** D-212.
**Evidence labels:** everything below is **[IMPL]** (implemented and tested in process). Nothing is **[LAB]** yet, and nothing is **[SIM]**.

`docs/phases/PHASE15_REPORT.md` (2026-11-20, NOT READY) stays the historical assessment of the superseded RB-2 pipeline.

---

## 1. Summary

- **The adaptive agent is the only live decision-maker in code.** The orchestrator decides at the opening batch after a login and at every committed batch with a command (D-222). It closes the pending transition with `cdp-adaptive-reward-v1` and updates the Q-table, in `act-learn` only. It selects from P(s), which comes from the controller's published policy and the session's switch state, and submits through a bounded worker queue. The RB-2 stage, `BOUND_ACTIONS` and the D-174 gate are gone from the live path (D-275).
- **Modes:** `off`, `shadow`, `act-frozen` and `act-learn`; `act` is a deprecated alias. **Policies:** `ADAPTIVE_POLICY`, with evaluation baselines in act-frozen. Configuration: `ADAPTIVE_QTABLE`, `ADAPTIVE_QTABLE_SHA256` (the act-frozen pin) and `ADAPTIVE_CONFIG`. Every failure falls back to shadow and writes nothing (D-276).
- **R-10 and R-08 are closed in code** (D-277, D-281). Request IDs, bounded retries and OpenAPI parity are in place in all three APIs (D-280, D-282). Schema v3 is additive, with an automatic pre-migration copy (D-278). The new read routes are `/agent/status`, `/agent/transitions` and `/agent/learning`, and the extended `/sessions/{id}/decisions` (D-279).
- **The controller uses the canonical registry** `ai_core.adaptive.actions`; `controller/actions_v2.py` is deleted. Requests use action-request schema 2.0, which carries v2 state IDs (D-283, owner's choice).
- **An in-process end-to-end test** shows the loop working against a fake Cowrie whose outputs depend on the applied profile. The agent applies PROFILE_D, the attacker's next command produces a decoy access, the reward's engagement term sees it, the Q-value moves, and a restart resumes from the shutdown checkpoint. This is [IMPL] evidence about the code, not about Cowrie or attackers.
- **The lab helper** `scripts/phase15v2/lab_checks.py` and the rewritten OT-11 guide are ready (D-285).

**Verdict: BLOCKED**, on the owner's lab steps OT-07 and OT-11, which includes the D-244 Cowrie activation rebuild. AC15-3 (live part), AC15-8 and AC15-9 can only be met in the lab (§6).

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

`python3 scripts/regression_v2.py --out reports/regression_v2/phase15v2-final` (TMPDIR and `--basetemp` under `~/.cache`, removed afterwards):

| Run | Result | Blocked opens |
|---|---|---|
| D-227 control | **ok**: the controlled inputs are identical to `3d2ec71`, no unexpected untracked input, and the model SHA-256 matches | — |
| `.venv` | **2266 passed, 55 skipped, 2 deselected, 0 failed, 0 errors** (182 s) | **0** |
| `.venv-ml` | **2384 passed, 1 skipped, 2 deselected, 0 failed, 0 errors** (198 s) | **0** |

`summary.json` reports `"ok": true` (git-ignored, under `reports/regression_v2/phase15v2-final/`). After the run `data/app/state/` was still empty (§7). `python3 -m compileall -q ai_core controller safety_guard scripts tests` is clean. No linter or type checker is configured.

### 4.2 New tests

| File | Tests | Covers |
|---|---|---|
| `tests/unit/test_phase15v2_orchestrator.py` | 18 | Decision points (opening, per batch, none without a command, none for closed or contained sessions); shadow never submits or learns; act-frozen submits and never learns; act-learn transitions across batches plus a terminal one at close; a rejected request is an executed No-op with the failure penalty; masking with the controller's mask, the switch limit and unreadable health; the worker queue (ingestion never waits; `queue_full`; `shutdown`); replay determinism; baselines; `ADAPTIVE_CONFIG` and its hash; fail-safe `open_agent`; start and shutdown checkpoints and resume; latency fields and eviction; the v3 migration (one backup, additive, idempotent); AC15-2 |
| `tests/unit/test_phase15v2_api.py` | 13 | Decision fields (features, P(s), selected and executed action, reward and components, latency; `accepted` never `applied`); the agent routes; read-only behaviour (501) and fail-closed tokens (401/503) on the new routes; request IDs in all three APIs, and propagation from the controller to AI Core; the retried POST; the status-lookup retry; OpenAPI parity for all three servers; every AI Core route served; the controller's idle eviction |
| `tests/unit/test_phase15v2_lab_checks.py` | 8 | The in-container checks against a database written by the real loop; the host side (the exact docker exec command, evidence, PASS/FAIL); no token printed; standard library only; every OT-11 command line runs |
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

## 5. Lab checks (owner, OT-11)

Pending. `docs/phases/evidence/phase15v2_lab.json` does not exist yet; the helper writes it.

| ID | Test | Helper | Status |
|---|---|---|---|
| L15-1 | Services healthy; tokens enforced | `health` | pending |
| L15-2 | Shadow | `shadow --last-session` | pending |
| L15-3 | act-frozen with a pinned (probe) table; output changes | `act --last-session` | pending |
| L15-4 | act-learn (scratch table, D-286); restart resumes | `learn --last-session`, `learn --resume-check` | pending |
| L15-5 | Traceability, event → session → decision → transition → action result | `learn --last-session` | pending ([IMPL] in the e2e test) |
| L15-6 | Controller down, then recovery | `controller-down --last-session`, then `learn --last-session` | pending |
| L15-7 | T15 boundary from Kali | `nc` loop in OT-11 | pending |
| L15-8 | Latency | `act --last-session` (per-decision latency) | pending |

## 6. Acceptance criteria

| Criterion | Status | Evidence |
|---|---|---|
| AC15-1 Typed internal calls; import guards (D-228) pass | **Met** [IMPL] | `test_adaptive_boundaries.py`, `test_replay_e2e.py`, `test_router_isolation.py`, the D-283 scan |
| AC15-2 The agent is the only live decision-maker; RB-2 and the D-174 gate are absent from the live path | **Met** [IMPL] | `test_rb2_bound_actions_and_the_d174_gate_are_absent_from_the_live_path` |
| AC15-3 Mode semantics tested and verified live | **Partly:** tested [IMPL]; live pending | Mode tests §4.2; L15-2 to L15-4 |
| AC15-4 Read endpoints exist, have OpenAPI parity and are read-only | **Met** [IMPL] | `test_phase15v2_api.py` |
| AC15-5 Controller API: 202 then final, unpublished, validates, idempotent | **Met** [IMPL]; "unpublished" is re-checked in the lab (L15-7) | Existing controller and live-slice tests; schema 2.0 test; `compose.yaml` exposes, never publishes |
| AC15-6 Every API fails closed without its token | **Met** [IMPL] | R-07 tests plus the new-route tests |
| AC15-7 Request IDs, bounded retries, correlation; R-10; R-08 | **Met** [IMPL] | §4.2 |
| AC15-8 One live session traced end to end; controller down and restart | **Not yet:** [IMPL] in process only | L15-4 to L15-6 |
| AC15-9 T15 boundary holds; latency measured | **Not yet** | L15-7, L15-8 |
| AC15-10 D-150 suites green; D-227 control; evidence file; report | **Partly:** both suites green with 0 blocked opens and the control ok (§4.1); this report exists; the evidence file waits for OT-11 | `summary.json` |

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

## 8. Not done, and why

- **Lab verification** (L15-1 to L15-8): owner steps, OT-07 and OT-11.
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

**BLOCKED.** The implementation and its in-process tests are complete ([IMPL]). Phase 15 v2 cannot be READY until the owner runs OT-07 and OT-11 and the lab checks in `docs/phases/evidence/phase15v2_lab.json` pass.
