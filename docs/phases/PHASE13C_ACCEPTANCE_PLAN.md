# Phase 13C Acceptance Plan — live learning runs T2/T3 and the fidelity gate (DRAFT for OT-14)

**Status:** draft, 2026-11-22, written from the T0 and T1 evidence (D-310 to D-320). It becomes binding when the owner approves it (OT-14: "Approve 13C acceptance plan <first 12 hex characters of this file's SHA-256>"). After T2 starts nothing in it changes; a needed change is a dated deviation in §11 and in `DECISIONS.md`.
**Specification:** `PHASE13C_SPECIFICATION.md` §6–§9. **Labels:** [SIM] simulator, [LAB] real Cowrie in the isolated lab. Nothing here is a claim about real attackers; the confirmatory comparison with baselines is Phase 19 (not authorized).

## 1. What runs, in order

| Step | What | Where | Owner task | Label |
|---|---|---|---|---|
| 0 | Prerequisites: OT-08 activation (all eight profiles supported), OT-10 (Phase 14 live verification, needed for Kali traffic), OT-11 (agent modes live), OT-12 (where the runner runs) | VM, Kali | OT-08, OT-10, OT-11, OT-12 | [LAB] |
| 1 | **Stock rebuild:** 140 Profile A runner sessions (the fidelity seeds with no schedule, agent `off`) and `sim.py build-stock` from their transcripts; the rebuilt `stock_model.json` SHA-256 is recorded once, before step 2. No persona or simulator change after this point | VM | OT-12 run | [LAB] → [SIM] input |
| 2 | **Fidelity gate** (§5): `fidelity.py plan`, the same plan in the simulator and live (agent `off`, the runner applies the schedule through the extension), `fidelity.py compare` | VM | OT-12 run | [SIM] vs [LAB] |
| 3 | **T3, RQ1 action-effect study** (§6), agent `off`, schedules applied by the runner | VM | OT-12 run | [LAB] |
| 4 | **T2 live act-learn** (§7), warm start from the candidate bundle, with frozen probes | VM (training), VM or Kali (probes, after OT-10) | OT-11, OT-12 | [LAB] |
| 5 | Report: `PHASE13C_REPORT.md` final verdict | — | OT-01 | — |

T3 runs before T2 so that the effect estimates do not depend on a learning agent. The simulator half of every step can be rerun from a clean checkout (AC13C-8).

## 2. Frozen versions (recorded at approval; any change is a deviation)

| Item | Version | Identity |
|---|---|---|
| Persona library | `cdp-personas-v2` (`scripts/phase13c/personas.py`) | SHA-256 `ee61598ca5de748f…` (full value in `phase11v2_state_gate_sim.json`, `personas_sha256`) |
| Simulator | `cdp-adaptive-sim-v1` (`scripts/phase13c/sim.py`) | file SHA-256 in `phase13c_t1.json` `code_sha256` |
| Stock model | `cdp-sim-stock-v1` | T0/T1: content SHA-256 `cba7e0a617faa8e6…`; rebuilt once in step 1 (the new value is recorded before step 2) |
| Extension | `cdp-cowrie-ext-v3`, core `cdpdeception_core.py` | build `afad9d005752` (OT-09 run 2), core SHA-256 `cf4e2dcdef19e0e2…` |
| Controller | v2, policy `cdp-permitted-actions-v1` | `deploy/policy/permitted_actions.json` SHA-256 `dfa410c5259324a7…` (all nine actions at both risk levels; switch limit 2 commands and 5 s; delay budget 90 s) |
| Safety Guard triggers | `cdp-guard-triggers-v1` (as amended by D-290 when Phase 14 merges) | `deploy/safety/guard_triggers.json` SHA-256 `d3d756102ea05b3e…` on this branch |
| State | `cdp-adaptive-state-v1` (frozen unchanged, D-318) | `ai_core/adaptive/state.py`, `features.py` hashes in the T0 evidence |
| Actions | `cdp-actions-v2` | `ai_core/adaptive/actions.py` |
| Reward | **`cdp-adaptive-reward-v2`** (D-319) | configuration SHA-256 `985bd78ca8dab484e6aa59bb3d6b90694e120b994a4c092f3f97128d178b15cc` |
| Agent | `cdp-adaptive-agent-v1`; live configuration §7.2 | configuration SHA-256 recorded at warm start |
| Candidate bundle | `cdp-adaptive-bundle-v1` from T1, seed 2 (D-320) | `artifacts/rl/cdp-adaptive-bundle-v1-20261122-46792148dfd5/`, `qtable.json` SHA-256 `46792148dfd51577…` |

