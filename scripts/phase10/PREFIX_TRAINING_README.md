# Incremental-prefix retraining — preparation (Step B prep)

Prepared 2026-11-10. **Nothing was trained here.** This document and the two scripts prepare the dataset and the
training code; you run the training on your separate GPU laptop and copy the result back into the Ubuntu VM.

The work preserves the existing seven-class multi-label contract (model output order = `mlb.pkl`:
`Defense Evasion, Discovery, Execution, Harmless, Impact, Other, Persistence`), the `section0-v1` preprocessing,
the `distilbert-base-uncased` tokenizer, the `CustomDistilBERTModel` architecture (DistilBERT + `Linear(768,7)` on
`[CLS]`) and the `BCEWithLogitsLoss(pos_weight)` training family. The original model (`RESCUED_checkpoint.pth`) is
untouched; the new model is saved separately.

---

## 1. Generated training dataset — location

```
models/data/processed/prefix_training/
    prefix_train.parquet        one row per DISTINCT prefix text (deduplicated; `count` = how many training
                                prefixes had that text, usable as a sample weight)
    prefix_train_labels.npy     (N, 7) int label matrix, same row order as the parquet
    manifest.json               counts, split check, label/status distributions, suggested pos_weight, hashes
```

This folder is **git-ignored** (it lives under `models/`, which is git-ignored and is your portable/transfer
area). It contains the `section0-v1` training text, so it stays local — copy the whole folder to the laptop.

How it was built (`scripts/phase10/build_prefix_training_data.py`):
- Prefixes come **only from the original TRAINING split** (the notebook's `train_test_split(test_size=0.2,
  random_state=42)` then `test_size=0.25`; the split reconstruction is checked against the saved
  `train_labels.npy` / `val_labels.npy` / `test_labels.npy`). The Phase 10 validation and TEST sessions are never
  read; the generator asserts no val/TEST row enters the output.
- For each eligible training session (ambiguous command boundaries, >200 commands and empty sessions are
  excluded, as in the annotation sampling), prefixes are taken at checkpoints **k = 1, 2, 3, 5, 10, 15** (those the
  session reaches) plus the **full session (k = n)**.
- Each prefix is labelled from the evidence in **commands 1..k only** by the evidence-based labeller
  (`scripts/prefix_gt/prefix_labeler.py`, annotation guideline v1.1): it applies the §6 mapping table and §7
  neutral list to each command and its decoded Base64 payload. Full-session dataset labels are **never** copied
  onto earlier prefixes, and the generator asserts command k+1 is absent from each prefix.
- Targets per row: `label_vector` (7 ints, 1 for every supported label), `strength_vector` (0 absent / 1
  suspicious / 2 confirmed), `status` (LABELED / SUSPICIOUS_ONLY / INSUFFICIENT_EVIDENCE), `contested_mappings`
  (labels resting only on the EXE-07/HAR-01/PER-01/PER-03 convention mappings) and `mandatory_review_caution`.
  INSUFFICIENT_EVIDENCE prefixes carry an all-zero vector **on purpose** — that teaches the model to predict
  nothing until evidence appears (the exact failure Step A found). It is not a silent unknown→negative: `status`
  records it and the training script can mask or down-weight the uncertain cells.

The labeller was validated against the AI-adjudicated reference (the 120 annotated val/TEST sessions, used only to
check the labeller, never for training): **≥ 0.95 exact label-set and status agreement**
(`tests/unit/test_prefix_labeler.py`).

---

## 2. Training script — location

```
scripts/phase10/train_prefix_model.py
```

Self-contained; it needs only `torch`, `transformers`, `pyarrow`, `numpy` and the dataset + base-model folders.
It preserves the architecture, label order, preprocessing and loss, and changes only the dataset (prefixes) and
device handling. It does not import or modify the Phase 9 router or any other project component.

It warm-starts from `RESCUED_checkpoint.pth` by default (recommended: fine-tune the existing weights rather than
train from scratch), fine-tunes on the prefix dataset, and saves a **new** checkpoint
`PREFIX_checkpoint.pth` in the exact format the Ubuntu loader reads.

Uncertain-evidence handling is a flag, not baked in: `--uncertain include` (default, standard BCE),
`--uncertain mask` (drop suspicious + contested cells from the loss), `--uncertain downweight` (weight suspicious
cells by `--suspicious-weight`, default 0.5).

---

## 3. GPU requirements for the laptop

- **A CUDA GPU (NVIDIA) is the expected path.** Any modern NVIDIA GPU with ≥ 4 GB VRAM trains this comfortably at
  batch size 16, `max_length` 128, DistilBERT (66M params). More VRAM lets you raise `--batch-size`.
- Apple Silicon (**MPS**) also works (`--device` auto-selects it); it is slower than CUDA but fine.
- **CPU** works but is slow; the script refuses CPU unless you pass `--allow-cpu` (so it never silently claims a GPU
  it does not have). **This Ubuntu VM has no GPU** (`torch 2.14.0+cpu`, CUDA and MPS both unavailable), which is
  why training must run on your laptop.
- Software on the laptop: Python 3.10–3.14, and a matching `torch` + `transformers`. The VM is pinned to
  `torch 2.14.0`, `transformers 5.16.1` (`ai_core/requirements-classifier.txt`); a CUDA build of torch of a similar
  version is fine. The saved checkpoint is plain tensors and loads back on the VM's CPU torch regardless of the
  CUDA version you train with.
- Check the laptop before training:
  ```
  python scripts/phase10/train_prefix_model.py --check-device --data-dir . --base-dir . --out-dir .
  ```
  It prints the selected device (`cuda` / `mps` / `cpu`), CUDA availability and the GPU name, and exits without
  training.

---

## 4. Exact command to run on the laptop

Copy to the laptop: the dataset folder `models/data/processed/prefix_training/`, the tokenizer/base folder
`models/models/distilbert-base-uncased/`, the warm-start checkpoint `models/models/RESCUED_checkpoint.pth`, and
`scripts/phase10/train_prefix_model.py`. Arrange them, for example, as `./prefix_training/`, `./models/` (with
`distilbert-base-uncased/` and `RESCUED_checkpoint.pth` inside) and `./train_prefix_model.py`. Then:

```
python train_prefix_model.py \
  --data-dir ./prefix_training \
  --base-dir ./models \
  --warm-start ./models/RESCUED_checkpoint.pth \
  --out-dir ./prefix_out \
  --epochs 4 --batch-size 16 --lr 4e-5 \
  --uncertain include
