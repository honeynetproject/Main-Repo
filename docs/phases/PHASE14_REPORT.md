# Phase 14 Report — Independent Safety Guard and Ubuntu VM Firewall Execution

**Date:** 2026-11-23 (first assessment 2026-11-20) · **Branch:** `rl-adaptive-reconstruction` (integrated 2026-11-23; Phase 14 commits `c9ead18` to `f73eff9`, via `phase15-v2-live-loop`); not pushed · **Decision: READY** (D-296; checkup §13)
**Governing documents:** `docs/phases/PHASE14_SPECIFICATION.md`; playbook Phase 14; `DECISIONS.md` D-032 to D-036, D-175, D-177, D-185, D-187, D-189 to D-191 and D-290 to D-296.

Section 0 is the current state. Sections 1 to 13 are dated snapshots, kept as written (only their superseded verdict headings are marked) as the record of how Phase 14 got here. Their verdicts (NOT READY, then BLOCKED) are superseded. The decision register and the owner guides cite them by number.

---

## 0. Current status (2026-11-23): READY

### 0.1 Summary

Phase 14 delivers the containment path that the learning agent cannot influence (D-175, D-225):
- the **Safety Guard**, an independent follower of Cowrie's log with configured triggers only (D-185);
- the **firewall executor** on the VM, with fixed operations, refusals for protected and invalid targets, persistence, and restore at start;
- the extension's **guard-only disconnect**;
- the controller's **refusal for contained sessions**.

All of it is implemented and tested [IMPL]. Its live behaviour was verified in the lab from Kali [LAB]: OT-10, L14-1 to L14-8, all PASS. The three defects found on 2026-11-20 are fixed: R-13 (D-290), R-11 (D-291) and R-09 (D-292). The open observation A-02 is resolved (OT-06, D-296). All twelve acceptance criteria of the specification's §10 are met.

Consequence: Kali-originated live act-learn runs (Phase 13C) no longer wait on Phase 14 (D-225).

### 0.2 Acceptance criteria (specification §10)

The detailed evidence for each row is in §12.2.

| AC | Status | Proven by |
|---|---|---|
| AC14-1 triggers only from configuration; brute force per a decision | Met | D-290 (owner, OT-15 (a)); tests |
| AC14-2 guard independent; contains while ai-core runs on the rule fallback | Met | Test; lab: containment with the standard-library ai-core image |
| AC14-3 executor fixed operations and refusals | Met | Tests plus L14-1 |
| AC14-4 T10 live | Met | L14-3. The controller's refusal is accepted on tests (D-295) |
| AC14-5 T11 live | Met | L14-4; its report also says `failed` |
| AC14-6 catch-up and unblock | Met | L14-5, L14-6 |
| AC14-7 blocks survive a reboot | Met | L14-7 |
| AC14-8 report shows the final outcome | Met | Reports of all verified containments [LAB]; the D-292 delay [IMPL] |
| AC14-9 unreachable from Kali | Met | L14-8 |
| AC14-10 no privileged container, Docker socket or NET_ADMIN | Met | `compose.yaml` (configuration) |
| AC14-11 D-150 suites and extension trials | Met | §0.5; trials 53/53 in the `c9ead18` build |
| AC14-12 evidence and READY report | Met | `docs/phases/evidence/phase14_lab.json`; this report |

### 0.3 Lab results (OT-10) [LAB]

Recorded by `scripts/phase14/lab_checks.py` in `docs/phases/evidence/phase14_lab.json`. Times are UTC, 2026-11-22.

| Check | Result | Run | Evidence |
|---|---|---|---|
| `setup` | PASS | 3, 15:34 | `detect` mode; five services running; executor healthy and empty |
| L14-1 executor refusals | PASS | 3, 15:34 (also run 2) | `protected_address` ×2, `outside_attacker_networks`, `invalid_ip`; audited |
| L14-2 detect mode | PASS | 3, 15:36 | Guard record 4: T-PF, detect, `skipped`; nothing blocked |
| L14-3 enforce mode (T10) | PASS | 3, 15:38 | Record 5: block and disconnect `verified`; Kali in the set; 62 packets dropped; the reconnect timed out |
| L14-4 failure reported (T11) | PASS | 3, 15:39 | Executor stopped; record 6: block `failed`, `verified` 0; the executor came back |
| L14-5 historical catch-up | PASS | 3, 15:40 | No new record after the guard's restart; nothing blocked |
| L14-6 unblock | PASS | 3, 15:42 | Nothing blocked; the reconnect reached the password prompt; audited |
| L14-7 reboot with an active block | PASS | redo, 18:53 | Record 8 at `l14-7-before`; reboot `9673e2bd` → `8fd98349`; `T13: PASS`; block restored, nothing missing |
| L14-8 boundary (T15) | PASS | 3, 17:53 | Only 2222 open from Kali |
| `finish` | PASS | redo, 18:54 | Back to `detect`; nothing blocked |

Run 3's first `l14-7-after` hung, because sudo-rs stopped a `docker compose exec -T` that read the terminal (§10.2). The helper was fixed (D-294), and the redo passed (§11).

### 0.4 What changed in Phase 14 [IMPL]

