# Phase 13 Report — RL Controller and Deception Action Execution

**Date:** 2026-11-16 · **Branch:** `phase13-controller-action-execution` (from the Phase 12 completion commit `e16f22f`; nothing staged, committed or pushed) · **Decision: BLOCKED**
**Governing documents:** `docs/phases/PHASE13_SPECIFICATION.md`, playbook Phase 13, `DECISIONS.md` D-029 to D-031, D-103, D-106, D-110, D-113, D-122, D-123; new contract `docs/CONTROLLER_ACTION_EXECUTION.md`.

**In one paragraph.** Phase 12 was verified READY at `e16f22f` before any file changed. The RL Controller is implemented as a standard-library package in `controller/` and is the only component that applies actions: it re-validates every request, is idempotent, resolves the nine action IDs through the Phase 11 registry without restating them, keeps No-op, `SAFE_BASELINE` and `PROFILE_A` distinct, tracks each session's active profile apart from the Q-table, records request and final result separately, restores the last valid profile after a partial failure, fails closed, and hands real outcomes to the Phase 12 reward without changing it. What Phase 13 could **not** do is bind any profile to Cowrie: the audit of the pinned Cowrie 3.1.5 deployment found no supported runtime mechanism for a per-session behaviour change, the repository holds no concrete profile definitions, and the container runtime needs an interactive sudo this session did not have, so no Cowrie VM test ran. Under the only adapter it is honest to ship, every profile action is `rejected` / `profile_unsupported` and only No-op is `applied`. Acceptance criteria 4 and 10 are therefore unmet, and the specification's own rule makes the result **BLOCKED**, with the missing decisions listed in section 5.

## 1. Preconditions and audit (before any file changed)

| Check | Result |
|---|---|
| Phase 12 complete and READY | `docs/phases/PHASE12_REPORT.md` section 15: READY, 17/17 criteria, 1349/1110 passed, 0 failures. Commit `e16f22f` is the branch tip and descends from the Phase 11 commit `b071ac0` |
| Phase 12 tests, evidence and report present | `tests/unit/test_reward_*.py`, `tests/integration/test_phase12_reward_sim.py`, `docs/phases/evidence/phase12_*.json`, report: all present |
| Branch | `phase13-controller-action-execution` created from `e16f22f` |
| Action registry | `ai_core/rl/actions.py`: nine IDs, codes and meanings as D-103; every entry `controller_support: not_implemented`; no parameters; audit logging unchanged |
| Controller interfaces | `ai_core/rl/controller_port.py`: `ActionRequest` (Phase 0 v1.0), `ControllerPort.submit`, `RecordingControllerPort` (status `requested` only). Phase 0 OpenAPI: `ActionStatus` {accepted, applied, rejected, failed, expired}; custom adapter endpoint marked "not supplied by stock Cowrie" |
| Phase 12 outcome interface | `intent_reward.OUTCOMES = (applied, rejected, failed, expired)`; `RewardEvidence.outcome`; No-op must be `applied` (D-122); closing-snapshot decision has outcome `None` (D-123). **No interface change needed** |
| Profile definitions | D-103, section 4.2 and the playbook give one-line meanings only. No file defines what `SAFE_BASELINE` or any of A–G changes in Cowrie; the delay maximum (C) and template allowlist (G) are explicitly deferred to Phase 13 |
| Cowrie deployment | `compose.yaml`: `cowrie/cowrie:3.1.5` by digest; `./data/cowrie/var` rw, `./data/cowrie/etc` ro; no other mount. `data/cowrie/etc/cowrie.cfg` sets only `auth_class = UserDB` |
| Cowrie 3.1.5 mechanism (source at tag `v3.1.5`) | Section 6 of the contract and `docs/phases/evidence/phase13_cowrie_audit.json`: configuration read once at import; hostname/arch per server from static config; SSH banner at factory start; `contents_path` unset and read at session start; operator `txtcmds` read per command lookup but global and not mounted; no delay feature; distroless image, user 999:999, no control endpoint |
| Container runtime | `sudo` needs an interactive password here; the image digest, running configuration and a controlled session could not be inspected or driven from this session |

