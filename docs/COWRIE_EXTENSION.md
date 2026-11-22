# Cowrie control extension contract (`cdp-cowrie-ext-v3`)

**Decisions:** D-129 (mechanism), D-131 (closed sessions), D-134 (endpoint security), D-135 (session timeouts), D-171 (class-based egress denial), D-175 (guard-only disconnect), D-217 to D-220 (catalogue, no egress, consistency, telemetry), D-233 to D-241 (Phase 13 v2). **Status:** implemented and tested against the real Cowrie 3.1.5 classes [IMPL] (trial suites in the image build; repository tests in both venvs). **Not yet deployed or lab-verified**: Cowrie still runs extension v1 until OT-08, and no profile is `supported` for the controller until OT-09 passes and a dated decision lists the lab-verified modules (D-233). The behaviour contract is `docs/DECEPTION_ACTIONS.md`; this document is the extension's technical contract. Report: `docs/phases/PHASE13_V2_REPORT.md`.

**History:** v1 (2026-11-17; D-129/D-130: SAFE_BASELINE by name, PROFILE_A stock, PROFILE_G six static templates; owner lab 77/77, `docs/phases/evidence/phase13_cowrie_lab.json`) and v2 (2026-11-19; D-171 class-based SAFE_BASELINE denial, D-175 guard route). v3 keeps the v2 endpoint, its hardening, the guard route and the SAFE_BASELINE behaviour, and replaces the v2 profile set (D-229). The six v1 template files stay in `cowrie/extension/templates/profile_g/` as history only (the Phase 13 lab script reads them); v3 never loads them and the image no longer copies them.

## 1. What it is

A Cowrie output plugin, `cowrie.output.cdpcontrol`, baked into the project image `autonomous-deception/cowrie:3.1.5-cdp1` (`FROM cowrie/cowrie:3.1.5@sha256:797d45ca…`). It keeps a per-session registry (profile plus module state), wraps `HoneyPotBaseProtocol.getCommand` so each session's commands are answered by its profile's deception modules, adds Profile D/E files to each session's own virtual filesystem, logs `cdp.deception.*` events in the session's own Cowrie log stream, and serves a private control endpoint. No profile ever opens a network connection (D-218). It cannot end, block or contain a session except through the guard-token route (D-175), and it touches no network, firewall or credential setting.

| Module | Role | Imports |
|---|---|---|
| `cdpdeception_core.py` | pure behaviour core: catalogue, frozen parameters, `decide`, response texts of every module, delay budget, consistency tracker, telemetry caps, content loader. The Phase 13C simulator imports it | standard library |
| `cdpcontrol_core.py` | pins (`PINS`, `MODULE_PINS`), module health, registry, request validation, token check, limiter, health facts | standard library (+ `cdpdeception_core`) |
| `cdpcontrol_hook.py` | pin verification, the fail-closed `getCommand` wrapper, the friction redirect hook, the egress purge | `cdpcontrol_core` |
| `cdpdeception_cowrie.py` | the Cowrie binding: project command classes, M-DELAY wrapper, observers, overlays, telemetry, the binder | Cowrie, the cores |
| `cdpcontrol_http.py` | the hardened HTTP endpoint | Twisted |
| `cdpcontrol.py` | the plugin: start, content, pins, hooks, module health, event tracking, sweep, listener | Twisted, Cowrie |
| `content/` | decoys, breadcrumbs, templates, placeholders, `manifest.json` (SHA-256 per file) | data |
| `cdpcontrol_hook_trial.py`, `cdpcontrol_trial.py`, `cdpdeception_trial.py` | `twisted.trial` suites run during the image build (`CDP_REQUIRE_COWRIE=1`: a missing Cowrie fails, never skips) | Twisted, Cowrie |

## 2. Pins, module health and support

At start the plugin hashes every pinned Cowrie internal from the running classes (`cdpcontrol_core.PINS`, 18 entries, AST source segments; values from the stage-0 audit, `docs/phases/evidence/phase13v2_mechanism_audit.json`) and computes the egress deny set from the live command table:

