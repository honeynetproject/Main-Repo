# Project Context

**Project:** Autonomous Cyber Deception Platform Using Reinforcement Learning for Adaptive Honeynet Orchestration  
**Document status:** Project context baseline; objective reconstructed 2026-11-21 (D-211 to D-232, `docs/RECONSTRUCTION_PLAN.md`)  
**Prepared:** 5 November 2026  
**Primary implementation reference:** `docs/Autonomous_Cyber_Deception_Full_Implementation_Playbook.docx` (corrected 2026-11-19, audit F-26; the earlier name `docs/IMPLEMENTATION_PLAYBOOK.docx` never existed)

## 1. Project overview

The project is an isolated, research-oriented cyber deception platform built around a **reinforcement-learning agent that learns, from live interaction, which deception action to apply to each attacker's session and thereby changes how the honeypot behaves toward that attacker** (D-211). A Cowrie SSH honeypot carries the attacker interaction. AI Core turns its telemetry into session records, classifies intent with an already-trained DistilBERT model (with a rule-based fallback), builds an observation of the attacker's behaviour, the active deception and the attacker's reaction, and runs an online tabular Q-learning agent that selects a deception action. A separate controller validates the action against a permitted-action policy and applies it to that session through a Cowrie extension, whose deception modules change the responses the attacker sees. The attacker's reaction becomes the agent's reward. A separate Safety Guard handles hard safety conditions independently of the agent.

The platform also provides an analyst-facing dashboard and produces incident artifacts, including STIX 2.1 and PDF reports.

The project is designed for a contained virtual lab. It is not intended to protect a production network or operate as a public-facing deception service.

## 2. Problem and objective

A static honeypot presents largely fixed behaviour to every interaction. This project builds a honeypot whose behaviour toward each attacker is chosen by a learning agent: the agent observes what the attacker does, selects a deception action, sees how the attacker reacts, and improves its choices from that feedback. Enforcement and system-level operations stay behind a separate safety boundary.

**The feedback loop (authoritative, D-211):**

1. An attacker interacts with the Cowrie honeypot.
2. The platform collects and analyses the attacker's commands, behaviour, tools and session activity.
3. The RL agent receives an observation of the attacker's current behaviour, the active deception and the attacker's reaction to it.
4. The agent selects a deception action based on what it has learned.
5. The controller validates the action and applies it to that attacker's session.
6. Cowrie's responses and behaviour change according to the action.
7. The platform observes the attacker's reaction.
8. The agent receives a reward computed from that reaction and learns online.

The objectives are to:

1. Capture repeatable SSH interaction telemetry through Cowrie.
2. Convert Cowrie's event stream into reliable, incremental session records.
3. Integrate the existing trained DistilBERT classifier using the same preprocessing and label mapping used during training, with a deterministic rule-based fallback.
4. Implement deception actions that genuinely and observably change what an attacker experiences in their own session, and report what each deception caused as telemetry (D-217 to D-220).
5. Build an observation of attacker behaviour, progression, active deception and attacker reaction (D-221).
6. Compute an outcome-based reward from what the attacker did after each action (D-223).
7. Run tabular Q-learning online in the live loop, with persistence, checkpoints, rollback and frozen evaluation modes (D-215, D-216).
8. Validate and execute every action through a separate controller that enforces a permitted-action policy; the agent never alters Cowrie directly (D-224).
9. Enforce containment through an independent Safety Guard and a restricted Ubuntu-VM-only firewall executor that the agent cannot influence (D-225).
10. Evaluate whether the agent learns useful deception decisions, in a calibrated simulator and against the real honeypot in the lab, keeping simulated and lab-verified results apart (D-226).
11. Display platform activity and produce traceable STIX 2.1 and PDF reports (Phases 16–17: Phase 16 is READY; Phase 17 was authorized and implemented on 2026-12-04 and is READY [IMPL] [LAB] after its live checks of 2026-12-04 and the owner's look at the normal report on 2026-12-05, D-365, D-376, D-377).

## 3. Scope

### 3.1 In scope

- One primary honeypot: Cowrie SSH.
- Cowrie deployed in Docker inside the Ubuntu virtual machine.
- Incremental ingestion of Cowrie JSONL telemetry.
- Event normalization and session reconstruction.
- Persistent structured session/event records; SQLite is the recommended store, while the raw Cowrie JSON log remains the evidence source of truth.
- Existing trained DistilBERT model integration, preprocessing verification, prefix evaluation, and fallback behaviour.
- Seven project classification labels.
- The adaptive observation `cdp-adaptive-state-v1` (D-221); the earlier six-feature, 144-state encoding remains as the v1 contract of historical work.
- Online tabular Q-learning over nine deception actions with redefined, observable behaviours (`cdp-actions-v2`, D-216, D-217).
- A Cowrie extension implementing per-session deception modules with no outbound network access (D-217, D-218).
- Reactive attacker personas, a live persona runner and a calibrated simulator for training and evaluation (Phase 13C, D-226).
- A separate controller, safety guard, Cowrie control adapter, and restricted Ubuntu firewall executor.
- Flask dashboard (D-356; Streamlit until 2026-12-02) and STIX 2.1/PDF reporting.
- Controlled testing using the project's own Kali VM or scripted test client.

### 3.2 Out of scope

Unless the supervisor explicitly changes the scope, do not add:

- HTTP or FTP honeypots or separate protocol-specific detection pipelines.
- A separate CTI Engine or dependency on commercial CTI/SIEM/SOAR services.
- Malware execution or malware-analysis functionality, and real downloads of attacker payloads: every network command is denied or simulated (D-218).
- Real exploitation of vulnerabilities or arbitrary execution of attacker-supplied commands on the Ubuntu host.
- Deep reinforcement learning such as DQN, PPO, or actor-critic methods.
- Automated offensive actions against systems outside the isolated lab.
- Production-network protection, cloud deployment, or geographically distributed honeypots.
- A second real database honeypot; Cowrie is the selected honeypot for the current implementation.

## 4. ML classification contract

The DistilBERT classifier has already been trained. The remaining work is to audit and package the trained artifacts, reproduce the training-time input preprocessing, evaluate inference on incremental prefixes, implement the fallback, and integrate the model.

The project label set is exactly:

1. `Persistence`
2. `Discovery`
3. `Defense Evasion`
4. `Execution`
5. `Impact`
6. `Other`
7. `Harmless`

`Other` and `Harmless` are project-specific classes; they are not MITRE ATT&CK tactics.

The available training-data fields are understood to include `session_id`, `timestamp`, `full_session`, and a label field. The exact serving contract is not assumed here. The model owner must inspect the training notebook and saved artifacts to verify tokenizer/vectorizer, text cleaning, sequence length, label order, output semantics (single-label or multi-label), and thresholds. Do not assume that TF-IDF vectors are accepted by a standard DistilBERT checkpoint.

## 5. Reinforcement-learning contract

The project uses **tabular Q-learning** (D-026), run **online inside the live loop** (D-215, D-216). The contract is `docs/RL_ADAPTIVE_AGENT.md`; the action catalogue is `docs/DECEPTION_ACTIONS.md`.

- **Observation:** `cdp-adaptive-state-v1`, covering stage, tempo, last reaction, deception engaged, active profile family and behavioural risk (D-221). The earlier 144-state space is the v1 contract of historical work only.
- **Actions:** nine IDs, each with an observable per-session effect: No-op, safe baseline, default (offline), high engagement (simulated success), delayed response, decoy-rich, informative/breadcrumbs, controlled friction, contextual responses (D-217). No profile opens an outbound connection (D-218).
- **Decision points:** session start and every ingestion batch that adds a command; classification is an input, never a gate (D-222).
- **Reward:** outcome-based, computed from what the attacker did after the action (novelty, deception engagement, IoCs, bounded dwell, minus switch, failure and inconsistency costs). There is no lookup table of "right" profiles and no safety term (D-223).
- **Modes:** off, shadow, act-frozen, act-learn (D-215).

The agent selects a deception action. It does not have permission to execute shell commands, alter Cowrie directly, change host firewall rules, terminate sessions, or request or veto containment. A separate controller validates every decision against an allowlist, a permitted-action policy and a switch limit, and applies only verified behaviour changes (D-224). Safety and containment decisions are independent of the learned policy (D-225).

Thresholds, weights, delays and other numeric values are provisional parameters until evaluated; they must not be presented as validated facts. Simulator results are not evidence of real-world behaviour; every claim is labelled [IMPL], [SIM] or [LAB] (D-226).

## 6. Lab environment and known endpoints

The current lab is based on:

| Component | Current recorded value |
|---|---|
| Host operating system | Windows 11; VMware Workstation only |
| Honeypot platform | Ubuntu VM |
| Attacker platform | Kali Linux VM |
| Ubuntu/Cowrie VM address | `10.77.10.10` |
| Kali VM address | `10.77.10.20` |
| Cowrie SSH endpoint | `10.77.10.10:2222` |
| Cowrie JSON log on Ubuntu host | `data/cowrie/var/log/cowrie/cowrie.json` |

These addresses describe the current lab record and must be checked against the VM configuration before network-sensitive testing. The honeypot port should be bound only to the intended honeypot-lab interface, not exposed on every interface by default.

All project services and blocking logic run inside Ubuntu. The Windows host is not an application host or firewall executor.

## 7. Current implementation baseline

The project repository is maintained at `~/projects/Main-Repo` on the Ubuntu VM. The working repository includes areas for Cowrie deployment, AI Core, controller, dashboard, models, data, reports, tests, and documentation.

The user has completed the Cowrie deployment and controlled-session capture work for Phases 5 and 6 and reports that the test sessions were recorded. Captured telemetry includes Cowrie session connection, login, command-input, and session-close events. The normalizer must still verify event names and available fields against the actual captured fixtures and pinned Cowrie image/version; do not rely only on this summary.

*Status update 2026-11-19 (audit remediation, D-168 to D-185):* Phases 7–13 are implemented; Phase 13A (offline RL training) is committed in progress (M1–M4, G3 pending). The audit remediation wired the live vertical slice (`ai_core/orchestrator`, `ai_core/service.py`), added the read API, the controller service, the Safety Guard with the firewall executor, STIX/PDF reports and the Streamlit dashboard, and fixed the audited defects. All phases are paused by the owner. Current state and how to run it: `README.md`, `docs/RUNBOOK.md`, `docs/phases/AUDIT_REMEDIATION_REPORT.md`.

*Status update 2026-11-21 (reconstruction, D-211 to D-232):* the owner redirected the project to the objective in §2. Phase 13A stays NOT READY and Phase 13B is closed NOT READY at its headroom gate (D-214); both are historical evidence. Phases 11, 12 and 13 are re-specified as v2, a new Phase 13C covers personas, the simulator and training, and Phase 15 v2 wires the agent live. Phases 16–20 are re-specified but may not be implemented until the owner authorizes it (D-212). The code still implements the previous design until each v2 phase lands.

## 8. Engineering and security principles

- Preserve working Cowrie deployment and controlled test evidence.
- Inspect the repository before creating or modifying code.
- Keep raw Cowrie logs as the unmodified evidence source; do not edit them in place.
- Treat sessions as incremental records that evolve as events arrive.
- Use Cowrie's session ID as the session key; never merge sessions by source IP alone.
- Preserve event provenance, timestamps, raw records, and ingestion identity.
- Do not silently invent missing fields, confidence values, timestamps, labels, or training preprocessing.
- Keep the RL agent unprivileged and separated from the controller and containment executor. It learns which deception to apply; it never decides containment.
- Every deception action must have an observable, logged effect, must stay plausible within its session, and must never open an outbound connection.
- Restrict firewall operations to the Ubuntu VM and fixed, validated operations.
- Do not grant Cowrie or the controller broad privileges, the Docker socket, or unrestricted shell execution.
- Do not commit `.env` files, credentials, Cowrie runtime logs, or other sensitive lab evidence.
- Report test results only when the tests have actually been executed.

## 9. Documentation precedence

Use the implementation playbook as the master phase and acceptance reference. Use `ARCHITECTURE.md` for the agreed system topology and data paths, `DECISIONS.md` for the current decision register, and the relevant phase specification for the implementation contract.

If repository reality, a phase specification, and the playbook conflict, do not silently choose one. Identify the conflict, show the affected files or requirements, and ask for a decision before making a change that would alter the approved design. The actual repository and captured test fixtures are authoritative for what currently exists; the playbook is authoritative for the intended phase requirements unless a newer explicit decision supersedes it.
