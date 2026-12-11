# Phase 16 Specification — Dashboard (Flask since 2026-12-02; Streamlit before)

**Project:** Autonomous Cyber Deception Platform Using Reinforcement Learning for Adaptive Honeynet Orchestration
**Phase:** 16
**Branch:** a new branch from the approved project head
**Status:** Specification only, written 2026-11-20. Part of the dashboard already exists (audit remediation `c509b03`,
D-181). Completing it requires explicit authorization. The owner is also weighing whether to freeze or remove
Phases 16–20 (see `audit/CDP_FULL_PROJECT_AUDIT_PHASES_0-20.md` §11–12). This specification does not prejudge that
decision.

> **Revision 2026-11-21 (reconstruction, D-211–D-232). Specification only: implementing Phase 16, changing `dashboard/` or executing its tasks is NOT authorized until the owner says so (D-212).** The proposal to remove Phases 16–20 is not adopted (D-232). The dashboard now has to show the learning agent at work: its observations, permitted actions, decisions, reward components, learning curve and the deception effects it caused. Reward components are now computed live (Phase 12 v2 / 15 v2), which resolves §4.3. Everything below is updated accordingly.

> **Revision 2026-12-11 (D-400 to D-402), owner.** The ten pages of §4.1 become four screens and a guide: **Overview**, **Sessions**, **Session**, **Agent** and **How to read this**, with the same content reorganized around the analyst's questions (D-402 maps each old page to its screen; the old addresses redirect). Codes are shown in plain words, identical decisions in a row as one line, and identifiers, hashes and full tables in a folded "Technical details" block. AC16-1 reads: the four screens and the guide exist and each has a passing test. The content rules of §4.2, the reward rules of §4.3, refresh, downloads and access (§4.4) and mock mode (§4.5) are unchanged.

> **Revision 2026-12-02 (D-350 to D-360).** The owner authorized Phase 16 (D-350) and replaced Streamlit with Flask (D-356). Read this specification with these substitutions: "Streamlit 1.66.1" is Flask 3.1.3 served by waitress 3.0.2; `st.fragment(run_every=…)` is `static/live.js` fetching each page's `/<page>/live` fragment every 2 to 5 s (default 3 s); the "AppTest for every page" is the Flask test client, which runs in the dedicated test venv and in CI's `dashboard` job, and skips with a reason in both project venvs; the dedicated Streamlit environment of §5 is `~/.cache/cdp-dashboard-venv` with Flask, waitress and pytest (D-352, D-356); downloads are `GET /reports/<id>/download/<pdf|stix>`, streamed through the server so the token never reaches the browser (D-359, D-360). Light, Dark and System themes: D-357. Everything else in §1 to §9 stands, including the read-only rule, the management-NIC bind, port 8501 and the acceptance criteria.

---

## 1. Objective

Provide the analyst's live, read-only view of the RL-driven adaptive honeypot: what each attacker did, what the agent observed and chose, what the controller applied, how Cowrie's behaviour changed (`cdp.deception.*`), what reward followed, and how the agent's learning evolves. The dashboard reads everything from the AI Core API, never executes actions, mode switches or containment, and is reachable only from the management network.

## 2. Current state (verified 2026-11-20)

| Element | State |
|---|---|
| `dashboard/app.py` (96 lines) | Health overview (an auto-refreshing fragment) and three tabs: Sessions (with session detail: classification, decisions and controller results, containment, commands, STIX/PDF downloads), Reports, Containment |
| `dashboard/api_client.py` (78 lines) | Read-only GET client; tested (`test_remediation_dashboard.py`, 5 tests passing) |
| `dashboard/Dockerfile`, `requirements.txt` | Streamlit 1.66.1 (top-level pin only, R-15); **never built** |
| Compose service | `dashboard`, bound to `${DASHBOARD_BIND_IP:?}:8501`, `management_plane`; declared since Phase 4 (`afef144`) |
| Rendering test | `test_streamlit_app_renders_against_the_api` skips in both project venvs (no Streamlit). The remediation report §3 says it passed once in a scratch venv with Streamlit 1.66.1 on 2026-11-19; not reproduced since |
| Live use | **None** |

Gaps against playbook Phase 16:
- **Step 1, pages:** the ML Intent Results, RL Decisions and Experiment Metrics pages are missing.
- **Step 3, reward components:** not shown yet; they become available live with Phase 12 v2 / 15 v2 (`adaptive_transitions`). See section 4.3.
- **Agent views:** the current app shows the RB-2 decisions of the superseded pipeline; the agent status, learning and deception-effect views are missing.
- **Step 3, state features:** not shown per decision.
- **Step 8, mocked data:** the client is tested with a fake API, but there is no mock mode in the app.