| Decision | Change |
|---|---|
| D-290 (R-13) | T-CF counts authenticated connections only; brute force never triggers it |
| D-291 (R-11) | The executor persists blocks, restores them at start, and reports `persisted` and `missing`; `reboot_check.sh` fails on a missing block |
| D-292 (R-09) | A closed session is finalized only after a 15 s grace period, and once the guard has no pending status (300 s cap) |
| D-293 | OT-10 rewritten; the lab helper `scripts/phase14/lab_checks.py`; no `nc -U`; the `ssh -W` trigger |
| D-294 | The helper never lets a captured command touch the terminal (`sudo -v`, then `sudo -n` with stdin `/dev/null`); `reboot_check.sh` output is live; `l14-8` and `finish` are gated on L14-7; every `reboot_check.sh` check is bounded |
| D-295 (owner) | The controller's `session_contained` refusal is accepted on its R-06 tests: it cannot be exercised live |
| D-296 | A-02 resolved by OT-06; verdict READY |

### 0.5 Tests actually run

- **D-150 regression of the final tree** (`scripts/regression_v2.py`, both venvs):

  | Suite | Passed | Skipped | Failed | Blocked opens |
  |---|---|---|---|---|
  | `.venv` | 2307 | 55 | 0 | 0 |
  | `.venv-ml` | 2425 | 1 (Streamlit) | 0 | 0 |

  The tool reports `ok`, and the D-227 control passes. Details are in §12.3.
- **The 76 Phase 14 cases**, inside that regression:
  - `test_remediation_safety_guard.py`: 18;
  - `test_phase14_fixes.py`: 9;
  - `test_phase14_lab_checks.py`: 29;
  - `test_remediation_deploy.py`: 2;
  - `test_remediation_extension.py`: 5;
  - `test_reaudit_fixes.py` R-04 to R-07: 12;
  - one isolation test.
- **Extension trial suites:** 53/53 in the image build at `c9ead18`.
- **Checkup on the integrated tree** (`153dba8`, with Phase 13C and reward v2; 2026-11-23, §13):
  - the D-150 regression is `ok`: `.venv` 2382 passed / 55 skipped, `.venv-ml` 2500 passed / 1 skipped, 0 failed, 0 blocked opens;
  - all Phase 14 modules pass in both venvs.

### 0.6 Observations and what remains

**Observations, outside the Phase 14 criteria (§12.1):**
- The non-deception containers (ai-core, dashboard, controller, guard) have a route out through the VM's NAT; only Cowrie's egress is dropped (D-177). Restricting it would be a separate compose decision.
- The dashboard container runs an image its tag no longer points to (Phase 16, not authorized).

**What remains:**
- **Owner:** push `rl-adaptive-reconstruction` (the VM has no GitHub credentials). The main checkout's `phase15-v2-live-loop` is one commit behind it (this report update); fast-forward it with `git merge --ff-only rl-adaptive-reconstruction`.
- **Before any act-learn run (not a Phase 14 matter):** rebuild the images. The running ai-core was built at `c9ead18` and still has reward v1; the branch now has reward v2 (D-319).

---

## History: dated snapshots (superseded by section 0)

> **Note (2026-11-21):** this assessment of the Phase 14 code at `e1032c7` remains valid; the 2026-11-21 reconstruction (D-211–D-232, `docs/RECONSTRUCTION_PLAN.md`) does not change Phase 14's scope. Live verification of Phase 14 is now also a precondition for Kali-originated live learning runs (Phase 13C). Nothing below was changed. (On 2026-11-22, the headings of the superseded verdicts were marked as such; their text is unchanged.)

**Original header (2026-11-20).** **Date:** 2026-11-20 · **Branch:** `audit-remediation-2026-11-19` at `e1032c7` (clean tree; nothing pushed after `512b53d`/`52cfbea`) · **Decision: NOT READY** (superseded).

**How the first assessment was produced.** The Phase 14 code was written during the audit remediation (`c509b03`) and the
re-audit fixes (`1150b35`), before a Phase 14 specification existed, so this report was written afterwards. Sources:
- the code at `e1032c7`;
- the D-150 test runs of 2026-11-20;
- the remediation report (`docs/phases/AUDIT_REMEDIATION_REPORT.md`);
- read-only host checks (no sudo).

Nothing was deployed, built, installed or started for that assessment, and no project file other than this report and
the new specifications was written.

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

## 8. Decision (2026-11-20; superseded by section 0)

**NOT READY.** The Phase 14 code exists and its 37 Phase 14 test cases pass in both environments, but:
- AC14-1, AC14-7 and AC14-8 fail on known defects (R-13, R-11, R-09);
- the live criteria AC14-2 to AC14-6 and AC14-9 have no evidence, because nothing has been installed or run on the
  VM;
- the two R-04 extension trial cases have never been executed.

---

## 9. Update 2026-11-22: fixes and the first lab runs (D-290 to D-293)

This section supersedes §7 and §8. The earlier sections stay as the 2026-11-20 assessment.

