# Plan: adopt Monte-Carlo updates in the adaptive agent (revision 3, for owner review)

**Status: planning only. Nothing in this document has been implemented, trained, migrated, deployed or tested live.**
Revision 3, 2026-11-26. Revisions 1 and 2 (same date) are superseded; Appendix A lists every correction.
Basis: the simulator experiment in `audit/sim_experiment/` ([SIM] only) and the project audit at commit `cdc6746`.
Author: Claude (AI-assisted). Not committed.

**This document authorises nothing.** Implementation, training runs, database migration, rebuilds, mode switches and every live
activity each need the owner's separate, explicit approval (section 14). All existing safety and governance boundaries
(section 2, section 9, D-212, D-150, historical-evidence integrity) remain in force.

---

## 1. Purpose and evidence base

The final one-step Q-table is 1.10 below `cdp-rule-v2` live and, in the simulator, 0.3 to 0.6 below it. In the audit
simulator experiment, eight one-step variants (exploration, initialisation, expert guidance, gamma, 2x data) all stayed
0.35 to 0.63 below the rule, while on-policy **Monte-Carlo (MC) control**, with the same table, observation, reward and
exploration, reached parity.

| Fact, all [SIM], 5 training seeds | In-range fresh personas | Out-of-range fresh personas |
|---|---|---|
| One-step recipe (current), agent minus rule-v2 | -0.45 [-0.62, -0.28] | -0.59 [-0.78, -0.41] |
| MC control (V8), agent minus rule-v2 | +0.057 [+0.04, +0.07] | +0.012 [-0.02, +0.04] |
| Paired SD of (agent - rule), per seed | 0.19 to 0.37 (MC); 3.1 to 3.4 (one-step) | 0.47 to 0.62 (MC); 3.4 to 3.7 (one-step) |
| Per-seed mean difference, MC | +0.04 to +0.08 | -0.03 to +0.04 |
| Best single-state change to the rule (headroom) | +0.09 | +0.04 |

Limits of this evidence: exploratory (positions that are now burned, section 10), simulator only, personas written by the
project, trained from scratch (no warm start), 30,000 episodes. The live gap (-1.10) was larger than the simulator's, so a live
result can differ. **Expected outcome if adopted: parity with the expert plus at most a few hundredths.**

## 2. Scope and invariants

In scope: a new update rule for the tabular agent (`cdp-adaptive-agent-v2`) and the persistence needed to apply it safely.

**Unchanged by this plan (verified by tests and hash pins before any live run):**

- reward `cdp-adaptive-reward-v2` and its configuration (SHA-256 `985bd78c...`), including the novelty weight 0.8;
- observation `cdp-adaptive-state-v1` (540 states, six features) and its derivation rules;
- action registry `cdp-actions-v2` (nine actions, no parameters, no containment action);
- permitted-action policy `deploy/policy/permitted_actions.json`, action masking P(s), the switch limit (2 commands, 5 s) and the 90 s delay budget;
- controller, Cowrie extension, Safety Guard, firewall executor and egress rule;
- all existing agent code path v1, its bundles (`c18a75bf...`, `46792148...`), all 13A/13B/13C evidence and report text.

Out of scope: any change to reward, state, actions, containment, deployment topology or Phases 16-20.

## 3. Governance (before any code)

1. The owner opens a new decision range (D-310 to D-329 are exhausted) and records the decisions listed in section 14.
2. Phases 11 v2 to 15 v2 may be modified (D-212). Historical integrity: never edit 13A/13B evidence, pre-registrations, the 13C
   evidence files or the historical sections of reports; write a new Phase 11 v3 specification and report instead.
3. The D-227 byte-identity control is re-scoped for the touched paths; both D-150 suites remain green.
4. Phase 10 TEST data is not read (D-150 form and data-boundary plugin).
5. A pre-registration file (hypotheses, estimands, margins, sample sizes, seed allocation, decision rules) is written and
   SHA-256-pinned **before** the first run of each stage, as 13A did.

## 4. Estimands, statistics and acceptance criteria

### 4.1 Estimand

For persona instance *i* (the same persona seed in both arms), the paired difference d_i = R_agent(i) - R_comparator(i), where R
is the session return under reward v2. The estimand is the mean of d over the persona mix (P1 20%, P2 10%, P3 15%, P4 15%,
P5 15%, P6 15%, P7 10%), reported overall and per family. The table evaluated is the **single candidate chosen by the
selection rule in section 8.2**, frozen before any sealed set is read (never the best of K chosen on the test set).

### 4.2 The two margins

Two margins are used, for two different studies:

| | Simulator validation gate | Live non-inferiority claim |
|---|---|---|
| Purpose | decide whether the MC candidate may go live | the platform claim: "not worse than the expert under live noise" |
| Comparator | `cdp-rule-v2` | `cdp-rule-v2` |
| Margin delta | **delta_sim = 0.05** | **delta_live = 0.3**, justified in 4.2.1, approved and pinned **before any A/A or pilot session** |
| Test | one-sided 95% lower bound of mean(d) is at least -0.05 | one-sided 95% lower bound of mean(d) is greater than -0.3 |
| Applies to | each of two fresh sealed sets (in-range, out-of-range), for the selected candidate alone | the one live confirmation |

The one-sided 95% lower bound equals the lower end of a two-sided 90% interval; both are the paired bootstrap (10,000 resamples of
persona instances, seeded), as in `scripts/phase13c/analysis.py`.

#### 4.2.1 Justification and freezing of delta_live

