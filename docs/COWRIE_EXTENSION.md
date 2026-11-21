# Cowrie control extension contract (`cdp-cowrie-ext-v2`)

> **2026-11-21 (2026-11-21 reconstruction (D-211–D-232)):** the next version, `cdp-cowrie-ext-v3`, implements every profile of `cdp-actions-v2` as an observable per-session deception module, removes outbound network access from every profile (D-218), adds the consistency rule (D-219) and emits `cdp.deception.*` telemetry (D-220). Its contract is `docs/DECEPTION_ACTIONS.md`, and this document is revised when v3 lands. The v2 text below describes the extension as implemented (and v1 as deployed on the VM).

> **v2 (2026-11-19, D-171, D-175).** (1) Under `SAFE_BASELINE` the hook also runs Cowrie's own resolution and denies
> any result whose command class comes from an egress module, so path variants (`./wget`, `/usr/bin/../bin/wget`,
> `//usr/bin/wget`, `../usr/bin/curl`) are "command not found" too; a session or profile that cannot be determined
> fails closed. (2) Optional guard token (`[output_cdpcontrol] guard_token`, env `COWRIE_OUTPUT_CDPCONTROL_GUARD_TOKEN`,
> must differ from the control token) authorizes exactly `POST /internal/v1/sessions/{id}/disconnect` (closes the
> session's SSH transport; 404 not live, 409 no transport reference yet) and `GET /internal/v1/sessions/{id}/live`;
> the control token gets 403 on the disconnect route and the guard token 403 everywhere else. `CowrieHttpAdapter`
> trusts only v2. The rest of this document describes v1 and still applies.

**Decisions:** D-129 (mechanism), D-130 (profiles), D-131 (closed sessions), D-134 (endpoint security), D-135 (Cowrie session timeouts). **Status:** implemented; the owner-run VM/Kali lab tests passed on 2026-11-17 (`docs/phases/PHASE13_REPORT.md` section 16.8). Bound profiles: `SAFE_BASELINE`, `PROFILE_A`, `PROFILE_G`; B–F are unsupported (D-130). **Design:** `docs/phases/PHASE13_COWRIE_EXTENSION_DESIGN.md` (v3, approved 2026-11-17, with implementation notes). **Code:** `cowrie/extension/`, `cowrie/config/cowrie.cfg`, `cowrie/Dockerfile`; controller side `controller/cowrie_http_adapter.py`.

## 1. What it is

A Cowrie output plugin, `cowrie.output.cdpcontrol`, baked into the project image `autonomous-deception/cowrie:3.1.5-cdp1` (`FROM cowrie/cowrie:3.1.5@sha256:797d45ca…`). It keeps a per-session profile registry, wraps `HoneyPotBaseProtocol.getCommand` so each session resolves commands according to its profile, and serves a private control endpoint. It cannot end, block, disconnect or contain a session, and it touches no network, firewall or credential setting.

| Module | Role | Imports |
|---|---|---|
| `cdpcontrol_core.py` | pinned facts, registry, resolution, request validation, token check, limiter | standard library |
| `cdpcontrol_hook.py` | pin verification and the fail-closed `getCommand` wrapper | `cdpcontrol_core` |
| `cdpcontrol_http.py` | the hardened HTTP endpoint | Twisted |
| `cdpcontrol.py` | the Cowrie plugin: start, hook, listener, event tracking, sweep, stop | Twisted, Cowrie |
| `cdpcontrol_trial.py`, `cdpcontrol_hook_trial.py` | `twisted.trial` tests run during the image build | Twisted (+ Cowrie) |

## 2. Pins (checked at start; any mismatch disables the hook)

| Pin | Value |
|---|---|
| Base image | `sha256:797d45ca8823d313bec0994232b982f3b99412d4e68e234608d6c1f78d32e3fe` (Cowrie 3.1.5) |
| `HoneyPotBaseProtocol.getCommand` source SHA-256 (AST segment) | `65b935bac63e94e05be01894d5fbef89c43d77de0992f7c47499e0ad3fd1c1d1` |
| Egress deny set (computed from the live command table, modules `wget`, `curl`, `tftp`, `ftpget`, `nc`) | `wget`, `/usr/bin/wget`, `dget`, `/usr/bin/dget`, `curl`, `/usr/bin/curl`, `tftp`, `/usr/bin/tftp`, `ftpget`, `/usr/bin/ftpget`, `nc`, `/bin/nc`, `/usr/bin/nc`, `netcat`, `/bin/netcat` |
| Templates | `cdp-g-templates-v1`; per-file SHA-256 reported by `/health` |

When a pin fails, `/internal/v1/health` reports `hook_ok: false`, applies return 503 `hook_unavailable`, the adapter reports no supported profiles, and the controller rejects every profile action (`profile_unsupported`). Cowrie keeps running unchanged.

## 3. Profiles (D-130)

| Profile | Behaviour in the session it is applied to |
|---|---|
| `PROFILE_A` | stock Cowrie 3.1.5 (no override). A session without an entry is reported as `PROFILE_A`, `source: stock` |
| `SAFE_BASELINE` | stock, except the 15 egress names resolve to Cowrie's own "command not found" (exit 127, `cowrie.command.failed` logged). Profile G templates are cleared. A per-session command-surface reduction; **not** network isolation or egress control. Cowrie 3.1.5 already refuses non-global targets for those commands (`cowrie/core/network.py`) |
| `PROFILE_G` | per-session static persona/template profile: `uptime`, `w`, `last`, `dmesg`, `lscpu`, `nproc` (bare names and registered paths) answer from the six templates; arguments are ignored; no contextual selection in v1 |
| B–F | undefined and unsupported |

Every execution path in 3.1.5 resolves commands through the wrapped method: the shell (`;`, `&&`, `||`, `&`, pipelines, `$(…)`, backticks, `exec`), `bash -c`/`sh -c`, scripts, `busybox`, `sudo`. `nohup` and `env` never run their argument and `alias` is a no-op. `which`, `ls` and `isCommand` still show the binaries (accepted tells). A relative path such as `./wget` was left to stock resolution in v1; v2 denies it by resolved command class (D-171).

**`applied`** means the registry state was configured and the adapter's read-back agreed. It does not mean every response of the profile was behaviourally verified in that session; that is the lab test.

## 4. Session lifecycle

- Key: Cowrie's `transportId`, the JSONL `session` field and the Phase 7 `session_id`.
- `cowrie.session.connect` makes a session live; `cowrie.session.closed` deletes its entry.
- A 60 s sweep purges an entry only when the session's transport is gone (weak reference dead, or `transport` set to `None` by Cowrie's `connectionLost`). **There is no time-based expiry for a live session.** An entry with no transport reference and no event for 24 h is purged as an orphan.
- Cap: 10,000 entries; at the cap new applies get 503 `registry_full`; nothing is evicted.
- One reactor thread: the handler, the event sink and the hook never interleave.
- Every start has a new random `instance_id`. A restart empties the registry; the controller detects the new instance and resets its own state (D-129, `controller/core.py`).

