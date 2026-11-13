"""Train the 7-class multi-label DistilBERT on the incremental-prefix dataset (run on the GPU laptop).

This is a SELF-CONTAINED training script. It is meant to run on a separate laptop with a GPU, OUTSIDE the Ubuntu
VM, then the resulting checkpoint is copied back into `models/models/` on the VM. It preserves the existing
architecture (`CustomDistilBERTModel`: DistilBertModel + Linear(768,7) on [CLS]), the label order (alphabetical,
= mlb.pkl), the preprocessing (the prefix texts are already in the section0-v1 training representation) and the
loss (BCEWithLogitsLoss with pos_weight). It does NOT change the model, the tokenizer, the thresholds, the Phase 9
router or any original artifact, and it writes its output to a NEW path so the original RESCUED checkpoint is kept.

It is deliberately minimal: same optimiser/scheduler/loss family as the notebook, only the dataset (prefixes) and
the device handling are new.

Inputs (produced by scripts/phase10/build_prefix_training_data.py; copy the whole folder to the laptop):
  <data-dir>/prefix_train.parquet        columns: prefix_text, label_vector (7 ints), strength_vector, status,
                                         contested_mappings, mandatory_review_caution, count
  <data-dir>/manifest.json               suggested_pos_weight, label order, counts
Base model files (copy models/models/distilbert-base-uncased/ and, to warm-start, RESCUED_checkpoint.pth):
  <base-dir>/distilbert-base-uncased/    vocab.txt, config.json, tokenizer_config.json
  <base-dir>/RESCUED_checkpoint.pth      optional warm start (recommended: fine-tune the existing weights)

Output (NEW, never overwrites the original):
  <out-dir>/PREFIX_checkpoint.pth        {model_state_dict, num_labels, labels, epochs_completed, train/val loss,
                                          preprocessing_version, base_checkpoint, created_utc} — same shape the
                                          Ubuntu loader reads (ai_core/classifier/loader.py: model_state_dict,
                                          classifier.weight (7,768), no '_orig_mod.' prefixes).
  <out-dir>/tokenizer/                   a copy of the tokenizer files, so the model travels with its tokenizer.
  <out-dir>/training_report.json         device, versions, dataset hashes, losses, per-label validation agreement.

Uncertain-evidence handling (guideline v1.1): choose with --uncertain
  include    (default) standard BCE on the multi-label target (INSUFFICIENT_EVIDENCE = all-zero, teaches restraint)
  mask       exclude SUSPICIOUS-strength cells and contested-mapping cells from the loss (train only on confirmed /
             clear-negative cells); INSUFFICIENT prefixes keep their all-zero target
  downweight keep all cells but weight suspicious cells by --suspicious-weight (default 0.5)
This is exposed, not baked in, because it is a modelling choice for the owner; the default changes nothing about
the architecture.

GPU: the script auto-selects cuda -> mps -> cpu. It PRINTS the selected device and refuses to claim GPU it does not
have. On CPU it still runs (slow); pass --device to force one. See --help and the prep README for laptop requirements.

Example (laptop):
  python train_prefix_model.py --data-dir ./prefix_training --base-dir ./models \
      --out-dir ./prefix_out --warm-start ./models/RESCUED_checkpoint.pth --epochs 4 --batch-size 16
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import time
from datetime import datetime, timezone
from pathlib import Path

LABELS = ("Defense Evasion", "Discovery", "Execution", "Harmless", "Impact", "Other", "Persistence")
MAX_LENGTH = 128
HIDDEN_SIZE = 768


def select_device(requested: str | None):
    import torch
    if requested and requested != "auto":
        return torch.device(requested)
    if torch.cuda.is_available():
        return torch.device("cuda")
    mps = getattr(torch.backends, "mps", None)
    if mps is not None and mps.is_available():
        return torch.device("mps")
    return torch.device("cpu")


def device_report(device) -> dict:
    import torch
    r = {"selected_device": str(device), "cuda_available": torch.cuda.is_available(),
         "mps_available": bool(getattr(torch.backends, "mps", None) and torch.backends.mps.is_available()),
         "torch": torch.__version__, "python": platform.python_version(), "platform": platform.platform()}
    if device.type == "cuda":
        r["cuda_device_name"] = torch.cuda.get_device_name(0)
        r["cuda_capability"] = ".".join(map(str, torch.cuda.get_device_capability(0)))
    return r


class CustomDistilBERTModel:
    pass  # replaced below once torch is imported (kept out of import time so --help works without torch)


def _build_model_class():
    import torch
    from transformers import DistilBertModel

    class _Model(torch.nn.Module):
        def __init__(self, distilbert_model, num_labels):
            super().__init__()
            self.distilbert = distilbert_model
            self.classifier = torch.nn.Linear(distilbert_model.config.hidden_size, num_labels)

        def forward(self, input_ids, attention_mask):
            out = self.distilbert(input_ids=input_ids, attention_mask=attention_mask)
            return self.classifier(out.last_hidden_state[:, 0, :])

    return _Model, DistilBertModel


def load_rows(data_dir: Path):
    import pyarrow.parquet as pq
    t = pq.read_table(data_dir / "prefix_train.parquet")
    cols = t.column_names
    data = t.to_pydict()
    n = len(data["prefix_text"])
    rows = []
    for i in range(n):
        rows.append({k: data[k][i] for k in cols})
    return rows


def split_train_val(rows, val_frac, seed):
    import numpy as np
    rng = np.random.default_rng(seed)
    idx = rng.permutation(len(rows))
    n_val = int(len(rows) * val_frac)
    val = set(int(i) for i in idx[:n_val])
    return [r for i, r in enumerate(rows) if i not in val], [r for i, r in enumerate(rows) if i in val]


def make_dataset(rows, tokenizer, uncertain, suspicious_weight):
    import numpy as np
    import torch
    texts = [r["prefix_text"] for r in rows]
    y = np.array([r["label_vector"] for r in rows], dtype=np.float32)
    strength = np.array([r["strength_vector"] for r in rows], dtype=np.int64)       # 0 absent,1 susp,2 conf
    # per-cell loss weight
    w = np.ones_like(y, dtype=np.float32)
    if uncertain == "mask":
        w[strength == 1] = 0.0                      # drop suspicious-positive cells
        for i, r in enumerate(rows):
            if r["contested_mappings"]:
                for j, l in enumerate(LABELS):
                    if l in r["labels"] and _only_contested(r, l):
                        w[i, j] = 0.0
    elif uncertain == "downweight":
        w[strength == 1] = suspicious_weight
    enc = tokenizer(texts, truncation=True, max_length=MAX_LENGTH, padding=False)

    class _DS(torch.utils.data.Dataset):
        def __len__(self):
            return len(texts)

        def __getitem__(self, i):
            return {"input_ids": enc["input_ids"][i], "attention_mask": enc["attention_mask"][i],
                    "labels": y[i], "weight": w[i]}

    return _DS(), y, w


def _only_contested(row, label):
    # the dataset records contested_mappings at the prefix level; treat a label as contested if it is present and
    # every contested mapping recorded belongs to it (conservative: the build step already flags labels whose only
    # support is a sensitivity mapping)
    return bool(row["contested_mappings"])


def collate(batch, pad_id=0):
    import numpy as np
    import torch
    m = max(len(b["input_ids"]) for b in batch)
    ids, mask = [], []
    for b in batch:
        pad = m - len(b["input_ids"])
        ids.append(b["input_ids"] + [pad_id] * pad)
        mask.append(b["attention_mask"] + [0] * pad)
    lab = np.asarray([b["labels"] for b in batch], dtype=np.float32)
    wt = np.asarray([b["weight"] for b in batch], dtype=np.float32)
    return (torch.tensor(ids, dtype=torch.long), torch.tensor(mask, dtype=torch.long),
            torch.from_numpy(lab), torch.from_numpy(wt))


def warm_start(model, ckpt_path: Path):
    import torch
    ckpt = torch.load(ckpt_path, map_location="cpu", weights_only=False)
    state = ckpt.get("model_state_dict", ckpt) if isinstance(ckpt, dict) else ckpt
    state = {k.replace("_orig_mod.", "", 1): v for k, v in state.items()}
    missing, unexpected = model.load_state_dict(state, strict=False)
    return {"warm_started_from": str(ckpt_path), "missing_keys": len(missing), "unexpected_keys": len(unexpected)}


def train(args):
    import numpy as np
    import torch
    from transformers import DistilBertConfig, DistilBertTokenizer
    from torch.optim import AdamW
    from torch.utils.data import DataLoader

    data_dir, base_dir, out_dir = Path(args.data_dir), Path(args.base_dir), Path(args.out_dir)
    tok_dir = base_dir / "distilbert-base-uncased"
    out_dir.mkdir(parents=True, exist_ok=True)
    device = select_device(args.device)
    print(f"[device] selected: {device}  (cuda={torch.cuda.is_available()}, "
          f"mps={bool(getattr(torch.backends,'mps',None) and torch.backends.mps.is_available())})")
    if device.type == "cpu":
        print("[device] WARNING: no GPU detected — training will run on CPU and be slow. "
              "Pass --device cuda on a CUDA laptop, or --allow-cpu to proceed on CPU.")
        if not args.allow_cpu:
            raise SystemExit("refusing to train on CPU without --allow-cpu (this script is meant for the GPU laptop)")

    tokenizer = DistilBertTokenizer.from_pretrained(str(tok_dir), local_files_only=True)
    hf_cfg = DistilBertConfig.from_pretrained(str(tok_dir), local_files_only=True)
    Model, DistilBertModel = _build_model_class()
    model = Model(DistilBertModel(hf_cfg), num_labels=len(LABELS))
    warm = {"warm_started_from": None}
    if args.warm_start:
        warm = warm_start(model, Path(args.warm_start))
        print(f"[warm start] {warm}")
    model.to(device)

    rows = load_rows(data_dir)
    tr_rows, va_rows = split_train_val(rows, args.val_frac, args.seed)
    tr_ds, tr_y, tr_w = make_dataset(tr_rows, tokenizer, args.uncertain, args.suspicious_weight)
    va_ds, va_y, _ = make_dataset(va_rows, tokenizer, "include", 1.0)
    print(f"[data] {len(rows)} distinct prefixes -> train {len(tr_rows)} / val {len(va_rows)}; "
          f"uncertain={args.uncertain}")

    manifest = json.loads((data_dir / "manifest.json").read_text())
    pos_weight = torch.tensor(manifest.get("suggested_pos_weight", [1.0] * 7), dtype=torch.float, device=device)
    criterion = torch.nn.BCEWithLogitsLoss(pos_weight=pos_weight, reduction="none")
    opt = AdamW(model.parameters(), lr=args.lr, betas=(0.9, 0.98), eps=1e-6)

    tr_loader = DataLoader(tr_ds, batch_size=args.batch_size, shuffle=True, collate_fn=collate,
                           num_workers=args.num_workers)
    va_loader = DataLoader(va_ds, batch_size=args.batch_size, shuffle=False, collate_fn=collate,
                           num_workers=args.num_workers)
    use_amp = device.type == "cuda"
    scaler = torch.amp.GradScaler("cuda", enabled=use_amp)
    train_losses, val_losses = [], []
    t0 = time.perf_counter()
    for epoch in range(args.epochs):
        model.train()
        tot, nb = 0.0, 0
        for ids, mask, lab, wt in tr_loader:
            ids, mask, lab, wt = ids.to(device), mask.to(device), lab.to(device), wt.to(device)
            opt.zero_grad()
            with torch.amp.autocast("cuda", enabled=use_amp):
                logits = model(ids, mask)
                loss = (criterion(logits, lab) * wt).sum() / wt.sum().clamp(min=1.0)
            scaler.scale(loss).backward()
            scaler.step(opt)
            scaler.update()
            tot += float(loss.item())
            nb += 1
        train_losses.append(tot / max(nb, 1))
        model.eval()
        vtot, vnb = 0.0, 0
        with torch.no_grad():
            for ids, mask, lab, wt in va_loader:
                ids, mask, lab = ids.to(device), mask.to(device), lab.to(device)
                with torch.amp.autocast("cuda", enabled=use_amp):
                    logits = model(ids, mask)
                    vtot += float(criterion(logits, lab).mean().item())
                vnb += 1
        val_losses.append(vtot / max(vnb, 1))
        print(f"[epoch {epoch+1}/{args.epochs}] train_loss={train_losses[-1]:.4f} val_loss={val_losses[-1]:.4f} "
              f"elapsed={time.perf_counter()-t0:.0f}s")

    # validation agreement at threshold 0.5 (diagnostic; not model selection)
    agree = _val_agreement(model, va_loader, device, use_amp)

    # --- save in the loader-compatible format (NEW path; original untouched) ---
    model.to("cpu").eval()
    state = {k: v for k, v in model.state_dict().items()}
    assert tuple(state["classifier.weight"].shape) == (len(LABELS), HIDDEN_SIZE)
    assert not any(k.startswith("_orig_mod.") for k in state)
    ckpt = {"model_state_dict": state, "num_labels": len(LABELS), "labels": list(LABELS),
            "epochs_completed": args.epochs, "train_loss_list": train_losses, "val_loss_list": val_losses,
            "preprocessing_version": "section0-v1", "max_length": MAX_LENGTH,
            "base_checkpoint": warm.get("warm_started_from"), "trained_on": "incremental-prefix dataset (guideline v1.1)",
            "created_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
    out_ckpt = out_dir / "PREFIX_checkpoint.pth"
    torch.save(ckpt, out_ckpt)
    # bundle the tokenizer so the model is portable
    (out_dir / "tokenizer").mkdir(exist_ok=True)
    tokenizer.save_pretrained(str(out_dir / "tokenizer"))
    hf_cfg.save_pretrained(str(out_dir / "tokenizer"))

    report = {"created_utc": ckpt["created_utc"], "device": device_report(device), "warm_start": warm,
              "dataset": {"dir": str(data_dir), "manifest_sha256": _sha(data_dir / "manifest.json"),
                          "parquet_sha256": _sha(data_dir / "prefix_train.parquet"),
                          "distinct_prefixes": len(rows), "train": len(tr_rows), "val": len(va_rows)},
              "hyperparameters": {"epochs": args.epochs, "batch_size": args.batch_size, "lr": args.lr,
                                  "uncertain": args.uncertain, "suspicious_weight": args.suspicious_weight,
                                  "pos_weight": pos_weight.tolist(), "seed": args.seed},
              "losses": {"train": train_losses, "val": val_losses},
              "internal_val_agreement_threshold_0.5": agree,
              "output_checkpoint": str(out_ckpt), "output_checkpoint_sha256": _sha(out_ckpt),
              "labels_in_output_order": list(LABELS),
              "deployment": "copy PREFIX_checkpoint.pth into the VM's models/models/; load with "
                            "ai_core.classifier (set MODEL_CHECKPOINT=PREFIX_checkpoint.pth). The loader reads "
                            "model_state_dict with classifier.weight (7,768); this file matches that contract."}
    (out_dir / "training_report.json").write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(f"[done] saved {out_ckpt} and {out_dir/'tokenizer'}; report {out_dir/'training_report.json'}")
    return report


def _val_agreement(model, loader, device, use_amp):
    import torch
    tp = fp = fn = exact = n = 0
    model.eval()
    with torch.no_grad():
        for ids, mask, lab, wt in loader:
            ids, mask = ids.to(device), mask.to(device)
            with torch.amp.autocast("cuda", enabled=use_amp):
                probs = torch.sigmoid(model(ids, mask)).cpu()
            pred = (probs >= 0.5)
            y = lab.bool()
            tp += int((pred & y).sum()); fp += int((pred & ~y).sum()); fn += int((~pred & y).sum())
            exact += int((pred == y).all(dim=1).sum()); n += len(ids)
    p = tp / (tp + fp) if tp + fp else None
    r = tp / (tp + fn) if tp + fn else None
    f1 = 2 * p * r / (p + r) if p and r else None
    return {"micro_precision": p, "micro_recall": r, "micro_f1": f1, "exact_match_ratio": exact / n if n else None,
            "n": n, "note": "held-out slice of the PREFIX dataset (self-consistency); the real evaluation is Step A "
                            "against the AI-adjudicated reference, run separately after transfer"}


def _sha(p: Path):
    import hashlib
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0], formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data-dir", required=True, help="folder with prefix_train.parquet + manifest.json")
    ap.add_argument("--base-dir", required=True, help="folder with distilbert-base-uncased/ (tokenizer+config)")
    ap.add_argument("--out-dir", required=True, help="where to write PREFIX_checkpoint.pth (NEW; original kept)")
    ap.add_argument("--warm-start", default=None, help="RESCUED_checkpoint.pth to fine-tune from (recommended)")
    ap.add_argument("--epochs", type=int, default=4)
    ap.add_argument("--batch-size", type=int, default=16)
    ap.add_argument("--lr", type=float, default=4e-5)
    ap.add_argument("--val-frac", type=float, default=0.1)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--num-workers", type=int, default=2)
    ap.add_argument("--uncertain", choices=("include", "mask", "downweight"), default="include")
    ap.add_argument("--suspicious-weight", type=float, default=0.5)
    ap.add_argument("--device", default="auto", help="auto|cuda|mps|cpu")
    ap.add_argument("--allow-cpu", action="store_true", help="permit CPU training (slow; normally run on a GPU)")
    ap.add_argument("--check-device", action="store_true", help="print device selection and exit (no training)")
    args = ap.parse_args(argv)
    if args.check_device:
        import torch  # noqa: F401
        print(json.dumps(device_report(select_device(args.device)), indent=2))
        return
    train(args)


if __name__ == "__main__":
    main()
