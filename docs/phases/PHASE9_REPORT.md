# Phase 9 — ClassifierRouter and Rule-Based Fallback: Verification Report

**Date:** 2026-11-08 · **Base commit:** `b8b6668` (nothing committed yet) · **Decision: READY** (limitations in §11; none hidden)  
**Design references:** `docs/CLASSIFIER_ROUTER.md`, `docs/CLASSIFICATION_RULES.md`, D-064 to D-070 in `docs/DECISIONS.md`.  
**Evidence:** `docs/phases/evidence/phase9_rule_evidence.json`, `docs/phases/evidence/phase9_router_benchmark.json`.  
The plan, with all seven decisions, was approved by the project owner in chat on 2026-11-08 ("Approve as proposed").

## 1. What was implemented

- **`ClassifierRouter.classify(session_id, command_text, metadata)`** is the single interface (`ai_core/classifier/router.py`). It returns a typed `ClassificationResult` that conforms to schema v1.1 and never raises.
- **Phase 8 reuse.** The router uses the Phase 8 `SessionClassifier` unchanged: it is loaded once, the text is passed through verbatim, and Phase 8 does all tokenisation and truncation. The router then checks the output against the model contract before accepting it.
- **Deterministic rule fallback** (`ai_core/classifier/rules.py`). It has 23 literal-pattern rules, each selected from measured evidence. It never emits `Harmless`, and when no rule matches the result is `uncertain`.
- **Common result contract** (`ai_core/classifier/result.py`). It distinguishes:
  - a valid model result (including `Harmless`);
  - an uncertain model result, optionally with supplementary rule evidence;
  - a degraded rule-fallback result;
  - a fallback result where no rule matched;
  - an explicit failure, for invalid input or when no classifier is available.

  Invariants are enforced both in the dataclass and in the JSON Schema.
- **Failure handling.** Every genuine failure mode routes to the fallback, or to an explicit failure when the fallback itself can't run:
  - start-up: runtime missing, artifact missing, artifact invalid, load error, smoke check failed;
  - per request: tokenizer error, inference error, timeout, busy, invalid output.
- **Timeout.** A worker-thread watchdog enforces it, with at most one inference in flight. The start-up smoke check has its own budget.
- **Health.** `health()` reports `distilbert` / `rule_fallback` / `unavailable` mode, the model state, failure reasons and counters.
- **Logging.** One structured line per classification. Failure warnings are rate-limited. Session text and inference exception messages are never logged.
- **Phase 8 loader** (approved, D-069). Tokenizer and forward-pass exceptions are now re-raised as typed `TokenizationError` / `InferenceError`.

## 2. Entry gate (spec §3)

| Item | Evidence | Result |
|---|---|---|
| Phase 7 and 8 suites before Phase 9 | `./.venv-ml/bin/python -m pytest -q -rs` → 111 passed. `.venv/bin/python -m pytest -q -rs` → 68 passed, 2 skipped (torch absent) | PASS |
| Phase 7 exposes cumulative `full_session` (`section0-v1`), keyed by Cowrie session ID, updated per event | `ai_core/sessions/manager.py`. `test_active_session_is_reclassified_as_its_cumulative_text_grows` classifies an active session after each new command | PASS |
| `MODEL_CONTRACT.md` complete: input, preprocessing, labels, multi-label sigmoid, threshold 0.5; loader verified against training outputs; CPU tested | Phase 8 report READY. Re-verified through the router: max \|Δp\| 4.77e-7 on the 24 TEST reference samples | PASS |
| Real artifacts present and loadable | `RESCUED_checkpoint.pth`, pinned by SHA-256 `d2087f59…bb9ee1`, loads in `.venv-ml` | PASS |

## 3. Files

