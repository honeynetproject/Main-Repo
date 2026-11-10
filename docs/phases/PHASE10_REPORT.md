# Phase 10 — Five-Command Prefix Policy Evaluation: Verification Report

**Date:** 2026-11-08 · **Base commit:** `512b53d` (nothing committed yet) · **Decision: READY**. The checkpoint recommendation itself is **provisional**: no candidate met the pre-registered bar, and no prefix-level ground truth exists (§11, §13).  
**Evidence:**
- `docs/phases/evidence/phase10_evaluation.json`: every aggregate below, recomputed from the record files.
- `docs/phases/evidence/phase10_latency.json`.
- Per-prefix records with no session text, in `reports/phase10/` (git-ignored, regenerable).

**Code:** `scripts/phase10/{prefix_eval.py,run_eval.py,config.json}` · **Approved plan:** 2026-11-08 ("Approve as proposed"): no prefix annotation this phase, the selection rule below, and a stratified sample of about 3,500 sessions per split.

## 1. Executive summary

- **Five commands is not supported.** On validation, 5-command prefixes agree with the model's own full-session prediction for only **43%** of sessions (campaign-weighted label sets). 10-command prefixes reach **57%**. The pre-registered bar was 90%.
- **Fifteen commands almost meets the bar, but mostly mechanically.** At 15 commands agreement is **88.8%** (validation) and **87.7%** (TEST), and Harmless agreement is 0.948. Neither reaches the bar. About **73%** of 15-command prefixes are already over the model's 128-token limit, so the model sees exactly the full session's input. Where the input still differs, agreement at 15 is **76%** (validation) and **73%** (TEST).
- **Root cause: head truncation.** The model reads only the first 128 tokens, so for most sessions its "full-session" prediction is a prediction on roughly the first 15 commands. Anything an attacker does later is never seen, even at session close.
- **Two systematic early-prefix effects:**
  - The model predicts **Harmless for almost every very short prefix**: 2,444 of 3,150 one-command validation prefixes carry a Harmless label that is gone by the full session.
  - **Execution usually appears only after about 10 commands.**
- **These are stability figures, not accuracy.** Without prefix-level labels we can't tell how much of the early disagreement is the model being wrong and how much is the evidence simply not having arrived yet.
- **Full-session classification against the real labels is strong** for the four common labels: micro-F1 **0.979** (validation) and **0.978** (TEST) on a uniform random sample. It is poor for Harmless (F1 0.11–0.15 on the uniform samples, 0.60–0.61 on the rare-enriched samples), with **about 8% of non-Harmless sessions predicted Harmless**. Impact has 7 validation and 2 TEST sessions, too few to conclude anything.
- **Latency doesn't constrain the choice.** Router end-to-end p95 ranges from 57 ms (1 command) to 161 ms (full session), against the router's 2000 ms timeout. Cold start is 6.0 s.
- **Provisional recommendation:**
  - Don't adopt a 5- or 10-command start.
  - If a live checkpoint is needed before a follow-up experiment, the least-unstable evaluated option is Policy C: first inference at **15 commands** plus inference at session close, with a conservative "unknown" state before that.
  - **Stop re-classifying once the input reaches 128 tokens**, because the result can no longer change.
  - None of the 8 sessions captured in your own lab reaches 15 commands. Under Policy C they would be classified only at close, which is an owner decision before Phase 11.
  - A separately approved experiment is proposed (§11).

## 2. Repository audit and files

**Entry gate:**
- Before any change: 397 passed in `.venv-ml`, and 301 passed / 36 skipped in `.venv`.
- `main` equalled `origin/main` at `512b53d`.
- The Phase 8 model contract and the Phase 9 `ClassifierRouter` were reused unchanged. Nothing in `ai_core/` was modified.

| Path | Status | Purpose |
|---|---|---|
| `scripts/phase10/prefix_eval.py` | new | Library: split reconstruction and verification, command splitting, prefix records, sampling, ground-truth guard, classification metrics, stability metrics, latency recorder, policy simulation, selection rule |
| `scripts/phase10/run_eval.py` | new | Runner: `infer --split val/test`, `lab`, `latency`, `summarize` (plus `--out-dir` for re-runs) |
| `scripts/phase10/config.json` | new | Prefix lengths, split parameters, sample design and seed, threshold, policies, selection rule, latency procedure, pinned checkpoint SHA-256 |
| `tests/unit/test_phase10_prefix_eval.py` | new | 24 tests using fakes and synthetic sessions |
| `tests/integration/test_phase10_real.py` | new | 9 tests: real dataset, real model, consistency between evidence and record files |
| `docs/phases/evidence/phase10_evaluation.json`, `phase10_latency.json`, `phase10_reproducibility.json` | new | Aggregate evidence (262 KB, 6 KB and 1 KB; no session text) |
| `docs/phases/PHASE10_REPORT.md` | new | This report |
| `docs/DECISIONS.md`, `CLAUDE.md` | modified | D-071 to D-073; Phase 10 commands and prefix behaviour |

