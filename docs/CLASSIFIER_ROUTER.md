# ClassifierRouter — routing, result contract and failure behaviour (Phase 9)

**Code:** `ai_core/classifier/router.py`, `result.py`, `rules.py` · **Schema:** `phase0_contracts/schemas/classification-result.schema.json` v1.1  
**Decisions:** D-064 to D-070 (`docs/DECISIONS.md`) · **Rules:** `docs/CLASSIFICATION_RULES.md` · **Model:** `docs/MODEL_CONTRACT.md` · **Date:** 2026-11-08

## 1. Interface

```python
from ai_core.classifier import ClassifierRouter, ClassificationMetadata

router = ClassifierRouter()   # once per AI Core process; loads the Phase 8 model once; never raises
row = get_session(conn, session_id)              # Phase 7 ai_core.sessions.manager
result = router.classify(row["session_id"], row["full_session"], ClassificationMetadata.from_session(row))
result.to_dict()                                  # JSON conforming to schema v1.1
router.health()                                   # ClassifierHealth (section 7)
```

- **`session_id`.** The Cowrie session ID, used only for correlation. It must be a printable string of 1 to 128 characters with no whitespace.
- **`command_text`.** The cumulative Phase 7 `full_session` in `section0-v1` form. The router passes it unchanged to the Phase 8 adapter, which does all tokenisation and truncation. When to call `classify` (the checkpoint cadence) is decided in Phase 10, not here.
- **`metadata`** is a `ClassificationMetadata` with three fields, and nothing else is passed:
  - `command_count_total` — Phase 7 `sessions.command_count`; the schema requires it.
  - `full_session_rule` — must equal `section0-v1`.
  - `commands_since_previous_classification` — optional; set by the caller's cadence.
- **There is one public method, `classify`, plus `health`.** There is no reload or retry method.

The router is an internal module called through typed Python (D-006). It sends no action requests, does not block, terminate or contain anything, and does not touch Cowrie, the network or the database. It lives in `ai_core/classifier/` because the Phase 7 guard test forbids any other `ai_core` module from importing the classifier package (D-070).

## 2. Routing

```
classify(session_id, command_text, metadata)
  ├─ request invalid ───────────────────────────────► failed / invalid_input   (model and rules NOT called)
  ├─ model available?
  │    yes → Phase 8 SessionClassifier.predict() on a worker thread, wait ≤ CLASSIFIER_TIMEOUT_MS
  │          ├─ returned and output passes every contract check
  │          │    ├─ ≥ 1 label ≥ 0.5 (Harmless included) ──► distilbert / ok
  │          │    └─ no label ≥ 0.5 ──► distilbert / uncertain
  │          │                         (rules run as supplementary evidence:
  │          │                          distilbert_with_rule_evidence if any match; labels and scores unchanged)
  │          └─ tokenizer error / forward error / timeout / busy / invalid output ──┐
  │    no (load failed at start-up) ─────────────────────────────────────────────────┤ genuine model failure
  └─ rule fallback ◄──────────────────────────────────────────────────────────────────┘
       ├─ rules unavailable ──► failed / fallback_unavailable  (fallback_reason kept)
       ├─ rules raised ───────► failed / fallback_error        (fallback_reason kept)
       ├─ ≥ 1 rule matched ───► rule_fallback / degraded       (heuristic labels + rule_evidence)
       └─ no rule matched ────► rule_fallback / uncertain      (no labels, no scores; NEVER Harmless)
```

## 3. Result contract (schema v1.1)

Every call returns one `ClassificationResult` with all 21 fields. The dataclass checks the same invariants as the JSON Schema when it is built, so an inconsistent result can't be constructed.

| Case | `method` | `status` | `predicted_labels` | `scores` / `score_type` | `model_version` | `fallback_reason` | `failure_category` |
|---|---|---|---|---|---|---|---|
| Valid model output with labels | `distilbert` | `ok` | model labels, model order | sigmoid probabilities / `model_probability` | set | null | null |
| Valid model output, no label ≥ 0.5 | `distilbert`, or `distilbert_with_rule_evidence` if a rule matched | `uncertain` | `[]` | probabilities / `model_probability` | set | null | null |
| Model failure, rules matched | `rule_fallback` | `degraded` | rule labels (never Harmless) | 1.0 / 0.0 indicators / `rule_score` | null | reason | null |
| Model failure, no rule matched | `rule_fallback` | `uncertain` | `[]` | null / null | null | reason | null |
| Model failure and rules unavailable or raising | `none` | `failed` | `[]` | null / null | null | reason | `fallback_unavailable` or `fallback_error` |
| Invalid request | `none` | `failed` | `[]` | null / null | null | null | `invalid_input` |
| Unexpected internal error | `none` | `failed` | `[]` | null / null | null | null | `router_error` |

