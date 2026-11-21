# Audit remediation report — 2026-11-19

> **Note (2026-11-21):** the live policy this remediation installed (frozen RB-2 table, D-178) and its decision gate (D-174) are superseded by the adaptive agent (D-215, D-222; 2026-11-21 reconstruction (D-211–D-232, `docs/RECONSTRUCTION_PLAN.md`)). Every other remediation result stands. Nothing below was changed.

**Input:** `audit/CDP_Project_Audit_Report_2026-11-19.pdf` (26 findings: 6 high, 12 medium, 7 low, 1 info).
**Authority:** the owner, in chat, 2026-11-19: "you are fully authorized to fix all the issues represented in this
project; the only thing you aren't authorized to do is cut the network connection between this VM and the host".
All phases were paused. Decisions: `docs/DECISIONS.md` D-168 to D-185 (one dated section).
**Branch:** `audit-remediation-2026-11-19`, on top of `3bcddc0` (Phase 13A checkpoint, which secured the
previously uncommitted 13A work first).
**Not done by the implementing session:** anything that needs root on the VM (Docker builds and restarts, the
firewall executor, the egress rule) or the Kali VM (lab tests). The running containers still use the old images.

## 1. Finding-by-finding status

Legend: **Fixed** = code + tests in this branch, verified here. **Fixed, owner step** = code and tests done; it
takes effect after a sudo step listed in `docs/RUNBOOK.md`. **Addressed** = the deployable part is done; the
research question behind it stays open by its nature.

| ID | Sev. | Status | What changed (decision) | Evidence run here |
|---|---|---|---|---|
| F-01 | High | Fixed, owner step | Live pipeline `ai_core/orchestrator` + `ai_core/service.py` (modes off/shadow/act, default shadow); tables `predictions`, `rl_decisions`, `action_results` (D-173) | `test_remediation_live_slice.py` (log -> classify -> state -> RB-2 -> controller service -> HTTP adapter -> fake extension, close -> report -> API); real-model shadow run in `.venv-ml` |
| F-02 | High | Fixed, owner step | `safety_guard/` (own container, own log follower), firewall executor (systemd, Unix socket, fixed ops), extension guard-only disconnect, D-033 decided (D-175, D-185) | `test_remediation_safety_guard.py` (T10, T11 with fakes; protected sources; independence); trial `GuardRouteTests` on real Twisted |
| F-03 | High | Fixed, owner step | AI Core read API, controller service (202 then final result), STIX 2.1 + PDF reports, Streamlit dashboard, images (D-179, D-180, D-181) | live-slice tests; `test_remediation_dashboard.py`; Streamlit AppTest with 1.66.1 (scratch venv) |
| F-04 | High | Addressed | Acting policy = frozen, hash-checked RB-2 table; every selection masked to verified actions; trained Q-table only as a drop-in once it beats RB-2 (D-178). Whether RL adds value (13A G3-23) stays the owner's research decision | `test_remediation_orchestrator.py` (equals offline RB-2; tamper refused; never an unsupported action) |
| F-05 | High | Fixed, owner step | `ai_core/Dockerfile.ml` (torch CPU pins, offline, `/tmp` caches, `MODEL_SHA256`, 1.5 GiB); dashboard explains fallback limits (D-182) | real-model pipeline test (`.venv-ml`); image build is owner-run |
| F-14 | High | Fixed, owner step | `deploy/egress/` DOCKER-USER drop of NEW connections from 172.28.0.10; VM networking untouched per the owner's constraint (D-177) | `test_remediation_deploy.py` (fake iptables) |
| F-06 | Med | Fixed | Oversize line recorded and skipped in the cursor transaction (D-170) | `test_f06_*` (probe P2 reproduced) |
| F-07 | Med | Fixed | `sha256-prefix:` identity for first lines >= 1 MiB (D-170) | `test_f07_*` (probe P1) |
| F-08 | Med | Fixed | Read-back retried within the deadline, then `state_uncertain` -> controller restore; 404 -> `session_not_found` (D-172) | `test_f08_*` (probe P8: controller and extension agree after the restore) |
| F-09 | Med | Fixed | Router timeout is a deadline from arrival; waiting counts (D-172) | `test_remediation_router.py` (probe P4) |
| F-10 | Med | Fixed | Durable SQLite store, reload at start, replay-window pruning, eviction on close, fsync (D-172) | `test_f10_*` (probe P10: adapter called once across a restart) |
| F-15 | Med | Fixed, owner step | `cdp-cowrie-ext-v2` class-based deny under SAFE_BASELINE (D-171) | reproduced and fixed on the real Cowrie 3.1.5 class (PyPI wheel, pinned hash matches); 27/27 trial tests; image rebuild + lab re-run are owner steps |
| F-16 | Med | Fixed | `${VAR:?…}` binds (D-176) | `docker compose config` with an empty bind fails |
| F-17 | Med | Fixed, owner step | Cowrie read-only, cap_drop ALL, no-new-privileges, limits, control-endpoint healthcheck; all app services hardened (D-176) | compose validates; start is owner-run |
| F-20 | Med | Addressed | D-072 checkpoint activated for live use (15 commands, re-classify while not truncated, at close) (D-174). Prefix retraining stays prepared, not run: CPU-only VM and the training data is outside the owner's data rule | `test_d072_live_checkpoint_policy` |
| F-21 | Med | Fixed (deployment) | No RL decision before the first usable classification; no re-submission of the active profile. The 144-state encoding is unchanged (changing it would invalidate the approved design and 13A) (D-174) | `test_no_decision_before_the_first_usable_classification`, live-slice test |
| F-24 | Med | Fixed, owner step | 13A committed (`3bcddc0`), remediation committed, CI workflow (D-184). Pushing and branch protection need the owner's GitHub credentials (none on the VM; `gh` absent) | see section 3 |
| F-25 | Med | Fixed | Non-TEST real-model fixture + tests in every `.venv-ml` run; extension trials in CI; `deploy/build.sh` stamps the commit; `deploy/reboot_check.sh` (T13); regression tests for F-06–F-15 (D-183, D-184) | `test_lab_reference_real.py` 21/21, 0 blocked opens |
| F-11 | Low | Fixed | Inferred-timeout closure, 1500 s on log time (D-168) | `test_f11_*` (probe P3) |
| F-12 | Low | Fixed | Downloads from url-bearing `cowrie.session.file_download` (D-169) | `test_f12_*`; lab log checked (6 redirect events, no url) |
| F-13 | Low | Fixed | Settings validated and clamped (D-170) | `test_f13_*` (probe P11) |
| F-18 | Low | Fixed | DB 0600; API/report redaction (D-170) | `test_f18_*`, `test_events_never_expose_attacker_passwords` |
| F-22 | Low | Fixed | Exact incremental `full_session` (D-170) | 25-seed equivalence + spy test |
| F-23 | Low | Open (research) | Reward weights stay provisional (D-111): calibration needs Phase 19 lab data that does not exist yet. Nothing changed in the pinned reward | — |
| F-26 | Low | Fixed | README (version matrix), RUNBOOK, CLAUDE.md, ARCHITECTURE, PROJECT_CONTEXT, 13A spec header, controller docstrings, compose comment, contracts (D-184). `ai_core/rl/actions.py` `controller_support` left as is (pinned and inside every persisted registry snapshot); live support is reported by the controller | — |
| F-19 | Info | Addressed | Separate tokens per role (control, guard, API); the guard token cannot change profiles and the control token cannot disconnect. TLS on the private bridge not added (lab check N3: unreachable from the honeypot LAN) | trial `GuardRouteTests` |

