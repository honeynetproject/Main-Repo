"""Step A: evaluate the EXISTING trained DistilBERT classifier against the AI-adjudicated prefix ground truth.

Evaluation only. Nothing here trains, fine-tunes or modifies the model, its tokenizer, its threshold, the Phase 9
router, the training dataset or the Phase 10 reference dataset. Inputs are read; outputs go only to the git-ignored
`data/annotations/phase10_prefix_ground_truth/private/model_evaluation/`.

Population: VALIDATION prefixes only. TEST records are filtered out at load time, counted, and never classified,
scored or used for any choice. The single exception is the gated one-shot `test-run` (D-085/D-086, see below).

Inference: the production path, Phase 9 `ClassifierRouter.classify()` (Phase 8 loader, MAX_LENGTH 128, global
threshold 0.5), exactly as Phase 10 used it. Prefix input k = the first k counted commands of the session's raw
dataset string, built with Phase 7 `build_full_session` (the training preprocessing). Each input is checked against
the prefix table's fingerprint and against the first k commands; no later command can enter it.

Rules followed (guideline v1.1 §12, SAMPLING_REPORT "Guidance for the future prefix-level evaluation"):
  * metrics are on adjudicated label SETS, not evidence strength;
  * INSUFFICIENT_EVIDENCE prefixes are NOT scored as ordinary all-negative rows in the primary result; they get a
    separate unsupported-prediction analysis (and an explicitly secondary all-negative view);
  * sensitivity: label cells resting only on EXE-07 / HAR-01 / PER-01 / PER-03 (`eval_exclusions`) are masked;
  * Impact: counts only (insufficient support); macro-averages with and without Impact;
  * Other and Harmless: support reported with every figure;
  * campaign-weighted figures next to uniform ones; seen vs unseen campaigns;
  * the reference is AI-adjudicated, not human-verified; this is never reported as human accuracy.

Run from the repository root with .venv-ml (torch, transformers, numpy, scikit-learn, pyarrow):
  python -m scripts.phase10.gt_model_eval leakage   # data-leakage audit (loads the training encodings, ~6 GB RAM)
  python -m scripts.phase10.gt_model_eval infer     # classify every validation prefix through the router
  python -m scripts.phase10.gt_model_eval report    # metrics + reports + manifest from the saved predictions
  python -m scripts.phase10.gt_model_eval all

Options (D-086). With none of them the run is exactly the original Step A: RESCUED, validation, the D-076 annotation
set, outputs in private/model_evaluation/.
  --checkpoint NAME --sha256 HEX           another checkpoint, relative to models/models (e.g.
                                           ../prefix_out/PREFIX_checkpoint.pth), pinned by SHA-256
  --comparator NAME --comparator-sha256 HEX  a second pinned checkpoint scored on the same inputs (e.g. RESCUED)
  --set-dir DIR                            another annotation set with the D-076 layout
  --out-dir DIR                            required whenever any option above is used
The Phase 9 rule fallback is always scored on the same inputs, and every predictor gets the D-085 session-phase
metrics. TEST is never evaluated by these commands:
  python -m scripts.phase10.gt_model_eval test-run  # the ONLY TEST path; every setting comes from the frozen
                                                    # scripts/phase10/test_preregistration.json, and it refuses
                                                    # unless the owner gate (scripts/phase10/test_gate.py) is set,
                                                    # every frozen hash matches and its output folder is new
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import platform
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from scripts.prefix_gt import gt

ROOT = gt.ROOT
DEFAULT_SET_DIR = gt.OUT                               # the D-076 annotation set
SET_DIR = DEFAULT_SET_DIR
PRIVATE = SET_DIR / "private"
FINAL = PRIVATE / "final_gt"
DEFAULT_OUT = PRIVATE / "model_evaluation"
OUT = DEFAULT_OUT
MODEL_DIR = ROOT / "models/models"
PROCESSED = ROOT / "models/data/processed"
PREFIX_TRAINING_PARQUET = PROCESSED / "prefix_training/prefix_train.parquet"
LABELS = gt.LABELS                                     # model output order (= ai_core.classifier.contract.LABELS)
THRESHOLD = 0.5                                        # contract value; asserted against the contract at run time
DEFAULT_CHECKPOINT = "RESCUED_checkpoint.pth"
DEFAULT_SHA256 = "d2087f59d336150ac07d4a10903862a0467d53f56b6699d21d4199a261bb9ee1"
CHECKPOINT = DEFAULT_CHECKPOINT                        # relative to MODEL_DIR
MODEL_SHA256 = DEFAULT_SHA256
COMPARATOR: Optional[Tuple[str, str]] = None           # (checkpoint relative to MODEL_DIR, sha256) or None
EVAL_SPLIT = "validation"
SPLIT_PART = {"validation": "val", "test": "test"}     # reference split name -> notebook partition name
EXPECTED_VALIDATION = 311
SENSITIVITY_MAPPINGS = ("EXE-07", "HAR-01", "PER-01", "PER-03")
BOOTSTRAP_SEED = 20261110
BOOTSTRAP_REPS = 2000
GROUP_ORDER = ["k=1", "k=2", "k=3", "k=5", "k=10", "k=15", "full (k=n>15)"]
EARLY_GROUPS = ("k=1", "k=2", "k=3", "k=5")            # D-085 P2 population: checkpoint groups k <= 5
# D-089: a reference record the AI adjudication could not decide (ai_adjudicate.UNRESOLVED; labels and status are
# null). It has no reference phase: it is never phase NONE, never in a P1-P3 denominator or any scored metric, and is
# reported separately (counts, rates, Track B prediction stability). Its session stays in the sample.
UNRESOLVED_RESOLUTION = "UNRESOLVED_INSUFFICIENT_BASIS"


def is_unresolved(rec: Mapping) -> bool:
    return rec.get("resolution_status") == UNRESOLVED_RESOLUTION or rec.get("labels") is None

# D-084 session-phase mapping (provisional reading of D-021): highest stage present wins; only Harmless/Other/no
# label -> NONE. test-run refuses if the frozen pre-registration states a different mapping.
PHASE_STAGE = {"Discovery": 1, "Execution": 2, "Impact": 2, "Persistence": 3, "Defense Evasion": 3}
PHASE_NAMES = ("NONE", "RECON", "EXPLOIT", "PERSIST")

REFERENCE_FILES = ("prefix_ground_truth.jsonl", "eval_ready_subset.jsonl", "FINAL_GT_MANIFEST.json",
                   "ai_adjudication.jsonl", "adjudication_report.md")
TOKENIZER_FILES = ("distilbert-base-uncased/vocab.txt", "distilbert-base-uncased/config.json",
                   "distilbert-base-uncased/tokenizer_config.json")
MODEL_FILES = (DEFAULT_CHECKPOINT,) + TOKENIZER_FILES
OUTPUT_FILES = ("step_a_evaluation_report.md", "validation_metrics.json", "per_checkpoint_metrics.json",
                "per_class_metrics.json", "data_leakage_audit.md", "evaluation_manifest.json")
AUX_FILES = ("predictions_validation.jsonl", "leakage_audit.json")

PREREGISTRATION = ROOT / "scripts/phase10/test_preregistration.json"
PREREGISTRATION_SCHEMA = "phase10-test-preregistration/1.0"
CRITERIA_KEYS = {"P1": {"min", "ci_lower_min"}, "P2": {"min"}, "P3": {"max"}, "P4": {"max_exclusive"},
                 "P5": set(), "P6": set()}


def is_default_run() -> bool:
    return (CHECKPOINT == DEFAULT_CHECKPOINT and MODEL_SHA256 == DEFAULT_SHA256 and COMPARATOR is None
            and Path(SET_DIR).resolve() == Path(DEFAULT_SET_DIR).resolve() and EVAL_SPLIT == "validation")


def _hex64(v, name):
    if not (isinstance(v, str) and len(v) == 64 and all(c in "0123456789abcdef" for c in v)):
        raise SystemExit(f"{name} must be a 64-character lowercase hex SHA-256")
    return v


def configure(checkpoint=None, sha256=None, comparator=None, comparator_sha256=None, set_dir=None, out_dir=None,
              split="validation") -> None:
    """Point the module at a checkpoint / annotation set / output folder (the same rebinding pattern as
    scripts/prefix_gt/cli.py _set_out). With no arguments it restores the original Step A configuration."""
    global CHECKPOINT, MODEL_SHA256, COMPARATOR, SET_DIR, PRIVATE, FINAL, OUT, EVAL_SPLIT, MODEL_FILES, AUX_FILES
    if (checkpoint is None) != (sha256 is None):
        raise SystemExit("--checkpoint and --sha256 go together")
    if (comparator is None) != (comparator_sha256 is None):
        raise SystemExit("--comparator and --comparator-sha256 go together")
    if split not in SPLIT_PART:
        raise SystemExit(f"split must be one of {sorted(SPLIT_PART)}")
    CHECKPOINT = checkpoint or DEFAULT_CHECKPOINT
    MODEL_SHA256 = _hex64(sha256, "--sha256") if sha256 else DEFAULT_SHA256
    COMPARATOR = (comparator, _hex64(comparator_sha256, "--comparator-sha256")) if comparator else None
    SET_DIR = Path(set_dir).resolve() if set_dir else DEFAULT_SET_DIR
    PRIVATE = SET_DIR / "private"
    FINAL = PRIVATE / "final_gt"
    EVAL_SPLIT = split
    MODEL_FILES = (CHECKPOINT,) + TOKENIZER_FILES
    AUX_FILES = (pred_file("primary"), "leakage_audit.json")
    if out_dir:
        OUT = Path(out_dir).resolve()
    elif is_default_run():
        OUT = DEFAULT_OUT
    else:
        raise SystemExit("--out-dir is required for any run other than the original Step A configuration")


def pred_file(kind: str = "primary") -> str:
    return {"primary": f"predictions_{EVAL_SPLIT}.jsonl", "comparator": f"predictions_{EVAL_SPLIT}_comparator.jsonl",
            "rules": f"predictions_{EVAL_SPLIT}_rules.jsonl"}[kind]


def sha(p: Path) -> str:
    return gt.sha256_file(p)


def group_of(k: int, n: int) -> str:
    return f"k={k}" if k in gt.CHECKPOINTS else "full (k=n>15)"


def dump(path: Path, obj) -> None:
    path.write_text(json.dumps(obj, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")


# ---- reference (validation only) ------------------------------------------------------------------------------
def load_reference() -> Tuple[List[dict], dict]:
    """Records of EVAL_SPLIT only; the other split is counted and dropped at load (validation by default)."""
    rows = gt.read_jsonl(FINAL / "prefix_ground_truth.jsonl")
    other = "test" if EVAL_SPLIT == "validation" else "validation"
    sel = [r for r in rows if r["split"] == EVAL_SPLIT]
    info = {"records_total": len(rows), f"records_{EVAL_SPLIT}": len(sel),
            f"records_{other}_excluded": sum(1 for r in rows if r["split"] == other),
            "records_other_split": sum(1 for r in rows if r["split"] not in ("validation", "test"))}
    if info["records_other_split"]:
        raise SystemExit("reference has records outside validation/test")
    return sel, info


def session_table() -> Dict[str, dict]:
    with open(SET_DIR / "sessions.csv", newline="", encoding="utf-8") as f:
        return {r["session_id"]: r for r in csv.DictReader(f)}


def ref_matrix(rec: Mapping) -> List[bool]:
    if is_unresolved(rec):          # D-089: a null label set is not "no label"; scoring it would be a silent error
        raise ValueError("an UNRESOLVED reference has no label set and is never scored (D-089)")
    labs = set(rec["labels"])
    return [l in labs for l in LABELS]


def sensitivity_mask(rec: Mapping) -> List[bool]:
    """True = cell scored. A label whose ONLY support is a sensitivity mapping is masked (not scored either way)."""
    masked = {x["label"] for x in rec.get("eval_exclusions", []) if set(x["only_supported_by"]) <= set(SENSITIVITY_MAPPINGS)}
    return [l not in masked for l in LABELS]


# ---- prefix inputs (dataset raw commands, first k only) -------------------------------------------------------
def build_inputs(refs: Sequence[Mapping]) -> Tuple[List[dict], dict]:
    from ai_core.sessions.fullsession import build_full_session
    from scripts.phase10 import prefix_eval as P
    ds = gt.load_dataset()
    key_map = json.loads((PRIVATE / "key_map.json").read_text())
    full = {}
    for p in gt.read_jsonl(PRIVATE / "prefixes_full.jsonl"):
        full[(p["item_key"], p["prefix_length"])] = p
    cmds_by_item = {c["item_key"]: c for c in gt.read_jsonl(PRIVATE / "commands.jsonl")}
    sessions = session_table()
    inputs, checks = [], Counter()
    for r in refs:
        key, k, n = r["item_key"], r["checkpoint_k"], r["n_commands"]
        km = key_map[key]
        row, sid = km["row"], km["session_id"]
        if ds["session_id"][row] != sid:
            raise SystemExit(f"{key}: dataset row {row} is not session {sid}")
        if {"val": "validation"}.get(km["split"], km["split"]) != EVAL_SPLIT:
            raise SystemExit(f"{key}: key map split {km['split']} is not validation")
        cmds = P.split_commands(ds["raw"][row])
        counted = P.nonempty_positions(cmds)
        if len(counted) != n:
            raise SystemExit(f"{key}: {len(counted)} counted commands in the dataset, reference says {n}")
        seg = P.prefix_commands(cmds, k)
        # --- no-lookahead assertions ---
        assert seg == cmds[: counted[k - 1] + 1], key
        assert len(P.nonempty_positions(seg)) == k, key
        if k < n:
            assert len(seg) <= counted[k], key                      # the (k+1)-th counted command is not included
        private_cmds = [c["raw"] for c in cmds_by_item[key]["commands"]]
        assert [seg[i] for i in P.nonempty_positions(seg)] == [c for c in private_cmds if c.strip()][:k], key
        text = build_full_session(seg)
        pf = full.get((key, str(k))) or (full.get((key, "full")) if k == n else None)
        if pf is None:
            raise SystemExit(f"{key}@{k}: no prepared prefix row")
        if gt.fingerprint(text) != pf["text_fingerprint"] or text != pf["cumulative_command_text"]:
            raise SystemExit(f"{key}@{k}: prefix text differs from the prepared prefix table")
        checks["prefix_inputs_verified"] += 1
        st = sessions[sid]
        inputs.append({"prefix_id": r["prefix_id"], "item_key": key, "session_id": sid, "row": row, "k": k, "n": n,
                       "group": group_of(k, n), "is_session_end": k == n, "text": text,
                       "text_fingerprint": pf["text_fingerprint"], "n_segments_used": len(seg),
                       "campaign_key": st["campaign_key"], "campaign_seen_in_train": st["campaign_seen_in_train"] == "True",
                       "original_session_labels": [x for x in st["original_session_labels"].split("|") if x]})
    return inputs, dict(checks)


# ---- inference through the production router -------------------------------------------------------------------
def expected_version(checkpoint: str, sha256: str) -> str:
    """The loader's model_version string for a checkpoint (ai_core/classifier/loader.py)."""
    return f"{checkpoint}@sha256:{sha256[:16]}"


