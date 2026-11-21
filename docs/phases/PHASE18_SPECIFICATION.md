# Phase 18 Specification — Integrate the Complete Vertical Slice

**Project:** Autonomous Cyber Deception Platform Using Reinforcement Learning for Adaptive Honeynet Orchestration
**Phase:** 18
**Branch:** a new branch from the approved project head after Phases 14–17 are complete or formally accepted
**Status:** Specification only, written 2026-11-20. Phase 18 has **not been executed**. The only end-to-end checks
are in-process tests (`tests/integration/test_remediation_live_slice.py`, 4 tests) and the offline
`ai_core.service --once` run reported on 2026-11-19. Neither crosses real container or VM boundaries.

> **Revision 2026-11-21 (reconstruction, D-211–D-232). Specification only: executing Phase 18 is NOT authorized until the owner says so (D-212).** The vertical slice now includes the learning loop. Step 4 must show, for a live session: the agent observes, selects from the permitted set, and the controller applies; Cowrie's output changes according to the profile, with matching `cdp.deception.*` events; and in `act-learn` a reward follows and the Q-table updates. Step 8 must show that the Q-table and its checkpoints survive a reboot. Preconditions now include Phases 11 v2, 12 v2, 13 v2, 15 v2 and 13C (READY or formally accepted). The acceptance matrix gains T16–T22 (playbook v2.0).

---

## 1. Objective

Prove the adaptive loop works across real container and process boundaries, on the Ubuntu VM with the Kali VM, before any
comparative evaluation (Phase 19). The loop: attacker → telemetry → observation → agent decision → controller → changed Cowrie behaviour → reaction → reward → learning. Phase 18 is mainly an execution and evidence phase. Its subject is the deployed
system, not new code.

## 2. Mandatory preconditions

1. The owner explicitly authorizes Phase 18 execution (D-212).
2. Phases 11 v2, 12 v2, 13 v2, 13C, 14 and 15 v2 are READY. Phases 16 and 17 are READY, or their state is formally accepted by a dated decision.
2. All images are built from a committed, clean tree with `sudo -E deploy/build.sh [--ml]`; build logs are kept.
3. The egress rule and the firewall executor are installed (Phase 14).
4. The running containers are identified (audit A-02).
5. The D-150 test form is used for any test run.

## 3. Scope (playbook steps)

| Step | Activity | Evidence |
|---|---|---|
| 1 | `sudo docker compose up -d --build` (or the build script, then `up`); health and logs of every service | `compose ps`, the health endpoints, logs |
| 2 | New controlled SSH session from Kali; raw event, then normalized row, then command count, then prediction at the checkpoint | API outputs and database queries (read-only) |
| 3 | Fallback after hiding the model in a **test build** (never delete the only checkpoint); restore; prove recovery | Classification `method`, `status`, reason codes |
| 4 | Valid `cdp-adaptive-state-v1` state; action selected from the permitted set; controller validation, application and read-back; the session's output changes as the profile specifies; `cdp.deception.*` events; in `act-learn`, a transition with reward components and a Q-table update; another concurrent session unaffected | Decision, transition and action-result rows; before and after transcripts; Q-table SHA-256 before and after |
| 5 | Containment rule with the designated lab source IP: guard overrides pending actions, disconnect, firewall block, record | Guard record, ipset and DOCKER-USER counters, a failed reconnect |
| 6 | Another session closed normally: reported with no block; false-positive check; unrelated services healthy | Report files, containment table |
| 7 | Dashboard updates, timeline, fallback versus DistilBERT, matching STIX/PDF downloads | Screenshots |
| 8 | Reboot Ubuntu: restart policies, data, model, adaptive Q-table and checkpoints (same SHA-256; learning resumes), firewall set restoration, reporting state | `sudo deploy/reboot_check.sh` output |

Plus the playbook acceptance matrix T01–T22 (v2.0: T09 per profile, T16 learning update, T17 masking and permitted policy, T18 no outbound connection from any profile, T19 checkpoint and rollback, T20 mode semantics, T21 contained session gets no decision, T22 action-to-effect latency recorded), run live wherever the earlier phases only proved them offline.

## 4. Out of scope

- Comparative experiments (Phase 19).
- New features.
- Changes to the model, the reward or the policy.

Defects found are logged and fixed under their own phase, with approval.

## 5. Responsibilities

| Work | Claude | Owner |
|---|---|---|
| Write the run sheet: commands, expected results, what to capture | Yes | Reviews |
| Read-only evidence helpers (for example a script that summarizes API outputs into a pass/fail JSON) | Implements after approval | Approves |
| Builds, starts, Kali sessions, model-hiding test build, containment test, reboot, screenshots | — | Runs them (sudo, VM and Kali access) |
| Analysis of outputs, evidence JSON, `PHASE18_REPORT.md`, defect list | Yes | Reviews; approves the commit; pushes |

## 6. Acceptance criteria (playbook gate; READY requires all)

1. **AC18-1:** One fully traced test session completes end-to-end (steps 2, 4, 6, 7), including at least one applied deception action with its observed effect and, in `act-learn`, the resulting Q update.
2. **AC18-2:** One contained test session completes end-to-end (step 5), with block and disconnect verified separately.
3. **AC18-3:** Fallback and recovery are shown live (step 3).
4. **AC18-4:** A system restart preserves the expected data, and the firewall state is restored or explicitly marked
   missing (step 8, T13).
5. **AC18-5:** T01–T22 each have live evidence or a recorded reason why the offline evidence stands.
6. **AC18-6:** Logs show no unexplained stage failures.
7. **AC18-7:** Evidence `docs/phases/evidence/phase18_*.json` (pass/fail, no secrets, no raw credentials) and a report
   ending in READY.

## 7. Implementation process

1. **Stage 0:** preconditions confirmed; run sheet approved.
2. **Stage 1:** owner runs steps 1–8 in one announced lab window; captures outputs.
3. **Stage 2:** Claude analyses them, writes the evidence and the report, and lists defects.
4. **Stage 3:** defects are fixed under their phases; failed steps are re-run.
5. **Stage 4:** commit on approval.
