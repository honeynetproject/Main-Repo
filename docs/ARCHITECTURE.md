# System Architecture

**Project:** Autonomous Cyber Deception Platform Using Reinforcement Learning for Adaptive Honeynet Orchestration  
**Status:** Agreed target architecture; implementation details must be verified against the repository and pinned component versions.

## 1. Architecture goals

The architecture separates telemetry collection, AI decision-making, action execution, and containment authority. The key safety rule is that the Q-learning agent proposes only predefined deception actions; a separate controller validates and applies them. Hard containment does not depend on the ML model or the RL agent.

The platform runs inside an isolated Ubuntu virtual machine. Windows runs VMware Workstation only.

## 2. Deployment topology

```mermaid
flowchart LR
    K[Kali attacker VM]
    A[Optional analyst VM]
    W[Windows host / VMware only]

    subgraph UB[Ubuntu Server VM]
      C[Cowrie container]
      L[(Persistent Cowrie JSONL logs)]
      AI[AI Core container]
      CT[Controller container]
      FW[Restricted firewall executor - systemd service]
      D[Streamlit dashboard container]
      DB[(SQLite structured store)]

      C -->|append JSON events| L
      L -->|incremental read| AI
      AI --> DB
      AI -->|private REST action request| CT
      CT -->|session-control adapter| C
      CT -->|protected Unix-domain socket| FW
      D -->|read-only API| AI
    end

    K -->|Private honeypot LAN / SSH 2222| C
    A -->|Private management LAN| D
    W -. hosts VMs; no app or firewall logic .-> UB
```

### Deployment components

| Component | Responsibility | Authority boundary |
|---|---|---|
| Cowrie container | Emulates SSH interaction and writes event logs/session data | No host firewall authority; attacker commands are emulated, not executed on the Ubuntu host |
| AI Core container | Log following, normalization, session management, model/fallback routing, observation building, Q-learning, reporting, and FastAPI read API | No direct host firewall authority; no direct arbitrary Cowrie mutation |
| Controller container | Validates action requests, applies allowlisted per-session deception operations, coordinates safety and containment | Narrowly scoped access to approved adapters only |
| Cowrie session-control adapter | Bridges validated controller requests to the selected Cowrie version's supported per-session behaviour controls | Must be implemented and verified for the pinned Cowrie version; JSON logging is not itself a session-mutation API |
| Ubuntu firewall executor | Performs narrowly defined block/unblock operations for the Cowrie service | Ubuntu VM only; fixed request schema and restricted local IPC; no arbitrary shell or firewall text |
| Streamlit dashboard | Displays platform status, sessions, predictions, decisions, action results, containment events, and report downloads | Read-only view of platform APIs; no direct RL or firewall execution |
| SQLite | Stores normalized events and structured platform records | One controlled AI Core writer; not an event bus |
| Cowrie JSONL log | Retains original Cowrie telemetry | Raw source of truth; preserve original records |

The suggested deployment uses four application containers: `cowrie`, `ai-core`, `controller`, and `dashboard`. The firewall executor is a small systemd service inside Ubuntu, not a privileged application container.

## 3. Internal AI Core structure

Keep the AI Core components as modules in one controlled AI Core process unless a later approved architecture decision changes this. Within AI Core, use typed Python functions/data contracts rather than introducing a separate HTTP microservice for every module.

```mermaid
flowchart TD
    RAW[Cowrie JSONL] --> F[Incremental log follower]
    F --> N[Event parser / normalizer]
    N --> S[Session Manager]
    S --> P[ClassifierRouter]
    P -->|model available and valid| M[Trained DistilBERT]
    P -->|model unavailable / failed / invalid| R[Rule-based fallback]
    M --> O[Observation Builder]
    R --> O
    O --> Q[Tabular Q-learning agent]
    Q -->|decision: action ID + state/reason metadata| API[Private controller client]
    API --> CT[Controller + Safety Guard]
    CT --> AD[Allowlisted Cowrie adapter]
    AD --> COW[Cowrie session behaviour]
    S --> DB[(SQLite)]
    P --> DB
    Q --> DB
    CT --> DB
    S --> REP[Report builder]
    DB --> APIREAD[FastAPI read endpoints]
    APIREAD --> DASH[Streamlit dashboard]
    REP --> ART[STIX 2.1 / PDF artifacts]
```

### 3.1 Event Normalizer

Reads Cowrie's append-only JSONL output incrementally. It converts each complete raw record to a validated internal event while retaining the original event and provenance. It owns parsing, normalization, validation, internal event identity, and ingestion position. It does not classify intent or choose deception actions.

### 3.2 Session Manager

Groups events by Cowrie's `session` value. It maintains active, evolving session records, ordered command history, summary counters, and closure information. A session snapshot can be useful before the session is complete. `full_session` means the cumulative command text observed so far; it does not mean the session has ended.

