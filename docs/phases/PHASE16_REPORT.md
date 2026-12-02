# Phase 16 Report — Flask dashboard

**Project:** Autonomous Cyber Deception Platform, RL-driven adaptive honeypot (D-211)
**Written:** 2026-12-02. **Branch:** `phase16-dashboard`, created from `rl-adaptive-reconstruction` at `cdc6746`. Nothing is committed or pushed.
**Authorization:** D-350 (the owner's start prompt). Framework: Flask, by the owner's directive of the same day (D-356).
**Decisions:** D-350 to D-360 (the owner's range D-350 to D-364, D-351). **Owner guides:** OT-21 to OT-25.

## 1. Verdict

**BLOCKED.** The dashboard is built and every check that can run without the owner passes. The acceptance criteria that need the live lab (AC16-2, and the deployed side of AC16-4, AC16-5 and AC16-6) have not been run, and the Docker image has not been built, because building it needs sudo (see section 6). The verdict stays BLOCKED until the owner runs OT-21 to OT-24 and the evidence file `docs/phases/evidence/phase16_lab.json` is written from their results.

## 2. What was done

| Step | Result |
|---|---|
| Base | Branch `phase16-dashboard` from `cdc6746`, which holds Phases 11 v2, 12 v2, 13 v2, 13C, 14 and 15 v2. `mc-agent-v2` (Phase 11 v3, unmerged) is not in the base. Nothing merged. |
| First direction (Streamlit) | Started, then stopped on the owner's directive. The Streamlit install never completed (`pip freeze` of the new venv was empty; the download cache was deleted). All Streamlit code written in this session (`ui.py`, ten `views/`, `.streamlit/config.toml`) was deleted. No Streamlit file or word remains in `dashboard/` (a test enforces it). |
| Flask migration | Complete, section 3. |
| Phase 16 requirements | Ten pages, content rules of spec 4.2 and 4.3, 2 to 5 s refresh, mock mode, downloads through the API, read-only. Section 4. |

## 3. Architecture

```
browser ──GET──► Flask app (dashboard/app.py, waitress) ──GET + bearer token──► AI Core read API
   ▲                 │ Jinja2 templates (autoescape)          (token and URL stay in this process)
   │                 │ pages.py handlers ► format.py / charts.py (stdlib only)
   └─ static/theme.js (Light, Dark, System), static/live.js (fragment refresh), /tokens.css (from tokens.py)
```

| File | Role |
|---|---|
| `dashboard/app.py` | `create_app(client=None)`; routes `/<page>`, `/<page>/live`, `/reports/<id>/download/<pdf\|stix>`, `/healthz`, `/tokens.css`; security headers; 404 page. |
| `dashboard/pages.py` | The ten page specs and handlers (context for each template). Standard library only. |
| `dashboard/format.py`, `charts.py` | Row and text rules (D-031, reward, containment, labels) and inline-SVG charts. Standard library only; unchanged by the framework switch. |
| `dashboard/api_client.py` | Read-only GET client with the agent endpoints and mock mode; `ApiError` now carries the HTTP status. |
| `dashboard/tokens.py` | The only file that writes a colour (light and dark sets), plus contrast and the theme stylesheet. |
| `dashboard/templates/` | `base.html`, `_macros.html` (table, facts, notice, picker, icons), one template per page, `error.html`. |
| `dashboard/static/` | `dashboard.css` (only `var(--...)` colours), `theme.js`, `live.js`, `fonts/` with `LICENSES.txt`. |
| `dashboard/mock/fixtures.json` | [SIM] fixtures recorded from the real read API over a seeded database (`python -m tests.phase16_helpers`); a test fails when they are stale. |
| `dashboard/tools/compare_session.py` | The AC16-2 helper used by OT-22. |
| `dashboard/Dockerfile`, `requirements.txt` | `flask==3.1.3`, `waitress==3.0.2`; `waitress-serve --listen=0.0.0.0:8501 --call dashboard.app:create_app`; `HEALTHCHECK` on `/healthz`; non-root `1000:1000`. |
| `compose.yaml` | Comment and `HOME: /tmp` (Streamlit's) removed from the `dashboard` service; ports, bind, `read_only`, `cap_drop`, network unchanged. |
| `.github/workflows/ci.yml` | New job `dashboard` installs `dashboard/requirements.txt` and pytest and runs the three dashboard test files. |
| `tests/phase16_helpers.py` | The fake AI Core API: real schema, real follower, real read API, seeded and deterministic. |

Delivery rules (D-359): only `GET` routes; the browser never sees the token or the AI Core address; every attacker-influenced string is escaped by Jinja; a Content-Security-Policy allows only same-origin script, style, font and image (so there is no inline script or style anywhere); `Cache-Control: no-store`; downloads are validated (UUID report id, `pdf` or `stix`) and streamed through the server.

### Theme system (D-357)

Light, Dark and System are CSS custom properties generated from `tokens.py` and served at `/tokens.css`. `<html data-theme>` is `system`, `light` or `dark`; System follows `prefers-color-scheme` in CSS alone. `theme.js` loads in the head before the stylesheet (no flash of the wrong theme), stores the choice in `localStorage` (`cdp-theme`), and drives the three buttons under Appearance on every page. Streamlit's theming is not used.

## 4. Functionality against the specification

| Page | Reads | Shows |
|---|---|---|
| Platform Health | `/status` | Key number: active sessions. Classifier, pipeline, controller, agent policy, epsilon, counters; the rule-fallback limits; the Harmless note. |
| Live Sessions | `/sessions`, `/predictions` | Status filter; source, status, times, duration, commands, newest labels, which classifier produced them. |
| Session Detail | `/sessions/{id}` | Facts, containment (block and disconnect apart), classification history, decisions, closed-transition reward components, commands. |
| ML Intent Results | `/status`, `/predictions` | Counts per classifier, label frequencies, recent results, Harmless and fallback notes. |
| RL Decisions | `/sessions/{id}/decisions`, `/agent/transitions` | State features, permitted set, selected and executed action (ID and name), mode, epsilon, explored or greedy, controller status and result code, reward, action-to-effect latency; closed transitions of all sessions with the seven components and the total. |
| RL Agent | `/agent/status`, `/agent/learning` | Mode, policy, versions, Q-table SHA-256 (loaded and payload), epsilon, updates, states, queue, counters, last checkpoint, learning curve, executed actions. |
| Deception Effects | `/agent/transitions`, `/sessions/{id}/events` | Per executed action: applications, windows with engagement or inconsistency, failures, mean reward; `cdp.deception.*` events of the selected session and of the 20 newest sessions (cached 30 s). |
| Containment | `/containments` | Trigger, origin, mode, block result and disconnect result as separate columns, verified, detail. |
| Reports | `/reports` | List, hashes, two download buttons. |
| Experiment Metrics | `/agent/learning` | States plainly that no Phase 13C or 19 result is available through the API; live counters, not results. |

D-031 holds: `accepted` reads "Accepted, not yet confirmed applied"; only a final read-back result reads "Applied (read-back confirmed)"; a submitted decision with no result shows its executed action as "pending". Shadow decisions read "no reward: shadow" (frozen ones likewise). A failed block is "Block failed" with a failure icon and bold type even when the disconnect is verified.

### API gaps (D-354), reported and not fixed (`ai_core/` is out of bounds)

1. No cross-session aggregate of `cdp.deception.*` events: Deception Effects counts them for one selected session and for a sample of the 20 newest sessions (up to 21 event requests per 30 s).
2. No endpoint for Phase 13C or Phase 19 results: Experiment Metrics says so.
3. No cross-session list of decisions (only per session) and no labels in the sessions list: the dashboard joins `/predictions` and shows closed transitions across sessions.

## 5. Design conformance

- One neutral ground tinted toward burgundy, one surface step lighter, hairline borders at 8 % of the text colour (`color-mix`), no shadow, glow, blur or gradient. The repository has no earlier burgundy scheme, so the palette is defined in `tokens.py`.
- One accent per mode (light `#7C1D33`, dark `#D4637B`), used on the primary button (Download PDF report), the selection state (current menu item, pressed theme button) and one key number per view (a test counts exactly one `keynum-value` per page). The learning curve's single highlighted series is accent too; every other series is neutral and dashed.
- Text is one solid colour per mode; hierarchy is weight and size. Salt Black Combat sets page titles and the brand; Cinzel sets everything else; identifiers, hashes, addresses and commands use a monospace face (D-353). No emoji; one line-icon set at 16 px and stroke 1.5.
- States do not rely on colour: each has a word and an icon shape (check, cross, clock).
- Contrast (WCAG 2.x, tested for both modes): text against ground 16.1 (light) and 16.1 (dark); accent against ground 8.9 and 5.4; button label against accent 10.1 and 5.4; chart series 3.2 to 12.4 against the surface.
- Known limit: the owner's hairline-border rule (6 to 10 %) is used for depth only. Controls (buttons, selects, theme buttons) have a solid text-colour 1 px outline, because an 8 % border cannot meet 3:1 for a control boundary (WCAG 1.4.11).
- **Salt Black Combat is licensed for personal use only** (its author's ReadMe). `dashboard/static/fonts/LICENSES.txt` says so. No licensing decision was made: the font is used as the owner specified, nothing is committed or pushed, and whether the file may enter a commit, an image or a published repository is the owner's decision (D-358). Cinzel is SIL OFL 1.1.

## 6. Tests actually run

Environment: Python 3.14.4; the dedicated venv `~/.cache/cdp-dashboard-venv` holds flask 3.1.3, waitress 3.0.2, pytest 9.2.0 (installed from PyPI under the owner's directive, D-356); `.venv` and `.venv-ml` are untouched and have no Flask.

| Run | Result |
|---|---|
| Phase 16 files in the dedicated venv (`test_phase16_dashboard.py`, `test_phase16_flask.py`, `test_remediation_dashboard.py`) | **71 passed, 0 skipped.** |
| The same files in `.venv` | 28 passed, 2 skipped (the two Flask tests, reason printed). A skip is not a pass. |
| D-227/D-150 regression, `scripts/regression_v2.py`, `.venv` | **2444 passed, 58 skipped, 2 deselected** (three minutes); the skips are numpy, torch, jsonschema, PyYAML and Phase 13 lab data absent, plus the two Flask tests. |
| D-227/D-150 regression, `.venv-ml` | **2562 passed, 4 skipped, 2 deselected** (4 min 24 s): the skips are the two Flask tests (no Flask in this venv, reason printed) and two tests that need Phase 13 lab data. |
| D-227 byte-identity control and the regression summary | **`ok: true`**: the controlled inputs are identical to base `3d2ec71`, no unexpected untracked input, model SHA-256 ok; both suites with no failure, error or blocked open. The control reads the checkpoint, so a git-ignored symlink `models/models` to the main checkout's folder was made for the run and removed afterwards (`models/data` was never linked). Output: the git-ignored scratch folder, not the repository. |
| Flask test client over the real read API with a token, every page and fragment | 10 pages and 10 fragments: status 200, `[LAB]`, one key number, interval 2 to 5 s. Mock mode: same, `[SIM]` and the mock notice. |
| An unreachable API | Every page renders a boxed `AI Core API:` failure notice, never an empty table; `/healthz` stays 200. |
| Security | CSP and other headers on pages, fragments, 404, health, CSS and static files; no inline script, style or event handler in any page; only GET/HEAD/OPTIONS routes, POST and DELETE give 405; the token string and the AI Core address appear in no page, fragment, header, CSS or script, and a wrong token shows a 401 notice without leaking it; hostile command text and source address are escaped. |
| PDF and STIX | A report generated by the real Phase 17 `ReportService` (PDF and STIX writers, untouched) behind the real API downloads intact through the Flask route: `%PDF` header, text extracted with the repository's own reader contains the session and address, the STIX bundle validates, and the SHA-256 of both files equals the hashes the Reports page shows. Bad ids, unknown formats, AI Core's own 404 and an AI Core outage give 404, 404, 404 and 502. The existing Phase 17 generation tests (`test_remediation_live_slice.py`) are part of the regression above. The dashboard generates no report itself (D-360). |
| Theme | Stylesheet carries Light, Dark and System selectors and every token; `theme.js` precedes both stylesheets; three buttons on every page; the token pairs pass the contrast tests; no colour literal outside `tokens.py` in Python, CSS, JavaScript or templates (tested). In the browser pane (emulating the system as dark): Light, Dark and System buttons set `data-theme`, `localStorage` and `aria-pressed`, the computed ground and text colours changed, and the choice survived a reload. |
| Live refresh in the browser | The fragment was fetched at 0, 3 and 6 s with the session in the query string; the Updated time advanced; the block was replaced only when its HTML changed. |
| Layout | At 375 px wide the page has no horizontal overflow (`scrollWidth` equals the viewport). Pages seen in the browser: Platform Health, Live Sessions, RL Agent (both themes), Session Detail, Containment, Deception Effects, Reports. Not all ten pages were looked at in both themes. |
| Image-like run | A clean venv built from `dashboard/requirements.txt` alone (flask, waitress and six dependencies: Werkzeug 3.1.9, Jinja2 3.1.6, MarkupSafe 3.0.4, itsdangerous 2.2.0, click 8.5.1, blinker 1.9.0), the app copied read-only, started with the Dockerfile's exact `waitress-serve` command against the real read API with a token: ten pages and fragments 200, the Dockerfile's health-check command printed 200, the PDF downloaded with the right headers, the token was in no page. |
| Owner helper | `compare_session.py export` run from that read-only copy, then `check` against the database: eight PASS lines and `RESULT: PASS`; after altering one action result in the database: `FAIL decisions` and exit 1. |
| Compose | `docker compose --env-file ~/projects/Main-Repo/.env --profile application config -q` run from the worktree (the form OT-21 uses; it needs the Docker client only, no daemon): valid, services `safety-guard ai-core controller cowrie dashboard`. |
| Helper on the real database | The read-only open that `compare_session.py check` uses (`mode=ro`) was tried on the lab's real WAL database: it read (3,376 sessions) and refused a write. Nothing else was read from it. |
| Impeccable detector | `impeccable detect` over the CSS, JavaScript and templates: no findings (the template run could not follow the Jinja stylesheet links; the CSS file itself was scanned). |

**Not run, and why**
- **Docker build and start:** the Docker daemon is not reachable without sudo and sudo is not available to Claude. The Dockerfile, the compose service and the CI file are checked by tests that read them (pins, command, health check, non-root, bind, read-only, no Streamlit) and by the image-like run above; the YAML files parse. The build itself is OT-21.
- **CI:** the new `dashboard` job has not run (it needs a push, which was not done). Its three commands were run locally in the dedicated venv with the same result as the table.
- **Live checks:** AC16-2, AC16-4 on the deployed image, AC16-5 on the deployed image and AC16-6 need the lab (OT-21 to OT-24). The Phase 15 v2 read API itself was lab-verified earlier (D-289).
- **Screenshots:** the owner captures them (OT-25). The pages I looked at were mock data [SIM]; no screenshot of mine is a deliverable.
- **Both themes on every page** and a real phone: not checked.

## 7. Acceptance criteria

| AC | Status |
|---|---|
| AC16-1 All ten pages exist; a test passes for each against the fake API | **Met** (Flask test client, in the dedicated venv and in CI's job; skipped with a reason in both project venvs). |
| AC16-2 Sessions and classifier results match the database for a live Kali session | **Pending**: OT-22 (helper tested against the fake API). |
| AC16-3 Action and execution statuses stay distinct; a failed block is shown as failure | **Met** in tests and in the browser. |
| AC16-4 STIX and PDF downloads work through the API | Met against the real report writers and the real read API; **live download pending** (OT-23). |
| AC16-5 Status refreshes automatically | Met in the browser (3 s); pending on the deployed image (OT-21). |
| AC16-6 Port 8501 unreachable from Kali; bound to the management IP | Compose bind unchanged and tested by reading it; **live check pending** (OT-21, OT-24). |
| AC16-7 D-150 regression `ok`; a report ending in READY | Regression **ok** (section 6); the report ends in BLOCKED because AC16-2 and the live parts are open. |

## 8. Existing tests changed

| Test | Change | Reason |
|---|---|---|
| `test_remediation_dashboard.py::test_decision_rows_never_show_accepted_as_applied` | Imports `decision_rows` from `dashboard.format`; asserts on the new `Controller` text. | The rows moved with the adaptive decision keys; the D-031 rule is the same. |
| `test_remediation_dashboard.py::test_streamlit_app_renders_against_the_api` | Renamed `test_flask_app_renders_against_the_api`; renders `/platform-health` with Flask's test client. | The app is Flask (D-356); it skips without Flask like the Streamlit test skipped without Streamlit. |

## 9. Outstanding

- Owner tasks OT-21 to OT-25 (due once the owner asks for the commit; Claude repeats the guides then).
- `CLAUDE.md` still calls the dashboard Streamlit (it is outside the allowed paths; edit it when convenient). Historical reports (Phases 13 to 15, audit remediation) keep their Streamlit mentions.
- The Salt Black Combat licence decision (D-358).
- The three API gaps (section 4).
- OT-21 replaces the running older dashboard container.
- The first Streamlit-era environment `~/.venvs/cdp-dashboard` and `~/.cache/cdp-pytest-shim` from the earlier owner-approved attempt were not touched.

BLOCKED