`docs/phases/PHASE10_SPECIFICATION.md` is your untracked spec and was not changed.

Generated, git-ignored outputs (`reports/phase10/`): per-prefix `records_{val,test,lab}.jsonl`, per-session `sessions_*.jsonl` with strata and true labels, and `meta_*.json` with hashes. No new dependency was added. matplotlib is not installed, so results are shown as tables.

## 3. Dataset and split

- **Dataset.** `models/data/raw/ssh_attacks.parquet` (SHA-256 `3cea8b43…8699`) and `processed/ssh_attacks_decoded.parquet` (`954b7a87…9ebf`). Both have 233,035 rows with columns `session_id, full_session, first_timestamp, Set_Fingerprint`. Every `session_id` is unique, one per row.
- **Split.** The training notebook's own split was reused, not re-created (`models/section4_language_model_exploration.ipynb`, cell 12). `train_test_split(test_size=0.2, random_state=42)` holds out TEST, then `train_test_split(test_size=0.25, random_state=42)` divides the remainder. The grouping key is `session_id`.
  - Sizes: train 139,821, validation 46,607, TEST 46,607 sessions.
  - The reconstruction **equals the saved `train_labels.npy`, `val_labels.npy` and `test_labels.npy` exactly**.
  - No row or `session_id` overlaps between partitions.
  - TEST equals the split behind the Phase 8 evidence.
- **Leakage controls:**
  - The split happens before any prefix is generated, and every prefix of a session stays in its session's split.
  - The policy is selected on **validation only**; TEST is used once, for reporting.
- **Duplicates and near-duplicates (spec §4.6):**
  - Exact duplicate full texts against train: 32 of 3,233 sampled validation sessions and 31 of 3,199 TEST sessions.
  - However, **3,054 of 3,233 (validation) and 3,038 of 3,199 (TEST)** sampled sessions share their command-name sequence with some training session. Training has only 656 distinct sequences, and three of them cover 94% of it.
  - Uniform averages therefore mostly measure three bot campaigns. The decision metric weights every campaign equally, and sessions with an unseen sequence (179 validation, 161 TEST) are reported separately.
- **Label distribution per split (sessions, full-session labels):**

  | Split | Defense Evasion | Discovery | Execution | Harmless | Impact | Other | Persistence |
  |---|---:|---:|---:|---:|---:|---:|---:|
  | train | 11,484 | 139,286 | 55,746 | 1,280 | 18 | 207 | 126,699 |
  | val | 3,755 | 46,426 | 18,669 | 468 | 7 | 53 | 42,315 |
  | test | 3,760 | 46,433 | 18,512 | 458 | 2 | 67 | 42,281 |

- **Sample.** Seed 20261108; deterministic, and a test confirms that. The strata overlap:

  | Split | Sessions | Uniform random | Up to 20 per campaign | Unseen campaign | All Harmless | All Other | All Impact | Campaigns |
  |---|---:|---:|---:|---:|---:|---:|---:|---:|
  | val | 3,233 | 2,000 | 861 | 179 | 468 | 53 | 7 | 315 |
  | test | 3,199 | 2,000 | 815 | 161 | 458 | 67 | 2 | 288 |

## 4. Prefix generation