## 2. Deliberate changes to existing tests and guards (each recorded)

| Test | Change | Decision |
|---|---|---|
| `test_sessions.py::test_downloads_unknown_not_invented` | renamed and now expects 0 for a typed download command (event id verified) | D-169 |
| `test_cowrie_http_adapter.py::test_a2…` | the trusted version is v2; v1 is refused | D-171 |
| `test_replay_e2e.py`, `test_router_isolation.py`, `test_phase11_pipeline.py` | `ai_core/orchestrator` exempt from the classifier-import / Phase 11 wiring guards; `safety_guard/` added to the scan | D-173 |
| `test_controller_pipeline.py` | pin of `test_phase11_pipeline.py` -> `f7d01b98…`; stdlib allowlist -> `sys.stdlib_module_names` | D-173, D-179 |
| `test_router_isolation.py` | compose: no `depends_on`; a healthcheck only on Cowrie; "not implemented yet" record -> boundary checks | D-176, D-175, D-181 |
| `test_controller_unit.py` scan | allows `_handle_guard_disconnect` in the extension and `test_*` names in trial files | D-175 |
| `test_cowrie_extension_core.py`, trial suites | version string v2 | D-171 |

No Phase 11/12 pinned file changed except the one pin above; the Phase 11 log hash `fe6444a6…` is still checked.

## 3. Verification actually run (2026-11-19)

| Check | Result |
|---|---|
| Baseline before changes, D-150 form | `.venv` 1645 passed / 53 skipped; `.venv-ml` 1742 passed; 0 blocked opens |
| Final, D-150 form (`scripts/phase13a/regression_exclusions.txt` + data-boundary plugin) | see section 3.1 |
| Extension trial suites against real Cowrie 3.1.5 / Twisted 26.10.0 (scratch venv, Dockerfile copy step mirrored) | 27/27 passed; the new path-variant test fails against the old hook (negative control) |
| Streamlit AppTest (Streamlit 1.66.1, scratch venv) | passed |
| `docker compose config -q` (both profiles); empty `COWRIE_BIND_IP` | valid; refused |
| Project venvs | not modified (pip-freeze hashes of D-150 unchanged); Streamlit and Cowrie were installed only in scratch venvs |

