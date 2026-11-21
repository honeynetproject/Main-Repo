# Reconstruction plan: the RL-driven adaptive honeypot

**Date:** 2026-11-21 · **Branch:** `rl-adaptive-reconstruction` (from `35ed780`) · **Decisions:** D-211 to D-232 (`docs/DECISIONS.md`)
**Approval:** project owner in chat, 2026-11-21. Verbatim: "I approve the proposed reconstruction direction and the objective of building a genuinely RL-driven adaptive honeypot." Phases 5–15 may be rewritten; Phases 16–20 are Markdown-only until the owner authorizes them (D-212).
**Status of this document:** the reconstruction of documentation, decisions, playbook and plan is complete. **No code has changed yet.** The code still implements the previous design until each v2 phase lands (§6).

## 1. Objective (authoritative, D-211)

A tabular Q-learning agent learns, from live interaction, which deception action to apply to each attacker's Cowrie session, and its decisions visibly change Cowrie's behaviour for that session. The loop is:
1. attacker interaction;
2. telemetry analysis;
3. an observation of the attacker's behaviour, the active deception and the attacker's reaction;
4. an agent decision;
5. controller validation and application;
6. changed Cowrie behaviour;
7. the observed reaction;
8. a reward, from which the agent learns.

RL is a functional live component, not an offline policy-comparison framework.

## 2. Why the previous design could not deliver it

| Finding | Evidence |
|---|---|
| Nothing learned live: the live pipeline decided with a frozen RB-2 rule table limited to actions {0, 1, 2, 8} | D-178; `ai_core/orchestrator/policy.py`; never deployed |
| Actions were nearly identical: stock Cowrie, stock without 15 network-command names, and six static templates; B–F never implemented | D-130; `cowrie/extension/cdpcontrol_core.py` |
| The reward decided the answer in advance: a profile–phase alignment table plus profile-only risk and overhead terms made the best policy a lookup table (RB-2) | D-119–D-121; 13A: RL − RB-2 = 0.000 at 111 grid points; the profile-aware oracle equals RB-2 |
| The state was blind: no active profile and no reaction; 8 of 144 states reachable under rules | 13A M4/M5; 13B GH: headroom needs information outside `cdp-state-v1` |
| Decisions came too late: none before the first usable classification at 15 commands | D-174; 13B diagnosis ("always one step too late") |

## 3. Classification of existing work

| Item | Verdict | Dependencies and notes |
|---|---|---|
| Phases 0–6 (lab, Docker, Cowrie, sessions) | **Keep** | — |
| Phase 7 ingestion and sessions | **Keep** | Already stores any `eventid`, so the `cdp.deception.*` events need no change |
| Phases 8–9 model contract, ClassifierRouter, rules | **Keep** | They become an observation input; the import-isolation rules stay |
| Phase 10 prefix evaluation (15-command checkpoint) | **Keep** | Governs label cadence only; it no longer gates decisions (D-222) |
| Phase 11 v1 (`ai_core/observations`, `ai_core/rl`) | **Freeze as history** | Pinned by `test_controller_pipeline.py`; basis of the 13A evidence; `cdp-behavior-v1` and `cdp-cmdtype-v1` are reused by import |
| Phase 12 v1 `cdp-reward-v1` | **Freeze as history** | Pinned; replaced for the agent by `cdp-adaptive-reward-v1` (D-223) |
| Phase 13 controller core and extension mechanism (v1/v2) | **Keep and extend** | Becomes extension v3 and bindings v2 (Phase 13 v2); the 77/77 lab evidence stays historical |
| Phase 13A (`ai_core/rl_training`, `scripts/phase13a`, bundle, evidence) | **Historical, unchanged** | NOT READY (D-209); its documents are not edited; its generic tools (streams, statistics, provenance) may be reused as code |
| Phase 13B (`scripts/phase13b`, opt-in additions, GH evidence) | **Closed NOT READY** (D-214) | `phase13b_gh.json` is kept as evidence |
| Live RB-2 path, `BOUND_ACTIONS`, D-174 gate | **Replace** (Phase 15 v2) | The RB-2 table file stays as a baseline (D-229) |
| Phase 14 Safety Guard, executor, egress drop | **Keep unchanged** | Live verification by the owner is a prerequisite for Kali-originated learning runs |
| Phase 15 APIs, controller service, tokens, networks | **Keep and extend** | Agent endpoints, request IDs, R-08, R-10 (Phase 15 v2) |
| Phases 16–17 code (`dashboard/`, `ai_core/reports/`) | **Untouched** | Re-specified only (D-212); the audit's removal proposal is not adopted (D-232) |
| Phase 10 TEST-data rule, D-150 exclusions, data-boundary hook | **Keep, mandatory** | The byte-identity control is re-scoped for new work (D-227) |