| Pin | Used by |
|---|---|
| `HoneyPotBaseProtocol.getCommand` (`65b935ba…`) and the 15-name egress deny set | the hook (all modules) |
| `HoneyPotFilesystem.mkfile`, `mkdir`, `getfile`, `file_contents`, `_ensure_private_fs` | M-NET-SIMULATE, M-DECOY, M-BREADCRUMB |
| `EventLog.dispatch` | every module (telemetry) |
| `HoneyPotCommand.start`, `exit`, `callLater`, `lineReceived` | M-DELAY (`lineReceived` since D-242: a line typed during a delay is queued on the shell through it, as stock Cowrie queues input to a running command) |
| `HoneyPotCommand.exec_command`, `HoneyPotShell.command_not_found_message` | M-PKG-SIMULATE, M-FRICTION, M-TEMPLATES-CTX, M-BREADCRUMB (fallback to stock) |
| `PipeProtocol._prepare_output_file`, `_setup_redirections`, `Command_tee.start` | M-FRICTION |
| `Command_ssh`, `Command_scp` | M-BREADCRUMB (lure observers) |
| `Command_sh` | M-EXEC-SIMULATE |

A module is **applicable** when the hook is installed, its pins match and its content sets verify (`content/manifest.json`); the endpoint applies a profile only if all its modules are applicable. A module is **verified** when it is also listed in `[output_cdpcontrol] lab_verified_modules` (D-233). Since D-244 (2026-11-22) it lists all ten modules, from OT-09 run 2 on build `afad9d005752`; a build from this configuration reports all eight profiles as supported. `tests/unit/test_phase13v2_lab_gate.py` keeps the list tied to `docs/phases/evidence/phase13v2_lab.json`. `/health` reports both: `applicable_profiles` and `supported_profiles`; the controller binds only `supported_profiles`. If the `getCommand` pin or the deny set fails, the hook is not installed, every egress class is removed from Cowrie's shared command table (`egress_fallback`), `hook_ok` is false, applies get 503 `hook_unavailable`, and the controller rejects every profile action. A failing M-FRICTION pin leaves the redirect hook uninstalled and Profile F not applicable.

## 3. The getCommand wrapper and the binder

For every resolution (the shell, `;`, `&&`, pipelines, `$(…)`, `bash -c`, scripts, busybox, sudo, `exec`), the wrapper looks up the session (`transportId`), runs Cowrie's own resolution, and asks the binder which class answers:

1. it applies pending Profile D/E overlays and, once per session, installs the `/etc/hosts` reader of M-BREADCRUMB;
2. `cdpdeception_core.decide(profile, cmd, resolved_module, …)` picks the module;
3. the binder returns a project class, a per-call subclass of the stock class (observers, M-DELAY), the stock class, or None (Cowrie's own "command not found", SAFE_BASELINE's egress denial).

Fail-closed rules (the wrapper enforces them itself, independent of the binder): a session-lookup failure or a binder exception denies every egress class and leaves everything else stock; a binder that returns a stock egress class is overruled (None) and counted as an error. Every error turns `hook_ok` false. `getCommand` receives no arguments, so argument-dependent choices happen inside the project classes at execution; the resolver has no side effects (sudo probes it). The behaviour of each module is `docs/DECEPTION_ACTIONS.md` §3 and §11.

## 4. Session lifecycle and registry

