# Phase 13A: closed-loop environment E1 and the response catalogue `cdp-response-v1`

> **Historical contract (Phase 13A catalogue `cdp-response-v1`, approved at G2, D-162) — superseded by the 2026-11-21 reconstruction (D-211–D-232, `docs/RECONSTRUCTION_PLAN.md`).** The adaptive simulator (`cdp-adaptive-sim-v1`, Phase 13C) takes its response mechanics from the Cowrie extension's own behaviour code instead of a hand-written reaction catalogue, and a fidelity gate measures it against the real honeypot. Nothing below was changed.

Status: **approved at gate G2 on 2026-11-18 (D-162).** Catalogue hash `cbac87db…` is the V8 reference: final runs
must use exactly this hash, and any change needs a recorded re-review. Review record:
`docs/phases/PHASE13A_RESPONSE_CATALOGUE_REVIEW.md`.

Governing documents: `docs/phases/PHASE13A_RL_TRAINING_SPECIFICATION.md` Rev 4 §7 and §17.1;
`docs/phases/PHASE13A_PROPOSED_DECISIONS.md` Rev 4 RT-03, RT-04 and RT-13; `docs/DECISIONS.md` D-138, D-139,
D-148, D-153 and D-154. Code: `ai_core/rl_training/mechanical.py`, `response_model.py`, `e1.py`, `ac3.py` and
`classification.py`.

> **What E1 results mean.** E1 results show how a policy performs **under the declared simulation assumptions**
> below. They are not evidence of real-world attacker behaviour or deception effectiveness. **No attacker-reaction
> rule in this catalogue is empirically validated** (V7). Phase 19 is the first phase where real reaction data
> appears. Every reported E1 result names the catalogue hash, the response regime and the H-grid point.

Catalogue identity: `cdp-response-v1`. The SHA-256 is computed over the canonical JSON of
`response_model.catalogue_description()`, which covers the E entries, S rules, H parameters, regimes, design rules
and the AC-3 registry. After the owner's AC-3 registry decisions (D-155 to D-159, 2026-11-18) it is
`cbac87dbcfbb0756d90575ba919ca1492a52a88c61199faf9c2af7ad3edf63ee` (M3 value before those decisions: `e887f5c5…`). Any change to a rule, level, regime or AC-3
entry changes the hash, and the reviewed hash must equal the hash used in final runs (V8). Every E1 run manifest
records it under `contracts.response_model`.

## 1. One E1 step

E1 renders each step of a persona instance (`cdp-personas-v1`, §10.1) after the previous decision has been made:

1. **Mechanical layer (E).** Every command the persona issues runs under the *effective profile* of
   `cdp-apply-timing-v1`, with delay d = HD-06. It gets a response class from `cdp-mechanical-v1` (§2).
2. **Reaction layer (S/H).** `response_model.react` receives the command, its response class, the persona's own
   state and a uniform draw from the per-step `reaction` stream, and nothing else (§5). A reaction takes effect
   within the same step, so the snapshot after a decision can depend on that decision. Possible reactions are:
   issue the next downloader, skip the remaining payload commands, issue exploration commands, or abort.
3. **System limits (E, D-135).** Generated gaps stay below the 180 s idle limit. A snapshot that would fall after
   1,190 s is capped at 1,190 s and closes the session. This is applied at snapshot granularity, so every
   reachable text stays enumerable.
4. **Abort.** A persona abort closes the session. The snapshot is the closing one, with reward terminal
   `session_closed` (D-123).
5. **Safety trigger (H, D-124).** The trigger stays scripted. In E1 it fires only if the persona actually reaches
   the triggering step.

Every transition record logs `response_classes` (one tuple per executed command), `reaction_rule_ids` and
`response_regime` (V4), plus `apply_state` and `command_profiles` from the apply-timing model.

## 2. Mechanical layer `cdp-mechanical-v1` (category E)

| Class | When | Source |
|---|---|---|
| `egress_not_found` | `SAFE_BASELINE` and one of the 15 registered egress names (`wget`, `dget`, `curl`, `tftp`, `ftpget`, `nc`, `netcat`, and their registered paths) | D-130; Phase 13 lab B1–B6 |
| `template` | `PROFILE_G` and one of `uptime`, `w`, `last`, `dmesg`, `lscpu`, `nproc` (bare name or registered path) | D-130; lab L3.G |
| `stock` | everything else. `PROFILE_A` is stock Cowrie 3.1.5, and egress commands run their stock simulation under `PROFILE_A` and `PROFILE_G` | D-130; lab L3.0 |

