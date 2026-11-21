# Controller and action execution contract (Phase 13)

> **2026-11-21 (Phase 13 v2, D-233 to D-241):** controller v2 is implemented [IMPL]: the `cdp-actions-v2` registry and bindings v2, the permitted-action policy `deploy/policy/permitted_actions.json`, the per-session switch limit, Profile C's delay budget and the rejection codes `not_permitted`, `switch_limit` and `delay_budget_exhausted` (section 12). `CowrieHttpAdapter` trusts only extension v3 and binds only lab-verified profiles. Sections 1–11 describe the controller core, which v2 keeps; their statements that B–F are unsupported, and that the adapter binds the three D-130 profiles of extension v2, are history.

**Status:** implemented. The controller core (first pass) is extended by the second pass (2026-11-17, D-129 to D-135): the Cowrie extension and `CowrieHttpAdapter` bind `SAFE_BASELINE`, `PROFILE_A` and `PROFILE_G`; B–F remain undefined and unsupported (D-130) and are rejected `profile_unsupported`, never applied. The owner-run VM/Kali lab tests passed on 2026-11-17 (`docs/phases/PHASE13_REPORT.md` section 16.8). Governing decisions: D-029, D-030, D-031, D-103, D-106, D-110, D-113, D-122, D-123 and D-129 to D-135, which settle the first-pass proposals of the report's section 5 except P13-4 (operational parameters, still provisional). Nothing of the second pass is committed or pushed.

**Code:** `controller/` (standard library only; imports `ai_core.rl` and `ai_core.observations`, never the classifier, torch or transformers). Nothing in `ai_core` imports it. Tests: `tests/unit/test_controller_unit.py`, `tests/integration/test_controller_pipeline.py`, `tests/unit/test_cowrie_http_adapter.py`, doubles in `tests/controller_fakes.py`.

## 1. Separation of duties

| Component | Does | Never does |
|---|---|---|
| Observation Builder (`ai_core/observations`) | produces the 144-state observation | selects or applies |
| Q-learning agent (`ai_core/rl/agent.py`) | selects one of the nine action IDs | sees the controller or the adapter |
| Decision pipeline (`ai_core/rl/pipeline.py`) | builds the Phase 0 `action-request` v1.0 and hands it to a `ControllerPort` | applies |
| `controller.ExecutingControllerPort` | hands the request to the controller; reports the controller's **final** status in the submission record | reports `accepted` as `applied` |
| `controller.RLController` | validates, resolves through the Phase 11 registry, allowlists, applies through the adapter, records request and result separately, tracks the active profile per session | runs commands, blocks, disconnects, contains, changes credentials, networking or audit logging |
| `CowrieAdapter` | applies one named profile to one session through a verified mechanism | accepts parameters or command text |

`DecisionPipeline(agent, port=ExecutingControllerPort(controller))` is the only wiring. The default pipeline port is still the Phase 11 recording port (status `requested`), so every Phase 11 and Phase 12 path is unchanged.

## 2. Lifecycle and statuses (D-031)

```
requested ─► accepted ─► applied            (No-op; or the adapter confirmed the profile)
                      └► failed             (the adapter reported failure, raised, timed out or observed another profile)
          ─► rejected                       (malformed, reused decision ID, unknown session, unusable status source,
                                             unsupported profile, uncertain profile state, future-dated request)
          ─► expired                        (request older than max_request_age_s, or the session is already closed)
```

`ActionResult.request_status` ∈ {accepted, rejected, expired} records acceptance; `ActionResult.status` ∈ {applied, rejected, failed, expired} is the final outcome. The four final statuses are exactly the Phase 12 outcome vocabulary (`intent_reward.OUTCOMES`; a test asserts the equality). `requested` is never a final status, and `accepted` is never reported as applied.

