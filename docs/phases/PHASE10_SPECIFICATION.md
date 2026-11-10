# PHASE 10 SPECIFICATION
## Evaluate the Five-Command Prefix Policy

**Project:** Autonomous Cyber Deception Platform Using Reinforcement Learning for Adaptive Honeynet Orchestration  
**Phase:** 10  
**Primary objective:** Determine the earliest point at which the trained session classifier can provide sufficiently reliable attack-intent estimates during an incomplete, incrementally collected Cowrie session.

---

## 1. Purpose

The existing classifier was trained using complete SSH sessions. In production, Cowrie events arrive incrementally, so the platform may need to classify a session before the attacker disconnects.

This phase evaluates whether cumulative session prefixes containing 1, 3, 5, 10, or 15 commands—and the complete session—can be classified reliably.

The output of this phase is an evidence-based inference checkpoint policy. Five commands are a candidate checkpoint, **not an assumed or guaranteed safe threshold**.

This phase is primarily an offline evaluation and policy-selection phase. Do not retrain the model or change the live platform's behavior merely to make the five-command policy pass.

## 2. Governing References and Dependencies

Read and follow:

- `CLAUDE.md`
- `docs/PROJECT_CONTEXT.md`
- `docs/ARCHITECTURE.md`
- `docs/DECISIONS.md`
- `docs/phases/PHASE8_SPECIFICATION.md`
- `docs/phases/PHASE9_SPECIFICATION.md`, if present
- The Phase 10 section of the original implementation playbook
- The actual model training code/notebook, saved artifacts, label mapping, and preprocessing implementation

The implementation playbook remains the governing reference. If this specification, the playbook, the trained artifacts, or the actual training pipeline conflict, stop and report the conflict. Do not silently guess.

**Dependencies:**
- Phase 8 model/artifact validation must be complete.
- The held-out full-session dataset and its session-level labels must be available.
- Use the validated deployed inference pipeline. If Phase 9 is complete, test through its public classifier interface where appropriate; do not change Phase 9 behavior as part of this evaluation without approval.

If required evidence, labels, or artifacts are missing, mark the affected evaluation as BLOCKED rather than fabricating results.

## 3. Scope

### In scope
1. Audit the model and data contracts needed for evaluation.
2. Create a reproducible held-out evaluation split grouped by original session ID.
3. Generate cumulative command prefixes.
4. Run the same preprocessing and inference pipeline used by the deployed classifier.
5. Record predictions, per-label scores, latency, and memory.
6. Evaluate prefix-level classification only where valid prefix ground truth exists.
7. Measure prefix/full-session prediction stability separately.
8. Compare candidate checkpoint policies and recommend one based on evidence.
9. Produce a reproducible report and machine-readable results.

### Out of scope
- Retraining or fine-tuning DistilBERT as the default activity of this phase.
- Changing the seven-class label taxonomy or label order.
- Changing the approved RL state/action design.
- Implementing the Observation Builder, Q-table, or RL policy.
- Automatically enabling a five-command inference trigger in production without approval.
- Treating full-session labels as ground truth for every earlier prefix.
- Replacing the approved model or preprocessing pipeline.

If results show that retraining is necessary, document the evidence and propose a separate, explicitly approved experiment.

## 4. Mandatory Data Leakage Prevention

This is a critical requirement.

1. Split data into train/validation/test partitions by **original session ID before generating any prefixes**.
2. All prefixes derived from a given original session must remain in the same partition.
3. Do not allow a prefix of a session in training and the full version of that session in validation or test.
4. Reuse the existing approved split if one exists and can be verified. Otherwise, create a deterministic grouped split and document:
   - random seed;
   - grouping key;
   - split proportions;
   - class distribution per split;
   - session counts per split.
5. Do not tune thresholds, select a checkpoint, or make policy decisions using the final test set. Use validation data for selection and reserve test data for final reporting.
6. Check for duplicate or near-duplicate session records across partitions where feasible and report any limitations.

The evaluation must be reproducible from documented inputs, configuration, and code.

## 5. Prefix Generation

For each eligible held-out session:

1. Reconstruct its ordered command list from the normalized session data or the original dataset.
2. Preserve the original command order. Use the established stable ordering rule for events with equal timestamps.
3. Generate **cumulative prefixes** containing the first:
   - 1 command;
   - 3 commands;
   - 5 commands;
   - 10 commands;
   - 15 commands;
   - all commands in the complete session.
4. If a session contains fewer commands than a requested prefix length, mark that prefix as unavailable; do not duplicate commands or fabricate a prefix.
5. Each prefix must contain all commands from the beginning of the session up to that checkpoint. Do not use only the latest five commands.
6. Preserve the exact training-time text construction, cleaning, normalization, truncation, and tokenization/vectorization.
7. Record the original session ID, prefix length, command range, and input fingerprint for traceability. Do not expose sensitive raw session content unnecessarily in reports.

The evaluation harness must not mutate source datasets or original Cowrie logs.

## 6. Training Pipeline and Model Contract Verification

Before running the experiment, inspect the actual training implementation and saved artifacts.

Verify and document:

- model class and checkpoint identity;
- tokenizer or fitted vectorizer identity;
- exact preprocessing and text formatting;
- maximum sequence length and truncation/padding behavior;
- seven-label names and their exact output order;
- multilabel versus multiclass output semantics;
- activation function and decision thresholds;
- treatment of empty or very long inputs;
- CPU inference configuration.

Use the same preprocessing and inference path as the deployed classifier.

Important safeguards:

- If the saved artifact is a standard DistilBERT sequence-classification model, use its compatible tokenizer and expected model inputs (typically `input_ids` and `attention_mask`).
- If inspection proves that the actual deployed estimator is a TF-IDF plus conventional estimator pipeline, load and use the exact fitted vectorizer and estimator pipeline.
- Do not send TF-IDF features to a standard DistilBERT model.
- Do not fit a new vectorizer on evaluation or live data.
- Do not invent a label order or assume a threshold.
- If the actual pipeline cannot be established, stop and report BLOCKED.

Run at least one known full-session example from the held-out set and verify output shape, label order, score validity, and consistency with the validated inference implementation.

## 7. Ground-Truth Rules and Valid Metrics

The existing label column describes the **complete session**. It does not automatically describe what is observable in the first 1, 3, or 5 commands.

Therefore:

### 7.1 Prefix-level classification metrics
Calculate genuine prefix-level precision, recall, and F1 only for a subset that has reliable prefix-level ground truth, obtained from:
- manually reviewed and annotated prefix labels; or
- reliable command-level labels that can be mapped to the prefix.

Document the annotation or derivation procedure, reviewer process, and limitations.

For this subset, report:
- per-label precision, recall, and F1;
- micro-F1 and macro-F1;
- support/count for each label;
- Harmless false-positive rate or count, clearly defining the denominator;
- multilabel predicted-label counts;
- threshold sensitivity where applicable.

### 7.2 Stability analysis when prefix labels are unavailable
If only full-session labels exist, compare prefix predictions with the model's prediction on the corresponding complete session. Report this as **prefix/full-session agreement or stability**, not accuracy, precision, recall, or F1 against prefix ground truth.

Report:
- exact predicted-label-set agreement;
- per-label agreement where useful;
- score changes across prefix lengths;
- the earliest prefix at which predictions stabilize;
- examples of labels that appear only in later prefixes.

Never present full-session-label comparisons as proof that early-prefix predictions are correct.

### 7.3 Rare labels
Include a stratified subset that represents all seven labels, including rare labels such as Impact and Other where present. Report per-label support and explicitly state when sample counts are too small for reliable conclusions. Do not hide absent or underrepresented labels in aggregate metrics.

## 8. Inference, Latency, and Memory Measurements

For each prefix length, run the actual inference pipeline and record:

- all seven output scores;
- predicted label set;
- classification source (model or fallback, if routing is exercised);
- inference success/failure;
- preprocessing time, if measurable;
- model inference time;
- total end-to-end classification time;
- CPU p50 and p95 latency;
- peak or process memory measurement and measurement method.

Measurement requirements:

