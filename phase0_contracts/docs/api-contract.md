# API contract and service boundaries

## 1. Communication policy

- Event normalizer, session manager, classifier router, fallback, observation builder and Q-learning run inside one AI Core process initially and use typed Python interfaces, not separate HTTP services.
- Cowrie JSONL is read by an AI Core log-following worker through a read-only shared volume. Stock Cowrie does not automatically POST to the AI Core API.
- AI Core calls the separate Honeynet Controller over a private Docker network.
- Controller calls a custom Cowrie control adapter over a private network. This adapter must be implemented; stock log output is not a session-control API.
- Controller requests VM firewall operations through a protected Unix-domain socket to a narrowly scoped executor running inside the Ubuntu VM. Windows is not involved.
- The Flask dashboard reads the AI Core's dashboard API; it does not execute actions or firewall operations.

## 2. Service names and ports

| Service | Internal address | Exposure |
|---|---|---|
| AI Core | `http://ai-core:8000` | Docker backend network only |
| Controller | `http://controller:9000` | Docker backend network only |
| Cowrie control adapter | `http://cowrie:2223` (proposed) | Backend network only; custom implementation |
| Flask dashboard | `http://10.77.20.10:8501` | Management network only |
| Cowrie SSH | `10.77.10.10:2222` | Honeypot network only |
| Firewall executor | Unix socket | Ubuntu VM local socket only |

The Cowrie control adapter is the project image's extension on TCP 2224 (D-129), bound only to Cowrie's static `control_plane` address `172.28.0.10` and never published (D-134); 2223 is Cowrie's own Telnet port and is not used. Do not publish ports 8000, 9000, 2223 or 2224 to the attacker network.

## 3. API endpoints

### Controller
- `POST /api/v1/actions` — submit an allowlisted deception action; returns `202 Accepted` with `decision_id` and status `accepted`.
- `GET /api/v1/actions/{decision_id}` — returns `ActionStatus` while the request is pending (`status: accepted`, result fields null) and the `action-result` v1.0 record (`ActionResult`, `schemas/action-result.schema.json`) once final (`applied`, `rejected`, `failed`, `expired`). See section 5 for compatibility (D-133).
- `POST /api/v1/containments` — submit a Safety Guard containment request, independent of RL action selection.

### AI Core dashboard/read API
- `GET /api/v1/health`
- `GET /api/v1/status`
- `GET /api/v1/sessions?status=active`
- `GET /api/v1/sessions/{session_id}`
- `GET /api/v1/sessions/{session_id}/decisions`
- `GET /api/v1/reports`
- `GET /api/v1/reports/{report_id}/download?format=pdf|stix`

### Custom Cowrie control adapter
- `POST /internal/v1/sessions/{session_id}/actions` — set one live session's profile (`SAFE_BASELINE`, `PROFILE_A` or `PROFILE_G`, D-130); body `{decision_id, action_id, parameters: {}, profile, previous?}`.
- `GET /internal/v1/sessions/{session_id}/profile` — the profile in effect (`stock` means `PROFILE_A`); the controller reports `applied` only after this read-back agrees.
- `GET /internal/v1/health` — versions, pins, `instance_id` (new on every start), `hook_ok`.
- All three require `Authorization: Bearer <CDP_CONTROL_TOKEN>`; served by `cowrie.output.cdpcontrol` (`docs/COWRIE_EXTENSION.md`), not by stock Cowrie.

### Firewall executor
Use a Unix-domain socket with a narrow JSON request, e.g. `block_source` or `unblock_source`, plus session ID and validated source IP. It must not accept arbitrary command strings or arbitrary firewall rules.

## 4. Request/response behavior

- All JSON APIs use versioned paths and UTC ISO-8601 timestamps.
- Include `request_id`, `decision_id`, or `correlation_id` to trace a flow across services.
- Use an idempotency key for action and containment requests so retries do not duplicate effects.
- `202` means accepted for processing, not successfully applied.
- Use explicit final statuses; the dashboard must not display `accepted` as `applied`.
- Use `400/422` for invalid fields, `404` for unknown session/decision, `409` for invalid session state/conflict, and `503` for unavailable dependencies.
- Validate all requests with Pydantic models and publish the generated OpenAPI document.
- Keep API credentials in environment/secrets, not Git. Restrict the backend network and use service authentication even on the internal network.

## 5. Action result compatibility (D-133, 2026-11-17)

`GET /api/v1/actions/{decision_id}` now has two response shapes, distinguished by `status`:

| Shape | `status` | Fields |
|---|---|---|
| `ActionStatus` (pending) | `accepted` | `decision_id`, `status`; `result_code`, `result_message`, `completed_at` are null |
| `ActionResult` (final; `schemas/action-result.schema.json` v1.0) | `applied`, `rejected`, `failed`, `expired` | 25 fields, including the five above, `request_status`, `requested_profile`, `previous_profile`, `active_profile`, `profile_applied`, adapter fields and timestamps |

What stays compatible:
- A client that reads only `decision_id`, `status`, `result_code`, `result_message` and `completed_at` keeps working on both shapes; the field names, meanings and the five status values are unchanged.
- A record valid under the final shape also validates against the previous `ActionStatus` definition, which allowed additional properties and the same five statuses.
- Over this endpoint `decision_id` is always a UUID; the JSON schema allows `null` only for a malformed request that the controller could not read, which has no `decision_id` to fetch it by.

What changes:
- A client that expected `status: accepted` to be a final value must read `request_status` on the final record (`accepted`, `rejected` or `expired`) and treat `status` as the final outcome (D-031: request and final result are stored separately).
- The pending shape is narrower than before: `status` is only `accepted` and the three result fields must be null.
- On the final shape `result_code` is never null (pattern `^[a-z_]{1,64}$`) and `completed_at` is always set.
- Code generated from the OpenAPI document sees a union (`oneOf` with a `status` discriminator) instead of one type.
- New result code `session_not_found` (status `expired`): the Cowrie extension no longer holds the session (D-131).

Present state: no REST controller or dashboard consumes this endpoint yet. The library controller (`controller/`) has no pending state and only produces final `ActionResult` records. A test keeps the OpenAPI `ActionResult` component identical to the JSON schema.