**Validation order** (`core.py`, `_submit`): structure → duplicate idempotency key → decision ID reuse → timestamp (future beyond `clock_skew_s` rejected; older than `max_request_age_s` expired) → session status (unknown → rejected `session_unknown`; source error → rejected `session_status_unavailable`; closed → expired `session_closed`; contained by the Safety Guard → rejected `session_contained` (re-audit R-06, D-187); anything but `active` → rejected) → action effect (No-op applied without the adapter) → fail-closed state (uncertain profile state accepts only Return-to-safe-profile) → allowlist (`profile_unsupported`) → adapter.

**Result codes:** `no_op`, `profile_applied`, `profile_already_active`, `malformed_request`, `decision_id_reused`, `request_timestamp_invalid`, `request_expired`, `session_unknown`, `session_closed`, `session_status_unavailable`, `session_status_invalid`, `profile_unsupported`, `profile_state_uncertain`, `adapter_error`, `adapter_unavailable`, `adapter_timeout`, `adapter_verification_mismatch`, `session_not_found` (D-131), `session_contained` (D-187).

**Duplicates.** A repeated idempotency key returns the stored `ActionResult` object; the adapter is not called again and an audit record `duplicate_request` names the original decision. The same decision ID with a different key is rejected (`decision_id_reused`). Submission is serialised by a lock, so concurrent duplicates apply once.

**Malformed requests** (not an `ActionRequest`/mapping, bad UUID, non-empty `parameters`, more than 32 reason codes or a reason code that is not a short safe code `^[A-Za-z0-9_.:-]{1,80}$`, unsafe session ID or key, unknown field, missing field, bad timestamp) are rejected with `malformed_request`. The result keeps only the identifiers that pass the safe patterns and the audit never stores the offending text.

## 3. Action resolution and the allowlist

The allowlist is **derived** from `ai_core.rl.actions.REGISTRY`, never restated: `controller.profiles.ACTION_TO_PROFILE` is `{spec.action_id: spec.target_profile}` for the eight `set_profile` actions (a test checks the equality), No-op has effect `none` and selects nothing.

| ID | Action (registry) | Controller behaviour |
|---:|---|---|
| 0 | `NO_OP` | `applied` / `no_op`; adapter not invoked; active profile unchanged |
| 1 | `RETURN_TO_SAFE_PROFILE` | selects `SAFE_BASELINE` (distinct from `PROFILE_A` and from No-op); accepted even in the uncertain state |
| 2–8 | `PROFILE_A` … `PROFILE_G` | selects that profile only |

A profile action is applied only if the adapter's `supported_profiles()` names the profile (**verified binding**). Otherwise it is `rejected` / `profile_unsupported` before any adapter call. `RLController.allowlist` reports every binding with `support: verified | unverified`, the adapter name and its mechanism. Under the production adapter every binding is `unverified`.

**Idempotent re-application.** Selecting the profile already active calls the adapter (its apply is idempotent) and reports `applied` / `profile_already_active`, `profile_changed: false`.

## 4. Active profile per session

`SessionProfileState(session_id, active_profile, last_valid_profile, source, uncertain, applied_count, last_decision_id, updated_at)` is held by the controller, in memory, separately from the Q-table and from the Phase 12 ledger.

- Every session starts at `initial_profile` (default `PROFILE_A`, the D-113 assumption, taken from `intent_reward.DEFAULT_CONFIG.initial_profile` so the two cannot drift) with `source: assumed_initial`. This is an assumption about stock Cowrie, not an observation (report section 5, proposal P13-3).
- An applied profile action sets `active_profile = last_valid_profile = requested`, `source: applied`.
- Rejected, failed and expired requests never change the state.
- A failure that may have changed Cowrie partially (`AdapterOutcome.state_uncertain`, an adapter exception, an invalid adapter return, or an observed profile that differs from the requested one) triggers **one restore** of `last_valid_profile`. `rollback: restored` leaves the state valid; `rollback: failed` marks the session `uncertain`, after which only No-op and Return-to-safe-profile are accepted (`profile_state_uncertain` otherwise) until `SAFE_BASELINE` is applied successfully.