## 5. Endpoint (D-134)

Listens on `tcp:2224:interface=172.28.0.10` (static `control_plane` address; never published). Base URL from the VM host: `http://172.28.0.10:2224`; from a container on `control_plane`: `http://cowrie:2224`.

| Method and path | Request | Responses |
|---|---|---|
| `POST /internal/v1/sessions/{id}/actions` | `{decision_id, action_id 1..8, parameters: {}, profile, previous?}`; profile must match the registry action and be bound | 200 `{previous_profile, previous_source, previous_matches_claim, active_profile, applied, decision_id, extension_version, extension_commit, instance_id, hook_ok}`; 401; 404 `session_not_found`; 411; 413; 422 `invalid_request` / `unsupported_profile`; 503 `hook_unavailable` / `registry_full` |
| `GET /internal/v1/sessions/{id}/profile` | — | 200 `{session_id, active_profile, source, decision_id, live, instance_id}`; 401; 404 |
| `GET /internal/v1/health` | — | 200 versions, pins, `instance_id`, `hook_ok`, `supported_profiles`, `template_hashes`, counters; 401 |

The static `/health` fields (`extension_version`, `template_set`, `extension_commit`, `base_image_digest`, `cowrie_version`, `started_at`, `pinned_getcommand_sha256`) are strings or null. `cowrie_version` is read from `cowrie._version.__version__`, the module setuptools-scm generates at the image build (`"3.1.5"` in the pinned image). Cowrie 3.1.5 binds `cowrie.__version__` to that module rather than to the string, so the package attribute is used only when it is itself a version string. An unreadable or implausible value is reported as `null` (`cdpcontrol_core.cowrie_version`).