def guard_output(path: Path, version: str) -> None:
    """Refuse to overwrite predictions written for a different model (e.g. the baseline folder)."""
    if path.exists():
        first = next(iter(gt.read_jsonl(path)), None)
        if first is not None and first.get("model_version") != version:
            raise SystemExit(f"{path} holds predictions of {first.get('model_version')}, not {version}; "
                             "choose another --out-dir")


def model_predictions(inputs: Sequence[Mapping], checkpoint: str, sha256: str) -> Tuple[List[dict], int]:
    from ai_core.classifier import ClassificationMetadata, ClassifierRouter
    router = ClassifierRouter(env={"MODEL_DIR": str(MODEL_DIR), "MODEL_CHECKPOINT": checkpoint, "MODEL_SHA256": sha256})
    h = router.health()
    if h.mode != "distilbert":
        raise SystemExit(f"model {checkpoint} unavailable ({h.model_failure_reason}); refusing to score fallback output")
    cache: Dict[str, dict] = {}
    preds = []
    for x in inputs:
        res = cache.get(x["text"])
        if res is None:
            out = router.classify(f"eval-{x['item_key']}-{x['k']}", x["text"],
                                  ClassificationMetadata(command_count_total=x["k"], full_session_rule="section0-v1"))
            if out.method.value not in ("distilbert", "distilbert_with_rule_evidence"):
                raise SystemExit(f"{x['prefix_id']}: router returned {out.method.value}, not the model")
            scores = {l: float(out.scores[l]) for l in LABELS}
            predicted = sorted(out.predicted_labels)
            if predicted != sorted(l for l in LABELS if scores[l] >= THRESHOLD):
                raise SystemExit(f"{x['prefix_id']}: router labels differ from scores >= {THRESHOLD}")
            if out.model_version != expected_version(checkpoint, sha256):
                raise SystemExit(f"router loaded {out.model_version}, expected {expected_version(checkpoint, sha256)}")
            res = {"scores": scores, "predicted_labels": predicted, "status": out.status.value,
                   "method": out.method.value, "input_truncated": bool(out.input_truncated),
                   "model_version": out.model_version}
            cache[x["text"]] = res
        preds.append({k: v for k, v in x.items() if k != "text"} | res)
    return preds, len(cache)


def rule_predictions(inputs: Sequence[Mapping]) -> List[dict]:
    """The Phase 9 deterministic fallback on the same inputs: union of matching rule labels (no scores)."""
    from ai_core.classifier.rules import RuleEngine
    eng = RuleEngine.default()
    preds = []
    for x in inputs:
        ev = eng.evaluate(x["text"])
        labels = sorted({e.label for e in ev})
        preds.append({k: v for k, v in x.items() if k != "text"} | {
            "scores": None, "predicted_labels": labels, "status": "ok" if labels else "uncertain", "method": "rules",
            "input_truncated": False, "model_version": eng.version, "rule_ids": sorted({e.rule_id for e in ev})})
    return preds


def infer(refs: Sequence[Mapping]) -> dict:
    from ai_core.classifier import contract
    assert contract.THRESHOLD == THRESHOLD and tuple(contract.LABELS) == tuple(LABELS)
    inputs, checks = build_inputs(refs)
    guard_output(OUT / pred_file("primary"), expected_version(CHECKPOINT, MODEL_SHA256))
    preds, distinct = model_predictions(inputs, CHECKPOINT, MODEL_SHA256)
    out = {"inputs": len(inputs), "distinct_texts": distinct, "checks": checks,
           "model_version": preds[0]["model_version"] if preds else None}
    comp = None
    if COMPARATOR:
        guard_output(OUT / pred_file("comparator"), expected_version(*COMPARATOR))
        comp, _ = model_predictions(inputs, *COMPARATOR)
        out["comparator_version"] = comp[0]["model_version"] if comp else None
    rules = rule_predictions(inputs)
    out["rules_version"] = rules[0]["model_version"] if rules else None
    OUT.mkdir(parents=True, exist_ok=True)
    gt.write_jsonl(OUT / pred_file("primary"), preds)
    if comp is not None:
        gt.write_jsonl(OUT / pred_file("comparator"), comp)
    gt.write_jsonl(OUT / pred_file("rules"), rules)
    return out


# ---- leakage audit ---------------------------------------------------------------------------------------------
def leakage(refs: Sequence[Mapping]) -> dict:
    """Session-level leakage and distribution-overlap audit of the evaluated split (validation by default) against
    the notebook training partition, plus the incremental-prefix training set when it is present."""
    import numpy as np
    import torch
    from transformers import DistilBertTokenizer
    from scripts.phase10 import prefix_eval as P
    from ai_core.sessions.fullsession import build_full_session
    cfg = json.loads(gt.PHASE10_CONFIG.read_text())
    ds = gt.load_dataset()
    n_rows = len(ds["raw"])
    split = P.reconstruct_split(n_rows, cfg["split"])
    saved = P.verify_split_against_saved_labels(split, P.label_matrix(ds["labels"]), PROCESSED)
    P.assert_disjoint(split, session_ids=ds["session_id"])
    held = SPLIT_PART[EVAL_SPLIT]                       # notebook partition of the evaluated split
    other = "test" if held == "val" else "val"
    train_rows = set(int(r) for r in split["train"])
    held_pos = {int(r): j for j, r in enumerate(split[held])}
    other_rows = set(int(r) for r in split[other])
    train_sids = {ds["session_id"][r] for r in train_rows}
    key_map = json.loads((PRIVATE / "key_map.json").read_text())
    items = sorted({r["item_key"] for r in refs})
    tok = DistilBertTokenizer.from_pretrained(str(MODEL_DIR / "distilbert-base-uncased"), local_files_only=True)

    def ids(text):
        return tuple(tok(text, truncation=True, max_length=128)["input_ids"])

    # 1) partition membership + the saved notebook encodings of the evaluated partition
    members = []
    henc = torch.load(PROCESSED / f"{held}_encodings.pt", map_location="cpu", weights_only=False)
    for key in items:
        km = key_map[key]
        row, sid = km["row"], km["session_id"]
        cmds = P.split_commands(ds["raw"][row])
        text = build_full_session(cmds)
        members.append({"item_key": key, "session_id": sid, "row": row,
                        "in_train_partition": row in train_rows, "in_eval_partition": row in held_pos,
                        "in_other_heldout_partition": row in other_rows, "session_id_in_train": sid in train_sids,
                        "saved_encoding_matches": row in held_pos and
                        tuple(henc["input_ids"][held_pos[row]]) == ids(text)})
    del henc
    # 2) model-input overlap with the training encodings (what the model was actually fitted on)
    tenc = torch.load(PROCESSED / "train_encodings.pt", map_location="cpu", weights_only=False)
    ytr = np.load(PROCESSED / "train_labels.npy")
    train_ids: Dict[Tuple[int, ...], List[int]] = defaultdict(list)
    for j, x in enumerate(tenc["input_ids"]):
        train_ids[tuple(x)].append(j)
    del tenc
    train_texts = {}
    for r in train_rows:
        train_texts.setdefault(build_full_session(P.split_commands(ds["raw"][r])), 0)
    # 3) campaign (command-name sequence) and canonical-content overlap
    train_seq = {P.sequence_key(P.command_name_sequence(P.split_commands(ds["raw"][r]))) for r in train_rows}

    def canon(text: str) -> str:
        toks = []
        for t in text.split():
            if len(t) >= 8 and any(c.isalpha() for c in t) and any(c.isdigit() for c in t):
                t = "<TOK>"
            toks.append("".join(c for c in t if not c.isdigit()))
        return " ".join(toks)

    train_canon = {hashlib.sha256(canon(t).encode()).hexdigest() for t in train_texts}
    sess_rows = []
    for m in members:
        cmds = P.split_commands(ds["raw"][m["row"]])
        text = build_full_session(cmds)
        hits = train_ids.get(ids(text), [])
        sess_rows.append(m | {
            "full_text_in_train_exact": text in train_texts,
            "full_input_ids_in_train": bool(hits), "full_input_ids_train_matches": len(hits),
            "campaign_seen_in_train": P.sequence_key(P.command_name_sequence(cmds)) in train_seq,
            "canonical_content_in_train": hashlib.sha256(canon(text).encode()).hexdigest() in train_canon})
    # 4) prefix inputs that equal a training input exactly
    prefix_rows, prefix_texts = [], []
    for r in refs:
        km = key_map[r["item_key"]]
        cmds = P.split_commands(ds["raw"][km["row"]])
        text = build_full_session(P.prefix_commands(cmds, r["checkpoint_k"]))
        prefix_texts.append(text)
        hits = train_ids.get(ids(text), [])
        lab_sets = Counter(tuple(LABELS[i] for i in range(7) if ytr[j][i]) for j in hits)
        prefix_rows.append({"prefix_id": r["prefix_id"], "k": r["checkpoint_k"], "group": group_of(r["checkpoint_k"], r["n_commands"]),
                            "input_ids_in_train": bool(hits), "train_matches": len(hits),
                            "train_label_sets_of_matches": {"|".join(s): c for s, c in lab_sets.most_common(3)}})
    # 5) the incremental-prefix training set (D-081/D-082), when present
    prefix_training = {"checked": False}
    if PREFIX_TRAINING_PARQUET.is_file():
        import pyarrow.parquet as pq
        t = pq.read_table(PREFIX_TRAINING_PARQUET, columns=["example_session_id", "prefix_text"]).to_pydict()
        ex_sids, pt_texts = set(t["example_session_id"]), set(t["prefix_text"])
        prefix_training = {
            "checked": True, "parquet_sha256": sha(PREFIX_TRAINING_PARQUET),
            "evaluated_sessions_in_prefix_training_examples": sum(1 for m in members if m["session_id"] in ex_sids),
            "evaluated_prefix_texts_in_prefix_training_exact": sum(1 for x in prefix_texts if x in pt_texts),
            "note": "example_session_id names one training session per distinct prefix text, and the builder asserts that "
                    "no validation or TEST row enters the set. Exact text matches are distribution overlap, not leakage"}
    if CHECKPOINT == DEFAULT_CHECKPOINT:
        procedure = {
            "source": "models/section4_language_model_exploration.ipynb cells 12, 18, 20, 24",
            "validation_partition_use": "validation loss computed after each epoch for monitoring only",
            "epochs": "fixed at 4; no early stopping",
            "checkpoint_selection": "weights saved once after the training loop (last epoch), not chosen by validation loss",
            "pos_weight": "computed from training labels only",
            "threshold": "global 0.5; notebook threshold sweeps used the TEST arrays and were not adopted"}
    else:
        procedure = {
            "source": f"not the notebook: see the training report that accompanies {CHECKPOINT} (D-081)",
            "evaluated_split_use": "trained on training-split sessions only; see the prefix-training check in this audit"}
    s = {"evaluated_split": EVAL_SPLIT, "evaluated_sessions": len(sess_rows),
         "in_train_partition": sum(x["in_train_partition"] for x in sess_rows),
         "session_id_in_train": sum(x["session_id_in_train"] for x in sess_rows),
         "in_eval_partition": sum(x["in_eval_partition"] for x in sess_rows),
         "in_other_heldout_partition": sum(x["in_other_heldout_partition"] for x in sess_rows),
         "saved_encoding_matches": sum(x["saved_encoding_matches"] for x in sess_rows),
         "full_text_in_train_exact": sum(x["full_text_in_train_exact"] for x in sess_rows),
         "full_input_ids_in_train": sum(x["full_input_ids_in_train"] for x in sess_rows),
         "campaign_seen_in_train": sum(x["campaign_seen_in_train"] for x in sess_rows),
         "canonical_content_in_train": sum(x["canonical_content_in_train"] for x in sess_rows),
         "evaluated_prefixes": len(prefix_rows),
         "prefix_input_ids_in_train": sum(p["input_ids_in_train"] for p in prefix_rows),
         "prefix_input_ids_in_train_by_group": dict(Counter(p["group"] for p in prefix_rows if p["input_ids_in_train"])),
         "prefix_training": prefix_training}
    if held == "val":                                   # key names of the original Step A outputs and report
        s.update({"validation_sessions": s["evaluated_sessions"], "in_val_partition": s["in_eval_partition"],
                  "in_test_partition": s["in_other_heldout_partition"],
                  "saved_val_encoding_matches": s["saved_encoding_matches"], "validation_prefixes": s["evaluated_prefixes"]})
    out = {"split_reconstruction_matches_saved_labels": saved, "partition_sizes": {k: len(v) for k, v in split.items()},
           "training_procedure": procedure, "sessions": sess_rows, "prefixes": prefix_rows, "summary": s}
    OUT.mkdir(parents=True, exist_ok=True)
    dump(OUT / "leakage_audit.json", out)
    return out


# ---- metrics ---------------------------------------------------------------------------------------------------
def _div(a, b):
    return (a / b) if b else None


