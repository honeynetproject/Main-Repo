# Phase 14 Report — Independent Safety Guard and Ubuntu VM Firewall Execution

> **Note (2026-11-21):** this assessment of the Phase 14 code at `e1032c7` remains valid; the 2026-11-21 reconstruction (D-211–D-232, `docs/RECONSTRUCTION_PLAN.md`) does not change Phase 14's scope. Live verification of Phase 14 is now also a precondition for Kali-originated live learning runs (Phase 13C). Nothing below was changed.

**Date:** 2026-11-20 · **Branch:** `audit-remediation-2026-11-19` at `e1032c7` (clean tree; nothing pushed after
`512b53d`/`52cfbea`) · **Decision: NOT READY**
**Governing documents:** `docs/phases/PHASE14_SPECIFICATION.md` (written 2026-11-20); playbook Phase 14;
`DECISIONS.md` D-032 to D-036, D-175, D-177, D-185, D-187, D-189, D-190, D-191.

**How this report was produced.** The Phase 14 code was written during the audit remediation (`c509b03`) and the
re-audit fixes (`1150b35`), before a Phase 14 specification existed, so this report was written afterwards. Sources:
- the code at `e1032c7`;
- the D-150 test runs of 2026-11-20;
- the remediation report (`docs/phases/AUDIT_REMEDIATION_REPORT.md`);
- read-only host checks (no sudo).

Nothing was deployed, built, installed or started for this report, and no project file other than this report and
the new specifications was written.

---

## 1. Summary

All of the Phase 14 code exists and passes its tests: the Safety Guard, the firewall executor, the extension's
guard-only disconnect and the containment refusal in the controller. **None of it has run on the VM.**
- The executor is not installed: its unit is inactive, there is no socket, and `ipset` is not installed.
- The safety-guard image has never been built.
- No containment, block or disconnect has been tested from Kali.

Three known defects contradict playbook requirements:
- **R-09:** report ordering (step 6);
- **R-11:** blocks lost on reboot (step 8);
- **R-13:** brute force against D-185.

The verdict is **NOT READY**: some criteria fail on evidence, and the live criteria cannot be assessed without the
owner's sudo and Kali access.

## 2. What exists

| Component | Files | Lines | Introduced |
|---|---|---|---|
| Safety Guard | `safety_guard/{__init__,clients,config,engine,service,store,triggers}.py` | 638 | `c509b03`; `engine.py`, `service.py` changed in `1150b35` (R-05, R-07) |
| Trigger configuration | `deploy/safety/guard_triggers.json` (`cdp-guard-triggers-v1`) | 13 | `c509b03` (D-185) |
| Firewall executor | `deploy/firewall-executor/{cdp_firewall_executor.py, cdp-firewall-executor.service, install.sh}` | — | `c509b03` (D-034, D-175) |
| Guard-only disconnect | `cowrie/extension/` (`_handle_guard_disconnect`; transport finder `find_transport_by_id`) | — | `c509b03`; finder `1150b35` (R-04, D-189) |
| Contained-session refusal | `controller/core.py`, `controller/session_status.py` (`session_contained`) | — | `1150b35` (R-06, D-187) |
| Cowrie egress drop (F-14) | `deploy/egress/{cdp-cowrie-egress.sh, cdp-cowrie-egress.service}` | — | `c509b03` (D-177) |
| Reboot check | `deploy/reboot_check.sh` | 20 | `c509b03`; token checks `1150b35` |

## 3. Acceptance criteria (specification §10)

| AC | Status | Evidence |
|---|---|---|
| AC14-1 Triggers only from configuration; brute force per a dated decision | **Not met** | Configuration-only triggers are tested (`test_configuration_is_explicit_and_validated`). The brute-force contradiction (R-13) is open and needs an owner decision |
| AC14-2 Guard independent; contains while the classifier is unavailable | Met in tests; **live not verified** | `test_guard_is_independent_of_classifier_rl_and_controller`, `test_guard_works_end_to_end_from_the_cowrie_log`, isolation boundary test |
| AC14-3 Executor fixed operations; refuses invalid and protected targets | Met in tests; **live not verified** | `test_executor_validates_and_verifies`, `test_executor_uses_fixed_argv_scoped_to_cowrie_ssh`, `test_protected_sources_are_never_blocked`, `test_executor_over_its_unix_socket` (fake `iptables`/`ipset`) |
| AC14-4 T10 live | **Not verified** | Only fake-backed: `test_t10_enforce_blocks_then_disconnects_and_verifies_both`. No lab run |
| AC14-5 T11 live | **Not verified** | Only fake-backed: `test_t11_failed_firewall_block_is_reported_as_failure`, `test_executor_reports_an_unapplied_block_as_failure` |
| AC14-6 Historical catch-up; unblock audited | Met in tests (catch-up); **live not verified** | R-05 tests (3); unblock is covered by the executor tests |
| AC14-7 Blocks survive a reboot or are marked missing | **Not met** | R-11: the executor starts with an empty set and nothing re-applies blocks; `reboot_check.sh` only checks that the executor answers |
| AC14-8 Report shows the final containment outcome | **Not met** | R-09: reports are generated when AI Core sees the session closed, possibly before the guard's verification finishes (up to 5 s) |
| AC14-9 Executor and guard unreachable from Kali | Met by design and test; **live not verified** | Socket only; the guard binds to `172.29.0.30` on internal `app_plane` (`test_r07_compose_keeps_cowrie_away_from_the_application_apis`) |
| AC14-10 No privileged container, Docker socket or NET_ADMIN | Met (configuration) | `compose.yaml`: `cap_drop: ALL`, read-only roots, no socket mounts; only the guard mounts the executor socket, through its group |
| AC14-11 D-150 regression `ok`; all extension trials pass in the image build | Partly met | D-150 suites at HEAD: 0 failures (section 4). The 27 trials passed in a scratch venv on 2026-11-19 (remediation report §3); the two R-04 trial cases were added in `1150b35` and **have never run**; the image has not been rebuilt |
| AC14-12 Evidence file and report ending READY | **Not met** | No `phase14_lab.json`; this report ends NOT READY |

