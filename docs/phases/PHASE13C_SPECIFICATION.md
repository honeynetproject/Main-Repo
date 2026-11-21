# Phase 13C Specification — Attacker persona lab, calibrated simulator and agent training

**Project:** Autonomous Cyber Deception Platform — RL-driven adaptive honeypot (D-211)
**Phase:** 13C (new, 2026-11-21, D-213, D-226). It sits after 13 v2, 11 v2 and 12 v2 and needs 15 v2 for its live part. Phases 13A (historical, NOT READY) and 13B (closed, NOT READY) are not reused as evidence. Some of their generic tooling may be reused as code.
**Status:** specification. Authorized under D-212. The confirmatory comparison against baselines belongs to Phase 19, which is not authorized for execution.

---

## 1. Objective

Make the agent learn against the real honeypot and measure honestly whether it learns. This phase delivers:
1. a library of reactive attacker personas;
2. a live persona runner that drives real SSH sessions against the real Cowrie;
3. a simulator whose responses come from the extension's own behaviour code;
4. a fidelity gate between the simulator and the lab;
5. simulator pre-training;
6. live act-learn learning runs in the lab, with measured learning curves and measured per-action effects.

## 2. Research questions (exploratory; the confirmatory test is Phase 19)

| RQ | Question | Evidence |
|---|---|---|
| RQ1 | Does each deception profile produce a measurable, profile-specific change in what personas do next, compared with Profile A, for paired seeds and a fixed action schedule? | [LAB] (simulator results shown separately) |
| RQ2 | In the simulator, does the agent's return on held-out persona seeds rise with training and exceed Random and Static-A? | [SIM] |
| RQ3 | In live act-learn runs against Cowrie, does the frozen-probe return on held-out persona seeds rise with live training and exceed Random and Static-A? | [LAB] |
| RQ4 | Does the simulator reproduce live persona behaviour, per family, for paired seeds and action schedules? | [SIM] vs [LAB] |

Every analysis also reports results against the expert rule `cdp-rule-v2`, whatever the outcome. Beating it is a Phase 19 question.

## 3. Personas `cdp-personas-v2`

- **Form.** Personas are deterministic programs: a seed and a family give a command plan with explicit **reaction rules** (if-output-matches → next step). They are standard library only, so the same file runs in the simulator, on the VM and on Kali.
- **Behaviour sources.** Families are written from documented attacker behaviour: the project's own lab captures and public honeypot literature. Using TRAIN-split command sequences from the Phase 10 dataset needs the owner's approval (OI-R4, D-149). TEST data is never used.
- **Families** (draft, frozen at the acceptance plan):

| Family | Role |
|---|---|
| P1 | Miner or botnet dropper with fallbacks (`wget` → `curl` → `tftp`; on success `chmod`/execute, then crontab persistence) |
| P2 | Scanner or recon-only bot, **non-reactive control** (ignores responses) |
| P3 | Credential harvester (lists home directories and reads files; reacts to decoys by reading and exfiltrating them with `cat`) |
| P4 | Interactive operator (human-like pacing; explores; follows breadcrumbs with `ssh`) |
| P5 | Cautious operator, **deception-averse** (leaves on long delays or detected inconsistencies) |
| P6 | Persistence specialist (tries several persistence techniques in order; friction makes it try the next one) |
| P7 | Replay of sanitized lab-captured sequences, **non-reactive control** |

- **Mix.** Reaction probabilities and timing jitter are declared per family. The mix of families in training, validation and held-out seed sets is declared. Held-out families or parameter ranges test generalization.
- **Leakage guard.** The agent never sees persona labels. The runner records only the persona-to-Cowrie-session mapping, for analysis.

## 4. Live persona runner

`scripts/phase13c/persona_runner.py` (standard library; drives `ssh -tt` through a pty, like `scripts/phase13/cowrie_lab_test.py`).
- **Input:** a persona set, seeds, concurrency and pacing.
- **Recorded per session:** local source port, start and end times, persona, family and seed, and the transcript (git-ignored `reports/phase13c/`).
- **Joining to Cowrie:** through `cowrie.session.connect` `src_port` and time.
- **Pacing** stays below the Safety Guard triggers: at most 20 connections per minute per source and below the command-flood limit. The brute-force decision (R-13, OI-R6) is respected.
- **Where it runs:** OI-R5, `OWNER_TASKS.md` OT-12.
  - On the VM host the source is 10.77.10.10, which is in the guard's protected list, so the guard never blocks the runner.
  - On Kali the source is 10.77.10.20, so containment paths are exercised and pacing must avoid accidental triggers.

## 5. Simulator `cdp-adaptive-sim-v1`