delta_live is a statement about **acceptable performance loss**, so it must come from outside the candidate's results:

- *Reward scale.* One profile switch costs 0.25 by definition (reward v2). A candidate that makes one unnecessary switch in
  every session would lose about 0.25 per session; 0.3 tolerates about that and no more.
- *Relative to the expert.* The expert's live mean return in the previous campaign was 8.86 (a measurement of the expert, not of any
  candidate); 0.3 is about 3.4% of it.
- *Relative to measured action effects (T3, previous campaign, live).* The pooled benefit of Profile D was +1.32 and of E +0.86;
  0.3 is under a quarter of D's and about a third of E's benefit, and similar in size to the pooled harm of a wrong profile (C -0.42).
- It is **not** derived from the simulator experiment's Monte-Carlo-versus-rule difference.

Freezing rules:

1. delta_live (0.3) is proposed here, approved by the owner at stage 0 and written into the pre-registration, SHA-256-pinned,
   **before** the first A/A or pilot session exists.
2. The pilot may estimate variance and sample size only (4.5). The pilot analysis script outputs sigma estimates and n; the pilot's
   mean difference between candidate and expert is computed but written to a sealed file that is opened only after the confirmatory
   analysis, so it cannot influence any choice.
3. **Feasibility cap, fixed in advance:** at most 1,200 paired sessions per arm (about 8 hours per arm at about 25 s per session). If
   the required n exceeds the cap, the live non-inferiority claim at delta_live is **not attempted**; the outcome is recorded as
   "not performed: infeasible at the approved margin", and no looser margin is substituted.
4. delta_live, alpha and power cannot change after any A/A, pilot or confirmation data exist. A different margin needs a new owner
   decision recorded before a fresh pilot, with fresh pilot and confirmation seeds.