### 3.1 Final regression

| Environment | Passed | Skipped | Failed | Deselected | Blocked opens | Baseline (same form) |
|---|---|---|---|---|---|---|
| `.venv` (stdlib + pytest) | 1760 | 55 | 0 | 2 | 0 | 1645 passed / 53 skipped |
| `.venv-ml` (CPU torch 2.14, real checkpoint) | 1879 | 1 | 0 | 2 | 0 | 1742 passed |

The two new `.venv` skips: `test_lab_reference_real.py` (torch absent) and the Streamlit AppTest (Streamlit absent);
the `.venv-ml` skip is the Streamlit AppTest, which passed separately with Streamlit 1.66.1. The updated
controller-service test (added during the final run) passed afterwards in both venvs (12/12). Raw output:
`~/.cache/cdp-remed/final-std/out.txt`, `~/.cache/cdp-remed/final-ml/out.txt`.

Additional end-to-end check: `python -m ai_core.service --once` on a copy of the real lab log (shadow mode, rule
fallback, temporary database): 17 sessions, 18 classifications (4 at the checkpoint, 14 at close), 4 shadow
decisions (3 x SAFE_BASELINE, 1 x Profile A), 17 reports (STIX + PDF), database file mode 0600.

## 4. Owner steps that remain (in order; `docs/RUNBOOK.md`)

1. Egress drop (sudo), verify from inside Cowrie.
2. Tokens in `.env` (`CDP_GUARD_TOKEN` new), executor install (sudo), `FIREWALL_EXECUTOR_GID`.
3. `sudo -E deploy/build.sh [--ml]`, `docker compose up -d cowrie`, then the application profile (announced restart).
4. Lab: Phase 13 lab tests + SAFE_BASELINE path variants; shadow -> act; detect -> enforce with T10/T11; reboot T13.
5. Push the branches (`phase10…` to `audit-remediation-2026-11-19`) and open pull requests in order; protect `main`.
6. 13A G3 (research direction) remains the owner's decision; reward calibration (F-23) waits for Phase 19 data.

## 5. Decision

**BLOCKED.** Every finding has a code, configuration or documentation change and every code change is covered by
tests that were run and pass; the remaining work is owner-only: root on the VM to build and restart the images and
install the executor and egress rule, the Kali lab runs (T10, T11, T13, SAFE_BASELINE path variants on the live
image), and GitHub credentials to push. F-04, F-20 and F-23 also contain research questions that no code change
can answer.

## 6. Addendum: re-audit fixes R-02 to R-07 (2026-11-19)

**Input:** `audit/CDP_Project_ReAudit_Report_2026-11-19.pdf` (18 new findings). **Authority:** the owner, in chat,
"Yes, fix R-02–R-07". Decisions D-186 to D-191; tests `tests/unit/test_reaudit_fixes.py` (20, run and passing) and two new trial cases (added, **not executed** — Twisted is unavailable locally).

| ID | Fix (decision) | Evidence run here |
|---|---|---|
| R-02 | `GET /api/v1/sessions/{id}/status` (bounded); `HttpSessionStatus` uses it, oversize replies are explicit errors (D-186) | act-mode end-to-end: the long risky session is now `applied` (was `rejected / session_status_unavailable`) |
| R-03 | Login-event `message` rewritten as `user/REDACTED`, passwords with `/` or `]` included (D-188) | probe N1: the secret no longer appears in `/events` |
| R-04 | Guard route finds command-less sessions among `reactor.getReaders()` by `transportId` (D-189) | `test_r04_*` (finder logic). The two new trial cases are **not executed**: Twisted/Cowrie are not installed locally; they first run in the image build or CI and are not reported as passing |
| R-05 | Guard catch-up at start: old hits recorded `historical`, never enforced (D-190) | `test_r05_*` (old, crashed, current and post-catch-up cases) |
| R-06 | `contained` status: controller rejects (`session_contained`), pipeline makes no decision (D-187) | probe N3: the controller now sees `contained` |
| R-07 | API tokens required by the services (503 without); `app_plane` network, Cowrie isolated from the APIs (D-191). The `*_API_ALLOW_NO_TOKEN=1` bypass is off by default, absent from compose and `.env.example`, and re-opens the API if set (RUNBOOK section 2) | `test_r07_*`; `docker compose --profile application config` |

Process note: these edits change files under `ai_core/` and `phase0_contracts/`, which the D-150 compensating control
(`scripts/phase13a/regression.py`, base `c509b03`) compares byte for byte. After they are committed, its base must
move to that commit with a dated decision, as D-183 did. Nothing here is deployed; set the three API tokens in `.env`
before starting the application profile (RUNBOOK section 2).
