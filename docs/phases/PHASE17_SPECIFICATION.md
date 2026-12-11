# Phase 17 Specification — STIX 2.1 and PDF Reports

**Project:** Autonomous Cyber Deception Platform Using Reinforcement Learning for Adaptive Honeynet Orchestration
**Phase:** 17
**Branch:** a new branch from the approved project head
**Status:** IMPLEMENTED 2026-12-04 [IMPL] on branch `phase17-reports` (authorized by the owner, D-365); live checks passed [LAB] on 2026-12-04 (OT-29, D-376) and OT-29b is clean (D-377), verdict READY: see `PHASE17_REPORT.md`. Original status: specification only, written 2026-11-20. Report generation already exists (audit remediation `c509b03`,
D-180). Completing it requires explicit authorization. `ai_core/reports/` is inside the D-150 controlled paths, so
any change there needs a dated re-base decision after the commit.

> **Revision 2026-12-11 (D-403), owner.** The PDF is `cdp-report-v3`, story first: page 1 carries a plain summary and the contents; the evidence follows in reading order (what the attacker did, what the platform did, what the classifier said, containment, limitations); provenance, label definitions and every per-decision record are in a technical appendix, with identical consecutive rows merged. The content of §4.2 is all still present, each item with one evidence label, and every printed number remains traceable to the database. STIX is unchanged.

> **Revision 2026-12-04 (D-365 to D-372).** The owner authorized Phase 17 on 2026-12-04; the text below is the contract it was built to. Deviations and open items are listed in `PHASE17_REPORT.md`. `ai_core/reports/` is not in the D-227 controlled set, so no re-base decision was needed (the older sentence in the status above predates D-227).

> **Revision 2026-11-21 (reconstruction, D-211–D-232). Specification only: implementing Phase 17, changing `ai_core/reports/` or executing its tasks is NOT authorized until the owner says so (D-212).** Reports must now also document the adaptive deception applied to the session: the profile timeline, the agent's decisions with their mode and versions, and the `cdp.deception.*` events the deceptions produced. They must keep observed facts, deception artefacts and agent inference apart. Decoy and lure contents are project-made fakes and must never be reported as attacker data or as indicators.

---

## 1. Objective

For each completed session, produce a valid machine-readable STIX 2.1 bundle and a readable PDF incident report.
Both are produced automatically, idempotently, from the same content, and independently of the dashboard. Each
separates observed facts from ML inference.

## 2. Current state (verified 2026-11-20)

| Element | State |
|---|---|
| `ai_core/reports/service.py` (165 lines) | `ReportService.sweep()` reports closed sessions. `report_id` is the UUIDv5 of the session, so each report is generated once; files are written atomically; SHA-256 values go into the `reports` table |
| `ai_core/reports/stix.py` (107 lines) | Standard-library STIX 2.1 (identity, indicator, observed-data, note). Project labels go in `x_cdp_*` properties, never ATT&CK objects. Validation is home-grown (R-14) |
| `ai_core/reports/pdf.py` (85 lines) | Minimal deterministic ASCII PDF (Helvetica text pages) |
| Content | Summary, timestamps, source IP, closure reason, command timeline (capped), labels and scores, RL decisions, containment. **No limitations section** |
| `reports` table | `report_id, session_id, content_sha256, stix_path, pdf_path, stix_sha256, pdf_sha256, created_at`. **No `pending`/`ready`/`failed` status** |
| Tests | Live slice (in-process: report generated, bundle validated); lab reference (14 reports for 14 closed sessions, real model) |
| Offline service run | 17 reports for 17 sessions (remediation report §3, 2026-11-19) |
| Live use | **None** |

Open defects:
- **R-09:** a report can freeze an incomplete containment outcome.
- **R-14:** STIX validation is home-grown.
- A source-IP indicator is created for every session (`indicator_types: anomalous-activity`). This needs a policy
  check against playbook step 4, which forbids claiming that every source IP is malicious.

