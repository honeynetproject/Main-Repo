# Phase 14 Specification — Independent Safety Guard and Ubuntu VM Firewall Execution

**Project:** Autonomous Cyber Deception Platform Using Reinforcement Learning for Adaptive Honeynet Orchestration
**Phase:** 14
**Branch:** a new branch from the approved head of `audit-remediation-2026-11-19` (currently `e1032c7`)
**Status:** Specification written on 2026-11-20, after the fact. The Phase 14 code already exists: it was added by the
audit remediation (`c509b03`, D-175, D-185) and the re-audit fixes (`1150b35`, D-189, D-190). This specification
governs how the phase is **completed and verified**. Every remaining change needs explicit authorization.

> **Revision 2026-11-21 (reconstruction, D-211–D-232).** Phase 14's scope and design are **unchanged**: the Safety Guard stays an independent enforcement mechanism that the learning agent cannot influence (D-225). D-212 authorizes the remaining work without further approval. The reconstruction changes these points:
> 1. **Precondition for live learning.** Kali-originated live act-learn runs (Phase 13C) need Phase 14 live-verified: AC14-3 to AC14-6, with the egress rule installed. Persona runs from the VM host (source 10.77.10.10, a protected address the executor refuses) need at least the egress rule and `GUARD_MODE=detect`.
> 2. **The agent's view of containment.** A contained session gets no further decision. Its pending transition closes as terminal, with no reward term for or against containment. L14-3 additionally checks that no `adaptive_decisions` row is submitted for that session after the containment record (Phase 15 v2 must exist for that check; until then it is recorded as not applicable).
> 3. **Independence test.** The `sys.modules` check gains `ai_core.adaptive` (D-228).
> 4. **R-13 now also constrains the persona runner** (OI-R6). The brute-force decision fixes how fast personas may connect from Kali.
> 5. **Owner steps** are written as step-by-step guides in `docs/OWNER_TASKS.md`: OT-03 `.env`, OT-04 egress, OT-05 executor, OT-06 container inventory, OT-10 lab tests L14-1 to L14-8.
> 6. **Regression:** where §7 refers to `scripts/phase13a/regression.py` and D-150 re-base decisions, the D-227 re-scoped control applies to new work. The TEST-data exclusions and the data-boundary plugin stay mandatory.

---

## 1. Objective

Make containment work without relying on the RL agent or the DistilBERT model. When an explicit hard rule fires, an
independent Safety Guard must:

1. mark the session contained, so that no further deception action is applied to it;
2. ask Cowrie to disconnect that one session;
3. ask a restricted firewall executor in the Ubuntu VM kernel to block the session's source IP, for Cowrie's
   published SSH port only;
4. verify both results separately, persist the containment record and only then let the report be finalized.

A failed or unverified block must be reported as a failure and never as "blocked".

## 2. Current state (verified 2026-11-20 at `e1032c7`)

| Element | Where | State |
|---|---|---|
| Trigger configuration | `deploy/safety/guard_triggers.json` (`cdp-guard-triggers-v1`, D-185) | Implemented: port forward, connection flood (30 in 60 s), command flood (600/min), empty blocklist, attacker network `10.77.10.0/24`, protected networks |
| Safety Guard service | `safety_guard/` (own container, own log follower; modes `off`, `detect`, `enforce`; catch-up and `historical` mode, D-189/D-190) | Implemented and unit-tested; **never run on the VM** |
| Firewall executor | `deploy/firewall-executor/` (systemd, Unix socket `/run/cdp-firewall/executor.sock`, ipset `cdp_blocked`, one `DOCKER-USER` rule) | Implemented and unit-tested with fakes; **not installed** (unit inactive, no socket, `ipset` not installed) |
| Per-session disconnect | `cowrie/extension/` guard-only route `_handle_guard_disconnect` (D-175), finder over Twisted's open connections (R-04, D-189) | Implemented. The 27 extension trial tests passed against real Cowrie 3.1.5 in a scratch venv on 2026-11-19 (remediation report §3). The R-04 change and its 2 new trial cases (`1150b35`) have **never been executed** |
| Contained sessions refused by the controller | `controller/core.py` `session_contained` (R-06, D-187) | Implemented and tested |
| Egress drop for Cowrie (F-14) | `deploy/egress/` (D-177) | Implemented; **not installed** |
| Live evidence (T10, T11, T13, T15) | — | **None** |

Open defects that touch this phase: **R-09** (a report can freeze an incomplete containment outcome), **R-11**
(blocks are lost on reboot), **R-13** (the connection-flood trigger can fire on brute force, contradicting D-185).

## 3. Mandatory preconditions