- Key: Cowrie's `transportId`, the JSONL `session` field and the Phase 7 `session_id`.
- `cowrie.session.connect` makes a session live (module state created); `cowrie.session.closed` deletes it; `cowrie.command.input` counts commands (the switch limit's count, the same events Phase 7 counts) and records the line for the consistency rule.
- A 60 s sweep purges an entry only when the session's transport is gone, or after 24 h without any reference or event (no time-based expiry for a live session).
- Cap: 10,000 entries; at the cap new applies get 503 `registry_full`.
- One reactor thread: the handler, the event sink and the hook never interleave.
- Every start has a new random `instance_id`; a restart empties the registry and the controller resets its state (D-129).

## 5. Endpoint (D-134; unchanged except the v3 fields)

Listens on `tcp:2224:interface=172.28.0.10` (static `control_plane` address; never published).

| Method and path | Request | Responses |
|---|---|---|
| `POST /internal/v1/sessions/{id}/actions` | `{decision_id, action_id 1..8, parameters: {}, profile, previous?}`; the profile must match the action and be applicable | 200 `{previous_profile, previous_source, previous_matches_claim, active_profile, applied, changed, decision_id, extension_version, extension_commit, instance_id, hook_ok, command_count, commands_since_change, seconds_since_change, delay_spent_ms, delay_budget_ms, delay_budget_exhausted}`; 401; 404 `session_not_found`; 411; 413; 422 `invalid_request` / `unsupported_profile`; 503 `hook_unavailable` / `registry_full`. After a 200 the plugin emits `cdp.deception.profile_applied` and applies pending D/E overlays |
| `GET /internal/v1/sessions/{id}/profile` | — | 200 `{session_id, active_profile, source, decision_id, live, instance_id, command_count, commands_since_change, seconds_since_change, delay_spent_ms, delay_budget_ms, delay_budget_exhausted, overlays}`; 401; 404 |
| `GET /internal/v1/health` | — | 200: versions (`extension_version`, `events_version`, `catalogue_version`, `content_version`), `extension_commit`, `base_image_digest`, `cowrie_version`, `instance_id`, `hook_ok`, `modules`, `applicable_profiles`, `supported_profiles`, `lab_verified_modules`, `pins`, `deny_set_ok`, `egress_fallback`, `content`, `delay_bounds`, counters; 401 |
| `POST /internal/v1/sessions/{id}/disconnect`, `GET …/live` | guard token only (D-175) | as in v2: the control token gets 403 on the disconnect route, the guard token 403 everywhere else |

`cowrie_version` is read from `cowrie._version.__version__` (Cowrie 3.1.5 binds `cowrie.__version__` to that module). Limits are unchanged from v2: bearer token ≥ 32 characters checked before any body byte; 4,096-byte headers and body; `Content-Length` required on POST; 5 s idle timeout; 16 connections, 4 per peer; the unauthenticated limiter (10 failures in 10 s → 60 s hold).

## 6. Configuration

Image-level `/etc/cowrie/cowrie.cfg` (from `cowrie/config/cowrie.cfg`), read before the mounted `etc/cowrie.cfg`:

```
[output_cdpcontrol]
enabled = true
listen_endpoints = tcp:2224:interface=172.28.0.10
content_path = cdp/content
lab_verified_modules = M-NET-DENY M-NET-OFFLINE M-NET-SIMULATE M-EXEC-SIMULATE M-PKG-SIMULATE M-DELAY M-DECOY M-BREADCRUMB M-FRICTION M-TEMPLATES-CTX
```

The token is `COWRIE_OUTPUT_CDPCONTROL_TOKEN` (from `CDP_CONTROL_TOKEN` in `.env`); the guard token `COWRIE_OUTPUT_CDPCONTROL_GUARD_TOKEN`. Without a valid token the plugin does not start. Session timeouts (D-135) stay in the mounted `data/cowrie/etc/cowrie.cfg` (`idle_timeout = 180`, `interactive_timeout = 1200`); Profile C's delays (≤ 3 s per command, 90 s per session) stay far below both. Input during a delay (D-242): a line typed while a command waits is never lost. If the command does not read typed input, the line is queued on the shell at once (logged, then run after the command, in order, with no prompt in between). If it reads input, the line is held for it, and lines it leaves unread go to the next reader. EOF waits for the command, and CTRL-C cancels the command.

## 7. Verification

| Where | What | Label |
|---|---|---|
| Repository, both venvs | `test_phase13v2_deception_core.py` (every module, bounds, seeded determinism, decisions, consistency, telemetry), `test_phase13v2_content.py` (hashes, addresses, names, markers, inert placeholders, damaged sets), `test_phase13v2_scans.py` (no network import or call in production modules), `test_cowrie_extension_core.py`, `test_cowrie_extension_hook.py`, `test_remediation_extension.py`, `test_cowrie_http_adapter.py` | [IMPL] |
| Image build (and a local Cowrie 3.1.5 copy) | `cdpcontrol_hook_trial` (19 pins, deny set, fail-closed wrapper, every egress path variant in every profile, the real plugin's `/health`), `cdpcontrol_trial` (H1–H8, API, guard routes), `cdpdeception_trial` (every module in a real Cowrie shell, telemetry identity, isolation, monotone world, delay bounds and budget, type-ahead kept during a delay (D-242), no network call from any profile with a positive control) | [IMPL] (real Cowrie classes) |
| Rehearsal | `scripts/phase13v2/lab_rehearsal.py`: the lab probes in-process against the real classes, scored by the lab tool (`docs/phases/evidence/phase13v2_rehearsal.json`) | [IMPL] |
| Lab (owner, OT-08, OT-09) | `scripts/phase13v2/deception_lab_test.py vm-actions`, `isolation`, `kali`, `import-kali`, `egress`; evidence `docs/phases/evidence/phase13v2_lab.json` | [LAB], pending |
