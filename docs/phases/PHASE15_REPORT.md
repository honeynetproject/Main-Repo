# Phase 15 Report — Inter-container APIs and Live Pipeline Wiring

> **Historical assessment (2026-11-20, `e1032c7`) of the RB-2 live pipeline, verdict NOT READY.** Phase 15 was re-specified on 2026-11-21 as the live adaptive loop (`PHASE15_SPECIFICATION.md` v2, D-215, D-222). The findings on request IDs, R-10 and R-08 carry over; the RB-2 policy stage is superseded. Nothing below was changed.

**Date:** 2026-11-20 · **Branch:** `audit-remediation-2026-11-19` at `e1032c7` (clean tree; nothing pushed after
`512b53d`/`52cfbea`) · **Decision: NOT READY**
**Governing documents:** `docs/phases/PHASE15_SPECIFICATION.md` (written 2026-11-20); playbook Phase 15;
`DECISIONS.md` D-006, D-031, D-043 to D-045, D-061, D-072, D-172 to D-174, D-178, D-179, D-186 to D-191.

**How this report was produced.** The Phase 15 code was written during the audit remediation (`c509b03`) and the
re-audit fixes (`1150b35`), before a Phase 15 specification existed, so this report was written afterwards. Sources:
- the code at `e1032c7`;
- the D-150 test runs of 2026-11-20;
- the remediation report;
- read-only host checks.

Nothing was built, started or deployed for this report.

---

## 1. Summary

The live pipeline, the read API and the controller service exist, and they pass in-process tests:
- **Pipeline:** checkpoint, then router, then builder, then the frozen RB-2 policy, then the controller client.
- **Tokens:** fail-closed.
- **Shadow mode:** never submits.
- **Unverified profiles:** never submitted.
- **Controller outage:** recorded as failed, and ingestion continues.

None of it has run as containers on the VM: the application images have never been built, and only Cowrie listens.
Playbook step 8 is partial, because request IDs exist only in the guard API. Two robustness defects also affect the
live system:
- **R-10:** controller calls block the ingestion thread;
- **R-08:** controller state is never evicted.

The verdict is **NOT READY**.

## 2. What exists

| Component | Files | Lines | Introduced |
|---|---|---|---|
| Live pipeline | `ai_core/orchestrator/{__init__,checkpoint,controller_client,pipeline,policy}.py` | 516 | `c509b03` (D-173, D-174, D-178); `pipeline.py` changed in `1150b35` (R-06) |
| Service entry point | `ai_core/service.py` (follower + pipeline + reports + API; modes `off`/`shadow`/`act`) | 179 | `c509b03`; tokens and containment lookup in `1150b35` |
| Read API | `ai_core/api/server.py` (12 routes, read-only SQLite) | 282 | `c509b03` (D-179); `/sessions/{id}/status`, tokens, redaction in `1150b35` |
| Controller service and store | `controller/service.py`, `controller/store.py` | 358 | `c509b03` (D-172, D-179); tokens in `1150b35` |
| Live policy | `deploy/policy/rb2_policy_table.json` (SHA-256 `9c773d77…`), `scripts/remediation/build_live_policy.py` | — | `c509b03` (D-178) |
| Contract | `phase0_contracts/contracts/openapi.yaml` | — | Phase 0; extended in `c509b03` and `1150b35` |

## 3. Acceptance criteria (specification §10)

| AC | Status | Evidence |
|---|---|---|
| AC15-1 Typed internal calls; import guards | **Met** | `test_replay_e2e.py`, `test_router_isolation.py` (orchestrator exemption D-173 only) |
| AC15-2 Read endpoints exist, documented, read-only | Partly met | Routes exist and are read-only (`test_api_opens_the_database_read_only`). There is no automated route/OpenAPI parity test |
| AC15-3 Controller 202 then final; unpublished; validated; idempotent | Met in tests; **live not verified** | `test_controller_service_contract_accepts_then_reports_the_final_result`, F-10 idempotency tests, compose binds `172.29.0.20` |
| AC15-4 Fail closed without a token | Met in tests; **live not verified** | R-07 tests (4); `test_api_rejects_bad_input_and_requires_its_token_when_set` |
| AC15-5 Request IDs, timeouts, bounded retries, structured errors, correlation | **Not met** | Timeouts, structured `{"error": …}` replies and correlation IDs exist; request IDs exist only in the guard API |
| AC15-6 Ingestion independent of controller latency; eviction | **Not met** | R-10: submission runs in the follower's `on_commit` hook (up to 8 s per call, 10 s polling). R-08: eviction only on a request for a closed session |
| AC15-7 Shadow mode live | **Not verified** | In-process only: `test_shadow_mode_decides_but_never_submits`; the offline service run of 2026-11-19 (remediation report §3: 4 shadow decisions over 17 sessions) |
| AC15-8 Act mode live | **Not verified** | In-process only: `test_live_slice_classifies_decides_applies_reports_and_serves` (fake extension) |
| AC15-9 One live session traced through shared IDs | **Not verified** | In-process trace in the live-slice test only |
| AC15-10 Controller down and restart persistence live | **Not verified** | In-process: `test_controller_down_is_recorded_and_ingestion_continues`, F-10 restart tests |
| AC15-11 T15 boundary from Kali | **Not verified** | Configuration: no published API ports; `app_plane` internal. The Phase 13 lab verified only the control endpoint (N3, 2026-11-17) |
| AC15-12 Regression `ok`; evidence; report READY | Partly met | D-150 suites 0 failures (section 4); no `phase15_lab.json`; this report ends NOT READY |

