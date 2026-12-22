# System Architecture

**Project:** Autonomous Cyber Deception Platform Using Reinforcement Learning for Adaptive Honeynet Orchestration  
**Status:** Target architecture, reconstructed 2026-11-21 around the RL-driven adaptive honeypot objective (D-211 to D-232; `docs/RECONSTRUCTION_PLAN.md`). Section 10 records what the code implements today; the rest describes the approved target. Implementation details must be verified against the repository and the pinned component versions.

## 1. Architecture goals

The platform exists so that a **learning agent adapts the honeypot to each attacker** (D-211). A tabular Q-learning agent observes the attacker's behaviour, the active deception and the attacker's reaction, and selects a deception action. The controller validates the action and applies it to that attacker's Cowrie session, where it visibly changes the responses. The reaction to the change becomes the reward, and the agent learns from it online.

Four separations hold throughout:
1. **Telemetry** comes from Cowrie's append-only JSONL; the raw log is the evidence (D-040).
2. **Decisions** are made by the agent inside AI Core. The agent has no direct access to Cowrie, the network or the host.
3. **Execution** belongs to the controller, which enforces an allowlist, a permitted-action policy and a switch limit (D-224), and to the Cowrie extension, which implements every deception module without outbound network access (D-218).
4. **Containment** belongs to the independent Safety Guard and the restricted firewall executor. Neither the agent nor the classifier can reach them (D-225).

The platform runs inside an isolated Ubuntu virtual machine. Windows runs VMware Workstation only.

## 2. Deployment topology

```mermaid
flowchart LR
    K[Kali attacker VM / persona runner]
    A[Optional analyst VM]
    W[Windows host / VMware only]

    subgraph UB[Ubuntu Server VM]
      C[Cowrie container + extension v3]
      L[(Persistent Cowrie JSONL logs incl. cdp.deception.* events)]
      AI[AI Core container: ingestion, classifier, adaptive agent]
      CT[Controller container]
      SG[Safety Guard container]
      FW[Restricted firewall executor - systemd service]
      D[Flask dashboard container]
      DB[(SQLite structured store + Q-table state)]

      C -->|append JSON events| L
      L -->|incremental read| AI
      L -->|independent incremental read| SG
      AI --> DB
      AI -->|private REST action request| CT
      CT -->|per-session profile API| C
      SG -->|guard-only disconnect route| C
      SG -->|protected Unix-domain socket| FW
      D -->|read-only API| AI
    end

    K -->|Private honeypot LAN / SSH 2222| C
    A -->|Private management LAN| D
    W -. hosts VMs; no app or firewall logic .-> UB
```

### Deployment components

| Component | Responsibility | Authority boundary |
|---|---|---|
| Cowrie container (project image, extension `cdp-cowrie-ext-v3`) | Emulates SSH. Per session, applies the active deception profile: denied, offline or simulated network commands, bounded delay, decoy files, breadcrumbs, friction, contextual templates. Emits `cdp.deception.*` telemetry | No host authority. Attacker commands are emulated, never executed. **No profile opens an outbound connection** (D-218) |
| AI Core container | Log following, normalization, sessions, classifier and fallback, adaptive observation, reward, online Q-learning, decision records, read API, report hand-off | No firewall authority. It changes Cowrie only by asking the controller |
| Controller container | Validates action requests (allowlist, permitted-action policy, switch limit, session state, idempotency), applies them through the extension, reads back, records `accepted` and `applied` separately | Narrow access to the extension's control route; no firewall, no disconnect |
| Safety Guard container | Its own follower and triggers (`deploy/safety/guard_triggers.json`). Marks sessions contained, disconnects through the guard-only route, blocks the source through the executor | Independent of the classifier, the agent and the controller |
| Ubuntu firewall executor | Fixed block/unblock operations for Cowrie's published SSH service | Ubuntu VM only; Unix socket; fixed schema; protected networks refused |
| Flask dashboard (Jinja2, waitress; D-356) | Read-only analyst view (Phase 16) | Reads AI Core APIs only |
| SQLite | Events, sessions, predictions, decisions, transitions, rewards, action results | One AI Core writer |
| Cowrie JSONL log | Original telemetry, including the extension's deception events | Raw source of truth |

The deployment uses four application containers (`ai-core`, `controller`, `safety-guard`, `dashboard`) next to `cowrie`. The firewall executor is a systemd service, not a privileged container.

## 3. Internal AI Core structure

AI Core components are modules in one process with typed Python calls (D-006).

