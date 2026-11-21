# Phase 20 Specification — Final Documentation, Demo and Handover

**Project:** Autonomous Cyber Deception Platform Using Reinforcement Learning for Adaptive Honeynet Orchestration
**Phase:** 20
**Branch:** a release branch from the approved project head
**Status:** Specification only, written 2026-11-20. Phase 20 has not started. Existing pieces: `README.md` and
`docs/RUNBOOK.md` (both from `c509b03`), the architecture and decision documents, phase reports and evidence, and
sanitized fixtures. There are no thesis chapters, screenshots, demo recording or Git release tag in the repository.
The playbook makes Phase 20 depend on Phase 19, whose path is the owner's decision.

> **Revision 2026-11-21 (reconstruction, D-211–D-232). Specification only: executing Phase 20 is NOT authorized until the owner says so (D-212).** The thesis and handover must describe the RL-driven adaptive honeypot as built: the live learning loop, the deception actions and their observed effects, the observation and the outcome reward. They must also describe the history honestly: the 144-state offline design, 13A NOT READY, 13B closed NOT READY. §4's honesty rules are rewritten accordingly.

---

## 1. Objective

Make the final thesis and handover materials match what the system actually does. A supervisor must be able to follow
the runbook to deploy and demonstrate the project, and every reported claim must be tied to test evidence.

## 2. Mandatory preconditions

1. The owner explicitly authorizes Phase 20 (D-212). Phase 18 is complete, and Phase 19 is complete or formally replaced by an owner decision. Without them, the thesis
   can describe implementation and offline results only, and must say so.
2. The documentation drift is corrected (R-16; audit observations A-03 and A-04):
   - the deployment status in the README;
   - Phase 13A "in progress" changed to complete / NOT READY;
   - Ubuntu 26.04 and BIOS recorded;
   - the actual NIC mapping recorded;
   - the RUNBOOK §6 test command switched to the D-150 form.

## 3. Scope (playbook steps)

| Step | Deliverable | Who |
|---|---|---|
| 1 | Update thesis chapters 1–3: remove multi-protocol claims (only Cowrie SSH exists, D-001); update scope, aims, use cases, state and action definitions, thresholds, diagrams, methodology, experiment matrix | Owner and team write; Claude can draft text and check every claim against the repository on request |
| 2 | Implementation chapter: Dockerfile and Compose, event schema, classifier interface and fallback, the adaptive loop (decision points, `cdp-adaptive-state-v1`, `cdp-adaptive-reward-v1`, online masked Q-learning, modes, checkpoints), the deception actions and Cowrie extension v3, controller and permitted-action policy, the Safety Guard and firewall boundary, personas and simulator, dashboard and reports | Claude drafts from the code and decisions; the owner edits and owns it |
| 3 | Deployment runbook: exact commands, VM IP plan, versions, start and stop, log paths, test accounts (no passwords in Git), recovery | Claude completes `docs/RUNBOOK.md` after approval; the owner verifies it on a clean VM |
| 4 | Screenshots: live dashboard, RL decision timeline with reward components, the agent's learning curve, a before/after transcript of a deception action, controller result, containment event, STIX validation, PDF output | Owner captures them on the VM and analyst VM |
| 5 | A 5–8 minute controlled demo from a new Cowrie session to the report, plus a recorded backup | Owner records; Claude writes the demo script |
| 6 | Reproducible Git release tag; sanitized logs and test results; no real credentials, secrets or unnecessary personal data | Claude prepares the release notes and runs a secrets scan (read-only); the owner creates and pushes the tag (GitHub credentials) |

## 4. Honesty rules for every claim

- State only what the evidence shows, with its label: [IMPL] (implemented and tested), [SIM] (simulator, declared persona population) or [LAB] (real Cowrie in the isolated lab, against project personas or owner sessions). Nothing is evidence about real-world attackers.
- "The agent controls live behaviour" may be claimed only after Phase 15 v2 L15-3/L15-4 and Phase 18 AC18-1. "The agent learns" only with the Phase 13C learning-curve criterion. "The agent outperforms a baseline" only from the pre-registered Phase 19 result, whatever its direction.
- The history stays as it happened: the earlier offline 144-state design tied the RB-2 rule exactly (Phase 13A NOT READY), and the reward-only revision found no headroom (Phase 13B closed NOT READY). The project was then reconstructed (2026-11-21).
- Simulation results are labelled as simulation results; a simulator result never stands in for a lab result.
- Prefix metrics: five commands is not supported; the checkpoint is 15 commands (D-072); full-session labels are never
  prefix ground truth.
- Anything not run live is stated as not run live.

## 5. Out of scope

New features, and re-running experiments to change results.

## 6. Acceptance criteria (READY requires all)

1. **AC20-1:** A supervisor follows the runbook on a clean VM and deploys and demonstrates the system. The owner runs
   this check and records the result.
2. **AC20-2:** Every claim in the final document maps to a file, test or evidence entry. Claude produces the claim map;
   the owner confirms it.
3. **AC20-3:** All six playbook deliverables exist.
4. **AC20-4:** A secrets scan of the release finds no credentials; fixtures stay sanitized (an existing test).
5. **AC20-5:** A tagged release reproduces the documented versions (README version matrix).

## 7. Implementation process

1. **Stage 0:** the owner authorizes Phase 20 and confirms the Phase 19 outcome or replacement.
2. **Stage 1:** Claude corrects the docs and drafts the implementation chapter and the demo script, after approval.
3. **Stage 2:** the owner captures screenshots, records the demo and runs the clean-VM check.
4. **Stage 3:** Claude builds the claim map and the release notes.
5. **Stage 4:** the owner tags and pushes.