**Conflicts and missing definitions found (reported, not resolved silently):**
1. No per-session runtime mechanism exists in stock Cowrie 3.1.5; a global one (`txtcmds`/`contents_path`) needs a compose mount, a config change and a restart, and contradicts the per-session semantics of D-103 and the playbook's acceptance gate ("affects only its intended session").
2. No concrete profile definitions for `SAFE_BASELINE` or A–G.
3. D-122's invariant "No-op is always applied" cannot represent a No-op the controller rejects or expires (closed or unknown session).
4. The Phase 9 isolation test `test_dashboard_controller_and_safety_guard_are_not_implemented_yet` asserted that `controller/` holds only `.gitkeep`; implementing the controller necessarily changes that fact.
5. The Phase 0 OpenAPI places the custom Cowrie adapter endpoint on `cowrie:2223`, which is Cowrie's Telnet port in the pinned image (disabled by default).

Per specification section 10, items 1 and 2 stop the Cowrie-specific work before implementation; items 3 to 5 are handled with the smallest honest change and recorded in section 5 for approval.

## 2. Components implemented

| Component | Location | Role |
|---|---|---|
| Profile allowlist, derived from the registry | `controller/profiles.py` | `ACTION_TO_PROFILE`, `PROFILE_TO_ACTION`, `validate_profile`, `bindings` (support `verified` / `unverified` per adapter) |
| Adapter boundary | `controller/adapter.py` | `CowrieAdapter` protocol (`supported_profiles`, `apply_profile(session_id, profile, previous, deadline_s)`), `AdapterOutcome`, `UnverifiedCowrieAdapter` (production: verifies nothing) |
| Session status source | `controller/session_status.py` | `StaticSessionStatus`, `SQLiteSessionStatus` (Phase 7 `sessions.status`, read-only) |
| Audit records | `controller/audit.py` | `MemoryAuditSink`, append-only `JsonlAuditSink`, canonical ASCII lines, safe-code pattern |
| Controller | `controller/core.py` | `RLController.submit`, `ActionResult` (`action-result` v1.0), `SessionProfileState`, lifecycle, idempotency, expiry, fail-closed state, restore |
| Pipeline port | `controller/port.py` | `ExecutingControllerPort` (a Phase 11 `ControllerPort`; submission status = final status) |
| Reward bridge | `controller/reward_bridge.py` | `reward_outcome(result, closing_decision)`; `OutcomeNotRepresentable` |
| Result schema | `phase0_contracts/schemas/action-result.schema.json` | v1.0, superset of the OpenAPI `ActionStatus` fields |
| Evidence | `scripts/phase13/run_phase13.py`, `docs/phases/evidence/phase13_*.json` | Cowrie audit, lifecycle examples, production configuration |
| Lab procedure | `scripts/phase13/cowrie_lab_check.sh` | read-only fact gathering on the VM (not run; needs sudo) |
| Tests | `tests/unit/test_controller_unit.py` (92), `tests/integration/test_controller_pipeline.py` (12), `tests/controller_fakes.py` | see section 6 |
| Documents | `docs/CONTROLLER_ACTION_EXECUTION.md` (new), `docs/ARCHITECTURE.md` 3.6/3.7/4, `docs/RL_OBSERVATION_QLEARNING.md`, `CLAUDE.md` | |

Standard library only. `controller` imports `ai_core.rl` and `ai_core.observations`; a fresh-interpreter test shows it loads no torch, transformers, numpy or classifier module, and nothing in `ai_core` imports `controller`. No `DECISIONS.md` entry was added: nothing was approved within Phase 13 (section 5 lists the proposals).

**Deliberately not implemented:** a verified Cowrie adapter or any profile behaviour (section 4); a REST service or `controller` image; wiring into `ai_core.ingest`; an `action_results` database table; a Safety Guard or any containment (D-033 stays open); any change to compose, networking, credentials, the classifier, the model, the datasets or the Phase 11/12 code.

## 3. Action-to-profile mapping and its source

The mapping is derived at import time from `ai_core.rl.actions.REGISTRY` (D-103; section 4.2 of `DECISIONS.md`) and never restated; `test_allowlist_is_derived_from_the_registry_not_restated` asserts the equality.