```mermaid
flowchart TD
    RAW[Cowrie JSONL] --> F[Incremental log follower]
    F --> N[Event normalizer]
    N --> S[Session manager]
    S --> P[ClassifierRouter: DistilBERT or rule fallback]
    S --> X[Reaction and behaviour extractor]
    P --> O[Adaptive observation builder]
    X --> O
    O --> Q[Online tabular Q-learner]
    Q -->|action within permitted set| CC[Controller client]
    CC --> CT[Controller]
    CT --> EXT[Cowrie extension v3: session profile]
    EXT -->|cdp.deception.* + next commands| RAW
    X --> RW[Outcome reward over the decision window]
    RW --> Q
    S --> DB[(SQLite)]
    Q --> DB
    RW --> DB
    DB --> API[Read API]
```

### 3.1 Event normalizer and session manager (Phases 7, retained)
They read the JSONL incrementally, normalize every record (any `eventid`, so the deception events need no change), keep provenance, and recompute session aggregates from stored rows. `full_session` reproduces the training preprocessing exactly. Sessions close on `cowrie.session.closed` or the inferred-timeout rule (D-168).

### 3.2 ClassifierRouter (Phases 8–10, retained)
DistilBERT, with a deterministic rule fallback, produces intent labels. The model reads about the first 15 commands (Phase 10), so labels arrive late. They **refine** the observation's stage feature when usable, but **never gate** a decision (D-222). The classification cadence of D-072/D-174 is kept for labels and reports. With `DISPLAY_CLASSIFICATION=1` (D-424), sessions below that checkpoint are also classified, in the follower's idle tick after the batch's decisions, for the dashboard and reports only: the agent never reads those `display` rows, so its observation is unchanged. Next to the classifier, the technique detection layer `cdp-detect-v1` (D-425, `docs/DETECTION_LAYER.md`) names the ATT&CK technique behind each command for the dashboard and reports; it is computed on read and never reaches the agent.

### 3.3 Reaction and behaviour extractor (Phase 11 v2)
From the stored events of one session, it derives the stage, tempo, behavioural risk (`cdp-behavior-v1`), command types (`cdp-cmdtype-v1`) and deception engagement (`cdp.deception.*`). It also derives the attacker's **reaction since the last decision**: progressed to a new command type, repeated or retried, or none.

### 3.4 Adaptive observation builder (Phase 11 v2)
It encodes `cdp-adaptive-state-v1` (D-221): stage, tempo, last reaction, deception engaged, active profile family and behavioural risk. Including the active profile and the reaction makes the state reflect what the agent did and how the attacker answered, which the v1 state could not.

### 3.5 Online tabular Q-learner (Phase 11 v2)
`cdp-adaptive-agent-v1` (D-216):
- ε-greedy over the controller's permitted set;
- the Bellman update uses the executed action and the maximum over the next permitted set;
- one episode is one session;
- a transition closes at the next decision point, or when the session closes or is contained.

The Q-table and visit counts are persisted atomically with checksums, versions and a configuration hash. There are periodic checkpoints and rollback. Modes are `off`, `shadow`, `act-frozen` and `act-learn` (D-215). It can be warm-started from a simulator-trained bundle with matching versions.

### 3.6 Outcome reward (Phase 12 v2)
`cdp-adaptive-reward-v2` (D-223; values calibrated in the Phase 13C simulator and frozen, D-319), computed from the telemetry between two decision points.
- **Positive terms:** novelty, deception engagement, new IoCs, bounded dwell.
- **Negative terms:** switch cost, action failure, inconsistency.
- **Excluded:** profile–phase lookup tables, terms that depend on the profile alone, and safety terms.

Components are logged separately.

### 3.7 Controller (Phase 13 v2)
It re-validates every request:
- structure, idempotency, age and session status;
- contained and closed sessions are refused (D-187);
- the allowlist;
- the permitted-action policy and the switch limit from `deploy/policy/permitted_actions.json` (D-224);
- the extension's verified-module list.

It applies the action, reads back the session's profile, and records `accepted` separately from `applied`, `rejected`, `failed` and `expired` (D-031). It restores the last valid profile after a partial failure and fails closed.

### 3.8 Cowrie extension v3 (Phase 13 v2)
A Cowrie output plugin in the project image (pinned Cowrie 3.1.5). It keeps the v2 mechanism:
- the pinned, verified `getCommand` wrapper;
- the per-session registry keyed by `transportId`;
- a token-authenticated control endpoint on the private `control_plane`;
- the guard-only disconnect route.