1. Phase 13 READY and committed (`071a254`): met.
2. Owner approval of this specification and of the work in section 10.
3. The VM-to-host link (`ens33`, NAT, default route) is never changed (owner rule).
4. The Phase 10 TEST-data rule (D-150) applies to every test run: tests run only in the D-150 form.
5. Identify every running container before the first `docker compose up` (audit observation A-02: a container that is
   not Cowrie is attached to `control_plane` and to an undeclared `172.19.0.0/16` bridge). **Resolved 2026-11-22 (OT-06, D-296):** every container is a declared compose service; the bridge is the declared `management_plane` network with a Docker-assigned subnet.

## 4. Scope

### 4.1 Triggers
- Triggers come only from `deploy/safety/guard_triggers.json`; there are no defaults in code (D-185).
- Duration limits and inactivity timeouts are lifecycle limits, never containment triggers.
- **R-13:** the owner decides how brute force is treated: raise the connection-flood threshold, or exclude sessions
  that never authenticated. The choice is recorded in a dated decision that amends D-185, and the configuration and
  tests change with it.

### 4.2 Safety Guard
- It imports no classifier, RL, orchestrator or controller code (a test checks `sys.modules`).
- In `detect` mode it records would-be containments without acting. In `enforce` mode it blocks, disconnects and
  verifies.
- After a restart it catches up on old log data and records old hits as `historical`, blocking nothing (R-05).

### 4.3 Firewall executor
- It accepts only `health`, `list_blocked`, `block_source_ip` and `unblock_source_ip` over its Unix socket.
- It refuses any address outside `10.77.10.0/24` and every protected address: the VM, its gateway, the management
  LAN, the control plane and the VM-to-host NAT network.
- It uses fixed argv only: no shell and no rule text from requests.
- Every request is written to the audit log `/var/log/cdp-firewall/executor.jsonl`.

### 4.4 Containment sequence (playbook step 6)
1. Contain the session: the controller refuses further actions (R-06).
2. Disconnect the session.
3. Block the source IP.
4. Verify the block and the disconnect separately.
5. Persist the containment record.
6. Only then finalize the session report. **R-09 must be fixed** so that a report never freezes `pending` statuses.

### 4.5 Persistence and reboot (playbook step 8, test T13)
- **R-11 must be fixed.** After a reboot, active blocks are restored, or each missing block is explicitly marked as
  missing.
- `deploy/reboot_check.sh` must check the contents of the set against the guard's records, not only that the executor
  answers.

### 4.6 Privilege boundaries
- No application container gets `--privileged`, the Docker socket or `NET_ADMIN`.
- Only the safety-guard container mounts the executor socket, through the `cdp-firewall` group (`FIREWALL_EXECUTOR_GID`).

## 5. Interfaces and data contracts

| Interface | Contract |
|---|---|
| Guard to executor | One JSON line per request on `/run/cdp-firewall/executor.sock`: `{"op": …, "ip": …, "request_id": …, "session_id": …}`; reply `{"ok": …, …}` |
| Guard to Cowrie | Extension guard route on `172.28.0.10:2224`, guard token `CDP_GUARD_TOKEN` (different from `CDP_CONTROL_TOKEN`) |
| Guard API | `172.29.0.30:9100`, `GUARD_API_TOKEN` required (fail-closed, D-191) |
| Containment record | Guard SQLite in `GUARD_STATE_DIR`, read by the AI Core API at `/api/v1/containments` and in session detail; it records block and disconnect statuses separately |

## 6. Testing and validation

**Unit and integration tests (Claude; run in the D-150 form in both venvs):**
- the existing `test_remediation_safety_guard.py` (17), `test_remediation_deploy.py` (2) and the R-04/R-05/R-07
  cases of `test_reaudit_fixes.py`;
- new tests for R-09, R-11 and R-13.

**Image build (owner):** `sudo -E deploy/build.sh` runs the extension's trial suites against the real Cowrie class.
Every trial must pass, including the two R-04 cases that have never run.

**VM/Kali lab tests (owner runs; Claude prepares the checklist and analyses the output):**

| ID | Test | Expected |
|---|---|---|
| L14-1 | Executor health and negative cases over the socket: block `10.77.20.20`, block `192.168.23.1`, block `8.8.8.8`, block a malformed IP | `health` ok; every bad request refused and audited |
| L14-2 | Detect mode: port-forward attempt from Kali | Containment recorded with `skipped` statuses; nothing blocked |
| L14-3 | T10, enforce mode: port-forward attempt from Kali | `block_status=verified`; `disconnect_status=verified` or `not_live`; Kali IP in `cdp_blocked`; DOCKER-USER counter increases; new SSH from Kali to `10.77.10.10:2222` fails; other containers healthy; controller answers `rejected / session_contained` for that session (D-295: shown by tests, not live) |
| L14-4 | T11: executor stopped, same attempt | `block_status=failed`, `verified=0`; nothing reports success |
| L14-5 | R-05: restart the guard over old log data | Old hits recorded as `historical`; nothing blocked |
| L14-6 | Unblock | IP removed from the set; Kali can connect again; audited |
| L14-7 | T13 firewall part: reboot with an active block | Block restored or explicitly marked missing; `reboot_check.sh` PASS |
| L14-8 | T15 executor part: from Kali | No TCP service of the executor or guard is reachable |