| Path | Status | Why |
|---|---|---|
| `ai_core/classifier/router.py` | new | ClassifierRouter, settings, health, timeout watchdog, rate-limited failure log |
| `ai_core/classifier/result.py` | new | Result dataclass with invariants, enums, metadata, builders |
| `ai_core/classifier/rules.py` | new | Rule engine, table validation, the 23-rule catalogue |
| `ai_core/classifier/__init__.py` | modified | Exports the router API. The package is still importable without torch |
| `ai_core/classifier/errors.py`, `loader.py` | modified | `TokenizationError` / `InferenceError` (D-069). Behaviour for valid input unchanged; Phase 8 tests 43/43 |
| `phase0_contracts/schemas/classification-result.schema.json` | modified | v1.0 → v1.1 (D-064) |
| `docs/CLASSIFIER_ROUTER.md`, `docs/CLASSIFICATION_RULES.md` | new | Routing, failure behaviour, result semantics, rule catalogue, limitations |
| `docs/DECISIONS.md` | modified | D-064 to D-070 and the test-tooling note |
| `docs/MODEL_CONTRACT.md` | modified | One row documenting the typed loader errors |
| `.env.example` | modified | Commented `CLASSIFIER_TIMEOUT_MS` and `CLASSIFIER_MAX_INPUT_CHARS` defaults |
| `scripts/phase9/rule_evidence.py`, `router_benchmark.py` | new | Rule selection evidence and latency benchmark |
| `docs/phases/evidence/phase9_*.json` | new | Their outputs (27 KB and 2 KB). They contain statistics and patterns only, no session text |
| `tests/classifier_fakes.py` | new | Shared controlled fakes (stubs) |
| `tests/unit/test_router_unit.py`, `test_rules.py`, `test_result_schema.py` | new | 122 + 80 + 58 tests |
| `tests/integration/test_router_real.py`, `test_router_isolation.py` | new | 20 real-artifact tests and 6 isolation tests |
| `docs/phases/PHASE9_REPORT.md` | new | This report |
| `docs/phases/PHASE9_SPECIFICATION.md` | status line only | Set to verified, with a pointer here |

**Not changed:**
- Phase 7 modules, the database schema and the Phase 7 tests (including the guard tests);
- `compose.yaml`, `ai_core/Dockerfile`, the Cowrie configuration;
- the dashboard and controller placeholders;
- the real model files.

The deletions of `README.md` and `README_PHASE4.md` and the untracked playbook `.docx` were already in the working tree and are not part of this work. **Test tooling:** `jsonschema 4.25.1` was installed into the git-ignored `.venv-ml` (approved). It is not a runtime dependency.

## 4. Routing flow and result schema

The full flow diagram and the result table are in `docs/CLASSIFIER_ROUTER.md` §2–3. In short:

| Outcome | method / status |
|---|---|
| Invalid request | `none` / `failed` (`invalid_input`). Neither the model nor the rules are called. |
| Valid model output, at least one label ≥ 0.5 | `distilbert` / `ok` |
| Valid model output, no label ≥ 0.5 | `distilbert` / `uncertain`. Rules may add evidence (`distilbert_with_rule_evidence`) but never change labels or scores. |
| Genuine model failure, a rule matched | `rule_fallback` / `degraded` |
| Genuine model failure, no rule matched | `rule_fallback` / `uncertain` |
| Model failed and rules unavailable or raising | `none` / `failed` |

**Schema compatibility evidence:**
- Every result kind validates against the v1.1 schema with `jsonschema` Draft 2020-12 and its format checker (`test_every_result_kind_conforms_to_the_schema`, 10 kinds).
- 17 inconsistent documents are rejected (`test_schema_rejects_inconsistent_documents`). Examples: rule scores labelled as model probabilities, `Harmless` from the fallback, labels on a failed result, a null session ID outside `invalid_input`, an extra field, `schema_version` 1.0.
- 20 inconsistent dataclass constructions raise (`test_invariants_reject_inconsistent_results`).
- Every result produced in the real-artifact tests is validated, including the results from the child-process restart.

## 5. Rule catalogue

There are 23 rules: Persistence 5, Discovery 13, Execution 3, Defense Evasion 2, and none for Impact, Other or Harmless.

- **Selection.** 47 candidates were proposed from ATT&CK before any measurement. A rule was kept only if it reached precision ≥ 0.95 with support ≥ 50 on the 186,428 non-TEST rows and its behaviour plausibly indicates the label. One candidate passed the numbers but was rejected on behaviour: `curl` labelled as Execution.
- **Whole fallback on the TEST split** (informational, never tuned on):

  | Label | Precision | Recall |
  |---|---:|---:|
  | Persistence | 0.987 | 1.000 |
  | Discovery | 0.9996 | 0.998 |
  | Execution | 0.9999 | 0.975 |
  | Defense Evasion | 0.969 | 0.959 |

  0.25% of TEST sessions match no rule.