**Disclosure about delta_sim.** The value 0.05 was proposed after the exploratory simulator results (+0.057 and +0.012) were known,
so it is a weaker commitment than delta_live. Its rationale does not use those results (about 0.7% of the rule's simulator mean of
7.5, one fifth of a switch cost, and much larger than the simulator's standard error of about 0.01 to 0.02). Mitigation: the gate is
evaluated on fresh sealed sets, the owner may set a stricter value (for example 0.03) at stage 0, and the value is pinned before
the confirmation sets are read.

### 4.3 Hypotheses and decision rules

| Comparison | Role | Hypothesis | Outcomes |
|---|---|---|---|
| Candidate vs Random | gated (live) | mean(d) > 0 | PASS if LB > 0; FAIL if UB < 0; else INCONCLUSIVE |
| Candidate vs Static-A | gated (live) | mean(d) > 0 | same |
| Candidate vs rule-v2, non-inferiority | gated (sim and live) | mean(d) > -delta | PASS if LB > -delta (sim: >= -delta_sim); FAIL if UB < -delta (confidently inferior); else INCONCLUSIVE |
| Candidate vs rule-v2, superiority | reported, never gated | mean(d) > 0 | SUPERIOR if LB > 0; INFERIOR if UB < 0; else NOT DISTINGUISHABLE |
| Live learning helps | reported, never gated | mean probe change over the learning budget > 0 | same labels on the paired probe change |

LB and UB are the lower and upper ends of the two-sided 90% interval for the one-sided 5% tests above.
The gated live criteria are an intersection of three tests, each at one-sided 5%, so no alpha adjustment is needed
(intersection-union). **Overall live outcome: ACCEPT if all three PASS; REJECT if any FAIL; INCONCLUSIVE otherwise.**
No sample extension, optional stopping or peeking at partial results is allowed. An INCONCLUSIVE result is reported as
such, and a follow-up needs a new pre-registration and fresh seeds.

### 4.4 Sample-size method (corrects revision 1)

Revision 1 said about 400 paired sessions would detect +0.05 if the paired SD were 0.5. That figure was
(1.96 x 0.5 / 0.05)^2 = 384, which uses only a two-sided alpha of 0.05 and has **50% power** (no power term). It is retracted.

Method, normal approximation on the paired differences:

- one-sided alpha = 0.05 (z_a = 1.645), power 0.80 (z_b = 0.842; the owner may choose 0.90, z_b = 1.282);
- **Non-inferiority:** n = ((z_a + z_b) x sigma / (mu_1 + delta))^2 with assumed true difference mu_1 = 0 (conservative; the simulator suggests +0.01 to +0.06);
- **Superiority:** n = ((z_a + z_b) x sigma / MDE)^2;
- sigma is the paired SD of d, estimated on pilot seeds that are then discarded, and replaced by its 90% upper confidence
  bound sigma_UB = s x sqrt((m - 1) / chi2_{0.10, m-1}) (about 1.07 s for m = 200);
- n is rounded up to a multiple of 20 (exact persona mix per block), floored at 120, and inflated by 10% for invalid sessions;
- the normal-approximation size is then checked by resampling the pilot differences (simulated power at the final n and delta).

Reference table (z_a + z_b = 2.486; computed from the formulas above, not measured live):

| Paired SD sigma | NI delta 0.3, mu_1 = 0 | NI delta 0.05, mu_1 = 0 | Superiority MDE 0.05 | MDE 0.10 |
|---|---|---|---|---|
| 0.3 (sim, in-range) | 7 | 223 | 223 | 56 |
| 0.5 (sim, out-of-range) | 18 | 619 | 619 | 155 |
| 1.0 | 69 | 2,474 | 2,474 | 619 |
| 2.0 | 275 | 9,893 | 9,893 | 2,474 |
| 3.2 (old one-step agent vs rule, live) | 704 | 25,325 | 25,325 | 6,332 |

Minimum detectable effect (superiority, 80% power, one-sided 5%) at fixed n is 2.486 x sigma / sqrt(n); for n = 120:
0.11 (sigma 0.5), 0.23 (1.0), 0.45 (2.0), 0.73 (3.2). For n = 280: 0.07, 0.15, 0.30, 0.47. For n = 720: 0.05, 0.09, 0.19, 0.30.

**Non-inferiority and superiority are different studies.** With a plausible live sigma of 0.5 to 2, a non-inferiority claim at
delta = 0.3 needs about 18 to 275 pairs, while a superiority claim for +0.05 needs about 620 to 9,900 and is infeasible live if sigma
exceeds about 1. Therefore: the live study is designed as **non-inferiority vs the expert and superiority vs Random and Static-A**;
superiority over the expert is tested **in the simulator** (n = 1,400, MDE about 0.03 to 0.05) and only reported live.

### 4.5 A/A test, pilot and confirmation: three separate studies

| Study | Purpose | Design | Seeds (all disjoint) | Output | Reuse |
|---|---|---|---|---|---|
| **A/A** | measure the live noise floor and drift; check pairing and infrastructure | `cdp-rule-v2` run twice on the same 100 persona instances, in two runs hours apart and in the arm order planned for confirmation | heldout 5000-5099 | sigma_AA, mean difference between the runs with interval (drift), failure counts | none; excluded from all inference about the candidate |
| **Pilot** | estimate the **paired variance** of (candidate minus expert) for the sample-size calculation; exercise the live pipeline and safety checks | the frozen candidate table and `cdp-rule-v2` on the same 200 persona instances, same arm order | heldout 5200-5399 | sigma_d, its 90% upper bound, and n from the pinned formula; mean difference sealed | excluded from the confirmatory dataset |
| **Confirmation** | the only inference | n, delta, alpha, power, analysis script and arm order frozen; run once | heldout 6000-7999 reserved (sealed) | the decision labels of 4.3 | contains no A/A or pilot observation |

- **Pilot and A/A observations are excluded from the confirmatory dataset.** The design is fixed-sample; no adaptive, sequential or
  pooled design that would permit including them is proposed or allowed.
- sigma_AA alone **underestimates** sigma_d wherever the policies choose different actions, so n is computed from sigma_d, and
  sigma_AA is reported as a floor and for the drift check. In the simulator sigma_AA is expected to be exactly 0 (deterministic
  streams); this is checked, not assumed.
- **Drift rule, fixed in advance:** if the A/A mean difference exceeds 0.1 in absolute value or its interval excludes 0, arms are
  **interleaved by block** in the confirmation; otherwise they may run sequentially.
- **Freeze order:** (1) pre-registration v1 approved and pinned (delta_sim, delta_live, alpha, power, formula, feasibility cap,
  drift rule, selection rule, analysis script, arm order, seed allocation); (2) A/A; (3) pilot; (4) the pinned script computes n and
  writes a pinned addendum; (5) the confirmation seeds are first touched only after the addendum hash exists; (6) confirmation, once.
- The sample size is computed with the pinned script (formula in 4.4, no discretion), then checked by resampling the pilot differences
  to simulate power at the final n and delta_live; the check cannot change delta_live.

## 5. Agent v2 design

- Update rule: every-visit Monte-Carlo toward the realised undiscounted return-to-go, applied once per eligible episode
  (section 6). Step size alpha = 1 / (1 + N(s,a))^0.9 (as tested in the experiment; to be confirmed in pre-registration), epsilon
  schedule and seeded tie-breaking unchanged. `gamma` is removed from the configuration; the configuration SHA-256 therefore changes.
- Versions: `AGENT_VERSION = cdp-adaptive-agent-v2`; Q-table format/version bump. The loader already refuses a table whose
  versions differ from the running code, so a v1 table cannot be loaded by v2 or the reverse. The v1 code path stays available,
  and rollback is "restore the previous image and the v1 table".
- Modes unchanged: shadow and act-frozen never learn; only act-learn updates.

## 6. Terminal and incomplete-session handling

**Eligibility.** A trajectory is applied to the table only if all of the following hold:

- E1 the mode was act-learn for **every** decision of the session (no mode change, no policy change);
- E2 the session reached exactly one terminal reason: `session_closed`, `inferred_timeout` or `contained`;
- E3 decisions form a contiguous sequence seq = 0..n-1 starting with the opening decision, with no gap, duplicate or reordering (section 7);
- E4 every decision has a closed transition with a finite reward, reward version and reward configuration equal to the running ones;
- E5 agent, state, actions and reward versions equal the table's versions;
- E6 the episode has not already been applied (at-most-once, section 7.4);
- E7 the original window partition is available (section 7.3).

**Incomplete trajectories are never partially applied.** A truncated return would bias the values of early states downward, so a
trajectory failing any condition is discarded whole, with a reason recorded in the episode ledger.

| Case | Behaviour | Eligible? | Ledger status |
|---|---|---|---|
| Normal closure (`cowrie.session.closed`) | the last window closes at the last row; transitions closed in order | yes | applied |
| Inferred timeout (1,500 s without events, D-168) | `end(..., inferred_timeout)`; later events for that session are ignored | yes | applied |
| Containment (guard action or `contained` flag) | terminal `contained`; no decision after containment; the final window is rewarded as today; flagged for analysis | yes | applied (contained = 1) |
| Unexpected disconnection (TCP drop, client crash) | Cowrie still emits `closed`, so it is the normal case | yes | applied |
| Cowrie process dies, no `closed` | falls under inferred timeout | yes | applied |
| Ingestion stall (no events arrive) | nothing happens until events resume; no terminal is invented | not yet | open |
| Missing controller result | existing rule: executed No-op with the failure penalty ('expired'); this is **not** a missing reward | yes | applied |
| Missing or invalid reward (exception, non-finite, version mismatch) | whole trajectory discarded; counter and alarm; no command text logged | no | discarded: reward_unavailable |
| Process crash or restart mid-session | resumed from the persisted session state (section 7); if that state is absent or fails validation, discarded | yes if recovered | applied or discarded: crash_unrecoverable |
| Graceful shutdown with open sessions | open trajectories are persisted, never flushed as terminal | not yet | open |
| Duplicate terminal event | the second is ignored (`ended` set, unique ledger key, applied-episode check) | n/a | no change |
| Late events after a terminal | ignored for learning, counted | n/a | late_events counter |
| Mode switched during the session | discarded (a session mixing policies is not on-policy) | no | discarded: mode_changed |
| Version or configuration mismatch | discarded | no | discarded: version_mismatch |
| Session with no decision | no trajectory | n/a | empty |
| Open for more than 2 x the inferred timeout | garbage-collected | no | discarded: stale |

Shadow and act-frozen sessions create no trajectories and never write to the table.

## 7. Persistence and restart recovery

### 7.1 What exists today (verified by reading the schema and the live database, read-only)

`adaptive_decisions` stores decision ID, step ID, session, kind (opening or command), mode, state ID and features,
permitted set, selected action, submitted flag, the table SHA-256 and the commit, decision, apply and effect times.
`adaptive_transitions` stores, **when a transition closes**, decision ID (primary key), session, state, selected and executed
action, result, reward, components, reason codes, reward version and configuration, next state, terminal flag and reason, the
update bookkeeping and creation time. In the live database 11,686 transition rows have 11,686 distinct decision IDs, and 1,503 are terminal.

### 7.2 Sufficiency check: the current records are **not** sufficient

Revision 1 proposed rebuilding trajectories from these rows. That was wrong in four ways:

| Gap | Why it matters | Required addition (additive migration; none applied now) |
|---|---|---|
| No per-session sequence number or previous-decision link | order rests on timestamps; a missing middle record is detectable only through the state chain | `seq` and `prev_decision_id` on decisions and transitions; `UNIQUE(session_id, seq)` |
| The open (last) transition exists only in memory | a crash loses the pending window | write-ahead row `adaptive_session_state` at each decision: pending decision, state, selected action, window start key, controller status |
| `SessionRewardState` and `FeatureMemory` are not persisted | the reward of the open window cannot be recomputed identically (caps and seen-sets depend on history) | store both (`to_dict` already exists for the reward state) in the same row, written in the same transaction as the decision |
| Window partition (which committed batch closed which window) is not stored | replay is not exact: in the 13C replay check, per-window rewards matched on 10,951 of 11,668 windows and session returns on 1,251 of 1,500 (largest difference 0.0013), because window cuts fall between different rows | persist the closing row key per transition and a table `adaptive_batches(batch_seq, end_key)` per committed ingestion batch, so recovery re-applies the **original** partition |

The stored reward is authoritative: a transition's reward is read from its row and is **never recomputed** during recovery.
A fifth addition, the update journal that makes the table update exactly-once, is specified in 7.4.

### 7.3 Recovery rule: exact or discarded

On start, for every open session (a state row without a terminal ledger entry): validate the record chain (7.5); reload reward
state, feature memory and the pending window; replay committed batches after the last processed batch using the stored partition.
If the partition or any record is missing or invalid, the trajectory is discarded (`partition_unrecoverable`,
`crash_unrecoverable`). There is no approximate update.

### 7.4 Exactly-once application across crashes: update journal protocol

The Q-table file and the SQLite database are separate stores, so a single atomic transaction is not available. Exactly-once is obtained
from an **idempotency token plus a write-ahead update journal**.

**Components**

- *Episode ID* = SHA-256 of (session ID, trajectory SHA-256, table version): the idempotency token.
- *Update journal* (SQLite, `synchronous=FULL`): `adaptive_update_journal(journal_seq PK, episode_id UNIQUE, session_id, trajectory_sha256,
  pre_table_sha256, deltas_json, status PREPARED | COMMITTED | ROLLED_BACK | DISCARDED | CONFLICT, created_at, committed_at)`.
- *Idempotent deltas*: `deltas_json` holds the **absolute post-values** (new Q, new visit count) for each (state, action), computed
  deterministically from the pre-table and the trajectory, not increments; applying them twice gives the same table.
- *Table document*: carries `applied_episodes` (the last 4,096 episode IDs) and `journal_seq`; written atomically (temporary file,
  fsync, rename, directory fsync). Checkpoints carry the same fields.
- One writer and a writer lock (as today), so at most one journal row is PREPARED at a time.

**Protocol at a terminal event**

1. Compute the deltas in memory (pure).
2. SQLite transaction T1: insert the journal row as PREPARED (durable).
3. Apply the deltas in memory; persist the table including the episode ID in `applied_episodes`.
4. SQLite transaction T2: mark the journal row COMMITTED and write the ledger row `applied` and the transition annotations, atomically.

**The two failure orders**

| Failure order | Crash point | State found at restart | Recovery |
|---|---|---|---|
| **A: table persisted, database not finalised** | after step 3, before T2 | journal PREPARED; the episode ID is **in** the table's `applied_episodes` | run T2 only; the update is **not** applied again |
| **B: database prepared, table not persisted** | after T1, before the table rename becomes durable | journal PREPARED; the episode ID is **not** in the table; table SHA-256 equals `pre_table_sha256` | re-apply the stored deltas (idempotent), persist the table, run T2 |
| **C: neither or both unclear** | table SHA-256 equals neither the pre-table nor a table containing the episode | journal PREPARED | journal set to CONFLICT; act-learn is refused (the service falls back to shadow) and an alarm is raised until the owner resolves it; nothing is guessed |
| **D: database says COMMITTED but the table lacks the episode** | cannot arise from the protocol (COMMITTED is written only after the table is durable); can arise from a lost write, a manual restore or an unmarked rollback | detected by the start-up reconciliation | same as C |

**Start-up reconciliation:** before accepting events, every PREPARED row is resolved as above, and the last min(4,096, all) COMMITTED rows
are verified against the table's `applied_episodes`. The rollback command marks the journal rows after the chosen checkpoint
ROLLED_BACK in the same operation, so an intentional rollback is never mistaken for corruption and rolled-back episodes are never re-applied.
Duplicate terminal events hit the journal's UNIQUE episode ID or the table's `applied_episodes` and become no-ops. A write error
(disk full) leaves the row PREPARED, learning stops (shadow) and recovery is attempted at the next start.

### 7.5 Detecting missing, duplicate and out-of-order records

- duplicates: primary key on decision ID, `UNIQUE(session_id, seq)`, ledger unique on (session, trajectory hash);
- missing: `seq` must be exactly 0..n-1; the count of act-learn decisions equals transitions plus at most one open row;
- out of order: `seq` order must agree with decision time and with commit time (non-decreasing); the chain `next_state_id(t) == state_id(t+1)` must hold; `prev_decision_id` must link;
- integrity: at the terminal event a trajectory SHA-256 over the ordered tuples (seq, decision ID, state, executed action, reward as an exact decimal string, terminal) is computed twice (from memory and from the stored rows) and the two must match.

### 7.6 Required tests (to be written during implementation)

**Mechanism.** No fault-injection code enters production modules (the banned-word and forbidden-name scans must stay valid). Tests run
the update sequence in a child process in which the persistence functions are patched to terminate the process immediately
(`os._exit`) at a named boundary; the test then restarts, recovers, completes the session and compares with an uninterrupted baseline.

**Learning-path restart tests** (recorded action script, so only the update is compared; the agent's exploration generator is
re-seeded from (seed, updates) at load by design, so later *selections* legitimately differ):

| # | Scenario | Acceptance |
|---|---|---|
| R1 | crash between decisions, idle session | table SHA-256 equals the uninterrupted run |
| R2 | crash mid-window (events committed, no decision yet) | same |
| R3 | crash after a decision, before the controller result is stored | same (the result becomes 'expired' exactly as uninterrupted) |
| R4 | crash after batch commit, before the decision step | same (catch-up uses the stored partition) |
| R5 | graceful restart during an active session | same |
| R6 | duplicate terminal event, replayed log | no second update |
| R7 | two interleaved sessions with a crash | each trajectory identical to its uninterrupted counterpart |
| R8 | missing, duplicated, reordered record or missing partition | trajectory discarded with the right reason, table unchanged |
| R9 | restart under a different mode or version | discarded with the right reason |

**Crash-injection tests at every persistence boundary of the update journal:**

| # | Boundary (crash immediately after) | Expected path |
|---|---|---|
| C0 | deltas computed, before T1 | no journal row; trajectory still open; redone from the session state |
| C1 | inside T1, before the SQLite commit | row absent (SQLite atomicity); same as C0 |
| C2 | T1 committed, before any table write | order B: re-apply deltas |
| C3 | temporary table file written, before fsync | order B; the temporary file is ignored and removed |
| C4 | temporary file fsynced, before rename | order B |
| C5 | rename done, before the directory fsync | **both** outcomes tested (rename visible, rename lost): order A or order B |
| C6 | directory fsync done, before T2 | order A: T2 only |
| C7 | inside T2, before the SQLite commit | order A |
| C8 | T2 committed, before in-memory cleanup | nothing to do; the session is not re-applied |
| C9 | crash **during recovery** after the table was re-saved, before T2 | order A on the second restart |
| C10 | during checkpoint creation | the table is intact; the checkpoint is ignored or recreated |
| C11 | during the rollback command | journal and table agree after completion or the rollback is refused; never half-applied |
| C12 | table lost or replaced by an older checkpoint without a rollback record | order D: CONFLICT, shadow, alarm |

For every boundary: (i) the final table SHA-256 equals the uninterrupted baseline; (ii) the episode is applied exactly once (one
entry in `applied_episodes`, one COMMITTED journal row, one ledger row, one set of transition annotations); (iii) no other episode is
lost or duplicated; (iv) the record-chain validation of 7.5 passes; (v) a second crash during recovery (each boundary repeated) gives the same result. Plus a seeded randomised campaign of
at least 1,000 trials with three interleaved sessions and random boundaries.

Pass criterion for R1 to R7: byte-identical table (SHA-256) and byte-identical ledger and transition rows apart from wall-clock columns.
Plus a lab check by the owner: restart ai-core during an active scripted session and compare with the harness expectation.

## 8. Warm-start generation, candidate selection, versioning and validation

The existing one-step table is **not** compatible with MC: its values are discounted, bootstrapped estimates; MC values are undiscounted
returns-to-go, and the loader refuses the version anyway. A new table is therefore generated from scratch with official tooling.

### 8.1 Generation

1. Implement MC in the repository agent (section 5) and its tests; run the existing 13C simulator tests.
2. Simulator pre-training (a new `t1_v2` entry point in the style of `scripts/phase13c/train.py`): **K = 10 independent training
   seeds** (0 to 9), each 30,000 train-split episodes (training ranges disjoint by seed, as in T1), epsilon 1.0 to 0.05, no initial
   table. The audit scratch tables are exploratory and are **not** bundles.
3. Export the selected candidate (8.2) as `artifacts/rl/cdp-adaptive-bundle-v2-<UTC>-<sha12>/` with a manifest (code hashes, versions,
   configuration, persona library hash, seed positions, episode counts, all K table hashes). Never touch the v1 bundles or evidence.

### 8.2 Candidate selection without leakage, and seed variability

Three disjoint simulator sets (section 10): **training** (train split), **selection** S2 (val 100000-100999), **confirmation**
S3a (val 110000-111399, in-range) and S3b (heldout 110000-111399, out-of-range, sealed).

1. All K tables are evaluated on **S2 only**, against `cdp-rule-v2`, on identical persona instances (so differences between tables
   are attributable to training).
2. **Frozen selection rule:** among tables whose S2 one-sided lower bound of (table minus rule) is at least -delta_sim, choose the one
   with the highest S2 mean; ties go to the lowest seed. If none qualifies there is no candidate: stage 2 fails, nothing goes live, and the
   gate is not relaxed.
3. The candidate (its SHA-256) is recorded and pinned **before** S3a or S3b is touched.
4. **One-shot confirmation:** the pinned script evaluates **all K tables** on S3a and S3b in a single run (each sealed set is read
   exactly once). The gate of 4.2 applies to the candidate only. The other K-1 results are reporting-only and cannot change the candidate.
5. **Live data never feed selection.** No re-selection after live results: if the candidate fails a live gate the outcome is REJECT;
   trying another seed needs a new pre-registration, fresh sets and an owner decision (a new round).

**Variability, reported separately (never merged into one interval):**

| Component | What varies | How it is computed |
|---|---|---|
| Training-seed variability | the K tables, on the **same** evaluation instances | per-table means and paired differences vs the rule on S2, S3a, S3b: mean, SD, min, max, and per-family spread |
| Evaluation-instance variability | persona instances, for one fixed table | paired bootstrap over instances, per table and for the candidate (10,000 resamples) |
| Selection effect | choosing the best of K | candidate's S2 mean minus its S3 mean, compared with the same quantity averaged over all K tables (winner's curse) |
| Recipe-level estimate | both | two-level bootstrap (resample tables, then instances) of the mean over K tables: what to expect from the recipe, labelled as such and not as the deployed claim |

