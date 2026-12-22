# Adaptive RL agent contract: observation, decision points, reward, learner and live loop

**Status:** approved starting design (owner, 2026-11-21; D-215, D-216, D-221 to D-226). **§1–§4 and §6 are implemented in `ai_core/adaptive/` by Phase 11 v2 [IMPL]** (2026-11-22; exact cut-offs and semantics in D-252, D-253 and D-255; **the state is frozen unchanged by the Phase 13C T0 state gate, D-318 [SIM]**). **§5 is implemented in `ai_core/adaptive/reward.py` by Phase 12 v2 [IMPL]** (2026-11-22; operational definitions in D-265 to D-268; **calibrated in the Phase 13C simulator and frozen as `cdp-adaptive-reward-v2` with novelty weight 0.8, D-319 [SIM]**). **§7–§8 (live loop, modes, records, API) are implemented in `ai_core/orchestrator/` and `ai_core/api/` by Phase 15 v2 [IMPL]** (2026-11-22; semantics in D-275 to D-287: P(s) is No-op only while the controller is unreachable, requests use action-request schema 2.0, and act-frozen pins its table with `ADAPTIVE_QTABLE_SHA256`). Its mechanics are lab-verified in OT-11 (D-289) [LAB]; nothing about learning success is claimed. Values marked *provisional* are starting parameters (OI-R1, OI-R2, OI-R9); they are frozen at the gates named in the phase specs. The v1 contracts (`RL_OBSERVATION_QLEARNING.md`, `REWARD_FUNCTION.md`, `RL_TRAINING.md`) are history.

**Evidence labels** (D-226): **[IMPL]** implemented and unit-tested; **[SIM]** measured in the simulator under the declared persona population; **[LAB]** measured against the real Cowrie in the isolated lab. Nothing is claimed about real-world attackers.

## 1. Episode and decision points (D-222)

- **Episode:** one Cowrie session, from successful login to `cowrie.session.closed`, inferred timeout (D-168) or containment.
- **Decision point:**
  - (a) the first committed ingestion batch after a `cowrie.login.success` for the session (the opening decision);
  - (b) every committed ingestion batch that adds at least one `cowrie.command.input` to an active, non-contained session.

  At most one decision per session per batch.
- **Not a gate:** classification. A decision never waits for DistilBERT. When a usable classification exists, it refines the stage feature (§2).
- **Latency:** each decision records the batch commit time, the decision time, the controller's applied time and the timestamp of the first subsequent command handled under the new profile. Action-to-effect latency is reported, not assumed.

## 2. Observation `cdp-adaptive-state-v1` (D-221; frozen unchanged at the state gate, D-318)

Every feature is computed from stored rows of the session (events, commands, latest usable prediction, controller-confirmed active profile). Event time is used throughout, so replays agree.

| Feature | Values | Provisional rule |
|---|---|---|
| `stage` | RECON, PAYLOAD, POST | Monotone non-decreasing within a session.<br>**PAYLOAD** when any of these is observed: a command of an egress class (even denied or offline), `cowrie.session.file_upload`, `scp`/`sftp` upload, a binary or encoded drop (`echo -e '\x…'`, `base64 -d >`), or `chmod +x` on a file.<br>**POST** when any of these is observed: execution of a file in a writable directory, a persistence indicator (crontab, authorized_keys, `systemctl enable`, rc files, `useradd`), defense evasion (`history -c`, `rm` of shell history or `/var/log`, `chattr`, `kill` of monitoring), an impact indicator (password change, `cdp-behavior-v1` B-PW-001, or system-wide destruction such as a recursive `rm` of `/` or a top-level system directory, `mkfs` or `dd` to a disk; D-255), `exec_simulated`, or a usable classification with Execution, Impact, Persistence or Defense Evasion (only from the D-072 checkpoint on; early `display` classifications, D-424, are never read).<br>Otherwise **RECON** |
| `tempo` | UNKNOWN, AUTOMATED_LIKE, INTERACTIVE_LIKE | UNKNOWN below 3 commands. AUTOMATED_LIKE when the median gap between consecutive commands is under 1.0 s, or 3 or more commands share one second. Otherwise INTERACTIVE_LIKE. Re-evaluated each decision |
| `last_reaction` | NONE, PROGRESSED, REPEATED_OR_RETRIED | Over the commands since the previous decision. NONE if there are none (the opening decision is NONE). PROGRESSED if at least one has a command type (`cdp-cmdtype-v1`) new to the session. Otherwise REPEATED_OR_RETRIED |
| `engaged` | NO, YES | YES once the session has any `decoy_access`, `lure_followed`, `download_simulated` or `exec_simulated` event |
| `profile_family` | BASELINE, SAFE, ENGAGE, LURE, FRICTION | From the controller-confirmed active profile, never from the request: A or no entry → BASELINE; SAFE_BASELINE → SAFE; B, G → ENGAGE; D, E → LURE; C, F → FRICTION |
| `risk` | SAFE, RISKY | `cdp-behavior-v1` over the session's `section0-v1` text (Phase 11 v1 indicators, reused unchanged) |

