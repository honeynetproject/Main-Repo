# Phase 13A: independent review record for the E1 response catalogue (gate G2)

**Status: GATE G2 PASSED. The owner approved it on 2026-11-18 (D-162) after a final verification pass (D-163).**
- Approved catalogue: `cdp-response-v1`, SHA-256 `cbac87db…`.
- Findings F-01 and F-02 are resolved (D-160, D-161).
- The AC-3 registry was decided together with G2 (D-155 to D-159).

The approval is the owner's. The implementing session only records it (§8). The reviewer's own confirmations and
conclusion (§3, §7) were never supplied to the implementing session, so they are not reproduced here. The owner's
approval was given with those items open (§6). Nothing here is a fabricated reviewer answer or date.

Spec references: `docs/phases/PHASE13A_RL_TRAINING_SPECIFICATION.md` Rev 4 with the G2 amendments A1–A2
(approved 2026-11-18, D-160, D-161) and amendment A3 (D-155 to D-159): §7.4 ("Independent review"), §7.5 V5 and V8, §17.1,
§19 gate G2, AC-15. Decisions: D-138, D-139 (RT-03, RT-04), D-155 to D-159.

## 1. Identification

| Item | Value |
|---|---|
| Catalogue under review | `cdp-response-v1` |
| Catalogue SHA-256 (current, for approval) | `cbac87dbcfbb0756d90575ba919ca1492a52a88c61199faf9c2af7ad3edf63ee` (`response_model.catalogue_sha256()`, 2026-11-18). It includes the owner's AC-3 registry decisions D-156 to D-159 |
| Catalogue SHA-256 history | `e887f5c59600eb20c8f88d01d1dcd1145d06bdcdfe1a6ee5d30aa397811be188` at the end of M3; unchanged by the F-01/F-02 resolution; replaced by the hash above when D-156 to D-159 changed the AC-3 registry (descriptor text, context and sampling text, instance-source text, calibration composition). No reaction rule, H parameter, level or regime changed |
| Mechanical layer | `cdp-mechanical-v1` (`ai_core/rl_training/mechanical.py`). Gained an invocation-route report for V5; response classes unchanged (§4, F-01) |
| Independent reviewer (named by the owner, precondition 5, D-139) | ChatGPT (GPT-6) |
| Author of the catalogue and implementing session | Claude Code (Phase 13A implementing session); not the reviewer |
| Source of findings F-01, F-02 | the owner's G2 instruction in chat, 2026-11-18, relaying the outstanding review findings |
| Review date | *(to be entered from the reviewer's record)* |
| Evidence | `docs/phases/evidence/phase13a_m3.json`, SHA-256 `98e56f1b6c73e9d1ebc3be3789613a83fa3b201206a2382d7c5163932a8ea6d6`, regenerated 2026-11-18 under catalogue `cbac87db…` at base `071a254` (working tree not clean: uncommitted 13A work and the two pre-existing untracked Phase 10 files) |
| Review package | `docs/RL_RESPONSE_MODEL.md`; `ai_core/rl_training/response_model.py`, `mechanical.py`, `e1.py`, `ac3.py`; `scripts/phase13a/lab_replay_v5.py`; `tests/unit/test_rl_training_e1.py`, `test_rl_training_v5.py`, `test_rl_training_ac3.py`; the evidence file above; G3 items in `docs/phases/PHASE13A_G3_DECISION_LIST.md` |

V8 requires the reviewed catalogue hash to equal the hash used in final runs. The owner chose to decide the AC-3
registry together with G2 (D-155), so `cbac87db…` is meant to be final. The registry delta from `e887f5c5…`
(listed above) has to be reviewed before approval, which is open item 4 in §6. Any later change needs a recorded
re-review.

## 2. Agreed V5 interpretation (finding F-01)

V5 checks the mechanical layer against the Phase 13 lab. It does so through **two evidence channels that are
reported separately and never merged into one "observed" count** (spec §7.5 V5, amendment A1).

**(a) Cowrie event channel.** This is the only evidence Cowrie itself records.
- The inputs that carry a `cowrie.command.failed` event must equal, both ways, the inputs with a predicted
  suppression resolved by Cowrie's own shell (route `shell`).
- For `sh -c`/`bash -c` arguments and for each line of an executed script, Cowrie logs a nested
  `cowrie.command.input` event. These nested inputs follow the same rule.

**(b) Lab terminal-verdict channel.**
- Every predicted suppression without its own failed event must carry the lab's own verdict for that exact command:
  the egress program's stock output signature is absent in S1's terminal output and present in S2's
  (`scripts/phase13/cowrie_lab_test.py`).
- These verdicts are terminal-output comparisons, **not Cowrie events**.

**Phase 13 lab, S1** (`SAFE_BASELINE` for most of the session; `validation.V5` in the evidence):

| Quantity | Count | Channel |
|---|---|---|
| Input events | 140 (135 lab-issued, 5 nested inputs logged by Cowrie) | — |
| `cowrie.command.failed` events | **27**: 22 on lab-issued lines, 5 on nested inputs (3 `sh -c` arguments, 2 script lines) | (a) Cowrie events |
| Agreement of (a) with the shell-route prediction, both ways | 138 of 138 classified inputs | (a) |
| Predicted suppressions without their own Cowrie event | **7** | (b) lab verdicts |
| — `bash -c "tftp"`, `sh -c "ftpget"`, `bash -c "exec nc"` | 3: no event on the outer line; their nested input carries a Cowrie failed event, already counted in the 27 | (b), with Cowrie evidence through (a) |
| — `busybox wget`, `/bin/busybox nc`, `sudo wget`, `sudo /usr/bin/curl` | 4: no Cowrie event of any kind; the lab verdict is the only evidence | (b) only |
| Predicted suppressions in total | **34** = 27 with their own event + 7 evidenced by verdicts; 0 mismatches | (a) + (b) |
| Script-file invocation lines (lab B10) | 2, excluded: their contents are not modelled. Their nested script lines are classified normally | — |

S2 (stock) has 0 predicted suppressions and 0 failed events. **V5 holds under this interpretation.**

This matches the owner's framing: 27 Cowrie events, 7 further verdict-evidenced suppressions, 34 combined. One
refinement found while resolving F-01 needs the owner's confirmation:
- 3 of the 7 (`sh -c`/`bash -c`) are also evidenced by a Cowrie event on their nested input.
- Only 4 (`sudo`/`busybox`) rest on the lab verdict alone.

## 3. Confirmations required by spec §7.4

The reviewer's answers were not supplied to the implementing session. The owner should enter them from the
reviewer's record. The implementer's evidence is listed to support each one.

| # | Confirmation | Reviewer's answer | Implementer's supporting evidence |
|---|---|---|---|
| C-1 | Every rule's category (E/S/H) is correct, and nothing S or H is presented as E | *(not yet recorded)* | `RL_RESPONSE_MODEL.md` §3; `test_catalogue_structure_and_grid` |
| C-2 | The circularity guard holds | *(not yet recorded)* | F-02 resolution (§4); the three V3 tests; AC-3 identity controls, 14 of 14 exactly 0 under the D-158 descriptor, also on the literal descriptor and the closing flags |
| C-3 | The regimes are genuinely neutral (R0), adverse (R−) and favourable (R+) | *(not yet recorded)* | `RL_RESPONSE_MODEL.md` §4; V2 (R0 ≡ E0, 480 of 480 episodes) |
| C-4 | The H-grid covers plausible ranges (HD-01 to HD-06; 111 points: R0 3, R− 27, R+ 81) | *(not yet recorded)* | `RL_RESPONSE_MODEL.md` §3.3 and §4 |

## 4. Findings and dispositions

| Finding | Subject | Disposition | Verified result |
|---|---|---|---|
| **F-01** | V5 event-channel mismatch: 27 `cowrie.command.failed` events against 34 predicted suppressions. Terminology mixed Cowrie events with the lab's wrapper verdicts | **RESOLVED** (2026-11-18) | See below |
| **F-02** | Reaction API specification mismatch: spec §7.4 said the reaction function receives "a tuple of response classes and persona state", but the implementation also passes the persona's own command and a reaction-stream draw | **RESOLVED** (2026-11-18) | See below |

### F-01: what was found, changed and verified

**What was wrong.** The M3 replay (`lab_replay_v5.py` v1) had three defects:
1. It merged both channels into one count: "observed = failed event or lab verdict".
2. It attributed each failed event only to the input immediately before it, so it could not see nested inputs.
3. It described all 7 suppressions without their own failed event as "wrapper forms which Cowrie suppresses without
   a failed event". That is wrong for the 3 `sh -c`/`bash -c` lines, whose nested inputs do carry Cowrie failed
   events.

The spec's V5 text equated predicted suppressions with failed events, which the lab data contradicts for the 7.

**What changed.**
- **`mechanical.py`.** A single parser now reports each segment's invocation route (`shell`, `shell_c`,
  `wrapper`). `segments()`, `routes()`, `failed_event_expected()` and `shell_c_arguments()` all derive from it.
  Response classes are unchanged: the before/after outputs of `segments`, `response_classes` and `response_class`
  are identical on 264 commands, covering every persona command from more than 5,000 generated instances, every
  lab input event, and edge cases.