1. Separate cold-start/model-loading time from warm inference latency.
2. Run a documented warm-up before measuring steady-state inference.
3. Use repeated measurements and report sample count and measurement method.
4. Do not silently discard slow or failed inferences; report failures and exclusions.
5. Keep hardware/software details with results: CPU model, vCPU allocation, RAM, OS, Python, framework versions, and inference device.
6. Do not claim GPU performance if tests ran on CPU.
7. Compare the same hardware and runtime configuration across prefix lengths.
8. Record whether inference was performed through the model directly or through the Phase 9 ClassifierRouter.

Do not invent a latency target if none has been approved. Report measured values and compare them with any documented project target.

## 9. Candidate Live Checkpoint Policies

Evaluate and compare at least these candidate policies:

**Policy A — Early five-command checkpoint**
- First inference after 5 new commands.
- Subsequent inference after every 5 additional commands.
- Also evaluate final inference at session close if required by the approved design.

**Policy B — Conservative ten-command start**
- First inference after 10 commands.
- Subsequent inference after every 5 additional commands.
- Evaluate final inference at session close if required.

**Policy C — Conservative fifteen-command start**
- First inference after 15 commands.
- Subsequent inference after every 5 additional commands.
- Evaluate final inference at session close if required.

Also describe the pre-checkpoint behavior: the system must use an approved conservative/unknown state and must not invent a model classification before the first valid inference.

The live system must not invoke the classifier for every raw Cowrie log record. Only command-input events should extend the command buffer and count toward command checkpoints. Authentication, connection, terminal, file, and closure events may update metadata/evidence but must not be treated as commands.

Do not activate any policy in production as part of this offline evaluation unless explicitly approved.

## 10. Evidence-Based Decision Rules

Use validation results to recommend a policy; then report its performance on the held-out test set.

Possible outcomes:

1. **Five-command policy acceptable:** Recommend first inference after five commands and then every five additional commands, provided the measured prefix quality, stability, and latency support it.
2. **Five-command unstable, ten-command acceptable:** Recommend first inference after ten commands, then every five additional commands.
3. **Only fifteen-command or full-session predictions acceptable:** Recommend the later checkpoint and document the operational delay.
4. **Short prefixes unreliable but complete sessions perform well:** Recommend collecting appropriately labeled variable-length prefixes and a separately approved fine-tuning experiment. Do not perform unapproved retraining here.
5. **Recent-command-only input loses context:** Retain cumulative session history or evaluate a documented sliding-window strategy that preserves relevant earlier evidence. Do not switch to a sliding window without measuring its effect.
6. **Model unavailable or inference fails:** Preserve Phase 9 fallback behavior, clearly mark the result as degraded/fallback, and retain the failure reason.
7. **Valid model output has no labels above threshold:** Return the established uncertain/low-confidence representation. Do not silently relabel it Harmless.
8. **Evidence insufficient:** Do not select five commands by assumption. Mark the policy decision BLOCKED or provisional and identify what data/annotation is missing.

The selected checkpoint must be justified by measured quality/stability, latency, sample support, and operational trade-offs—not convenience.

## 11. Implementation and Artifact Requirements

Keep the evaluation code isolated from production runtime components. Reuse existing project conventions and dependencies.

Expected deliverables (adapt names to the repository after the audit):

- reproducible prefix-generation utility;
- deterministic grouped-split or verified split configuration;
- offline evaluation runner;
- metric and latency aggregation;
- configuration documenting prefix lengths, random seed, and thresholds;
- machine-readable per-session/per-prefix results (CSV or JSON/JSONL);
- summary report in Markdown;
- plots/tables where useful;
- tests for prefix generation, split isolation, preprocessing parity, metrics, and reproducibility.

Do not commit large raw datasets, secrets, or sensitive raw session content. Store generated evaluation outputs in the project's designated data/results or reports location and follow `.gitignore` rules.

Do not add dependencies unless necessary. Explain and justify any new dependency before adding it.

## 12. Mandatory Automated Tests

At minimum, implement and execute tests for:

1. Prefixes contain the correct cumulative commands and order.
2. Sessions shorter than a checkpoint are handled correctly.
3. Prefix generation is deterministic.
4. All prefixes from one original session remain in one data split.
5. No session ID overlap exists across train/validation/test.
6. Preprocessing for a prefix matches the deployed training/inference preprocessing.
7. Seven output scores/labels are mapped in the correct order.
8. Multilabel metrics are computed correctly on known test fixtures.
9. Stability metrics are not mislabeled as classification accuracy.
10. Missing prefix ground truth prevents invalid prefix-level metric claims.
11. Rare-label support is reported.
12. Latency measurement separates cold start and warm inference.
13. Failed inference is recorded and not silently dropped.
14. Repeated runs with the same configuration reproduce the same split and prefix records.
15. Phase 7 and Phase 8 regression tests remain passing; run Phase 9 regression tests if Phase 9 is implemented.

Use mocks for isolated unit tests where appropriate, but also run real-artifact integration tests using the actual validated model. Clearly distinguish mock tests from real-model tests.

## 13. Self-Evaluation and Validation — Mandatory

Before declaring this phase complete:

1. Review all code, configuration, reports, and generated outputs.
2. Inspect the final Git diff.
3. Check for data leakage, incorrect label semantics, preprocessing drift, misleading metrics, and accidental source-data modification.
4. Re-run the evaluation from a clean documented command/configuration.
5. Verify the reported metrics against the machine-readable result files.
6. Confirm that the checkpoint recommendation follows the stated decision rules.
7. Run all required tests and affected regression tests.
8. Fix failures and rerun the failed tests and full relevant suite.
9. Verify every acceptance criterion below.
10. Do not mark a criterion passed without concrete evidence.

## 14. Acceptance Criteria

Phase 10 can be marked READY only when:

- [ ] Split is performed by original session ID before prefix generation.
- [ ] No original session leaks across train/validation/test.
- [ ] Cumulative prefixes for 1, 3, 5, 10, 15, and full session are generated where available.
- [ ] Training preprocessing and model input contract are verified and preserved.
- [ ] All seven output scores and predicted labels are recorded for each evaluated prefix.
- [ ] Prefix metrics use valid prefix-level ground truth only.
- [ ] Full-session comparison is reported separately as stability/agreement.
- [ ] Rare-label support and limitations are explicit.
- [ ] CPU p50/p95 latency and memory measurements are reported with environment details.
- [ ] Candidate checkpoint policies are compared.
- [ ] A checkpoint policy is recommended based on evidence, or the report explicitly states why no policy can yet be selected.
- [ ] Automated tests pass.
- [ ] Real-artifact evaluation is executed and its limitations documented.
- [ ] Phase 7/8 regression tests pass (and Phase 9 tests if applicable).
- [ ] Final report is reproducible and consistent with raw evaluation results.

## 15. Final Report Format

Provide:

1. Executive summary.
2. Repository audit and files created/modified.
3. Dataset and split methodology, including session counts and label distribution.
4. Prefix generation methodology and counts per prefix length.
5. Training preprocessing/model contract verification.
6. Prefix-level metrics, only where valid ground truth exists.
7. Prefix/full-session stability results.
8. Per-label support and rare-label limitations.
9. Latency and memory results by prefix length.
10. Candidate policy comparison.
11. Evidence-based checkpoint recommendation and operational trade-offs.
12. Automated, integration, and regression test results.
13. Known limitations and unresolved issues.
14. Requirement-by-requirement acceptance checklist with evidence.

End with exactly one status:

- **READY** — all mandatory acceptance criteria are verified with actual evidence.
- **NOT READY** — implementation/evaluation or mandatory tests failed.
- **BLOCKED** — required data, labels, artifacts, dependencies, or evidence are unavailable.

Do not claim READY if any mandatory criterion is unverified. Never fabricate metrics, labels, test results, or performance measurements.

---

## 16. Execution Workflow for Claude Code

1. Read all governing project documents and inspect Phases 7–9.
2. Audit the dataset, model artifacts, preprocessing, split history, and existing test framework.
3. Present the audit, identified risks, proposed files, evaluation methodology, and test plan.
4. **Stop and wait for explicit approval before modifying files or running a large evaluation.**
5. After approval, implement the evaluation harness in small stages.
6. Run unit tests, then a small real-artifact smoke test, then the full approved evaluation.
7. Review outputs, rerun reproducibility checks, and complete the self-evaluation.
8. Submit the final report and READY / NOT READY / BLOCKED status.

If any requirement cannot be met, explain why and stop the affected part rather than substituting an invalid method.