- **Commands.** The dataset stores each session as commands joined by `" ; "` with a trailing `" ;"`, the inverse of Phase 7's `raw_session_string`. All 233,035 strings split and rejoin byte-for-byte. The dataset has no per-command timestamps, so string order is the command order.
- **Prefix text.** The prefix of length k holds the first k counted commands. Whitespace-only entries don't count, matching Phase 7's D-059, but stay in the text. The text is built with Phase 7's `build_full_session(prefix commands)`, the exact training preprocessing.
- **Ambiguity.** 173 sessions (0.07%) contain a bare `;` inside a command, so their command boundaries are ambiguous. They were left as they are.
- **Missing prefixes.** A session shorter than k gets no k-prefix; nothing is padded.
- **Traceability.** Each record stores the session ID, prefix length, last command index, text fingerprint (SHA-256) and character count. No text is written to any output.
- **Counts per prefix length.** "Input identical to full" means the prefix is the whole session or is itself over 128 tokens, so the model receives exactly the full session's input:

  | Prefix | Val available | Val too short | Val input identical to full | Test available | Test too short | Test input identical to full |
  |---|---:|---:|---:|---:|---:|---:|
  | 1 | 3,233 | 0 | 83 (2.6%) | 3,199 | 0 | 92 (2.9%) |
  | 3 | 3,094 | 139 | 119 (3.8%) | 3,056 | 143 | 131 (4.3%) |
  | 5 | 3,067 | 166 | 130 (4.2%) | 3,033 | 166 | 133 (4.4%) |
  | 10 | 2,990 | 243 | 1,367 (45.7%) | 2,959 | 240 | 1,311 (44.3%) |
  | 15 | 2,903 | 330 | 2,110 (72.7%) | 2,878 | 321 | 2,084 (72.4%) |
  | 20 | 2,586 | 647 | 2,566 (99.2%) | 2,559 | 640 | 2,551 (99.7%) |
  | 25 | 1,011 | 2,222 | 1,005 (99.4%) | 990 | 2,209 | 986 (99.6%) |
  | full | 3,233 | 0 | — | 3,199 | 0 | — |

  20 and 25 were added so the "every 5 more commands" checkpoints of each policy could be simulated. Records: 22,117 (validation) and 21,873 (TEST). Distinct texts classified: 15,919 and 15,727. Identical texts reuse one deterministic result; §12 shows a re-run reproduces them.

## 5. Model contract and preprocessing verification

- **Model:** `RESCUED_checkpoint.pth`, with the SHA-256 checked at load (`d2087f59…bb9ee1`) and reported version `@sha256:d2087f59d336150a`. Custom DistilBERT plus `Linear(768, 7)`; `distilbert-base-uncased` WordPiece tokenizer; first 128 tokens kept.
- **Outputs:** multi-label sigmoid with a global 0.5 threshold, labels in alphabetical model order (`MODEL_CONTRACT.md`).
- **Inference path:** every prefix went through the Phase 9 `ClassifierRouter.classify()`, which applies input validation, the Phase 8 adapter, output checks and the result contract. The router was in `distilbert` mode throughout. All **43,990** split records were valid model results: no fallback, timeout or failure.
- **Lab sessions:** 6 of 14 have no commands; they returned `invalid_input/text_empty` and were recorded, not dropped.
- **Preprocessing parity:**
  - The runner aborts if any sampled session's full text differs from the training text. All 6,432 matched.
  - Tests check prefix texts against `build_full_session` on 300 real sessions.
- **Known-example check:** reproducibility without the cache was tested, as was the identity "a truncated prefix gives exactly the full-session prediction" (|Δscore| < 1e-6). The Phase 8 parity against the original evaluation (max |Δp| 4.8e-7 through the router) was re-run in the regression suite.
- **CPU configuration:** CPU only, 6 torch threads, batch size 1.

## 6. Prefix-level classification metrics

**Not computed.** The dataset has no prefix-level or command-level labels, and per the approved plan none were annotated this phase. Full-session labels are not used as ground truth for incomplete prefixes. The library refuses that (`GroundTruthError`), and tests enforce it. What is needed to compute them is listed in §11.

**Valid classification metrics at the full-session checkpoint** (the labels describe the complete session):

| Subset | n | micro-F1 | macro-F1 (labels with support) | Harmless false positives |
|---|---:|---:|---:|---:|
| val, uniform random | 2,000 | 0.979 | 0.842 (Impact has no support) | 164 / 1,985 = 0.083 |
| test, uniform random | 2,000 | 0.978 | 0.819 (Impact has no support) | 157 / 1,978 = 0.079 |
| val, whole stratified sample | 3,233 | 0.954 | 0.796 | 247 / 2,765 = 0.089 |
| test, whole stratified sample | 3,199 | 0.956 | 0.769 | 237 / 2,741 = 0.086 |

The Harmless false-positive rate is sessions predicted Harmless whose true labels lack Harmless, divided by all sessions whose true labels lack Harmless.

Per label, TEST, whole stratified sample. Validation figures are in the evidence file, and TEST uniform-random figures are in §8:

| Label | Support | Predicted | Precision | Recall | F1 |
|---|---:|---:|---:|---:|---:|
| Defense Evasion | 353 | 433 | 0.785 | 0.963 | 0.865 |
| Discovery | 3,025 | 3,014 | 0.996 | 0.993 | 0.995 |
| Execution | 1,334 | 1,364 | 0.945 | 0.966 | 0.956 |
| Harmless | 458 | 543 | 0.564 | 0.668 | 0.611 |
| Impact | 2 | 13 | 0.000 | 0.000 | 0.000 |
| Other | 67 | 70 | 0.943 | 0.985 | 0.964 |
| Persistence | 2,658 | 2,665 | 0.991 | 0.993 | 0.992 |

**Threshold sensitivity** (descriptive, validation uniform random, full session; nothing tuned, contract stays at 0.5):

| Threshold | 0.3 | 0.4 | 0.5 | 0.6 | 0.7 |
|---|---:|---:|---:|---:|---:|
| micro-F1 | 0.968 | 0.973 | 0.980 | 0.984 | 0.990 |
| macro-F1 | 0.837 | 0.838 | 0.842 | 0.843 | 0.847 |

Higher thresholds help on this population. Per-label thresholds remain an open contract item (MODEL_CONTRACT §7), and changing them needs its own decision.

## 7. Prefix/full-session stability (agreement, not accuracy)

The reference is the **model's own full-session prediction**, not the truth. A prefix can legitimately lack a label whose evidence arrives later. Only sessions **longer than the checkpoint** count; pairs where either side was not a model result would be excluded and counted, and there were none.

| Prefix | Val campaign-weighted (decision metric) (n / campaigns) | Val uniform random | Val, input differs from full (n) | Test campaign-weighted | Test, input differs from full | Val unseen campaigns (n) | Test unseen campaigns (n) |
|---|---:|---:|---:|---:|---:|---:|---:|
| 1 | 0.226 (3,150 / 301) | 0.002 | 0.226 (3,150) | 0.220 | 0.220 | 0.301 (173) | 0.340 (159) |
| 3 | 0.365 (3,084 / 243) | 0.306 | 0.338 (2,975) | 0.407 | 0.383 | 0.254 (118) | 0.366 (112) |
| **5** | **0.431** (3,047 / 218) | 0.210 | 0.404 (2,937) | **0.473** | 0.449 | 0.400 (100) | 0.490 (102) |
| **10** | **0.568** (2,976 / 174) | 0.524 | 0.435 (1,623) | **0.639** | 0.498 | 0.543 (81) | 0.595 (74) |
| **15** | **0.888** (2,851 / 134) | 0.991 | 0.758 (793) | **0.877** | 0.725 | 0.797 (64) | 0.793 (58) |
| 20 | 0.922 (1,150 / 102) | 1.000 | 0.579 (20) | 0.921 | 0.125 (8) | 0.843 (51) | 0.841 (44) |
| 25 | 0.934 (284 / 76) | 1.000 | 0.167 (6) | 0.956 | 0.250 (4) | 0.875 (40) | 0.912 (34) |

All figures are exact label-set agreement.

**Reading the table:**
- The uniform-random column is dominated by three campaigns. At 1 command almost nothing agrees (0.002, because of the short-input Harmless effect); at 15 almost everything does (0.991), because their inputs are already truncated identically.
- The 20 and 25 checkpoints look stable only because nearly all their inputs are identical to the full session's. Where the input differs (20 and 8 cases), agreement is low.

**Per-label agreement, validation, campaign-weighted:**

| Prefix | Defense Evasion | Discovery | Execution | Harmless | Impact | Other | Persistence |
|---|---:|---:|---:|---:|---:|---:|---:|
| 1 | 0.665 | 0.759 | 0.556 | 0.450 | 0.962 | 0.944 | 0.647 |
| 3 | 0.717 | 0.883 | 0.699 | 0.748 | 0.947 | 0.979 | 0.921 |
| 5 | 0.759 | 0.888 | 0.729 | 0.771 | 0.959 | 0.982 | 0.918 |
| 10 | 0.920 | 0.922 | 0.749 | 0.764 | 0.966 | 0.971 | 0.971 |
| 15 | 0.955 | 0.978 | 0.978 | 0.948 | 0.970 | 0.970 | 0.985 |
| 20 | 0.980 | 0.990 | 0.980 | 0.971 | 0.980 | 0.971 | 0.990 |
| 25 | 0.987 | 0.987 | 1.000 | 0.987 | 0.987 | 0.961 | 1.000 |

TEST values are in the evidence file and follow the same pattern. At 15 commands: Defense Evasion 0.932, Discovery 0.976, Execution 0.962, Harmless 0.959, Persistence 0.982.

**Labels that arrive late or disappear.** Counts of validation sessions: "later" means the label is in the full-session prediction but not the prefix; "gone" means the label is in the prefix but not the full-session prediction.