- **`lab_replay_v5.py` (format `cdp-13a-v5-replay-v2`).**
  - Nested inputs are attributed to their outer line.
  - The Cowrie event channel is a two-way check against `failed_event_expected`.
  - Every predicted suppression without its own event must have the lab verdict. The verdict channel is matched
    by item ID and exact command, not by parsing check text.
  - The output reports the channels under separate keys and never calls a verdict an event.
- **Spec amendment A1** (§7.5 V5; approved 2026-11-18, D-160), plus `RL_RESPONSE_MODEL.md` §2 and §8 and
  `RL_TRAINING.md` §12.7.
- **Tests.**
  - `tests/unit/test_rl_training_v5.py` (new): routes for 12 lab forms, routes never change classes, and
    synthetic replay accounting with 4 negative cases. Each negative case makes V5 fail:
    - a wrapper suppression without its verdict;
    - an unpredicted failed event;
    - a missing shell-route failed event;
    - a failed event on a wrapper line.
  - `test_v5_lab_replay_predicts_every_failed_event` was updated to assert the channel counts above.

**Verified.** The evidence regenerated, with `validation.V5.v5_holds = true`, the counts in §2, and 0 mismatches.

### F-02: what was found, changed and verified

**What was wrong.** The documentation, not the code. `react(regime, point, state, command, response_class,
chooser)` has received the persona's own command and a `reaction`-stream chooser since M3. The command is needed
to tell the fetch command apart, and the chooser decides probabilistic rules. The spec's wording omitted both.