## 4. New components

1. **Action catalogue `cdp-actions-v2`** and **Cowrie extension `cdp-cowrie-ext-v3`** (`docs/DECEPTION_ACTIONS.md`): eight observable per-session deception profiles, no outbound network, the monotone-world rule, and `cdp.deception.*` telemetry.
2. **Controller v2:** bindings for all eight profiles, the permitted-action policy `deploy/policy/permitted_actions.json`, the switch limit, the delay budget.
3. **`ai_core/adaptive/`** (`docs/RL_ADAPTIVE_AGENT.md`): observation `cdp-adaptive-state-v1`, decision points, the online masked Q-learner `cdp-adaptive-agent-v1`, the transition tracker, persistence, checkpoints, rollback and bundles.
4. **Reward `cdp-adaptive-reward-v1`:** outcome-based, per decision window.
5. **Live loop** (Phase 15 v2): modes `off`, `shadow`, `act-frozen` and `act-learn`; a bounded submission queue; agent read endpoints.
6. **Persona lab** (Phase 13C): reactive personas, a live persona runner, the simulator `cdp-adaptive-sim-v1` built on the extension's behaviour core, a fidelity gate, pre-training and live learning runs.
7. **Evaluation:** a Phase 19 specification and pre-registration draft (not authorized for execution).

## 5. How the agent learns and changes the honeypot (summary; contracts are authoritative)

- **Episode:** one Cowrie session.
- **Decision points:** at login, then after every ingestion batch that adds commands.
- **Each decision:**
  1. Build the state from the session's events: stage, tempo, last reaction, deception engaged, controller-confirmed profile family, risk.
  2. Close the previous transition with the reward from what the attacker did since: novelty, deception engagement, new indicators, bounded dwell, minus switch, failure and inconsistency costs.
  3. Update Q (in `act-learn` only).
  4. Choose ε-greedily among the actions the controller permits.
  5. Submit. The controller validates the action, applies it through the extension and reads it back.
- **Effect:** Cowrie's responses for that session change, for example simulated download success, decoy files, delays or breadcrumbs. The extension logs what happened, and that log feeds the next reward.
- **Safety:**
  - no profile can reach the network;
  - the controller enforces the permitted set;
  - the independent Safety Guard can contain any session, which ends the episode;
  - the agent has no containment authority.

## 6. Phase map v2 and dependencies

```
              ┌──────────────┐
              │ R0 reconstr. │  (this document; done)
              └──────┬───────┘
     ┌───────────────┼───────────────┐
     ▼               ▼               ▼
 Phase 13 v2     Phase 11 v2     Phase 12 v2         (parallel; share the frozen action catalogue)
 ext v3 +        state, agent,   outcome reward
 controller v2   tracker, store
     │  └──────────────┬───────────────┘
     │                 ▼
     │           Phase 15 v2  live adaptive loop + APIs
     ▼                 │
 OT-08 rebuild ──► OT-09 lab per action ──► OT-10 Phase 14 live ──► OT-11 modes live
                       │                                               │
                       └──────────────► Phase 13C personas, simulator, fidelity, pre-training,
                                        live act-learn runs (needs OT-11, OT-10 for Kali traffic)
                                                       │
                                                       ▼
                         Phases 16–20 (specified; implementation only after owner authorization)
```

**Implementation order for Claude:**
1. D-227 regression entry point.
2. Phase 13 v2 stage 0 (mechanism audit, parameter freeze).
3. Phase 13 v2 stages 1–4, in parallel with Phases 11 v2 and 12 v2.
4. Phase 15 v2 stage 1.
5. Phase 13C T0/T1 (simulator side).
6. The owner's live steps.
7. Phase 13C T2/T3.
8. Phase 13C report.