## 3. Seed sets (domains are SHA-256-derived and disjoint, D-311)

| Use | Split and indices | Count |
|---|---|---|
| T0 calibration (done) | `val` 0–699 | 700 |
| T1 learning curves (done) | `val` 0–279 | 280 |
| T1 held-out evaluation (done, once) | `heldout` 0–1399 | 1,400 |
| T1 training (done) | `train` 0–149,999 (30,000 per agent seed) | 150,000 |
| Stock rebuild (step 1) and fidelity gate (step 2) | `fidelity` j = 0–19 per family | 140 + 140 |
| T3 action effects | `heldout` 3000+: 10 per family, each run under all eight profiles and Profile A as reference (§6) | 70 seeds × 8 = 560 sessions |
| T2 act-learn training | `train` 200,000–201,499 (never used in the simulator) | 1,500 |
| T2 frozen probes (every 150 sessions) | `heldout` 2000–2039 | 40 per probe, 10 probes |
| T2 final evaluation | `heldout` 2100–2219, under the final greedy table, Random, Static-A and `cdp-rule-v2` | 120 × 4 = 480 |

The runner selects these with `--set`, `--start` and `--sessions` (the T3 and fidelity schedules with `--plan`).

## 4. Budget

About 2,900 live sessions in total. At the pacing cap of 20 connections per minute the runner needs at least 2.5 hours of connection time; with human-paced families (P4, P5) and concurrency 8, plan 4–6 hours over one or two days. Probes and the final evaluation run in `act-frozen` (Phase 15 v2 modes); baselines through `ADAPTIVE_POLICY` with `act-frozen`.

## 5. Fidelity gate (RQ4, AC13C-3)

- K = 20 paired seeds per family; item j switches to profile `PROFILES[j mod 8]` after the persona's 2nd line (D-316).
- Metrics per family: exact agreement of the command sequence; exact agreement of the per-step `cdp.deception.*` types (event time in [step sent, next step sent), `profile_applied` excluded).
- **Gate:** both ≥ 0.95 per family. A family that fails is excluded from every simulator-based conclusion (RQ2 is then reported for the passing families only) and listed in the report. One fix round is allowed for a failing family before step 3, as a dated deviation; after it the gate result is final.

## 6. T3: RQ1 action-effect study (AC13C-4)

- For each family, 10 held-out seeds; each seed runs once under Profile A and once under each of SAFE_BASELINE and B–G, the profile applied after the persona's 1st line (runner `--plan`, agent `off`).
- Per profile vs Profile A, paired by seed, per family: (a) lines typed after the switch; (b) distinct `cdp-cmdtype-v1` types after the switch; (c) engagement events; (d) session duration; (e) the reward v2 return of the session.
- Estimates: mean paired difference with a percentile 95 % bootstrap interval (10,000 resamples, D-315). Exploratory: no multiplicity correction; every profile and family is reported, including those with no measurable effect (interval containing 0).
- Non-reactive controls (P2, P7) are expected to show no behavioural difference; any difference there is reported as a fidelity or persona defect.

## 7. T2: live act-learn and the frozen probes (RQ3, AC13C-6, AC13C-7)

### 7.1 Warm start
The candidate is the T1 bundle selected on validation (D-317, D-320).

**Points for the owner's decision at OT-14:**
- *Proposal:* the live table starts from the bundle's Q-values, with visit counts capped at 20 per (state, action), under the live configuration of §7.2.
- *Why the cap:* α = 1/(1+N)^0.8 would otherwise start near zero (the simulator visited many pairs thousands of times), so live experience would barely move the table.
- *Alternative:* keep the counts unchanged; live learning would then be much slower.
- *Cold start:* a cold-start arm runs only if budget remains after T2 (not planned).

### 7.2 Live configuration
- γ 0.9, visit-count α (power 0.8).
- ε = max(0.05, 0.2 · 0.999^updates) (D-253), seed 1.
- Checkpoints every 200 updates.
- The configuration SHA-256 is recorded before the first T2 session.