| Prefix | Execution later / gone | Harmless later / gone | Defense Evasion later / gone | Persistence later / gone |
|---|---:|---:|---:|---:|
| 1 | 1,114 / 0 | 33 / 2,444 | 448 / 0 | 2,689 / 0 |
| 3 | 935 / 216 | 247 / 728 | 261 / 295 | 63 / 37 |
| 5 | 916 / 486 | 328 / 738 | 254 / 1,003 | 155 / 73 |
| 10 | 902 / 191 | 2 / 912 | 220 / 1 | 3 / 37 |
| 15 | 0 / 4 | 4 / 4 | 41 / 0 | 0 / 37 |

What this shows:
- Execution is mostly absent until 10–15 commands.
- Harmless is predicted for short prefixes and then dropped.
- Defense Evasion is over-predicted at 5 commands (1,003 sessions lose it by the full session).

The **earliest stable prefix** is the first prefix from which every later prefix has the full session's label set. On validation (uniform random, n=2,000): 1 → 7, 3 → 231, 5 → 187, 10 → 625, **15 → 925**, only at the full session → 25. TEST is similar, with 931 at 15.

## 8. Per-label support and rare labels

- **Support in the samples** (full-session labels). Validation: Defense Evasion 367, Discovery 3,052, Execution 1,355, Harmless 468, **Impact 7**, Other 53, Persistence 2,688. TEST: 353 / 3,025 / 1,334 / 458 / **2** / 67 / 2,658.
- **Impact** (7 validation, 2 TEST, 27 in the whole dataset) is far too rare for any conclusion: its full-session F1 is 0.22 on validation and 0.00 on TEST.
- **Other** (53 / 67) and **Harmless** (468 / 458) are enriched in the sample, so their figures are indicative, not precise.
- **Exact-set agreement for sessions whose true labels include a rare label.** Validation figures, with TEST in brackets:

  | Prefix | Impact (n = 7 / 2) | Other | Harmless |
  |---|---:|---:|---:|
  | 5 | 0.00 [0.00] | 0.96 [1.00] | 0.15 [0.15] |
  | 10 | 0.40 [0.00] | 0.96 [1.00] | 0.99 [0.99] |
  | 15 | 0.75 [1.00] | 0.98 [1.00] | 1.00 [1.00] |

- **Full-session per-label figures, TEST uniform random:** Harmless support 22, F1 0.145; Other support 3, F1 0.857; Impact support 0, not computable.

## 9. Latency and memory

**Procedure** (`phase10_latency.json`):
- A fresh process. Cold start (SHA-256 check, load, smoke inference) is timed separately: **6.0 s**.
- 10 warm-up calls.
- Then 3 repetitions × 60 validation sessions (each with at least 25 commands) × each prefix length, giving n=180 per cell, with 0 failures and 0 exclusions.
- Model calls and router calls alternate order. Batch size 1, CPU.

| Prefix | Preprocessing p50 / p95 (ms) | Phase 8 model p50 / p95 (ms) | Router end to end p50 / p95 (ms) |
|---|---:|---:|---:|
| 1 | 0.07 / 0.12 | 34.5 / 66.5 | 50.1 / 56.7 |
| 3 | 0.12 / 0.18 | 49.3 / 66.9 | 63.7 / 72.1 |
| 5 | 0.16 / 0.20 | 74.1 / 112.2 | 100.3 / 114.5 |
| 10 | 0.29 / 0.36 | 107.4 / 141.3 | 128.9 / 145.8 |
| 15 | 0.36 / 0.43 | 123.8 / 168.6 | 144.2 / 157.0 |
| 20 | 0.43 / 0.53 | 124.5 / 161.5 | 145.0 / 159.9 |
| 25 | 0.87 / 1.01 | 123.9 / 161.4 | 146.8 / 159.3 |
| full | 0.88 / 1.27 | 124.9 / 173.0 | 148.8 / 160.8 |

- The model's latency stops growing at about 15 commands, where inputs reach 128 tokens.
- Router overhead was about 15–20 ms at p50 in this run, against 1.8 ms in the Phase 9 benchmark. The machine's load average was 6.5 on 6 logical CPUs, and the cause wasn't isolated. Either way, all values are under 10% of the 2000 ms router timeout. No project latency target exists.
- **Memory** (VmRSS / VmHWM): 1,342.7 MiB after loading the dataset and importing torch/transformers; 1,573.0 MiB after router start-up (+230 MiB for the model); 1,603.8 MiB at the end; peak 2,415.7 MiB. These include the dataset needed to build prefixes. The production-like figure, without the dataset, is in Phase 9: 712 MiB after start-up, peak 953 MiB.
- **Environment:** Intel i7-10850H, 6 logical CPUs, 11,396 MiB RAM, Ubuntu (kernel 7.0.0-42), Python 3.14.4, torch 2.14.0+cpu, transformers 5.16.1, 6 torch threads, CPU only. No GPU numbers are claimed.