The claim about the deployed table uses the instance-level interval of the candidate on the sealed sets; the recipe-level estimate
and the seed spread are context. For orientation, in the exploratory run the per-seed mean differences of 5 MC tables were +0.04 to +0.08
in-range and -0.03 to +0.04 out-of-range, so seed variation is of the same size as the effect being claimed.

### 8.3 Validation of the bundle

`validate-bundle`; loads under v2 and is refused by v1 code (and the reverse); finite values; value range between the minimum and
maximum observed session return; no state outside 0..539; per-state visit counts reported; determinism (a rerun with the same seeds gives a
byte-identical table, as T1 was reproduced); the visit-count cap (20) for the live warm start carries over and its effect with the
MC step size is documented in the pre-registration; the table is pinned by SHA-256 (`ADAPTIVE_QTABLE_SHA256`) for every act-frozen run.

## 9. Safety boundaries (unchanged) and live pre-flight

The agent gains no authority. The change touches only how the table is updated; it adds no action, parameter, import or I/O beyond SQLite
rows. Verified before every live stage:

- tests: classifier/controller/guard import isolation, banned-word and forbidden-function scans, `ai_core/adaptive` boundary test, action registry hash, `permitted_actions.json` hash, no containment entry, controller token gets 403 on the disconnect route;
- the agent module imports nothing from `controller`, `safety_guard`, the orchestrator or any subprocess or socket module.