### 3.3 ClassifierRouter

Provides one stable classification interface. It loads the existing trained model once at process start. When the model cannot load, inference fails, tokenization fails, a timeout occurs, or the output is invalid, it routes to the deterministic rule fallback. A valid `Harmless` prediction is not a model failure. Fallback evidence must be identified as heuristic and must not be presented as calibrated model probability.

### 3.4 Observation Builder

Maps validated classification output and session behaviour to the approved six-feature state representation. It keeps risk distinct from model confidence and handles multi-label predictions according to a documented rule.

*Implemented in Phase 11* (`ai_core/observations/`; rules D-095 to D-101 and D-109; contract `docs/RL_OBSERVATION_QLEARNING.md`). It reads the Phase 7 session row and the classification result as its schema v1.1 dict, so it never imports the classifier package. A missing, failed or invalid classification becomes an explicit "no usable classification" state within the 144, never Harmless. It emits the Phase 0 `observation` v1.0 record plus a separate derivation record.

### 3.5 Tabular Q-learning agent

Uses the 144-state discrete space and nine approved action IDs. It returns a decision record. It does not execute operating-system commands, modify Cowrie directly, terminate a session, or perform IP blocking.

*Implemented in Phase 11* (`ai_core/rl/`; D-102 to D-108 and D-110). It provides epsilon-greedy selection over all nine actions in every state, the Bellman update, a checksummed JSON Q-table under `STATE_DIR`, and an offline scripted simulator. Rewards arrive through an interface; the project reward function is Phase 12. Each decision becomes a Phase 0 `action-request` handed to a controller port. Until Phase 13 that port only records the request with status `requested`. Phase 11 is offline: it is not connected to `ai_core.ingest`.

*Phase 12* adds the intent-aware reward function `cdp-reward-v1` (`ai_core/rl/intent_reward.py`; D-111 to D-128; contract `docs/REWARD_FUNCTION.md`). It has seven separately logged components (engagement, command activity, intent value, phase alignment, IoC matching, risk penalty, resource overhead) plus a penalty for failed actions, and it is bounded by construction. It reaches the agent through the Phase 11 reward interface, inside the offline scripted simulator only. Its values are provisional, IoC evidence is unavailable, and the safety trigger is a scripted simulation input; no Safety Guard exists yet.

*Phase 13A* trains the agent offline (`ai_core/rl_training/`; D-136 to D-208; contract `docs/RL_TRAINING.md`;
report `docs/phases/PHASE13A_REPORT.md`). The pinned agent is driven through the adapter only, in a closed-loop
simulator (E1, catalogue `cdp-response-v1`) with `rules` router caches. The final verdict is NOT READY: the learned
policy ties the reward-table rule RB-2 on the sealed test set, and 3 of 10 seeds expose egress in one RISKY state.
The bundle `artifacts/rl/cdp-policy-20261120-341d1da74285/` is for assessment only; nothing is wired live.

### 3.6 Controller and Safety Guard

The Controller validates each requested action against the session state, action allowlist, parameters, expiry, and idempotency requirements. It records request and final execution status separately. The Safety Guard independently evaluates configured hard safety conditions. A safety decision must remain available even if DistilBERT or the rule classifier is unavailable.

*Implemented in Phase 13 (controller core)* (`controller/`; contract `docs/CONTROLLER_ACTION_EXECUTION.md`). `RLController` re-validates each Phase 0 `action-request` (structure, idempotency key, decision-ID reuse, age, session status read from the Phase 7 database, resolution through the Phase 11 registry, allowlist), records the request and the final result separately (`action-result` v1.0; final statuses `applied`, `rejected`, `failed`, `expired`; `accepted` is never reported as applied), tracks each session's active profile apart from the Q-table, restores the last valid profile after a partial failure, and fails closed. `ExecutingControllerPort` plugs it into the Phase 11 pipeline in place of the recording port. It is a library, not the `controller` service: no REST API, no image, not wired into ingestion. The Safety Guard is not implemented and D-033 stays open.


*Audit remediation 2026-11-19* (D-172, D-175, D-179, D-185): the controller now runs as the `controller` service (`controller/service.py`: `POST /api/v1/actions` -> 202, `GET /api/v1/actions/{id}` -> final result) with a durable store (`controller/store.py`). The Safety Guard is implemented as the separate `safety_guard/` package and `safety-guard` container: it follows the Cowrie log into its own database (independent of AI Core, the classifier, RL and the RL controller), evaluates the explicit D-033 triggers decided by D-185, and in `enforce` mode blocks the source through the firewall executor and closes the session through the extension's guard-only route, recording and verifying both results separately (D-036). The RL controller still contains no containment code.
### 3.7 Cowrie adapter