## 5. Result record (`action-result` v1.0)

Schema: `phase0_contracts/schemas/action-result.schema.json` (new; a superset of the Phase 0 OpenAPI `ActionStatus` fields `decision_id`, `status`, `result_code`, `result_message`, `completed_at`). Fields: `schema_version`, `controller_version` (`cdp-controller-v1`), `decision_id`, `idempotency_key` (the transition identifier), `session_id`, `episode_id` (optional, supplied by the caller), `action_id`, `action_code`, `requested_profile`, `previous_profile`, `active_profile`, `request_status`, `status`, `result_code`, `result_message`, `profile_applied`, `profile_changed`, `adapter_invoked`, `adapter_name`, `adapter_version`, `adapter_code`, `rollback`, `requested_at`, `received_at`, `completed_at`. Identifiers are null only for a malformed request the controller could not read. `ActionResult.__post_init__` enforces the invariants (applied only from accepted, `profile_applied` only with `applied`, no change without application).

**Audit** (`controller.audit`): `MemoryAuditSink` or the append-only `JsonlAuditSink` (default path `$STATE_DIR/controller/controller_actions.jsonl`, git-ignored). Records: `action_request` (the validated request, received time, episode ID), `action_result` (the full result) and `duplicate_request`; one canonical ASCII JSON line each. No command text, credentials or session content can enter a record (section 2).

## 6. Cowrie integration: what was verified, and why no profile is bound

*First-pass audit (2026-11-16), kept as history. Superseded by section 11 and D-129/D-130: a project image with a verified per-session extension now binds three profiles.*

Audited on 2026-11-16 against the Cowrie source at tag `v3.1.5` and the repository's deployment (`compose.yaml`, `data/cowrie/etc/cowrie.cfg`). Machine-readable copy: `docs/phases/evidence/phase13_cowrie_audit.json`. The container image digest pinned in `compose.yaml` could not be re-inspected in the session (the container runtime needs an interactive sudo); the tag-to-digest link rests on the Phase 5 comment in `compose.yaml`, and `scripts/phase13/cowrie_lab_check.sh` gathers that fact read-only on the VM.

| Fact | Where | Consequence for profiles |
|---|---|---|
| `CowrieConfig` is built once at import; no reload, signal or API | `src/cowrie/core/config.py` | any `cowrie.cfg` change needs a restart |
| Operator `txtcmds` files are read at each command lookup, after implemented commands, only for paths in the pickle | `src/cowrie/shell/protocol.py` `getCommand` | runtime-changeable, but **global** to all sessions and not mounted in this deployment (`txtcmds_path = txtcmds` inside the image) |
| `hostname` and `arch` read from config per server; SSH banner read at factory start | `shell/server.py`, `ssh/factory.py` | persona and banner are static per process; no per-session persona (Profile F) |
| `contents_path` unset; pickle loaded per session; decoy contents need paths already in the pickle | `shell/fs.py` | Profile D needs a config change plus restart, and is global |
| No response-delay option exists | `shell/*.py` | Profile C needs a Cowrie code change |
| Distroless image, user 999:999, volumes `var` (rw) and `etc` (ro) only, no control endpoint; the OpenAPI `/internal/v1/sessions/{id}/actions` is marked "not supplied by stock Cowrie" and its port 2223 is Cowrie's Telnet port | `docker/Dockerfile`, `compose.yaml`, `phase0_contracts/contracts/openapi.yaml` | a per-session adapter needs a custom extension in the image |
| `userdb.txt` re-read per login | `core/auth.py` | credentials are out of scope for every profile |

And the repository defines **no concrete Cowrie settings** for `SAFE_BASELINE` or Profiles A–G: D-103 and section 4.2 give one-line meanings only ("restricted baseline", "bounded delay", "predefined fake files", "allowlisted templates"), with the delay maximum and template allowlist explicitly deferred to Phase 13.