**Safety Guard mode must be verified, not assumed, before any future live campaign.** Observed on 2026-11-26 (read-only, from the deployed `.env`): `GUARD_MODE=detect` and
`ORCHESTRATOR_MODE=shadow`. That is a snapshot and may change. Pre-flight checklist, recorded in a signed-off owner log for each live stage:

1. guard mode from `.env` **and** from the running guard's health endpoint (`lab_switch.sh status` output archived), with the owner's decision on `detect` or `enforce` for that run type;
2. executor health and an empty or expected blocked set;
3. Cowrie egress rule present, with the packet counter captured before and after each run (existing OT-19 practice);
4. permitted-actions and trigger files unchanged (hashes);
5. image IDs of cowrie, ai-core, controller and guard recorded **before** the run;
6. the agent mode and table SHA-256 match the stage plan.

If any item fails, the run does not start. Containment checks L14-3 and L14-6 are repeated if the mode is changed to `enforce`.

## 10. Experimental integrity

**Used or burned seed positions (not reusable for any confirmation):**

| Use | Split and positions |
|---|---|
| Live probes 0-10 | held-out personas, positions 2000-2039 |
| Live final evaluation | positions 2100-2219 |
| Live T3 action-effect study | positions from 3000 (70 persona instances) |
| Live T2 training blocks | train split from 200000 (1,500 sessions) |
| Stock and fidelity runs | fidelity split (140 paired seeds) |
| Simulator T0 and T1 validation | val positions 0-699 and 0-279 |
| Simulator one-shot held-out evaluation (D-317) | heldout positions 0-1399 |
| Audit experiment (exploratory) | val 20000-21399, 30000-30999, 50000-51399; heldout 8000-9399 |

