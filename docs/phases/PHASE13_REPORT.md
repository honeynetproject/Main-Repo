# Phase 13 Report — RL Controller and Deception Action Execution

> **Historical report (Phase 13, READY).** The verdict and the 77/77 lab evidence (2026-11-17, extension v1) are unchanged. Phase 13 v2 (2026-11-21 reconstruction (D-211–D-232, `docs/RECONSTRUCTION_PLAN.md`)) builds extension v3 on this mechanism.

**Date:** 2026-11-16 (first pass, checkpoint commit `b1852fb`), 2026-11-17 (second pass, owner-run VM/Kali lab tests and finalization; uncommitted) · **Branch:** `phase13-controller-action-execution` (from the Phase 12 completion commit `e16f22f`; nothing of the second pass is committed or pushed) · **Decision: READY** (section 16.7) — every acceptance criterion is supported by automated tests and, where the specification asks for it, by owner-run VM/Kali lab evidence (section 16.8), with the limitations of section 16.5
**Governing documents:** `docs/phases/PHASE13_SPECIFICATION.md`, playbook Phase 13, `DECISIONS.md` D-029 to D-031, D-103, D-106, D-110, D-113, D-122, D-123 and D-129 to D-135; contracts `docs/CONTROLLER_ACTION_EXECUTION.md` and `docs/COWRIE_EXTENSION.md`.

**History note.** Sections 1 to 15 record the first pass (checkpoint `b1852fb`, 2026-11-16) and are kept as project history. Where they differ from section 16 (second pass, lab results, decision), section 16 governs; superseded first-pass statements are marked *(superseded)* in place.

**In one paragraph (first pass, superseded by section 16).** Phase 12 was verified READY at `e16f22f` before any file changed. The RL Controller is implemented as a standard-library package in `controller/` and is the only component that applies actions: it re-validates every request, is idempotent, resolves the nine action IDs through the Phase 11 registry without restating them, keeps No-op, `SAFE_BASELINE` and `PROFILE_A` distinct, tracks each session's active profile apart from the Q-table, records request and final result separately, restores the last valid profile after a partial failure, fails closed, and hands real outcomes to the Phase 12 reward without changing it. What Phase 13 could **not** do is bind any profile to Cowrie: the audit of the pinned Cowrie 3.1.5 deployment found no supported runtime mechanism for a per-session behaviour change, the repository holds no concrete profile definitions, and the container runtime needs an interactive sudo this session did not have, so no Cowrie VM test ran. Under the only adapter it is honest to ship, every profile action is `rejected` / `profile_unsupported` and only No-op is `applied`. Acceptance criteria 4 and 10 are therefore unmet, and the specification's own rule makes the result **BLOCKED**, with the missing decisions listed in section 5.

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
| Lab procedure | `scripts/phase13/cowrie_lab_check.sh` | read-only fact gathering on the VM (not run; needs sudo) *(superseded: run by the owner on 2026-11-17, section 16.8)* |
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