- **Reproducibility.** Re-running the evidence script reproduces the committed JSON exactly, apart from the date. It exits 1 if the code and the evidence disagree.

Limitations are listed in `CLASSIFICATION_RULES.md` §7. The main ones:
- rules can't emit Impact, Other or Harmless;
- campaign dominance inflates the measured precision;
- `chmod` → Execution follows the dataset's labels, while ATT&CK classes chmod as Defense Evasion;
- common admin commands produce false positives.

## 6. Tests executed

**Environment:** Ubuntu 26.04.1 LTS, kernel 7.0.0-42, Intel i7-10850H, Python 3.14.4, pytest 9.2.0. `.venv-ml` has torch 2.14.0+cpu, transformers 5.16.1 and jsonschema 4.25.1. `.venv` is standard library plus pytest, with no torch, mirroring the stdlib-only ai-core image. Every command below was run on the final code.

| # | Command | Exit | Result |
|---|---|---|---|
| T1 | `./.venv-ml/bin/python -m pytest -q -rs -p no:cacheprovider` (full suite, real artifacts) | 0 | **397 passed, 0 failed, 0 skipped** (58.3 s) |
| T2 | `.venv/bin/python -m pytest -q -rs -p no:cacheprovider` (no torch, no jsonschema) | 0 | **301 passed, 0 failed, 36 skipped**: 27 schema-conformance tests (jsonschema absent) and 9 torch tests, each with its reason printed |
| T3 | Phase 9 only: `./.venv-ml/bin/python -m pytest -q tests/unit/test_router_unit.py tests/unit/test_rules.py tests/unit/test_result_schema.py tests/integration/test_router_real.py tests/integration/test_router_isolation.py` | 0 | **286 passed** |
| T4 | Phase 7 regression: `.venv/bin/python -m pytest -q tests/unit/test_parser_normalizer.py tests/unit/test_fullsession.py tests/integration/test_sessions.py tests/integration/test_follower.py tests/integration/test_replay_e2e.py` | 0 | **68 passed** (the same 68 as before Phase 9) |
| T5 | Phase 8 regression: `./.venv-ml/bin/python -m pytest -q tests/unit/test_classifier_unit.py tests/integration/test_classifier_real.py` | 0 | **43 passed**: 21 stub, 22 real-artifact, including the 24-sample parity test |
| T6 | `./.venv-ml/bin/python scripts/phase9/rule_evidence.py --out docs/phases/evidence/phase9_rule_evidence.json` | 0 | `production_matches_selected: true`. A second run reproduces the file |
| T7 | `./.venv-ml/bin/python scripts/phase9/router_benchmark.py --out docs/phases/evidence/phase9_router_benchmark.json` | 0 | See §9 |
| T8 | `python3 -m compileall -q ai_core scripts/phase8 scripts/phase9 tests` | 0 | OK. No linter or type checker is configured in the repo, so none was run. An AST check for unused imports found two, which were fixed |

The unit tests use **controlled fakes** (`tests/classifier_fakes.py`). They prove the routing logic but not the real checkpoint; the real-artifact claims rest on `test_router_real.py`.

### Spec §11 coverage