**Fresh allocation proposed for this plan (to be pinned in the pre-registration):**

| Use | Split and positions |
|---|---|
| Simulator training, K = 10 seeds | train split, per-seed ranges as T1 |
| Simulator candidate selection (S2) | val 100000-100999 |
| Simulator confirmation, in-range (S3a) | val 110000-111399 |
| Simulator confirmation, out-of-range (S3b, sealed) | heldout 110000-111399, one-shot marker file, never read before the run |
| Live A/A (burned after use) | heldout 5000-5099 |
| Live pilot (burned after use) | heldout 5200-5399 |
| Live frozen probes | heldout 4000-4039 |
| Live training | train from 300000 |
| Live confirmation (sealed) | heldout 6000-7999 reserved; n from section 4.4 |

Rules: no tuning, selection, margin choice or sample-size choice on a sealed set; sealed sets are analysed exactly once, by a
frozen analysis script whose hash is in the pre-registration; the existing `train.py heldout` command and its marker are not reused; a new one-shot
command with its own marker is introduced. Reward v2, state v1, the nine actions, masking and the switch limit stay frozen. Arms
for the live final run use the same pinned table where applicable; arm order (sequential, as in 13C, or interleaved by block to
remove drift) is an owner decision, and the A/A run measures the drift either way.