*Status on 2026-11-17: P13-1 → D-129; P13-2 → D-130 (which also makes P13-3's initial `PROFILE_A` observable through the extension); P13-5 → D-131 (a late No-op with `request_expired` remains unrepresented); P13-6 → D-132; P13-7 → D-129 (adapter port 2224); P13-8 → D-133. P13-4 remains provisional without a decision entry.*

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

**Cowrie VM tests (specification section 5): NOT RUN** *(first pass; superseded: the owner ran the VM/Kali lab tests on 2026-11-17, all 77 check results passing in the final runs, section 16.8)*. The container runtime requires an interactive sudo password that this session did not have, and, independently, there is no mechanism to exercise: with the shipped adapter no profile can change Cowrie, so there is nothing a controlled session could observe. Section 8 gives the read-only procedure to record the deployment facts once an operator runs it.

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

1. **No profile changes Cowrie.** No verified mechanism, no profile definitions; every binding is unverified (P13-1, P13-2). *(Superseded by D-129/D-130 and section 16: `SAFE_BASELINE`, `PROFILE_A` and `PROFILE_G` are bound and lab-verified.)*
2. **No Cowrie VM test ran** (sudo; nothing to exercise). The isolation of the lab, the image digest and the running configuration were not re-verified in this session. *(Superseded: section 16.8.)*
3. The initial active profile is an assumption (P13-3). The controller cannot observe Cowrie's real state.
4. The controller is a library in one process: in-memory state and results, a JSONL audit file, no REST API, no persistence across restarts, no `action_results` table, no dashboard feed beyond the audit file.
5. Expiry uses wall-clock age of `requested_at` with provisional values (P13-4).
6. A No-op the controller cannot apply has no Phase 12 representation outside the closing-snapshot rule (P13-5).
7. The `episode_id` on a result is caller-supplied; the pipeline has no episode notion of its own.
8. The Safety Guard and containment are untouched (D-033 open); the controller has no containment path and must not acquire one through this package.

## 13. Acceptance criteria (specification section 9)

*First-pass assessment, kept as history; superseded by section 16.6.*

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

*First-pass decision, kept as history; superseded by section 16.7.*

**BLOCKED.** The controller core meets criteria 1–3, 5–9 and 12 with tests that were actually run, and Phase 11 and 12 behaviour is preserved by hash pins and full regression runs (criterion 11, section 7). Criteria 4 and 10 cannot be met: the pinned Cowrie 3.1.5 deployment provides no supported runtime mechanism for a per-session deception change, the repository contains no concrete profile definitions, and no Cowrie VM test could run. Specification section 9 says that in exactly this situation the result is BLOCKED or NOT READY with the missing evidence documented; the missing items are P13-1 and P13-2 (owner decisions) and the lab run of section 8 (operator access). Nothing is marked implemented that was not exercised: no profile is implemented, and the shipped configuration reports every profile action as unsupported.

BLOCKED does **not** mean the controller is unfinished: everything in sections 2, 3, 6 and 9 is complete and tested, and a verified adapter can be added behind the existing protocol without changing the controller, the registry or Phase 12. Nothing has been committed or pushed.

## 16. Second implementation pass (2026-11-17; D-129 to D-134)

**Authorization.** The owner approved design v3 (`docs/phases/PHASE13_COWRIE_EXTENSION_DESIGN.md`) and decisions D-129 to D-134 on 2026-11-17 and authorized implementation, delegating three details: early rejection of unauthenticated requests, fail-closed `SAFE_BASELINE` error paths, and an accurate D-133 compatibility statement. The decisions are entered in `DECISIONS.md` with that approval. Nothing is committed.

### 16.1 Implemented

| Stage | Result |
|---|---|
| Decisions | D-129 to D-134 recorded (dated 2026-11-17); D-129 changes D-060's image to a project image built from the same digest; D-133 redefines the OpenAPI `ActionStatus` as the pending shape |
| Extension core | `cowrie/extension/cdpcontrol_core.py`: pins (`getCommand` source SHA-256 `65b935ba…`, 15-name deny set computed from the live command table), registry with liveness-only expiry, resolution, request validation, token check, global unauthenticated limiter |
| Hook | `cowrie/extension/cdpcontrol_hook.py`: pin verification and the `getCommand` wrapper. Fail closed: a session-lookup or registry failure denies the 15 egress names, counts the error and turns `hook_ok` false (owner item 2) |
| Endpoint | `cowrie/extension/cdpcontrol_http.py`: authentication in `Request.gotLength`, the first point after the headers are parsed and before any body byte is buffered (owner item 1); 411 for transfer codings and body-less POSTs; 413 above 4,096 bytes; chunk counter; 4,096-byte header cap; 5 s idle timeout; 16/4 connection caps; Twisted's disk-spill path never reached |
| Plugin and image | `cowrie/extension/cdpcontrol.py`; `cowrie/Dockerfile` (FROM the pinned digest; runs the trial suites during the build); image-level config `cowrie/config/cowrie.cfg` → `/etc/cowrie/cowrie.cfg`; six Profile G templates |
| Controller | `controller/cowrie_http_adapter.py` (POST then read-back; token never surfaces); `controller/core.py` instance-change reset, `observed_previous` correction, `session_not_found` (status `expired`), `closed_at_adapter`; `controller/adapter.py` optional `decision_id`, `instance_id`, `observed_previous`; `controller/reward_bridge.py` D-131 |
| Contracts | `openapi.yaml`: `ActionResult` (equal to the JSON schema, test-enforced), pending `ActionStatus`, `oneOf` with `status` discriminator, extension paths on `cowrie:2224` with a bearer scheme; `api-contract.md` section 5 (D-133 compatibility, owner item 3) |
| Deployment files | `compose.yaml`: `cowrie` builds the project image, static `172.28.0.10`, `control_plane` `ipam` `172.28.0.0/24`, token from `.env`, no new published port; `.env.example`: `CDP_CONTROL_TOKEN`, `CDP_CONTROL_URL`, `CDP_EXTENSION_COMMIT` |
| Lab tooling | `scripts/phase13/cowrie_lab_check.sh` (quoting fix; N1/N4/N6 facts; read-only); `scripts/phase13/cowrie_lab_test.py` (`kali`, `vm-network`, `sessions`, `liveness`, `restart`, `import-kali`) |
| Documents | `docs/COWRIE_EXTENSION.md` (new), `CONTROLLER_ACTION_EXECUTION.md` section 11, `ARCHITECTURE.md` 3.7, `CLAUDE.md`, the approved design copied into the repository with implementation notes |

### 16.2 Findings and deviations during implementation

1. **Cowrie already blocks non-global targets.** All five egress commands resolve through `cowrie/core/network.py` `resolve_allowed`, which refuses 172.16.0.0/12, 10.0.0.0/8, 127.0.0.0/8 and every other non-global address. The design's statement that an attacker inside the honeypot can reach the control endpoint through Cowrie's commands was wrong for 3.1.5. The token and limits remain as defence in depth; D-134's rationale was corrected (its decision text is unchanged).
2. **The mounted `data/cowrie/etc/cowrie.cfg` is not writable** by the working user (owned by the container user, host `dnsmasq`). The extension section is baked into the image as `/etc/cowrie/cowrie.cfg`, which Cowrie reads before the mounted file. The mounted file is unchanged. *(Superseded for the mounted file on 2026-11-17: the owner added `idle_timeout = 180` and `interactive_timeout = 1200`, recorded as D-135; see finding 14. The extension section is still image-level only.)*
3. **`request.method` is not set when `gotLength` runs** (Twisted sets it later), so the POST check reads the method the channel already parsed. Found by a failing trial test (a chunked POST returned 422 instead of 411); the build tests guard it.
4. **Methods other than GET, HEAD and POST get 501** from Twisted, not the design's 405.
5. **Limiter.** The tenth failure in the window still receives its 401; afterwards unauthenticated requests are closed without a reply. The design's idea of shortening idle timeouts while throttled was dropped because it would also affect authenticated clients.
6. **Allowlist follows the adapter.** The first-pass controller read `supported_profiles()` once at construction; with the HTTP adapter a later loss of `hook_ok` would have surfaced as `failed`/`adapter_unavailable` instead of `rejected`/`profile_unsupported`. The controller now asks the adapter on every request (the adapter caches `/health` for 5 s), and an error counts as nothing supported. Found in the diff review.
7. **Trial modules renamed** to `cdpcontrol_trial.py` and `cdpcontrol_hook_trial.py`: the first full-suite run failed at collection because plain `pytest` picked up `*_test.py` files that need Twisted.
8. **Host observation (not changed).** The VM's NAT adapter `ens33` (192.168.23.130) is up and holds the default route, so the honeypot currently has a path to the internet; the playbook asks for it to be disconnected during isolated experiments. The lab interfaces are `ens37` (10.77.10.10) and `ens38` (10.77.20.10), not the `ens33`/`ens34` of the Phase 0 plan. `172.28.0.0/24` is unused on the host (existing bridges: 172.17/16, 172.18/16, 172.19/16).
9. **Image build failed at the byte-compile step (found by the owner's first build, fixed 2026-11-17).** The pinned base image byte-compiles `/cowrie/cowrie-git/src` as root before its own `USER 999:999` line, so every `__pycache__` directory under `src` is `root:root 0755` (read from the image's own layer metadata: `src/cowrie/output/` is `999:999`, `src/cowrie/output/__pycache__/` is `0:0`). The project Dockerfile ran `compileall` as 999, which cannot add `.pyc` files there (`PermissionError: [Errno 13]`). Fix in `cowrie/Dockerfile`: only the compile step runs as `USER 0:0`, then `USER 999:999` is restored for the trial suites and for runtime. The step now names the six extension modules instead of the directory, because the base `.pyc` files are checked-hash (built with `SOURCE_DATE_EPOCH`) and compileall would otherwise rewrite all 39 stock output-plugin `.pyc` files as root. No ownership or permission changes, no new writable paths; the digest, extension code, hook verification and both trial suites are unchanged.
10. **Authenticated `/health` returned HTTP 500 (found by the owner in the running container, fixed 2026-11-17).** The plugin read `getattr(cowrie, "__version__")`. In Cowrie 3.1.5 the package `__init__` binds `__version__` to the generated module `cowrie._version` (`import cowrie._version as cowrie_version; __version__ = cowrie_version`), so a module object entered the health metadata and `json.dumps` raised `TypeError: Object of type module is not JSON serializable`. Unauthenticated requests were unaffected (401 before any serialisation). Fix: `cdpcontrol_core.cowrie_version()` reads the string from `cowrie._version.__version__` (`'3.1.5'` in the pinned image, generated by setuptools-scm at the image build), falls back to the package attribute only when it is itself a version string, and returns None for anything else (module, tuple, number, empty or implausible string, an import or attribute lookup that raises). `cdpcontrol_core.health_info()` builds the same seven static fields the plugin built before, and `start()` now calls it. No endpoint, authentication, limit, hook or controller change. The earlier endpoint tests had supplied `cowrie_version` by hand, which is why they missed it; the new tests build the metadata through `health_info()`, and an in-image test starts the real plugin.
11. **Lab-script template comparison: `ESC[4l` (found in the owner's first lab runs, fixed 2026-11-17).** The first `sessions` run (2026-11-17T13:24:50Z) failed all seven `L3.G.*` checks and the first `liveness` run (14:58:07Z) failed L5.1, although Cowrie printed the templates. Cowrie's shell writes `ESC[4l` (insert mode off) before each command's output and `ESC[4h` before its prompt, so `SshSession.run` returned the template behind `ESC[4l` and the exact comparison could never succeed. Verified in the Cowrie TTY recording of the liveness session `d9a04e83119f` (all 15 minutes printed the template) and in the raw sessions output (all six commands equal their templates once `ESC[4l` is removed). Consequence: `L3.G.S2` and `L3.S.G`, which require output to differ from the templates, passed without testing anything in that run. Fix in `scripts/phase13/cowrie_lab_test.py`: `matches_template()` removes only set/reset-mode sequences (CSI … `h`/`l`) and then applies the unchanged exact line-by-line comparison; cursor movement, erase, colour and every other control character are kept and still fail. It is used by `L3.G.<command>`, `L3.G.args`, `L3.G.S2`, `L3.S.G` and L5.1; `L3.exec` (a substring check) is unchanged. No extension or Cowrie change.
12. **L5.1 diagnostics (2026-11-17).** The original 15-minute loop kept a single Boolean, and an exception aborted the whole run without a result. `liveness_activity()` now records, for every minute, the time, the elapsed seconds, the output, whether the SSH process was still alive and any exception or timeout; a failed minute also records the expected template, the first differing line and the control sequences in the output. The pass rule is unchanged: every minute must match. An exception or an exited SSH process stops the loop and fails L5.1, and L5.2/L5.3 are then recorded as failed "not evaluated" (before, that path crashed before L5.2). Raw text goes only to the git-ignored report.
13. **B6 `wget &` (2026-11-17).** In the `sessions` run of 2026-11-17T15:21:09Z, B6 was the only failure. Stock Cowrie 3.1.5 dispatches a backgrounded `wget` without printing its usage line (S2's terminal output was empty), so the terminal-signature rule used for the other bypass checks (`Usage: wget` absent in S1 and present in S2) cannot judge it. B6 is now evaluated after the sessions close, from Cowrie's JSONL log with exact `input == "wget &"` matching: S1 has `cowrie.command.input` and `cowrie.command.failed` for it; S2 has `cowrie.command.input` and no `cowrie.command.failed`. `wget &` is still sent to both sessions, B1–B5 and B7–B14 keep the terminal rule, and B6 is added exactly once. This establishes only that Cowrie's command dispatcher rejected the command in S1 (`SAFE_BASELINE`) and did not reject it in S2 (stock). It is **not** evidence that a download was blocked, nor that any download or network connection happened. In the final run, neither session has a URL download event; their two `cowrie.session.file_download` events are Cowrie saving the redirect `echo wget > /tmp/cdp_dl.sh`.
14. **Cowrie session timeouts (D-135, approved 2026-11-17).** The owner added `idle_timeout = 180` and `interactive_timeout = 1200` to the mounted `data/cowrie/etc/cowrie.cfg` (file last modified 14:35 UTC). `idle_timeout = 180` restates the bundled default (the shell closes a session after 180 s without input; input resets it). `interactive_timeout` replaces the 300 s code fallback and, in Cowrie 3.1.5, is a hard limit on SSH connection age: the SSH transport arms it after authentication and nothing resets it on activity (Cowrie `src/cowrie/ssh/transport.py`, Twisted `TimeoutMixin`). L5 needs about 1,080 s (15 minutes of activity, then the 180 s idle close), which 300 s makes impossible; the liveness session started at 14:40Z lasted 1,080.7 s, so the final L3, L5, B and L7 runs ran under the new value. Operational impact: every SSH session, active or not, is closed 20 minutes after authentication.

### 16.3 Tests

| Suite | Result |
|---|---|
| `tests/unit/test_cowrie_extension_core.py` (new) | 59 passed: T1–T13 (32, incl. T9: a session active far beyond 2 × `idle_timeout` keeps its profile) and T14 (27, finding 10): the version string is read from a byte-exact copy of the pinned image's generated `_version.py` (SHA-256 checked) laid out as Cowrie 3.1.5 binds it; 13 unexpected values and 6 unavailable cases (including an import or attribute lookup that raises) give None, never an object; `health_info()` keeps all seven fields and is JSON-serialisable; the plugin's `start()` builds its metadata with `health_info()` |
| `tests/unit/test_cowrie_extension_hook.py` (new) | 7 passed (stand-in class; fail-closed lookup and registry failures; pin rejection) |
| `tests/unit/test_cowrie_http_adapter.py` (new) | 11 passed (A1–A7 over real HTTP against a fake extension) |
| `tests/unit/test_controller_unit.py` | 99 (was 92): R1–R3, R5, D-131, dynamic allowlist, OpenAPI equality (skipped in `.venv`: no PyYAML) |
| `tests/integration/test_controller_pipeline.py` | 14 (was 12): P1 pipeline through `CowrieHttpAdapter` with a backend restart; P2 closing transition; 19 Phase 11/12 hash pins hold |
| Extension trial suites, Twisted 26.10.0 (scratch venv), after finding 10 | 14 passed (the 12 below plus two `/health` metadata tests: `ControlState.health()` built from `health_info()` round-trips through JSON with every field, and over HTTP gives 200 JSON with a string or null `cowrie_version` and 401 without the token, for the 3.1.5 layout, no Cowrie, and the real import); 5 skipped (real-Cowrie tests, image only) |
| Extension trial suites, Twisted 26.10.0 (scratch venv) | 12 passed (API; H1–H8: malformed lines, 1 MiB binary flood, incomplete request, oversized headers, oversized body refused before buffering, chunked/missing length 411, 401 before 413, connection caps with another peer served, unauthenticated flood with authenticated requests unaffected); 2 skipped (real-Cowrie hook tests, which run only in the image build) |
| In-image trial suites after finding 10: replay of the Dockerfile steps on the pinned image | **19 passed, 0 skipped**, as uid 999. The 5 new tests include `RealPluginHealthTests`, which starts the real plugin (`Output()`, so `start()` reads the real `cowrie._version`) and queries `/health` over loopback HTTP: authenticated 200, `application/json`, `cowrie_version` `"3.1.5"` (a string equal to `cowrie._version.__version__`), unauthenticated 401. With the pre-fix lookup restored in a throwaway copy of the same tree, those tests fail with `500 != 200`, `<module 'cowrie._version' …> != '3.1.5'` and `TypeError: Object of type module is not JSON serializable`, the owner's observation. Not `docker build` (16.4) |
| In-image trial suites: replay of the Dockerfile steps on the pinned image (2026-11-17, after finding 9) | **14 passed, 0 skipped**, run as uid 999 on the image's Python 3.13.5 and Twisted 26.10.0. These include the two real-Cowrie hook tests: the pinned `getCommand` hash and the 15-name deny set match the Cowrie 3.1.5 code in the image. Method: the 52 layers of `cowrie/cowrie:3.1.5@sha256:797d45ca…` (linux/amd64) were fetched from Docker Hub, checked against their digests and applied in order (no whiteouts) inside an unprivileged user namespace that keeps uid 0 and uid 999 distinct. The Dockerfile's COPY steps were applied with the same owners, then each RUN step's exact argv was run as the same uid from `/cowrie/cowrie-git` with the image's environment and no network. The original order reproduces the owner's `PermissionError`. With the fix, the root step adds exactly six `.pyc` files (`0:0 0644`) and nothing else; the trial step exits 0. This is not `docker build`: the real build is still owner-run (16.4) |
| Full suites after finding 10 (final code) | `.venv-ml`: **1539 passed, 0 failed, 1 skipped, 2 xfailed** (725 s); the Phase 9 CPU-latency test, which failed in the run below, passed in this one (it sits at its budget on this VM). `.venv`: **1298 passed, 0 failed, 135 skipped** (75 s). Both are the earlier counts plus the 27 new T14 tests; skips unchanged |
| Full suite, `.venv-ml` | **1511 passed, 1 failed, 1 skipped, 2 xfailed** (761 s), final code. Before the second pass: 1453 passed. +58 is the 59 new repository tests minus the one that failed below. The skip and the strict xfails predate Phase 13. **The failure** is the Phase 9 CPU-latency test `test_router_real.py::test_router_overhead_over_the_phase8_adapter_is_small` (router median overhead over the direct model call must be < 25 ms; measured 25.8 ms). Phase 13 never touched it or `ai_core/` (byte-identical to `e16f22f`). Rerun in isolation: 3/3 failed (26.4–27.0 ms). Same test on a clean `git archive e16f22f` tree against the same model, same machine, same hour: 2/3 failed (24.4–27.2 ms). The machine currently sits at the budget; not a Phase 13 regression. The test was not edited |
| Full suite, `.venv` | **1271 passed, 0 failed, 135 skipped** (68 s), final code. Before the second pass: 1213 passed, 134 skipped. +58 passed is the 59 new repository tests minus the OpenAPI test, which is the one new skip (no PyYAML); the other skips are unchanged |
| `python3 -m compileall -q ai_core scripts tests controller cowrie` | exit 0 |
| Evidence `run_phase13.py all` | identical content across runs and venvs (only the interpreter line differs) |
| Phase 11/12 | `git diff --stat e16f22f -- ai_core/` empty; pins hold |
| `tests/unit/test_cowrie_lab_script.py` (new; findings 11–13) | 93 passed in both venvs. `matches_template`: `ESC[4l` and other set/reset-mode sequences are ignored; genuinely incorrect output still fails (stock output, one changed character, missing or extra lines, leading whitespace, cursor, erase and colour sequences, backspace, bell, a broken sequence); without terminal sequences the rule equals the old one. L5.1 diagnostics: minute, expected text, actual output, SSH state, timeout and exception; L5.2/L5.3 never pass after an abort. B6: the pass case, a missing S1 failed event, a missing S1 or S2 input event, an S2 failed event, and 11 near-miss commands that never match. `cmd_sessions` and `cmd_liveness` run end to end against stand-ins (B6 added once; every other B check keeps its terminal rule). Deliberate breakages of the script: 19 of 20 caught; the 20th could not change any result |
| Phase 9 CPU-latency test during the final audit (2026-11-17) | Fails, environmental: router overhead 25.2 ms in the ML subset run, 38.0 ms in the final full run, 26.8 ms and 26.8 ms in isolation; on an untouched `git archive e16f22f` tree against the same model in the same hour, 27.0 ms and 29.2 ms (load average about 3). `ai_core/` is identical to `e16f22f`; not a Phase 13 regression. The test was not edited |
| ML environment during the final audit | The first full `.venv-ml` rerun stopped producing output when the per-user `/tmp` quota was exhausted (pytest temporary directories) and is not counted. The 21 test files that skip without torch, plus the pipeline pin test, were then run in `.venv-ml`: 616 passed, 1 failed (the Phase 9 latency test), 1 skipped, 2 xfailed |
| Final verification after finalization (2026-11-17) | `.venv`: **1391 passed, 0 failed, 135 skipped** (77 s; the skips are the libraries absent from that venv: numpy, jsonschema, torch, pyarrow, PyYAML, plus the pinned-input test). `.venv-ml`, with temporary files on the home volume instead of `/tmp`: **1631 passed, 1 failed, 1 skipped, 2 xfailed** (919 s). The failure is the Phase 9 latency test (router overhead 38.0 ms in this run); the skip and the strict xfails predate Phase 13. Both are the earlier second-pass counts plus the 93 tests of `test_cowrie_lab_script.py`. Phase 13 tests, schema and guard tests in `.venv-ml`: 372 passed, 0 skipped |

### 16.4 VM/Kali lab tests: prerequisites and procedure (historical; results in 16.8)

*Written before the owner's lab runs and kept as history. The prerequisites below were met on 2026-11-17, the owner ran every test in the table, and the results are in section 16.8.*

None of the lab tests could run in this session. Missing prerequisites, exactly:

1. **Docker access.** `docker` needs an interactive `sudo` password (`permission denied` on `/var/run/docker.sock`). Without it the image cannot be built with Docker, the network cannot be recreated, and no container fact can be read. Both trial suites, including the two real-Cowrie hook tests, have since passed in a replay of the build steps on the pinned image (16.3), but that does not replace the Docker build.
2. **Token and URL.** `.env` has no `CDP_CONTROL_TOKEN` and no `CDP_CONTROL_URL` (checked by key name only). Without the token the plugin will not start.
3. **Maintenance window.** Recreating `control_plane` with `ipam` needs `docker compose down` and `up` (sessions in progress are lost; the JSONL log is kept).
4. **Kali.** N2/N3 must run on Kali (10.77.10.20); this session has no access to it.

| Lab test | Status before the owner's runs (results: 16.8) |
|---|---|
| Image build (incl. `cdpcontrol_hook_trial` against the real class, `cdpcontrol_trial` in the image) | owner's first build failed at the compile step (finding 9, fixed); the owner then built and ran the image and found the `/health` 500 (finding 10, fixed). `docker compose build` with the finding 10 fix not yet run. Build steps replayed on the pinned image: 19/19 trial tests passed (16.3) |
| N1 controller reaches 2224; N4 not published; N5 survives recreation; N6 no subnet overlap | not run (host-side subnet check done read-only: free) |
| N2/N3 Kali cannot reach 2224 | not run |
| L1 health and template hashes; L3 S1/S2 isolation for G, SAFE_BASELINE, A; exec session; close → 404 | not run |
| L4 in-container reach | not run |
| L5 liveness 15 min, then idle close | not run |
| L6 recreation reconciliation | not run |
| L7 JSONL audit comparison | not run |
| B1–B14 bypass matrix | not run |

Procedure for the owner, on the VM from the repository root:

```bash
python3 -c "import secrets; print(secrets.token_urlsafe(32))"   # put the value in .env as CDP_CONTROL_TOKEN (never paste it elsewhere)
echo 'CDP_CONTROL_URL=http://172.28.0.10:2224' >> .env
sudo docker compose build cowrie
sudo docker compose down && sudo docker compose up -d cowrie
sudo scripts/phase13/cowrie_lab_check.sh > reports/phase13/cowrie_lab_check.txt
.venv/bin/python scripts/phase13/cowrie_lab_test.py vm-network
.venv/bin/python scripts/phase13/cowrie_lab_test.py sessions
.venv/bin/python scripts/phase13/cowrie_lab_test.py liveness --minutes 15
.venv/bin/python scripts/phase13/cowrie_lab_test.py restart
.venv/bin/python scripts/phase13/cowrie_lab_test.py vm-network          # after the restart: N5
```

On Kali: `python3 cowrie_lab_test.py kali --out phase13_kali_network.json` (optionally again with a temporary route and `--label routed`, removing the route afterwards), then on the VM `cowrie_lab_test.py import-kali phase13_kali_network.json`.

### 16.5 Limitations and risks (after the lab)

Superseded entries of the pre-lab list are kept and marked.

- ~~No profile has been exercised against the real Cowrie; `applied` from the HTTP adapter has been verified only against the in-test fake extension.~~ *Superseded 2026-11-17:* `SAFE_BASELINE`, `PROFILE_A` and `PROFILE_G` were applied with read-back and their behaviour observed in the deployment (16.8).
- **B–F are unsupported** (D-130). Actions 3–7 are rejected `profile_unsupported` and never `applied`; this is shown by automated tests, and the rejection through the real extension was not exercised in the lab.
- **Image provenance.** `/health` reports `extension_commit: unknown` (the image was built without `CDP_EXTENSION_COMMIT`) and the build log was not retained. The deployed image is consistent with this tree (every extension and template file is older than the container start, the template hashes and the `getCommand` pin match), but it is not proven to have been built from it. The in-build trial suites (H1–H8 and the real-Cowrie hook pins) are inferred to have passed because the image exists and its Dockerfile runs them.
- **Live Phase 12 hand-off not exercised.** The controller is a library, not wired into `ai_core.ingest`; real outcomes reach the Phase 12 reward only in tests.
- **ML-environment rerun.** The first full `.venv-ml` rerun of the final audit was incomplete because the per-user `/tmp` quota was exhausted (16.3). A full run after finalization, with its temporary files on the home volume, completed: 1631 passed, 1 failed (the Phase 9 latency test), 1 skipped, 2 xfailed. Full `.venv-ml` runs need more temporary space than `/tmp` currently leaves.
- **Phase 9 latency test** fails on this VM (router overhead 25–29 ms against a 25 ms budget) and fails equally on the untouched Phase 12 baseline; environmental.
- **Windows host firewall** was not directly tested. No Phase 13 component runs on or reaches the Windows host (code inspection, banned-word guards).
- **Internet path.** The VM's NAT interface `ens33` holds the default route, so the honeypot has a path to the internet and stock-profile commands (`wget`, `curl`) may perform real downloads. Phase 13 did not create this; the playbook asks for the honeypot to be disconnected during isolated experiments.
- **SSH session limit (D-135).** Every SSH session is closed 20 minutes after authentication, active or not; idle sessions close after 180 s.
- **Host facts predate the final instance.** The read-only host check (N4, N6, mounts, user, ports, engine) ran at 13:19:50Z on instance `9016f5d0…`; N1, N5 and L1 ran on `07a364a0…`. After the D-135 edit Cowrie was started again before the L3, L5, B and L7 runs (the 14:40Z liveness session outlived 300 s); that instance's ID is not recorded in the sessions and liveness reports. The Kali checks, sessions and liveness ran against the final deployment.
- Lab coverage is per session and per command for the bound profiles; non-template commands under `PROFILE_G` and non-egress commands under `SAFE_BASELINE` are covered by unit tests only. Telnet is disabled in this deployment and untested.
- The pinned `getCommand` hash, the deny set and the method check in `gotLength` (Twisted's private `_command`) must be re-verified after any Cowrie or Twisted change; the build tests fail if they break.
- After an unexpected Cowrie exit, Phase 7 keeps the dropped sessions `active` (no inactivity timeout by design). A Cowrie restart ends every session in progress.
- A No-op never contacts the extension, so an extension restart is detected at the next profile action; until then a No-op result reports the profile the controller last knew.
- `which`, `ls` and `isCommand` still show the suppressed binaries; template realism is an owner judgement.
- P13-4 (`max_request_age_s = 60`, `clock_skew_s = 5`, `adapter_deadline_s = 5`) remains provisional with no decision entry. A late No-op with `request_expired` still has no Phase 12 representation (P13-5 residual after D-131).
- The library controller has no REST service, no persistence across restarts and no `action_results` table.

### 16.6 Acceptance criteria (final)

*Pre-lab status (superseded): criteria 1–3, 5–9, 11 and 12 met; criterion 4 implemented and unit/trial-tested but not verified on the deployment; criterion 10 not met.*

| # | Criterion | Status | Evidence (automated / lab) |
|---|---|---|---|
| 1 | Only the controller applies actions | MET | Automated: the agent holds no adapter, the adapter is reached only through its protocol, `ai_core` never imports `controller`. Lab: all 7 profile results of the final sessions run came through `RLController` and `CowrieHttpAdapter`; 401 without the token (N1d); Kali cannot reach 2224 directly or routed (N2/N3); commands inside the honeypot cannot reach the endpoint (L4) |
| 2 | Nine IDs and meanings preserved | MET | `ai_core/` identical to `e16f22f`; 19 SHA-256 pins hold (the registry is one); nine-way resolution and derived-allowlist tests |
| 3 | Explicit validated semantics; unsupported actions clearly reported | MET | D-130 (B–F undefined and unsupported); the extension reports exactly `PROFILE_A`, `PROFILE_G`, `SAFE_BASELINE` (N1c); automated tests show actions 3–7 rejected `profile_unsupported`, never `applied` |
| 4 | Verified, narrow, allowlisted Cowrie integration | MET | Lab: `hook_ok` true with the pinned `getCommand` hash and base digest (N1b), template hashes equal the repository (L1), `PROFILE_G`, `SAFE_BASELINE` and `PROFILE_A` applied with read-back (L3.G0, L3.S0, L3.A0). Automated: extension, hook and adapter tests; trial suites. Provenance limitation in 16.5 |
| 5 | No-op, safe baseline and Profile A distinct | MET | Automated: unit and end-to-end tests. Lab: egress suppressed under `SAFE_BASELINE` (B1–B14), running again and the static baseline restored under `PROFILE_A` (L3.A, L3.A.egress) |
| 6 | Duplicate, invalid, stale, rejected, failed handled safely | MET | Automated: duplicates, concurrency, malformed, stale, adapter errors. Lab: closed and stale sessions expire as `session_not_found` (L3.close, L5.3, L6.2) |
| 7 | Actual outcomes recorded and correctly represented to Phase 12 | MET | Automated: reward-bridge and D-131 tests, ledger agrees with the controller, formula unchanged. Lab: the controller audit records the real outcomes. Live hand-off not exercised (16.5) |
| 8 | Failure preserves the last valid profile | MET | Automated: rollback, failed restore, uncertain state fails closed. Lab: after the extension restart the controller reset its state and applied nothing (L6.2, L6.3) |
| 9 | No containment, host firewall or host control | MET | Guards and a scan of every changed file; read-only host check: user 999:999, no added capabilities, not privileged, only 2222 published, no listener or NAT rule for 2224, no nft rule for the controller, `FORWARD` policy `DROP`; Kali N2/N3. Windows host: inspection only (16.5) |
| 10 | Isolated VM tests demonstrate the supported profile changes and safe return | MET | Lab: sessions 55/0, liveness 4/0, restart 6/0, network 6/0, Kali 3/0 and 3/0 (16.8), under the D-135 configuration |
| 11 | Phase 11 and 12 regression tests pass | MET | Every Phase 11 and 12 test passes in both venvs (full suites: `.venv` 1391 passed; `.venv-ml` 1631 passed, 1 failed); 19 pins hold; `ai_core/` identical to `e16f22f`; Phase 11 simulator hashes reproduced. The only failing test is the Phase 9 latency test (environmental, 16.3) |
| 12 | Documentation and evidence complete | MET | This report (16.8 lab results, findings 11–14), D-129 to D-135, `CONTROLLER_ACTION_EXECUTION.md`, `COWRIE_EXTENSION.md`, the design notes, `phase13_cowrie_lab.json`; raw outputs in the git-ignored `reports/phase13/` |

### 16.7 Decision

*Pre-lab decision (superseded): BLOCKED, because the image had not been built with Docker and the VM/Kali lab tests of 16.4 had not run (missing: Docker access, the token and URL in `.env`, a maintenance window for the network change, Kali access).*

**READY.** All twelve acceptance criteria are supported by tests that were actually run and, where the specification asks for deployment evidence, by the owner-run VM/Kali lab tests of 2026-11-17 (77 of 77 check results passing in the final runs). The bound profiles are exactly those of D-130 (`SAFE_BASELINE`, `PROFILE_A`, `PROFILE_G`); B–F are reported as unsupported, never applied. The lab ran under the session timeouts recorded as D-135. Phase 11 and Phase 12 are unchanged. The limitations and risks of section 16.5 are accepted, not resolved: notably the unproven image provenance, the unexercised live Phase 12 hand-off, the untested Windows host firewall and the VM's internet route. Nothing of the second pass is committed or pushed; committing needs the owner's approval.

### 16.8 VM/Kali lab results (owner-run, 2026-11-17)

Summaries: `docs/phases/evidence/phase13_cowrie_lab.json` (pass/fail only). Raw outputs: the git-ignored `reports/phase13/` (`cowrie_lab_*.json`, `cowrie_lab_check.txt`, the Kali files); copies of the sessions report and the evidence file taken before the final sessions run are in `reports/phase13/preserved/`. All times UTC.

**Deployment (read-only host check, 13:19:50Z).**

| Fact | Value |
|---|---|
| Docker engine | 29.9.2 (API 1.56) |
| Image | `autonomous-deception/cowrie:3.1.5-cdp1`, image ID `sha256:1caacebe7b424c6be76c5775b21553b0203408e70781edec05f0dda2077cb120`; labels `version=cdp-cowrie-ext-v1`, `revision=unknown`, `base=sha256:797d45ca8823d313bec0994232b982f3b99412d4e68e234608d6c1f78d32e3fe` |
| Container | user `999:999`, `cap_add` empty, not privileged; mounts `data/cowrie/etc` → `etc` read-only and `data/cowrie/var` → `var` read-write; published port only `2222/tcp` on 10.77.10.10 (2223 exposed by the image, not published) |
| Networks | `control_plane` 172.28.0.0/24, Cowrie at 172.28.0.10, gateway 172.28.0.1; `management_plane` 172.19.0.0/16; `bridge` 172.17.0.0/16; no overlap (N6) |
| Host | `ens33` 192.168.23.130/24 with the default route (NAT), `ens37` 10.77.10.10/24, `ens38` 10.77.20.10/24; nothing listens on 2224, no NAT rule mentions 2224, `docker port` lists only 2222 (N4); `FORWARD` policy `DROP`; nftables rules mentioning the controller: 0 |
| Effective Cowrie configuration | `hostname` svr04; `txtcmds_path` txtcmds; `contents_path` unset; `idle_timeout` 180; SSH version `SSH-2.0-OpenSSH_9.2p1 Debian-2+deb12u3`; Telnet disabled; `output_cdpcontrol` enabled, `tcp:2224:interface=172.28.0.10`, templates `cdp/templates/profile_g`; token set. The script printed Cowrie's version as a module object (the 3.1.5 quirk of finding 10; the script now prints the string and `interactive_timeout`); `/health` reports `3.1.5` |
| Extension `/health` | `hook_installed` and `hook_ok` true; `supported_profiles` `PROFILE_A`, `PROFILE_G`, `SAFE_BASELINE`; `pinned_getcommand_sha256` `65b935ba…c1d1`; `template_set` `cdp-g-templates-v1`; `extension_commit` unknown; 401 without the token |
| Session timeouts (D-135) | mounted file last modified 14:35Z: `idle_timeout = 180`, `interactive_timeout = 1200`, in effect for the L3, L5, B and L7 runs (finding 14) |

**Cowrie instances.** `9016f5d007bfae8f` (started 13:18:43Z; host check and the pre-restart half of L6); `07a364a0fcb45f47` (started 13:32:23Z by the L6 recreation; N1–N5 and L1). After the D-135 edit Cowrie was started again before the 14:40Z liveness run; that instance's ID is not recorded.

**Final results.**

| Section | Run | Result | Checks |
|---|---|---|---|
| `restart` | 13:32:45Z | 6 passed, 0 failed | L6.0 G applied under `9016f5d0…`; L6.1 same URL, new instance `07a364a0…`; L6.2 pre-restart session `expired`/`session_not_found`, never applied; L6.3 `adapter_instance_changed` recorded and state reset; L6.4 `cowrie.session.closed` for the old session; L6.5 a new session applied normally |
| `network_vm` | 13:34:11Z | 6 passed, 0 failed | N1 controller reaches the extension with the token; N1b `hook_ok`; N1c bound profiles; L1 template hashes equal the repository; N1d 401 without the token; N5 new `instance_id` after recreation |
| `liveness` | 15:40:13Z | 4 passed, 0 failed | L5.0 G applied; L5.1 the template every minute for 15 of 15 minutes (60 to 900.6 s), SSH alive throughout, no exception or timeout; L5.2 idle session closed by Cowrie; L5.3 the extension no longer holds it |
| `sessions` | 15:59:53Z | 55 passed, 0 failed | L3.0 stock egress usage in S2; L3.G0 G applied with read-back; `L3.G.<command>` ×6 exact templates; L3.G.args; L3.G.S2 S2 stock; L3.S0 `SAFE_BASELINE` applied; B1 ×15, B2–B5, B7 ×2, B8, B9, B10 ×2, B11, B12 ×2, B13 ×2 suppressed in S1 and running in S2; B14 ×2 not a bypass; L3.S.G templates cleared; L4; L3.A0, L3.A, L3.A.egress; L3.exec; L3.close; L3.S2live; B6; L7 ×3 |
| `network_kali_direct` | Kali 16:11:01Z, imported 16:17:40Z | 3 passed, 0 failed | 10.77.10.10:2222 open; 10.77.10.10:2224 refused; 172.28.0.10:2224 `error:101` (network unreachable) |
| `network_kali_routed` | Kali 16:14:26Z, imported 16:17:40Z | 3 passed, 0 failed | with a temporary route to 172.28.0.0/24 via 10.77.10.10 (removed afterwards, per the owner): 10.77.10.10:2222 open; 10.77.10.10:2224 refused; 172.28.0.10:2224 timeout |

Total: 77 check results in the final runs (6 + 6 + 4 + 55 + 3 + 3), all passed.

**Details from the raw reports.**

- **Controller results (final sessions run, 7):** `PROFILE_G` on S1 `applied`/`profile_applied`; `SAFE_BASELINE` on S1 `applied`; `PROFILE_A` on S2 `applied`/`profile_already_active`; `PROFILE_A` on S1 `applied`; `PROFILE_G` on the exec session `applied`; `PROFILE_G` on the closed S1 `expired`/`session_not_found` (`profile_applied` false); `PROFILE_G` on S2 `applied`. Every `applied` was verified by read-back.
- **L4:** `wget` from the stock session to `http://172.28.0.10:2224/internal/v1/health` was refused by Cowrie ("unable to resolve host address"), `nc` printed nothing, the extension's unauthorized counter stayed at 0, and `PROFILE_A` on S2 was applied in parallel.
- **L7:** S1 140 `cowrie.command.input` and 27 `cowrie.command.failed` events; S2 122 inputs and 0 failed; S1 has `cowrie.session.closed`.
- **B6 (`raw.B6_evidence`):** S1 input `wget &` true, S1 failed `wget &` true, S2 input `wget &` true, S2 failed `wget &` false; terminal output S1 `-bash: wget: command not found`, S2 empty. Basis recorded with it: "exact cowrie.command.input / cowrie.command.failed events; not evidence of any download or network connection".
- **N3/D-134:** routed access from the honeypot LAN to the control endpoint is dropped for Docker engine 29.9.2 with `FORWARD` policy `DROP`; it may need re-verification after a Docker upgrade.

**Earlier runs (superseded by the final runs above).** The 13:24:50Z and 14:58:07Z reports were overwritten by later runs; their counts were read from them during the investigation of findings 11 and 12. `sessions` 13:24:50Z: 47 passed, 8 failed (`L3.G.*` ×7, finding 11; B6). `liveness` 14:58:07Z: 3 passed, 1 failed (L5.1, finding 11). `sessions` 15:21:09Z: 54 passed, 1 failed (B6, finding 13; the report of this run is preserved). Each failure was in the lab script's comparison, not in Cowrie or the extension; the fixes are findings 11–13 and changed no deployed component.