**Owner steps done** (2026-11-22): OT-03 (tokens), OT-04 (the egress drop: verify PASS, the rule has dropped 5 packets), OT-05 (the executor: health ok, `FIREWALL_EXECUTOR_GID=972`), and the images built from `b875c10` (the extension's trial suites, **53/53**, passed in the build at 12:12 UTC, so the R-04 trial cases have now run).

### 9.1 Defects fixed in code [IMPL]

| ID | Fix | Decision | Tests |
|---|---|---|---|
| R-13 | T-CF counts only authenticated connections; brute force never triggers | D-290 (owner: OT-15 (a)) | `test_connection_flood_triggers_only_above_the_threshold`, `test_brute_force_never_triggers_the_connection_flood` |
| R-11 | The executor persists blocks and restores them at start; `health` reports `persisted` and `missing`; `reboot_check.sh` fails on a missing block | D-291 | `tests/unit/test_phase14_fixes.py` (7) |
| R-09 | The live loop finalizes a closed session only 15 s after its close and once the guard has no pending status (finalized regardless after 300 s); `ai_core/reports/` untouched | D-292 (owner: "Delay finalization") | `tests/unit/test_phase14_fixes.py` (2) |

Also fixed:
- **The guard's start-up crash:** its state directory was root-owned (D-289; OT-11 step a and RUNBOOK §4).
- **The executor commands in the guides:** `nc -U` is refused by AppArmor (D-293).
- **The OT-10 trigger:** `ssh -W` replaces `ssh -N -L` (D-293).
- **The helper OT-10 promised:** `scripts/phase14/lab_checks.py` now exists (D-293).

### 9.2 Lab results so far [LAB]

| Check | Result | Evidence |
|---|---|---|
| L14-1 executor refusals | **PASS** (run 2) | `protected_address` ×2, `outside_attacker_networks`, `invalid_ip` |
| L14-2 detect mode | **PASS** (run 2) | Guard record 1, 14:43:28 UTC: T-PF, detect, block and disconnect `skipped`; Cowrie logged the forward request; nothing blocked |
| L14-3 enforce mode (T10) | **PASS** (run 2) | Guard record 3, 14:49:46 UTC: enforce, block `verified`, disconnect `verified`, `verified` 1; 10.77.10.20 in `cdp_blocked`; the executor's DROP rule counted 20 packets; the reconnect from Kali timed out |
| L14-4 failure reported (T11) | not yet valid | Run 2 could not trigger it: Kali stayed blocked |
| L14-5 historical catch-up | not yet valid | Run 2: no new record after the restart, but Kali was still blocked |
| L14-6 unblock | not yet valid | Run 2: Kali was never unblocked |
| L14-7 reboot with an active block | not yet valid | Run 1: `T13: PASS` with no block. Run 2: the reboot was inhibited. R-11 was not implemented at the time |
| L14-8 boundary | covered by Phase 15's L15-7 for the same ports (only 2222 open, 13:04 UTC); run 2's scan ran while Kali was blocked | `phase15v2_lab.json` |

### 9.3 Still open

- **OT-10 run 3** with the helper, after the fixes are committed, the executor re-installed and the images rebuilt. Expected order: `setup`, `l14-1` … `l14-7-before`, the reboot, `l14-7-after`, `l14-8`, `finish`.
- **A-02** (an unidentified container on `control_plane` and an undeclared `172.19.0.0/16` bridge): the owner's inventory OT-06. The bridge `br-ee309d8d5b3c` (172.19.0.1/16) still exists on the VM as of 2026-11-22.
- *(done)* The D-150 regression of this change set (`scripts/regression_v2.py`): `.venv` 2289 passed, 55 skipped; `.venv-ml` 2407 passed, 1 skipped; 0 failures, 0 blocked opens; the D-227 control passes.

### 9.4 Verdict (superseded by section 0)

**BLOCKED.** The three code defects are fixed and tested, and L14-1 to L14-3 passed in the lab. AC14-4 (T11), AC14-6, AC14-7 and AC14-9 need OT-10 run 3, and A-02 needs OT-06; both are owner steps. After run 3, Claude writes `docs/phases/evidence/phase14_lab.json`'s analysis into this report and gives the final verdict.

---

## 10. Update 2026-11-22: OT-10 run 3 and the after-reboot hang (D-294)

This section supersedes §9.2 to §9.4. Sources:
- `docs/phases/evidence/phase14_lab.json`, written by the helper at `c9ead18` and copied unchanged from the main checkout into this commit;
- the executor's audit log `/var/log/cdp-firewall/executor.jsonl` (world-readable);
- `journalctl --list-boots`;
- a read-only look at the processes still running from run 3 (no sudo, nothing signalled).

### 10.1 Run 3 results [LAB]

| Check | Result | Evidence (times UTC) |
|---|---|---|
| `setup` | **PASS** 15:34:41 | Kali unblocked (still blocked from earlier); `GUARD_MODE=detect`; five services running; executor healthy, nothing blocked or persisted |
| L14-1 executor refusals | **PASS** 15:34:58 | `protected_address` ×2, `outside_attacker_networks`, `invalid_ip`; all four refusals are in the audit log |
| L14-2 detect mode | **PASS** 15:36:47 | Guard record 4 (15:36:18): T-PF, detect, block and disconnect `skipped`; Cowrie logged one forward request; nothing blocked |
| L14-3 enforce mode (T10) | **PASS** 15:38:40 | Record 5 (15:38:11): enforce, block and disconnect `verified`, `verified` 1; Kali in `cdp_blocked`; the DROP rule counted 62 packets; the reconnect from Kali timed out |
| L14-4 failure reported (T11) | **PASS** 15:39:59 | Kali unblocked first; executor stopped; record 6 (15:39:38): block `failed`, `verified` 0; the executor came back healthy |
| L14-5 historical catch-up | **PASS** 15:40:45 | No new record after the guard's restart; nothing blocked |
| L14-6 unblock | **PASS** 15:42:39 | Nothing blocked; the reconnect from Kali reached the password prompt; the unblock is audited |
| `l14-7-before` | **PASS** 15:45:23 | Record 7 (15:45:06): enforce, `verified`; Kali blocked and persisted (`persisted` 1); boot ID `83696a51` |
| L14-7 reboot with an active block | **not recorded** | The helper hung in `reboot_check.sh` twice (17:50:58 and 17:51:51) and never wrote a result (§10.2) |
| L14-8 boundary (T15) | **PASS** 17:53:53 | Kali unblocked; the owner answered that only 2222 was open |
| `finish` | **PASS** 17:54:29 | `GUARD_MODE=detect`; nothing blocked |

**R-11 at the executor level [LAB], which is not the L14-7 check:**
- The VM booted twice after `l14-7-before`: boot `60ef7554` (15:47:43 to 15:56:32) and boot `9673e2bd` (from 15:59:22).
- At each start the executor audited `restore` → `restored ['10.77.10.20'], missing []` (15:47:59 and 15:59:35).
- At 17:50:58 and 17:51:51 it still reported `blocked` 1, `persisted` 1, `missing` [].

So the block survived both reboots. But L14-7 also requires `reboot_check.sh` to end `T13: PASS`. Its API, database and store checks never ran, so L14-7 stays open.

### 10.2 Why `l14-7-after` hung [LAB]

**What the audit log shows.** A complete `reboot_check.sh` asks the executor for `health` three times: the "firewall executor healthy" check, the R-11 check (`firewall_blocks_check.py`) and the closing summary. The log shows two pairs of calls 40 ms apart, at 17:50:58 and 17:51:51, and no third call. So each run stopped after its fifth check, in the next one: `ai-core API healthy`, the first `docker compose exec -T`.

**What the processes show.** The second run was still alive at 18:10 UTC:
- helper `27082` → sudo-rs `27086` → sudo-rs monitor `27098`, which leads a new session on a new pty (`pts/0`) → `sh reboot_check.sh` `27099` → `docker compose … exec -T ai-core …` `27144` and its plugin `27163`;
- both Docker processes are in state `T` (stopped by a job-control signal), with SIGCHLD and SIGWINCH pending. They were stopped together;
- `sh` is sleeping in `wait`;
- the owner's terminal (`pts/2`) is in raw mode (`-isig -icanon -echo`).

The owner closed that tab at about 18:25 UTC. All six processes ended, the evidence file stayed byte-identical (nothing was recorded) and the audit log gained no entry.

**Mechanism:**
1. The helper captured stdout and stderr but left stdin on the owner's terminal.
2. Ubuntu's sudo here is sudo-rs 0.2.13. Because its output was a pipe, it ran the script in its own pty, in the background.
3. `docker compose exec -T` turns off only the TTY; it still attaches stdin. It was the first command in the script to read stdin. A background process reading its terminal makes the kernel stop its whole process group (SIGTTIN).
4. sudo-rs then gave the command the foreground and put the owner's terminal into raw mode, but resumed only `sh`. The Docker processes stayed stopped, and `sh` waits for them forever. With the output captured, nothing appeared.
5. With the owner's terminal raw, keystrokes went into the pty, whose echo is shown on the owner's terminal. That is why the typed password was visible.

**Ruled out:**
- the sqlite read: it comes after the three exec checks, so it was never reached, and Python's 5 s busy timeout bounds it anyway;
- a slow Docker daemon: the processes are stopped, not waiting.

**Reproduced in a test:** `test_reboot_check_is_not_stopped_when_run_in_the_background_of_a_terminal` runs the script in its own process group behind a real pty, with fake `docker`, `systemctl` and `python3`.
- The `c9ead18` script prints the same five `PASS` lines and is then `STOPPED SIGTTIN`.
- The fixed script exits 0 with `T13: PASS`.

### 10.3 Changes (D-294) [IMPL]

| File | Change |
|---|---|
| `scripts/phase14/lab_checks.py` | **sudo:** every step starts with an uncaptured `sudo -v` and a captured `sudo -n true` probe; if either fails, nothing runs and nothing is recorded. Captured calls use `sudo -n` and `/dev/null` as stdin. After each question to the owner, `sudo -v` runs again in the open. **Progress:** long calls print a `...` line first. **Live output:** `reboot_check.sh` is shown line by line and kept in the evidence (`reboot_check`, `reboot_check_exit`), with a 300 s cap. **Pass condition:** L14-7 needs the exact line `T13: PASS`. **Gate:** `l14-8` and `finish` refuse while the latest `l14-7-before` has no later passing `l14-7-after`; `--abandon-l14-7` overrides, and the evidence records it |
| `deploy/reboot_check.sh` | Every check runs under `timeout -k 5 20` (`REBOOT_CHECK_TIMEOUT`) with stdin from `/dev/null`, and reports `FAIL <check> (no answer within 20 s)` instead of hanging. The executor socket gets a 5 s timeout and the sqlite read an explicit 5 s timeout. The summary line is bounded too. The checks themselves are unchanged |
| `docs/OWNER_TASKS.md` | OT-10: `sudo -v` before every step; L14-7 must pass before `l14-8`; the redo (step c) and the fast-forward of the main checkout (step b) |
| `tests/unit/test_phase14_lab_checks.py` | 11 → 29 cases: sudo order and failures; `-n` on every captured sudo call; progress lines; stdin of the default runner; live streaming, proved by a child that waits for its first line to be seen; the stream's cap; the exact T13 line; the gate (refusal, then pass after L14-7, abandon recorded, latest `l14-7-before` only); `reboot_check.sh` with an open stdin, behind a pty, and with a stuck `safety-guard`, `ai-core` or sqlite check |

### 10.4 Acceptance criteria after run 3

| AC | Status |
|---|---|
| AC14-3 executor refusals | Met: tests plus L14-1 |
| AC14-4 T10 | Met live: L14-3 (see the scope note below) |
| AC14-5 T11 | Met live: L14-4 |
| AC14-6 catch-up and unblock | Met live: L14-5 and L14-6 |
| AC14-7 blocks survive a reboot | **Open.** The executor restored the block at both boots, but L14-7 (`reboot_check.sh` PASS) has not run |
| AC14-9 unreachable from Kali | Met live: L14-8 |
| AC14-12 evidence and READY | Open: the evidence exists; L14-7 is missing |

**Scope note on L14-3.** The helper checks the guard record, the set, the DROP counter and the failed reconnect. It does not check two other items the specification lists for L14-3: the controller answering `rejected / session_contained` for the contained session (`37f1614de495`), and no `adaptive_decisions` row after the containment record. Claude can check both read-only from the controller store and the platform database before the final verdict.

### 10.5 Tests actually run (2026-11-22, this change set)

**D-150 regression:** `scripts/regression_v2.py --venv-root ~/projects/Main-Repo`, run in this commit's worktree.

| Suite | Passed | Skipped | Failed | Blocked opens |
|---|---|---|---|---|
| `.venv` | 2307 | 55 | 0 | 0 |
| `.venv-ml` | 2425 | 1 (Streamlit, D-181) | 0 | 0 |

- **D-227 control:** passes (tracked inputs identical to `3d2ec71`; no unexpected untracked input; model SHA-256 ok).
- **Against `c9ead18`** (2289/55 and 2407/1): each venv gains exactly the 18 new helper cases.

**Worktree caveat.** A worktree has none of the git-ignored owner data. Before the counted run, Claude linked into it, read-only:
- `models/models/RESCUED_checkpoint.pth`;
- `models/models/distilbert-base-uncased/`;
- `reports/phase13/cowrie_lab_sessions.json`;
- `data/cowrie/var/log/cowrie/`.

The paths prohibited by the D-150 data-boundary plugin (`models/models/eval`, `models/models/model_evaluation.pkl`, `models/data`, `models/prefix_out`) were not linked, so they stayed unreachable. A directory link would have resolved outside the worktree and slipped past the plugin's path check.

**Two earlier runs are not counted:**
- the first, without the links: the model hash check failed and 28 real-artifact tests skipped;
- the second, with the lab report but not the Cowrie log: `test_v5_lab_replay_predicts_every_failed_event` failed on 0 input events.

**Also run:**
- the Phase 14 modules (`test_phase14_lab_checks.py`, `test_phase14_fixes.py`, `test_remediation_deploy.py`): 40 passed in each venv;
- the two `reboot_check.sh` tests against the `c9ead18` script, as mutation checks: the open-stdin test hung until killed at 60 s, and the pty test ended `STOPPED SIGTTIN`.

**Not run:** nothing on the VM with sudo or Docker. The fixed helper and `reboot_check.sh` meet the real sudo-rs and Docker only in the owner's L14-7 redo.

### 10.6 Still open, and verdict (superseded by section 0)

- **The L14-7 redo** (OT-10 steps b and c): fast-forward the main checkout to this commit, then run `l14-7-before` (Kali trigger), `sudo systemctl reboot -i`, `sudo -v`, `l14-7-after` and `finish`. L14-8 is not repeated.
- **The two L14-3 items** in the scope note above: a read-only check by Claude.
- **A-02** (OT-06) is unchanged from §9.3.

**Verdict: BLOCKED** until the L14-7 redo (an owner step) passes. Every other L14 check passed in run 3. After the redo, Claude records it here. READY then also needs the two L14-3 items (a read-only check by Claude) and A-02 (OT-06).

---

## 11. Update 2026-11-22 (evening): the L14-7 redo passed

This section supersedes the AC14-7 and AC14-12 rows of §10.4 and the verdict in §10.6. The owner ran OT-10 steps b and c with the D-294 helper at `938ac1a`. Results are in `docs/phases/evidence/phase14_lab.json` (three new runs, copied unchanged from the main checkout) and the executor's audit log.

### 11.1 Redo results [LAB]

| Step | Result | Evidence (times UTC) |
|---|---|---|
| OT-10 step b | done | Fast-forward `c9ead18..938ac1a`; run 3's evidence `identical` to the committed copy |
| `l14-7-before` | **PASS** 18:48:53 | Guard record 8 (18:48:47): T-PF, enforce, block and disconnect `verified`, `verified` 1, session `20584e330d68`; Kali blocked; `persisted` 1; boot ID `9673e2bd` |
| Reboot | done | New boot `8fd98349` from 18:49:57; the executor audited `restore` → `restored ['10.77.10.20'], missing []` at 18:50:13 |
| **L14-7** (`l14-7-after`) | **PASS** 18:53:37 | `rebooted` true; `reboot_check.sh` printed all ten checks `PASS` live, including `firewall blocks restored (R-11)`, then `blocks: persisted=1 in_set=1 missing=none guard_verified=['10.77.10.20']` and `T13: PASS`, exit 0; Kali in the set; `health` `missing` [] |
| `finish` | **PASS** 18:54:12 | Kali unblocked (audited 18:53:51); `GUARD_MODE=detect`; nothing blocked or persisted |

**The D-294 fixes held against the real sudo-rs and Docker:**
- the steps' own `sudo -v` asked nothing after the owner's `sudo -v`;
- the progress lines appeared, and the reboot check streamed line by line and finished;
- the executor saw all three `reboot_check.sh` health calls, then the helper's own `list_blocked` and `health` (18:53:35 to 18:53:37).

With run 3, every check is now recorded `True`: `setup`, L14-1 to L14-6, `l14-7-before`, L14-7, L14-8 and `finish`. The latest `finish` comes after L14-7.

### 11.2 The two L14-3 items from §10.4 [LAB, read-only]

Read with read-only `sqlite3` connections from the guard database, the platform database and the controller store. `.env` has `ORCHESTRATOR_MODE=shadow`.

| Item (specification, L14-3 and note 2) | Finding |
|---|---|
| No `adaptive_decisions` row for a contained session after its containment record | **Holds** for all four verified enforce containments (`f02dafe874f9`, `37f1614de495`, `6a6e86d736a6`, `20584e330d68`). Two have no decision at all. `37f1614de495` and `20584e330d68` each have only their `opening` decision, made 0.3 s *before* the containment (15:38:10.848 vs 15:38:11.145; 18:48:47.353 vs 18:48:47.659), in shadow mode, `submitted` 0. Neither has a transition row |
| Other containers healthy (also listed under L14-3) | Not checked at L14-3 time by the helper. Covered by what followed: Cowrie and the guard kept working through L14-4 to L14-6 (new records, a reconnect reaching the password prompt). In the redo, all ten `reboot_check.sh` checks passed after the reboot, including the ai-core, controller and guard APIs |
| The controller answers `rejected / session_contained` for that session | **Not observable in this lab state.** In shadow mode nothing is submitted. The controller store has no request for any contained session; its last result is from OT-11 at 13:37. Even in an act mode the agent makes no decision after containment, so the controller would never be asked. This refusal (R-06, D-187) is defence in depth and is covered only by tests [IMPL]: the three R-06 cases in `tests/unit/test_reaudit_fixes.py` |

### 11.3 Acceptance criteria now

| AC | Status |
|---|---|
| AC14-3 executor refusals | Met: tests plus L14-1 |
| AC14-4 T10 | Met live: L14-3 (record 5) and again at `l14-7-before` (record 8). The controller's `session_contained` refusal is accepted on test evidence (D-295, §11.2) |
| AC14-5 T11 | Met live: L14-4 |
| AC14-6 catch-up and unblock | Met live: L14-5 and L14-6 |
| AC14-7 blocks survive a reboot | **Met live:** L14-7 (`T13: PASS`, block restored, nothing missing). The block was also restored at three earlier boots (15:47, 15:59, 18:50) |
| AC14-9 unreachable from Kali | Met live: L14-8 |
| AC14-12 evidence and report | The evidence is complete for L14-1 to L14-8. The report's verdict is below |

### 11.4 Still open, and verdict (superseded by section 0)

- **A-02 (OT-06):** the undeclared bridge `br-ee309d8d5b3c` (172.19.0.1/16) came back up after the 18:49 reboot, so Docker recreates it from a defined network. The owner's inventory (OT-06) still has to identify it and the unidentified container on `control_plane`.
- *(decided)* **The controller's `session_contained` refusal:** the owner accepted the test coverage on 2026-11-22 ("Yes, accept tests", D-295). The specification's L14-3 row carries the amendment.

**Verdict: BLOCKED.** Every lab check L14-1 to L14-8 passed [LAB], R-09, R-11 and R-13 are fixed [IMPL], and the L14-3 controller item is settled by D-295. Phase 14 waits only on OT-06 (A-02), an owner step.

---

## 12. Update 2026-11-22 (night): OT-06 closes A-02; final assessment (D-296)

This section supersedes §11.3 and §11.4.

**Sources, read-only:**
- the owner's OT-06 output (`docker ps -a`, `docker network ls`, `docker network inspect`);
- `compose.yaml`;
- `reports/build/` (the build logs);
- the generated reports in `reports/generated/` with their hashes in `reports`;
- the guard, platform and controller databases.

### 12.1 OT-06: containers and networks [LAB]

| Network (subnet) | Members (address) | Declared in `compose.yaml` |
|---|---|---|
| `control_plane` (172.28.0.0/24) | `cowrie` .10, `controller` .2, `safety-guard` .3 | Yes: subnet pinned; members `cowrie`, `controller`, `safety-guard` |
| `app_plane` (172.29.0.0/24, internal) | `ai-core` .10, `controller` .20, `safety-guard` .30 | Yes: subnet pinned; members `ai-core`, `controller`, `safety-guard` |
| `management_plane` (172.19.0.0/16, bridge `br-ee309d8d5b3c`) | `ai-core` .3, `dashboard` .2 | Yes, but **without a subnet**: Docker assigned 172.19.0.0/16 from its default pool. Members `ai-core`, `dashboard` |
| default `bridge` (172.17.0.0/16) | none | Docker default |

- `docker ps -a` lists exactly the five compose services, all up, with no stopped or foreign container.
- The `safety-guard` container runs the controller image, as `compose.yaml` specifies (`${CONTROLLER_IMAGE:-autonomous-deception/controller:dev}`).

**A-02 is resolved:**
- The "undeclared bridge" is the declared `management_plane` network, whose subnet Docker chose.
- `control_plane` now holds only its three declared members. The non-Cowrie container the 2026-11-20 audit saw there is not present; it was most likely a container from the Phase 13 controller lab, but that cannot be confirmed now.

**Observations outside the Phase 14 criteria (no action proposed here):**
- `management_plane` has no pinned subnet, and neither it nor `control_plane` is `internal`. So ai-core, the dashboard, the controller and the guard have a route out through the VM's NAT; only Cowrie's egress is dropped (D-177). No Phase 14 criterion covers egress from non-deception containers. Restricting it would be a separate compose decision, and an `internal` network cannot publish the dashboard's port.
- The dashboard container shows its image as the bare ID `45b51d08b8af`: the tag `autonomous-deception/dashboard:dev` no longer points to the image it runs. The dashboard is Phase 16 (specs only); the next `docker compose --profile application up -d` would recreate it.

### 12.2 Acceptance criteria (specification §10; READY requires all)

| AC | Status | Evidence |
|---|---|---|
| AC14-1 triggers only from configuration; brute force per a dated decision | **Met** | D-290 (owner, OT-15 (a)); `test_configuration_is_explicit_and_validated`, `test_brute_force_never_triggers_the_connection_flood` |
| AC14-2 guard independent (test); contains while ai-core runs on the rule fallback (lab) | **Met** | Test: `test_guard_is_independent_of_classifier_rl_and_controller`. Lab: the only image build before run 3 and the redo (`reports/build/build-20261122T153323Z.log`, commit `c9ead18`) used `ai_core/Dockerfile`, the standard-library image without torch, where the router can only use its rule fallback. During that time the guard contained three sessions (records 5, 7 and 8) |
| AC14-3 executor fixed operations and refusals | **Met** | Tests plus L14-1 |
| AC14-4 T10 live | **Met** | L14-3 (record 5: set membership, 62 dropped packets, failed reconnect), repeated at `l14-7-before` (record 8). The controller's refusal is accepted on tests (D-295) |
| AC14-5 T11 live | **Met** | L14-4 (record 6: block `failed`, `verified` 0). Its report also says `failed` / `verified` 0, so nothing reports success |
| AC14-6 catch-up and unblock | **Met** | L14-5, L14-6; unblocks audited |
| AC14-7 blocks survive a reboot | **Met** | L14-7 (`T13: PASS`, block restored, nothing missing); the executor also restored the block at three earlier boots |
| AC14-8 report shows the final containment outcome | **Met** | **[LAB]** The reports for all four verified containments (`f02dafe874f9`, `37f1614de495`, `6a6e86d736a6`, `20584e330d68`) carry `x_cdp_containment` with block and disconnect `verified`, `verified` 1; each STIX file matches its `reports.stix_sha256`. **[IMPL]** The three run-3 and redo sessions were finalized 82 s, 171 s and 86 s after containment: the D-292 delay |
| AC14-9 unreachable from Kali | **Met** | L14-8 (only 2222 open) |
| AC14-10 no privileged container, Docker socket or NET_ADMIN | **Met** (configuration) | `compose.yaml` has no `privileged`, `docker.sock`, `NET_ADMIN`, `cap_add` or host network or PID mode; services drop all capabilities |
| AC14-11 D-150 suites 0 failures, tool `ok`; extension trials pass in the image build | **Met** | §12.3; the trials passed 53/53 in the `c9ead18` build. `cowrie/` is unchanged since that build's `b875c10` base |
| AC14-12 evidence and report READY | **Met** | `phase14_lab.json`: a pass/fail per check plus non-secret facts (lab addresses, session IDs, statuses; no token or password); this report ends READY |

The spec's recorded conflicts (§12) are settled:
- #2: the 2026-11-21 revision note — D-212 authorizes the work;
- #5: A-02, resolved above.

### 12.3 Tests actually run (2026-11-22, the final tree of this commit)

**D-150 regression:** `scripts/regression_v2.py --venv-root ~/projects/Main-Repo`, run in this worktree with the same read-only per-file links as §10.5 (the prohibited paths stayed unreachable).

| Suite | Passed | Skipped | Failed | Blocked opens |
|---|---|---|---|---|
| `.venv` | 2307 | 55 | 0 | 0 |
| `.venv-ml` | 2425 | 1 (Streamlit, D-181) | 0 | 0 |

The tool reports `ok`, and the D-227 control passes.

The D-296 row in `DECISIONS.md` was added after this run. The permitted tests that parse `DECISIONS.md` and `OWNER_TASKS.md` were run again afterwards (D-150 form, both venvs, 0 blocked opens).

**Not run:** nothing new on the VM with sudo, Docker or Kali; the lab evidence is OT-10 and OT-06 as cited.

### 12.4 Decision

**READY.**

---

## 13. Checkup and integration 2026-11-23: READY on `rl-adaptive-reconstruction`

**Why.** On 2026-11-23 the owner asked whether Phase 14 is ready, and asked for it to be merged. By then `phase15-v2-live-loop` contained the Phase 14 commits through `f73eff9`, then the merge of `rl-adaptive-reconstruction` (Phase 13C, reward v2; `d7ddfe4`), then `153dba8` (Phase 11 v2 and 12 v2 reports). The checkup therefore ran on that integrated tree, `153dba8`.

### 13.1 Checks

| Check | Result |
|---|---|
| Phase 14 code since the build the lab verified (`c9ead18`) | Unchanged. In `safety_guard/`, `controller/`, `cowrie/`, `deploy/firewall-executor/`, `deploy/safety/`, `deploy/egress/`, `compose.yaml`, `ai_core/orchestrator/` and `ai_core/reports/`, the only change is one docstring line in `ai_core/orchestrator/pipeline.py` (the reward version's name). `deploy/reboot_check.sh` and `scripts/phase14/lab_checks.py` changed by D-294, and those are the versions the redo ran |
| Host components installed on the VM vs. the repository | Byte-identical (SHA-256): `/usr/local/lib/cdp/cdp_firewall_executor.py`, `/etc/systemd/system/cdp-firewall-executor.service`, `/usr/local/sbin/cdp-cowrie-egress`, `/etc/systemd/system/cdp-cowrie-egress.service`. Both services `active` |
| Lab evidence | `docs/phases/evidence/phase14_lab.json` is the same file in `f73eff9` and `153dba8` (SHA-256 `1b17b9693ba3a10b…`); 11 checks, all pass |
| D-150 regression of `153dba8` (`regression_v2.py`, run `20261123T121212Z`) | `ok`; D-227 control passes. `.venv` 2382 passed / 55 skipped; `.venv-ml` 2500 passed / 1 skipped (Streamlit); 0 failed, 0 blocked opens. As in §10.5, the git-ignored owner data was linked per file, read-only; the prohibited paths stayed unreachable |
| Phase 14 modules in that run | All pass in both venvs: `test_phase14_lab_checks.py` 29, `test_phase14_fixes.py` 9, `test_remediation_safety_guard.py` 18, `test_remediation_deploy.py` 2, `test_remediation_extension.py` 5, `test_reaudit_fixes.py` 20 (including its R-04 to R-07 cases) |
| Specification §4 to §7 | Containment order (§4.4): block and disconnect verified separately, the report finalized afterwards (§12.2, AC14-8). Triggers from configuration only (§4.1). Only `safety-guard` mounts `/run/cdp-firewall`, through `group_add: FIREWALL_EXECUTOR_GID` (§4.6). Pins and the banned-word and forbidden-name scans pass inside the regression (§7). §7 names `scripts/phase13a/regression.py`; new work uses `regression_v2.py` under D-227 |
| Live state (read-only) | Same boot as the L14-7 redo (`8fd98349`); `GUARD_MODE=detect`; nothing blocked or persisted since `finish` |

**Outside Phase 14:** the running images predate reward v2. The ai-core image was built at `c9ead18`, while the branch now carries `cdp-adaptive-reward-v2` (D-319) from the Phase 13C merge. No Phase 14 behaviour depends on it, but the images need rebuilding before act-learn runs.

### 13.2 Integration

- `rl-adaptive-reconstruction` was fast-forwarded from `b21c444` to `153dba8` on 2026-11-23 (10 commits: Phase 15 v2 `b875c10`, `1393db6`; Phase 14 `c9ead18` to `f73eff9`; the merge `d7ddfe4`; `153dba8`). This report update was committed on top.
- Nothing was pushed.

### 13.3 Decision

**READY.**