## 11. Validation ladder (each stage has a gate and needs the owner's go-ahead)

| Stage | Content | Gate to proceed |
|---|---|---|
| 0 | governance, decisions, **approval of delta_sim and delta_live**, pre-registration v1 pinned | owner approval recorded and hashed |
| 1 | implementation and tests (sections 5-7, 9) including R1-R9 and C0-C12; no live action | D-150 suites green in both venvs; all tests pass; safety scans pass |
| 2 | simulator: K = 10 tables, selection on S2, candidate frozen, one-shot confirmation on S3a and S3b | simulator gate (4.2) for the candidate on both sets; variability reported |
| 3 | bundle generation and validation (section 8.3) | all validations pass |
| 4 | owner rebuilds ai-core; lab checks L15-1..8 and the six AC13C-6 safety checks; pre-flight (section 9) | all pass |
| 5a | live A/A (4.5) | sigma_AA and drift reported; drift rule applied |
| 5b | live pilot (4.5) | sigma_d, n and feasibility cap check; mean difference sealed |
| 5c | pinned script computes n; addendum pinned | addendum hash exists before confirmation seeds are touched |
| 6 | live arms: frozen versus act-learn from the same warm start with frozen probes (does live learning help?) | reported, not gated |
| 7 | live confirmation, once, then the frozen analysis | ACCEPT, REJECT or INCONCLUSIVE per 4.3 |

Stages 4 to 7 involve the VM, Kali and `sudo`, so they are owner-run or run per go-ahead as in 13C. The previous T2 took about 19 hours of lab time (about 25 s per session including probes).

## 12. Acceptance reporting (identical structure for stage 2 and stages 5-7)

[SIM] and [LAB] results are reported in **separate sections and never pooled**. Each section contains:

1. mean return per policy (candidate, `cdp-rule-v2`, Random, Static-A, and the v1 table for reference) with n;
2. paired differences against each comparator with 95% two-sided and one-sided lower bounds, and the decision label (PASS, FAIL, INCONCLUSIVE, SUPERIOR, NOT DISTINGUISHABLE);
3. per-persona-family table (P1 to P7) with n, means and paired differences, flagging families where the candidate loses;
4. variability reported **separately**: training-seed variability (all K tables on identical instances), evaluation-instance variability (bootstrap), the selected seed and the selection effect, and the recipe-level estimate (8.2);
5. learning curves: simulator validation return every 1,500 episodes per seed; live frozen probes at each checkpoint with intervals; training-block returns reported separately and labelled non-comparable;
6. action-use diagnostics (share of No-op, per-state collapse, forced-No-op share, states reached);
7. episode ledger summary (applied, discarded by reason, open) and the safety ledger (six AC13C-6 checks, egress counters, guard mode and triggers);
8. an explicit statement of every INCONCLUSIVE outcome and what it does and does not allow the project to claim; negative or neutral results are reported as they are;
9. provenance: code hashes, table SHA-256, image IDs, seed positions, pre-registration hash, analysis script hash.

## 13. Risks

| Risk | Mitigation |
|---|---|
| Sessions last up to 20 minutes, so updates arrive late | acceptable at the planned scale; probes use frozen tables |
| MC variance with a small live budget; seed-to-seed spread as large as the effect | simulator warm start; visit cap; K = 10 seeds; selection on a disjoint set; separate variability reporting; pilot-based sample size |
| Simulator-to-live gap larger than in the experiment | live stages 5 to 7; fidelity gate re-run if the extension changes |
| Restart handling adds write-ahead state, a journal and new tables | exact-or-discard rule; journal protocol (7.4); tests R1-R9 and C0-C12; additive migration with a pre-migration backup (existing mechanism), performed only after approval |
| Persona circularity persists | OT-13 human sessions and independent personas as a separate follow-up; results labelled accordingly |
| An INCONCLUSIVE live result, or a margin that is infeasible at the cap | planned for and reported as such; no extension, no looser margin, no re-selection without a new pre-registration |
| Rollback | keep the v1 code path and bundles untouched; restore the previous image and table; return to shadow |

