"""Generate the incremental-prefix TRAINING dataset for DistilBERT re-training.

Prefixes come ONLY from the original TRAINING split (the notebook's row split, which is a session split because
session ids are unique). The Phase 10 validation and TEST sessions are never read. Every prefix of a session stays
in the training split. Each prefix is labelled from the evidence in commands 1..k only, using the evidence-based
labeller (`scripts/prefix_gt/prefix_labeler`, annotation guideline v1.1); full-session dataset labels are never
copied onto earlier prefixes and no future command enters a prefix.

Targets (seven-class multi-label, model output order = mlb.pkl):
  * `label_vector`     7 ints, 1 for every supported label (confirmed OR suspicious), else 0.
  * `strength_vector`  7 ints: 0 absent, 1 suspicious, 2 confirmed.
  * `status`           LABELED / SUSPICIOUS_ONLY / INSUFFICIENT_EVIDENCE (D-079).
  * `contested_mappings`         labels resting only on EXE-07/HAR-01/PER-01/PER-03 (maskable in the loss).
  * `mandatory_review_caution`   Persistence from a cron listing only (PER-01).
INSUFFICIENT_EVIDENCE prefixes carry an all-zero label vector by design: that teaches the model to predict nothing
until evidence appears (the Step A failure mode). It is NOT a silent unknown->negative: `status` marks it, and the
training script can mask or down-weight suspicious / contested / insufficient cells (see train_prefix_model.py).

Identical prefix texts are collapsed to one row with `count` = how many training prefixes produced it (usable as a
sample weight to reflect campaign frequency, or ignored for a balanced run). Distinct text => identical labels,
because the label is a deterministic function of the commands the text is built from.

Output (git-ignored, portable; `models/` travels to the training laptop):
  models/data/processed/prefix_training/prefix_train.parquet   one row per distinct prefix text
  models/data/processed/prefix_training/prefix_train_labels.npy (N,7) int label matrix, same row order
  models/data/processed/prefix_training/manifest.json          counts, hashes, split check, distributions, pos_weight

No raw command or decoded payload is printed; the dataset text (the section0-v1 training representation) stays in the
git-ignored `models/` tree, exactly where the existing train/val/test encodings already live.

Run from the repository root with .venv-ml (needs pyarrow, numpy, scikit-learn):
  python -m scripts.phase10.build_prefix_training_data            # full training split
  python -m scripts.phase10.build_prefix_training_data --limit 20000   # a quick sample for inspection
"""
from __future__ import annotations

import argparse
import hashlib
import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from scripts.prefix_gt import gt
from scripts.prefix_gt import prefix_labeler as PL
from ai_core.sessions.fullsession import build_full_session

ROOT = gt.ROOT
OUT_DIR = ROOT / "models/data/processed/prefix_training"
CONFIG = gt.PHASE10_CONFIG
CHECKPOINTS = gt.CHECKPOINTS          # (1, 2, 3, 5, 10, 15); the full session (k=n) is always added
LABELS = PL.LABELS


def sha(p: Path) -> str:
    return gt.sha256_file(p)


def _eligible(raw: str):
    """gt.eligible, evaluated from a raw session string (so the full dataset can be freed first)."""
    cmds = gt.split_commands(raw)
    n = len(gt.counted_positions(cmds))
    if any(";" in c for c in cmds):
        return False, "ambiguous_boundaries"
    if n == 0:
        return False, "no_commands"
    if n > gt.SAMPLING["max_commands"]:
        return False, "too_long"
    if not build_full_session(cmds):
        return False, "empty_text"
    return True, ""


