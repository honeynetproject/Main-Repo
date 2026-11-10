"""Phase 10 REAL-ARTIFACT integration tests: the real dataset, the real split files, the real model
through the Phase 9 ClassifierRouter, and consistency between the committed evidence and the record
files in reports/phase10/ (git-ignored; those checks skip, with a reason, when the evaluation has not
been run on this machine)."""
import json
import random
from pathlib import Path

import pytest

np = pytest.importorskip("numpy")
pytest.importorskip("sklearn")
pq = pytest.importorskip("pyarrow.parquet")

from ai_core.classifier import LABELS  # noqa: E402
from ai_core.sessions.fullsession import build_full_session  # noqa: E402
from scripts.phase10 import prefix_eval as P  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "models/data"
CFG = P.load_config(ROOT / "scripts/phase10/config.json")
REPORTS = ROOT / "reports/phase10"
EVIDENCE = ROOT / "docs/phases/evidence/phase10_evaluation.json"

pytestmark = pytest.mark.skipif(not (DATA / "raw/ssh_attacks.parquet").is_file(),
                                reason=f"dataset not found under {DATA}")


@pytest.fixture(scope="module")
def ds():
    raw = pq.read_table(DATA / "raw/ssh_attacks.parquet", columns=["session_id", "full_session", "Set_Fingerprint"]).to_pydict()
    dec = pq.read_table(DATA / "processed/ssh_attacks_decoded.parquet", columns=["full_session"]).column(0).to_pylist()
    return {"session_id": [str(s) for s in raw["session_id"]], "raw": raw["full_session"],
            "labels": P.label_matrix(raw["Set_Fingerprint"]), "training_text": [" ".join(t) for t in dec]}


@pytest.fixture(scope="module")
def split(ds):
    return P.reconstruct_split(len(ds["raw"]), CFG["split"])


# ---- split and leakage ---------------------------------------------------------------------------------
def test_split_is_the_training_split_and_has_no_session_overlap(ds, split):
    assert P.verify_split_against_saved_labels(split, ds["labels"], DATA / "processed") == {"train": True, "val": True, "test": True}
    P.assert_disjoint(split, session_ids=ds["session_id"])
    assert len(set(ds["session_id"])) == len(ds["session_id"])          # one row per original session
    from scripts.phase8._testdata import test_indices
    assert (np.sort(split["test"]) == np.sort(test_indices())).all()   # same TEST split as the Phase 8 evidence


def test_sample_is_deterministic_inside_its_split_and_keeps_all_rare_label_sessions(ds, split):
    seq = {int(r): P.sequence_key(P.command_name_sequence(P.split_commands(ds["raw"][r]))) for r in split["val"]}
    train_seqs = {P.sequence_key(P.command_name_sequence(P.split_commands(ds["raw"][r]))) for r in split["train"][:20000]}
    a = P.select_sample(split["val"], seq, ds["labels"], train_seqs, CFG["sample"])
    b = P.select_sample(split["val"], seq, ds["labels"], train_seqs, CFG["sample"])
    assert a == b and set(a) <= set(split["val"].tolist())
    for lab in CFG["sample"]["rare_labels"]:
        li = LABELS.index(lab)
        assert {int(r) for r in split["val"] if ds["labels"][r, li]} <= set(a)


# ---- preprocessing parity --------------------------------------------------------------------------------
def test_prefixes_use_the_exact_training_preprocessing(ds, split):
    rows = random.Random(11).sample(sorted(split["val"].tolist()), 300)
    for r in rows:
        recs = {x.prefix: x for x in P.build_prefix_records(r, ds["session_id"][r], "val", ds["raw"][r], CFG["prefix_lengths"])}
        assert recs[P.FULL].text == ds["training_text"][r]
        cmds = P.split_commands(ds["raw"][r])
        for k, x in recs.items():
            if k == P.FULL:
                continue
            assert x.text == build_full_session(P.prefix_commands(cmds, k))
            assert ds["training_text"][r].startswith(x.text)


# ---- the real model through the deployed interface ----------------------------------------------------
@pytest.fixture(scope="module")
def router():
    pytest.importorskip("torch")
    if not (ROOT / CFG["model"]["dir"] / "RESCUED_checkpoint.pth").is_file():
        pytest.skip("model artifacts not found")
    from ai_core.classifier import ClassifierRouter
    r = ClassifierRouter(env={"MODEL_DIR": str(ROOT / CFG["model"]["dir"]), "MODEL_SHA256": CFG["model"]["sha256"]})
    assert r.health().mode == "distilbert"
    return r


def _md(rec):
    from ai_core.classifier import ClassificationMetadata
    return ClassificationMetadata(rec.n_commands_prefix, "section0-v1")