Encoding: mixed radix in the listed order (stage most significant). `state_id` = (((((stage·3 + tempo)·3 + last_reaction)·2 + engaged)·5 + profile_family)·2 + risk), giving 0–539. The derivation record keeps every feature's inputs and reason codes. Reachability and coverage are measured in the simulator. The state gate may merge values (for example tempo UNKNOWN into INTERACTIVE_LIKE) before the first live learning run, under a new version string.

## 3. Permitted set and selection (D-216, D-224)

- P(s) is the set of action IDs that the controller's policy permits for the session's risk level, intersected with the controller's bound actions (from its `/api/v1/health`). No-op is always in P(s).
  - If the switch limit currently forbids a profile change, P(s) = {0}.
  - If the action would select the already-active profile, it is treated as No-op.
- **Selection:** in `act-learn`, ε-greedy over P(s); ties are broken uniformly at random with the agent's own seeded RNG. In `act-frozen` and `shadow`, greedy (ε = 0).
- **ε schedule** (provisional): simulator pre-training decays exponentially from 1.0 to 0.05. Live `act-learn` starts at 0.2, decays to a floor of 0.05, and is configurable per run.

## 4. Learning update (D-216)

The transition tracker keeps at most one pending transition per session: (s, a_exec, decision time, window start).
- **At the next decision point:** r = reward over the window (§5); s′ = the new state; target = r + γ·max over a′ ∈ P(s′) of Q(s′, a′).
- **At close, inferred timeout or containment:** target = r (terminal).
- **Update:** Q(s,a) ← Q(s,a) + α·(target − Q(s,a)), with α = 1/(1+N(s,a))^0.8, visit-count based (provisional; constant α = 0.1 as a studied alternative), and γ = 0.9 (provisional).
- **Executed action.** a_exec is the action the controller actually applied: a rejected, failed or expired request is an executed No-op, and its failure penalty enters r. Shadow decisions are never used for updates.
- **Only `act-learn` updates.** Every update is recorded: s, a_exec, r and its components, s′, terminal flag, old and new Q, α and N.

## 5. Reward `cdp-adaptive-reward-v2` (D-223; values frozen by the Phase 13C T0 calibration, D-319)

*v2 (owner, 2026-11-22, D-319):* `download_simulated` is no longer engagement, and the novelty weight is 0.8. Configuration `cdp-adaptive-reward-config-v1` SHA-256 `985bd78ca8dab484e6aa59bb3d6b90694e120b994a4c092f3f97128d178b15cc`.

The window runs from the decision's ingestion commit to the next decision point or to the episode end. Only telemetry with event time inside the window counts.