## 7. Evidence labels and claims (D-226)

- **[IMPL]:** implemented and unit-tested.
- **[SIM]:** simulator under declared personas.
- **[LAB]:** real Cowrie in the isolated lab.

Nothing is claimed about real-world attackers. "The agent learns" needs the Phase 13C criterion. "The agent beats a baseline" needs the pre-registered Phase 19 result. The 13A and 13B results stay as they were reported.

## 8. Who does what

- **Claude, independently** (within D-212): all code, tests, documentation, analysis and evidence for Phases 11 v2, 12 v2, 13 v2, 13C and 15 v2, plus the Phase 14 code fixes; the simulator runs; regression runs in the D-150 form.
- **Owner:** the tasks in `docs/OWNER_TASKS.md`:
  - OT-01: commit approval and push;
  - OT-02: download approval, only if needed;
  - OT-03 to OT-07: now: `.env`, egress, executor, container inventory, database backup;
  - OT-08 to OT-11: later: Cowrie rebuild, lab checks, Phase 14 live verification, agent modes live;
  - OT-12, OT-15, OT-16: decisions now;
  - OT-13 and OT-14: later;
  - OT-17: check the playbook layout in Word now.

## 9. Every document changed by the reconstruction, and why

### 9.1 Markdown files

| File | Change | Why |
|---|---|---|
| `CLAUDE.md` | Rewritten top sections (objective, current-code status, governing documents, authorization, phase map v2, D-150 test form); constraints updated | Future sessions must follow the new objective and scope rules; the old file described RB-2 and offline RL as the design, and recommended a test command that breaks the TEST-data rule |
| `README.md` | Rewritten introduction, status box, component table with state, version matrix with target versions, D-150 test form | Described the 144-state/RB-2 system as the design |
| `docs/PROJECT_CONTEXT.md` | Overview, the §2 objective and loop, objectives list, scope, §5 RL contract, 2026-11-21 status, principles | The objective itself changed (D-211) |
| `docs/ARCHITECTURE.md` | Rewritten around the live learning loop (components, AI Core structure, lifecycle, latency, persistence, traceability); §10 records the current code and its history | The target architecture changed; the implementation status is kept apart from the target |
| `docs/DECISIONS.md` | Appended dated section D-211–D-232 plus open items OI-R1–R9; pointer notes under §4.1, §4.2, §4.3 and §5; no existing entry edited | Register procedure (§9); rows D-085, D-089 and D-150 are hash-checked by tests and left untouched |
| `docs/DECEPTION_ACTIONS.md` (new) | Action catalogue v2 and extension v3 contract: modules, mechanisms checked against the Cowrie 3.1.5 source, telemetry, consistency, policy file, verification levels | Actions must have meaningful, observable effects |
| `docs/RL_ADAPTIVE_AGENT.md` (new) | Contract for observation, decision points, permitted set, update, reward, persistence, modes, API and claims | Defines the learning agent |
| `docs/OWNER_TASKS.md` (new) | Guides OT-01 to OT-17 | Owner instruction 2026-11-21 (D-231) |
| `docs/RECONSTRUCTION_PLAN.md` (new) | This document | Record of the redirection |
| `docs/RL_OBSERVATION_QLEARNING.md`, `docs/REWARD_FUNCTION.md`, `docs/RL_TRAINING.md`, `docs/RL_RESPONSE_MODEL.md` | Status banner only ("historical, superseded by …") | Superseded for the agent; content kept as the contract of frozen code and evidence |
| `docs/CONTROLLER_ACTION_EXECUTION.md`, `docs/COWRIE_EXTENSION.md` | Forward note: v2/v3 changes are specified and the documents are revised when the code lands | Still describe the current code correctly |
| `docs/RUNBOOK.md` | Note that it operates the current code, pointer to `OWNER_TASKS.md`, D-150 test form in §6 | Avoids running the superseded design as if current; the test command broke the TEST-data rule |
| `docs/phases/PHASE11_V2_SPECIFICATION.md`, `PHASE12_V2_SPECIFICATION.md`, `PHASE13_V2_SPECIFICATION.md`, `PHASE13C_SPECIFICATION.md` (new) | Phase specifications for the adaptive core | D-213 |
| `docs/phases/PHASE11_SPECIFICATION.md`, `PHASE11_REPORT.md`, `PHASE12_SPECIFICATION.md`, `PHASE12_REPORT.md`, `PHASE13_SPECIFICATION.md`, `PHASE13_REPORT.md`, `PHASE13_COWRIE_EXTENSION_DESIGN.md` | Historical banner only; verdicts and evidence unchanged | Superseded or re-specified; history preserved |
| `docs/phases/PHASE13B_SPECIFICATION.md`, `PHASE13B_PREREGISTRATION.DRAFT.md` | Closure banner only | D-214 |
| `docs/phases/AUDIT_REMEDIATION_REPORT.md` | Note that the RB-2 live policy and the D-174 gate are superseded | D-215, D-222 |
| `docs/phases/PHASE14_SPECIFICATION.md` (untracked before) | Revision block: scope unchanged; prerequisite for live learning; independence test; R-13 constrains personas; owner guides; regression re-scope | D-225, D-227, D-232 |
| `docs/phases/PHASE14_REPORT.md` (untracked before) | Note only | Still valid |
| `docs/phases/PHASE15_SPECIFICATION.md` (untracked before) | Rewritten as Phase 15 v2 (live adaptive loop and APIs); the earlier scope is summarized in §12 | D-215, D-222 |
| `docs/phases/PHASE15_REPORT.md` (untracked before) | Historical banner | It assessed the RB-2 pipeline |
| `docs/phases/PHASE16_SPECIFICATION.md` (untracked before) | Revision block (not authorized); objective; gaps; preconditions; RL Agent and Deception Effects pages; live reward components; AC16-1 ten pages | Markdown-only update under D-212 |
| `docs/phases/PHASE17_SPECIFICATION.md` (untracked before) | Revision block; preconditions; deception record and labelling of artefacts in the content | Same |
| `docs/phases/PHASE18_SPECIFICATION.md` (untracked before) | Revision block; adaptive-loop objective; preconditions; steps 4 and 8; T01–T22; AC18-1 and AC18-5 | Same |
| `docs/phases/PHASE19_SPECIFICATION.md`, `PHASE19_PREREGISTRATION.DRAFT.md` (new) | Comparative evaluation of the adaptive agent and its draft pre-registration | Replaces the open "Phase 19 path" of D-209 with a design that tests the objective |
| `docs/phases/PHASE20_SPECIFICATION.md` (untracked before) | Revision block; implementation chapter and screenshots; honesty rules rewritten | Same |