Therefore the only adapter Phase 13 ships is `UnverifiedCowrieAdapter` (`name cowrie-unverified`, `mechanism none`): it verifies no profile and reports `adapter_unavailable` if asked. The controller never reaches it for a profile action, because every binding is unverified and the action is rejected first. No-op is applied. **No profile is implemented** in the sense of specification section 8.

Adapter protocol (`cdp-cowrie-adapter-v1`): attributes `name`, `version`, `cowrie_version`, `mechanism`; `supported_profiles() -> frozenset`; `apply_profile(session_id, profile, *, previous, deadline_s) -> AdapterOutcome(ok, code, detail, observed_profile, state_uncertain)`. A future verified adapter must (a) rest on an approved mechanism decision, (b) name only the profiles whose behaviour it exercised and verified, and (c) report `ok` only when the profile is verifiably in effect for that session.

## 7. Phase 12 integration (`controller.reward_bridge`)

`reward_outcome(result, closing_decision=False)` returns the Phase 12 outcome: the identity on `applied | rejected | failed | expired` (D-122), `None` for the decision taken on the session's closing snapshot (D-123), and raises `OutcomeNotRepresentable` for a No-op that the controller rejected or expired, because D-122 says No-op is always applied and the reward refuses anything else. The caller builds `RewardEvidence` with that outcome; the formula, values and ledger are untouched (`tests/integration/test_controller_pipeline.py` pins the SHA-256 of every Phase 11/12 reward and test file). The simulator keeps its own simulated outcomes and never consults a controller (`test_simulated_outcome_rates_stay_separate_from_real_controller_outcomes`).

Because the controller and the ledger start from the same `PROFILE_A` assumption and see the same outcomes, the ledger's profile in effect equals the controller's `active_profile` after every step; the integration test checks it, including a failed Return-to-safe-profile that leaves both at `PROFILE_B`.

## 8. Safety boundaries

- No action takes parameters; `parameters` must be `{}` (registry) and a non-empty mapping is rejected before any dispatch.
- The controller's only operation is `adapter.apply_profile(session_id, profile)`. Its source contains none of the words the Phase 7 guard bans (`subprocess`, `socket`, `pty`, `os.system`, `os.popen`, the container runtime, `iptables`, `nft`, `ufw`) and no function whose name matches `block|terminat|disconnect|kill|contain|firewall` (`test_no_action_can_invoke_containment_or_command_execution`).
- Containment is untouched: no Safety Guard, D-033 stays open, no firewall or host change, no session termination.
- Fail closed: unknown session, unusable status source, unverified profile, uncertain state → rejected; the last valid profile is retained.
- `SQLiteSessionStatus` opens the Phase 7 database read-only (`mode=ro`), one short connection per query.

## 9. Operational parameters (provisional)

`max_request_age_s = 60`, `clock_skew_s = 5`, `adapter_deadline_s = 5`, `initial_profile = PROFILE_A`. Constructor parameters of `RLController`; the report proposes them for approval (P13-4, P13-5).

## 10. Not done in Phase 13

- ~~No verified Cowrie mechanism and no profile behaviour (section 6): the Cowrie VM checks of specification section 5 could not be performed.~~ *Superseded (first-pass status): section 11 binds three profiles, and the VM/Kali lab tests passed on 2026-11-17.*
- No REST service, no `controller` image: the controller is a library, like Phases 11 and 12. ~~`compose.yaml` is unchanged.~~ *Superseded: `compose.yaml` now builds the project Cowrie image and gives it a static `control_plane` address (D-129).*
- Not wired into `ai_core.ingest` (D-107 unchanged); nothing runs on live sessions, so the hand-off of real outcomes to the Phase 12 reward is exercised only in tests.
- No `action_results` database table: results live in the controller and in the JSONL audit log.

## 11. Second pass: Cowrie extension binding (2026-11-17; D-129 to D-135)