## 4. Tests actually run (2026-11-20, HEAD `e1032c7`, D-150 form, 0 blocked opens)

Phase 15 test cases, identical outcomes in `.venv` and `.venv-ml`:

| Module | Cases | Result |
|---|---|---|
| `tests/unit/test_remediation_orchestrator.py` | 20 | 20 passed |
| `tests/integration/test_remediation_live_slice.py` | 4 | 4 passed |
| `tests/unit/test_remediation_controller.py` | 12 | 12 passed |
| `tests/unit/test_remediation_dashboard.py` (API part; the Streamlit test skips: no Streamlit) | 6 | 5 passed, 1 skipped |
| `tests/unit/test_reaudit_fixes.py`: R-02 (2), R-03 (6), R-06 (3), R-07 (4) | 15 | 15 passed |

Whole suites: `.venv` 1,803 passed, 55 skipped, 0 failed; `.venv-ml` 1,921 passed, 1 skipped, 0 failed.

**Reported by the remediation report, not re-run here:** on 2026-11-19, before `1150b35`,
`python -m ai_core.service --once` ran on a copy of the real lab log, in shadow mode with the rule fallback and a
temporary database: 17 sessions, 18 classifications, 4 shadow decisions, 17 reports, database mode 0600.

**Not run:** every lab test L15-1 to L15-7. They need image builds, container starts and Kali.

**Host state observed (read-only):**
- only `10.77.10.10:2222` listens;
- `.env` lacks `AI_CORE_API_TOKEN`, `CONTROLLER_API_TOKEN`, `GUARD_API_TOKEN`, `ORCHESTRATOR_MODE`, `AI_CORE_UID`
  and `AI_CORE_GID` (key names only). Without the API tokens, each API answers 503 to every request (D-191).

## 5. Open defects

| ID | Defect | Fix | Responsible |
|---|---|---|---|
| Step 8 | Request IDs missing in the AI Core API and the controller | `X-Request-ID` accepted or generated, echoed, logged, propagated | Claude, after approval |
| R-10 | Controller calls block ingestion | Bounded worker queue; ingestion never waits | Claude, after approval |
| R-08 | Controller state not evicted | Evict on a closed-session signal or by periodic sweep | Claude, after approval |
| R-12 | Router starts inferences that cannot finish (a Phase 9 component) | Fall back immediately when the remaining time is below expected latency | Claude, after approval (optional for Phase 15) |
| Parity | No route/OpenAPI parity test | Add the test | Claude, after approval |
| Conflict | `docs/RUNBOOK.md` §6 gives the non-D-150 test command | Correct the runbook, or always use the D-150 form | Owner approves the correction; Claude edits |

Changes to `ai_core/**` or `phase0_contracts/**` need a dated D-150 re-base decision after the commit.

## 6. Deviations from the playbook (recorded)

1. No FastAPI or Pydantic: standard-library services and explicit validation (D-061, D-179).
2. The live action selection is the frozen RB-2 table, not the Q-agent (D-178), because Phase 13A is NOT READY.
3. The checkpoint is 15 commands, not 5 (D-072, D-174).

## 7. What remains

| # | Task | Responsible |
|---|---|---|
| 1 | Approve the specification | Owner |
| 2 | Request IDs, R-10, R-08, parity test (optionally R-12), tests, D-150 regression, commit on approval, re-base decision | Claude |
| 3 | Deployment shared with Phase 14: `.env`, build, start in `shadow`/`detect` | Owner (sudo); Claude checks the outputs |
| 4 | L15-1, L15-2, L15-6; then switch to `act`; L15-3, L15-4, L15-5, L15-7 | Owner, with Kali |
| 5 | Evidence JSON, report update, verdict | Claude |
| 6 | Approve the commit; push | Owner |

The step-by-step commands are in `audit/CDP_PHASES_12_13A_14_15_COMPLETION_GUIDE.pdf`.

## 8. Decision

**NOT READY.** The Phase 15 code exists and its 56 Phase 15 test cases pass in both environments (1 more skips), but:
- AC15-5 and AC15-6 fail on known gaps (request IDs, R-10, R-08);
- AC15-2 lacks a parity test;
- the live criteria AC15-7 to AC15-11 have no evidence, because the application has never been built or started.