**What changed.**
- **Spec amendment A2** (§7.4 item 3 and the circularity guard; approved 2026-11-18, D-161). It states the four
  per-step inputs:
  - the persona's own command;
  - its response class;
  - the persona's own state;
  - a dedicated `reaction`-stream draw.

  The regime and H point are stated as fixed configuration. The forbidden inputs are kept, and "the agent (Q-table,
  policy, exploration state)" is named explicitly.
- A matching note in `PHASE13A_PROPOSED_DECISIONS.md` RT-04, the `response_model.py` docstring (it omitted the
  command), and `RL_RESPONSE_MODEL.md` §5.
- **Tests.** Two new tests in `test_rl_training_e1.py`:
  - `test_v3_persona_state_and_chooser_expose_only_the_documented_inputs` pins the seven state fields and the
    chooser's single method;
  - `test_v3_every_e1_call_passes_only_the_documented_inputs` records every `react` call in E1 episodes in R− and
    R+. It asserts there are exactly 6 positional arguments: the run's regime and resolved point, a
    `PersonaState`, one of the persona's own commands, a valid class, and a chooser bound to that step's
    `reaction` stream (state equal to `step_random(master, reaction, episode, step)`).
- Checked by search: the `reaction` stream is used only for rule-firing draws and reaction delays.

**Verified.** The tests pass and the catalogue hash is unchanged.

### Additional observations by the implementing session (not reviewer findings)