- **Lab verification (2026-11-17).** Through `CowrieHttpAdapter`, `PROFILE_G`, `SAFE_BASELINE` and `PROFILE_A` were applied to live sessions with read-back and their behaviour observed per session; closed and pre-restart sessions expired as `session_not_found`; the controller recorded the instance change after an extension restart. 77 of 77 lab check results passed in the final runs (report section 16.8).
- **Session limit (D-135).** The deployment runs with `idle_timeout = 180` and `interactive_timeout = 1200`; in Cowrie 3.1.5 the latter is a hard limit on SSH connection age, so every session ends at most 20 minutes after authentication. A later request for such a session expires as `session_not_found` (or `session_closed` once Phase 7 reports it).

- **Adapter** (as of the second pass; superseded for extension v3 by section 12). `controller.cowrie_http_adapter.CowrieHttpAdapter(base_url, token)` (standard library; `CDP_CONTROL_URL`, `CDP_CONTROL_TOKEN`). `supported_profiles()` returns `SAFE_BASELINE`, `PROFILE_A`, `PROFILE_G` only while the extension's `/health` (cached 5 s) reports `hook_ok: true` and version `cdp-cowrie-ext-v1`; otherwise nothing, so the controller rejects every profile action as before. `apply_profile` is POST then GET; `ok` only when the read-back shows the requested profile. 404 → `session_not_found`; refused → `adapter_unavailable`; timeout → `adapter_timeout`; 401, 5xx or a disagreeing read-back → `adapter_error`. The token never appears in an outcome, result, audit record or exception. Contract: `docs/COWRIE_EXTENSION.md`.
- **`applied`** with this adapter means the extension's registry state was configured and verified by read-back (D-130).
- **Reconciliation (D-129).** Adapter outcomes carry the extension's `instance_id` and the profile it held before the call (`observed_previous`). When the instance changes, the controller writes the audit record `adapter_instance_changed {previous, current, reset_sessions}` and resets every session state from the old instance to the initial profile with `source: reset_after_adapter_restart`. When `observed_previous` differs from the controller's belief, the controller corrects its state (`source: observed`) before computing `profile_changed`, and the result message records `observed_previous=<profile>`. The controller never assumes a profile survived a restart.
- **`session_not_found` (D-131).** New result code with status `expired` (request status `accepted`): the extension no longer holds the session. Later requests for that session expire without calling the adapter (`closed_at_adapter`). `SessionProfileState` gains `adapter_instance` and `closed_at_adapter`.
- **Reward (D-131).** `reward_outcome` returns `None` (the D-123 closing-snapshot decision: reward 0, terminal update, episode closed) for results with code `session_closed` or `session_not_found`, for every action. `request_expired` stays `expired` (P_action = 2). A late No-op still has no Phase 12 representation and raises.
- **Result invariant.** Status `expired` may follow request status `accepted` (adapter-side expiry); everything else is unchanged.
- **Allowlist.** The controller asks the adapter for its verified set on every request (the HTTP adapter caches `/health` for 5 s), so a lost `hook_ok` turns profile actions into `rejected`/`profile_unsupported`; an error from the adapter counts as nothing supported.
- **No-op and restarts.** A No-op never contacts the extension, so a restart is detected at the next profile action; until then a No-op result reports the profile the controller last knew.
- **Production default.** `RLController()` without an adapter still uses `UnverifiedCowrieAdapter`. The HTTP adapter is chosen explicitly by the caller.

## 12. Controller v2 (Phase 13 v2, 2026-11-21; D-217, D-224, D-233, D-239)

**What changes.** `RLController` constructed with `registry=controller.actions_v2.REGISTRY` (`cdp-actions-v2`) is controller v2 (`controller_version: cdp-controller-v2`). The v1 path (the default registry, used by the frozen Phase 11/12 pipeline and its tests) is unchanged and refuses a policy. The service (`python -m controller.service`) builds controller v2.