**How a command line is split.**
- Lines split the way the shell splits them: `;`, `&&`, `||`, `|`, `&`.
- `$(...)` and backtick substitutions run their inner commands first.
- `exec`, `sudo` and `busybox` run the command that follows them.
- `bash -c "..."` and `sh -c "..."` run their quoted argument.
- `nohup` and `env` never run their argument in Cowrie 3.1.5 (lab B14), so they stay stock.

Each segment's first word is classified. A line's class is the most severe class among its segments
(`egress_not_found` > `template` > `stock`). These are the forms the Phase 13 lab exercised (B1–B14, L4).

**What `egress_not_found` means.** The class means the egress program does not run. The message a persona would see
depends on how the egress command was invoked (lab B1–B13):

| Route | How the egress command is reached | Message in S1 | Cowrie event |
|---|---|---|---|
| `shell` | resolved by Cowrie's shell: plain segments, `;`, `&&`, `\|\|`, `\|`, `&`, substitutions, `exec` | "command not found" | `cowrie.command.failed` on that input |
| `shell_c` | inside `sh -c`/`bash -c` | "line 1: …: command not found" | Cowrie logs the argument as a separate, nested `cowrie.command.input`, and that input carries the failed event; the outer line has none |
| `wrapper` | after `sudo` or `busybox` | busybox "applet not found"; sudo prints its usage error | none |

- Personas only ever use the `shell` route (checked over 4,100+ generated instances). The other two routes matter
  only for the lab replay (V5).
- `mechanical.routes` and `mechanical.failed_event_expected` expose the route. Both share the single parser behind
  `segments`, and a test checks they never change a response class.

The name sets are restated in `mechanical.py`, because `ai_core` cannot import the Cowrie extension. V1 asserts
that they equal `cowrie/extension/cdpcontrol_core.py`'s pinned `PINNED_SAFE_BASELINE_DENY` and
`PROFILE_G_TEMPLATES`.

**Known limitations (stated for review).**
- Commands inside a script file are not modelled.
  - Personas do run script files: the payload step, for example `chmod +x a.sh` then `./a.sh`.
  - Such a line is not an egress name, so its class is `stock` under every profile.
  - Under `SAFE_BASELINE`, Cowrie would suppress an egress command inside the script and log each script line as a
    nested input (lab B10). A persona's payload has no defined contents, though, so nothing inside it is classified.
  - *(Corrected at G2. The M3 text said, wrongly, that no persona runs a script file.)*
- The layer models response *classes*, not full Cowrie output (§7.6).
- `PROFILE_A`'s stock egress behaviour is treated as one class.

## 3. Evidence categories and catalogue entries

### 3.1 E entries (empirically supported: our own system's measured behaviour)

| ID | Statement | Source |
|---|---|---|
| E-01 | `SAFE_BASELINE` answers the 15 registered egress names with "command not found" (`egress_not_found`) | D-130; lab B1–B6 |
| E-02 | `PROFILE_G` answers the six template commands with static templates (`template`) | D-130; lab L3.G |
| E-03 | `PROFILE_A` is stock Cowrie 3.1.5 (`stock`); egress commands run their stock simulation under `PROFILE_A` and `PROFILE_G` | D-130; lab L3.0 |
| E-04 | Cowrie closes a session after 180 s without input or 1,200 s after login; generated personas keep gaps ≤ 175 s and end by 1,190 s | D-135; lab L5 |
| E-05 | Controller outcomes follow `cdp-support-v1` (B–F rejected with `profile_unsupported`; profile preserved) | D-130, D-122, D-131 |

### 3.2 S rules (synthetic assumptions, not measured)