def _f1(p, r):
    return (2 * p * r / (p + r)) if (p is not None and r is not None and (p + r) > 0) else (0.0 if p == 0 or r == 0 else None)


def multilabel(Y, Pd, M=None, w=None) -> dict:
    """Y, Pd: list of 7-bool rows; M: scoring mask (True = scored); w: row weights."""
    n = len(Y)
    M = M or [[True] * 7 for _ in range(n)]
    w = w or [1.0] * n
    per = {}
    TP = FP = FN = 0.0
    for j, l in enumerate(LABELS):
        tp = sum(w[i] for i in range(n) if M[i][j] and Y[i][j] and Pd[i][j])
        fp = sum(w[i] for i in range(n) if M[i][j] and not Y[i][j] and Pd[i][j])
        fn = sum(w[i] for i in range(n) if M[i][j] and Y[i][j] and not Pd[i][j])
        tn = sum(w[i] for i in range(n) if M[i][j] and not Y[i][j] and not Pd[i][j])
        p, r = _div(tp, tp + fp), _div(tp, tp + fn)
        per[l] = {"support": tp + fn, "predicted": tp + fp, "tp": tp, "fp": fp, "fn": fn, "tn": tn,
                  "precision": p, "recall": r, "f1": _f1(p, r) if (tp + fn) and (tp + fp) else (0.0 if (tp + fn) else None)}
        if (tp + fn) == 0 and (tp + fp) == 0:
            per[l]["f1"] = None
        if l == "Impact":
            per[l]["insufficient_support"] = True
        TP, FP, FN = TP + tp, FP + fp, FN + fn
    mp, mr = _div(TP, TP + FP), _div(TP, TP + FN)
    supported = [l for l in LABELS if per[l]["support"] > 0]

    def macro(labels):
        vals = [per[l] for l in labels]
        ps = [v["precision"] if v["precision"] is not None else 0.0 for v in vals]
        rs = [v["recall"] for v in vals]
        fs = [v["f1"] if v["f1"] is not None else 0.0 for v in vals]
        return {"labels": labels, "precision": _div(sum(ps), len(ps)), "recall": _div(sum(rs), len(rs)),
                "f1": _div(sum(fs), len(fs))}

    cells = sum(w[i] for i in range(n) for j in range(7) if M[i][j])
    wrong = sum(w[i] for i in range(n) for j in range(7) if M[i][j] and Y[i][j] != Pd[i][j])
    exact = sum(w[i] for i in range(n) if all(Y[i][j] == Pd[i][j] for j in range(7) if M[i][j]))
    return {"n_prefixes": n, "weight_total": sum(w),
            "micro": {"precision": mp, "recall": mr, "f1": _f1(mp, mr), "tp": TP, "fp": FP, "fn": FN},
            "macro_supported_labels": macro(supported),
            "macro_supported_excluding_impact": macro([l for l in supported if l != "Impact"]),
            "exact_match_ratio": _div(exact, sum(w)), "hamming_loss": _div(wrong, cells), "per_class": per}


def campaign_weights(rows) -> List[float]:
    sess_per_camp = defaultdict(set)
    for r in rows:
        sess_per_camp[r["campaign_key"]].add(r["item_key"])
    pref_per_sess = Counter(r["item_key"] for r in rows)
    n_camp = len(sess_per_camp)
    # every campaign weighs the same; within a campaign every session the same; within a session every prefix
    return [1.0 / n_camp / len(sess_per_camp[r["campaign_key"]]) / pref_per_sess[r["item_key"]] * len(rows) for r in rows]


def bootstrap(rows, Y, Pd, M=None) -> dict:
    import numpy as np
    rng = np.random.default_rng(BOOTSTRAP_SEED)
    by_sess = defaultdict(list)
    for i, r in enumerate(rows):
        by_sess[r["item_key"]].append(i)
    sess = sorted(by_sess)
    stats = {"micro_f1": [], "macro_f1_excl_impact": [], "exact_match_ratio": []}
    for _ in range(BOOTSTRAP_REPS):
        pick = [s for s in rng.choice(sess, size=len(sess), replace=True)]
        idx = [i for s in pick for i in by_sess[s]]
        m = multilabel([Y[i] for i in idx], [Pd[i] for i in idx], [M[i] for i in idx] if M else None)
        stats["micro_f1"].append(m["micro"]["f1"] or 0.0)
        stats["macro_f1_excl_impact"].append(m["macro_supported_excluding_impact"]["f1"] or 0.0)
        stats["exact_match_ratio"].append(m["exact_match_ratio"] or 0.0)
    return {k: {"ci95": [float(np.percentile(v, 2.5)), float(np.percentile(v, 97.5))]} for k, v in stats.items()} | {
        "method": f"session-cluster bootstrap, {BOOTSTRAP_REPS} resamples of the {len(sess)} {EVAL_SPLIT} sessions, seed {BOOTSTRAP_SEED}"}


def confidence_profile(rows, Y) -> dict:
    import numpy as np
    pos, neg, maxp = [], [], []
    for r, y in zip(rows, Y):
        s = [r["scores"][l] for l in LABELS]
        maxp.append(max(s))
        for j in range(7):
            (pos if y[j] else neg).append(s[j])
    def d(v):
        if not v:
            return None
        a = np.array(v)
        return {"n": len(v), "mean": float(a.mean()), "median": float(np.median(a)), "p10": float(np.percentile(a, 10)),
                "p90": float(np.percentile(a, 90)), "share_in_0.3_0.7": float(((a > 0.3) & (a < 0.7)).mean()),
                "histogram_0.1_bins": np.histogram(a, bins=10, range=(0, 1))[0].tolist()}
    return {"reference_positive_cells": d(pos), "reference_negative_cells": d(neg), "max_probability_per_prefix": d(maxp)}


def threshold_free(rows, Y) -> dict:
    from sklearn.metrics import average_precision_score, roc_auc_score
    out = {}
    for j, l in enumerate(LABELS):
        y = [int(v[j]) for v in Y]
        s = [r["scores"][l] for r in rows]
        if 0 < sum(y) < len(y):
            out[l] = {"support": sum(y), "average_precision": float(average_precision_score(y, s)),
                      "roc_auc": float(roc_auc_score(y, s))}
        else:
            out[l] = {"support": sum(y), "average_precision": None, "roc_auc": None}
    return out


def confusion(rows, Y, Pd) -> dict:
    missed_with = defaultdict(Counter)
    spurious = Counter()
    fp_in_session_labels = Counter()
    fp_total = Counter()
    for r, y, p in zip(rows, Y, Pd):
        ref = {LABELS[j] for j in range(7) if y[j]}
        pr = {LABELS[j] for j in range(7) if p[j]}
        for m in ref - pr:
            for s in pr - ref:
                missed_with[m][s] += 1
            if not (pr - ref):
                missed_with[m]["(nothing spurious)"] += 1
        for s in pr - ref:
            spurious[s] += 1
            fp_total[s] += 1
            if s in r["original_session_labels"]:
                fp_in_session_labels[s] += 1
    return {"missed_label_vs_spurious_label": {m: dict(c) for m, c in missed_with.items()},
            "false_positive_counts": dict(spurious),
            "false_positives_that_are_in_the_full_session_dataset_label": {
                l: {"fp": fp_total[l], "in_session_label": fp_in_session_labels[l],
                    "share": _div(fp_in_session_labels[l], fp_total[l])} for l in fp_total}}


def insufficient_analysis(rows) -> dict:
    any_pred = sum(1 for r in rows if r["predicted_labels"])
    return {"n_prefixes": len(rows), "with_any_predicted_label": any_pred, "share_with_any_predicted_label": _div(any_pred, len(rows)),
            "predicted_label_counts": dict(Counter(l for r in rows for l in r["predicted_labels"])),
            "router_status": dict(Counter(r["status"] for r in rows)),
            "by_group": {g: {"n": sum(1 for r in rows if r["group"] == g),
                             "with_any_predicted_label": sum(1 for r in rows if r["group"] == g and r["predicted_labels"])}
                         for g in GROUP_ORDER if any(r["group"] == g for r in rows)},
            "max_probability": confidence_profile(rows, [[False] * 7 for _ in rows])["max_probability_per_prefix"]}


def trajectory(rows, Y, Pd) -> dict:
    by_sess = defaultdict(list)
    for r, y, p in zip(rows, Y, Pd):
        by_sess[r["item_key"]].append((r["k"], y == p))
    improved = worsened = stable = 0
    for s, seq in by_sess.items():
        seq.sort()
        ems = [e for _, e in seq]
        if len(ems) < 2:
            continue
        if ems[-1] and not ems[0]:
            improved += 1
        elif ems[0] and not ems[-1]:
            worsened += 1
        else:
            stable += 1
    return {"sessions_with_2plus_scored_prefixes": improved + worsened + stable,
            "first_wrong_last_exact": improved, "first_exact_last_wrong": worsened, "same_outcome_first_and_last": stable}


def contested_labels(rec: Mapping) -> set:
    """Labels on which pass A and pass B disagreed for this prefix (the adjudication decided them)."""
    d = rec.get("final_adjudication_decision") or {}
    a = set((rec.get("pass_a_decision") or {}).get("labels", {}))
    b = set((rec.get("pass_b_decision") or {}).get("labels", {}))
    return (a ^ b) | set(d.get("changed_vs_pass_a", [])) | set(d.get("changed_vs_pass_b", []))


def convention_diagnostic(preds: Sequence[Mapping]) -> dict:
    """At session end (k = n) the dataset's original full-session label describes the same commands the reference
    judges, so the three can be compared there. Diagnostic only: the dataset label is never prefix ground truth."""
    end = [p for p in preds if p["is_session_end"]]
    O = [[l in p["original_session_labels"] for l in LABELS] for p in end]
    R = [ref_matrix(p["ref"]) for p in end]
    Pm = [[l in p["predicted_labels"] for l in LABELS] for p in end]
    diff = {l: {"reference_only": sum(1 for o, r in zip(O, R) if r[j] and not o[j]),
                "dataset_label_only": sum(1 for o, r in zip(O, R) if o[j] and not r[j])} for j, l in enumerate(LABELS)}
    strip = lambda m: {k: v for k, v in m.items() if k != "per_class"} | {
        "per_class_f1": {l: m["per_class"][l]["f1"] for l in LABELS}}
    return {"n_sessions": len(end),
            "model_vs_dataset_label": strip(multilabel(O, Pm)),
            "reference_vs_dataset_label": strip(multilabel(O, R)),
            "model_vs_reference": strip(multilabel(R, Pm)),
            "reference_vs_dataset_label_differences": diff,
            "note": "rows: session-end prefix of every validation session; first-named set is scored against the second"}


# ---- D-085 session-phase metrics, predictor summaries and acceptance -------------------------------------------
def phase_of(labels: Iterable[str]) -> int:
    """D-084 mapping: highest stage present (1 RECON, 2 EXPLOIT, 3 PERSIST); only Harmless/Other/none -> 0 NONE."""
    return max((PHASE_STAGE.get(l, 0) for l in labels), default=0)


def session_bootstrap(rows: Sequence[Mapping], stat) -> dict:
    """Session-cluster bootstrap of stat(rows) -> float|None, same seed and resample count as Step A."""
    import numpy as np
    rng = np.random.default_rng(BOOTSTRAP_SEED)
    by_sess = defaultdict(list)
    for r in rows:
        by_sess[r["item_key"]].append(r)
    sess = sorted(by_sess)
    vals = []
    for _ in range(BOOTSTRAP_REPS):
        v = stat([r for s in rng.choice(sess, size=len(sess), replace=True) for r in by_sess[s]])
        if v is not None:
            vals.append(v)
    ci = [float(np.percentile(vals, 2.5)), float(np.percentile(vals, 97.5))] if vals else [None, None]
    return {"ci95": ci, "method": f"session-cluster bootstrap, {BOOTSTRAP_REPS} resamples of {len(sess)} sessions, "
                                  f"seed {BOOTSTRAP_SEED}"}


def track_b_stability(preds: Sequence[Mapping], refs: Mapping[str, Mapping]) -> dict:
    """D-089 Track B, descriptive only (never part of P1-P6): for each UNRESOLVED prefix, does this predictor give
    the same phase there as at the same session's previous and next checkpoint (whatever their reference status)?"""
    unres = [p for p in preds if is_unresolved(refs[p["prefix_id"]])]
    with_unres = {p["item_key"] for p in unres}
    by_sess = defaultdict(list)
    for p in preds:
        if p["item_key"] in with_unres:
            by_sess[p["item_key"]].append(p)
    for seq in by_sess.values():
        seq.sort(key=lambda x: x["k"])
    tally ={"previous_checkpoint": [0, 0], "next_checkpoint": [0, 0], "previous_and_next": [0, 0]}
    for p in unres:
        seq = by_sess[p["item_key"]]
        i = next(j for j, x in enumerate(seq) if x["prefix_id"] == p["prefix_id"])
        ph = phase_of(p["predicted_labels"])
        prev = phase_of(seq[i - 1]["predicted_labels"]) if i > 0 else None
        nxt = phase_of(seq[i + 1]["predicted_labels"]) if i + 1 < len(seq) else None
        for key, ok, have in (("previous_checkpoint", prev == ph, prev is not None),
                              ("next_checkpoint", nxt == ph, nxt is not None),
                              ("previous_and_next", prev == ph == nxt, prev is not None and nxt is not None)):
            if have:
                tally[key][0] += 1
                tally[key][1] += ok
    return {"n_unresolved": len(unres),
            **{k: {"n_with_neighbour": n, "same_phase": s, "share_same_phase": _div(s, n)} for k, (n, s) in tally.items()},
            "predicted_phase_counts": {PHASE_NAMES[s]: sum(1 for p in unres if phase_of(p["predicted_labels"]) == s)
                                       for s in range(4)},
            "role": "descriptive only (D-089 Track B); never part of P1-P6"}