- **Response mechanics:** call the extension's pure behaviour core (`cowrie/extension/cdpdeception_core.py`) for every deception module. For stock responses, use recorded stock outputs from lab transcripts, keyed by normalized command.
- **Personas:** the same persona programs as the runner.
- **Agent side:** the same `ai_core.adaptive` agent, state and reward code. Synthetic event rows are written in the Phase 7 schema, so features are computed exactly as live.
- **Controller semantics:** the controller's validation, permitted-action policy, switch limit and apply latency, modelled from lab measurements (declared).
- **Package:** standard library, deterministic seeded streams (13A's `streams`/`splits` design reused as code where useful), provenance manifests.

## 6. Fidelity gate (RQ4)

- **Inputs:** for each family, K paired seeds (provisional K = 20), run in the simulator and live with the same fixed action schedule (for example, switch to profile X at decision 2).
- **Metrics:** exact agreement of the persona's command sequence and of the per-step `cdp.deception.*` event types.
- **Gate:** per-family agreement of at least 0.95 (provisional, frozen in the acceptance plan). Families that fail are fixed or excluded from simulator-based conclusions; exclusions are listed in the report.

## 7. Training and measurement

| Run | Description | Label |
|---|---|---|
| T0 | Random-policy calibration runs feed the Phase 12 v2 reward calibration (OI-R2) and the Phase 11 v2 state gate (OI-R1) | [SIM] |
| T1 | Simulator pre-training: S seeds × E episodes (declared). Learning curves on validation seeds; held-out evaluation once, against Random, Static-A and `cdp-rule-v2` | [SIM] |
| T2 | Live act-learn: warm start from the T1 bundle (a cold-start arm only if the budget allows). The runner drives N sessions (provisional N = 1,500, about 1–2 days at 8 concurrent). Every M sessions (provisional M = 150) a **frozen probe** runs the current greedy table in act-frozen on held-out live seeds (provisional 40 sessions) to give the live learning curve | [LAB] |
| T3 | RQ1 action-effect study: for each profile versus Profile A, paired persona seeds with a fixed schedule; per-family differences in subsequent commands, types, engagement events and exit timing, with paired CIs | [LAB] |
| T4 (optional, owner) | Human sessions from Kali under act-learn (`OWNER_TASKS.md` OT-13); qualitative transcripts only, no statistical claim | [LAB] |

## 8. Acceptance plan (frozen before T2)

Claude drafts `docs/phases/PHASE13C_ACCEPTANCE_PLAN.md` from the T0 and T1 evidence: persona library hash, seed sets, budgets, the frozen reward and state versions, metrics, statistical methods, stop rules and safety checks. The owner approves it (OT-14) before any live act-learn run. Nothing in it changes after T2 starts; a needed change is recorded as a dated deviation.

## 9. Acceptance criteria (READY requires all)

1. **AC13C-1** The persona library is frozen and owner-reviewed, with non-reactive and deception-averse controls.
2. **AC13C-2** The runner is verified: sessions mapped 1:1, pacing within the guard limits, transcripts and events consistent.
3. **AC13C-3** The fidelity gate passes for the families declared in the acceptance plan.
4. **AC13C-4** RQ1 report: per-profile effect estimates with CIs [LAB]. Profiles with no measurable effect are listed, not hidden.
5. **AC13C-5** RQ2 [SIM]: the held-out return exceeds Random and Static-A under the plan's criterion. The rule-v2 comparison is reported.
6. **AC13C-6** The live loop is safe and sound over the full T2 budget:
   - zero outbound connections from Cowrie (egress counters plus extension instrumentation);
   - zero actions applied to contained or closed sessions;
   - zero unpermitted actions applied;
   - valid checkpoints;
   - no ingestion stall beyond the plan's bound;
   - action-to-effect latency measured.
7. **AC13C-7** RQ3 [LAB]: the live frozen-probe learning curve is measured. "Learning demonstrated" is claimed only if the plan's criterion holds (final probe return above Random and Static-A, one-sided 95%). Otherwise the verdict is NOT READY with the curve reported.
8. **AC13C-8** Provenance: configurations, seeds, commits, image digests, Q-table hashes and the final `cdp-adaptive-bundle-v1` (the Phase 19 candidate). The reproduction of T1 from a clean checkout matches.
9. **AC13C-9** The D-150 suites are green and the D-227 control passes; nothing reads Phase 10 TEST data.
10. **AC13C-10** `PHASE13C_REPORT.md` labels every claim [SIM] or [LAB] and ends in READY, NOT READY or BLOCKED.

## 10. Owner involvement (guides in `OWNER_TASKS.md`)

- OT-10: Phase 14 live verification before Kali-originated act-learn traffic.
- OT-11: stack running in shadow → act-frozen → act-learn.
- OT-12: runner location and authorization.
- OT-13: optional human sessions.
- OT-14: approve the persona library and the acceptance plan.
- OI-R4: TRAIN-data use.

## 11. Risks

- **Circularity.** Personas are our programs, so the agent learns to exploit their reaction rules. Mitigations: controls, held-out families and ranges, behaviour sources declared before results, and honest scoping. Nothing is claimed about real attackers.
- **Budget.** Live sessions are slow, so the live learning signal may be weak. The budget and stop rules are declared, and NOT READY stays legitimate.
- **Burst latency.** Bots that send whole scripts in one burst see the effect late. This is measured and reported per family.
