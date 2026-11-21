# Phase 15 Specification (v2) — Live adaptive loop and inter-container APIs

**Project:** Autonomous Cyber Deception Platform — RL-driven adaptive honeypot (D-211)
**Phase:** 15 v2
**Branch:** from `rl-adaptive-reconstruction` after Phases 11 v2, 12 v2 and 13 v2.
**Status:** re-specified 2026-11-21 (D-213, D-215, D-222). This file's earlier revision (written 2026-11-20, never committed) specified how to complete and verify the RB-2 live pipeline. That pipeline is superseded. The earlier text is kept in this file's git-diff context and summarized in §12. `docs/phases/PHASE15_REPORT.md` (2026-11-20, NOT READY) remains the historical assessment of the RB-2 pipeline at `e1032c7`. Authorized under D-212.

---

## 1. Objective

Make the learning agent the live decision-maker:
- At every decision point (D-222), AI Core builds the adaptive observation, closes the pending transition with the outcome reward, updates the Q-table (in `act-learn`), selects an action from the controller's permitted set, and submits it.
- The controller validates the action and applies it to the session through extension v3.

The RB-2 policy stage and the D-174 decision gate are removed from the live path. The inter-container contracts are kept: private, versioned, validated REST/JSON, with tokens. The playbook's remaining API requirements (request IDs, bounded retries, non-blocking ingestion, eviction, OpenAPI parity) are completed.

## 2. Starting point (verified 2026-11-21)

| Element | State |
|---|---|
| `ai_core/orchestrator/` | Checkpoint (15 commands) → router → v1 builder → frozen RB-2 `LivePolicy` limited to {0, 1, 2, 8} → `ControllerClient`. Modes `off`/`shadow`/`act`. Decisions only on classification triggers (D-174). Submission blocks the ingestion thread (R-10) |
| `ai_core/service.py` | Follower + pipeline + read API + `ReportService` (Phase 17 code: **must not be modified**, D-212) |
| Read API, controller service, tokens, networks | Implemented and tested in-process; never deployed |
| Open defects | R-10 (blocking submission), R-08 (no eviction), request IDs only in the guard API |

## 3. Preconditions

1. Phase 11 v2 (agent, state, tracker, store) and Phase 12 v2 (reward) are READY.
2. Phase 13 v2's controller v2 is implemented. The live checks in §6 also need the rebuilt Cowrie image (OT-08).
3. The D-227 control and the D-150 test form are in place.
4. Back up `data/app/db/platform.sqlite3` before the first start of the new ai-core. The schema migration adds tables and columns only.

## 4. Scope

### 4.1 Orchestrator v2
- **Decision points:** replace the classification-triggered decision with the decision-point detector of `ai_core.adaptive` (opening plus per-batch). Keep classification at the D-072/D-174 cadence, for labels only.
- **One decision:**
  1. build the state;
  2. close the pending transition with `cdp-adaptive-reward-v1`;
  3. update the Q-table (`act-learn` only);
  4. obtain P(s) from the controller's published policy and the session's switch state;
  5. select an action;
  6. record `adaptive_decisions`;
  7. submit (`act-*`) on a **bounded worker queue** (R-10). The executed action and the controller result close the next transition.
- **Modes** `off` | `shadow` | `act-frozen` | `act-learn` (`ORCHESTRATOR_MODE`). `act` is accepted as an alias of `act-frozen`, with a deprecation warning. `ADAPTIVE_POLICY=agent|static-a|random|rule-v2` selects the policy (`agent` is the default; the others need `act-frozen` and exist for evaluation).
- **Configuration:** `ADAPTIVE_QTABLE` (path), `ADAPTIVE_CONFIG` (reward, ε, α, γ and checkpoint settings; SHA-256 recorded), `FOLLOW_POLL_INTERVAL_S` (target 0.25 s, OI-R9).
- **Checkpoints:** on schedule and at shutdown. Containment and close are terminal transitions.
- **Removed:** the RB-2 policy stage, `BOUND_ACTIONS` and the "no decision before the first usable classification" rule. `deploy/policy/rb2_policy_table.json` stays as a historical baseline file (D-229).

### 4.2 Read API additions
- `/api/v1/sessions/{id}/decisions` is extended with state features, P(s), the selected and executed action, reward components and latency.
- New: `/api/v1/agent/status`, `/api/v1/agent/transitions`, `/api/v1/agent/learning`.
- All of them are read-only. `accepted` is never shown as `applied`.

### 4.3 Controller API
Unchanged contract (202, then the final result), plus:
- the v2 health document (policy version, bound actions, switch-limit parameters);
- the new rejection codes (Phase 13 v2).

### 4.4 Cross-cutting (playbook step 8)
- **Request IDs:** accept `X-Request-ID` or generate one; echo it; log it; propagate it in all three APIs.
- **Retries:** bounded, and only for reads or for idempotent `POST`s with the same key.
- **Eviction (R-08):** on session close or by a periodic sweep.
- **OpenAPI parity:** a test asserts that every implemented route is in `phase0_contracts/contracts/openapi.yaml`. D-227 removed `phase0_contracts` from the byte-identity control.