It adds one behaviour module per profile (`docs/DECEPTION_ACTIONS.md`). Network command classes always resolve to project commands that never touch the network. Delays are bounded. Decoy, lure and template content comes from vetted static sets. The plugin also enforces the monotone-world rule (D-219) and emits `cdp.deception.*` events through the session's log dispatch (D-220). Every Cowrie internal it touches is pinned by source hash; any mismatch disables the hook, and the controller then rejects every profile action.

### 3.9 Safety Guard and firewall executor (Phase 14, retained)
The guard has its own follower and triggers, and modes `off`, `detect` and `enforce`. It never imports the classifier, the agent, the orchestrator or the controller. A contained session gets no further deception action, and containment ends the agent's episode. The executor has fixed operations, refuses protected networks and keeps an audit log. Separately, a DOCKER-USER rule drops new outbound connections from Cowrie (D-177) as defence in depth.

### 3.10 Dashboard and reporting (Phases 16–17)
Read-only API views and STIX 2.1/PDF reports. Their specifications add the agent's decisions, reward components, learning curves and deception effects. STIX 2.1/PDF reports (Phase 17) were implemented on 2026-12-04 under the owner's authorization (D-365; READY [IMPL] [LAB]: live checks passed on 2026-12-04, owner's look at the normal report clean on 2026-12-05, D-376, D-377, `docs/phases/PHASE17_REPORT.md`): reports read the database, the guard store and the committed code only, wait for the Safety Guard (R-09, D-369) and label every datum `[LAB]`, `[SIM]` or `[IMPL]`. **The vertical slice, the comparative evaluation and the handover (Phases 18–20) still await the owner's authorization (D-212).**

## 4. End-to-end decision and learning lifecycle

1. An attacker (a human from Kali, or a persona from the persona runner) connects to Cowrie over the honeypot LAN.
2. Cowrie writes JSON events; the extension adds `cdp.deception.*` events for the session's active profile.
3. The follower reads complete lines; the normalizer and session manager update the session in one transaction per batch.
4. **Decision point** (D-222): the first batch after login, and every batch that adds a command to an active, non-contained session.
5. The extractor and the observation builder produce `s_t`. If a usable classification exists, its labels refine the stage.
6. If the session has a pending transition `(s_{t-1}, a_{t-1})`, the reward `r_{t-1}` is computed from the telemetry since that decision. In `act-learn` mode, Q is updated with the next permitted set.
7. The agent selects `a_t` from the permitted set P(`s_t`): ε-greedy in `act-learn`, greedy in `act-frozen` and `shadow`.
8. `shadow`: the decision is recorded and nothing is submitted. `act-*`: a profile-changing action goes to the controller, which validates, applies, reads back and records the final result. The executed action, which is No-op if the request was rejected, closes the transition.
9. The extension applies the new profile to that session only. The attacker's subsequent commands get the new responses.
10. On session close or containment, the final transition is terminal; the Q-table is checkpointed according to policy.
11. Independently and in parallel, the Safety Guard evaluates its triggers. In `enforce` mode it contains: the controller refuses further actions, the extension disconnects through the guard route, the executor blocks the source, and both results are verified separately.
12. The read API exposes sessions, predictions, decisions, transitions, reward components, action results and containments (Phase 15 v2). Dashboard and reports follow when authorized.

**Latency limit (measured, not hidden):** an action takes effect on the next command Cowrie processes after the extension has applied it. With the follower polling every `FOLLOW_POLL_INTERVAL_S` (target 0.25 s, D-222), a bot that sends its whole script in one burst may finish before the first action applies. The action-to-effect latency is recorded per decision and reported.

## 5. Incremental session model

Cowrie events arrive over time, so a session is an evolving record:

| Event received | Current command text | Session state |
|---|---|---|
| Session connect | Empty | Active; incomplete |
| Successful login | Empty | Active; first decision point (opening action) |
| Command `id` | Cumulative text containing `id` | Active; decision point |
| Command `uname -a` | Both commands in training-compatible order | Active; decision point |
| Session-close event | Final observed command text | Closed; terminal transition |

Do not mark a session complete simply because no event has arrived recently, except under the explicit inferred-timeout policy (D-168), whose reason is recorded. Late records are retained and ordered without silently reopening a closed session.

## 6. Internal event contract

The canonical event shape is the minimum common contract:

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

Deception events use the same shape with `source_event_type` `cdp.deception.<name>`. Their fields are defined in `docs/DECEPTION_ACTIONS.md` §5.

## 7. Persistence model

Keep Cowrie's original JSONL as the raw evidence. SQLite tables:
- **Existing:** `events`, `sessions`, `commands`, `predictions`, `rl_decisions`, `action_results`, `reports`.
- **Added by Phase 11/12/15 v2 (additive migration only):**
  - `adaptive_decisions`: state, permitted set, selected and executed action, mode, agent version, Q-values snapshot, ε;
  - `adaptive_transitions`: s, a, r, s′, terminal, reward components, window bounds, update result;
  - `agent_checkpoints`: path, SHA-256, config hash, episode and update counters.
- **Separate store:** the Q-table itself lives under `STATE_DIR` as a checksummed JSON file. The guard keeps containment records in its own store.

There is one AI Core writer. `event_uid` is unique.

## 8. Network and privilege boundaries

- Cowrie listens on the isolated honeypot interface, TCP/2222. Its control endpoint (172.28.0.10:2224) is never published.
- No deception profile opens an outbound connection (D-218). The DOCKER-USER egress drop for 172.28.0.10 is defence in depth (D-177).
- The dashboard is reachable only from the management network.
- The controller, AI Core and guard APIs live on the internal `app_plane` and require bearer tokens (D-191).
- The firewall executor is reachable only through its Unix socket.
- No container receives `--privileged`, the Docker socket or `NET_ADMIN`.
- The VM's NAT adapter (`ens33`), default route and VM-to-host link are never changed (owner rule).

## 9. Traceability

Shared identifiers: `event_uid`, `session_id`, `classification_id`, `decision_id`, `transition_id`, `action_result_id`, `containment_event_id`, `report_id`, and `request_id` (Phase 15 v2). Each decision record also carries the Q-table SHA-256 and the agent, state, reward and action-catalogue versions, so any live decision can be reproduced from its checkpoint. Logs are structured and never contain secrets or unnecessary raw session content.

## 10. Implementation status and history (2026-11-21; updated 2026-11-22)

**Phase 15 v2 (2026-11-22, branch `phase15-v2-live-loop`, D-275 to D-288) [IMPL]:** the live loop above runs in code.
The orchestrator decides with the adaptive agent at the opening batch and at every command batch. It submits through
a bounded worker queue with action-request schema 2.0, and records `adaptive_decisions`, `adaptive_transitions` and
`agent_checkpoints` (schema 3). The read API serves the agent routes. The RB-2 stage and the D-174 gate are gone.
Not lab-verified yet (OT-11, verdict BLOCKED). The paragraph below describes the code before Phase 15 v2.

**What the code did before Phase 15 v2.** As of `35ed780`:
- The live pipeline (`ai_core/orchestrator`, D-173) still classifies at 15 commands, encodes the v1 144-state observation and decides with the **frozen RB-2 table** (D-178), limited to actions {0, 1, 2, 8}. Only after a usable classification (D-174), in `shadow` or `act` mode.
- Cowrie extension v2 supports three near-identical profiles: stock, stock with egress commands denied, and six static templates.
- None of the application containers has ever been deployed; only Cowrie (extension v1) runs on the VM.

All of this is superseded (D-215 to D-224) and is replaced by Phases 11, 12, 13 and 15 v2.

**History (kept, not current design):**
- *Phase 11 v1* (`ai_core/observations/`, `ai_core/rl/`; D-095–D-110; `docs/RL_OBSERVATION_QLEARNING.md`): the 144-state encoder, the nine-action v1 registry, the offline Q-learning agent and the scripted simulator. Frozen and pinned.
- *Phase 12 v1* (`ai_core/rl/intent_reward.py`; D-111–D-128; `docs/REWARD_FUNCTION.md`): `cdp-reward-v1`, offline only. Its alignment table made the best policy a lookup.
- *Phase 13* (`controller/`, `cowrie/extension/` v1/v2; D-129–D-135, D-171): the controller core and the per-session extension mechanism, lab-verified 77/77 (2026-11-17). This mechanism is the foundation of Phase 13 v2.
- *Phase 13A* (`ai_core/rl_training/`; D-136–D-209; `docs/RL_TRAINING.md`, `docs/RL_RESPONSE_MODEL.md`): offline training, verdict **NOT READY**. RL tied RB-2 exactly, and the bundle is assessment-only.
- *Phase 13B* (D-210, D-214): reward-only revision, closed **NOT READY** at its headroom gate.
- *Audit remediation* (D-168–D-192): the live slice, the read API, the controller service, the Safety Guard, the firewall executor, the egress drop, reports, dashboard and CI. These are retained, except the RB-2 policy stage.
