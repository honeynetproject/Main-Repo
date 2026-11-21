# Phase 13 — Cowrie per-session extension: final design v3 (approved and implemented)

> **Historical design (v3 of the Phase 13 extension design, approved 2026-11-17; implemented as `cdp-cowrie-ext-v1`/`v2`).** The mechanism stays; the deception modules of `cdp-cowrie-ext-v3` are specified in `docs/DECEPTION_ACTIONS.md` and `PHASE13_V2_SPECIFICATION.md` (2026-11-21 reconstruction (D-211–D-232, `docs/RECONSTRUCTION_PLAN.md`)).

**Status:** approved by the project owner on 2026-11-17 (D-129 to D-134) and implemented; the owner-run VM/Kali lab tests passed on 2026-11-17 (`docs/phases/PHASE13_REPORT.md` section 16.8). The body below is the approved v3 text, kept as written; it was drafted before implementation, so its statements that nothing is implemented describe that time. Where the implementation differs, the notes at the end govern. Session timeouts: D-135. Nothing of the implementation is committed or pushed.
**Mechanism (accepted in principle):** project-built Cowrie image from the pinned 3.1.5 digest plus one output plugin, `cowrie.output.cdpcontrol`, holding a per-session profile registry, wrapping command resolution, and serving a token-authenticated control endpoint on a static `control_plane` address.
**Profiles in scope:** `SAFE_BASELINE`, `PROFILE_A`, `PROFILE_G`; B–F stay `unverified`.
**Sources verified:** the complete Cowrie `v3.1.5` archive; the Twisted `26.10.0` sources pinned by Cowrie's `requirements.txt` (`twisted[conch]==26.10.0`, `treq==26.7.0`); `compose.yaml`; `phase0_contracts/docs/network-ip-plan.md`; the owner's lab check of 2026-11-16. Phase 11 and 12 are byte-identical to `e16f22f` (`git diff --stat e16f22f HEAD -- ai_core/` is empty; 19 SHA-256 pins in `tests/integration/test_controller_pipeline.py`).

## 0. What changed since v2

| # | Change | Section |
|---|---|---|
| 1 | HTTP hardening specified against the pinned Twisted 26.10.0 code: line, header, body, timeout and connection limits, the disk-spill behaviour that must be overridden, non-blocking proof, and eight hardening tests that run inside the image build | §3.4, §10 |
| 2 | Restart and reconciliation defined for unexpected exit, container restart, empty registry and stale controller records; `instance_id` detection, state reset, the new `session_not_found` controller code, and six restart tests | §2.6, §10 |
| 3 | Exact static subnet and addresses proposed (`172.28.0.0/24`, gateway `.1`, Cowrie `.10`), checked against the lab plan and Docker's allocation rules, with the collision check and six network tests | §3.2–§3.3, §10 |
| 4 | Final wording of D-129 to D-134 with the existing decisions each one changes or clarifies | §11 |
| 5 | Accepted limitations and explicit implementation prerequisites listed | §12, §13 |
| 6 | Two small optional fields added to the adapter protocol design (`instance_id`, `observed_previous`) and one field to the session state (`adapter_instance`) so reconciliation is observable, not assumed | §2.6, §3.6 |

Everything else (hook points, bypass analysis, profile definitions, P13-5/P13-8 handling) is carried over from v2 unchanged and restated here so this document stands alone.

---

## 1. Exact Cowrie 3.1.5 hook points (verified)

| Need | File under `src/` | Symbol | Use |
|---|---|---|---|
| Session identity | `cowrie/ssh/transport.py` | `HoneyPotSSHTransport.connectionMade`: `self.transportId = uuid.uuid4().hex[:12]`; `_emit_connect()` dispatches `cowrie.session.connect` with `session=self.transportId`; `connectionLost()` sets `self.transport = None` and dispatches `cowrie.session.closed` | `transportId` is the JSONL `session` field and the Phase 7 `session_id` |
| Transport from the shell | `cowrie/shell/protocol.py` | `HoneyPotBaseProtocol.getProtoTransport()` → `self.terminal.transport.session.conn.transport` | `getattr(transport, "transportId", None)`; absent → stock behaviour |
| Command resolution | `cowrie/shell/protocol.py` line 246 | `HoneyPotBaseProtocol.getCommand(self, cmd, paths, cwd)`; order: `self.commands[cmd]` → pickle path lookup → operator `txtcmds_path` → bundled `txtcmds` → `self.commands[path]` → `scriptcmd` → `None` | The single wrap point; `commands` is a `ClassVar[dict]` of bare names and full paths |
| Static response class | same file | `HoneyPotBaseProtocol.txtcmd(txt: bytes)` → `Command_txtcmd` | Profile G responses, argument-insensitive |
| Not-found path | `cowrie/shell/honeypot.py` 1212–1232 | `HoneyPotShell.runCommand`: `None` from `getCommand` → `cowrie.command.failed`, `command_not_found_message`, exit 127 | `SAFE_BASELINE` denial |
| Audit logging | same file, line 387 | `cowrie.command.input` dispatched before resolution | Audit unchanged |
| All callers of `getCommand` | `shell/honeypot.py`, `commands/sudo.py` (98, 127), `commands/busybox.py` (81) | the only three in the tree | Every path converges (§4) |
| Sub-shells and scripts | `commands/bash.py` (`/bin/bash`, `bash`, `/bin/sh`, `sh`), `protocol.scriptcmd`, `honeypot.command_substitution` | nested `HoneyPotShell` → `lineReceived` → `runCommand` | Covered |
| Plugin loading | `cowrie/core/output.py` `load_plugins` | sections `output_<engine>` with `enabled = true` → `import_module("cowrie.output.<engine>").Output()`; `__init__` calls `start()`; `write(event)` gets every event; `stop` at shutdown | Module `cowrie/output/cdpcontrol.py`; section `[output_cdpcontrol]` in `data/cowrie/etc/cowrie.cfg`; env overrides `COWRIE_OUTPUT_CDPCONTROL_<OPTION>` |
| Service order | `twisted/plugins/cowrie_plugin.py` | plugins load before the SSH listener | Control listener exists first |
| Liveness | `cowrie/ssh/factory.py` has no session table | — | Events plus a transport weak reference (§2.4) |
| Idle timeout | `shell/protocol.py` 125–126, 180–184 | `setTimeout(honeypot.idle_timeout)` (180 s default); `timeoutConnection()` → `end_process(1)` → `cowrie.session.closed` | Idle sessions are closed by Cowrie and reported by event |