Other fields:

| Field | Meaning |
|---|---|
| `schema_version` | `"1.1"`. |
| `classification_id` | A UUID4 per call. It is the architecture's `prediction_id`. |
| `input_policy` | Always `cumulative_prefix`. |
| `threshold`, `input_truncated` | Model results only: `0.5`, and whether the Phase 8 128-token head truncation applied. |
| `preprocessing_version` | `section0-v1` whenever the input was valid. |
| `failure_detail` | A fixed code or an exception class name, never free text. For invalid input it is one of `session_id_invalid`, `text_not_str`, `text_empty`, `text_too_large`, `text_not_section0_v1`, `metadata_invalid`, `preprocessing_version_mismatch`. |
| `rule_evidence` | `[{rule_id, rule_version, label, matched}]`, where `matched` is the rule's own pattern. |
| `rule_set_version` | Set whenever rules contributed. |
| `latency_ms` | Wall-clock milliseconds inside `classify()`. It includes the model attempt when a fallback followed, so a timeout shows a value of about the timeout. |
| `session_id`, `command_count_total` | Can be null only when the request was rejected because that value itself was invalid. |

`fallback_reason` values:

| Value | Meaning |
|---|---|
| `model_runtime_missing` | torch/transformers can't be imported. This is the state of today's ai-core image. |
| `model_artifact_missing` | The checkpoint, `vocab.txt` or `config.json` is absent or unreadable. |
| `model_artifact_invalid` | The checkpoint is corrupt or truncated, the head shape is wrong, the strict state-dict load failed, the tokenizer/config can't be read, or the `MODEL_SHA256` pin doesn't match. |
| `model_load_error` | Any other exception during loading. |
| `model_smoke_check_failed` | The model loaded, but the start-up inference was invalid or timed out. |
| `tokenization_error` | Phase 8 raised `TokenizationError`. |
| `inference_error` | Phase 8 raised `InferenceError` or any other exception. |
| `inference_timeout` | Inference took longer than `CLASSIFIER_TIMEOUT_MS`. |
| `model_busy` | An abandoned (timed-out) inference is still running. |
| `invalid_output` | The model output failed a check. The detail is one of `label_mismatch`, `score_invalid`, `threshold_mismatch`, `labels_inconsistent`, `preprocessing_mismatch`, `model_version_mismatch`, `token_info_invalid`, `prediction_unreadable`, or `InvalidOutputError` for a wrong shape or NaN/Inf logits. |

The first five reasons happen at start-up and persist for the life of the router.

### Semantics that must be preserved downstream (Phase 11 and the dashboard)

1. **A valid `Harmless` is an ordinary model result.** In the training data, Harmless appears together with attack labels in 1,981 of 2,206 Harmless sessions (90%), because labels are per-command tags aggregated over the session. `Harmless` + `Discovery` is therefore a normal `ok` result, not a contradiction. It does **not** mean the session is benign.
2. **"Uncertain" from the model means no label reached 0.5.** Every training session has at least one label. No confidence margin is applied, because the D-024 confidence definition is still open. On the 46,607 TEST sessions the model produced at least one label every time, and on the 8 captured lab sessions too, so model-`uncertain` is expected to be rare.
3. **`rule_score` values are not probabilities.** Never compare them with, threshold them like, or average them with `model_probability` values.
4. **"No rule matched" is `uncertain`, never `Harmless`.** A failed result fabricates nothing: no labels and no scores.

## 4. Start-up

`ClassifierRouter()` does the following once, and never raises because of the model or the rules:

1. Builds the rule engine. If the table is malformed, the fallback is marked unavailable (`fallback_available=false`) and readiness is not claimed.
2. Imports the Phase 8 loader lazily. If that fails with an `ImportError`, the reason is `model_runtime_missing`.
3. Calls `SessionClassifier.check_artifacts()`, then `SessionClassifier.load()`. Load verifies the SHA-256 when `MODEL_SHA256` is set and loads the state dict strictly.
4. Runs one smoke inference on a fixed, non-sensitive text, through the same worker thread and output checks as live requests. Its budget is `max(timeout, 30 s)`, because the first inference includes warm-up. A tight per-request timeout therefore can't disable the model, and a hung first inference delays start-up by at most 30 s.
5. Logs one line saying `ready`, with the mode.

Each step's outcome is recorded and visible through `health()`. Measured start-up time is 5.0 s with the model (hash, load and smoke check) and 1.7 ms without it (`docs/phases/evidence/phase9_router_benchmark.json`).

## 5. Timeout and concurrency (D-067)