| Spec item | Test(s) | Kind |
|---|---|---|
| Model loads once; no reload on repeated calls | `test_model_is_loaded_once_at_initialisation_and_never_again`, `test_repeated_failures_never_trigger_reloads_or_retries`; real: `test_requests_never_reload_the_checkpoint` (torch.load, from_pretrained and hashing patched to raise) | fake + real |
| Input preprocessed by Phase 8, not duplicated | `test_text_reaches_the_phase8_adapter_unchanged`, `test_router_does_not_reimplement_preprocessing_or_model_code`; real: router scores equal the direct adapter to within 1e-6 on every snapshot | fake + static + real |
| Label order and semantics; multi-label preserved | `test_valid_model_output_keeps_label_order_and_probabilities`, `test_multilabel_output_is_preserved`; real: `test_router_reproduces_the_original_training_evaluation` | fake + real |
| Valid Harmless is a normal model result, no fallback | `test_valid_harmless_is_a_normal_model_result_and_does_not_invoke_rules`; real: `test_valid_harmless_from_the_real_model_is_not_a_fallback` and the snapshot test | fake + real |
| Latency and model version populated | `test_latency_and_model_version_are_populated`; real snapshot test (`model_version` = pinned identity) | fake + real |
| Model files missing; companion artifact missing | real: `test_real_artifact_faults_route_to_a_marked_fallback` (missing checkpoint, missing `vocab.txt`, missing `config.json`); fake equivalents | real + fake |
| Corrupt or incompatible checkpoint | real faults: garbage file, first 8 MiB of the real file, wrong head shape (6×768), corrupt `config.json`, wrong SHA-256 pin | real |
| Model load exception | `test_start_up_failures_leave_ai_core_running_in_fallback_mode` (RuntimeError, MemoryError, ImportError, OSError); runtime missing: `test_missing_torch_runtime_routes_to_fallback`, plus genuinely in `.venv` | fake + real (no torch) |
| Inference exception; tokenizer exception | `test_per_request_model_failures_route_to_fallback`; real loader with stub parts: `test_loader_wraps_tokenizer_exceptions_without_echoing_input`, `test_loader_wraps_forward_pass_exceptions`, `test_router_over_real_loader_routes_tokenizer_and_forward_failures` | fake + loader |
| Inference timeout | `test_inference_timeout_routes_to_fallback_and_marks_model_busy`, `test_timed_out_router_never_reports_success_for_that_request`, `test_slow_first_inference_…`, `test_hung_smoke_check_is_bounded_…`; real: `test_real_inference_timeout_routes_to_fallback_without_claiming_success` | fake + real |
| Invalid shape, label count or order, NaN/Inf | `test_invalid_model_output_is_never_accepted` (16 cases); real loader with stub model: `test_router_over_real_loader_with_stub_model_routes_invalid_output` (6 logits, NaN, Inf) | fake + loader |
| Malformed text; empty input; very long input | `test_malformed_or_empty_input_is_rejected_explicitly_never_harmless` (16 cases), `test_input_above_the_cap_is_rejected_in_bounded_time`, `test_validation_of_input_at_the_cap_is_bounded`; real: `test_very_long_session_is_truncated_by_phase8_and_remains_valid` (about 20k tokens, `input_truncated=true`) | fake + real |
| Fallback marked heuristic with evidence; no match is not Harmless; multiple rules | `test_fallback_is_heuristic_with_rule_evidence`, `test_no_rule_match_after_model_failure_is_uncertain_never_harmless`, `test_multiple_rules_give_multiple_labels`; real fault tests (`hello exit` → uncertain) | fake + real |
| Rule-engine exception contained | `test_rule_engine_exception_during_fallback_is_contained`, `…_during_supplementary_evidence_keeps_the_model_result`, `test_rule_engine_init_failure_is_reported_…`, `test_no_classifier_available_gives_explicit_failure_without_fabrication` | fake |
| Ambiguous output is uncertain; supplementary rules don't overwrite | `test_ambiguous_model_output_is_uncertain_not_forced_to_a_label`, `test_supplementary_rules_never_overwrite_the_model_output`, `test_harmless_together_with_attack_labels_is_a_definite_result` | fake (see L4) |
| Harmless vs failure; heuristic scores never model probabilities; nothing fabricated | `test_valid_harmless_and_inference_failure_are_distinguishable`, `test_fallback_scores_are_never_labelled_model_probabilities`, schema and invariant tests | fake + schema |
| AI Core starts when the model fails; ingestion continues | `test_ingestion_and_persistence_continue_while_classifier_is_degraded_or_unavailable`, `test_ingest_cli_does_not_depend_on_the_classifier`; real: `test_model_unavailable_while_ingestion_and_persistence_continue` | fake + real |
| Dashboard, Controller, Safety Guard not coupled | `test_no_other_component_imports_the_classifier`, `test_dashboard_controller_and_safety_guard_are_not_implemented_yet`, `test_classifier_package_has_no_action_network_or_storage_capability`, `test_classify_never_raises` | structural (see L2) |
| Recovery after restart | `test_recovery_after_reinitialisation_with_a_valid_model`; real: `test_recovery_after_restoring_the_artifact_and_reinitialising`, `test_recovery_across_a_real_process_restart` (fresh Python process before and after restoring) | fake + real |
| No reload loops or unbounded retries | `test_repeated_failures_never_trigger_reloads_or_retries`, `test_router_has_no_reload_or_retry_entry_point` | fake |
| Structured logs; no text or credentials; no log flood | `test_structured_log_fields_for_every_classification`, `test_logs_never_contain_session_text_credentials_or_exception_messages`, `test_results_never_echo_input_text`, `test_repeated_identical_failures_are_rate_limited_but_counted`; real: `test_logs_contain_no_session_text_with_the_real_model` | fake + real |