## 3. Mandatory preconditions

1. **The owner explicitly authorizes Phase 17 implementation** (D-212).
2. Phase 14 containment records are final before a report is written (R-09 fix; shared with Phase 14).
3. Phase 13 v2 telemetry and Phase 15 v2 decision/transition records exist.
3. The owner approves any new dependency, for example the official STIX validator for tests. That means a download
   and a change to the D-150 pip-freeze hashes.

## 4. Scope

1. **Trigger:** report only at a terminal status (closed, contained, inferred timeout); never depend on the dashboard.
   Wait until the containment record is final, or a bounded grace period has passed, then record the outcome (R-09).
2. **Content:** normalized events, model or fallback outputs, the adaptive deception record, action outcomes and containment results. The deception record covers:
   - the profile timeline with decision IDs, mode, agent, state and reward versions, and the Q-table SHA-256;
   - the reward components per transition;
   - the `cdp.deception.*` events.

   Mark each item as observed (Cowrie events), a deception artefact (content the platform showed the attacker), inferred (classifier, agent) or analyst interpretation. URLs typed into simulated downloads are observed attacker input; nothing was downloaded (D-218). Never invent indicators or hashes. Add a limitations section that states the simulation and lab-only scope (D-226).
3. **STIX:**
   - Valid STIX 2.1, with references that resolve.
   - Attack patterns only when the evidence supports them; tactic labels alone prove nothing.
   - Review the per-IP indicator against playbook step 4 and either keep it with explicit wording or replace it with
     observed-data only, by owner decision.
4. **Status lifecycle (playbook step 6):** add `status` (`pending`, `ready`, `failed`) and `error`. This is a schema v3
   migration with `ALTER TABLE ... ADD COLUMN` only. Retries regenerate or reuse the same files consistently.
5. **Validation (playbook step 7):**
   - Check the bundle with the official validator in tests (offline, after approval) in addition to the current check.
   - Check that the PDF opens in a standard parser.
   - Check that both files refer to the same session, times and containment outcome (T14).

## 5. Testing and validation

**Claude:**
- unit tests for status transitions, R-09 ordering, the limitations section and indicator policy;
- validator tests;
- T14 consistency tests;
- D-150 regression and re-base decision.

**Owner:**
- close one normal and one contained live session;
- confirm both reports appear without the dashboard open;
- open the PDFs;
- download both reports through the dashboard (with Phase 16), or through the API.

## 6. Out of scope

TAXII publication, external sharing, and ATT&CK technique claims without evidence.

## 7. Responsibilities

| Work | Claude | Owner |
|---|---|---|
| R-09 (with Phase 14), status lifecycle, limitations, indicator policy, validator tests | Implements after approval | Approves; decides the indicator policy and the validator dependency |
| Live closed and contained sessions, opening the PDFs, downloads | Gives the checklist; analyses outputs | Runs them |

## 8. Acceptance criteria (READY requires all)

1. **AC17-1:** A closed live session automatically produces a STIX bundle and a PDF, with the dashboard closed.
2. **AC17-2:** The STIX bundle passes the official STIX 2.1 validator and the project check.
3. **AC17-3:** The PDF opens in a standard parser and contains every playbook step 5 section, including limitations.
4. **AC17-4:** Both files match the database and each other: session, times, containment (T14).
5. **AC17-5:** Status `pending`/`ready`/`failed` is recorded; retries are idempotent.
6. **AC17-6:** A contained session's report shows the final block and disconnect statuses (R-09).
7. **AC17-7:** Downloads work through the API (and the dashboard, if Phase 16 is kept).
8. **AC17-8:** D-150 regression `ok`; re-base decision recorded; a report ending in READY.

## 9. Implementation process

1. **Stage 0:** the owner authorizes Phase 17 implementation and decides the indicator policy and the validator dependency.
2. **Stage 1:** Claude implements and tests.
3. **Stage 2:** owner live checks.
4. **Stage 3:** Claude writes the evidence and the report.