| ID | Observation | Disposition |
|---|---|---|
| I-01 | The M3 statement "no persona runs a script file" was wrong. Personas run payload scripts (`./a.sh`); their class is `stock`, and script contents are not modelled | Corrected in `mechanical.py` and `RL_RESPONSE_MODEL.md` §2 and §9. No behaviour change |
| I-02 | `egress_not_found` means "the egress program does not run". The visible message differs by route: the shell prints "command not found", busybox "applet not found", sudo its usage error. Personas use only the shell route | Documented (`RL_RESPONSE_MODEL.md` §2). No behaviour change |
| I-03 | Under the literal M3 descriptor, AC-3 tuples F9-R−, F7-R− and F4-R− differed only in the reaction-branch component (state+commands TV_bc 0.000, 0.000, 0.069) | Under the decided descriptor (D-158), X without the branch differs in every tuple (TV_bc ≥ 0.242). Whether that enters the criterion is still G3-04 |
| I-04 | X could not show a persona abort as such, because the closing snapshot keeps its state ID | **Decided:** D-158 (closing next snapshot shown as `session_closed`) and D-159 (calibration composition). Regenerated AC-3: all 12 tuples pass (X TV_bc 0.848–0.923); calibration 1 ≤ 3 rejections, all 20 controls informative (106–193 differing pairs); identity controls all exactly 0; min n = 400 |
| I-05 | All 12 main-tuple bootstrap CIs are single points (`ci_degenerate`), because TV̂ = 1 in every resample | G3 decision G3-07 (open) |

### Template items Q-1 to Q-13 (M3) and where they stand

- **Q-1** (V5 reading): resolved by F-01; see §2.
- **Q-2** (wrapper handling) and **Q-10** (D-135 at snapshot granularity): implementer evidence in
  `RL_RESPONSE_MODEL.md` §2 and §1. The reviewer's view has not been recorded.
- **Q-3** (deterministic reaction content), **Q-4** (at-most-once rule), **Q-5** (rule precedence), **Q-6** (SA-06)
  and **Q-11** (HD-06 levels {0, 1, 2}; spec Q16): the reviewer's view has not been recorded. They form part of the
  catalogue that the owner approves at G2.
- **Q-8, Q-9, Q-12, Q-13**: decided by the owner together with G2: D-156, D-157, D-158, D-159.
- **Q-7** (pooling): open, G3-03.

## 5. Decision-register entries

**Recorded** (owner decisions, chat, 2026-11-18): D-155 (AC-3 registry decided with G2), D-156 (held-out
instance source), D-157 (context and sampling), D-158 (descriptor: closing next snapshot as `session_closed`) and
D-159 (calibration composition). Spec §17.1 amendment A3.

**Recorded at G2 approval** (owner, chat, 2026-11-18, "I approve G2, perform one final verification pass"):
D-160 (A1), D-161 (A2, with the final-verification wording correction), D-162 (gate G2) and D-163 (sampling,
calibration registry and domain namespace requirements from the final verification). Their contents:

| ID | Content |
|---|---|
| D-160 | Spec §7.5 V5 amendment A1 (G2 finding F-01). V5 uses two separately reported channels: Cowrie `cowrie.command.failed` events, checked both ways against shell-route suppressions, nested inputs included; and the lab's terminal-output verdicts for predicted suppressions without their own Cowrie event. Verdicts are never counted as Cowrie events. Phase 13 lab S1: 27 events; 7 verdict-evidenced suppressions (3 `sh -c` lines with a nested Cowrie event, 4 `sudo`/`busybox` lines with none); 34 in total. Adds the invocation-route report to `cdp-mechanical-v1`, with no class change |
| D-161 | Spec §7.4 amendment A2 (G2 finding F-02). The reaction function's per-step inputs are the persona's own command, its response class, the persona's own state and a dedicated `reaction`-stream draw, with the regime and H point as fixed configuration. The forbidden inputs are unchanged, and the agent's state is named explicitly |

## 6. Items open at G2 approval and how they stand