| Element | v2 behaviour |
|---|---|
| Registry | `controller/actions_v2.py`, IDs 0–8 as in v1 with the v2 codes and families (`NO_OP`; `RETURN_TO_SAFE_PROFILE` → SAFE_BASELINE (SAFE); `PROFILE_A_DEFAULT` → A (BASELINE); `PROFILE_B_HIGH_ENGAGEMENT` → B (ENGAGE); `PROFILE_C_DELAYED_RESPONSE` → C (FRICTION); `PROFILE_D_DECOY_RICH` → D (LURE); `PROFILE_E_INFORMATIVE_BREADCRUMBS` → E (LURE); `PROFILE_F_CONTROLLED_FRICTION` → F (FRICTION); `PROFILE_G_CONTEXTUAL_RESPONSES` → G (ENGAGE)). A temporary copy: Phase 15 v2 replaces it with an import of `ai_core/adaptive/actions.py` plus an equality test. A repository test asserts equality with the extension's catalogue |
| Bindings v2 | `cdp-profile-bindings-v2`, derived from the registry (`controller.profiles.ACTION_TO_PROFILE_V2`); a binding is verified only while the adapter reports the profile supported |
| Policy | `controller.policy`: exact `cdp-permitted-actions-v1`; loaded from `CONTROLLER_POLICY_PATH` (default `deploy/policy/permitted_actions.json`, shipped in the controller image). No defaults in code: missing, unreadable or invalid means No-op only. No-op must be permitted at every level and is always applied |
| Risk level | from the session-status source when it offers a trusted `risk(session_id)`; otherwise unknown, and the actions permitted at every level apply (D-239). Today both levels permit all nine actions (D-224) |
| Switch limit | read from the extension (`adapter.session_info`: `commands_since_change`, `seconds_since_change`); a profile change needs at least `min_commands_between_changes` commands and `min_seconds_between_changes` seconds since the previous change. The opening change and re-applying the active profile are not limited; Return-to-safe in the uncertain state is exempt |
| Delay budget | Profile C is refused once the extension reports `delay_budget_exhausted` or `delay_spent_ms ≥ delay_budget_ms` |
| Fail closed | a read-back that cannot be obtained or is implausible → `rejected / adapter_unavailable`; a 404 read-back lets the apply report `expired / session_not_found` |
| Check order | structure → duplicates → decision reuse → timestamp → session status (unknown, closed, contained) → No-op → uncertain state → `not_permitted` → `profile_unsupported` → `delay_budget_exhausted` → `switch_limit` → adapter |
| Health (`GET /api/v1/health`) | adds `registry_version`, `binding_version`, `bound_action_ids`, `bindings`, `policy` (version, SHA-256, validity, permitted sets), `mask` per risk level, `mask_when_risk_unknown`, `switch_limit`, `delay_budget_ms`; the agent selects from the mask and the controller still re-validates every request |

**`CowrieHttpAdapter` (v3).** It trusts only `cdp-cowrie-ext-v3`. `supported_profiles()` is the extension's `supported_profiles` cross-checked against the per-module health (every module of the profile `pin_ok`, `applicable` and `verified`; composition restated as `PROFILE_MODULES` and tested against the extension). `applicable_profiles()` reports what the extension could apply. `session_info()` is the validated `/profile` read-back. `apply_profile` never sends an apply without a fresh health read: an unreachable, timed-out or 401 health is reported as `adapter_unavailable`, `adapter_timeout` or `adapter_error`, and an unverified profile as `profile_unsupported` without any apply request. `BOUND_PROFILES` (the D-130 set) remains only as a historical constant for the frozen Phase 13A tooling.

**Not done here.** No orchestrator wiring (Phase 15 v2); no trusted risk source (Phase 15 v2 may add one); no profile is supported until OT-09 passes and a dated decision lists the lab-verified modules (D-233). Tests: `tests/unit/test_phase13v2_controller.py`, `tests/unit/test_cowrie_http_adapter.py`, the existing controller tests.