Maps an approved action ID to a preconfigured per-session behaviour change. The exact bridge must be implemented against the selected Cowrie version. Begin with no-op and one verified behaviour change; do not assume Cowrie's JSON output interface can mutate live sessions.

*Phase 13 audit* (`docs/CONTROLLER_ACTION_EXECUTION.md` section 6): the pinned Cowrie 3.1.5 deployment offers no supported runtime mechanism for a per-session behaviour change (configuration read once at start-up; hostname, SSH banner and honeyfs contents static; no response-delay feature; no control API; operator `txtcmds` files global and not mounted), and the repository defines no concrete Cowrie settings for `SAFE_BASELINE` or Profiles A–G. The only adapter shipped is `UnverifiedCowrieAdapter`, which verifies no profile: profile actions are rejected as `profile_unsupported`, never reported applied, and No-op is applied. A verified adapter needs an approved mechanism and profile definitions first (Phase 13 report, section 5).

*Phase 13 second pass* (D-129 to D-134; `docs/COWRIE_EXTENSION.md`; extension `cdp-cowrie-ext-v2` since D-171, which also denies path variants of the egress commands by resolved command class, and adds the guard-only disconnect route of D-175): the project image `autonomous-deception/cowrie:3.1.5-cdp1` (FROM the pinned 3.1.5 digest) adds the output plugin `cowrie.output.cdpcontrol`, which wraps `HoneyPotBaseProtocol.getCommand` after verifying its pinned source hash and the 15-name egress deny set, keeps a per-session registry keyed by Cowrie's `transportId`, and serves a token-authenticated endpoint on the static `control_plane` address 172.28.0.10:2224 (never published). Bound profiles: `PROFILE_A` (stock), `SAFE_BASELINE` (egress commands resolve to "command not found"), `PROFILE_G` (six static templates). The controller reaches it through `CowrieHttpAdapter` and reconciles its state when the extension restarts. B–F stay unsupported. Lab-verified on 2026-11-17 (`docs/phases/PHASE13_REPORT.md` section 16.8). Cowrie session timeouts (D-135): `idle_timeout` 180 s and `interactive_timeout` 1200 s, the latter a hard limit on SSH connection age in Cowrie 3.1.5, so every session ends at most 20 minutes after login.

### 3.8 Ubuntu firewall executor

A restricted systemd service inside Ubuntu performs fixed block/unblock operations for the Cowrie published SSH endpoint. It accepts structured requests over protected local IPC, validates source IP/session/target scope, and performs only allowlisted operations. The controller must not receive general host-administration access.


*Implemented 2026-11-19* (D-175): `deploy/firewall-executor/cdp_firewall_executor.py`, a systemd service with a Unix socket (0660, group `cdp-firewall`), fixed operations only, one ipset and one `DOCKER-USER` rule scoped to 172.28.0.10 TCP 2222, protected networks refused, fsynced audit log. Separately, `deploy/egress/` drops new outbound connections from Cowrie (D-177).
### 3.9 Dashboard and reporting

The dashboard reads platform data through FastAPI endpoints and displays source/session details, classifier method, RL decision, controller result, containment result, and report status. Report generation uses stored session/event records and produces STIX 2.1 and PDF artifacts.


*Implemented 2026-11-19* (D-179 to D-181): the read API is a standard-library server inside AI Core (`ai_core/api/server.py`, the Phase 0 `/api/v1` paths; FastAPI was not needed for read-only JSON and keeps the image standard library only); the Streamlit dashboard (`dashboard/`) is a read-only client; `ai_core/reports/` writes one STIX 2.1 bundle and one PDF per closed session from the same content record.
## 4. End-to-end event and decision lifecycle

1. An attacker test client connects to Cowrie over the isolated honeypot LAN.
2. Cowrie writes JSON event records to its persistent JSONL log.
3. The incremental follower reads only complete lines and maintains a restart-safe file checkpoint.
4. The normalizer parses and validates each event, creates an internal `event_uid`, and preserves raw JSON and source position.
5. The Session Manager inserts the event idempotently and updates the session keyed by Cowrie session ID.
6. As command events arrive, the Session Manager updates the cumulative ordered command history and current session snapshot.
7. At the separately validated inference checkpoint, the ClassifierRouter classifies the cumulative text using the exact training preprocessing, or uses the rule fallback.
8. The Observation Builder converts classification and behaviour features into a valid discrete state.
9. The Q-learning agent chooses one of the nine approved action IDs and records its decision.
10. The Controller validates and applies the action using the Cowrie adapter. It records `accepted` separately from `applied`.
11. In parallel, the Safety Guard checks its independent containment rules. If a containment trigger fires, the controller marks the session contained, requests a per-session disconnect, requests a scoped source-IP block from the Ubuntu firewall executor, verifies the results, and records the containment event.
12. The dashboard displays the session and action/containment lifecycle. Closed-session data can be used to produce STIX 2.1 and PDF reports.