1. Owner approval of the catalogue (`cbac87db…`), the regimes, the grid and amendments A1/A2: **given 2026-11-18
   (D-162).**
2. The reviewer's confirmations C-1 to C-4, review date and conclusion (§3, §7): **not supplied to the implementing
   session.** The owner approved with them open, recorded as owner-accepted (D-162). The owner can still add the
   reviewer's text.
3. The reviewer's view on Q-2 to Q-6, Q-10 and Q-11: **not supplied.** These items are part of the approved
   catalogue (D-162).
4. The reviewer's re-check of the AC-3 registry delta `e887f5c5…` → `cbac87db…` (descriptor D-158, context and
   sampling D-157, instance-source text D-156, calibration composition D-159): **not supplied.** Owner-accepted by
   the G2 approval (D-162).
5. **Still open for G3:** the other AC-3 items (pooling G3-03, component criterion G3-04, bootstrap method G3-07,
   numerical values G3-08) and every other G3 item (`PHASE13A_G3_DECISION_LIST.md`).

**Final verification pass (2026-11-18, D-163).** The owner asked for verification of four areas:
- *Held-out domain isolation.* `cdp-13a-ac3-heldout-v1` is registered in `splits.DOMAINS`. Separator-free domains
  make it the first field of every seed preimage, so it never shares a preimage with train, val, plan or test. This
  was checked structurally, without deriving any test seed. Empirically, there are no seed or content overlaps with
  train, val and plan, and test derivation must include it in `check_disjoint`.
- *AC-3 sampling.*
  - Target n = 400, with n ≥ n_min enforced.
  - An independent limit of 800 draws per tuple and control.
  - A shortfall is a failure (`ac3_pass`).
  - Skips are reported by tuple, family and regime.
  - Selection is deterministic (a test reruns it and compares).
  - Evidence: no shortfalls, min n 400, `ac3_pass` true.
- *Calibration controls.* The order and the 4/4/3/3/3/3 allocation over all six contexts are written into spec §17.1
  and pinned by a test. Both were already in the approved hash.
- *A1/A2.* Both were checked against the implementation and evidence. A1 matches the replay and the S1 counts. A2
  matches the API, the state fields, the chooser and the stream use; one sentence was made exact (D-161). Neither
  amendment affects the catalogue or its hash: the catalogue description contains no mechanical, route or replay
  content, and its circularity statement predates and matches A2.

Gaps found and fixed in this pass, none of which changes the approved hash:
- a shortfall did not fail its tuple;
- skips were not reported by family, by regime, or for the controls;
- n ≥ n_min was not enforced;
- the domain was not registered in the split namespace;
- the allocation was not written in the spec;
- one A2 sentence was imprecise.

## 7. Reviewer's conclusion

*(To be entered from the reviewer's record.)*

## 8. Owner approval (gate G2)

**APPROVED.** The owner's words, in chat: "I approve G2, perform one final verification pass" (2026-11-18). The
final verification pass is recorded in §6 and D-163.

| Item | Value |
|---|---|
| Approved catalogue SHA-256 | `cbac87dbcfbb0756d90575ba919ca1492a52a88c61199faf9c2af7ad3edf63ee` (`cdp-response-v1`; the V8 reference for final runs) |
| Regimes and grid | R0, R−, R+; 111 points (R0 3, R− 27, R+ 81) |
| Amendments A1 (V5) and A2 (§7.4) | approved (D-160, D-161) |
| V5 interpretation of §2, including the 3 + 4 split | approved (D-160) |
| Open items accepted by the owner | §6 items 2–4: reviewer text and delta re-check not supplied to the implementing session |
| Decision | **G2 passed** (D-162) |
| Date | 2026-11-18 |
| Evidence at approval | `docs/phases/evidence/phase13a_m3.json`, SHA-256 `98e56f1b6c73e9d1ebc3be3789613a83fa3b201206a2382d7c5163932a8ea6d6`; D-150 regression `.venv` 1633 passed / 52 skipped, `.venv-ml` 1728 passed, 0 blocked opens |
| Decision-register entries | D-155 to D-159 (AC-3 registry), D-160 to D-163 (this approval) |
