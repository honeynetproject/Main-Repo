"""REAL-DATA checks of the committed prefix ground-truth preparation (scripts/prefix_gt/).

They read the dataset under models/data (git-ignored, read-only) and SKIP when it is absent; a skip is not a pass.
No annotation is produced or read: the preparation stage only. Needs pyarrow, numpy and scikit-learn (.venv-ml).
"""
import argparse
import json
from collections import Counter
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
RAW = ROOT / "models/data/raw/ssh_attacks.parquet"
pytestmark = pytest.mark.skipif(not RAW.exists(), reason="dataset models/data/raw/ssh_attacks.parquet absent")

pytest.importorskip("pyarrow")
pytest.importorskip("numpy")
pytest.importorskip("sklearn")

from scripts.prefix_gt import cli, gt  # noqa: E402


@pytest.fixture(scope="module")
def data():
    ds = gt.load_dataset()
    return ds, gt.reconstruct_split(len(ds["raw"]))


def test_every_ambiguous_boundary_session_is_outside_the_primary_sample(data):
    ds, split = data
    sessions = gt.read_csv(gt.OUT / "sessions.csv")
    primary = {s["session_id"] for s in sessions}
    ambiguous = {name: [r for r in split[name] if "ambiguous_boundaries" in gt.exclusion_reasons(ds, r)]
                 for name in ("val", "test")}
    assert {n: len(v) for n, v in ambiguous.items()} == {"val": 30, "test": 43}
    assert not primary & {ds["session_id"][r] for v in ambiguous.values() for r in v}
    impact_amb = sorted((ds["session_id"][r], n) for n, v in ambiguous.items() for r in v if "Impact" in ds["labels"][r])
    assert impact_amb == sorted([("11383", "val"), ("194111", "val"), ("217558", "test")])
    sup = gt.read_csv(gt.OUT / "supplementary_sessions.csv")
    assert sorted((s["session_id"], s["split"]) for s in sup) == impact_amb
    key_map = json.loads((gt.PRIVATE / "key_map.json").read_text())
    assert not {s for s, _ in impact_amb} & {v["session_id"] for v in key_map.values()}


def test_primary_sample_counts_and_impact_support_recomputed_from_the_dataset(data):
    ds, split = data
    row_of = {s: i for i, s in enumerate(ds["session_id"])}
    split_of = {r: n for n, rows in split.items() for r in rows}
    sessions = gt.read_csv(gt.OUT / "sessions.csv")
    assert Counter(split_of[row_of[s["session_id"]]] for s in sessions) == {"val": 60, "test": 60}
    assert all(split_of[row_of[s["session_id"]]] == s["split"] for s in sessions)
    impact = Counter(s["split"] for s in sessions if "Impact" in ds["labels"][row_of[s["session_id"]]])
    assert dict(impact) == {"val": 5, "test": 1}
    eligible_impact = Counter(n for n in ("val", "test") for r in split[n]
                              if "Impact" in ds["labels"][r] and gt.eligible(ds, r)[0])
    assert eligible_impact == impact                                           # every eligible Impact session taken


def test_validate_prep_passes_on_the_committed_preparation(capsys):
    cli.cmd_validate_prep(argparse.Namespace(out_dir=None))                    # raises SystemExit(1) on any failure
    out = json.loads(capsys.readouterr().out)
    assert all(out["checks"].values()) and out["counts"]["ambiguous_boundary_sessions_in_primary"] == 0
    assert out["counts"]["impact"] == {"val": 5, "test": 1}
