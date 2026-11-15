# Sealed TEST set — annotation and adjudication provenance (D-093, D-094)

Label-free record of how the two blinded passes and the AI expert adjudication of the sealed TEST sample were
produced. No label, status, rationale, command text or opaque item key appears here; work items are named by their
position (1–100) in `private/work_items.jsonl`. Agreement figures are AI-to-AI (pass A vs pass B), never human accuracy.

## Authorization

- Owner instruction: chat, 2026-11-14, recorded as D-093. Code gate opened at `34fb090`.
- `ANNOTATION_AUTHORIZATION.json` written by `sealed_test.py authorize --decision D-093` and committed at `1bbf010`
  (SHA-256 `dfbf89748504e4169a70a67521f264cbdcb17ad09da7be3d4225725f2a9e3867`). It binds manifest
  `49ab49d9d08fe87a7df09af07d9cc58789ab1ad50bae6a5970442ffdb2f848c6` and every preparation-file hash (D-091).
- `sealed_test.py validate` passed all 11 checks before annotation, with both passes present and with `final_gt/`
  present.

## Annotators

- Ten fresh subagents started by the coordinating Claude Code session (2026-11-14/15), with no conversation history:
  five for pass A, five for pass B, one per chunk. Model reported by the harness for the annotator requests:
  `claude-opus-4-8`.
- Chunks (positions in `work_items.jsonl`, balanced by command count): 1 = 1–23, 2 = 24–42, 3 = 43–59, 4 = 60–82,
  5 = 83–100. Each pass covers all 100 work items and 560 judgements.
- Each annotator was told to read only the three permitted files (the guideline v1.1 copy `ANNOTATION_GUIDELINES.md`,
  its own lines of `private/work_items.jsonl`, `private/payloads.jsonl`). It was also told never to open any other
  annotation file, repository code, model output or the other pass's work, and never to reproduce command text.
  Pass A and pass B worked independently, writing to separate folders.
- Three annotators (pass A chunk 5, pass B chunks 2 and 3) hit the account's usage limit mid-run. Each was resumed
  under the same rules from where it stopped; none was replaced.

## Structural validation

Each chunk, and then each merged pass, was checked with `gt.validate_pass_output` against the set's guideline mapping
table, with sanitization against the raw commands. Only error counts were reported to the coordinator: no label,
status or rationale. Result: 0 errors in all ten chunks and in both merged passes. Coverage is exact, `files_read` is
limited to the three permitted files, and `guideline_version` is as guideline §11 instructs.

## Annotator provenance statements (label-free, asked of every annotator in the same words)

- All ten report reading only the three permitted files, and opening no repository code, other annotation file,
  model output, other annotator's output or web page. Two note that the project's CLAUDE.md (and in one case the
  memory index) was loaded into their context automatically by the harness; they did not open it. It contains no
  sealed labels or model output.
- Nine of ten assigned every command-level label by hand. Their scripts held those hand-entered labels and derived
  only the prefix fields mechanically: label union up to k, strongest strength, §8 status, and default confidence with
  manual overrides. Reasoning text came from templates plus the annotator's notes.
- Pass A chunk 4 reused one hand-written label list for near-identical sessions, with command numbers shifted and
  checked against each session. Pass B chunk 2 shared one hand-written entry across commands it had read as identical.
- **Disclosed deviation: pass A, chunk 2 (positions 24–42, 19 work items).** The annotator read every command and
  decided how each form should be labelled. A regex helper in its build script then *assigned* the command-level labels
  for the repeated forms in 12 of these 19 items. The other 7 items, and specific commands in several more, were
  labelled by hand. Every script-assigned label was printed next to its command and checked line by line against the
  annotator's own reading. The project owner accepted this chunk with disclosure on 2026-11-15 (D-094) rather than
  re-annotating it.

## Merge

Each pass file is the byte-for-byte concatenation of its five chunk files in item order (verified), written to the
git-ignored `private/`:

| file | records | SHA-256 |
|---|---:|---|
| `private/pass_a_output.jsonl` | 100 | `9714b1713fc21054a45526a8e25b1a337da4dab945a1cc7cad11f7676a8133d1` |
| `private/pass_b_output.jsonl` | 100 | `14d8c742b1ae1b96e69e8f8cf028a042e46ed3124ac8cbe183bca1fb1ddca6df` |

The scratch chunk copies were deleted after the byte comparison.

## AI expert adjudication

- `ai_adjudicate build --set-dir data/annotations/phase10_prefix_ground_truth_sealed_test`, code at `34fb090`
  (`ai_adjudicate.py` unchanged since `e6dae87`, D-092). Adjudicator: "AI expert adjudication with
  scripts/prefix_gt/ai_adjudicate.py (D-080 method), run by Claude Opus 5.5 (claude-opus-5-5)". Date 2026-11-15. No
  model prediction was read.
- Integrity: all 17 sealed checks pass (authorization record valid, guideline v1.1, D-087 parameters, every
  preparation file and index file against the manifest, 0 structural and 0 coverage errors in both passes).
- Result: 560 prefixes. 551 have identical label sets in both passes and are accepted concordantly. 9 are
  disagreements that no documented detector decides; they are preserved as UNRESOLVED (labels and status null), so
  0 disagreements were resolved by adjudication. 551 prefixes are eval-ready; 0 records are invalid. The 9 UNRESOLVED
  prefixes are handled by D-089: not scored, reported separately, Track B.
- `ai_adjudicate verify` (temporary rebuild inside `private/`) reproduced all compared outputs byte for byte.

| reference file (`private/final_gt/`) | SHA-256 |
|---|---|
| `prefix_ground_truth.jsonl` | `379bbc7c07598e3b2c8f8cc28646cf6396396f87991f5c6bd031266fce4d1eeb` |
| `eval_ready_subset.jsonl` | `3de8ca1db1951e821b8e259cb84184888d287f96aff323c6b1d7b620a21e44e8` |
| `ai_adjudication.jsonl` | `a53f88d738cda33ed6ca2cd15da55f23c1ced95907fbf8da92c0aa3062960b07` |
| `adjudication_report.md` | `af02abd1c3065a48657403d73976b93bf1af22184df95a8fc25b3a619c32391b` |
| `FINAL_GT_MANIFEST.json` | `b316bcb50e80485fba3a32f6fca0d9868a6f78303e53c4c34a6445783d928ca0` |
| `FINALIZATION_PROCESS.md` | `38ee6fc151074ec6e585340c3bb5a0aa6159f345527b9f55dfb4b513d479526f` |

## Sealing

Only the pre-registered one-shot `gt_model_eval test-run` may read these labels (D-083, D-085). No model has been run
on this set. The TEST pre-registration, the TEST gate and `test-run` each still need their own owner approval.