## 10. Candidate policies

Each policy re-classifies every 5 further commands and classifies once at session close. Before its first checkpoint the session has no model label (§11).

| Policy | Start | Classified before close, val (camp.-weighted / unweighted) | First result = final, val | First result = final, test | Inferences per session incl. close | Label flips between checkpoints |
|---|---:|---:|---:|---:|---:|---:|
| A | 5 | 0.727 / 0.949 | 0.459 | 0.501 | 5.41 | 0.79 |
| B | 10 | 0.565 / 0.925 | 0.578 | 0.650 | 4.46 | 0.36 |
| C | 15 | 0.454 / 0.898 | 0.895 | 0.885 | 3.54 | 0.00 |

Mean commands before the first result: A 4.8, B 9.5, C 14.1. Checkpoints beyond 25 commands are counted but not evaluated. Policy C shows no flips because its later checkpoints see identical, truncated inputs, not because the model is confident.

**Your own lab sessions** (8 of the 14 captured sessions have commands: 1, 1, 2, 3, 6, 7, 7, 11):
- Policy A reaches 4 of them, at 31 s, 60 s, 82 s and 201 s after session start.
- Policy B reaches 1 (108 s).
- Policy C reaches none.

There is no ground truth for these sessions. 7 of their 8 one-command prefixes include `Harmless`, and all 8 full-session predictions include `Harmless`, usually with `Discovery`. That is the same short-session Harmless tendency seen in the dataset.

## 11. Recommendation and trade-offs

**The pre-registered rule selected nothing.** It was applied to validation only (`phase10_evaluation.json → selection`):

| Candidate | Exact-set agreement | Failing per-label agreements | p95 latency |
|---|---|---|---|
| 5 | 0.431 | Defense Evasion 0.759, Discovery 0.888, Execution 0.729, Harmless 0.771, Persistence 0.918 | passes |
| 10 | 0.568 | Defense Evasion 0.920, Discovery 0.922, Execution 0.749, Harmless 0.764 | passes |
| 15 | 0.888 (bar 0.90) | Harmless 0.948 (bar 0.95) | passes |

The outcome is `no_candidate_passed`, which falls under spec §10 rules 3 and 4. Prefix ground truth is missing, so rule 8 applies as well: the decision is **provisional**.

