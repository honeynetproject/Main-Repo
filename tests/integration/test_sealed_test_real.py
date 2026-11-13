"""REAL check of the sealed TEST sample selection (D-083 as amended by D-087) on the actual dataset.

Runs only the deterministic draw: no files are written, so no raw command text leaves the git-ignored private/
folders (D-077). The prepare/validate round trip is unit-tested on synthetic sessions (tests/unit/test_sealed_test.py).
SKIPS without the dataset, the saved split labels or the D-076 session list.
"""
from collections import Counter

import pytest

pytest.importorskip("numpy")
pytest.importorskip("pyarrow")

from scripts.prefix_gt import gt  # noqa: E402
from scripts.prefix_gt import sealed_test as ST  # noqa: E402

HAVE = (gt.DATA / "raw/ssh_attacks.parquet").is_file() and (gt.DATA / "processed/test_labels.npy").is_file() \
    and ST.D076_SESSIONS.is_file()
pytestmark = pytest.mark.skipif(not HAVE, reason="dataset, saved split labels or D-076 session list absent")


@pytest.fixture(scope="module")
def drawn():
    ctx = ST.load_context()
    return ctx, ST.draw(ctx)


def test_split_reconstruction_matches_the_saved_labels(drawn):
    ctx, _ = drawn
    assert ctx["saved_labels_match"] == {"train": True, "val": True, "test": True}


def test_sealed_draw_obeys_every_d083_d087_rule(drawn):
    ctx, d = drawn
    ds, chosen = ctx["ds"], d["chosen"]
    assert len(chosen) == ST.SEALED["per_split"] == 100
    assert set(chosen) <= set(int(r) for r in ctx["split"]["test"])
    assert not set(chosen) & d["d076_test_rows"] and len(d["d076_test_rows"]) == 60
    texts = [ST.full_text(ds, r) for r in chosen]
    assert not set(texts) & d["d076_texts"] and len(set(texts)) == len(texts)
    assert all(gt.eligible(ds, r)[0] for r in chosen)
    camp = Counter(gt.campaign_key(gt.split_commands(ds["raw"][r])) for r in chosen)
    assert max(camp.values()) <= ST.SEALED["campaign_cap"]


def test_rare_strata_are_populated_which_the_d083_exclusion_had_made_impossible(drawn):
    ctx, d = drawn
    ds, chosen = ctx["ds"], d["chosen"]
    labels = [set(ds["labels"][r]) for r in chosen]
    assert sum("Other" in l for l in labels) > 0 and sum("Harmless" in l for l in labels) > 0
    unseen = sum(gt.campaign_key(gt.split_commands(ds["raw"][r])) not in d["train_camps"] for r in chosen)
    assert unseen > 0


def test_sealed_draw_is_deterministic(drawn):
    ctx, d = drawn
    assert ST.draw(ctx)["chosen"] == d["chosen"]