## 4. Tests actually run (2026-11-20, HEAD `e1032c7`, D-150 form, 0 blocked opens)

Phase 14 test cases, identical outcomes in `.venv` and `.venv-ml`:

| Module | Cases | Result |
|---|---|---|
| `tests/unit/test_remediation_safety_guard.py` | 17 | 17 passed |
| `tests/unit/test_remediation_deploy.py` (egress script, fake `iptables`) | 2 | 2 passed |
| `tests/unit/test_remediation_extension.py` | 5 | 5 passed |
| `tests/unit/test_reaudit_fixes.py`: R-04 (2), R-05 (3), R-06 (3), R-07 (4) | 12 | 12 passed |
| `tests/integration/test_router_isolation.py::test_dashboard_and_safety_guard_keep_their_boundaries` | 1 | passed |

Whole suites: `.venv` 1,803 passed, 55 skipped, 0 failed; `.venv-ml` 1,921 passed, 1 skipped, 0 failed.

**Not run, and why:**
- the extension `twisted.trial` suites: Twisted is not installed locally; they run inside `docker compose build cowrie`;
- every lab test L14-1 to L14-8: these need sudo and Kali.

**Host state observed (read-only):**
- `cdp-firewall-executor.service` is inactive and `/run/cdp-firewall/executor.sock` is absent;
- `cdp-cowrie-egress.service` is inactive;
- `ipset` is not installed;
- the only non-loopback listener is `10.77.10.10:2222`;
- `.env` lacks `CDP_GUARD_TOKEN`, `GUARD_API_TOKEN`, `GUARD_MODE` and `FIREWALL_EXECUTOR_GID` (key names checked; no values read).

## 5. Open defects

| ID | Defect | Effect on Phase 14 | Owner of the fix |
|---|---|---|---|
| R-09 | A report can freeze an incomplete containment outcome | Violates step 6 ordering | Claude, after approval; touches `ai_core/reports/`, so a D-150 re-base decision is needed |
| R-11 | Blocks are lost on reboot | Violates step 8 and T13 | Claude, after approval (executor restore plus `reboot_check.sh` check) |
| R-13 | The connection-flood trigger can fire on brute force | Contradicts D-185 | The owner decides the behaviour; Claude implements it and records a dated decision |
| A-02 | An unidentified container on `control_plane` and an undeclared bridge `172.19.0.0/16` | Unknown process near Cowrie's control endpoint | The owner identifies it (`sudo docker ps -a`, `sudo docker network ls`) |

## 6. Deviations from the playbook (recorded)

1. **Who calls the executor:** the Safety Guard, not the controller (D-175). The controller has no firewall access.
2. **No FastAPI:** standard-library services (D-061).
3. **Triggers:** explicit hard rules only (D-185); no risk-score threshold.

## 7. What remains

| # | Task | Responsible |
|---|---|---|
| 1 | Approve the specification; decide R-13 | Owner |
| 2 | Fix R-09 and R-11 (and R-13 once decided), with tests; D-150 regression; commit on approval; re-base decision | Claude |
| 3 | Add the missing `.env` keys; install the egress rule and the executor; build the images; start in `detect` | Owner (sudo); Claude checks the pasted outputs |
| 4 | Run lab tests L14-1 to L14-8 and send outputs | Owner |
| 5 | Evidence JSON; update this report; verdict | Claude |
| 6 | Approve the commit; push | Owner |

The step-by-step commands are in `audit/CDP_PHASES_12_13A_14_15_COMPLETION_GUIDE.pdf`.

## 8. Decision

**NOT READY.** The Phase 14 code exists and its 37 Phase 14 test cases pass in both environments, but:
- AC14-1, AC14-7 and AC14-8 fail on known defects (R-13, R-11, R-09);
- the live criteria AC14-2 to AC14-6 and AC14-9 have no evidence, because nothing has been installed or run on the
  VM;
- the two R-04 extension trial cases have never been executed.