> **Amendment 2026-11-22 (D-295, owner).** The L14-3 item "controller answers `rejected / session_contained`" is accepted on test evidence: the three R-06 cases in `tests/unit/test_reaudit_fixes.py`. It cannot be exercised live, because the agent makes no decision for a contained session (note 2 above, verified read-only in OT-10), so the controller is never asked. In `shadow` mode nothing is submitted at all.

## 7. Regression and compatibility

- Both D-150 suites: 0 failures and 0 blocked opens. `scripts/phase13a/regression.py` must report `ok`.
- Changes under D-150 controlled paths (for example `ai_core/reports/` for R-09) need a dated re-base decision after
  the commit, following the D-183 and D-192 procedure.
- The Phase 11 and 12 pins, the banned-word scan and the forbidden-name scan must stay green.
- The extension may still define exactly one disconnect-like function.

## 8. Out of scope

- Changing the VM's interfaces, routes or NAT adapter.
- Containment by the RL agent; containment as an RL action.
- Blocking anything other than inbound TCP to Cowrie's SSH service.
- New trigger types beyond D-185 without a dated decision.

## 9. Responsibilities

| Work | Claude | Owner |
|---|---|---|
| R-09, R-11 fixes, tests, regression, decision drafts | Implements after approval | Approves; reviews the diff |
| R-13 | Writes the options with consequences, then implements the chosen one | Chooses the brute-force behaviour |
| `.env` tokens, egress rule, executor install, image build, starts and restarts | Gives exact commands; checks the outputs you paste | Runs them (sudo) |
| Lab tests L14-1 to L14-8 | Writes the checklist; analyses outputs; writes evidence and report | Runs them on the VM and Kali; sends outputs |
| Commit, push | Commits on approval | Approves; pushes (GitHub credentials) |

## 10. Acceptance criteria (READY requires all)

1. **AC14-1:** Triggers come only from the configuration; the brute-force behaviour matches a dated decision (R-13).
2. **AC14-2:** The guard is independent of the classifier, RL and controller (test) and contains a session while
   ai-core runs on the rule fallback or is stopped (lab).
3. **AC14-3:** The executor performs only fixed operations and refuses invalid and protected targets (tests plus L14-1).
4. **AC14-4:** T10 passes live (L14-3), with ipset and DOCKER-USER counter evidence and a failed new connection.
5. **AC14-5:** T11 passes live (L14-4): failure is reported as failure.
6. **AC14-6:** Historical catch-up blocks nothing (L14-5); unblock works and is audited (L14-6).
7. **AC14-7:** Blocks survive a reboot or are explicitly marked missing (R-11 fixed; L14-7).
8. **AC14-8:** The report shows the final containment outcome (R-09 fixed).
9. **AC14-9:** The executor and guard are unreachable from Kali (L14-8).
10. **AC14-10:** No privileged container, Docker socket or NET_ADMIN.
11. **AC14-11:** Both D-150 suites have 0 failures and the regression tool reports `ok`. All extension trial tests pass
    in the image build.
12. **AC14-12:** Evidence `docs/phases/evidence/phase14_lab.json` (pass/fail only, no secrets) and
    `PHASE14_REPORT.md` ending in READY.

## 11. Implementation process

1. **Stage 0:** the owner approves this specification and decides R-13.
2. **Stage 1 (Claude):** R-09, R-11 and R-13 changes with tests; D-150 regression; commit on approval; D-150 re-base
   decision if needed.
3. **Stage 2 (owner):** `.env`, egress rule, executor, image build, Cowrie and application start in `detect` mode.
4. **Stage 3 (owner):** lab tests L14-1 to L14-8, with outputs sent to Claude.
5. **Stage 4 (Claude):** evidence file, report, verdict.
6. **Stage 5 (owner):** approve the commit; push.

## 12. Conflicts recorded (not resolved silently)

1. **Who calls the executor:** the playbook (step 3) mounts the executor socket into the controller "if the
   controller must call it"; the implementation gives containment to the Safety Guard (D-175), and the controller has
   no firewall access. The implementation follows the decision register.
2. **Brute force:** D-185 says brute force never triggers containment, but the 30-in-60-s connection-flood trigger
   can fire on brute force (R-13). This is unresolved until the owner decides.
3. **Report ordering:** the playbook (step 6) finalizes the report after the containment record; the current code can
   finalize first (R-09).