| ID | Action code | Effect | Profile | Controller support (shipped adapter) |
|---:|---|---|---|---|
| 0 | `NO_OP` | none | — | applied without the adapter; profile unchanged |
| 1 | `RETURN_TO_SAFE_PROFILE` | set_profile | `SAFE_BASELINE` | unverified → rejected `profile_unsupported` |
| 2 | `PROFILE_A_DEFAULT_LOW_INTERACTION` | set_profile | `PROFILE_A` | unverified → rejected |
| 3 | `PROFILE_B_HIGH_ENGAGEMENT` | set_profile | `PROFILE_B` | unverified → rejected |
| 4 | `PROFILE_C_DELAYED_RESPONSE` | set_profile | `PROFILE_C` | unverified → rejected |
| 5 | `PROFILE_D_DECOY_RICH` | set_profile | `PROFILE_D` | unverified → rejected |
| 6 | `PROFILE_E_VERBOSE_OUTPUT_TELEMETRY` | set_profile | `PROFILE_E` | unverified → rejected |
| 7 | `PROFILE_F_PERSONA_BANNER` | set_profile | `PROFILE_F` | unverified → rejected |
| 8 | `PROFILE_G_CONTEXTUAL_RESPONSES` | set_profile | `PROFILE_G` | unverified → rejected |

No ID, code, meaning or effect changed; `ai_core/rl/actions.py` is byte-identical to `e16f22f` (hash-pinned). The `controller_support: not_implemented` flags stay, because nothing was verified.

## 4. Cowrie integration: verified facts and the mechanism decision

Verified from the Cowrie source at tag `v3.1.5` (fetched from github.com/cowrie/cowrie on 2026-11-16; file list and findings CW-1 to CW-8 in `docs/phases/evidence/phase13_cowrie_audit.json`) and from the repository's deployment files:

- **No runtime reconfiguration.** `CowrieConfig` is built once when `cowrie.core.config` is imported; nothing reloads it. Every profile idea that maps to a configuration key (hostname, SSH `version`, `contents_path`, `filesystem`) needs a restart, and `etc` is mounted read-only.
- **No per-session control.** Nothing in the image addresses one live session from outside. The Phase 0 custom endpoint is explicitly "not supplied by stock Cowrie".
- **The only runtime-changeable behaviour is global.** Operator `txtcmds` files are re-read at each command lookup, after Cowrie's own Python commands, and only for paths in the pickle. They affect every session, and the directory is not mounted in this deployment.
- **No delay feature** for Profile C; no persona switch for Profile F; decoy contents (Profile D) need `contents_path` set and the paths present in the pickle.
- **No profile definitions** exist to bind even if a mechanism did.

Consequently no profile was implemented or exercised, and specification section 8's rule ("do not mark a profile as implemented unless its behaviour was actually exercised and verified") leaves all eight unverified. The shipped `UnverifiedCowrieAdapter` makes that state explicit in the controller's own allowlist (`support: unverified`) and in every result (`profile_unsupported`), rather than pretending.

**Options for the owner (P13-1).** (A) A project-built Cowrie image with a small extension exposing the Phase 0 per-session endpoint on the private control-plane network. This is the only route to the playbook's per-session acceptance gate; it changes the pinned digest, needs fixture re-capture and a new decision, and the endpoint port must not be 2223. (B) Global operator `txtcmds` (and `contents_path`) through a new read-only mount, a config change and one announced restart. Runtime-changeable, no Cowrie code change, but global to all sessions and limited to commands Cowrie does not implement in Python, so it cannot satisfy D-103's per-session semantics; it could serve a reduced, explicitly global Profile G/D if the owner re-scopes them. (C) Keep Phase 13 as a controller-only phase and bind profiles in a later phase. None of these was chosen here.

## 5. Proposals and deviations for the owner's decision