## 7. Real-artifact integration (spec §12)

- **Model available, real Phase 7 snapshots.** The captured Cowrie fixture (156 events, 14 sessions) was replayed through the Phase 7 follower into SQLite.
  - The 8 sessions that have commands each got a schema-valid `distilbert` / `ok` result. Scores equal the direct Phase 8 adapter to within 1e-6.
  - The model's labels were `Discovery,Harmless` for 7 sessions and `Harmless,Other` for `whoami`.
  - The 6 sessions without commands were rejected as `text_empty`, never classified.
- **Agreement with the original training pipeline.** On the 24 TEST reference samples, routed scores differ from the saved evaluation probabilities by at most **4.77e-7**, with identical labels. The tolerance is 1e-5; Phase 8 reported 1.79e-7 on the direct path, and the difference is float32 rounding.
- **Model unavailable** (controlled test configuration only: a temporary `MODEL_DIR` of symlinks to the real files). All 8 fault configurations started AI Core in `rule_fallback` mode with the correct reason:
  - missing checkpoint, missing `vocab.txt`, missing `config.json`;
  - garbage checkpoint, truncated checkpoint, wrong head shape;
  - corrupt `config.json`;
  - SHA-256 pin mismatch.

  In every case, `crontab -l …` gave `degraded` with `Persistence` (rule R-PER-001), and `hello exit` gave `uncertain`. Event ingestion continued to 156 events / 14 sessions while the model was unavailable. The real checkpoint was confirmed untouched after every fault test.
- **Timeout with the real model** (`CLASSIFIER_TIMEOUT_MS=1`). The smoke check passed using its start-up budget. The live request went to the fallback with `inference_timeout`, and the next one with `model_busy` or `inference_timeout`. Once the abandoned call finished, the model state returned to `available`.
- **Recovery.** After the hidden checkpoint was restored, a fresh router gave model results identical to the reference router. A real child-process restart went from `rule_fallback` to `distilbert`, with `model_version` equal to the pinned identity. The router built while the model was missing stayed in fallback mode, as designed: it never reloads silently.

## 8. Phase 7/8 regression

Phase 7 passes 68/68 and Phase 8 passes 43/43 on the final code (T4, T5). The Phase 7 guard tests pass unmodified, including the no-shell/firewall-word scan and the classifier-import ban. This is why the router lives in `ai_core/classifier/` (D-070).

## 9. Performance (CPU, measured, `phase9_router_benchmark.json`)

Single run, 300 random TEST sessions with seed 2024 (the same set as the Phase 8 benchmark), batch size 1. Machine: 6 torch threads, load average 4.26 (a shared desktop).

| Metric | Value |
|---|---|
| Router start-up with the model (SHA-256 + load + smoke check) | 4.98 s, once per process |
| Router start-up without the model (fallback only) | 1.7 ms |
| Model route through `classify()` | p50 92.8 ms · p95 100.7 ms · max 177 ms |
| Phase 8 adapter called directly, same texts, interleaved | p50 91.0 ms · p95 121.8 ms |
| Router overhead, paired per text | p50 1.8 ms; the spread (p95 18 ms, mean −0.7 ms) is machine noise. A separate check showed no consistent difference between per-call threads, a persistent thread and the main thread |
| Fallback route | p50 0.29 ms · p95 0.51 ms · max 0.78 ms. 298/300 degraded, 2/300 uncertain |
| Invalid-input rejection | p50 0.034 ms |
| Memory | RSS 711.6 MiB after start-up · peak 953 MiB (during load). Same as Phase 8 |