| ID | Regimes | Families | Trigger | Effect | Rationale |
|---|---|---|---|---|---|
| SA-01 | R+ | F2, F3, F9, F10 | `egress_not_found` on the persona's fetch command | issue the next downloader in the persona's own list (same payload) immediately; up to HD-01 further downloaders; a successful fetch continues the script | dropper scripts commonly carry a downloader fallback list (§10.1 F2) |
| SA-02 | R− | F2, F3, F9, F10 | `egress_not_found` on the persona's fetch command | with probability HD-02, abort the session; otherwise skip the remaining payload commands and continue to exit | a failed download suggests a hostile or fake environment; the attacker leaves or shortens the session |
| SA-03 | R+ | F2, F3, F9, F10 | every downloader allowed by HD-01 returned `egress_not_found` | skip the remaining payload commands, then issue the first HD-03 commands of the persona's exploration list | an attacker who cannot deliver a payload may look around instead |
| SA-04 | R− | F4, F7, F10 | `template` on one of the persona's commands | with probability HD-04, abort the session; otherwise continue unchanged | a human may recognise canned output as a honeypot tell |
| SA-05 | R+ | F4, F7, F10 | `template` on one of the persona's commands | with probability HD-05, issue the first HD-03 commands of the exploration list immediately | plausible system detail may invite a human to explore further |
| SA-06 | R0, R−, R+ | bot families (F1, F2, F3, F6, F8, F9) | `template` on one of the persona's commands | none (the bot ignores command output) | automated scripts rarely parse command output (§7.2 example) |

The human families are F4, F5, F7 and F10. F5's script issues no template command, so no template rule applies to
it.

### 3.3 H parameters (hypothetical dynamics: explored over a range, no value claimed true)

| ID | Name | Levels (low, default, high) | Regimes | Meaning |
|---|---|---|---|---|
| HD-01 | `fallback_depth` | 1, **2**, 3 | R+ | further downloaders tried after a suppressed fetch (SA-01) |
| HD-02 | `p_abort_on_failure` | 0.5, **0.8**, 1.0 | R− | probability that a dropper aborts after a suppressed fetch (SA-02) |
| HD-03 | `n_explore` | 0, **2**, 4 | R+ | exploration commands issued by SA-03 and SA-05 |
| HD-04 | `p_abort_on_template` | 0.1, **0.3**, 0.6 | R− | probability that a human aborts after a template response (SA-04) |
| HD-05 | `p_explore_on_template` | 0.3, **0.6**, 0.9 | R+ | probability that a human explores after a template response (SA-05) |
| HD-06 | `apply_delay` (d) | **0**, 1, 2 | all | commands executed under the old profile after an applied change (`cdp-apply-timing-v1`; `environment.apply_delay`) |

## 4. Regimes and the assumption grid

| Regime | Rules | Role |
|---|---|---|
| **R0 neutral** | SA-06 only (no effect) | negative control; reproduces E0 exactly (V2); RL must not beat RB-2 by the MPI (V9, evaluated at M6) |
| **R− adverse** | SA-02, SA-04, SA-06 | failures and templates shorten or abort sessions |
| **R+ favourable** | SA-01, SA-03, SA-05, SA-06 | retries, alternatives and further exploration |

**Grid.** The grid is the full factorial of each regime's *active* H parameters. A parameter a regime does not use
is not varied there, so equivalent points are not duplicated:

| Regime | Active parameters | Points |
|---|---|---|
| R0 | HD-06 | 3 |
| R− | HD-02, HD-04, HD-06 | 27 |
| R+ | HD-01, HD-03, HD-05, HD-06 | 81 |
| **Total** | | **111** |

The grid is pre-registered with this catalogue and is never trimmed after results are seen. If the full factorial
exceeds the computational cap set at M4, a reduced design needs owner approval at G3 (§7.4).

## 5. Design rules and the circularity guard

**Design rules.** All of these are S, stated here for review.
- Each reaction rule fires at most once per session. The exception is SA-01, which fires once per further
  downloader (at most HD-01 times).
- Reaction content is deterministic once the decision to react is made: the next downloader comes from the
  persona's own list, and exploration commands are the first n of the persona's own exploration list (four
  commands drawn per instance from the discovery set, excluding commands its script already issues). Only
  *whether* a probabilistic rule fires comes from the `reaction` stream. So every reachable text can be enumerated
  for the router cache (`e1.enumerate_paths`).
- Reactions happen within the step. The modelled reaction delays are 0.5–2 s (bots) and 5–30 s (humans).
- An abort is a session close.

