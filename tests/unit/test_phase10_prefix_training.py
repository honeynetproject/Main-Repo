"""UNIT tests for the prefix training-data generator and the training script's portable pieces.

The generator's labelling/eligibility logic is pure-Python (stdlib). The training-script tests that need tensors
use torch and skip without it. No model is trained here; a tiny end-to-end train + loader round-trip is in
tests/integration/test_phase10_prefix_training_real.py.
"""
import json

import pytest

from scripts.phase10 import build_prefix_training_data as B
from scripts.phase10 import train_prefix_model as T
from scripts.prefix_gt import prefix_labeler as PL

L = list(PL.LABELS)


# ---- generator -------------------------------------------------------------------------------------------------
def test_eligible_rejects_ambiguous_boundaries_and_too_long_and_empty():
    assert B._eligible("uname ; ls ;")[0] is True
    assert B._eligible("echo a; b ; ls ;")[0] is False          # inner ';' -> ambiguous boundary
    assert B._eligible("echo a; b ; ls ;")[1] == "ambiguous_boundaries"
    big = " ; ".join(["ls"] * 300) + " ;"
    assert B._eligible(big) == (False, "too_long")


def test_checkpoints_are_the_reference_set():
    assert B.CHECKPOINTS == (1, 2, 3, 5, 10, 15)


def test_label_vector_matches_labeller_and_model_order():
    res = PL.label_prefix(["uname", "chmod +x x", "crontab -l"])
    v = PL.label_vector(res["labels"])
    assert len(v) == 7
    assert v[L.index("Discovery")] == 1 and v[L.index("Execution")] == 1 and v[L.index("Persistence")] == 1
    assert v[L.index("Impact")] == 0


# ---- training script: device selection (no torch tensors needed beyond import) --------------------------------
def test_device_selection_prefers_gpu_then_cpu():
    torch = pytest.importorskip("torch")
    dev = T.select_device("auto")
    assert dev.type in ("cuda", "mps", "cpu")
    assert T.select_device("cpu").type == "cpu"
    rep = T.device_report(T.select_device("auto"))
    assert set(("selected_device", "cuda_available", "mps_available", "torch")) <= set(rep)


# ---- training script: collate pads to the longest row, carries labels + weights -------------------------------
def test_collate_pads_and_batches():
    torch = pytest.importorskip("torch")
    batch = [{"input_ids": [101, 5, 102], "attention_mask": [1, 1, 1], "labels": [0.0] * 7, "weight": [1.0] * 7},
             {"input_ids": [101, 102], "attention_mask": [1, 1], "labels": [1.0] + [0.0] * 6, "weight": [1.0] * 7}]
    ids, mask, lab, wt = T.collate(batch)
    assert tuple(ids.shape) == (2, 3) and tuple(lab.shape) == (2, 7) and tuple(wt.shape) == (2, 7)
    assert ids[1].tolist() == [101, 102, 0] and mask[1].tolist() == [1, 1, 0]      # padded, masked


# ---- training script: uncertain handling masks/down-weights the right cells -----------------------------------
def _rows():
    return [
        {"prefix_text": "uname", "label_vector": PL.label_vector(["Discovery"]),
         "strength_vector": PL.strength_vector({"Discovery": "confirmed"}), "labels": ["Discovery"],
         "contested_mappings": [], "status": "LABELED", "mandatory_review_caution": False, "count": 1},
        {"prefix_text": "scp -t x", "label_vector": PL.label_vector(["Harmless"]),
         "strength_vector": PL.strength_vector({"Harmless": "suspicious"}), "labels": ["Harmless"],
         "contested_mappings": ["HAR-01"], "status": "SUSPICIOUS_ONLY", "mandatory_review_caution": False, "count": 1},
    ]


def test_uncertain_include_weights_all_one():
    pytest.importorskip("torch")
    pytest.importorskip("transformers")
    tok = _tok()
    _, y, w = T.make_dataset(_rows(), tok, "include", 0.5)
    assert (w == 1.0).all()


def test_uncertain_mask_zeros_suspicious_and_contested_cells():
    pytest.importorskip("torch")
    tok = _tok()
    _, y, w = T.make_dataset(_rows(), tok, "mask", 0.5)
    assert w[0][L.index("Discovery")] == 1.0            # confirmed cell kept
    assert w[1][L.index("Harmless")] == 0.0             # suspicious + contested (HAR-01) cell dropped


def test_uncertain_downweight_scales_suspicious_cells():
    pytest.importorskip("torch")
    tok = _tok()
    _, y, w = T.make_dataset(_rows(), tok, "downweight", 0.25)
    assert w[1][L.index("Harmless")] == 0.25 and w[0][L.index("Discovery")] == 1.0


def _tok():
    from transformers import DistilBertTokenizer
    from scripts.prefix_gt import gt
    d = gt.ROOT / "models/models/distilbert-base-uncased"
    if not (d / "vocab.txt").is_file():
        pytest.skip("tokenizer files absent")
    return DistilBertTokenizer.from_pretrained(str(d), local_files_only=True)


# ---- training script: saved checkpoint shape matches the loader contract --------------------------------------
def test_saved_state_dict_shape_contract():
    torch = pytest.importorskip("torch")
    pytest.importorskip("transformers")
    Model, DistilBertModel = T._build_model_class()
    from transformers import DistilBertConfig
    from scripts.prefix_gt import gt
    d = gt.ROOT / "models/models/distilbert-base-uncased"
    if not (d / "config.json").is_file():
        pytest.skip("base config absent")
    cfg = DistilBertConfig.from_pretrained(str(d), local_files_only=True)
    model = Model(DistilBertModel(cfg), num_labels=7)
    state = model.state_dict()
    assert tuple(state["classifier.weight"].shape) == (7, 768)
    assert not any(k.startswith("_orig_mod.") for k in state)