def test_real_prefixes_classify_with_seven_scores_and_reproduce_without_cache(ds, split, router):
    rows = sorted(split["val"].tolist())[:6]
    recs = [x for r in rows for x in P.build_prefix_records(r, ds["session_id"][r], "val", ds["raw"][r], CFG["prefix_lengths"])]
    first = P.classify_records(recs, router, _md, cache=None)
    again = P.classify_records(recs, router, _md, cache=None)
    assert len(first) == len(recs) and all(x["status"] == "ok" for x in first)
    for a, b in zip(first, again):
        assert len(a["scores"]) == 7 and a["predicted_labels"] == [l for l, s in zip(LABELS, a["scores"]) if s >= 0.5]
        assert max(abs(x - y) for x, y in zip(a["scores"], b["scores"])) < 1e-6 and a["predicted_labels"] == b["predicted_labels"]


def test_truncated_prefix_gets_exactly_the_full_session_prediction(ds, split, router):
    found = 0
    for r in sorted(split["val"].tolist())[:400]:
        recs = {x.prefix: x for x in P.build_prefix_records(r, ds["session_id"][r], "val", ds["raw"][r], [15])}
        if 15 not in recs or recs[15].equals_full_text:
            continue
        rows = P.classify_records([recs[15], recs[P.FULL]], router, _md)
        if rows[0]["input_truncated"]:
            assert max(abs(x - y) for x, y in zip(rows[0]["scores"], rows[1]["scores"])) < 1e-6
            found += 1
            if found >= 3:
                break
    assert found >= 1


# ---- evidence <-> record files (reproducibility and consistency) ----------------------------------------
def _need_results():
    if not (REPORTS / "records_val.jsonl").is_file() or not EVIDENCE.is_file():
        pytest.skip("Phase 10 evaluation outputs not present on this machine (run scripts/phase10/run_eval.py)")


def _read(path):
    return [json.loads(l) for l in open(path, encoding="utf-8") if l.strip()]


def test_record_files_carry_no_session_text_and_match_their_meta():
    _need_results()
    import hashlib
    for split_name in ("val", "test"):
        p = REPORTS / f"records_{split_name}.jsonl"
        if not p.is_file():
            continue
        meta = json.loads((REPORTS / f"meta_{split_name}.json").read_text())
        assert hashlib.sha256(p.read_bytes()).hexdigest() == meta["records_sha256"]
        assert meta["limit"] == 0, "evidence must come from a full (non-smoke) run"
        rows = _read(p)
        assert rows and all("text" not in r for r in rows)
        assert len(rows) == meta["records"]


def test_stored_fingerprints_are_reproduced_by_a_fresh_build(ds):
    _need_results()
    rows = _read(REPORTS / "records_val.jsonl")
    by_row = {}
    for r in rows:
        by_row.setdefault(r["row"], {})[str(r["prefix"])] = r["text_fingerprint"]
    for row in sorted(by_row)[:200]:
        fresh = {str(x.prefix): x.text_fingerprint for x in
                 P.build_prefix_records(row, ds["session_id"][row], "val", ds["raw"][row], CFG["prefix_lengths"])}
        assert fresh == by_row[row]


def test_evidence_agrees_with_a_recomputation_from_the_record_files():
    _need_results()
    ev = json.loads(EVIDENCE.read_text())
    assert ev["config_hash"] == P.config_hash(CFG)
    assert ev["ground_truth"]["prefix_level_labels_available"] is False
    sess = {s["row"]: s for s in _read(REPORTS / "sessions_val.jsonl")}
    by_row = {}
    for r in _read(REPORTS / "records_val.jsonl"):
        by_row.setdefault(r["row"], {})[str(r["prefix"])] = r
    k = "5"
    pairs = [(by_row[r][k], by_row[r]["full"]) for r in sorted(sess)
             if k in by_row[r] and sess[r]["n_commands"] > 5 and P.is_model_result(by_row[r][k]) and P.is_model_result(by_row[r]["full"])]
    w = P.campaign_weights([sess[a["row"]]["sequence_key"] for a, _ in pairs])
    same = np.array([a["predicted_labels"] == b["predicted_labels"] for a, b in pairs])
    recomputed = float((w * same).sum() / w.sum())
    assert recomputed == pytest.approx(ev["val"]["stability"]["5"]["campaign_weighted_all_sample"]["exact_set_agreement"], abs=1e-12)
    lat = json.loads((ROOT / "docs/phases/evidence/phase10_latency.json").read_text())
    p95 = {int(x): v["router_end_to_end_ms"]["p95"] for x, v in lat["warm"].items() if x != "full"}
    stab = {int(x): v["campaign_weighted_all_sample"] for x, v in ev["val"]["stability"].items()}
    assert P.apply_selection_rule(stab, p95, CFG["selection_rule"])["outcome"] == ev["selection"]["outcome"]


def test_stability_sections_never_report_accuracy_metrics():
    _need_results()
    ev = json.loads(EVIDENCE.read_text())
    for split_name in ("val", "test"):
        if split_name not in ev:
            continue
        for k, sec in ev[split_name]["stability"].items():
            s = json.dumps(sec)
            assert '"precision"' not in s and '"recall"' not in s and '"f1"' not in s
            assert sec["campaign_weighted_all_sample"]["metric_kind"] == "prefix_full_session_agreement"