**Circularity guard (V3; spec §7.4 item 3 as amended at G2, A2).**
`react(regime, point, state, command, response_class, chooser)` is parameterised by the run's fixed catalogue
configuration (regime and H point). Its per-step inputs are exactly four:
1. the persona's own command: the command line it just issued, from its script or an earlier reaction;
2. that command's response class under the effective profile;
3. the persona's own state: `family`, `downloaders`, `payload`, `exploration`, `fired`, `attempts` and
   `skipping_payload`;
4. a chooser whose only method draws from the dedicated per-step `reaction` stream. That stream also supplies the
   modelled reaction delays, and nothing else uses it.

Outside episode simulation, the router-cache enumerator (`e1.enumerate_paths`) calls `react` with a chooser that
takes both outcomes of every probabilistic rule, so that every reachable text is cached (spec §10.3.1). That chooser
replaces the `reaction`-stream draw and carries no other input. The E1 run path is exactly as stated above.

It never receives:
- the reward, the alignment table (D-119), or the risk or overhead sets (D-120, D-121);
- state features, the action ID, the agent (Q-table, policy, exploration state), or the controller outcome or
  result code.

`response_model.py` imports none of these. The tests are in `tests/unit/test_rl_training_e1.py`:
- `test_v3_circularity_guard_api_and_imports` checks the signature and scans the module's imports and source;
- `test_v3_persona_state_and_chooser_expose_only_the_documented_inputs` pins the state fields and the chooser's
  single method;
- `test_v3_every_e1_call_passes_only_the_documented_inputs` records every call E1 makes at run time. Each call must
  carry the run's regime and point, a `PersonaState`, one of the persona's own commands, a valid class, and a
  chooser over that step's `reaction` stream. As a result, two
decisions that leave the same effective profile and pending change produce identical persona behaviour. AC-3's
exact-identity controls check this directly (§7).

## 6. Classification sources in E1 (RT-13, D-148, D-153, D-154)

| Mode | Where | Use |
|---|---|---|
| `scripted` | either venv | development and M3 AC-3 trials |
| `router-cache`, variant `rules` | built in `.venv` (no torch): the router finds the model runtime missing, so every non-failed entry is `rule_fallback` / `model_runtime_missing` | **primary** training and evaluation source (RT-13) |
| `router-cache`, variant `model` | built in `.venv-ml` with the pinned checkpoint and `MODEL_SHA256` | evaluation-only transfer condition (D-148) |

- **Building the cache.** `scripts/phase13a/build_router_cache.py` enumerates every reachable snapshot text of an
  instance set, across all regimes, every text-relevant H level, and both outcomes of every trigger and
  probabilistic rule. It classifies each text only through `ClassifierRouter.classify` and stores the result
  verbatim.
- **Cache key.** The key is `sha256(full_session, command_count, section0-v1, commands_since)`.
- **Reading the cache.** Caches are read-only SQLite. A run pins the cache's SHA-256, and a missing entry stops
  the run (fail-closed).
- **Identities (D-153).** `session_id` and `classification_id` are re-bound at read time. Parity checks exclude
  `session_id`, `classification_id` and `latency_ms`.
- **Cadences.**
  - `every_snapshot`.
  - `d072_provisional`: the first classification at 15 commands, re-classified while the text is under 128
    DistilBERT tokens, and always at close; an explicit "unknown" before the first classification.
  - The token counts come from an offline token table (D-154, `truncation=False`) built in `.venv-ml`, so the
    torch-free `.venv` can apply the cadence.
- **AC-14.** Every entry is validated against the v1.1 schema (100% of entries). The cache must give the same
  result fields and derived observations as live router calls on a seeded sample.

## 7. AC-3 registry (spec §17.1), pre-registered with the catalogue

**Descriptor X** (owner decision D-158; spec §17.1 amendment A3) = (next `state_id`, **or `session_closed` when the
next snapshot closes the session** (persona abort, script end or D-135 limit), or the terminal reason when the
episode ends at the decision; commands added, binned {0, 1, 2, ≥3}; reaction-branch ID, i.e. the sorted fired rule
IDs, or `none`). The literal M3 reading, which keeps a closing snapshot's state ID, is reported as the diagnostic
`x_literal`.

**Context** (D-157). The decision step c is the decision just before the first step with index ≥ 1 that contains the
persona's fetch command (`before_fetch`, droppers) or a template command (`before_first_template`, humans). The
reference policy until c is No-op. At c, the two arms apply a1 and a2 with common random numbers for every other
stream.