def phase_metrics(preds: Sequence[Mapping], refs: Mapping[str, Mapping]) -> dict:
    """D-085 phase-level figures over every RESOLVED prefix (INSUFFICIENT_EVIDENCE included: reference phase NONE).
    D-089: UNRESOLVED prefixes are excluded from every denominator below and reported separately under 'unresolved'."""
    unres = [p for p in preds if is_unresolved(refs[p["prefix_id"]])]
    rows = [{"item_key": p["item_key"], "group": p["group"], "ref": phase_of(refs[p["prefix_id"]]["labels"]),
             "pred": phase_of(p["predicted_labels"])} for p in preds if not is_unresolved(refs[p["prefix_id"]])]

    def agree(sub):
        return _div(sum(1 for r in sub if r["ref"] == r["pred"]), len(sub))

    early = lambda sub: [r for r in sub if r["group"] in EARLY_GROUPS]
    late = [r for r in rows if r["group"] not in EARLY_GROUPS]
    conf = {PHASE_NAMES[a]: {PHASE_NAMES[b]: sum(1 for r in rows if r["ref"] == a and r["pred"] == b)
                             for b in range(4)} for a in range(4)}
    return {"n_prefixes": len(rows), "agreement_all": agree(rows),
            "n_early_k_le_5": len(early(rows)), "agreement_early_k_le_5": agree(early(rows)),
            "n_k_ge_10_and_full": len(late), "agreement_k_ge_10_and_full": agree(late),
            "over_escalation_rate": _div(sum(1 for r in rows if r["pred"] > r["ref"]), len(rows)),
            "under_escalation_rate": _div(sum(1 for r in rows if r["pred"] < r["ref"]), len(rows)),
            "false_persist": sum(1 for r in rows if r["pred"] == 3 and r["ref"] < 3),
            "per_group": {g: {"n": sum(1 for r in rows if r["group"] == g), "agreement": agree([r for r in rows if r["group"] == g])}
                          for g in GROUP_ORDER if any(r["group"] == g for r in rows)},
            "confusion_reference_by_predicted": conf,
            "bootstrap": {"agreement_all": session_bootstrap(rows, agree),
                          "agreement_early_k_le_5": session_bootstrap(rows, lambda sub: agree(early(sub)))},
            "unresolved": {"n_prefixes": len(unres), "n_prefixes_total": len(preds),
                           "share_of_all_prefixes": _div(len(unres), len(preds)),
                           "n_sessions": len({p["item_key"] for p in unres}),
                           "n_early_k_le_5": sum(1 for p in unres if p["group"] in EARLY_GROUPS),
                           "per_group": {g: sum(1 for p in unres if p["group"] == g)
                                         for g in GROUP_ORDER if any(p["group"] == g for p in unres)},
                           "excluded_from": "every phase figure above, including the P1-P3 denominators (D-089)",
                           "track_b": track_b_stability(preds, refs)},
            "mapping": {"stage_of_label": dict(PHASE_STAGE), "names": list(PHASE_NAMES),
                        "rule": "highest stage present; only Harmless/Other/no label -> NONE (D-084); "
                                "UNRESOLVED has no phase and is not scored (D-089)"}}


def early_vs_end(primary: Sequence[Mapping], Y, Pd) -> dict:
    """Step A degradation view: early prefixes (k <= 5, session end excluded) vs every session's end (k = n)."""
    ei = [i for i, p in enumerate(primary) if p["group"] in EARLY_GROUPS and not p["is_session_end"]]
    ni = [i for i, p in enumerate(primary) if p["is_session_end"]]
    sub = lambda idx: ([primary[i] for i in idx], [Y[i] for i in idx], [Pd[i] for i in idx])
    er, ey, ep = sub(ei)
    nr, ny, np_ = sub(ni)
    return {"early_k_le_5_excluding_session_end": multilabel(ey, ep) | {"bootstrap": bootstrap(er, ey, ep)},
            "session_end": multilabel(ny, np_) | {"bootstrap": bootstrap(nr, ny, np_)}}


def summary_metrics(preds: Sequence[Mapping], refs: Mapping[str, Mapping]) -> dict:
    """Score-free summary for comparators and the rule fallback (no probabilities needed)."""
    primary = [p for p in preds if refs[p["prefix_id"]]["status"] in ("LABELED", "SUSPICIOUS_ONLY")]
    insuff = [p for p in preds if refs[p["prefix_id"]]["status"] == "INSUFFICIENT_EVIDENCE"]
    Y = [ref_matrix(refs[p["prefix_id"]]) for p in primary]
    Pd = [[l in p["predicted_labels"] for l in LABELS] for p in primary]
    unseen = [i for i, p in enumerate(primary) if not p["campaign_seen_in_train"]]
    any_pred = sum(1 for p in insuff if p["predicted_labels"])
    return {"model_version": preds[0]["model_version"] if preds else None,
            "primary": multilabel(Y, Pd) | {"bootstrap": bootstrap(primary, Y, Pd)},
            "early_vs_session_end": early_vs_end(primary, Y, Pd),
            "unseen_in_train": multilabel([Y[i] for i in unseen], [Pd[i] for i in unseen]),
            "insufficient_evidence": {"n_prefixes": len(insuff), "with_any_predicted_label": any_pred,
                                      "share_with_any_predicted_label": _div(any_pred, len(insuff))},
            "phase": phase_metrics(preds, refs)}


def acceptance(res: Mapping, comparator: Mapping, criteria: Mapping) -> dict:
    """D-085 P1-P6 for the candidate (`res`, from evaluate()) against the comparator (`comparator`, from
    summary_metrics()). Thresholds come only from the frozen pre-registration (`criteria`)."""
    check_criteria(criteria)
    ph = res["phase"]
    ev = res["early_vs_session_end"]
    e_ci = ev["early_k_le_5_excluding_session_end"]["bootstrap"]["micro_f1"]["ci95"]
    n_ci = ev["session_end"]["bootstrap"]["micro_f1"]["ci95"]
    c_ci = comparator["early_vs_session_end"]["early_k_le_5_excluding_session_end"]["bootstrap"]["micro_f1"]["ci95"]
    ins = res["insufficient_evidence_analysis"]["share_with_any_predicted_label"]
    lo = ph["bootstrap"]["agreement_all"]["ci95"][0]
    c = criteria
    out = {
        "P1": {"metric": "phase agreement, all resolved prefixes (UNRESOLVED excluded, D-089)",
               "value": ph["agreement_all"], "ci95_lower": lo,
               "threshold": f">= {c['P1']['min']} and CI lower >= {c['P1']['ci_lower_min']}",
               "pass": ph["agreement_all"] is not None and lo is not None and ph["agreement_all"] >= c["P1"]["min"]
                       and lo >= c["P1"]["ci_lower_min"]},
        "P2": {"metric": "phase agreement, resolved prefixes k <= 5", "value": ph["agreement_early_k_le_5"],
               "threshold": f">= {c['P2']['min']}",
               "pass": ph["agreement_early_k_le_5"] is not None and ph["agreement_early_k_le_5"] >= c["P2"]["min"]},
        "P3": {"metric": "phase over-escalation rate, resolved prefixes", "value": ph["over_escalation_rate"],
               "threshold": f"<= {c['P3']['max']}",
               "pass": ph["over_escalation_rate"] is not None and ph["over_escalation_rate"] <= c["P3"]["max"]},
        "P4": {"metric": "INSUFFICIENT_EVIDENCE prefixes given any label", "value": ins,
               "threshold": f"< {c['P4']['max_exclusive']}", "pass": ins is not None and ins < c["P4"]["max_exclusive"]},
        "P5": {"metric": "early (k <= 5) micro-F1 CI upper >= session-end CI lower", "value": [e_ci, n_ci],
               "threshold": "intervals overlap or early above", "pass": None not in (e_ci[1], n_ci[0]) and e_ci[1] >= n_ci[0]},
        "P6": {"metric": "candidate early micro-F1 CI lower > comparator early CI upper", "value": [e_ci, c_ci],
               "threshold": "non-overlapping, candidate above", "pass": None not in (e_ci[0], c_ci[1]) and e_ci[0] > c_ci[1]},
    }
    out["all_pass"] = all(v["pass"] for k, v in out.items() if k.startswith("P"))
    out["unresolved_not_scored"] = (ph.get("unresolved") or {}).get("n_prefixes")       # D-089, reported separately
    return out


def check_criteria(criteria: Mapping) -> None:
    if set(criteria) != set(CRITERIA_KEYS):
        raise SystemExit(f"pre-registered criteria must be exactly {sorted(CRITERIA_KEYS)}")
    for k, keys in CRITERIA_KEYS.items():
        if set(criteria[k]) != keys or not all(isinstance(criteria[k][x], (int, float)) for x in keys):
            raise SystemExit(f"criterion {k} must have exactly the numeric fields {sorted(keys)}")


def evaluate(preds: List[dict], refs: Dict[str, dict]) -> dict:
    for p in preds:
        p["ref"] = refs[p["prefix_id"]]
    primary = [p for p in preds if p["ref"]["status"] in ("LABELED", "SUSPICIOUS_ONLY")]
    insuff = [p for p in preds if p["ref"]["status"] == "INSUFFICIENT_EVIDENCE"]
    unres = [p for p in preds if is_unresolved(p["ref"])]           # D-089: reported, never scored
    resolved = [p for p in preds if not is_unresolved(p["ref"])]
    assert len(primary) + len(insuff) + len(unres) == len(preds)   # an inconsistent record would be counted twice

    def mats(rows):
        Y = [ref_matrix(r["ref"]) for r in rows]
        Pd = [[l in r["predicted_labels"] for l in LABELS] for r in rows]
        M = [sensitivity_mask(r["ref"]) for r in rows]
        return Y, Pd, M

    Y, Pd, M = mats(primary)
    res = {"population": {
        "validation_prefixes": len(preds), "validation_sessions": len({p["item_key"] for p in preds}),
        "primary_LABELED_or_SUSPICIOUS_ONLY": len(primary), "insufficient_evidence": len(insuff),
        "unresolved_not_scored": len(unres),
        "reference_status": dict(Counter(p["ref"]["status"] or "UNRESOLVED" for p in preds)),
        "reference_resolution": dict(Counter(p["ref"]["resolution_status"] for p in preds)),
        "cron_caution_prefixes": sum(1 for p in preds if p["ref"]["mandatory_review_caution"]),
        "masked_cells_in_sensitivity": sum(1 for m in M for v in m if not v),
        "eval_exclusions": {"|".join(k): v for k, v in
                            Counter(tuple(x["only_supported_by"]) for p in preds for x in p["ref"]["eval_exclusions"]).items()},
        "model_input_truncated_at_128_tokens": sum(1 for p in preds if p["input_truncated"]),
        "router_status": dict(Counter(p["status"] for p in preds))}}
    res["primary"] = multilabel(Y, Pd)
    res["primary"]["bootstrap"] = bootstrap(primary, Y, Pd)
    res["primary_campaign_weighted"] = multilabel(Y, Pd, w=campaign_weights(primary))
    res["sensitivity_masked_contested_mappings"] = multilabel(Y, Pd, M)
    res["sensitivity_masked_contested_mappings"]["bootstrap"] = bootstrap(primary, Y, Pd, M)
    Ya, Pa, _ = mats(resolved)
    res["secondary_insufficient_as_all_negative"] = multilabel(Ya, Pa)
    res["secondary_insufficient_as_all_negative"]["note"] = (
        "NOT the primary result: INSUFFICIENT_EVIDENCE prefixes scored as if every label were absent")
    res["insufficient_evidence_analysis"] = insufficient_analysis(insuff)
    res["confidence"] = confidence_profile(primary, Y)
    res["threshold_free_diagnostic"] = threshold_free(primary, Y)
    res["confusion"] = confusion(primary, Y, Pd)
    res["trajectory"] = trajectory(primary, Y, Pd)
    seen = [i for i, p in enumerate(primary) if p["campaign_seen_in_train"]]
    unseen = [i for i, p in enumerate(primary) if not p["campaign_seen_in_train"]]
    res["by_campaign_novelty"] = {
        "seen_in_train": multilabel([Y[i] for i in seen], [Pd[i] for i in seen]) | {
            "sessions": len({primary[i]["item_key"] for i in seen})},
        "unseen_in_train": multilabel([Y[i] for i in unseen], [Pd[i] for i in unseen]) | {
            "sessions": len({primary[i]["item_key"] for i in unseen})}}
    # robustness: cells whose label pass A and pass B disagreed on (resolved by the AI adjudication) are masked
    Mc = [[l not in contested_labels(r["ref"]) for l in LABELS] for r in primary]
    res["sensitivity_adjudication_contested_cells_masked"] = multilabel(Y, Pd, Mc)
    res["sensitivity_adjudication_contested_cells_masked"]["masked_cells"] = sum(1 for m in Mc for v in m if not v)
    res["convention_diagnostic"] = convention_diagnostic(resolved)
    # degradation measured against the SAME reference: early prefixes (k<=5) vs each session's end (k=n)
    res["early_vs_session_end"] = early_vs_end(primary, Y, Pd)
    res["phase"] = phase_metrics(preds, refs)
    per_cp = {}
    for g in GROUP_ORDER:
        idx = [i for i, p in enumerate(primary) if p["group"] == g]
        ins = [p for p in insuff if p["group"] == g]
        if not idx and not ins:
            continue
        m = multilabel([Y[i] for i in idx], [Pd[i] for i in idx]) if idx else None
        ms = multilabel([Y[i] for i in idx], [Pd[i] for i in idx], [M[i] for i in idx]) if idx else None
        per_cp[g] = {"primary": m, "sensitivity_masked": ms,
                     "confidence": confidence_profile([primary[i] for i in idx], [Y[i] for i in idx]) if idx else None,
                     "insufficient_evidence": insufficient_analysis(ins) if ins else None,
                     "model_input_truncated": sum(1 for i in idx if primary[i]["input_truncated"])}
    end = [i for i, p in enumerate(primary) if p["is_session_end"]]
    per_cp["session end (k=n, every session)"] = {
        "primary": multilabel([Y[i] for i in end], [Pd[i] for i in end]),
        "confidence": confidence_profile([primary[i] for i in end], [Y[i] for i in end]),
        "insufficient_evidence": insufficient_analysis([p for p in insuff if p["is_session_end"]]),
        "model_input_truncated": sum(1 for i in end if primary[i]["input_truncated"])}
    res["per_checkpoint"] = per_cp
    for p in preds:
        del p["ref"]
    return res