Wrapper, hardened:

```python
original = P.HoneyPotBaseProtocol.getCommand
if sha256(getsource(original)) != PINNED_GETCOMMAND_SHA256: hook_ok = False; return          # fail closed
deny = {n for n, c in P.HoneyPotBaseProtocol.commands.items() if c.__module__ in EGRESS_MODULES}
if deny != PINNED_SAFE_BASELINE_DENY: hook_ok = False; return                                 # fail closed
def getCommand(proto, cmd, paths, cwd):
    try:
        t = proto.getProtoTransport(); sid = getattr(t, "transportId", None)
        REGISTRY.touch(sid, weakref.ref(t)); decision = REGISTRY.resolve(sid, cmd)            # None | DENY | bytes
    except Exception: decision = None
    if decision is DENY: return None
    if decision is not None: return proto.txtcmd(decision)
    return original(proto, cmd, paths, cwd)
```

`EGRESS_MODULES = {cowrie.commands.wget, curl, tftp, ftpget, nc}`; matching is by registered bare name or full path; relative paths are left to stock resolution.

## 2. Sessions, profiles, concurrency, cleanup, restart

### 2.1 Identity
Registry key = `transportId`. `write(event)` adds the ID to `live` on `cowrie.session.connect`, deletes the entry and the ID on `cowrie.session.closed`, and updates `last_event_at` on any other event for a known session.

### 2.2 Assignment and the meaning of `applied`
`POST …/sessions/{id}/actions` stores `SessionProfile(profile, decision_id, set_at, instance_id)` for an ID in `live`. **`applied` means the registry state for that session was configured and verified by the adapter's read-back**; it does not mean every command response was behaviourally verified in that session (that is the per-profile lab test). A session with no entry is stock Cowrie, reported as `PROFILE_A`, `source: "stock"`.

### 2.3 Concurrency
One Twisted reactor thread: the HTTP handler, `write(event)` and the wrapper never interleave. Each session resolves only its own entry. Sessions from one source IP have distinct transports (`HoneyPotRealm.requestAvatar` creates a `CowrieServer` per login). A change takes effect at the session's next `getCommand`; nothing restarts or disconnects.

### 2.4 Expiry (liveness-based; no TTL)
1. Authoritative purge on `cowrie.session.closed`.
2. Sweep every 60 s: an entry is purged only when its stored transport weak reference is dead or the transport's `.transport` is `None` (set by `connectionLost`). Entries without a reference (no command yet) are never purged by the sweep.
3. No time-based expiry for live sessions; `set_at` and `last_event_at` are reported only.
4. Defensive bound: no reference **and** no event for 24 h → purged, logged `cdp.registry.orphan_purged`. Cannot fire for a session with any event; idle sessions are closed by Cowrie after 180 s anyway.
5. Cap 10,000 entries; at the cap new applies get 503 `registry_full`; nothing live is evicted.
6. `stop()` cancels the sweep, closes the listener, restores the original method.

### 2.5 Exec and Telnet
`HoneyPotExecProtocol` (`ssh host 'cmd'`) inherits the wrapped base class: covered. Telnet is disabled and its transport accessor differs; absent `transportId` → stock behaviour.

### 2.6 Restart and reconciliation (new)

| Event | What happens in Cowrie / the plugin | What the controller sees and does |
|---|---|---|
| **Cowrie exits unexpectedly** (crash, OOM kill, SIGKILL) | Every TCP session drops. No `cowrie.session.closed` events are written for them (the process is gone), so Phase 7 keeps those sessions `active` indefinitely (Phase 7 has no inactivity timeout by design). The registry is lost with the process | Nothing immediately. On the next request for such a session the adapter returns 404 `session_not_found` from the new instance → controller result **`expired` / `session_not_found`** (new result code), active profile unchanged, audit record written. The controller then caches `closed_at_adapter` for that session and expires further requests without calling the adapter |
| **Docker restarts the container** (`restart: unless-stopped`, or `compose up --force-recreate`) | Same session loss. With a graceful stop, `connectionLost` runs and `cowrie.session.closed` is written for each live session (expected; verified in lab test L6). The plugin starts with an empty registry, a new random `instance_id`, the same static address (§3.3) | The adapter's `/health` cache (5 s) shows the new `instance_id`; the controller detects the change on its next adapter call |
| **Plugin restarts with an empty registry** | Only happens with the process; no session can survive it | Any pre-restart session → 404 → `expired` / `session_not_found` |
| **Controller still holds active-profile records from before the restart** | — | On the first adapter outcome whose `instance_id` differs from the stored one, the controller (1) appends an audit record `adapter_instance_changed {previous, current}`, (2) resets **every** session state whose `adapter_instance` is not the current one to the initial profile with `source: "reset_after_adapter_restart"`, `uncertain: False`, and (3) completes the current request on the adapter's answer (200 → `applied` with the extension's own `previous_profile`; 404 → `expired` / `session_not_found`). **The controller never assumes a previously applied profile survived a restart** |
| **Controller restarts** (its own state is in memory) | — | All states start as `assumed_initial`. Every apply passes the controller's belief as `previous`; the extension answers with the registry's actual `previous_profile`; a mismatch is recorded in the result message as `observed_previous=<value>` and the controller corrects its state from the observation before computing `profile_changed`. The extension is authoritative |