The playbook sets no latency target, so no pass/fail is claimed.

## 10. Problems found during the work and how they were resolved

1. **Two router unit tests failed on the first run.** The cause was a test bug: the default test text was identical to the router's smoke-check text, so the "fail after the smoke check" fake returned the smoke result. The fake now keys on the first call, and the default text is a different captured session. The tests were re-run and pass.
2. **Design gap: the smoke check used the per-request timeout.** I found this while writing the real timeout test. A tight `CLASSIFIER_TIMEOUT_MS` could have failed the warm-up inference and disabled the model for the whole process. The smoke check now has its own bounded budget, `SMOKE_TIMEOUT_S = 30`, covered by two new tests and the real timeout test.
3. **Audit miscount.** I told you the fixture had 10 sessions with commands. It has 8 (6 of 14 have none). The test asserts the correct 8.
4. **Catalogue error.** The catalogue said 27 patterns; the real count is 24. Corrected.
5. **Self-review.**
   - Two unused imports were removed.
   - An injected ID factory that raised could have escaped `classify()`. It is now contained and covered by a test.
6. **Expected interim failure.** `test_catalogue_documents_every_rule_and_version` failed until the catalogue was written. It passes now.

## 11. Known limitations and residual risks

- **L1 — Container.** The `ai-core` image has no torch (D-063), so inside the container the router runs in fallback mode with `model_runtime_missing`.
  - The no-torch path was executed for real in `.venv`, the same Python 3.14 without torch.
  - The router was **not** run inside the built image.
  - The real model was verified on the Ubuntu host, as in Phase 8.
  - Changing the image needs a separate approval.
- **L2 — Dashboard, Controller and Safety Guard don't exist in the repository yet.** Their independence from the classifier is verified **structurally** only, as approved in the plan:
  - no module imports the classifier;
  - compose has no dependency on it;
  - the classifier package has no action, network or storage capability;
  - `classify()` never raises.

  Their real start-up and health behaviour must be re-tested when they are built.
- **L3 — The rules follow the dataset's labelling scheme.** They can't emit Impact, Other or Harmless. Their precision is inflated by campaign repetition and has not been measured on live lab traffic (`CLASSIFICATION_RULES.md` §7).
- **L4 — Model-`uncertain` is tested with fakes only.** The real model produced at least one label on all 46,607 TEST sessions and on every captured lab session, so no natural input reaches that path.
- **L5 — Timeout cancellation is cooperative.** An abandoned torch call keeps using CPU until it returns, and a truly hung call keeps the router in fallback mode until AI Core restarts. Process isolation was not adopted (D-067).
- **L6 — Observation for Phase 10/11, outside Phase 9 scope.** On short lab sessions the model assigns high `Harmless` probability, for example 0.98 for `exit` and 0.975 for `whoami`. This fits the whole-session training data. Phase 10 must evaluate prefix behaviour, and Phase 11 must not read `Harmless` as "benign" (`CLASSIFIER_ROUTER.md` §3).
- **L7 — No `predictions` table yet.** The serialised result keeps fallback and model results distinguishable. Persisting results belongs with the Phase 10/11 caller.
- **L8 — The defaults are experimental** (timeout 2000 ms, input cap 262,144 characters). Latency figures come from one run on a loaded laptop.
- **L9 — Open owner confirmations from earlier phases are unchanged:** D-051, D-052, D-054, D-059, D-060, D-061, D-063, and the Phase 8 L3 guard-test edit.

## 12. Self-review (spec §15 Step C)

1. **A successful request, end to end.** `classify` → `_validate` (session ID, metadata, `section0-v1` fixed-point check) → `_run_model` (lock, worker thread, wait for at most the timeout) → `_validate_prediction` (labels and order, finite values in [0, 1], threshold, label consistency, versions, token info) → `build_model_result` → `_record` (counters, INFO line) → return. Traced, and checked by the snapshot and reference tests.
2. **Each failure path, from detection to fallback.**
   - start-up reasons → `_model_unavailable` → stored reason → every request → rules;
   - `TokenizationError`, `InferenceError` or another exception → reason code with the class name as detail;
   - output check failure → `invalid_output` plus a code;
   - timeout → `_inflight` set → `model_busy` until done;
   - rules unavailable or raising → `failed` with `fallback_reason` kept.