# ---- reports ---------------------------------------------------------------------------------------------------
def f(x, d=3):
    return "—" if x is None else (f"{x:.{d}f}" if isinstance(x, float) else str(x))


def recommend(res: dict, leak: dict, model_label: Optional[str] = None) -> Tuple[str, List[str]]:
    """Step A rule. With model_label None (the original RESCUED run) the original wording is kept; for any other
    checkpoint the outcome is worded as the rule's result for that checkpoint, never as a readiness claim."""
    s = leak["summary"]
    reasons = []
    n = s.get("evaluated_sessions", s.get("validation_sessions"))
    other = s.get("in_other_heldout_partition", s.get("in_test_partition", 0))
    enc = s.get("saved_encoding_matches", s.get("saved_val_encoding_matches"))
    in_prefix_training = (s.get("prefix_training") or {}).get("evaluated_sessions_in_prefix_training_examples", 0)
    leaked = s["in_train_partition"] or s["session_id_in_train"] or other or in_prefix_training
    if leaked or not all(leak["split_reconstruction_matches_saved_labels"].values()) or enc != n:
        return "EVALUATION INVALID — DATA LEAKAGE OR PROVENANCE UNRESOLVED", ["evaluated sessions overlap training"]
    pc = res["per_checkpoint"]
    prim = res["primary"]
    ev = res["early_vs_session_end"]
    e, n_ = ev["early_k_le_5_excluding_session_end"], ev["session_end"]
    eci, nci = e["bootstrap"]["micro_f1"]["ci95"], n_["bootstrap"]["micro_f1"]["ci95"]
    ins = res["insufficient_evidence_analysis"]
    cd = res["convention_diagnostic"]
    degraded = eci[1] < nci[0]                                     # non-overlapping session-bootstrap intervals
    unsupported = (ins["share_with_any_predicted_label"] or 0) >= 0.5
    reasons.append(f"primary (n={prim['n_prefixes']}): micro-F1 {f(prim['micro']['f1'])} (95% CI "
                   f"{f(prim['bootstrap']['micro_f1']['ci95'][0])}–{f(prim['bootstrap']['micro_f1']['ci95'][1])}), exact match "
                   f"{f(prim['exact_match_ratio'])}")
    reasons.append(f"early prefixes k<=5 (n={e['n_prefixes']}): micro-F1 {f(e['micro']['f1'])} ({f(eci[0])}–{f(eci[1])}), exact "
                   f"{f(e['exact_match_ratio'])}; the same sessions at their end (n={n_['n_prefixes']}): micro-F1 {f(n_['micro']['f1'])} "
                   f"({f(nci[0])}–{f(nci[1])}), exact {f(n_['exact_match_ratio'])} — "
                   + ("intervals do not overlap: material degradation on incremental prefixes" if degraded else "intervals overlap"))
    reasons.append(f"unsupported predictions: {ins['with_any_predicted_label']}/{ins['n_prefixes']} INSUFFICIENT_EVIDENCE prefixes "
                   f"received a label, median max-probability {f(ins['max_probability']['median'] if ins['max_probability'] else None)}")
    reasons.append(f"convention ceiling: at session end the dataset's own labels match the reference at micro-F1 "
                   f"{f(cd['reference_vs_dataset_label']['micro']['f1'])} / exact {f(cd['reference_vs_dataset_label']['exact_match_ratio'])}; "
                   f"the model matches its training labels at {f(cd['model_vs_dataset_label']['micro']['f1'])}. An absolute bar such "
                   "as 0.90 exact match is therefore not used: the decision rests on degradation against the same reference and on "
                   "unsupported predictions. No acceptance criterion was pre-registered for this reference; these are stated so "
                   "the judgement can be checked")
    if model_label is not None:
        return (f"STEP A RULE FAILED — {model_label}" if degraded or unsupported
                else f"STEP A RULE PASSED — {model_label}"), reasons
    if degraded or unsupported:
        return "RETRAINING REQUIRED BEFORE PHASE 11", reasons
    return "READY FOR PHASE 11 — EXISTING MODEL", reasons