| ID | Topic | Proposal / what was done |
|---|---|---|
| P13-1 | Cowrie mechanism | Choose A, B or C above and record it as a decision. Phase 13 is BLOCKED until then |
| P13-2 | Profile definitions | Define, per profile, exactly what changes in Cowrie (SAFE_BASELINE's restrictions; B's output persona; C's delay and its maximum; D's decoy paths and contents; E's output profile; F's persona/banner; G's template allowlist). The adapter will bind only what is defined and verified |
| P13-3 | Initial active profile | The controller assumes `PROFILE_A` at the start of every session (`source: assumed_initial`), the same assumption as D-113, taken from `DEFAULT_CONFIG.initial_profile` so the two cannot drift. Implemented provisionally; approval requested |
| P13-4 | Operational parameters | `max_request_age_s = 60`, `clock_skew_s = 5`, `adapter_deadline_s = 5` as constructor parameters. Implemented provisionally; approval requested |
| P13-5 | No-op the controller cannot apply | A No-op on a closed or unknown session is `expired` / `rejected` by the controller (uniform fail-closed validation), but D-122 allows only `applied`. The bridge returns `None` when the caller marks the decision as the closing-snapshot one (D-123) and raises `OutcomeNotRepresentable` otherwise. Proposal: extend D-122 to allow No-op `expired` (penalty −2, profile unchanged) **or** confirm that the closing-snapshot rule covers every such case. No Phase 12 code was changed |
| P13-6 | Phase 9 guard revision | `tests/integration/test_router_isolation.py::test_dashboard_controller_and_safety_guard_are_not_implemented_yet` asserted `controller/` holds only `.gitkeep`. Renamed to `test_dashboard_and_safety_guard_are_not_implemented_yet`; it now keeps the dashboard placeholder check and checks that neither `ai_core` nor `controller` contains a safety or containment module. The only change outside new files and documentation; approval requested |
| P13-7 | OpenAPI adapter port | The custom adapter endpoint on `cowrie:2223` collides with the image's Telnet port. Not edited; to be fixed with P13-1 |
| P13-8 | New schema in `phase0_contracts` | `action-result.schema.json` v1.0 added as a superset of the OpenAPI `ActionStatus`. Approval requested, since the directory is a contract area |

## 6. Tests

New tests: `tests/unit/test_controller_unit.py` (92 incl. one jsonschema test) and `tests/integration/test_controller_pipeline.py` (12).

| Specification item | Tests |
|---|---|
| All nine action IDs resolve | `test_all_nine_action_ids_resolve_and_keep_their_meaning` (9), `test_allowlist_is_derived_from_the_registry_not_restated` |
| Unknown and malformed action IDs rejected | `test_unknown_action_ids_are_rejected_without_touching_the_adapter` (8), `test_malformed_requests_are_rejected_and_never_logged_verbatim` (12), `test_non_request_inputs_are_rejected_not_raised` |
| No-op preserves the active profile | `test_noop_preserves_the_active_profile_and_never_calls_the_adapter`, `test_noop_and_safe_baseline_remain_distinct_end_to_end` |
| Return-to-safe selects the safe baseline | `test_return_to_safe_selects_the_defined_safe_baseline_and_is_distinct`, `test_controller_validates_and_dispatches_the_scripted_sequence` |
| Each profile action maps only to its profile | `test_each_profile_action_maps_only_to_its_approved_profile` (8) |
| Reapplying a profile is idempotent | `test_reapplying_the_active_profile_is_idempotent` |
| Invalid profile definitions rejected | `test_invalid_profile_definitions_are_rejected`, `test_controller_configuration_is_validated` |
| Adapter errors give `failed`, not `applied` | `test_adapter_errors_produce_failed_not_applied` (6: failure, timeout, unknown code, exception, invalid return, observed mismatch) |
| Rejected/failed never update the active profile | `test_rejected_and_failed_outcomes_do_not_update_the_active_profile`, `test_failure_paths_preserve_the_last_known_valid_profile` |
| Duplicates never apply twice | `test_duplicate_requests_do_not_apply_the_same_transition_twice`, `test_concurrent_duplicates_apply_once` (8 threads) |
| Stale or closed-session requests rejected | `test_stale_or_future_requests` (5), `test_closed_unknown_or_unavailable_sessions_fail_closed` (15), `test_a_session_that_closes_later_expires_new_requests_but_keeps_its_record`, `test_sqlite_status_source_expires_closed_sessions_through_the_pipeline` |
| Logs/results sanitized and structurally valid | `test_results_match_the_schema_structure_and_audit_is_sanitized`, `test_jsonl_audit_sink_writes_canonical_ascii_lines`, `test_results_are_schema_valid` (jsonschema, `.venv-ml`), `test_result_record_invariants_are_enforced` |
| No containment or command execution | `test_no_action_can_invoke_containment_or_command_execution` (banned words, forbidden names, protocol signature, parameters carrying a command) |
| Rollback | `test_partial_failure_restores_the_last_valid_profile`, `test_rollback_after_an_adapter_exception`, `test_failed_restore_fails_closed_until_the_safe_baseline_is_applied` |
| Production configuration | `test_production_adapter_applies_noop_and_rejects_every_profile_action_as_unsupported`, `test_default_controller_uses_the_unverified_adapter`, `test_production_adapter_through_the_pipeline_never_reports_applied_for_a_profile` (40 decisions, all nine actions) |
| Agent → controller without adapter access | `test_agent_selection_reaches_the_controller_without_adapter_access` (36 decisions, 12 sessions), `test_adapter_is_reached_only_through_its_protocol` |
| Active profile matches the controller record | `test_resulting_active_profile_matches_the_controller_record` |
| Phase 12 receives accurate outcomes, formula unchanged | `test_phase12_receives_the_real_outcomes_and_its_profile_in_effect_agrees_with_the_controller`, `test_simulated_outcome_rates_stay_separate_from_real_controller_outcomes` (Phase 11 hashes `fe6444a6…`/`fdd7ab58…` reproduced), `test_phase11_and_phase12_code_and_tests_are_unchanged` (19 SHA-256 pins), reward-bridge tests |
| Package boundaries | `test_controller_package_loads_no_ml_library_and_ai_core_never_imports_it` |
| Phase 7 session table | `test_sqlite_session_status_reads_the_phase7_table_read_only` |

## 7. Test results

| Run | Result |
|---|---|
| Phase 13 tests only, `.venv` (2 files) | **103 passed, 0 failed, 1 skipped** (jsonschema absent) |
| Phase 13 tests only, `.venv-ml` (2 files) | **104 passed, 0 failed** |
| Full suite, `.venv-ml` | **1453 passed, 0 failed, 1 skipped, 2 xfailed** (1,170 s). Before Phase 13: 1349 passed, 1 skipped, 2 xfailed. The difference is exactly the 104 new tests. The skip (`test_prefix_gt_finalize_real.py`, pinned inputs) and the strict xfails (`test_sealed_test_real.py`, D-088) predate Phase 13 |
| Full suite, `.venv` | **1213 passed, 0 failed, 134 skipped** (87 s). Before Phase 13: 1110 passed, 133 skipped. The difference is exactly the 103 new tests that run here plus the one jsonschema skip; the other skips (numpy, torch, pyarrow, pinned inputs) are unchanged |
| `python3 -m compileall -q ai_core scripts tests controller` | exit 0 |
| Evidence script, both venvs | `run_phase13.py all` exit 0; identical output |

Before Phase 13 the full suites gave 1349 / 1110 passed (Phase 12 report). The only existing test edited is the Phase 9 guard of P13-6; every Phase 11 and Phase 12 test file is byte-identical to `e16f22f` and passes.

**Cowrie VM tests (specification section 5): NOT RUN.** The container runtime requires an interactive sudo password that this session did not have, and, independently, there is no mechanism to exercise: with the shipped adapter no profile can change Cowrie, so there is nothing a controlled session could observe. Section 8 gives the read-only procedure to record the deployment facts once an operator runs it.

## 8. Cowrie lab procedure (for the owner; not executed)

1. On the Ubuntu VM, from the repository root: `sudo scripts/phase13/cowrie_lab_check.sh > reports/phase13/cowrie_lab_check.txt`. It only reads: container status and image digest (expected `sha256:797d45ca…`), mounts (expected `var` rw and `etc` ro only), user and capabilities (expected 999:999, none added, not privileged), the Cowrie version, the effective `txtcmds_path`, `contents_path`, `hostname`, `ssh.version` and `telnet.enabled`, and whether a `txtcmds`/`honeyfs` directory exists on the host (expected absent).
2. Confirm the digest matches `compose.yaml` and the version is 3.1.5; attach the file to this report's evidence.
3. Only after P13-1/P13-2 are approved and an adapter is verified: open a controlled session from the Kali box, request the profile through the pipeline, observe the next command output, open a second simultaneous session and confirm it is unchanged, then request Return-to-safe-profile and confirm the baseline. Record the Cowrie version, configuration, procedure and logs.
4. The Windows host firewall is never touched by this code: no module can reach it (section 9). The VM-side check in the script lists whether any `nft` rule mentions the controller (expected none).

## 9. Security boundary checks

- `controller/*.py` contains none of the Phase 7 banned words and no function named like `block|terminat|disconnect|kill|contain|firewall`; the adapter protocol takes `(session_id, profile)` only; `parameters` must be `{}` and a command string is rejected before dispatch (tests in section 6).
- The agent never holds the adapter or the controller (`test_agent_selection_reaches_the_controller_without_adapter_access`), and the controller reaches the adapter only through `supported_profiles` and `apply_profile` (`test_adapter_is_reached_only_through_its_protocol`).
- Fail closed: unknown session, unusable status source, unverified profile, uncertain state, malformed or stale request → rejected/expired; the last valid profile is retained in every such case.
- `SQLiteSessionStatus` opens the Phase 7 database with `mode=ro`.
- No containment, firewall, networking, credential, compose, Dockerfile, classifier, model or dataset change; `git status` shows only new files plus the four edited documents/tests listed in section 10.
- Audit records never contain command text, credentials or session content; the offending text of a rejected request is not stored.

## 10. Changed files and rationale

New: `controller/{__init__,profiles,adapter,session_status,audit,core,port,reward_bridge}.py`; `phase0_contracts/schemas/action-result.schema.json`; `tests/controller_fakes.py`; `tests/unit/test_controller_unit.py`; `tests/integration/test_controller_pipeline.py`; `scripts/phase13/run_phase13.py`; `scripts/phase13/cowrie_lab_check.sh`; `docs/CONTROLLER_ACTION_EXECUTION.md`; `docs/phases/evidence/phase13_{cowrie_audit,controller_lifecycle,controller_production}.json`; this report.
Edited: `tests/integration/test_router_isolation.py` (P13-6); `docs/ARCHITECTURE.md` (3.6, 3.7, 4); `docs/RL_OBSERVATION_QLEARNING.md` (port table, registry note, limitation 6); `CLAUDE.md` (status, commands, constraints).
Untracked files that predate this phase and were left alone: `docs/phases/PHASE13_SPECIFICATION.md`, `docs/phases/PHASE10_SEALED_TEST_SESSION_SUMMARY.md`, `scripts/phase10/test_preregistration.DRAFT.json`.

## 11. Outcome examples

From `docs/phases/evidence/phase13_controller_lifecycle.json` (in-memory adapter double; 22 results: 13 applied, 4 rejected, 3 failed, 2 expired; 11 distinct result codes; audit record kinds `action_request`, `action_result`, `duplicate_request`) and `phase13_controller_production.json` (shipped configuration: action 0 `applied/no_op`, actions 1–8 `rejected/profile_unsupported`, adapter never invoked, active profile `PROFILE_A` with source `assumed_initial`).

| Situation | request_status | status | result_code | active profile |
|---|---|---|---|---|
| No-op on an active session | accepted | applied | no_op | unchanged |
| Profile B through the fake adapter | accepted | applied | profile_applied | PROFILE_B |
| Profile B again (new decision) | accepted | applied | profile_already_active | PROFILE_B |
| Return-to-safe-profile | accepted | applied | profile_applied | SAFE_BASELINE |
| Same idempotency key again | — (stored result returned) | — | — | unchanged; adapter not called |
| Same decision ID, other key | rejected | rejected | decision_id_reused | unchanged |
| Request older than 60 s | expired | expired | request_expired | unchanged |
| Session already closed | expired | expired | session_closed | unchanged |
| Session unknown / status source down | rejected | rejected | session_unknown / session_status_unavailable | unchanged |
| Adapter reports failure | accepted | failed | adapter_unavailable | unchanged |
| Adapter raises half-way | accepted | failed | adapter_error, rollback restored | last valid profile |
| Restore also fails | accepted | failed | adapter_error, rollback failed | last valid, state uncertain; then only No-op and action 1 accepted |
| Parameters carry a command string | rejected | rejected | malformed_request | unchanged |
| Any profile action, shipped adapter | rejected | rejected | profile_unsupported | PROFILE_A (assumed) |

## 12. Limitations and unresolved issues

1. **No profile changes Cowrie.** No verified mechanism, no profile definitions; every binding is unverified (P13-1, P13-2).
2. **No Cowrie VM test ran** (sudo; nothing to exercise). The isolation of the lab, the image digest and the running configuration were not re-verified in this session.
3. The initial active profile is an assumption (P13-3). The controller cannot observe Cowrie's real state.
4. The controller is a library in one process: in-memory state and results, a JSONL audit file, no REST API, no persistence across restarts, no `action_results` table, no dashboard feed beyond the audit file.
5. Expiry uses wall-clock age of `requested_at` with provisional values (P13-4).
6. A No-op the controller cannot apply has no Phase 12 representation outside the closing-snapshot rule (P13-5).
7. The `episode_id` on a result is caller-supplied; the pipeline has no episode notion of its own.
8. The Safety Guard and containment are untouched (D-033 open); the controller has no containment path and must not acquire one through this package.

## 13. Acceptance criteria (specification section 9)

| # | Criterion | Evidence | Status |
|---|---|---|---|
| 1 | Only the controller applies actions | Agent/pipeline hold no adapter; adapter reached only via the controller; `ai_core` never imports `controller` | MET |
| 2 | Nine IDs and meanings preserved | Registry byte-identical (hash pin); allowlist derived from it; 9-way resolution test | MET |
| 3 | Explicit validated semantics; unsupported actions clearly reported | Lifecycle, result codes, `profile_unsupported` under the shipped adapter; never `applied` | MET |
| 4 | Verified, narrow, allowlisted Cowrie integration | No verified mechanism; adapter verifies nothing | **NOT MET** |
| 5 | No-op, safe baseline and Profile A distinct | Unit and end-to-end tests | MET |
| 6 | Duplicate, invalid, stale, rejected, failed handled safely | Tests in section 6; audit sanitized | MET |
| 7 | Actual outcomes recorded and represented to Phase 12 | Bridge is a checked identity; ledger agrees with the controller; formula unchanged (hash pins, Phase 11 hashes) | MET (with P13-5 open) |
| 8 | Failure preserves the last valid profile | Rollback tests; uncertain state fails closed | MET |
| 9 | No containment, host firewall or host control | Banned-word and name guards; no compose/firewall change | MET |
| 10 | Isolated Cowrie VM tests demonstrate profile changes and safe return | Not run; nothing to demonstrate | **NOT MET** |
| 11 | Phase 11 and 12 regression tests pass | Full suites (section 7): 1453 / 1213 passed, 0 failures in both venvs; every Phase 11/12 code and test file byte-identical to `e16f22f` (19 hash pins); Phase 11 simulator hashes reproduced | MET |
| 12 | Documentation and evidence complete | Contract, this report, evidence JSON, architecture and contract updates | MET |

## 14. Commands

```bash
git switch phase13-controller-action-execution
.venv/bin/python -m pytest -q -rs tests/unit/test_controller_unit.py tests/integration/test_controller_pipeline.py
.venv/bin/python scripts/phase13/run_phase13.py all
./.venv-ml/bin/python -m pytest -q -rs -p no:cacheprovider
.venv/bin/python -m pytest -q -rs -p no:cacheprovider
python3 -m compileall -q ai_core scripts tests controller
```

## 15. Decision

**BLOCKED.** The controller core meets criteria 1–3, 5–9 and 12 with tests that were actually run, and Phase 11 and 12 behaviour is preserved by hash pins and full regression runs (criterion 11, section 7). Criteria 4 and 10 cannot be met: the pinned Cowrie 3.1.5 deployment provides no supported runtime mechanism for a per-session deception change, the repository contains no concrete profile definitions, and no Cowrie VM test could run. Specification section 9 says that in exactly this situation the result is BLOCKED or NOT READY with the missing evidence documented; the missing items are P13-1 and P13-2 (owner decisions) and the lab run of section 8 (operator access). Nothing is marked implemented that was not exercised: no profile is implemented, and the shipped configuration reports every profile action as unsupported.

BLOCKED does **not** mean the controller is unfinished: everything in sections 2, 3, 6 and 9 is complete and tested, and a verified adapter can be added behind the existing protocol without changing the controller, the registry or Phase 12. Nothing has been committed or pushed.