**Provisional recommendation (D-072; nothing activated):**
1. **Don't adopt Policy A (5) or B (10).** On both validation and TEST, first results match the final result in only 46–65% of sessions, and early results carry Harmless labels that later disappear.
2. **If a live checkpoint is needed before the follow-up below, use Policy C.**
   - First inference at **15 commands**, then **only while the input is under 128 tokens** (once the router reports `input_truncated`, the result can't change).
   - **Always classify once at session close**, which covers sessions that end before 15 commands.
   - Operational cost: a delay of 15 commands (the dataset has no per-command timing), about 3.5 inferences per session, and p95 ≤ 161 ms each.
3. **Before the first valid inference**, the session must be in an explicit unknown state. It must not get a model label, and it must not be read as Harmless. Defining that state is Phase 11's job (Observation Builder).
4. **Owner decision needed before Phase 11.** Under Policy C, the lab sessions in the current tests (11 commands at most) would be classified only at session close, so the RL agent would have no classification while they're live. Either accept that, or approve an earlier checkpoint whose output is explicitly treated as low-confidence. The evidence above says early labels are unreliable.

**Proposed follow-up experiment** (needs separate approval; no retraining was done):
1. **Prefix ground truth.** Have humans label the commands of about 120 stratified validation/TEST sessions, then compute real prefix precision/recall/F1. This is option B from the audit.
2. **Context beyond 128 tokens.** Measure, without switching to them:
   - a longer `max_length`;
   - a "first part + latest commands" window, to preserve early evidence (spec §10 rule 5).
3. **Fine-tuning on prefixes.** Only if items 1 and 2 justify it: fine-tune on variable-length prefixes using correct prefix labels, and re-evaluate with this same harness.

## 12. Tests and reproducibility

Every command below was run on the final code. Environment is as in §9: `.venv-ml` has torch, numpy, scikit-learn, pyarrow and jsonschema; `.venv` has only the standard library and pytest.

| # | Command | Exit | Result |
|---|---|---|---|
| T1 | `./.venv-ml/bin/python -m pytest -q -rs -p no:cacheprovider` (full suite, real artifacts and dataset) | 0 | **430 passed, 0 failed, 0 skipped**: Phase 7 68, Phase 8 43, Phase 9 286, Phase 10 33 |
| T2 | `.venv/bin/python -m pytest -q -rs -p no:cacheprovider` | 0 | **301 passed, 38 skipped**. Each skip states its reason: torch, numpy or jsonschema is absent; 2 of them are the new Phase 10 modules |
| T3 | `./.venv-ml/bin/python -m pytest -q tests/unit/test_phase10_prefix_eval.py tests/integration/test_phase10_real.py` (after the last code change) | 0 | **33 passed**: 24 unit (fakes and synthetic), 9 real-artifact |
| T4 | `./.venv-ml/bin/python scripts/phase10/run_eval.py infer --split val` | 0 | 22,117 records, 15,919 distinct texts, all `ok`, 1,422 s |
| T5 | `… infer --split test` | 0 | 21,873 records, 15,727 distinct texts, all `ok`, 1,473 s |
| T6 | `… lab`, then `… latency`, then `… summarize` | 0 | 32 lab records (26 `ok`; 6 `text_empty` from sessions without commands); latency had 0 failures; summary written |
| T7 | Re-run of T4 and T5 with `--out-dir reports/phase10_rerun` | 0 | **Identical**: same 43,990 record keys, 0 mismatched non-latency fields, maximum score difference 0.0, 0 label-set differences, identical session files, sample and config hash (`phase10_reproducibility.json`) |
| T8 | `… summarize` re-run with the final runner code | 0 | `phase10_evaluation.json` identical apart from its timestamp |
| T9 | `python3 -m compileall -q scripts/phase10 tests` and an AST check for unused imports | 0 | OK; one unused import was removed. No linter or type checker is configured |

The unit tests use fakes; the real-artifact tests are in `test_phase10_real.py`. The `phase10_evaluation.json` figures are checked against the record files by `test_evidence_agrees_with_a_recomputation_from_the_record_files`, which recomputes the 5-command agreement and the selection outcome. The dataset files' SHA-256 values were unchanged before, between and after both runs.

**Spec §12 coverage:**

| # | Required test | Test(s) |
|---|---|---|
| 1 | Cumulative commands in order | `test_prefixes_are_cumulative_and_keep_original_order`, `test_whitespace_commands_do_not_count_but_stay_in_the_text` |
| 2 | Sessions shorter than a checkpoint | `test_sessions_shorter_than_a_checkpoint_are_unavailable_not_padded` |
| 3 | Deterministic prefixes | `test_prefix_generation_is_deterministic`, `test_stored_fingerprints_are_reproduced_by_a_fresh_build` (real) |
| 4 | All prefixes of a session in one split | `test_all_prefixes_of_a_session_stay_in_its_split`, `test_sample_selection_is_deterministic_and_keeps_every_rare_label_session` |
| 5 | No session-ID overlap | `test_overlapping_rows_or_session_ids_are_detected`, `test_split_is_the_training_split_and_has_no_session_overlap` (real) |
| 6 | Preprocessing parity | `test_prefix_text_uses_the_deployed_training_preprocessing`, `test_prefixes_use_the_exact_training_preprocessing` (real, 300 sessions) |
| 7 | Seven outputs in the correct order | `test_scores_are_mapped_by_label_name_not_position`, `test_real_prefixes_classify_with_seven_scores_and_reproduce_without_cache` (real) |
| 8 | Multi-label metrics on a known fixture | `test_multilabel_metrics_on_a_known_fixture` |
| 9 | Stability not labelled as accuracy | `test_stability_metrics_are_labelled_as_agreement_not_accuracy`, `test_stability_sections_never_report_accuracy_metrics` (evidence) |
| 10 | Missing prefix ground truth blocks invalid claims | `test_full_session_labels_cannot_score_incomplete_prefixes` |
| 11 | Rare-label support reported | `test_labels_without_support_are_listed_not_hidden`, rare-label strata test |
| 12 | Cold start separate from warm latency | `test_latency_recorder_separates_cold_start_from_warm_samples` |
| 13 | Failed inference recorded, not dropped | `test_every_record_produces_a_row_including_failures_and_fallbacks` |
| 14 | Repeated runs reproduce the split and records | `test_split_reconstruction_is_reproducible_and_disjoint`, the sample test, T7 |
| 15 | Phase 7/8/9 regression | T1, T2 |

Extra checks: `test_truncated_prefix_gets_exactly_the_full_session_prediction` (real) and `test_record_files_carry_no_session_text_and_match_their_meta`, which also rejects smoke-run outputs.

**Problems found during the work and how they were fixed:**
- One of my own unit assertions wrongly expected a 10-of-11-command prefix to equal the full session. The library was right; I fixed the test.
- One unused import was removed.
- While checking the report against the data, two statements were corrected: the lab-session pattern and the checkpoint-coverage wording.

## 13. Limitations and open issues

- **No prefix-level ground truth.** All prefix results are stability, not accuracy; early disagreement mixes model error with evidence that hasn't arrived yet.
- **Campaign dominance.** 94–95% of the samples share a command-name sequence with training sessions. Campaign weighting and the unseen-campaign subsets (179 / 161 sessions) reduce but don't remove this. The unseen subsets show the same trend, with 15-command agreement of 0.80 and 0.79.
- **Rare labels.** Impact (7 / 2) supports no conclusion; Other and Harmless figures are indicative.
- **Timing.** Delays are in commands; the dataset has no per-command timestamps. Seconds exist only for the 8 lab sessions.
- **Sample, not the full splits.** Rare labels and campaigns are over-represented by design. Population estimates come from the 2,000 uniform-random sessions.
- **Checkpoint coverage.** Only 1,011 of 3,233 validation sample sessions reach 25 commands. Checkpoints after 25, which only those longer sessions have, weren't evaluated. They are counted in the per-session inference totals but not compared.
- **Latency was measured on a loaded shared laptop** (load average 6.5); the router overhead differs from the Phase 9 benchmark.
- **The training pipeline itself:** the notebook's split was by row, which equals session level here because session IDs are unique.

## 14. Acceptance checklist (spec §14)

| # | Criterion | Result | Evidence |
|---|---|---|---|
| 1 | Split by original session ID before prefix generation | PASS | Notebook split reused; session IDs unique; reconstruction equals the saved label files; prefixes built afterwards (§3) |
| 2 | No session leaks across train/validation/TEST | PASS | `assert_disjoint` on rows and session IDs in every run, plus tests. Campaign-level near-duplicates are disclosed (§3, §13) |
| 3 | Cumulative prefixes 1, 3, 5, 10, 15 and full generated where available | PASS | §4 counts, plus 20 and 25; unavailable prefixes counted, never padded |
| 4 | Training preprocessing and model input contract verified and preserved | PASS | 6,432 of 6,432 full texts equal the training text (the runner aborts otherwise); parity tests; the deployed router path used (§5) |
| 5 | All seven scores and predicted labels recorded for every prefix | PASS | `records_*.jsonl` (43,990 rows plus 32 lab rows); seven-score test |
| 6 | Prefix metrics use valid prefix ground truth only | PASS | None computed, because none exists; the guard refuses full-session labels for prefixes (§6) |
| 7 | Full-session comparison reported separately as agreement | PASS | §7; `metric_kind = prefix_full_session_agreement`, `is_accuracy = false` |
| 8 | Rare-label support and limitations explicit | PASS | §8: Impact 7 / 2, Other 53 / 67, Harmless 468 / 458 |
| 9 | CPU p50/p95 latency and memory, with environment | PASS | §9; `phase10_latency.json` |
| 10 | Candidate policies compared | PASS | §10 (A, B, C on validation, TEST and the lab sessions) |
| 11 | Policy recommended on evidence, or the reason none can be selected stated | PASS (provisional) | §11: the pre-registered rule selected none; provisional Policy C with stated conditions; follow-up proposed (D-072, D-073) |
| 12 | Automated tests pass | PASS | T1–T3 |
| 13 | Real-artifact evaluation executed, limitations documented | PASS | T4–T6; §13 |
| 14 | Phase 7/8/9 regression passes | PASS | T1 (68 / 43 / 286), T2 |
| 15 | Report reproducible and consistent with the raw results | PASS | T7, T8; the evidence-recomputation test; the record files match their meta hashes |

## 15. Status

**READY.** Every mandatory acceptance criterion was verified by commands that were actually run. This does not mean a five-command checkpoint works. The evidence says it doesn't, and the policy that came out of the evaluation (D-072) remains **provisional and not activated** until you decide on it and the follow-up (D-073) has been considered. Phase 11 has not been started.