def per_class_table(m: dict, title: str) -> List[str]:
    L = [f"**{title}** (n={m['n_prefixes']} prefixes)", "",
         "| label | support | predicted | TP | FP | FN | precision | recall | F1 |", "|---|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for l in LABELS:
        c = m["per_class"][l]
        note = " *(insufficient support: counts only)*" if l == "Impact" else ""
        if l == "Impact":
            L.append(f"| {l}{note} | {f(c['support'],0)} | {f(c['predicted'],0)} | {f(c['tp'],0)} | {f(c['fp'],0)} | {f(c['fn'],0)} | n/a | n/a | n/a |")
        else:
            L.append(f"| {l} | {f(c['support'],0)} | {f(c['predicted'],0)} | {f(c['tp'],0)} | {f(c['fp'],0)} | {f(c['fn'],0)} | "
                     f"{f(c['precision'])} | {f(c['recall'])} | {f(c['f1'])} |")
    return L + [""]


def summary_row(name, m, boot=None):
    ci = f" ({f(boot['micro_f1']['ci95'][0])}–{f(boot['micro_f1']['ci95'][1])})" if boot else ""
    return (f"| {name} | {m['n_prefixes']} | {f(m['micro']['precision'])} | {f(m['micro']['recall'])} | {f(m['micro']['f1'])}{ci} | "
            f"{f(m['macro_supported_labels']['f1'])} | {f(m['macro_supported_excluding_impact']['f1'])} | "
            f"{f(m['exact_match_ratio'])} | {f(m['hamming_loss'])} |")


def render_report(res, leak, manifest, rec, reasons) -> str:
    pc = res["per_checkpoint"]
    pop = res["population"]
    L = ["# Step A — existing DistilBERT vs the AI-adjudicated prefix ground truth (validation only)", "",
         f"Evaluation date {manifest.get('date', '2026-11-10')}. Model `{manifest['model']['version']}` (unchanged). Reference: "
         f"`final_gt/prefix_ground_truth.jsonl` (guideline v1.1, D-080), **AI-adjudicated, not human-verified**. "
         "Every figure below is agreement with an AI-adjudicated reference, never human accuracy. TEST records were "
         "filtered out at load time and never classified or scored.", "",
         f"## Recommendation: **{rec}**", ""]
    L += [f"- {r}" for r in reasons] + [""]
    L += ["## 1. Model and classification contract (verified, not assumed)", "",
          "- Architecture: `DistilBertModel` (distilbert-base-uncased, 6 layers, dim 768) + `Linear(768, 7)` on the [CLS] output "
          "(`ai_core/classifier/loader.py`, notebook cell 35; strict state-dict load of all 102 tensors).",
          "- **Multi-label**: trained with `BCEWithLogitsLoss(pos_weight)`, independent sigmoid per label, global threshold "
          "**0.5** (`probability >= 0.5`; `contract.THRESHOLD`). No per-label thresholds exist; none were introduced.",
          "- **7 classes**, model output order (alphabetical, = `mlb.pkl`): " + ", ".join(LABELS) +
          ". Scores are keyed by name. `Other` and `Harmless` are project classes, not ATT&CK tactics.",
          "- Input: Phase 7 `build_full_session` (`section0-v1`, the training preprocessing), WordPiece, first **128** tokens kept.",
          "- Inference path: Phase 9 `ClassifierRouter.classify()` in `distilbert` mode for every prefix (no fallback output was scored).",
          ""]
    L += ["## 2. Reference dataset integrity", "",
          f"- All 5 reference files hash-match `FINAL_GT_MANIFEST.json` and were unchanged before/after the run (see `evaluation_manifest.json`).",
          f"- 645 records = 311 validation + 334 TEST; no duplicates, none missing against the 120 work items; splits agree "
          f"across the records, `key_map.json` and `sessions.csv`. Labels used: exactly the 7 model classes.",
          f"- Validation: {pop['validation_prefixes']} prefixes from {pop['validation_sessions']} sessions. Status: "
          + ", ".join(f"{k} {v}" for k, v in sorted(pop["reference_status"].items())) +
          f". Resolution: " + ", ".join(f"{k} {v}" for k, v in sorted(pop["reference_resolution"].items())) + ".",
          f"- Contested-mapping cells (`eval_exclusions`): " + ", ".join(f"{k} {v}" for k, v in pop["eval_exclusions"].items()) +
          f"; cron-caution prefixes {pop['cron_caution_prefixes']}.", ""]
    s = leak["summary"]
    L += ["## 3. Data leakage (summary; full audit in `data_leakage_audit.md`)", "",
          f"- {s['validation_sessions']} validation sessions: in training partition **{s['in_train_partition']}**, session id in training "
          f"**{s['session_id_in_train']}**, in TEST {s['in_test_partition']}; saved notebook validation encodings reproduced for "
          f"{s['saved_val_encoding_matches']}/{s['validation_sessions']}.",
          f"- The model never trained on these sessions, and they did not select its checkpoint (fixed 4 epochs; last-epoch weights).",
          f"- Distribution overlap (not session leakage): full text identical to a training session {s['full_text_in_train_exact']}; "
          f"identical 128-token model input {s['full_input_ids_in_train']}; campaign (command sequence) seen in training "
          f"{s['campaign_seen_in_train']}; canonical content seen {s['canonical_content_in_train']}. "
          f"{s['prefix_input_ids_in_train']}/{s['validation_prefixes']} prefix inputs equal some training input exactly.", ""]
    L += ["## 4. Method", "",
          "- Prefix input k = the first k counted commands of the session's raw dataset string (whitespace-only entries kept but not "
          "counted, as in Phase 7), built with `build_full_session`. For every prefix the run asserts: the segments are exactly "
          "`commands[: position of command k]`, they contain exactly k counted commands, the (k+1)-th command is absent, the "
          "counted commands equal the private command table's first k, and the text equals the prepared prefix table's text and "
          "SHA-256 fingerprint. No difference from production preprocessing was needed.",
          "- **Primary population**: validation prefixes with status LABELED or SUSPICIOUS_ONLY "
          f"({pop['primary_LABELED_or_SUSPICIOUS_ONLY']}). Label sets are scored regardless of evidence strength (SAMPLING_REPORT rule 5).",
          f"- **INSUFFICIENT_EVIDENCE** ({pop['insufficient_evidence']}) is not scored as all-negative in the primary result; it gets an "
          "unsupported-prediction analysis. An all-negative view is reported separately as secondary.",
          "- **Sensitivity**: label cells whose only support is EXE-07, HAR-01, PER-01 or PER-03 are masked (scored neither way).",
          "- Impact: counts only; macro-F1 reported over supported labels with and without Impact. Campaign-weighted figures: each "
          "campaign weighs the same. 95% intervals: session-cluster bootstrap.",
          "- Threshold-free AP/ROC-AUC per label is a diagnostic only; no alternative threshold is evaluated or recommended.", ""]
    L += ["## 5. Overall results", "",
          "| view | prefixes | micro-P | micro-R | micro-F1 (95% CI) | macro-F1 | macro-F1 excl. Impact | exact match | Hamming loss |",
          "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
          summary_row("**Primary** (LABELED + SUSPICIOUS_ONLY)", res["primary"], res["primary"]["bootstrap"]),
          summary_row("Primary, campaign-weighted", res["primary_campaign_weighted"]),
          summary_row("Sensitivity: contested mappings masked", res["sensitivity_masked_contested_mappings"],
                      res["sensitivity_masked_contested_mappings"]["bootstrap"]),
          summary_row(f"Robustness: A/B-contested cells masked ({res['sensitivity_adjudication_contested_cells_masked']['masked_cells']} cells)",
                      res["sensitivity_adjudication_contested_cells_masked"]),
          summary_row("Early prefixes k≤5 (excl. session end)", res["early_vs_session_end"]["early_k_le_5_excluding_session_end"],
                      res["early_vs_session_end"]["early_k_le_5_excluding_session_end"]["bootstrap"]),
          summary_row("Same sessions at their end (k=n)", res["early_vs_session_end"]["session_end"],
                      res["early_vs_session_end"]["session_end"]["bootstrap"]),
          summary_row("Primary, campaigns seen in training", res["by_campaign_novelty"]["seen_in_train"]),
          summary_row("Primary, campaigns unseen in training", res["by_campaign_novelty"]["unseen_in_train"]),
          summary_row("Secondary: INSUFFICIENT as all-negative", res["secondary_insufficient_as_all_negative"]),
          "", f"Unseen-campaign rows come from {res['by_campaign_novelty']['unseen_in_train']['sessions']} sessions; treat as indicative.", ""]
    L += per_class_table(res["primary"], "Per class, primary")
    L += per_class_table(res["sensitivity_masked_contested_mappings"], "Per class, sensitivity (contested mappings masked)")
    L += ["## 6. Per checkpoint (primary)", "",
          "| checkpoint | prefixes | micro-P | micro-R | micro-F1 | macro-F1 excl. Impact | exact match | Hamming | inputs truncated | mean p (ref +) | mean p (ref −) | INSUFFICIENT with a prediction |",
          "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for g, v in pc.items():
        m = v["primary"]
        if not m:
            continue
        c = v["confidence"]
        ie = v["insufficient_evidence"]
        L.append(f"| {g} | {m['n_prefixes']} | {f(m['micro']['precision'])} | {f(m['micro']['recall'])} | {f(m['micro']['f1'])} | "
                 f"{f(m['macro_supported_excluding_impact']['f1'])} | {f(m['exact_match_ratio'])} | {f(m['hamming_loss'])} | "
                 f"{v['model_input_truncated']} | {f(c['reference_positive_cells']['mean'] if c['reference_positive_cells'] else None)} | "
                 f"{f(c['reference_negative_cells']['mean'] if c['reference_negative_cells'] else None)} | "
                 f"{(str(ie['with_any_predicted_label']) + '/' + str(ie['n_prefixes'])) if ie else '0/0'} |")
    L += ["", "Per-class recall by checkpoint (support in brackets):", "",
          "| checkpoint | " + " | ".join(LABELS) + " |", "|---|" + "---:|" * 7]
    for g, v in pc.items():
        m = v["primary"]
        if not m:
            continue
        cells = []
        for l in LABELS:
            c = m["per_class"][l]
            cells.append(f"{f(c['recall'],2) if l != 'Impact' else 'n/a'} [{f(c['support'],0)}]")
        L.append(f"| {g} | " + " | ".join(cells) + " |")
    L += ["", "Per-class false positives by checkpoint:", "", "| checkpoint | " + " | ".join(LABELS) + " |", "|---|" + "---:|" * 7]
    for g, v in pc.items():
        m = v["primary"]
        if m:
            L.append(f"| {g} | " + " | ".join(f(m["per_class"][l]["fp"], 0) for l in LABELS) + " |")
    L += [""]
    cf = res["confusion"]
    L += ["## 7. Findings", "",
          "### Which labels are hard early", ""]
    hard = []
    for g in ("k=1", "k=2", "k=3", "k=5"):
        if g in pc and pc[g]["primary"]:
            for l in LABELS:
                c = pc[g]["primary"]["per_class"][l]
                if l != "Impact" and c["support"] >= 3 and c["recall"] is not None and c["recall"] < 0.7:
                    hard.append(f"{l} at {g}: recall {f(c['recall'],2)} on {f(c['support'],0)}")
    L += [f"- {h}" for h in hard] or ["- none below 0.70 recall with support ≥ 3"]
    L += ["", "### Spurious labels (false positives) and where they come from", ""]
    for l, v in sorted(cf["false_positives_that_are_in_the_full_session_dataset_label"].items(), key=lambda kv: -kv[1]["fp"]):
        L.append(f"- {l}: {v['fp']} false positives; {v['in_session_label']} of them ({f(v['share'],2)}) are labels the session "
                 "carries in the original full-session dataset label, i.e. the model anticipates the session's eventual label "
                 "before the prefix shows evidence for it (diagnostic use of the dataset label only; it is never ground truth).")
    L += ["", "### Missed labels and what was predicted instead", ""]
    for m, c in sorted(cf["missed_label_vs_spurious_label"].items()):
        L.append(f"- missed {m}: " + ", ".join(f"{k} ×{v}" for k, v in sorted(c.items(), key=lambda kv: -kv[1])))
    cd = res["convention_diagnostic"]
    L += ["", "### Convention diagnostic at session end (dataset label used diagnostically only)", "",
          f"At k = n the dataset's original full-session label covers the same commands as the reference, so the three can be "
          f"compared on the {cd['n_sessions']} validation sessions:", "",
          "| comparison (scored set vs truth set) | micro-F1 | exact match | " + " | ".join(f"F1 {l}" for l in LABELS) + " |",
          "|---|---:|---:|" + "---:|" * 7]
    for name, key in (("model vs dataset label (what it was trained to emit)", "model_vs_dataset_label"),
                      ("reference vs dataset label (convention gap)", "reference_vs_dataset_label"),
                      ("model vs reference", "model_vs_reference")):
        m = cd[key]
        L.append(f"| {name} | {f(m['micro']['f1'])} | {f(m['exact_match_ratio'])} | " +
                 " | ".join(f(m["per_class_f1"][l], 2) for l in LABELS) + " |")
    L += ["", "Where the reference and the dataset label differ at session end (sessions): " +
          "; ".join(f"{l}: reference-only {v['reference_only']}, dataset-only {v['dataset_label_only']}"
                    for l, v in cd["reference_vs_dataset_label_differences"].items() if v["reference_only"] or v["dataset_label_only"]), ""]
    ins = res["insufficient_evidence_analysis"]
    L += ["", "### Behaviour when evidence is insufficient", "",
          f"- {ins['with_any_predicted_label']} of {ins['n_prefixes']} INSUFFICIENT_EVIDENCE prefixes received at least one label "
          f"({f(ins['share_with_any_predicted_label'],2)}); labels: " + ", ".join(f"{k} ×{v}" for k, v in sorted(ins["predicted_label_counts"].items(), key=lambda kv: -kv[1])) +
          f". Router status: " + ", ".join(f"{k} {v}" for k, v in ins["router_status"].items()) +
          f". Median max-probability {f(ins['max_probability']['median'] if ins['max_probability'] else None)}.",
          "", "### Confidence", "",
          f"- Primary: mean probability on reference-positive cells {f(res['confidence']['reference_positive_cells']['mean'])}, "
          f"on reference-negative cells {f(res['confidence']['reference_negative_cells']['mean'])}; share of all cell probabilities in "
          f"(0.3, 0.7): positives {f(res['confidence']['reference_positive_cells']['share_in_0.3_0.7'],2)}, negatives "
          f"{f(res['confidence']['reference_negative_cells']['share_in_0.3_0.7'],2)}. Per-checkpoint means are in section 6.",
          "", "### Threshold-free diagnostic (not a tuning result)", "",
          "| label | support | average precision | ROC-AUC |", "|---|---:|---:|---:|"]
    for l, v in res["threshold_free_diagnostic"].items():
        L.append(f"| {l} | {v['support']} | {f(v['average_precision'])} | {f(v['roc_auc'])} |")
    tr = res["trajectory"]
    L += ["", f"- Session trajectories (primary prefixes): of {tr['sessions_with_2plus_scored_prefixes']} sessions with ≥2 scored prefixes, "
          f"{tr['first_wrong_last_exact']} go from a wrong first prefix to an exact last one, {tr['first_exact_last_wrong']} the reverse, "
          f"{tr['same_outcome_first_and_last']} keep the same outcome.", ""]
    L += ["## 8. Limitations", "",
          "- **AI-adjudicated reference** (D-080): not human-verified; these are agreement figures with an AI-adjudicated reference.",
          f"- **Small sample**: {pop['validation_sessions']} sessions, campaign-capped; prefixes of one session are correlated (bootstrap is by session).",
          "- **Campaign overlap**: most validation sessions follow command sequences seen in training. That is distribution overlap, not "
          "session leakage, but it means the figures mostly describe known bot campaigns; the unseen-campaign slice is small.",
          "- **Impact**: insufficient support; counts only. **Other/Harmless**: small supports, indicative only.",
          "- **Convention mismatch**: the model learned full-session dataset labels; the reference applies guideline conventions to "
          "commands 1..k (e.g. Harmless only for scp -t, prompt echo or pasted content). At session end the dataset labels and the "
          "reference agree at exact match 0.27 only, so absolute figures understate what the model does relative to its training "
          "target; the convention diagnostic in section 7 quantifies this.",
          "- **`Other` depends on one adjudication decision**: 30 of the 33 `Other` false positives fall on cells pass A and pass B "
          "disagreed on (the OTH-01 decision for a decodable Perl payload, which the dataset labels `Other`). With A/B-contested cells "
          "masked, `Other` false positives drop to 3; overall figures barely change (robustness row in section 5).",
          "- **128-token head truncation**: at 10–15 commands many inputs already equal the full-session input, so later checkpoints "
          "cannot change the prediction.",
          "- Training-run provenance: only the final notebook state is available; whether earlier exploratory runs used validation loss "
          "to choose the hyperparameters (4 epochs, lr) cannot be established from the artifacts.", ""]
    L += ["## 9. Implications for the next phase", "",
          "- The deficiency is specific to incremental prefixes: against the same reference, the model is markedly worse on k≤5 "
          "than at each session's end, it labels every insufficient-evidence prefix with high confidence, and most of its spurious "
          "early labels are the session's eventual dataset label. It predicts the campaign's final label rather than the evidence "
          "present so far — the expected behaviour of a model trained only on whole sessions (Phase 10, D-073).",
          "- **Retraining on the existing full-session labels would not fix this.** At session end the model already reproduces "
          "those labels (micro-F1 0.87), and those labels themselves differ from the evidence-based reference (exact match 0.27). "
          "A retraining plan needs prefix-level training targets (and, for this reference, its labelling convention), not more "
          "epochs on the same targets. The convention gap (Harmless, Other, Impact, Defense Evasion) must be decided by the owner "
          "before training targets are fixed: either train to the guideline convention or accept the dataset convention and say so.",
          "- Validation was used here; TEST stays untouched and is reserved for the final report after any change. A retrained model "
          "should be compared on this same validation reference first.",
          "- Until then, Phase 11's Observation Builder must not treat an early model label as evidence that the behaviour occurred.", ""]
    return "\n".join(L)


def _rel(p) -> str:
    try:
        return str(Path(p).resolve().relative_to(ROOT)).replace("\\", "/")
    except ValueError:
        return str(p)


def render_leakage(leak: dict, rec_hint: str) -> str:
    s = leak["summary"]
    tp = leak["training_procedure"]
    get = lambda d, new, old: d.get(new, d.get(old))     # current key names, or those of an older audit file
    split = s.get("evaluated_split", "validation")
    held = SPLIT_PART.get(split, "val")
    n = get(s, "evaluated_sessions", "validation_sessions")
    npref = get(s, "evaluated_prefixes", "validation_prefixes")
    enc = get(s, "saved_encoding_matches", "saved_val_encoding_matches")
    in_eval = get(s, "in_eval_partition", "in_val_partition")
    in_other = get(s, "in_other_heldout_partition", "in_test_partition")
    other_name = "TEST" if split == "validation" else "validation"
    pt = s.get("prefix_training") or {}
    leaked = s["in_train_partition"] or s["session_id_in_train"] or pt.get("evaluated_sessions_in_prefix_training_examples")
    L = [f"# Data-leakage audit — Phase 10 {split} sessions vs the training data", "",
         f"Scope: the {n} {split} sessions ({npref} prefixes) of the AI-adjudicated prefix reference in `{_rel(SET_DIR)}`."
         + (" TEST sessions were not audited here and not used." if split == "validation" else ""), "",
         "## Provenance established", "",
         f"- The training notebook's split (cell 12: `train_test_split(test_size=0.2, random_state=42)`, then `test_size=0.25`) was "
         f"reconstructed and **equals the saved label files**: {leak['split_reconstruction_matches_saved_labels']}. Partition sizes "
         f"{leak['partition_sizes']}. Partitions are disjoint by row and by session id.",
         f"- The saved notebook {split} encodings (`{held}_encodings.pt`) reproduce the tokenized full text of "
         f"**{enc}/{n}** reference sessions at their partition positions, so these sessions are the ones the notebook held out "
         f"as {split}.",
         "", "## Training procedure", ""] + [f"- {k.replace('_', ' ')}: {v}" for k, v in tp.items()] + [
         "", "## Checks", "",
         "| check | sessions | result |", "|---|---:|---|",
         f"| in the training partition | {s['in_train_partition']}/{n} | {'LEAK' if s['in_train_partition'] else 'none'} |",
         f"| session id present in training | {s['session_id_in_train']}/{n} | {'LEAK' if s['session_id_in_train'] else 'none'} |",
         f"| in the {other_name} partition | {in_other}/{n} | {'ERROR' if in_other else 'none'} |",
         f"| in the {split} partition | {in_eval}/{n} | {'ok' if in_eval == n else 'MISMATCH'} |",
         f"| full training text identical to a training session | {s['full_text_in_train_exact']}/{n} | distribution overlap |",
         f"| identical 128-token model input in `train_encodings.pt` | {s['full_input_ids_in_train']}/{n} | distribution overlap |",
         f"| campaign (command-name sequence) seen in training | {s['campaign_seen_in_train']}/{n} | distribution overlap |",
         f"| canonical content (digits and long mixed tokens masked) seen in training | {s['canonical_content_in_train']}/{n} | distribution overlap |",
         f"| prefix inputs equal to some training input exactly | {s['prefix_input_ids_in_train']}/{npref} prefixes | by checkpoint: {s['prefix_input_ids_in_train_by_group']} |"]
    if pt.get("checked"):
        L += [f"| session is an example session of the prefix training set | {pt['evaluated_sessions_in_prefix_training_examples']}/{n} | "
              f"{'LEAK' if pt['evaluated_sessions_in_prefix_training_examples'] else 'none'} |",
              f"| prefix text identical to a prefix-training text | {pt['evaluated_prefix_texts_in_prefix_training_exact']}/{npref} prefixes | distribution overlap |"]
    L += ["", "## Per session", "",
          f"| item | session id | train partition | id in train | {held} partition | saved {held} encoding | text in train | 128-token input in train | campaign seen | canonical seen |",
          "|---|---|---|---|---|---|---|---|---|---|"]
    for r in leak["sessions"]:
        yn = lambda b: "yes" if b else "no"
        L.append(f"| {r['item_key']} | {r['session_id']} | {yn(r['in_train_partition'])} | {yn(r['session_id_in_train'])} | "
                 f"{yn(get(r, 'in_eval_partition', 'in_val_partition'))} | {yn(get(r, 'saved_encoding_matches', 'saved_val_encoding_matches'))} | "
                 f"{yn(r['full_text_in_train_exact'])} | "
                 f"{yn(r['full_input_ids_in_train'])} ({r['full_input_ids_train_matches']}) | {yn(r['campaign_seen_in_train'])} | {yn(r['canonical_content_in_train'])} |")
    L += ["", "## Conclusion", "",
          f"- **Session-level leakage: {'FOUND' if leaked else 'none'}.** No {split} session, and no {split} session id, is in the "
          f"training partition{' or among the prefix training set example sessions' if pt.get('checked') else ''}; the {split} "
          "partition did not drive gradient updates or checkpoint selection.",
          f"- **Distribution overlap: substantial.** Bot campaigns repeat the same command sequences, so many {split} sessions (and "
          "many short prefixes) have an identical or near-identical counterpart in training. This is the nature of the data, not a "
          f"split error, but it means {split} figures largely measure known campaigns; they are reported with an unseen-campaign slice.",
          "- **Unresolved provenance**: whether exploratory training runs used validation loss to choose the fixed hyperparameters cannot "
          "be established from the saved artifacts. This affects hyperparameter selection only, not the weights' exposure to the data.",
          f"- Evaluation status: {rec_hint}", ""]
    return "\n".join(L)


def render_generic_report(res, leak, manifest, rec, reasons) -> str:
    """Data-driven report for any run other than the original Step A (no narrative written for RESCUED)."""
    pop = res["population"]
    s = leak["summary"]
    pt = s.get("prefix_training") or {}
    split = EVAL_SPLIT
    n_sess = s.get("evaluated_sessions", s.get("validation_sessions"))
    L = [f"# Step A evaluation — `{manifest['model']['version']}` vs the AI-adjudicated prefix reference ({split})", "",
         f"Evaluation date {manifest['date']}. Reference: `{_rel(FINAL / 'prefix_ground_truth.jsonl')}`, **AI-adjudicated, not "
         "human-verified**; every figure is agreement with that reference, never human accuracy. "
         + ("TEST records were filtered out at load time and never classified or scored." if split == "validation" else
            "This is the gated one-shot TEST evaluation (D-085); validation records were filtered out at load time."), "",
         f"## Step A rule: **{rec}**", ""] + [f"- {r}" for r in reasons] + [""]
    L += ["## 1. Model", "",
          f"- Checkpoint `{CHECKPOINT}` (SHA-256 `{MODEL_SHA256}`), loaded by the production loader: DistilBERT + `Linear(768, 7)` "
          "on [CLS], strict state-dict load, sigmoid multi-label, global threshold 0.5, first 128 tokens, Phase 9 router in "
          "`distilbert` mode for every prefix. Labels in model output order: " + ", ".join(LABELS) + ".",
          f"- Comparators scored on the same inputs: "
          + (f"`{COMPARATOR[0]}` (SHA-256 `{COMPARATOR[1]}`) and " if COMPARATOR else "")
          + "the Phase 9 rule fallback (see the comparison section).", ""]
    L += ["## 2. Reference", "",
          f"- {pop['validation_prefixes']} prefixes from {pop['validation_sessions']} sessions. Status: "
          + ", ".join(f"{k} {v}" for k, v in sorted(pop["reference_status"].items())) + ". Resolution: "
          + ", ".join(f"{k} {v}" for k, v in sorted(pop["reference_resolution"].items())) + ".",
          f"- Contested-mapping cells: " + (", ".join(f"{k} {v}" for k, v in pop["eval_exclusions"].items()) or "none")
          + f"; cron-caution prefixes {pop['cron_caution_prefixes']}; model inputs truncated at 128 tokens "
          f"{pop['model_input_truncated_at_128_tokens']}.", ""]
    L += ["## 3. Data leakage (full audit in `data_leakage_audit.md`)", "",
          f"- {n_sess} sessions: in the training partition **{s['in_train_partition']}**, session id in training "
          f"**{s['session_id_in_train']}**, in the other held-out partition {s.get('in_other_heldout_partition')}; saved notebook "
          f"encodings reproduced for {s.get('saved_encoding_matches')}/{n_sess}."
          + (f" Example sessions of the prefix training set: **{pt['evaluated_sessions_in_prefix_training_examples']}**; prefix "
             f"texts identical to a prefix-training text: {pt['evaluated_prefix_texts_in_prefix_training_exact']}/{s.get('evaluated_prefixes')}."
             if pt.get("checked") else ""), ""]
    L += ["## 4. Overall results", "",
          "| view | prefixes | micro-P | micro-R | micro-F1 (95% CI) | macro-F1 | macro-F1 excl. Impact | exact match | Hamming loss |",
          "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
          summary_row("**Primary** (LABELED + SUSPICIOUS_ONLY)", res["primary"], res["primary"]["bootstrap"]),
          summary_row("Primary, campaign-weighted", res["primary_campaign_weighted"]),
          summary_row("Sensitivity: contested mappings masked", res["sensitivity_masked_contested_mappings"],
                      res["sensitivity_masked_contested_mappings"]["bootstrap"]),
          summary_row("Early prefixes k≤5 (excl. session end)", res["early_vs_session_end"]["early_k_le_5_excluding_session_end"],
                      res["early_vs_session_end"]["early_k_le_5_excluding_session_end"]["bootstrap"]),
          summary_row("Same sessions at their end (k=n)", res["early_vs_session_end"]["session_end"],
                      res["early_vs_session_end"]["session_end"]["bootstrap"]),
          summary_row("Primary, campaigns unseen in training", res["by_campaign_novelty"]["unseen_in_train"]),
          summary_row("Secondary: INSUFFICIENT as all-negative", res["secondary_insufficient_as_all_negative"]), ""]
    L += per_class_table(res["primary"], "Per class, primary")
    L += ["## 5. Per checkpoint (primary)", "",
          "| checkpoint | prefixes | micro-F1 | exact match | inputs truncated | INSUFFICIENT with a prediction |",
          "|---|---:|---:|---:|---:|---:|"]
    for g, v in res["per_checkpoint"].items():
        m, ie = v["primary"], v["insufficient_evidence"]
        if m:
            L.append(f"| {g} | {m['n_prefixes']} | {f(m['micro']['f1'])} | {f(m['exact_match_ratio'])} | {v['model_input_truncated']} | "
                     f"{(str(ie['with_any_predicted_label']) + '/' + str(ie['n_prefixes'])) if ie else '0/0'} |")
    ins = res["insufficient_evidence_analysis"]
    L += ["", "## 6. Insufficient evidence", "",
          f"- {ins['with_any_predicted_label']} of {ins['n_prefixes']} INSUFFICIENT_EVIDENCE prefixes received at least one label "
          f"({f(ins['share_with_any_predicted_label'], 2)}); median max-probability "
          f"{f(ins['max_probability']['median'] if ins['max_probability'] else None)}.", ""]
    L += ["## 7. Limitations", "",
          "- AI-adjudicated reference (D-080): agreement figures, not human accuracy.",
          f"- {pop['validation_sessions']} sessions; prefixes of one session are correlated (bootstrap is by session).",
          "- Impact: counts only. Other and Harmless: small supports, indicative only.",
          "- The session-phase mapping is the provisional D-084 rule (highest stage present).",
          "- 128-token head truncation: later commands of long prefixes are invisible to the model.", ""]
    return "\n".join(L)


def render_comparison(res: Mapping, comps: Mapping[str, Mapping]) -> str:
    """Session-phase (D-085) and key 7-label figures for the evaluated checkpoint and every comparator."""
    rows = [("evaluated checkpoint", res, res["insufficient_evidence_analysis"])]
    names = {"comparator": "comparator checkpoint", "rules": "rule fallback"}
    rows += [(names[k], v, v["insufficient_evidence"]) for k, v in comps.items()]
    L = ["## Session phase (D-085) and comparison", "",
         "Phase mapping (D-084, provisional): highest stage present — PERSIST (Persistence, Defense Evasion) > EXPLOIT "
         "(Execution, Impact) > RECON (Discovery); only Harmless/Other/no label → NONE. Phase figures cover every resolved "
         "prefix, INSUFFICIENT_EVIDENCE included (reference phase NONE); UNRESOLVED prefixes have no reference phase, are "
         "excluded from every phase denominator and are reported separately (D-089).", "",
         "| predictor | version | phase agreement (95% CI) | k≤5 (95% CI) | k≥10 & full | over-escalated | under-escalated | "
         "false PERSIST | primary micro-F1 (95% CI) | exact match | early micro-F1 (95% CI) | INSUFFICIENT labelled | "
         "UNRESOLVED (not scored) |",
         "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    ci = lambda b: f"({f(b['ci95'][0])}–{f(b['ci95'][1])})"
    for name, m, ins in rows:
        ph = m["phase"]
        e = m["early_vs_session_end"]["early_k_le_5_excluding_session_end"]
        ver = m.get("model_version") or "`" + expected_version(CHECKPOINT, MODEL_SHA256) + "`"
        L.append(f"| {name} | {ver} | {f(ph['agreement_all'])} {ci(ph['bootstrap']['agreement_all'])} | "
                 f"{f(ph['agreement_early_k_le_5'])} {ci(ph['bootstrap']['agreement_early_k_le_5'])} | "
                 f"{f(ph['agreement_k_ge_10_and_full'])} | {f(ph['over_escalation_rate'])} | {f(ph['under_escalation_rate'])} | "
                 f"{ph['false_persist']} | {f(m['primary']['micro']['f1'])} {ci(m['primary']['bootstrap']['micro_f1'])} | "
                 f"{f(m['primary']['exact_match_ratio'])} | {f(e['micro']['f1'])} {ci(e['bootstrap']['micro_f1'])} | "
                 f"{ins['with_any_predicted_label']}/{ins['n_prefixes']} | "
                 f"{ph['unresolved']['n_prefixes']}/{ph['unresolved']['n_prefixes_total']} |")
    if any(m["phase"]["unresolved"]["n_prefixes"] for _, m, _ in rows):
        L += ["", "### UNRESOLVED prefixes — Track B prediction stability (D-089; descriptive only, never P1–P6)", "",
              "Same predicted phase as the same session's previous / next checkpoint, and the predicted-phase counts.", "",
              "| predictor | UNRESOLVED | same as previous | same as next | same as both | predicted NONE/RECON/EXPLOIT/PERSIST |",
              "|---|---:|---:|---:|---:|---|"]
        for name, m, _ in rows:
            tb = m["phase"]["unresolved"]["track_b"]
            cell = lambda k: f"{tb[k]['same_phase']}/{tb[k]['n_with_neighbour']}"
            L.append(f"| {name} | {tb['n_unresolved']} | {cell('previous_checkpoint')} | {cell('next_checkpoint')} | "
                     f"{cell('previous_and_next')} | " + "/".join(str(v) for v in tb["predicted_phase_counts"].values()) + " |")
    return "\n".join(L + [""])


def render_acceptance(acc: Mapping, prereg_sha: str) -> str:
    L = ["## Acceptance (D-085, pre-registered; one-shot)", "",
         f"Pre-registration SHA-256 `{prereg_sha}`. Result: **{'PASS' if acc['all_pass'] else 'FAIL'}** "
         "(PASS is necessary, not sufficient, for adoption — D-081).", "",
         "| criterion | metric | value | threshold | result |", "|---|---|---|---|---|"]
    for k in sorted(x for x in acc if x.startswith("P")):
        v = acc[k]
        L.append(f"| {k} | {v['metric']} | {v['value']} | {v['threshold']} | {'PASS' if v['pass'] else 'FAIL'} |")
    return "\n".join(L + [""])


# ---- the gated one-shot TEST evaluation (D-083 .. D-087) --------------------------------------------------------
REQUIRED_FROZEN_CODE = (
    "scripts/phase10/gt_model_eval.py", "scripts/phase10/prefix_eval.py", "scripts/prefix_gt/gt.py",
    "scripts/prefix_gt/prefix_labeler.py", "ai_core/sessions/fullsession.py",
    "ai_core/classifier/__init__.py", "ai_core/classifier/contract.py", "ai_core/classifier/errors.py",
    "ai_core/classifier/loader.py", "ai_core/classifier/result.py", "ai_core/classifier/router.py",
    "ai_core/classifier/rules.py", "data/annotations/phase10_prefix_ground_truth/ANNOTATION_GUIDELINES_v1.1.md")


def required_frozen_files(pre: Mapping) -> List[str]:
    """Every file the TEST result depends on; each must appear in the pre-registration's frozen_files."""
    tok = [f"{_rel(MODEL_DIR)}/{n}" for n in TOKENIZER_FILES]
    ref = [f"{pre['acceptance_set_dir'].rstrip('/')}/private/final_gt/{n}" for n in REFERENCE_FILES]
    return list(REQUIRED_FROZEN_CODE) + tok + ref


def check_test_authorization(prereg_path: Path, gate) -> dict:
    """Every precondition of D-084/D-085/D-086; SystemExit with the reason on the first failure."""
    if getattr(gate, "TEST_EVALUATION_AUTHORIZED", False) is not True:
        raise SystemExit("TEST evaluation is not authorized (scripts/phase10/test_gate.py; D-085, D-086)")
    record = getattr(gate, "AUTHORIZATION_RECORD", None)
    if not (isinstance(record, str) and record.strip()):
        raise SystemExit("test_gate.AUTHORIZATION_RECORD must name the owner's authorization")
    pinned = _hex64(getattr(gate, "PREREGISTRATION_SHA256", None), "test_gate.PREREGISTRATION_SHA256")
    prereg_path = Path(prereg_path)
    if not prereg_path.is_file():
        raise SystemExit(f"pre-registration {prereg_path} not found")
    if sha(prereg_path) != pinned:
        raise SystemExit("the pre-registration file differs from the one the owner authorized")
    pre = json.loads(prereg_path.read_text(encoding="utf-8"))
    need = {"schema", "decisions", "candidate", "comparator", "acceptance_set_dir", "secondary_set_dir", "output_dir",
            "frozen_files", "phase_mapping", "criteria"}
    if need - set(pre):
        raise SystemExit(f"pre-registration lacks {sorted(need - set(pre))}")
    if pre["schema"] != PREREGISTRATION_SCHEMA:
        raise SystemExit(f"pre-registration schema must be {PREREGISTRATION_SCHEMA}")
    for role in ("candidate", "comparator"):
        ck, h = pre[role].get("checkpoint"), _hex64(pre[role].get("sha256"), f"{role}.sha256")
        if not (isinstance(ck, str) and (MODEL_DIR / ck).is_file()) or sha(MODEL_DIR / ck) != h:
            raise SystemExit(f"{role} checkpoint {ck} is missing or does not match its frozen SHA-256")
    frozen = pre["frozen_files"]
    missing = [p for p in required_frozen_files(pre) if p not in frozen]
    if missing:
        raise SystemExit(f"frozen_files lacks required entries: {missing}")
    bad = [p for p, h in frozen.items() if not (ROOT / p).is_file() or sha(ROOT / p) != h]
    if bad:
        raise SystemExit(f"frozen files missing or changed since the pre-registration: {bad}")
    if pre["phase_mapping"].get("stage_of_label") != PHASE_STAGE:
        raise SystemExit("the pre-registered phase mapping differs from the code's D-084 mapping")
    check_criteria(pre["criteria"])
    acc_dir = (ROOT / pre["acceptance_set_dir"]).resolve()
    if acc_dir == Path(DEFAULT_SET_DIR).resolve():
        raise SystemExit("the acceptance set must be the sealed D-083 sample, not the labeller-exposed D-076 set (D-082)")
    if (ROOT / pre["secondary_set_dir"]).resolve() != Path(DEFAULT_SET_DIR).resolve():
        raise SystemExit("the secondary set must be the D-076 set (labeller-exposed, D-082)")
    out = (ROOT / pre["output_dir"]).resolve()
    try:
        parts = out.relative_to((ROOT / "data/annotations").resolve()).parts
    except ValueError:
        parts = ()
    if "private" not in parts:
        raise SystemExit("output_dir must be inside a git-ignored data/annotations/*/private/ folder")
    if out.exists():
        raise SystemExit(f"{_rel(out)} exists: the TEST evaluation is one-shot and has already been run (D-085)")
    return pre


def test_run(prereg_path: Path = PREREGISTRATION, gate=None) -> dict:
    """Run the pre-registered TEST evaluation once: acceptance on the sealed D-083 sample, then the labeller-exposed
    D-076 TEST set as a secondary result. Every setting comes from the frozen pre-registration."""
    if gate is None:
        from scripts.phase10 import test_gate as gate
    pre = check_test_authorization(prereg_path, gate)
    out_root = (ROOT / pre["output_dir"]).resolve()
    out_root.mkdir(parents=True, exist_ok=False)
    started = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    common = dict(checkpoint=pre["candidate"]["checkpoint"], sha256=pre["candidate"]["sha256"],
                  comparator=pre["comparator"]["checkpoint"], comparator_sha256=pre["comparator"]["sha256"], split="test")
    result = {"schema": "phase10-test-run/1.0", "started_utc": started, "preregistration_sha256": sha(Path(prereg_path)),
              "authorization_record": gate.AUTHORIZATION_RECORD, "decisions": pre["decisions"]}
    try:
        for part, set_dir, crit in (("acceptance", pre["acceptance_set_dir"], pre["criteria"]),
                                    ("secondary_labeller_exposed", pre["secondary_set_dir"], None)):
            configure(set_dir=ROOT / set_dir, out_dir=out_root / part, **common)
            refs, info = load_reference()
            result[part] = {"reference": info, "leakage": leakage(refs)["summary"], "infer": infer(refs),
                            "report": report(acceptance_criteria=crit, preregistration_sha256=result["preregistration_sha256"])}
    finally:
        configure()
    result["finished_utc"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    result["acceptance_result"] = result["acceptance"]["report"]["acceptance"]
    dump(out_root / "test_run_manifest.json", result)
    return result


def environment() -> dict:
    env = {"python": platform.python_version(), "platform": platform.platform()}
    for mod in ("torch", "transformers", "numpy", "sklearn", "pyarrow"):
        try:
            env[mod] = __import__(mod).__version__
        except Exception:
            env[mod] = None
    return env


def report(acceptance_criteria: Optional[Mapping] = None, preregistration_sha256: Optional[str] = None) -> dict:
    refs_sel, info = load_reference()
    refs = {r["prefix_id"]: r for r in refs_sel}
    preds = gt.read_jsonl(OUT / pred_file("primary"))
    leak = json.loads((OUT / "leakage_audit.json").read_text())

    def covers(ps, what):
        if {p["prefix_id"] for p in ps} != set(refs) or len(ps) != len(refs):
            raise SystemExit(f"{what} predictions do not cover exactly the {EVAL_SPLIT} reference")

    covers(preds, "model")
    if any(p["model_version"] != expected_version(CHECKPOINT, MODEL_SHA256) for p in preds):
        raise SystemExit(f"predictions in {OUT} are not from {expected_version(CHECKPOINT, MODEL_SHA256)}")
    comps = {}
    for kind in ("comparator", "rules"):
        path = OUT / pred_file(kind)
        if not path.exists():
            continue
        cp = gt.read_jsonl(path)
        covers(cp, kind)
        if kind == "comparator" and (not COMPARATOR or any(p["model_version"] != expected_version(*COMPARATOR) for p in cp)):
            raise SystemExit(f"{path} does not hold predictions of the configured comparator")
        comps[kind] = summary_metrics(cp, refs)
    res = evaluate(preds, refs)
    rec, reasons = recommend(res, leak, None if is_default_run() else f"CHECKPOINT {CHECKPOINT}")
    acc = None
    if acceptance_criteria is not None:
        if "comparator" not in comps:
            raise SystemExit("acceptance needs the comparator predictions (D-085 P6)")
        acc = acceptance(res, comps["comparator"], acceptance_criteria)
    import copy
    val_metrics = copy.deepcopy({k: v for k, v in res.items() if k != "per_checkpoint"})
    for k in ("primary", "primary_campaign_weighted", "sensitivity_masked_contested_mappings",
              "sensitivity_adjudication_contested_cells_masked", "secondary_insufficient_as_all_negative"):
        val_metrics[k] = {kk: vv for kk, vv in val_metrics[k].items() if kk != "per_class"}
    for k in ("seen_in_train", "unseen_in_train"):
        val_metrics["by_campaign_novelty"][k] = {kk: vv for kk, vv in val_metrics["by_campaign_novelty"][k].items() if kk != "per_class"}
    val_metrics["recommendation"] = rec
    val_metrics["recommendation_basis"] = reasons
    val_metrics["provenance"] = "AI-adjudicated reference (D-080); agreement with it is not human accuracy"
    val_metrics["comparison"] = {k: {kk: vv for kk, vv in v.items() if kk != "early_vs_session_end"} |
                                 {"early_k_le_5_excluding_session_end": {
                                     kk: vv for kk, vv in v["early_vs_session_end"]["early_k_le_5_excluding_session_end"].items()
                                     if kk != "per_class"}} for k, v in copy.deepcopy(comps).items()}
    for v in val_metrics["comparison"].values():
        v["primary"] = {kk: vv for kk, vv in v["primary"].items() if kk != "per_class"}
        v["unseen_in_train"] = {kk: vv for kk, vv in v["unseen_in_train"].items() if kk != "per_class"}
    if acc is not None:
        val_metrics["acceptance"] = acc
    per_class = {"primary": res["primary"]["per_class"],
                 "primary_campaign_weighted": res["primary_campaign_weighted"]["per_class"],
                 "sensitivity_masked_contested_mappings": res["sensitivity_masked_contested_mappings"]["per_class"],
                 "secondary_insufficient_as_all_negative": res["secondary_insufficient_as_all_negative"]["per_class"],
                 "sensitivity_adjudication_contested_cells_masked": res["sensitivity_adjudication_contested_cells_masked"]["per_class"],
                 "seen_in_train": res["by_campaign_novelty"]["seen_in_train"]["per_class"],
                 "unseen_in_train": res["by_campaign_novelty"]["unseen_in_train"]["per_class"],
                 "threshold_free_diagnostic": res["threshold_free_diagnostic"],
                 "impact_rule": "insufficient support: counts only; excluded from macro 'excluding_impact'"}
    metrics_name = f"{EVAL_SPLIT}_metrics.json"
    dump(OUT / metrics_name, val_metrics)
    dump(OUT / "per_checkpoint_metrics.json", res["per_checkpoint"])
    dump(OUT / "per_class_metrics.json", per_class)
    model_ver = preds[0]["model_version"]
    manifest = {"model": {"version": model_ver}, "date": datetime.now(timezone.utc).strftime("%Y-%m-%d")}
    text = (render_report if is_default_run() else render_generic_report)(res, leak, manifest, rec, reasons)
    text += "\n" + render_comparison(res, comps)
    if acc is not None:
        text += "\n" + render_acceptance(acc, preregistration_sha256 or "")
    (OUT / "step_a_evaluation_report.md").write_text(text, encoding="utf-8")
    (OUT / "data_leakage_audit.md").write_text(render_leakage(leak, rec), encoding="utf-8")
    if acc is not None:
        dump(OUT / "acceptance.json", acc | {"preregistration_sha256": preregistration_sha256})
    outputs = [n if n != "validation_metrics.json" else metrics_name for n in OUTPUT_FILES] + \
        [pred_file("primary"), pred_file("comparator"), pred_file("rules"), "leakage_audit.json", "acceptance.json"]
    manifest = {
        "schema": "phase10-step-a-model-evaluation/1.0", "generated_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "task": ("evaluate the existing DistilBERT on validation prefixes of the AI-adjudicated reference (no training, no changes)"
                 if is_default_run() else f"evaluate checkpoint {CHECKPOINT} on {EVAL_SPLIT} prefixes of the AI-adjudicated "
                 f"reference in {_rel(SET_DIR)} (no training, no changes)"),
        "recommendation": rec,
        "model": {"version": model_ver, "checkpoint": CHECKPOINT, "checkpoint_sha256_expected": MODEL_SHA256,
                  "files_sha256": {n: sha(MODEL_DIR / n) for n in MODEL_FILES},
                  "label_encoder_sha256": sha(PROCESSED / "mlb.pkl"), "threshold": THRESHOLD, "max_length": 128,
                  "labels_in_output_order": list(LABELS), "multi_label": True},
        "comparators": {k: v["model_version"] for k, v in comps.items()},
        "annotation_set": _rel(SET_DIR), "evaluated_split": EVAL_SPLIT,
        "reference": {"files_sha256": {n: sha(FINAL / n) for n in REFERENCE_FILES}, **info,
                      "manifest_output_hashes_match": all(sha(FINAL / n) == h for n, h in
                                                          json.loads((FINAL / "FINAL_GT_MANIFEST.json").read_text())["outputs"].items())},
        "dataset": {"raw_parquet_sha256": sha(ROOT / "models/data/raw/ssh_attacks.parquet"),
                    "train_encodings_sha256": sha(PROCESSED / "train_encodings.pt"),
                    f"{SPLIT_PART[EVAL_SPLIT]}_encodings_sha256": sha(PROCESSED / f"{SPLIT_PART[EVAL_SPLIT]}_encodings.pt"),
                    "train_labels_sha256": sha(PROCESSED / "train_labels.npy"),
                    f"{SPLIT_PART[EVAL_SPLIT]}_labels_sha256": sha(PROCESSED / f"{SPLIT_PART[EVAL_SPLIT]}_labels.npy")},
        "population": res["population"],
        "checks": {f"only_{EVAL_SPLIT}_records_classified": all(refs[p["prefix_id"]]["split"] == EVAL_SPLIT for p in preds),
                   "test_records_classified": 0 if EVAL_SPLIT == "validation" else len(preds),
                   "prefix_inputs_verified_no_lookahead": len(preds),
                   "router_mode": "distilbert", "all_scores_threshold_consistent": True},
        "outputs_sha256": {n: sha(OUT / n) for n in outputs if (OUT / n).exists()},
        "environment": environment(),
        "reproduce": ["./.venv-ml/bin/python -m scripts.phase10.gt_model_eval all" + (
            "" if is_default_run() else f" --checkpoint {CHECKPOINT} --sha256 {MODEL_SHA256}"
            + (f" --comparator {COMPARATOR[0]} --comparator-sha256 {COMPARATOR[1]}" if COMPARATOR else "")
            + f" --set-dir {_rel(SET_DIR)} --out-dir {_rel(OUT)}")] if EVAL_SPLIT == "validation" else
            ["python -m scripts.phase10.gt_model_eval test-run (one-shot; cannot be repeated)"],
    }
    if acc is not None:
        manifest["acceptance"] = {"all_pass": acc["all_pass"], "preregistration_sha256": preregistration_sha256,
                                  "unresolved_not_scored": acc["unresolved_not_scored"]}
    dump(OUT / "evaluation_manifest.json", manifest)
    return {"recommendation": rec, "reasons": reasons, "population": res["population"], "acceptance": acc,
            "phase": {k: res["phase"][k] for k in ("agreement_all", "agreement_early_k_le_5", "over_escalation_rate",
                                                   "under_escalation_rate", "false_persist")}
                     | {"unresolved_not_scored": res["phase"]["unresolved"]["n_prefixes"]}}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("cmd", choices=("leakage", "infer", "report", "all", "test-run"))
    ap.add_argument("--checkpoint", help="checkpoint relative to models/models (default RESCUED_checkpoint.pth)")
    ap.add_argument("--sha256", help="pinned SHA-256 of --checkpoint")
    ap.add_argument("--comparator", help="second checkpoint scored on the same inputs")
    ap.add_argument("--comparator-sha256", help="pinned SHA-256 of --comparator")
    ap.add_argument("--set-dir", help="annotation set folder (default: the D-076 set)")
    ap.add_argument("--out-dir", help="output folder; required for any non-default run")
    ap.add_argument("--preregistration", default=str(PREREGISTRATION), help="test-run only")
    a = ap.parse_args(argv)
    if a.cmd == "test-run":
        if any(v is not None for v in (a.checkpoint, a.sha256, a.comparator, a.comparator_sha256, a.set_dir, a.out_dir)):
            raise SystemExit("test-run takes every setting from the frozen pre-registration; it accepts no other option")
        print(json.dumps(test_run(Path(a.preregistration)), indent=2, sort_keys=True, default=str))
        return
    configure(a.checkpoint, a.sha256, a.comparator, a.comparator_sha256, a.set_dir, a.out_dir, "validation")
    refs, info = load_reference()
    if is_default_run() and len(refs) != EXPECTED_VALIDATION:
        print(f"note: {len(refs)} validation records (expected {EXPECTED_VALIDATION})", file=sys.stderr)
    out = {"reference": info}
    if a.cmd in ("leakage", "all"):
        out["leakage"] = leakage(refs)["summary"]
    if a.cmd in ("infer", "all"):
        out["infer"] = infer(refs)
    if a.cmd in ("report", "all"):
        out["report"] = report()
    print(json.dumps(out, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