- **The timeout is enforced from the calling thread.** Each inference runs on a daemon worker thread, and the caller waits up to `CLASSIFIER_TIMEOUT_MS` (default 2000 ms; Phase 8 measured p95 119 ms and max 233 ms per call). On timeout the request goes to the fallback with `inference_timeout`, and the router never reports that prediction as successful.
- **Python can't cancel the running torch call.** It keeps using CPU until it returns. At most one inference is ever in flight: while an abandoned call is still running, requests go straight to the fallback with `model_busy` and never queue or start more threads. When the call finishes, its result is discarded, counted in `late_completions`, and the model is used again. If a call genuinely hangs, the router stays in fallback mode (health `model_state: busy`) until AI Core is restarted.
- **Process-level isolation was not adopted.** A child process could be killed, but it would need about 700 MiB more memory and the Phase 7 guard test bans `subprocess` in `ai_core/`. It would need a separate decision.
- **Callers can be concurrent.** `classify()` is thread-safe, and model inference is serialised by a lock.

## 6. Recovery (D-068)

There are no automatic retries and no reload operation. The model is loaded once per router. To recover, restore the artifact and restart AI Core, which builds a new router.

Tested recovery paths:
- re-initialising in the same process;
- a real child-process restart (`tests/integration/test_router_real.py::test_recovery_across_a_real_process_restart`).

A router built while the model was missing stays in fallback mode even after the file comes back. That is deliberate: it never reloads silently.

## 7. Health and observability

`router.health().to_dict()` returns:

| Field | Meaning |
|---|---|
| `mode` | `distilbert` / `rule_fallback` / `unavailable`, the same values as the OpenAPI `classifier_mode`. |
| `model_state` | `available` / `busy` / `unavailable`. |
| `model_version` | The loaded checkpoint identity. |
| `model_failure_reason`, `model_failure_detail` | Why the model is unavailable. |
| `model_load_attempts` | Always 1. |
| `fallback_available`, `fallback_failure_detail` | Whether the rules are usable, and why not. |
| `rule_set_version` | The active rule table. |
| `timeout_ms`, `max_input_chars` | Active settings. |
| `initialized_at_utc` | When the router was built. |
| `counters` | `results_total`, `method.*`, `status.*`, `fallback_reason.*`, `failure_category.*`, `late_completions`. |

Logging uses the logger `ai_core.classifier.router`:

- **One INFO line per classification.** It is key=value text, and the same fields are attached as `record.classification`: `session_id`, `classification_id`, `method`, `status`, `labels`, `model_version`, `latency_ms`, `timed_out`, `fallback_reason`, `failure_category`, `failure_detail`, `rule_ids`.
- **Failures go through a rate limiter.** The first occurrence of each key, such as `model:inference_timeout`, `result:invalid_input` or `fallback_error`, is logged at WARNING. After that, at most one summary per 60 s carries `suppressed_since_last=N`. Counters keep the full totals, so the failure state is never hidden.
- **Never logged:** `command_text`, `full_session`, credentials, raw events, or exception messages from inference (class names only). Model-load failures are logged once at start-up, including the loader's message, which names file paths. No session text exists at that point.

## 8. Configuration

| Variable | Default | Meaning |
|---|---|---|
| `CLASSIFIER_TIMEOUT_MS` | 2000 | Per-request inference timeout. |
| `CLASSIFIER_MAX_INPUT_CHARS` | 262144 | Longer input is rejected as `text_too_large`. The longest training session is 175,022 characters. |
| `MODEL_DIR`, `MODEL_CHECKPOINT`, `MODEL_TOKENIZER_DIR`, `MODEL_SHA256`, `MODEL_TORCH_THREADS` | — | Phase 8 settings (`MODEL_CONTRACT.md`). |

An invalid value falls back to the default and is logged once (`*_invalid`), so a typo can't stop AI Core. The two defaults are experimental parameters, not validated values.

## 9. Limitations

- **The `ai-core` image has no torch** (D-063). Inside the container the router runs in fallback mode with `model_runtime_missing`. The real model was verified on the Ubuntu host in `.venv-ml`. Changing the image needs a separate approval.
- **Rule coverage.** The fallback can't emit Impact, Other or Harmless (`CLASSIFICATION_RULES.md` §7).
- **Timeout cancellation is cooperative only** (§5).
- **Input validation is strict.** Text that isn't exactly `section0-v1` output is rejected, so callers must pass the Phase 7 `full_session` unchanged.
- **No predictions table yet.** The router does not persist results. `to_dict()` is the record to store, and `method`, `status` and `score_type` distinguish fallback from model results. A `predictions` table belongs with the Phase 10/11 caller.
- **The dashboard, Controller and Safety Guard don't exist in the repository yet.** Their independence from the classifier is shown structurally only:
  - nothing imports the classifier;
  - compose has no dependency on it;
  - the router never raises;
  - ingestion keeps running while the router is degraded.
- **Phase 7 guard test.** Downstream phases that call the router from outside `ai_core/classifier/` will need it updated.