## 14. Decisions still requiring owner approval

1. A new decision range and the entries for agent v2 (MC update, `gamma` removed, version bump).
2. Confirm that reward v2, state v1, actions v2, masking and the switch limit stay frozen.
3. **Approve delta_live = 0.3 (4.2.1) and delta_sim = 0.05 (or a stricter value) at stage 0**, before any A/A, pilot or confirmation data; confirm that the pilot never influences either margin.
4. The feasibility cap (1,200 paired sessions per arm) and the rule that the claim is not attempted above it.
5. Alpha (0.05 one-sided), power (0.80 or 0.90), minimum n = 120, the 10% inflation, the A/A size (100) and the pilot size (200).
6. The drift rule (0.1) that switches the confirmation to interleaved arms; otherwise sequential or interleaved by default.
7. Number of training seeds K (10 proposed) and the frozen selection rule of 8.2.
8. The MC step-size exponent (0.9 as tested) and the visit cap for the warm start.
9. The seed allocation in section 10 and the new one-shot marker for sealed sets.
10. **Crash consistency design (7.4):** the update journal table, `synchronous=FULL`, the `applied_episodes` tail length (4,096), the CONFLICT-to-shadow policy, and the crash-injection test list C0-C12.
11. Other schema additions (7.2) and the retention window (2 x inferred timeout) for open trajectories.
12. Safety Guard mode for each live stage (`detect` or `enforce`) and who signs the pre-flight log.
13. Whether superiority over the expert is attempted live at all (default: reported only).
14. Authorization to implement (stage 1) and, separately, each live stage.

## 15. Effort (rough)

Governance and pre-registration 0.5 day; implementation and tests (including R1-R9 and C0-C12) 2.5 to 3.5 days; simulator ladder 0.5 day;
bundle and lab checks 0.5 day; A/A and pilot 0.5 to 1 day; live arms and final evaluation 1.5 to 2.5 days of wall-clock depending on the sample size.

---

## Appendix A: Corrections

### Revision 3 (this revision, answering the owner's second review)

| # | Revision 2 | Revision 3 |
|---|---|---|
| 1 | delta_live "provisional, frozen after the pilot" | delta_live justified from the reward scale, the expert's previous live mean and measured action effects (4.2.1); approved and pinned at stage 0 **before** any A/A or pilot session; the pilot may only estimate variance; the pilot's mean difference is sealed; a feasibility cap replaces any post-hoc loosening; disclosure that delta_sim was proposed after exploratory results |
| 2 | one combined "A/A and pilot" step on the same seeds | three separate studies with distinct purposes, seeds and outputs (4.5); pilot and A/A excluded from the confirmatory dataset (fixed-sample design); drift rule and freeze order; n computed by a pinned script and pinned before confirmation seeds are touched |
| 3 | exactly-once by a table-held episode tail and a ledger status | write-ahead update journal with idempotent absolute-value deltas and episode-ID tokens (7.4); both failure orders and two further cases tabulated with recovery; start-up reconciliation; rollback interaction; crash-injection tests C0-C12 at every persistence boundary, including crash during recovery and both outcomes of a lost rename |
| 4 | five training seeds, "best seed" implied | K = 10 tables; selection on a disjoint set (S2) with a frozen rule; candidate pinned before sealed sets; one-shot evaluation of all K on the sealed sets; training-seed, evaluation-instance, selection and recipe-level variability reported separately; no live data in selection (8.2) |
| 5 | boundaries stated | authorisation statement in the header; decisions list extended to 14 items; no implementation, migration or live activity is authorised |

### Revision 2 (answering the first owner review)

| # | Revision 1 | Revision 2 |
|---|---|---|
| 1 | Section 5 required LB >= -0.05 and Section 6 required -0.3, unexplained | two margins with rationale, exact test and scope |
| 2 | "About 400 sessions detect +0.05 at SD 0.5" | retracted: 384 had no power term (50%); correct figures 619 (SD 0.5), 2,474 (SD 1.0), 25,325 (SD 3.2); non-inferiority separated from superiority |
| 3 | terminal reasons listed only | eligibility E1-E7 and a case table; no partial MC updates |
| 4 | trajectory "rebuilt from stored rows" | current rows shown to be insufficient; additions; exact-or-discard recovery; detection rules |
| 5 | "new warm start" in one line | generation from scratch, validation, v1 untouched |
| 6 | safety stated generally | invariants, tests, guard mode verification (observed `detect`) and pre-flight checklist |
| 7 | seed policy summarised | used-seed list, fresh allocation, sealed sets, new marker |
| 8 | reporting not specified | separate [SIM]/[LAB], intervals, per-family, curves, explicit INCONCLUSIVE |

## Appendix B: Planning-only statement

No implementation, training, database migration, deployment, rebuild, mode switch, configuration change, live experiment, commit or
push was performed for this revision. The only action was editing this document. Revision 2 is kept as a copy in the session
scratchpad, not in the repository. No source, configuration, schema, agent version, deployment file or existing evidence was changed,
and `git add -A` was not used. All figures quoted were produced earlier (the audit, the exploratory simulator experiment and
arithmetic over their outputs) and are unchanged.