def build(out_dir: Path, limit: int | None = None) -> dict:
    import numpy as np
    cfg = json.loads(CONFIG.read_text())
    ds = gt.load_dataset()
    n_rows = len(ds["raw"])
    split = gt.reconstruct_split(n_rows)
    # split integrity against the saved training label files (the model's own split)
    y = _label_matrix(ds["labels"], np)
    verified = _verify_split(split, y, np)
    if not all(verified.values()):
        raise SystemExit(f"split reconstruction does not match the saved label files: {verified}")
    train_rows = [int(r) for r in split["train"]]
    val_set = {int(r) for r in split["val"]}
    test_set = {int(r) for r in split["test"]}
    if limit:
        train_rows = train_rows[:limit]
    # Free memory: keep only the training rows' raw text and ids; drop the full 233k-row dataset and the
    # val/TEST raw strings before the (large) prefix accumulation. val_set/test_set are kept for the leak assert.
    assert not (set(train_rows) & val_set) and not (set(train_rows) & test_set), "leak: val/TEST row in training set"
    raw_by_row = {row: ds["raw"][row] for row in train_rows}
    sid_by_row = {row: ds["session_id"][row] for row in train_rows}
    n_train_total, n_val, n_test = len(split["train"]), len(split["val"]), len(split["test"])
    del ds, split, y

    by_text: dict[str, dict] = {}
    elig = Counter()
    excluded = Counter()
    session_prefix_count = 0
    checked_no_lookahead = 0
    for row in train_rows:
        ok, reason = _eligible(raw_by_row[row])
        if not ok:
            excluded[reason] += 1
            continue
        elig["eligible_sessions"] += 1
        cmds = gt.split_commands(raw_by_row[row])
        counted = gt.counted_positions(cmds)            # indices of commands that count toward k
        n = len(counted)
        sid = sid_by_row[row]
        ks = [k for k in CHECKPOINTS if k <= n]
        if n not in CHECKPOINTS:
            ks.append(n)                                # the full session is always a checkpoint
        for k in ks:
            seg = cmds[: counted[k - 1] + 1]            # commands 1..k (plus empty entries between them)
            # --- no-lookahead guarantees ---
            assert len(gt.counted_positions(seg)) == k
            if k < n:
                assert len(seg) <= counted[k]           # command k+1 is absent
            checked_no_lookahead += 1
            text = build_full_session([c for c in seg])
            if not text:
                continue
            res = PL.label_prefix([c for c in seg if c.strip()])
            session_prefix_count += 1
            rep = by_text.get(text)
            if rep is None:
                by_text[text] = {
                    "example_session_id": sid, "split": "train", "example_k": k, "n_commands_example": n,
                    "is_full_session_example": k == n, "prefix_text": text, "n_tokens_est": len(text.split()),
                    "labels": res["labels"], "label_vector": PL.label_vector(res["labels"]),
                    "strength_vector": PL.strength_vector(res["label_strengths"]),
                    "status": res["status"], "mandatory_review_caution": res["mandatory_review_caution"],
                    "contested_mappings": sorted({m for v in res["contested_labels"].values() for m in v}),
                    "count": 1,
                }
            else:
                rep["count"] += 1
        del raw_by_row[row]                             # free each session's raw text as we go

    rows = list(by_text.values())
    rows.sort(key=lambda r: r["prefix_text"])
    labels_mat = np.array([r["label_vector"] for r in rows], dtype=np.int64) if rows else np.zeros((0, 7), int)

    out_dir.mkdir(parents=True, exist_ok=True)
    _write_parquet(out_dir / "prefix_train.parquet", rows)
    np.save(out_dir / "prefix_train_labels.npy", labels_mat)

    # pos_weight the training script can reuse (computed from the prefix labels, clamped as in the notebook)
    pos = labels_mat.sum(axis=0).astype(float)
    neg = len(rows) - pos
    pos_weight = np.clip(np.divide(neg, pos + 1e-5), 1.0, 50.0).tolist() if rows else [1.0] * 7
    total_weighted = sum(r["count"] for r in rows)

    manifest = {
        "schema": "phase10-prefix-training-dataset/1.0",
        "generated_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "purpose": "incremental-prefix retraining targets for the 7-class multi-label DistilBERT (guideline v1.1)",
        "source_dataset": {"raw_parquet": str(Path("models/data/raw/ssh_attacks.parquet")),
                           "raw_parquet_sha256": sha(ROOT / "models/data/raw/ssh_attacks.parquet"), "rows": n_rows},
        "split": {**cfg["split"], "reconstruction_matches_saved_labels": verified,
                  "train_sessions_total": n_train_total, "val_sessions": n_val,
                  "test_sessions": n_test, "train_rows_used": len(train_rows),
                  "limit": limit},
        "leakage_controls": {
            "only_training_rows": True, "val_or_test_rows_in_output": 0,
            "prefixes_checked_no_lookahead": checked_no_lookahead,
            "note": "every prefix uses only commands 1..k; command k+1 asserted absent; val/TEST rows asserted out"},
        "eligibility": {"eligible_sessions": elig["eligible_sessions"], "excluded_sessions": dict(excluded)},
        "checkpoints": list(CHECKPOINTS) + ["full session (k=n)"],
        "counts": {"prefixes_generated": session_prefix_count, "distinct_prefix_texts": len(rows),
                   "distinct_texts_weighted_by_count": total_weighted},
        "labels_in_output_order": list(LABELS),
        "label_distribution_distinct": {LABELS[j]: int(labels_mat[:, j].sum()) for j in range(7)} if rows else {},
        "label_distribution_weighted": _weighted_label_dist(rows),
        "status_distribution_distinct": dict(Counter(r["status"] for r in rows)),
        "status_distribution_weighted": _weighted(rows, "status"),
        "contested_or_caution": {
            "rows_with_contested_mapping": sum(1 for r in rows if r["contested_mappings"]),
            "rows_with_cron_caution": sum(1 for r in rows if r["mandatory_review_caution"])},
        "suggested_pos_weight": pos_weight,
        "outputs_sha256": {"prefix_train.parquet": sha(out_dir / "prefix_train.parquet"),
                           "prefix_train_labels.npy": sha(out_dir / "prefix_train_labels.npy")},
        "labeller": {"module": "scripts/prefix_gt/prefix_labeler.py", "guideline_version": "1.1",
                     "validated_against": "AI-adjudicated reference, >=0.95 label-set & status agreement "
                                          "(tests/unit/test_prefix_labeler.py)"},
    }
    (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    manifest["outputs_sha256"]["manifest.json"] = sha(out_dir / "manifest.json")
    return manifest


def _weighted(rows, key):
    c = Counter()
    for r in rows:
        c[r[key]] += r["count"]
    return dict(c)


def _weighted_label_dist(rows):
    c = Counter()
    for r in rows:
        for l in r["labels"]:
            c[l] += r["count"]
    return dict(c)


def _label_matrix(label_sets, np):
    idx = {l: j for j, l in enumerate(LABELS)}
    m = np.zeros((len(label_sets), 7), dtype=np.int64)
    for i, labs in enumerate(label_sets):
        for l in labs:
            if l in idx:
                m[i, idx[l]] = 1
    return m


def _verify_split(split, y, np):
    out = {}
    for name, fn in (("train", "train_labels.npy"), ("val", "val_labels.npy"), ("test", "test_labels.npy")):
        p = ROOT / "models/data/processed" / fn
        if not p.is_file():
            out[name] = None
            continue
        saved = np.load(p)
        rows = np.array(sorted(int(r) for r in split[name]))
        # the notebook kept train_test_split's order; compare as sorted-by-row multisets of label rows
        out[name] = bool(saved.shape == (len(split[name]), 7) and
                         np.array_equal(np.sort(y[rows], axis=0), np.sort(saved, axis=0)))
    return out


def _write_parquet(path: Path, rows):
    import pyarrow as pa
    import pyarrow.parquet as pq
    if not rows:
        pq.write_table(pa.table({"prefix_text": pa.array([], pa.string())}), path)
        return
    cols = {k: [r[k] for r in rows] for k in rows[0]}
    pq.write_table(pa.table(cols), path, compression="zstd")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out-dir", default=str(OUT_DIR))
    ap.add_argument("--limit", type=int, default=None, help="use only the first N training rows (quick sample)")
    a = ap.parse_args(argv)
    m = build(Path(a.out_dir), a.limit)
    print(json.dumps({k: m[k] for k in ("counts", "eligibility", "status_distribution_weighted",
                                        "label_distribution_weighted", "split", "leakage_controls",
                                        "outputs_sha256")}, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