**Not changed, deliberately:** every Phase 13A document (the pre-registration is SHA-256-pinned), all evidence JSON, the Phase 7–10 documents, `MODEL_CONTRACT.md`, `CLASSIFIER_ROUTER.md`, `CLASSIFICATION_RULES.md`, `phase0_contracts/` (v2 contract files are added with the code), and the `audit/` records. `docs/phases/evidence/phase13b_gh.json` is unchanged and is to be committed as historical evidence (D-214).

### 9.2 Playbook (`docs/Autonomous_Cyber_Deception_Full_Implementation_Playbook.docx`, v1.0 → v2.0)

The file was edited in place and its styles preserved: 338 of the 427 original body elements are byte-identical, and the XML is well-formed. Rendering was not checked on the VM (OT-17).

| Section | Change | Why |
|---|---|---|
| Cover: subtitle, scope line, guiding-rule box, version line | Adaptive loop; "Version 2.0, 21 November 2026" | New objective |
| **New:** "What changed in version 2.0" | Explanation, a "why the plan changed" box, a v1.0/v2.0 comparison table, a note on authorization and evidence labels | Traceability of the redirection |
| How to use this playbook; scope assumptions (RL bullet plus a new authorization bullet) | Online learning; no egress; Phases 16–20 authorization | D-211, D-212, D-218 |
| Target architecture at a glance (diagram) and container note | Extension v3, adaptive agent, Safety Guard container, the loop line | D-213 |
| Team roles (Members B, C, E) | Adaptive agent, personas, pre-registration | New work packages |
| Parallel workstreams | Adaptive-agent row; new extension v3 and persona lab rows | New dependencies |
| Milestone map | M7 and M8 redefined; M8A and M8B added; M12 pre-registered | New milestones |
| Phase 0 steps 2 and 4; Phase 4 step 4; Phase 6 new step 9; Phase 10 note | Versions frozen, safety-guard service, personas, classification no longer gates | Consistency |
| Part V: title, Phase 11, Phase 12 | Replaced with the adaptive observation and online agent, and the outcome reward (features table, gates, history notes) | D-216, D-221, D-223 |
| Part VI: Phase 13 | Replaced with the deception capability layer (action table, gate, history note) | D-217–D-220, D-224 |
| **New:** Phase 13C | Persona lab, simulator, fidelity gate, live learning runs, gate, 13A/13B history note | D-226 |
| Phase 14 step 6 and note | The agent's episode ends on containment; guard independence; prerequisite for learning runs | D-225 |
| Phase 15: title, purpose, dependencies, steps 1 and 2, new steps 9 and 10, gate | Live adaptive loop, agent endpoints, latency | D-215, D-222 |
| Phase 16 steps 1 and 3, note; Phase 17 steps 2 and 4, note | Agent and deception views and report content; not authorized | D-212 |
| Phase 18 dependencies, steps 4 and 8, note; Phase 19 purpose, tools, dependencies, steps 1–3, 5 and 6; Phase 20 steps 2 and 4 | Learning loop in the vertical slice; pre-registered comparison with Static-best and online-learning conditions | D-226 |
| Appendices | Event-flow text and conceptual code (adaptive loop); checkpoint note; API table (agent endpoints, controller health); repository layout; acceptance matrix (T09 per action, T13, new T16–T22); risks (two revised, five new); schedule note; Definition of Done (two revised, two new); kickoff checklist; first-vertical-slice box | Consistency with the new architecture |