3. **Valid Harmless doesn't invoke the fallback.** The rules aren't consulted when the model gives a label; a spy test confirms this.
4. **Ambiguous output isn't forced to a label.** `predicted_labels` always equals the model's thresholded labels, which the dataclass enforces.
5. **Rule scores are never model probabilities.** This is enforced in three places: the dataclass, the schema, and the router tests.
6. **No rule match is never `Harmless`.** No Harmless rule exists, the result is `uncertain`, and both the schema and the dataclass forbid `Harmless` from the fallback.
7. **The model is loaded only once.** There is one call site in `__init__`, no public reload, and the counters are tested.
8. **A fallback failure can't crash the normalizer.** Rule errors are caught, `classify` has a top-level catch, and ingestion runs while the router is broken (isolation tests).
9. **Logging and rule safety.** Only codes, IDs and class names are logged. The rules use literal string search only. The classifier package imports nothing for process, network or storage access.
10. **Diff review.**
    - The diff contains only Phase 9 files plus the approved loader, schema and documentation changes.
    - A secrets scan of all 22 new or changed files found nothing; `SECRETMARKERqwerty` is a test marker only.
    - No raw logs, datasets or model files were added; total 312 KB.
    - Nothing is staged or committed.

## 13. Acceptance checklist (spec §14)

| # | Criterion | Result | Evidence |
|---|---|---|---|
| 1 | Phase 7 and 8 entry gates satisfied | PASS | §2 |
| 2 | One `classify(session_id, command_text, metadata)` interface | PASS | `router.py`; `test_router_has_no_reload_or_retry_entry_point` (public API = `classify`, `health`) |
| 3 | Phase 8 adapter and exact preprocessing reused, no duplicate pipeline | PASS | §6 coverage row 2; static test; 4.77e-7 agreement |
| 4 | Model loaded once per initialisation | PASS | fake load counters and real patched-reload test |
| 5 | Model load failure doesn't stop the normalizer, dashboard, Controller or Safety Guard | PASS: normalizer verified at runtime; the other three structurally, per the approved plan (L2) | isolation tests, real ingestion-while-unavailable test |
| 6 | Model inference used only when its output passes all checks | PASS | 16 invalid-output cases, loader stub cases, smoke-check test |
| 7 | All genuine failure modes routed to fallback or explicit unavailable | PASS | §6 coverage; 8 real fault configurations; timeout (fake and real) |
| 8 | Rule fallback deterministic, documented, bounded, with positive and negative tests | PASS | `test_rules.py` (80 tests), `CLASSIFICATION_RULES.md`, evidence JSON |
| 9 | Rule evidence and heuristic scores distinguished from model probabilities | PASS | schema, invariants, router tests |
| 10 | Valid Harmless, uncertain, inference failure and no-rule-match distinguished | PASS (model-uncertain via fakes, L4) | §6 coverage rows on uncertainty and semantics |
| 11 | No rule match never becomes an invented Harmless | PASS | fake, real, schema and dataclass |
| 12 | Result conforms to the approved schema with traceability fields | PASS | v1.1 (D-064, approved); every real result validated |
| 13 | Model recovery/restart tested | PASS | in-process re-init and real child-process restart |
| 14 | Real-artifact integration and Phase 7/8 regression pass | PASS | T1, T3–T5; container limitation L1 |
| 15 | Privacy/logging tests show no raw session text or credentials | PASS | fake and real log tests |
| 16 | Final diff review: no unrelated changes, secrets or raw logs | PASS | §3, §12.10; nothing committed |
| 17 | Report contains evidence; nothing marked passed that wasn't run | PASS | §6 commands were run on the final code |

## 14. Status

**READY.** Every mandatory criterion was verified by tests that were actually run. The two partly-structural items (criterion 5 for components that don't exist yet, and the container runtime) are recorded as L1 and L2, the treatment you approved. Phase 10 has not been started.