Mechanics: the plugin returns `instance_id` in every response and in `/health`; the adapter protocol gains two optional outcome fields, `instance_id` and `observed_previous` (both default `None`, so the fake and the unverified adapter are unaffected); `SessionProfileState` gains `adapter_instance: Optional[str]`; the controller gains the result code `session_not_found` (status `expired`) and the audit record kind `adapter_instance_changed`. Phase 12 mapping of `session_not_found` is in §7.1.

## 3. Network and endpoint

### 3.1 Actual topology (from `compose.yaml` and `network-ip-plan.md`)
- Lab LANs: HONEYPOT-LAB `10.77.10.0/24` (Ubuntu `ens33` 10.77.10.10, Kali `eth0` 10.77.10.20); MANAGEMENT-LAB `10.77.20.0/24` (Ubuntu `ens34` 10.77.20.10, analyst 10.77.20.20). No gateways.
- Docker: `control_plane` and `management_plane`, both `driver: bridge`, non-internal, **no `ipam` today** (Docker assigns subnets from its default pool: `docker0` 172.17.0.0/16, then user-defined bridges 172.18.0.0/16, 172.19.0.0/16, …). `cowrie` is on `control_plane` only and publishes `10.77.10.10:2222`. `ai-core` (both networks) and `controller` (`control_plane`) are not running; `dashboard` (`management_plane`) publishes 8501 on 10.77.20.10.