## 10. Open items (decided at the gate named; see `DECISIONS.md`)

| ID | Item | Decided at |
|---|---|---|
| OI-R1 | State features and cut-offs | Phase 11 v2 state gate |
| OI-R2 | Reward weights and caps | Phase 12 v2 calibration and the 13C plan |
| OI-R3 | Action parameters and content sets | Phase 13 v2 stage 0 |
| OI-R4 | Use of TRAIN data for personas | Owner, OT-16 |
| OI-R5 | Where personas run | Owner, OT-12 |
| OI-R6 | Brute-force treatment (R-13) | Owner, OT-15 |
| OI-R7 | Phase 19 reviewer | Owner, when Phase 19 is authorized |
| OI-R8 | Cowrie wheel download | Owner, OT-02, only if needed |
| OI-R9 | Poll interval and switch limit | Phase 15 v2 |

## 11. Remaining implementation plan (next steps)

1. **Regression entry point (D-227).** Add `scripts/regression_v2.py`: the 14 TEST exclusions plus the data-boundary plugin, both venvs, a JUnit summary, and byte identity of the re-scoped paths against `35ed780`. Leave `scripts/phase13a/regression.py` unchanged.
2. **Phase 13 v2.**
   - Stage 0: the mechanism audit against the local Cowrie 3.1.5 source, the parameter and content freeze, and a dated decision.
   - Stages 1–4: extension v3 core, hook and plugin, content, trial tests, controller v2 and the lab tooling.
   - Then hand over OT-08 and OT-09.
3. **Phase 11 v2 and Phase 12 v2**, in parallel with step 2: `ai_core/adaptive/`, the guard-test extensions, and the reward with its tests.
4. **Phase 15 v2:** orchestrator v2, schema migration, queue, request IDs, eviction, OpenAPI parity, agent endpoints. Then hand over OT-11.
5. **Phase 13C:** personas, runner, simulator, fidelity tooling; T0 (state gate, reward calibration) and T1 (pre-training); the acceptance plan (OT-14); after OT-10 and OT-11, T2 and T3; then the report.
6. **Phase 14 fixes** (R-09, R-11, R-13 after OT-15) can run alongside steps 2–4. The live verification is OT-10.
7. Each phase ends with its report (READY, NOT READY or BLOCKED), regression evidence and commit approval (OT-01).