```

On a CUDA laptop it selects the GPU automatically and prints it. To force a device: `--device cuda`. To train from
scratch instead of fine-tuning, drop `--warm-start`. To run on CPU anyway (slow): add `--allow-cpu`.

---

## 5. Resulting model to transfer back to Ubuntu

```
./prefix_out/PREFIX_checkpoint.pth      <- copy this into the VM at models/models/PREFIX_checkpoint.pth
./prefix_out/tokenizer/                 <- the tokenizer travels with the model (same as distilbert-base-uncased)
./prefix_out/training_report.json       <- device, versions, losses, dataset hashes, self-consistency agreement
```

`PREFIX_checkpoint.pth` has the same structure the VM loader reads
(`ai_core/classifier/loader.py`): a dict with `model_state_dict` whose `classifier.weight` is `(7, 768)` and with
no `_orig_mod.` prefixes, plus `num_labels`, `labels`, losses and provenance. On the VM, point the loader at it
with `MODEL_CHECKPOINT=PREFIX_checkpoint.pth` (and set a new `MODEL_SHA256` if you pin it). **Do not overwrite
`RESCUED_checkpoint.pth`** — keep both so you can compare and roll back.

After transfer, evaluate the new model the same way Step A evaluated the old one
(`scripts/phase10/gt_model_eval.py`) against the AI-adjudicated reference, on validation first, before touching
TEST. Re-training is not complete until that evaluation is run.

---

## Restrictions honoured

Not modified: the Phase 9 classifier/router, the original training dataset, the Phase 10 validation/TEST reference,
the model architecture, the dependencies, `RESCUED_checkpoint.pth`. Nothing was trained, committed or pushed. All
raw commands and decoded payloads stay in the git-ignored `models/` and `private/` trees.