### 3.2 Proposed static addressing
| Item | Value |
|---|---|
| `control_plane` subnet | `172.28.0.0/24` (declared `ipam`) |
| Gateway (the VM host's bridge address) | `172.28.0.1` |
| Cowrie static address | `172.28.0.10` |
| Reserved for the future `controller` container | `172.28.0.20` |
| Listener | `tcp:2224:interface=172.28.0.10` (the container's loopback does **not** listen) |
| Controller base URL, current VM deployment | `http://172.28.0.10:2224` (`CDP_CONTROL_URL`) |
| Controller base URL, future container | `http://cowrie:2224` |

Checks performed against what is known: the subnet is RFC 1918, disjoint from both lab LANs, and lies inside Docker's default pool only as the twelfth `/16` that the daemon would hand out (`172.28.0.0/16`), which a two-network deployment never reaches. Docker refuses to create a network whose subnet overlaps an existing one ("Pool overlaps with other one on this address space"), so a collision fails loudly at `compose up` rather than silently. What **cannot** be checked from this session and is therefore a prerequisite (§13): the actual subnets of the existing networks on the VM (`docker network inspect`), the host route table (`ip route`), Kali's route table, and the Docker engine version. Changing `ipam` on an existing network requires recreating it (`docker compose down` for the project, then `up`), which is the one announced restart.

`management_plane` is left untouched.

### 3.3 Reachability
| Origin | Path | Result |
|---|---|---|
| VM host (controller today) | on-link via the `br-…` bridge interface (172.28.0.1) | reachable; stable across recreation because the address is static |
| Future `controller` container | `control_plane`, Docker DNS | reachable |
| Inside the Cowrie container (attacker via `wget`, `curl`, `tftp`, `ftpget`, `nc`) | the container's own 172.28.0.10 | reachable → §3.4 |
| Kali → `10.77.10.10:2224` | no DNAT (only 2222 is published), nothing listens on the host | refused |
| Kali → `172.28.0.10:2224` routed via the VM | needs a route on Kali and forwarding by the VM; Docker sets `FORWARD` policy DROP and accepts only published-port traffic; Docker Engine 28+ also blocks routed access to unpublished ports explicitly | expected dropped; **verified by N3, never assumed**; the token is the control regardless |
| `management_plane` containers | different bridge | isolated by Docker |

`expose:` is not used as a control. No port is published for 2224 (the loopback-publication fallback of v2 is kept only as a documented alternative if N1 fails).

### 3.4 HTTP endpoint hardening (verified against Twisted 26.10.0)

Facts from the pinned code: `HTTPChannel` is a `LineReceiver` with `MAX_LENGTH = 16384` per line (request line and each header line; a longer line → `lineLengthExceeded` → connection closed), `totalHeadersSize = 16384` cumulative (exceeded → `400` and disconnect), `maxHeaders = 500`; a request line that does not parse → `_respondToBadRequestAndDisconnect()` (`400`, `loseConnection`); `HTTPFactory.timeOut = _REQUEST_TIMEOUT = 60` s idle, then `timeoutConnection()` → `loseConnection` with `abortTimeout = 15` s forced abort; `Request.gotLength(length)` buffers the body in `BytesIO` only when `length < 100000`, otherwise **`tempfile.TemporaryFile()`** on the reactor thread, and `handleContentChunk` writes every chunk without a cap. `twisted.protocols.policies` provides `LimitConnectionsByPeer` (`maxConnectionsPerPeer`) and `LimitTotalConnectionsFactory` (`connectionLimit`).

Specification:

| Limit | Value | Mechanism |
|---|---|---|
| Request line and each header line | 16,384 bytes | Twisted default `MAX_LENGTH`; exceeded → close |
| Headers in total | 4,096 bytes | `channel.totalHeadersSize = 4096` on the channel class the `Site` builds (tightened from 16,384) |
| Header count | 500 | Twisted default |
| Body | **4,096 bytes**, `Content-Length` required | `Request.gotLength` override: `length is None` → `411`, `length > 4096` → `413`, both followed by `channel.loseConnection()` before any buffering; `handleContentChunk` override counts bytes and aborts the connection if the cap is exceeded (covers chunked or lying clients). The 100,000-byte disk spill can never be reached |
| Idle timeout | **5 s** between bytes and between requests | `Site.timeOut = 5`; `abortTimeout = 15` keeps the forced abort |
| Concurrent connections | **16 total, 4 per peer** | a `Site` subclass counting connections in `buildProtocol` (returns `None` at the cap, so Twisted closes the socket) wrapped by `LimitConnectionsByPeer(maxConnectionsPerPeer=4)` |
| Methods and paths | `GET`/`POST` on three paths only; `Connection: close` on every response | resource tree; everything else `404` or `405`, empty body |
| Authentication order | header checked in `render` before the body is read from `request.content`; failure → `401`, empty body, close | `hmac.compare_digest` |
| Unauthenticated limiter | global: after 10 failures in 10 s, unauthenticated connections are closed immediately for 60 s; authenticated requests bypass it | in-memory counters; no per-peer dependence |

Malformed HTTP and arbitrary binary input: a non-HTTP first line (e.g. raw bytes from `nc`) is answered `400` and closed by Twisted's own parser; binary data without a newline accumulates at most `MAX_LENGTH` bytes before the connection is closed; an incomplete request (header never finished, "slowloris") is closed by the 5 s idle timeout and force-aborted 15 s later; a request that lies about `Content-Length` is cut by the chunk counter. Each of these costs one buffer of at most 16 KiB plus one connection slot for at most 20 s.

Reactor blocking: the handler performs only dictionary operations, `json.loads` of at most 4 KiB, `hmac.compare_digest`, and writes to a connected transport. Templates are read from the image at `start()`; no file, DNS or network I/O happens in a request; the Twisted logger call is non-blocking. The body override removes the only blocking operation Twisted would otherwise perform (`tempfile`). A unit test asserts, with a patched `tempfile.TemporaryFile`, that it is never called.

Resource exhaustion by unauthenticated connections: with 16 total slots and 5 s idle timeout, an attacker inside the container can occupy at most 4 slots (per-peer cap; its peer address is 172.28.0.10) for at most 20 s each; the host's requests arrive from 172.28.0.1 and keep their own 4 slots. A flood of `401`s trips the global limiter, which only shortens the attacker's connections further. Test H7/H8 measure both properties.

### 3.5 API
| Method and path | Body / response | Codes |
|---|---|---|
| `POST /internal/v1/sessions/{session_id}/actions` | `{decision_id, action_id, parameters: {}, profile, previous}`; checks: `action_id ∈ 1..8`, `profile ∈ {SAFE_BASELINE, PROFILE_A, PROFILE_G}`, profile matches the registry action, `parameters == {}`, session in `live`. Response `{session_id, previous_profile, previous_matches_claim, active_profile, applied: true, extension_version, extension_commit, instance_id, hook_ok}` | 200; 400; 401; 404 `session_not_found`; 405; 411; 413; 422 `unsupported_profile` / `invalid_request`; 503 `hook_unavailable` / `registry_full` |
| `GET /internal/v1/sessions/{session_id}/profile` | `{session_id, active_profile, source, decision_id, instance_id}` | 200; 401; 404 |
| `GET /internal/v1/health` | `{extension_version, extension_commit, cowrie_version, base_image_digest, instance_id, started_at, hook_ok, live_sessions, supported_profiles, template_hashes}` | 200; 401 |

### 3.6 Controller side
`controller/cowrie_http_adapter.py` (standard library `http.client`): `CowrieHttpAdapter(base_url, token, timeout_s)`; `supported_profiles()` → the three profiles only while `/health` (cached 5 s) reports `hook_ok: true`, else empty; `instance_id()` from the cache; `apply_profile()` = POST then GET → `AdapterOutcome(ok=True, "profile_applied", observed_profile=<GET>, instance_id=…, observed_previous=…)`; refused/unreachable → `adapter_unavailable`; timeout → `adapter_timeout`; 404 → `session_not_found`; 401 → `adapter_error` (misconfiguration); 5xx or GET disagreement → failure, `state_uncertain=False`. The token comes from `CDP_CONTROL_TOKEN` and never appears in results, audit or exceptions. The agent, pipeline and reward never see the adapter.

## 4. Command interception coverage
Unchanged from v2: all execution paths (`runCommand`, `sudo`, `busybox`, `bash`/`sh -c`, scripts, `$(…)`, chaining, pipelines, `exec`, background) end in the wrapped method; `nohup` and `env` never run their argument; `alias` is a no-op; `which`, `ls` and `isCommand` are tells. The lab matrix B1–B14 (§10) exercises every path under `SAFE_BASELINE`.

## 5. Risks of hooking internals
As v2, plus: the only blocking operation Twisted would perform on our behalf (`tempfile`) is removed by the body override; raw bytes from `nc` are handled by Twisted's parser and bounded by §3.4.

## 6. Profiles

**PROFILE_A** — stock Cowrie behaviour; no override (an explicit apply clears overrides). Verification: V byte-identical to the session's baseline (time fields masked).

**SAFE_BASELINE** — stock minus the 15 registered names of the five egress modules (`wget`, `/usr/bin/wget`, `dget`, `/usr/bin/dget`, `curl`, `/usr/bin/curl`, `tftp`, `/usr/bin/tftp`, `ftpget`, `/usr/bin/ftpget`, `nc`, `/bin/nc`, `/usr/bin/nc`, `netcat`, `/bin/netcat`), which resolve to "command not found" (exit 127, `cowrie.command.failed`), with all overrides cleared. Not network isolation, not egress control; other sessions and Cowrie's own services are unchanged.

**PROFILE_G** — per-session static persona/template profile (v1), template set `cdp-g-templates-v1`: `uptime`, `w`, `last` (override Python commands), `dmesg`, `lscpu`, `nproc` (override bundled text commands); arguments ignored; one synthetic persona (RFC 5737 addresses, `example.invalid` hosts); no contextual selection; texts subject to approval.

**B–F** — undefined, unbound, rejected `profile_unsupported`; Phase 12 tables untouched.

## 7. P13-5, P13-6, P13-8

### 7.1 P13-5 (D-122 and D-123 quoted; recommendation)
D-122: "Outcomes are `applied`, `rejected`, `failed` and `expired`. P_action = 2 … applies to a transition whose action was rejected, failed or expired, and the profile in effect does not change (D-113). No-op is always `applied`. `requested`, or `accepted` without `applied`, never counts as applied (D-031)."
D-123: "**Closed session** (`session_closed`): the decision the simulator takes on the closing snapshot cannot be applied to anything and pays 0 in every term; it is not counted as a failure. … Once an episode ends its ledger is closed, and a further reward request for it raises `RewardError`. The Q-update is unchanged (terminal target = r, D-102)."

A closing-snapshot decision is a real terminal transition (`end = session_closed`, `outcome = None`, reward 0, terminal Q-update, ledger closed); "no Phase 12 outcome" is the value of its `outcome` field, not the absence of a transition. **Recommendation:** controller results with code `session_closed` (Phase 7 reported the session closed) **and** `session_not_found` (the extension has no such live session, §2.6) are both represented as that closing-snapshot decision for every action. `request_expired` stays `expired` with P_action = 2. Consequences: no penalty for closures the agent could not influence; the No-op invariant holds (no outcome for any action on the closing transition); a later decision for the same session is refused by the reward as "already ended", which the live driver treats as the episode's end; no `after` snapshot may be supplied for that transition. Implementation: `controller/reward_bridge.py` returns `None` for those two codes; no Phase 12 code or value changes.

### 7.2 P13-6
Already in commit b1852fb; D-132 records it.

### 7.3 P13-8
`openapi.yaml`: new component `ActionResult` restating the 25 properties and enums of `schemas/action-result.schema.json`; `ActionStatus` becomes the pending shape (`status` const `accepted`, result fields null); `GET /api/v1/actions/{decision_id}` → `oneOf: [ActionStatus, ActionResult]`; `POST` keeps `202` `ActionAccepted`; adapter server `cowrie:2224`. `api-contract.md` describes the same two shapes. A test asserts the YAML component equals the JSON schema. Backward compatible: the five original fields exist in both shapes; the JSON schema v1.0 is unchanged.

## 8. Proposed file changes (none made) and versioning

**New:** `cowrie/Dockerfile` (base digest, copy plugin and templates, image labels for version and commit, a build stage that runs the plugin's trial tests), `cowrie/extension/cdpcontrol_core.py`, `cowrie/extension/cdpcontrol.py`, `cowrie/extension/cdpcontrol_test.py` (trial tests, run at build time), `cowrie/extension/templates/profile_g/*.txt`, `cowrie/README.md`, `controller/cowrie_http_adapter.py`, `tests/unit/test_cowrie_extension_core.py`, `tests/unit/test_cowrie_http_adapter.py`, `scripts/phase13/cowrie_lab_test.py`, `docs/COWRIE_EXTENSION.md`, `docs/phases/evidence/phase13_cowrie_lab.json`.
**Edited:** `compose.yaml` (`control_plane` `ipam` 172.28.0.0/24; `cowrie` `build`, `image`, `ipv4_address`, token env; no `expose`), `data/cowrie/etc/cowrie.cfg` (`[output_cdpcontrol]`: `enabled`, `listen_endpoints = tcp:2224:interface=172.28.0.10`, `templates_path`), `.env.example` (`CDP_CONTROL_TOKEN`, `CDP_CONTROL_URL`), `.dockerignore`, `controller/adapter.py` (two optional outcome fields), `controller/core.py` (`adapter_instance`, `session_not_found`, instance-change reset, observed-previous correction), `controller/reward_bridge.py` (P13-5), `controller/__init__.py`, `phase0_contracts/schemas/action-result.schema.json` (**no change**; `session_not_found` matches the existing `result_code` pattern), `phase0_contracts/contracts/openapi.yaml`, `phase0_contracts/docs/api-contract.md`, tests listed in §10, `scripts/phase13/cowrie_lab_check.sh` (quoting fix; prints engine version, `FORWARD` policy, network subnets, image ID, `/health`), `docs/DECISIONS.md` (D-129–D-134), `docs/CONTROLLER_ACTION_EXECUTION.md`, `docs/ARCHITECTURE.md` 3.7, `CLAUDE.md`, `docs/phases/PHASE13_REPORT.md`.
**Not changed:** `ai_core/**` (hash pins), model, datasets, fixtures, `userdb.txt`, published honeypot port, host firewall.

**Versioning:** base digest `sha256:797d45ca8823d313bec0994232b982f3b99412d4e68e234608d6c1f78d32e3fe`; extension `cdp-cowrie-ext-v1` + git commit of `cowrie/extension/` (image labels, `/health`, every response); pinned `getCommand` hash and deny set (constants, asserted at start); built image tag `autonomous-deception/cowrie:3.1.5-cdp1` and image ID (lab check, evidence, report); template set `cdp-g-templates-v1` with per-file SHA-256 (`/health`, evidence).

## 9. Security implications
As v2: stock image plus one plugin; least privilege unchanged; an in-container listener reachable by the host and by anything inside the container, made harmless by the token, authentication-first handling and the caps of §3.4; routed access from Kali verified rather than assumed; `SAFE_BASELINE` is a command-surface reduction, not a network control; no containment, disconnect, host firewall change, or new published port; one announced restart.

## 10. Test matrix (final)

| ID | Test | Runs where |
|---|---|---|
| T1–T13 | pure extension logic: computed deny set (15 names) and fail-closed on mismatch; resolve by name and every full path; `./wget` untouched; Profile G six names and paths, arguments ignored; unknown session; apply needs `live`; purge on close; **T9 liveness: apply at t=0, commands at 100/500/900/2000 s with `idle_timeout=180` keep the profile through every sweep; dead reference purges; live reference never purged by age; 24 h bound never fires with events**; cap → 503 without eviction; request validation; template bounds; global limiter leaves authenticated traffic untouched | both venvs |
| A1–A7 | HTTP adapter against an in-test stdlib server: every code; token absent from outcomes/exceptions; timeout; GET disagreement; `hook_ok: false` → no supported profiles; `instance_id` and `observed_previous` propagated | both venvs |
| C1–C6 | controller changes: P13-5 (`session_closed` and `session_not_found` → `None`; `request_expired` No-op still raises); OpenAPI `ActionResult` equals the JSON schema (`.venv-ml`, PyYAML); banned-word/name scan over `cowrie/extension/`; `session_not_found` result shape; instance-change audit record | both venvs |
| R1–R6 | restart/stale: R1 profile applied under instance i1, adapter reports i2 → next request for that session gets 404 → `expired`/`session_not_found`, all i1 states reset with `source: reset_after_adapter_restart`, audit `adapter_instance_changed`, nothing `applied`; R2 new session after restart applies normally with `adapter_instance = i2`; R3 controller belief B vs observed previous A → message records `observed_previous`, state corrected, `profile_changed` computed from the observation; R4 `session_not_found` → Phase 12 closing decision, ledger closed, reward 0; R5 later requests for a session closed at the adapter expire without an adapter call; R6 `/health` unreachable → every profile action rejected `profile_unsupported` | both venvs |
| P1–P2 | pipeline through `CowrieHttpAdapter` against the fake server; closing transition from a `session_not_found` result | both venvs |
| H1–H8 | HTTP hardening (trial tests inside the image build; real loopback listener): H1 malformed request line `GET\r\n` and `\x00\xff…\r\n` → `400`, closed; H2 1 MiB of binary without newline → closed after ≤ 16 KiB, `tempfile.TemporaryFile` never called; H3 incomplete headers held open → closed at 5 s, aborted by 20 s; H4 headers totalling > 4,096 bytes → `400`; H5 `Content-Length: 5000` → `413` before any body byte is buffered; H6 chunked body / missing `Content-Length` → `411`; H7 17 concurrent idle connections from one peer → only 4 accepted, 16 total across peers (127.0.0.1 and 127.0.0.2), the 17th closed, and an authenticated request from the other peer still answered within 100 ms; H8 200 unauthenticated requests in 2 s → limiter trips, an authenticated request in the same window is answered | image build stage (`docker compose build cowrie`, owner) |
| N1–N6 | network (owner, VM + Kali): N1 host `curl -H "Authorization: Bearer …" http://172.28.0.10:2224/internal/v1/health` → 200; N2 Kali `nc -vz -w3 10.77.10.10 2224` → refused; N3 Kali `nc -vz -w3 172.28.0.10 2224` without a route → unreachable, then with a temporary route via 10.77.10.10 → no connection (route removed afterwards); engine version and `FORWARD` policy recorded; N4 on the VM `ss -ltn | grep 2224` shows no host listener, `docker port cowrie` lists only 2222, `iptables -t nat -S DOCKER` has no 2224 rule (read-only commands); N5 `docker compose up -d --force-recreate cowrie` → N1 passes again with a new `instance_id`, same address; N6 `docker network inspect` shows 172.28.0.10 and no overlapping subnet |
| L1–L7 | lab sessions (owner): build and `/health`; S1/S2 isolation for G, SAFE_BASELINE, A; close → 404; exec session; in-container reach (`wget`/`nc` to the endpoint from a `PROFILE_A` session → 401/400, registry unchanged, parallel controller apply succeeds); liveness 15 min active then idle close; recreation: pre-restart session → 404 → `expired`; JSONL comparison | VM + Kali |
| B1–B14 | bypass matrix under `SAFE_BASELINE` in S1 (bare names and all paths; `;`, `&&`, `\|\|`, `&`, pipeline, `$(…)` and backticks, `bash -c`, `sh -c`, script file, `exec`, `busybox` and `/bin/busybox`, `sudo`, `nohup`/`env` as not-a-bypass) with S2 stock throughout | VM + Kali |
| G1–G3 | regression: both full suites; 19 hash pins; `ai_core` diff against `e16f22f` empty | both venvs |

## 11. Final proposed decision wording

| ID | Wording | Changes an existing decision? |
|---|---|---|
| **D-129 (Cowrie integration mechanism)** | The deception adapter is the project image `autonomous-deception/cowrie:3.1.5-cdp1`, built `FROM cowrie/cowrie:3.1.5@sha256:797d45ca8823d313bec0994232b982f3b99412d4e68e234608d6c1f78d32e3fe`, adding the output plugin `cowrie.output.cdpcontrol` (`cdp-cowrie-ext-v1`). The plugin wraps `HoneyPotBaseProtocol.getCommand` only after verifying the pinned SHA-256 of its source and the pinned 15-name egress deny set, and serves a bearer-token control endpoint on TCP 2224 bound to the container's static `control_plane` address 172.28.0.10 (subnet 172.28.0.0/24, gateway 172.28.0.1). Any mismatch disables the hook and leaves every profile unsupported. The pin consists of the base digest, the extension version and commit, the hook hash, the deny set and the template hashes, reported by `/health` and recorded per build. The Phase 0 OpenAPI adapter server moves from `cowrie:2223` (Telnet) to `cowrie:2224` | **Yes: D-060** (image `cowrie/cowrie:3.1.5@sha256:…` → project image built from that digest) because the per-session hook can only live inside the Cowrie process; the Phase 0 OpenAPI adapter server port; the `compose.yaml` network definition (`ipam` on `control_plane`). D-043/D-044 (private REST between containers) are kept |
| **D-130 (profile definitions v1)** | `PROFILE_A` = stock Cowrie 3.1.5 behaviour (no override). `SAFE_BASELINE` = stock behaviour with the 15 registered names of the five egress command modules (`wget`/`dget`, `curl`, `tftp`, `ftpget`, `nc`/`netcat`) resolving to "command not found" and all overrides cleared; it is a per-session command-surface reduction, not network isolation or egress control. `PROFILE_G` = per-session static persona/template profile `cdp-g-templates-v1` (`uptime`, `w`, `last`, `dmesg`, `lscpu`, `nproc`; static, argument-insensitive, no contextual selection). `applied` means the registry state was configured and verified by read-back. The initial profile of a session with no entry is `PROFILE_A` (stock), now observable through the endpoint. B–F remain undefined and unsupported | No value change: adds definitions under D-103 (meanings unchanged) and makes the D-113 initial profile observable; D-119/D-120/D-121 tables unchanged |
| **D-131 (closed-session results; clarifies D-122/D-123)** | A controller result with code `session_closed` or `session_not_found` is represented to the reward as the D-123 closing-snapshot decision for every action: `end = session_closed`, `outcome = None`, reward 0, terminal update, episode closed. `request_expired` remains `expired` with P_action = 2. The controller gains the result code `session_not_found` (status `expired`) for a session the extension no longer holds. Implemented in `controller/reward_bridge.py` and `controller/core.py` only | Clarification only: D-122 and D-123 keep every value and rule; `session_not_found` is a controller code within D-031's existing `expired` status |
| **D-132 (Phase 9 guard revision recorded)** | Commit b1852fb renamed `test_dashboard_controller_and_safety_guard_are_not_implemented_yet` to `test_dashboard_and_safety_guard_are_not_implemented_yet`, keeping the dashboard placeholder check and asserting no safety or containment module exists in `ai_core` or `controller`; the classifier-isolation guards in the same file are unchanged | Records a change to a Phase 9 test; the Phase 9 report's statement that the controller is a placeholder is superseded |
| **D-133 (action result contract)** | `phase0_contracts/schemas/action-result.schema.json` v1.0 is a Phase 0 contract. The OpenAPI gains a matching `ActionResult` component; `ActionStatus` is redefined as the pending shape (`status` = `accepted`, result fields null); `GET /api/v1/actions/{decision_id}` returns one or the other; the five original fields are present in both; a test keeps the YAML component and the JSON schema identical | **Yes:** the Phase 0 OpenAPI `ActionStatus` semantics (previously carried all five statuses) and `api-contract.md`; backward compatible for readers of the original fields; D-031 and D-044 unchanged |
| **D-134 (control-endpoint security)** | Bearer token from the environment (`CDP_CONTROL_TOKEN`), compared in constant time, never logged; authentication before the body is read; limits: 16,384-byte lines, 4,096-byte headers, 4,096-byte body with `Content-Length` required (411/413 before buffering; no disk spill), 5 s idle timeout with 15 s forced abort, 16 total and 4 per-peer connections, three resources, `Connection: close`; a global unauthenticated-failure limiter that never affects authenticated requests; no published port for 2224; routed access from the honeypot LAN verified dropped in the lab for the recorded Docker engine version; no host firewall change and no containment function. A Unix-socket transport remains a later hardening option | New; no existing decision changed |

**Phase 11 and 12:** unchanged. `git diff --stat e16f22f HEAD -- ai_core/` is empty, the working tree has no `ai_core` change, and the 19 pins stay in force. None of D-129–D-134 touches `ai_core`, the reward values, the registry, the states or the simulator.

## 12. Remaining accepted limitations
1. Routed access from Kali is blocked by Docker's forwarding rules, not by this design; it is verified in N3 for the recorded engine version and may need re-verification after a Docker upgrade.
2. After an unexpected Cowrie exit, Phase 7 keeps the dropped sessions `active` (no inactivity timeout by design); the controller handles them through `session_not_found`, and the reward closes those episodes, but Phase 7 itself is not reconciled.
3. `which`, `ls /usr/bin` and `isCommand` still show suppressed binaries under `SAFE_BASELINE`.
4. Template realism is an owner judgement; only cross-command consistency is testable.
5. Telnet is excluded; enabling it needs its own verification.
6. The token lives in `.env` on the VM (mode 600) and in two process environments; rotation is a restart.
7. The hook couples to 3.1.5 internals; any Cowrie or extension change requires updating the pinned hashes and re-running H, L, B and N.
8. Backtick substitution is assumed to share the `$(…)` path until B7 confirms.
9. `write(event)` sees every Cowrie event; the handler is O(1) but unmeasured under load.
10. The pending `ActionStatus` shape exists for a future asynchronous REST controller; the library controller never produces it.

## 13. Implementation prerequisites (explicit)
1. Owner approval of this design and of D-129 to D-134 as worded above, entered in `DECISIONS.md` before code changes.
2. Owner approval of the three profile definitions and the six Profile G template texts.
3. Lab facts recorded on the VM, read-only: `docker version --format '{{.Server.Version}}'`; `docker network ls` and `docker network inspect -f '{{.Name}} {{range .IPAM.Config}}{{.Subnet}} {{end}}' $(docker network ls -q)`; `ip route`; `ip -br addr`; `iptables -S FORWARD | head -1` (policy); on Kali `ip route`. The static subnet `172.28.0.0/24` is confirmed free or replaced before `compose.yaml` is edited.
4. A 32-byte random `CDP_CONTROL_TOKEN` and `CDP_CONTROL_URL=http://172.28.0.10:2224` added to the git-ignored `.env` by the owner (never pasted into chat or committed).
5. Lab test credentials available only from the git-ignored `data/cowrie/etc/userdb.txt`; Kali reachable at 10.77.10.20 for N2/N3/B-tests.
6. An announced maintenance window for the one restart: recreating `control_plane` with `ipam` requires `docker compose down` and `up` for the project (Cowrie sessions in progress are lost; the JSONL log is preserved on the `var` volume).
7. The `cowrie_lab_check.sh` quoting fix is applied in the same change set so that the config dump works.
8. No change to `ai_core/**`, the model, datasets, fixtures, `userdb.txt`, the honeypot port, containment, or the host firewall; Phase 13 is not declared READY until N, H, L and B all pass and the report is updated with the built image ID and the lab results.

## 14. Recommendation
Approve D-129 to D-134 as worded, confirm the subnet with the prerequisite checks, then implement in order: pure logic and tests → adapter, controller changes and tests → image, plugin, trial tests in the build → compose, config and token → N1–N6, L1–L7, B1–B14 → documentation, evidence and report. Phase 13 stays BLOCKED until the lab results exist.

---

## Approval and implementation notes (2026-11-17)

**Approved** by the project owner in chat on 2026-11-17 ("I approve Phase 13 Design v3 and decisions D-129 through D-134"), with three implementation details delegated: reject unauthenticated requests as early as Twisted permits; make the `SAFE_BASELINE` failure paths fail closed; document the D-133 compatibility implications. The text above is the approved design, unchanged. The notes below record where the implementation differs from, or corrects, it.

1. **Cowrie's own egress blocklist (correction to §3.3–§3.4, §9).** Cowrie 3.1.5's `wget`, `curl`, `tftp`, `ftpget` and `nc` all resolve their target through `cowrie/core/network.py` `resolve_allowed`, which refuses any address that is not globally routable (`BLOCKED_IPS` includes 172.16.0.0/12, 10.0.0.0/8 and 127.0.0.0/8). An attacker inside the honeypot therefore cannot reach the control endpoint at 172.28.0.10 through Cowrie's commands, contrary to the design's statement. The token, the authentication-first handling and the limits are kept as defence in depth (the endpoint is reachable from the host and from other `control_plane` containers). Lab test L4 records which way it behaves. `SAFE_BASELINE` still removes the five commands for the session; in an isolated lab with no internet route its observable effect is the "command not found" behaviour, not a change in reachable targets.
2. **Configuration location.** The `[output_cdpcontrol]` section is installed in the image as `/etc/cowrie/cowrie.cfg` (`cowrie/config/cowrie.cfg`), which Cowrie reads before the mounted `etc/cowrie.cfg`. The mounted `data/cowrie/etc/cowrie.cfg` is owned by the container user (host `dnsmasq`, uid 999) and is left untouched; the operator's keys keep priority.
3. **Authentication timing (owner item 1).** Twisted 26.10.0 calls `Request.gotLength` as soon as the header block is parsed and before any body byte is buffered; the override authenticates there. At that moment `request.method` is still a placeholder, so the method is read from the channel (`_command`, set when the request line was parsed); the image-build tests fail if a Twisted change breaks this.
4. **Length rules.** Twisted passes `length=None` only for a transfer coding (chunked); that is refused with 411 for every method. A POST without `Content-Length` is refused with 411; a declared length above 4,096 bytes with 413; an unauthenticated request with 401 before either check.
5. **Unsupported methods** are answered 501 by Twisted (`server.supportedMethods` is GET, HEAD, POST); 405 never occurs.
6. **Limiter.** Once 10 unauthenticated failures fall in 10 s, further unauthenticated requests are closed without a reply for 60 s; the tenth still receives its 401. The limiter is consulted only after authentication has failed, so no authenticated request is ever affected (the design's idea of shortening idle timeouts while throttled was dropped because it would also have applied to authenticated clients still sending headers).
7. **Hook module.** The hook lives in `cowrie/extension/cdpcontrol_hook.py` with no Twisted or Cowrie import, so it is tested in the repository venvs against a stand-in class and in the image build against the real `HoneyPotBaseProtocol`. Fail-closed rule (owner item 2): if the session lookup raises or the registry resolution raises, the 15 egress names are denied and every other name falls through to stock; each error is counted and turns `hook_ok` false.
8. **Adapter protocol.** `apply_profile` gains an optional `decision_id` argument (sent to the extension); `AdapterOutcome` gains the optional `instance_id` and `observed_previous` fields of §2.6.
9. **Result invariant.** A final `expired` may now follow `request_status` `accepted` (the extension reported the session gone after validation), as §2.6 requires.
10. **Trial module names.** The image-build test modules are `cdpcontrol_trial.py` and `cdpcontrol_hook_trial.py` (the design's §8 calls the first `cdpcontrol_test.py`). Names matching `test_*.py` or `*_test.py` would be collected by the repository's plain `pytest` run, which has no Twisted; trial runs only the modules named on its command line.
11. **Lab-script comparisons (owner's lab runs, 2026-11-17).** Cowrie's shell writes `ESC[4l` before each command's output, so template checks (L3.G, L5) compare after removing set/reset-mode sequences only; every other difference still fails. B6 (`wget &`, §10 B row) cannot be judged by the usage-line signature, because stock Cowrie prints nothing for a backgrounded `wget`; it is judged from exact JSONL events (S1: `cowrie.command.input` and `cowrie.command.failed`; S2: input and no failed event), which show rejection in S1 and none in S2, not any download. The L5.1 loop records each minute's output, SSH state and errors. Report findings 11–13.
12. **Session timeouts (D-135).** L5 (§10) needs one SSH session lasting about 18 minutes (15 minutes of activity, then the 180 s idle close), but Cowrie 3.1.5's `interactive_timeout` (code fallback 300 s) is a hard limit on SSH connection age that activity never resets. The mounted `data/cowrie/etc/cowrie.cfg` therefore sets `idle_timeout = 180` and `interactive_timeout = 1200`; every SSH session ends at most 20 minutes after authentication. This supersedes D-129's statement that the mounted file is unchanged; the extension's own configuration stays image-level (note 2).