| Limit | Value |
|---|---|
| Authentication | `Authorization: Bearer <CDP_CONTROL_TOKEN>` (≥ 32 characters, environment only, constant-time compare, never logged); checked when the headers are parsed, before any body byte is buffered |
| Lines / headers | 16,384 bytes per line (Twisted); 4,096 bytes of headers in total |
| Body | `Content-Length` required on POST; ≤ 4,096 bytes; a transfer coding gets 411; a larger declared length 413; a client sending more than it declared is aborted; Twisted's disk-spill path is never reached |
| Timeouts | 5 s idle; forced abort 15 s after the timeout |
| Connections | 16 total, 4 per peer; beyond that the socket is closed |
| Unauthenticated limiter | after 10 failures in 10 s, unauthenticated requests are closed without a reply for 60 s; authenticated requests never consult it |
| Methods | GET, HEAD (as GET), POST; others 501 (Twisted) |

## 6. Configuration

Image-level `/etc/cowrie/cowrie.cfg` (from `cowrie/config/cowrie.cfg`), read before the mounted `etc/cowrie.cfg`:

```
[output_cdpcontrol]
enabled = true
listen_endpoints = tcp:2224:interface=172.28.0.10
templates_path = cdp/templates/profile_g
```

The token is `COWRIE_OUTPUT_CDPCONTROL_TOKEN`, set by `compose.yaml` from `CDP_CONTROL_TOKEN` in `.env`. Without a valid token the plugin does not start.

Session timeouts (D-135) are set in the mounted `data/cowrie/etc/cowrie.cfg`, which otherwise holds only `auth_class = UserDB`:

```
[honeypot]
auth_class = UserDB
idle_timeout = 180
interactive_timeout = 1200
```

`idle_timeout` (the bundled default) closes a session after 180 s without input. `interactive_timeout` (code fallback 300 s) is armed by Cowrie 3.1.5's SSH transport after authentication and never reset by activity, so every SSH session ends at most 20 minutes after login. When Cowrie closes a session, the extension forgets it and later requests get 404 `session_not_found`. Configuration is read only when Cowrie starts.

## 7. Verification

| Where | What |
|---|---|
| Repository, both venvs | `tests/unit/test_cowrie_extension_core.py`, `test_cowrie_extension_hook.py`, `test_cowrie_http_adapter.py`; controller tests |
| Image build | `cdpcontrol_hook_trial` (real Cowrie: pins, deny set, wrapper) and `cdpcontrol_trial` (endpoint hardening H1–H8 and API) |
| Lab (owner) | `scripts/phase13/cowrie_lab_check.sh` (N4, N6 facts) and `scripts/phase13/cowrie_lab_test.py` (N1–N3, N5, L1–L7, B1–B14). Template checks ignore only the set/reset-mode sequences Cowrie's shell writes (`ESC[4l`); B6 (`wget &`) is judged from exact JSONL events, which show rejection in S1 and none in S2, not any download. Tests of the script: `tests/unit/test_cowrie_lab_script.py` |
| Lab results (2026-11-17) | 77 of 77 check results passed in the final runs: network 6, restart 6, liveness 4, sessions 55, Kali direct 3, Kali routed 3 (`docs/phases/evidence/phase13_cowrie_lab.json`; report section 16.8) |