### 4.5 Persistence
Additive schema migration: `adaptive_decisions`, `adaptive_transitions`, `agent_checkpoints`. The Q-table file lives under `STATE_DIR/adaptive/`, which compose already mounts writable.

## 5. Out of scope

- Phase 16 dashboard code and Phase 17 report code (D-212): `ReportService` stays wired exactly as it is.
- Extension behaviour (Phase 13 v2).
- Persona campaigns (Phase 13C).

## 6. Tests

**Claude (D-150 form, both venvs):**
- the existing orchestrator, live-slice, controller, API and re-audit tests, adapted where they asserted the RB-2 behaviour. Each adapted test is listed with its reason in the report;
- new tests:
  - decision points (opening and per batch; none for contained or closed sessions);
  - the transition lifecycle across batches and at close or containment;
  - mode semantics (shadow never submits or learns; act-frozen never learns; act-learn learns);
  - masking with the controller's policy;
  - the worker queue (ingestion never waits; queue full → `failed / queue_full`);
  - replay determinism;
  - request IDs; eviction; OpenAPI parity;
  - an end-to-end in-process test with a fake extension that changes outputs per profile.

**Owner-run lab tests** (guides in `OWNER_TASKS.md` OT-11; Claude analyses the outputs):

| ID | Test | Expected |
|---|---|---|
| L15-1 | Services healthy | All `running`; health endpoints answer with a token and 401/503 without one |
| L15-2 | Shadow mode with lab sessions | Decisions at the opening and per batch; nothing submitted; no Q update |
| L15-3 | act-frozen with a pinned table | Decisions submitted; `applied` only after read-back; the intended session's output changes, matching `cdp.deception.*` events |
| L15-4 | act-learn | Transitions recorded with reward components; the Q-table changes; a checkpoint is written; a restart resumes from it |
| L15-5 | Traceability | event → session → decision → transition → action result resolves with no gap |
| L15-6 | Controller down | Ingestion continues; decisions `failed / controller_unreachable`; recovery after restart |
| L15-7 | T15 boundary from Kali | Only 2222 answers on 10.77.10.10 |
| L15-8 | Latency | Action-to-effect latency distribution recorded for scripted bursts and for paced sessions |

## 7. Acceptance criteria (READY requires all)

1. **AC15-1** Typed internal calls; the import guards (including D-228) pass.
2. **AC15-2** The agent is the only live decision-maker; RB-2 and the D-174 gate are absent from the live path (test).
3. **AC15-3** Mode semantics are tested and verified live (L15-2 to L15-4).
4. **AC15-4** The read endpoints exist, have OpenAPI parity and are read-only.
5. **AC15-5** The controller API answers 202 then the final result, is unpublished, validates and is idempotent.
6. **AC15-6** Every API fails closed without its token.
7. **AC15-7** Request IDs, bounded retries and correlation fields exist; ingestion is independent of controller latency (R-10); eviction works (R-08).
8. **AC15-8** One live session is traced end-to-end (L15-5); controller-down and restart behaviour is verified (L15-6, L15-4).
9. **AC15-9** The T15 boundary holds (L15-7); latency is measured (L15-8).
10. **AC15-10** D-150 suites green; D-227 control; evidence `docs/phases/evidence/phase15v2_lab.json`; `PHASE15_V2_REPORT.md` ending in READY, NOT READY or BLOCKED.

## 8. Owner involvement

- OT-03 `.env` keys;
- OT-07 database backup;
- OT-11 build, start and mode switches with the lab checks;
- OT-01 commits and push.

## 9. Stages

1. Orchestrator v2, schema, API, queue and request IDs, with tests (Claude).
2. Regression and report draft (Claude).
3. Owner OT-11 in shadow → act-frozen → act-learn.
4. Evidence and verdict (Claude).

## 10. Risks

- Learning live on a shared table across concurrent sessions: updates are serialized in the single AI Core writer.
- A bad table could degrade deception. Mitigations: checkpoints, rollback, act-frozen and shadow modes.

## 11. Conflicts recorded

1. The playbook names FastAPI and Pydantic; the implementation uses standard-library servers (D-061, D-179). The decision governs.
2. `docs/RUNBOOK.md` §6 lists a plain `pytest` run as the full suite; that conflicts with the owner's TEST-data rule (D-150). Use the D-150 form.

## 12. Superseded content of the earlier revision (2026-11-20)

The earlier revision scoped Phase 15 as completing the RB-2 live pipeline: frozen RB-2 policy, actions {0, 1, 2, 8}, no decision before the first usable classification, and Profiles B–F and Q-table wiring out of scope. D-215 and D-222 supersede those scope items. Its cross-cutting items (request IDs, R-10, R-08, OpenAPI parity, tokens, L15 lab checks) carry over above.