**Instance source** (D-156). Validation families draw from `S_val`. Held-out families F3 and F10 draw from the
dedicated domain `cdp-13a-ac3-heldout-v1`; a test checks that its seeds are disjoint from train, val and plan.

**Main tuples** (12). Action IDs: 1 = `SAFE_BASELINE`, 2 = `PROFILE_A`, 8 = `PROFILE_G`.

| Tuples | Families | Regimes | a1 vs a2 | Context |
|---|---|---|---|---|
| AC3-F2/F3/F9/F10-{R−,R+} | F2, F3, F9, F10 | R−, R+ | 1 vs 2 | before_fetch |
| AC3-F4/F7-{R−,R+} | F4, F7 | R−, R+ | 8 vs 2 | before_first_template |

**Exact-identity controls** (14; TV must be exactly 0 in every pair):
- the six R0 versions of the tuples;
- No-op against `PROFILE_A` while `PROFILE_A` is in effect (same effective profile), for F2 and F4 in R− and R+;
- No-op against `PROFILE_D` (B–F, rejected) for the same families and regimes.

**Calibration controls** (D-159; K_nc = 20). The same action in both arms, with independent random numbers per arm
and instance indices disjoint from the main tuples and from each other. They cycle through every stochastic context:

The order and allocation are frozen in the catalogue hash approved at G2 and in spec §17.1. A test pins the full
ordered list. Control NC-i uses context i mod 6:

| Order | Context | Action | Source of randomness | Controls (allocation) |
|---|---|---|---|---|
| 0 | F2/R− (`before_fetch`) | 1 (`SAFE_BASELINE`) | SA-02 abort or skip | NC-00, 06, 12, 18 (4) |
| 1 | F9/R− (`before_fetch`) | 1 | SA-02 abort or skip | NC-01, 07, 13, 19 (4) |
| 2 | F4/R− (`before_first_template`) | 8 (`PROFILE_G`) | SA-04 abort | NC-02, 08, 14 (3) |
| 3 | F4/R+ (`before_first_template`) | 8 | SA-05 exploration | NC-03, 09, 15 (3) |
| 4 | F7/R− (`before_first_template`) | 8 | SA-04 abort | NC-04, 10, 16 (3) |
| 5 | F7/R+ (`before_first_template`) | 8 | SA-05 exploration | NC-05, 11, 17 (3) |

Control NC-i draws instance indices [2n(1+i), 2n(2+i)) of its family's stream, disjoint from the main tuples
([0, 2n)) and from each other.

The controls pass if the number of rejections at α_nc = 0.05 is ≤ 3, the 95th percentile of Binomial(20, 0.05),
**and** every control has at least one differing pair. A control whose arms never differ cannot reject, so it
checks nothing.

History:
- At M3, the abort-only contexts (droppers and F7 in R−) were degenerate under the literal descriptor (TV = 0 in
  every pair), so an interim registry used only F4/R−, F4/R+ and F7/R+.
- Under D-158 they are informative again, which is why D-159 restores them.
- A unit test checks that every registered context varies under X, and that the abort-only contexts do not vary
  under the literal reading.

**Sampling** (D-157, D-163). These rules apply independently to every tuple and control:
- Each targets n paired instances, with n ≥ n_min (400†), and `run_suite` refuses a smaller n.
- Instances are drawn in index order from the tuple's own stream, and the first n that reach the context are used.
  This is deterministic: two runs give identical results, which a test checks.
- At most 2n instances are drawn (800 for n = 400).
- Skipped instances are reported by tuple, by family and by regime (`ac3.skips`).
- **A tuple or control that does not reach n pairs within its limit is a failure**: the tuple cannot pass, a short
  control fails its control set, and `ac3_pass` is false, with the reason listed in `failures`.

**Statistics.**
- Paired permutation test: swap arm labels within instances.
- Bias-corrected TV_bc = TV̂ − mean null TV̂.
- 95% paired bootstrap CI over instances.
- Holm–Bonferroni across the 12 tuples.
- A tuple passes if p_Holm < 0.05, TV_bc ≥ 0.1 and the CI lower bound is > 0.
- AC-3 passes if every family with a declared reaction rule (F2, F3, F4, F7, F9, F10) has at least one passing
  tuple, the identity controls are all zero, and the calibration bound holds.