## 3. Mandatory preconditions

1. **The owner explicitly authorizes Phase 16 implementation** (D-212).
2. Phase 15 v2's read API, including the agent endpoints, is verified live (AC15-3 or later). Until then, the dashboard can be checked only against the fake API.
3. Phase 13 v2's deception telemetry exists, for the deception-effect views.

## 4. Scope

### 4.1 Pages (playbook step 1)
Platform Health, Live Sessions, Session Detail, ML Intent Results, RL Decisions, **RL Agent** (mode, policy, versions, Q-table SHA-256, ε, episode and update counters, live learning curve), **Deception Effects** (per profile: applications, `cdp.deception.*` events, engagement rates, inconsistencies), Containment, Reports, Experiment Metrics. Experiment Metrics shows Phase 13C/19 data when it exists; until then it says so explicitly. Every chart labels its evidence [SIM] or [LAB].

### 4.2 Content rules
- **Sessions:** active and closed sessions with source IP, command count, duration, last event and labels. Each
  result says whether it came from DistilBERT or from the rule fallback, including the fallback limits shown today.
- **RL decisions:** state features (`cdp-adaptive-state-v1`), permitted set, selected and executed action (ID and name), mode, ε, reward components of the closed transition, action-to-effect latency, controller status and final result. `applied` is never shown before the read-back confirms it (D-031; an existing test).
- **Containment:** trigger, block status, disconnect status and errors, each shown independently. A failed block is
  shown as a failure (T11).
- **Labels:** `Harmless` is explained as a label that can co-occur with attack labels, not as "benign".

### 4.3 Reward components (playbook step 3)
Shown per transition from `/api/v1/agent/transitions` and in session detail: novelty, engagement, IoC, dwell, switch cost, action failure, inconsistency, and the total (`cdp-adaptive-reward-v1`, D-223). Sessions in `shadow` mode show "no reward: shadow".

### 4.4 Refresh, downloads and access
- Live sections refresh every 2–5 s through `st.fragment(run_every=…)`.
- Downloads go through the API only.
- The dashboard binds to the management IP only, and it is unreachable from Kali (T15).

### 4.5 Mock mode (playbook step 8)
A mock mode reads fixtures from the existing fake API, for development and CI.

## 5. Testing and validation

**Claude:**
- unit tests of the client and of the row formatting;
- Streamlit `AppTest` for every page against the fake API, run in a dedicated environment. Installing Streamlit in a
  project venv or in CI is a dependency change and needs owner approval: it downloads packages and changes the D-150
  pip-freeze hashes;
- D-150 regression.

**Owner:**
- build and start the dashboard;
- open it from the management side (analyst VM, or `http://10.77.20.10:8501` on the VM console);
- check that sessions and predictions match the database for a live session;
- download a STIX and a PDF report;
- confirm from Kali that 8501 is unreachable;
- take screenshots for Phase 20.

## 6. Out of scope

Write operations of any kind, triggering actions or containment from the UI, model inference inside the UI loop, and
public exposure.

## 7. Responsibilities

| Work | Claude | Owner |
|---|---|---|
| Missing pages, mock mode, AppTests, docs | Implements after approval | Approves |
| Decision on reward display (4.3) and on installing Streamlit for tests | Prepares the options | Decides |
| Build, start, live checks, screenshots, T15 from Kali | Gives commands; analyses outputs | Runs them |

## 8. Acceptance criteria (READY requires all)

1. **AC16-1:** All ten pages exist; a fake-API AppTest passes for each in an approved environment.
2. **AC16-2:** Live sessions and classifier results match the database for at least one live Kali session (owner
   check).
3. **AC16-3:** Action and execution statuses stay distinct; a failed block is shown as failure.
4. **AC16-4:** STIX and PDF downloads work through the API.
5. **AC16-5:** Status refreshes automatically.
6. **AC16-6:** Port 8501 is unreachable from Kali; the dashboard is bound to the management IP.
7. **AC16-7:** D-150 regression `ok`; a report ending in READY.

## 9. Implementation process

1. **Stage 0:** the owner authorizes Phase 16 implementation and decides on the Streamlit test environment.
2. **Stage 1:** Claude implements and tests against the fake API.
3. **Stage 2:** the owner builds, starts and runs the live checks.
4. **Stage 3:** Claude writes the evidence and the report.