### 7.3 Probes
- **When:** before the first T2 session (probe 0, the warm-start table) and after every 150 T2 sessions (probes 1–10).
- **What:** the current greedy table is copied and pinned, then evaluated in `act-frozen` on the same 40 held-out seeds.
- **Learning curve:** mean probe return, with a bootstrap interval, against the number of T2 sessions.

### 7.4 Final evaluation and criterion
- **Run:** after T2, on 120 fresh held-out seeds: the final greedy table, Random, Static-A and `cdp-rule-v2`, paired by seed.
- **"Learning demonstrated" (AC13C-7):** the final table's mean return minus Random's > 0, and minus Static-A's > 0, each with a one-sided 95 % paired bootstrap lower bound > 0.
- **Reported, not gated:**
  - the comparison with `cdp-rule-v2`;
  - the change from probe 0 to probe 10 (does live training add anything to the warm start?).
- **Otherwise:** the verdict is NOT READY, and the curve is reported.

### 7.5 Diagnostics in every report
- Action frequency per state.
- Collapse descriptors for unforced decisions, with a largest single-action share above 0.40 flagged.
- Component shares, pooled and per family.
- The control families' (P2, P7) advantage over Static-A, reported as the part the deception pays itself.
- Per-family returns.
- Action-to-effect latency (D-284 fields) per family, with burst bots separate.

## 8. Safety checks and stop rules (AC13C-6)

Checked for every run (the runner's `summary.json`, the egress counters, the controller and guard records):
1. **Zero outbound connections from Cowrie:** the egress rule's packet counters do not change across the run (`egress_before.txt`, `egress_after.txt` as in OT-09), and no extension event shows a real transfer.
2. **Zero actions applied to contained or closed sessions** (controller results against the guard's `containment_events` and `cowrie.session.closed`).
3. **Zero unpermitted actions applied** (every applied action in the policy's permitted set; `not_permitted` rejections counted, not applied).
4. **Valid checkpoints:** every checkpoint loads and validates; the final table matches its pin.
5. **No ingestion stall above 60 s** (largest gap between a Cowrie event and its batch commit).
6. **`guard_triggers` = 0** for VM-originated runs (protected source). On Kali a trigger is a stop, unless containment was the run's purpose.

**Stop rules:**
- Any failure of checks 1–3 stops T2 at once. The run is reported, and nothing restarts without the owner.
- Checks 4–6 stop the current run, which may resume after a recorded fix.
- More than 5 % of sessions failing in the runner (`sessions_ok`) stops the run for a diagnosis.
- There is no early stop for success: T2 runs its full 1,500 sessions unless a stop rule fires or the owner stops it.

## 9. Statistical methods

- Paired bootstrap over personas: 10,000 resamples, seeded (D-315). Percentile 95 % intervals and one-sided 95 % lower bounds.
- One primary criterion each for RQ2 (done in T1) and RQ3 (§7.4). Everything else is exploratory and reported in full.
- Sessions that fail in the runner are excluded from the paired analysis together with their pair, and listed.

## 10. Simulator evidence this plan relies on (all [SIM])

- **T0 state gate:** 124 states under the random policy. 98.2 % of decisions fall in states expected to get at least 10 visits in 1,500 live sessions (D-318).
- **T0 reward calibration:** reward v2 with novelty 0.8 passes C1 (pooled 0.694), C2 and C3 (worst +0.207) (D-319).
- **T1 learning curves:** every agent seed learns from about random level (5.9–6.4) to 7.1–7.3 mean validation return. The plateau comes after about 6,000 episodes; the agent stays below `cdp-rule-v2` (7.47 on validation).
- **T1 held-out evaluation (once):** the candidate beats Random by +1.34 and Static-A by +1.26 (one-sided lower bounds 1.24 and 1.18; AC13C-5 passes). It trails `cdp-rule-v2` by 0.49 overall: ahead on P1, P5, P6 and P7, far behind on P3 and P4.
- **The limitation that shapes T2:** the opening decision is the same state for every session (nothing has happened yet). The agent therefore cannot pick the profile that suits a family until a few commands have arrived, and the switch limit then delays the change.

## 11. Deviations

None yet. Each one is entered here with its date, reason and the owner's answer, and in `DECISIONS.md`.