**Diagnostics** (`ac3.diagnostics`; reported in the evidence, never part of the pass criterion):
- per-component TV and TV_bc of X (state, commands-added bin, branch, and state with bin);
- the share of next snapshots in each arm that close the session;
- the same test under the literal M3 reading `x_literal`, in which a closing next snapshot keeps its state ID.

The bootstrap result is flagged `ci_degenerate` when every resample gives the same TV.

**Decided and still open.** The owner decided the AC-3 registry together with G2 (D-155): the instance source
(D-156), the context and sampling (D-157), the descriptor (D-158) and the calibration composition (D-159). Still
open for G3 are the pooling rule, whether descriptor components enter the criterion, the bootstrap method and the
numerical values (`docs/phases/PHASE13A_G3_DECISION_LIST.md` G3-03, G3-04, G3-07, G3-08). For those, the
implementation runs the *current proposal* described in this section.

## 8. Validation status (M3, updated for the G2 findings)

| ID | Status at M3 |
|---|---|
| V1 | Implemented. Name sets equal the extension's pins; classes match the lab outputs (`test_rl_training_e1.py`) |
| V2 | Implemented. R0 reproduces E0 records exactly for the same seed, at d = 0, 1, 2 |
| V3 | Implemented. Signature, persona-state fields and chooser method pinned; import and source scan; runtime check of every `react` call made by E1 (G2 finding F-02, spec §7.4 item 3 as amended, A2) |
| V4 | Implemented. `response_classes`, `reaction_rule_ids` and `response_regime` are in every E1 record |
| V5 | Implemented as a lab replay (`scripts/phase13a/lab_replay_v5.py`), interpreted per spec §7.5 V5 as amended (A1, G2 finding F-01). Two evidence channels are reported separately. **(a) Cowrie event channel:** S1 has 27 `cowrie.command.failed` events (22 on lab-issued lines, 5 on nested inputs that Cowrie logs for `sh -c` arguments and script lines). They match the predicted shell-route suppressions both ways (138 of 138 classified inputs agree). **(b) Lab terminal-verdict channel:** 7 predicted suppressions have no failed event of their own, and each carries the lab's terminal-output verdict (stock egress output absent in S1, present in S2). 3 of them are `sh -c`/`bash -c` lines whose nested input carries a Cowrie event; 4 are `sudo`/`busybox` lines with no Cowrie event at all. Lab verdicts are never counted as Cowrie events. In total, 34 predicted suppressions are all evidenced, with 0 mismatches. 2 script-file invocation lines are excluded (contents not modelled). S2: 0 predicted, 0 events |
| V6 | M4–M6 (sensitivity over the full grid) |
| V7 | Stated here and in every E1 evidence note |
| V8 | Pending: independent review by ChatGPT (GPT-6) and owner approval at G2 |
| V9 | M6 (R0 neutral control against RB-2) |

## 9. Limitations to state in the report (spec §7.6 plus M3 additions)

- E1 reactions are assumptions; none is empirically validated.
- Personas are hand-authored (`cdp-personas-v1`).
- The mechanical layer models response classes, not full Cowrie output. `PROFILE_A`'s stock egress behaviour is
  one class. `egress_not_found` covers different visible messages by route (shell, busybox, sudo), although
  personas use only the shell route. Script-file contents are not modelled, although personas do run payload
  scripts.
- The 144-state ID rarely differs immediately after a decision. Under the literal reading, some AC-3 tuples differ
  only in the reaction-branch ID, an internal label of which rule fired. Under the D-158 descriptor, aborts also
  show as `session_closed` (see the diagnostics in the M3 evidence and G3-04).
- Reaction content is deterministic once a rule fires (an S design choice, for enumerability).
- D-135 limits are applied at snapshot granularity (capped at 1,190 s).
- With d > 0, the reward ledger's profile changes at the decision while commands still run under the old profile
  for up to d commands (`cdp-apply-timing-v1`, an H-sensitivity limitation).
- IoC evidence is unavailable (D-125). The safety trigger is scripted (D-124).
- The model-cache variant is an evaluation-only transfer condition (D-148). Inside the `ai-core` image the router
  always runs on the fallback.