The sequence above describes the target flow. Phase 7 implements only the event follower, normalizer, and session store/manager; classifier, RL, controller and containment integration belong to later phases. Phases 8–9 implement step 7 as a library, Phase 11 implements steps 8–9 offline, Phase 12 adds the reward for step 9 offline, and Phase 13 implements the controller of step 10 with a verified Cowrie adapter for three profiles.

*Audit remediation 2026-11-19 (D-173, D-174, D-178):* steps 7–12 are wired. `ai_core/service.py` runs the follower; after each committed batch `ai_core/orchestrator` classifies at the D-072 checkpoint (15 commands, re-classify while not truncated, once at close), makes no decision before the first usable classification, selects the action with the frozen RB-2 policy table masked to the controller's verified actions (step 9 uses the deployed table, not online learning), and in `act` mode submits it to the controller service. The Safety Guard (step 11) and reports/dashboard (step 12) run as described in 3.6 and 3.9. Default modes are `shadow` and `detect` until the owner's lab check (`docs/RUNBOOK.md`).

## 5. Incremental session model

Cowrie events arrive over time. Therefore, a session is not a single complete object delivered at connection close. It is an evolving record.

Example lifecycle:

| Event received | Current command text | Session state |
|---|---|---|
| Session connect | Empty | Active; incomplete |
| Command `id` | Cumulative text containing `id` | Active; incomplete |
| Command `uname -a` | Cumulative text containing both commands in training-compatible order | Active; incomplete |
| More commands | Updated cumulative text | Active; incomplete |
| Session-close event | Final observed command text | Closed; complete according to the observed close event |

Do not mark a session complete simply because no event has arrived recently. A timeout-based closure is permissible only when an explicit timeout policy is configured and its reason is recorded. Late-arriving records must be retained and ordered without silently reopening a closed session.

## 6. Internal event contract

The playbook's canonical event shape is the minimum common contract:

```json
{
  "event_uid": "sha256:...",
  "raw_fingerprint": "sha256:...",
  "source": "cowrie",
  "source_event_type": "cowrie.command.input",
  "timestamp_utc": "2026-10-25T10:00:00Z",
  "session_id": "abc123cowrieid",
  "source_ip": "10.77.10.20",
  "command": "uname -a",
  "raw_event": {"...": "original JSON retained"}
}
```

The implementation may add typed fields such as `timestamp_original`, `message`, `username`, `log_file_id`, `byte_offset`, `ingestion_sequence`, `validation_errors`, and `raw_line`. Additions must be documented and must not change the meaning of the canonical fields.

## 7. Persistence model

Keep Cowrie's original JSONL log as the raw evidence source. Use SQLite for structured, queryable platform records unless the repository already contains an approved equivalent. Suggested tables are:

- `events` — normalized fields, raw JSON, `event_uid`, `raw_fingerprint`, source location.
- `sessions` — session summary, current cumulative command text, status, closure details.
- `commands` — ordered command inputs linked to `event_uid` and `session_id`.
- `predictions` — later classifier output and metadata.
- `rl_decisions` — later observations, state/action IDs, Q-value/reason/reward metadata.
- `action_results` — controller request and final outcome.
- `containment_events` — later safety/containment request and verified result.
- `reports` — generated STIX/PDF references and status.

Put a unique constraint on `events.event_uid`. The normalizer must be able to insert an event and update its session in a transaction. Keep one controlled AI Core database writer; SQLite is not a multi-writer event bus.

## 8. Network and privilege boundaries

- Cowrie listens on the intended isolated Ubuntu honeypot interface and TCP/2222.
- The dashboard is reachable only from the management network.
- The controller API is private to the Docker Compose network and is not published on attacker-facing host interfaces.
- The firewall executor is not reachable from the attacker network; use a protected Unix-domain socket or equivalent narrow local IPC.
- For Docker's iptables backend, published-port traffic may be forwarded through Docker NAT. Validate the actual interface/bridge and use the documented `DOCKER-USER` filtering point where applicable. Do not assume ordinary UFW `INPUT` rules protect published container ports.
- A source-IP block affects future attempts from that source to the scoped Cowrie service; it is distinct from disconnecting one active Cowrie session.
- No container receives `--privileged`, the Docker socket, or broad host network administration privileges merely to implement containment.

## 9. Traceability

Use shared identifiers across components:

- `event_uid` — unique ingested event record.
- `session_id` — Cowrie session identity.
- `prediction_id` — classifier result identity (introduced in classifier phase).
- `decision_id` — Q-learning decision identity.
- `action_result_id` or a documented action-result key — controller execution result.
- `containment_event_id` — safety/containment record.
- `report_id` — generated report identity.

All component logs should be structured and include the relevant correlation identifiers. Avoid logging secrets or unnecessary raw session content in general application logs.