| Component | Definition | Weight | Cap |
|---|---|---|---|
| `novelty` | Command types (`cdp-cmdtype-v1`) new to the session | +0.8 each (D-319) | 3 per window, 15 per session |
| `engagement` | Distinct new (event type, target) among `decoy_access`, `lure_followed`, `exec_simulated`. Not `download_simulated` (v2, D-319): it is the honeypot's answer to the attacker's own command, and it paid bots that never react | +2.0 each | 2 per window, 8 per session |
| `ioc` | New indicators: URLs and hosts from network commands (any mode), hashes of uploaded files (`cowrie.session.file_upload`); lure contacts count under `engagement` only. Read from the command text, so the mode that answered never matters; a wget/curl URL gives a URL and a host; the deception address space (D-237) is never an IoC (D-265) | +1.0 each | 2 per window, 8 per session |
| `dwell` | min(Δdwell / 120 s, 1), Δdwell = increase in event-time duration within the window | +0.5 | 1,200 s of credited dwell per session (Cowrie's limit, D-135, made an explicit cap by D-266), so at most 5 |
| `switch_cost` | The decision applied a profile change | −0.25 | — |
| `action_failure` | The request was rejected, failed or expired | −1.0 | — |
| `inconsistency` | `cdp.deception.inconsistency` events | −1.0 each | 2 per window |

Per-window bounds by construction: −3.0 ≤ r ≤ +8.9 (a profile change and a failed request exclude each other; the contract's original −3.25 stays a loose bound); per session the positive terms sum to at most 41 (D-266, with the D-319 values). Rows before the opening decision are marked seen but earn nothing: the tracker passes them as the reward state's history (D-267).

**Deliberately excluded:**
- any table of "right" profiles per phase (the cause of the 13A/13B tie);
- terms that depend on the profile alone;
- rewards or penalties for containment;
- safety terms. Safety is enforced by D-218, D-224 and D-225, not priced.

**Known bias, to be monitored:** engagement events can occur only under the profile that produces them, so the agent is rewarded for choosing the deception the attacker then uses. That is the intended adaptive behaviour. Action-frequency and per-state collapse checks (playbook Phase 12 rule) are mandatory in every run report.

## 6. Persistence, checkpoints, bundles

- **Live table:** `$STATE_DIR/adaptive/qtable.json` (`cdp-adaptive-qtable-v1`). It holds the state, action and reward versions, the configuration SHA-256, Q-values and visit counts per reached state, counters and a payload SHA-256. Writes are atomic (temporary file, fsync, rename).
- **Checkpoints:** every K updates (provisional K = 200) and at mode changes, to `$STATE_DIR/adaptive/checkpoints/<UTC>-<sha12>.json`. Each one is registered in `agent_checkpoints`.
- **Rollback:** `python -m ai_core.adaptive.cli rollback --to <checkpoint>` while ai-core is stopped. It is a validated copy, recorded in the log.
- **Bundle** (`cdp-adaptive-bundle-v1`, for warm start or frozen evaluation): `qtable.json` plus `manifest.json` (provenance: commit, configuration, persona set, seeds, episode counts, SHA256SUMS). A bundle loads only if every version field matches the running code. `act-frozen` requires a bundle or a checkpoint pinned by SHA-256 in the configuration.

## 7. Modes and orchestration (D-215)

| Mode | Decides | Submits | Learns | Use |
|---|---|---|---|---|
| `off` | no | no | no | Ingestion only |
| `shadow` | yes (greedy) | no | no | Dry run against live traffic |
| `act-frozen` | yes (greedy, pinned table) | yes | no | Frozen evaluation; Phase 19 conditions |
| `act-learn` | yes (ε-greedy) | yes | yes | Live learning (Phase 13C) |

Baseline policies for evaluation (D-215) are selected with `ADAPTIVE_POLICY=static-a|random|rule-v2` together with `act-frozen`; the default policy is the agent. `rule-v2` is the expert rule `cdp-rule-v2` (provisional; frozen in the Phase 19 pre-registration):
- a RISKY state with stage POST → `PROFILE_F`;
- stage PAYLOAD → `PROFILE_B`;
- otherwise RECON, INTERACTIVE_LIKE → `PROFILE_E`;
- otherwise RECON → `PROFILE_D`;
- otherwise No-op.

Submission to the controller runs on a bounded worker queue, so ingestion never waits on the controller (R-10). A full queue records the decision as `failed / queue_full`.

## 8. Records and API (Phase 15 v2)

Tables `adaptive_decisions`, `adaptive_transitions` and `agent_checkpoints` (additive migration). Read endpoints:
- `/api/v1/sessions/{id}/decisions` (extended with state features, permitted set, selected and executed action, reward components);
- `/api/v1/agent/status` (mode, versions, table SHA-256, ε, counters);
- `/api/v1/agent/transitions`;
- `/api/v1/agent/learning` (aggregates per episode).

## 9. Training and evaluation hooks (D-226)

The same `ai_core.adaptive` code runs in three places:
- the Phase 13C simulator, as an offline library call with the simulator supplying events;
- the live loop (ingestion supplying events);
- frozen evaluation.

The simulator's response mechanics import the extension's pure behaviour core, and the persona programs are shared with the live runner, so the simulator and the honeypot cannot drift apart silently. The fidelity gate measures any remaining gap (Phase 13C).

## 10. Claims discipline

- "The agent learned X" requires a learning curve on held-out personas with a confidence interval, labelled [SIM] or [LAB].
- "Action X changes attacker behaviour" requires a paired [LAB] comparison (Phase 13C RQ1).
- "RL beats a baseline" is decided only in the pre-registered Phase 19 evaluation, which is not authorized for execution yet.
- Negative or neutral results are reported as they are.
