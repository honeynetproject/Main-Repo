"""REAL end-to-end check that the prepared training pipeline produces a VM-loadable model.

Builds a tiny prefix dataset from a handful of TRAINING rows, fine-tunes 1 epoch on CPU, saves
PREFIX_checkpoint.pth, then loads it with the ACTUAL Ubuntu inference loader (ai_core.classifier.loader) to prove
the saved format is deployment-compatible. Writes only to tmp_path. SKIPS without the model artifacts / torch.
This is not a training run of record — 1 epoch on a few rows, CPU — it verifies plumbing, not model quality.
"""
import json
import shutil
from pathlib import Path

import pytest

from scripts.prefix_gt import gt
from scripts.phase10 import build_prefix_training_data as B
from scripts.phase10 import train_prefix_model as T

MODELS = gt.ROOT / "models/models"
torch = pytest.importorskip("torch")
pytest.importorskip("transformers")
pytest.importorskip("pyarrow")
pytestmark = pytest.mark.skipif(
    not ((MODELS / "RESCUED_checkpoint.pth").is_file() and (MODELS / "distilbert-base-uncased/vocab.txt").is_file()
         and (gt.DATA / "raw/ssh_attacks.parquet").is_file()),
    reason="model artifacts or dataset absent")


@pytest.fixture(scope="module")
def trained(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("prefix_train")
    data_dir = tmp / "data"
    # tiny dataset from the first training rows only
    manifest = B.build(data_dir, limit=400)
    base = tmp / "base"
    (base / "distilbert-base-uncased").mkdir(parents=True)
    for f in ("vocab.txt", "config.json", "tokenizer_config.json"):
        shutil.copy(MODELS / "distilbert-base-uncased" / f, base / "distilbert-base-uncased" / f)
    shutil.copy(MODELS / "RESCUED_checkpoint.pth", base / "RESCUED_checkpoint.pth")
    out = tmp / "out"
    args = T.argparse.Namespace(
        data_dir=str(data_dir), base_dir=str(base), out_dir=str(out),
        warm_start=str(base / "RESCUED_checkpoint.pth"), epochs=1, batch_size=8, lr=4e-5, val_frac=0.2,
        seed=42, num_workers=0, uncertain="include", suspicious_weight=0.5, device="cpu", allow_cpu=True,
        check_device=False)
    report = T.train(args)
    return tmp, data_dir, out, manifest, report


def test_dataset_is_training_only_and_no_lookahead(trained):
    _, _, _, manifest, _ = trained
    assert manifest["leakage_controls"]["only_training_rows"] is True
    assert manifest["leakage_controls"]["val_or_test_rows_in_output"] == 0
    assert manifest["split"]["reconstruction_matches_saved_labels"] == {"train": True, "val": True, "test": True}
    assert manifest["counts"]["distinct_prefix_texts"] > 0
    assert set(manifest["labels_in_output_order"]) == set(gt.LABELS)


def test_checkpoint_saved_separately_and_report_written(trained):
    tmp, _, out, _, report = trained
    assert (out / "PREFIX_checkpoint.pth").is_file()
    assert (MODELS / "RESCUED_checkpoint.pth").is_file()          # original untouched
    assert report["device"]["selected_device"] == "cpu"
    assert report["warm_start"]["warm_started_from"]


def test_saved_checkpoint_loads_in_the_ubuntu_inference_loader(trained):
    tmp, _, out, _, _ = trained
    # arrange a MODEL_DIR the loader accepts: the new checkpoint + the tokenizer files
    model_dir = tmp / "deploy"
    (model_dir / "distilbert-base-uncased").mkdir(parents=True)
    shutil.copy(out / "PREFIX_checkpoint.pth", model_dir / "PREFIX_checkpoint.pth")
    for f in ("vocab.txt", "config.json", "tokenizer_config.json"):
        shutil.copy(MODELS / "distilbert-base-uncased" / f, model_dir / "distilbert-base-uncased" / f)
    from ai_core.classifier.loader import SessionClassifier, ClassifierConfig
    cfg = ClassifierConfig.from_env({"MODEL_DIR": str(model_dir), "MODEL_CHECKPOINT": "PREFIX_checkpoint.pth"})
    clf = SessionClassifier.load(cfg)                            # the real loader: strict (7,768) head, section0-v1
    pred = clf.predict("cat /proc/cpuinfo grep name wc -l")
    assert set(pred.scores) == set(gt.LABELS)
    assert all(0.0 <= p <= 1.0 for p in pred.scores.values())
    assert clf.preprocessing_version == "section0-v1"


def test_checkpoint_has_the_loader_contract_shape(trained):
    _, _, out, _, _ = trained
    ckpt = torch.load(out / "PREFIX_checkpoint.pth", map_location="cpu", weights_only=False)
    assert tuple(ckpt["model_state_dict"]["classifier.weight"].shape) == (7, 768)
    assert not any(k.startswith("_orig_mod.") for k in ckpt["model_state_dict"])
    assert ckpt["labels"] == list(gt.LABELS) and ckpt["num_labels"] == 7
    assert ckpt["preprocessing_version"] == "section0-v1"
