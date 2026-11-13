"""UNIT tests for the sealed TEST prefix sample tooling (scripts/prefix_gt/sealed_test.py, D-083/D-087/D-086 part 3)
and its two backward-compatible hooks in scripts/prefix_gt/gt.py.

Synthetic sessions only (no dataset, no attacker content); the real-data draw is checked in
tests/integration/test_sealed_test_real.py.
"""
import csv
import itertools
import json

import pytest

from scripts.prefix_gt import gt
from scripts.prefix_gt import sealed_test as ST

VERBS = ["uname", "ls", "cat", "free", "uptime", "w", "id", "whoami", "ps", "df", "top", "who", "last", "env", "pwd",
         "hostname", "nproc", "lscpu", "mount", "dmesg"]
WORDS = ["".join(p) for p in itertools.product("abcdefgh", repeat=3)]


def _session(i, long=False):
    cmds = [f"{VERBS[i % 20]} -a", f"{VERBS[(i * 7 + 3) % 20]} x", f"echo {WORDS[i]}"]
    if long:
        cmds += [f"echo {WORDS[i]}{WORDS[j]}" for j in range(30)]
    return " ; ".join(cmds) + " ;"


def _ctx(git_check=False):
    """60 sessions: rows 0-19 train, 20-29 val, 30-59 test. D-076 = TEST rows 30, 31 and VAL row 20, whose full text
    is made identical to TEST row 32, so 32 must be excluded by text."""
    raw, labels = [], []
    for i in range(60):
        raw.append(_session(i, long=(i % 9 == 0)))
        labels.append(["Harmless"] if i % 5 == 0 else ["Other", "Discovery"] if i % 7 == 0 else ["Discovery"])
    raw[20] = raw[32]
    ds = {"session_id": [str(1000 + i) for i in range(60)], "raw": raw, "labels": labels}
    split = {"train": list(range(20)), "val": list(range(20, 30)), "test": list(range(30, 60))}
    d076 = [{"session_id": "1030", "split": "test"}, {"session_id": "1031", "split": "test"},
            {"session_id": "1020", "split": "val"}]
    return {"ds": ds, "split": split, "saved_labels_match": {"train": True, "val": True, "test": True}, "d076": d076,
            "d076_sha256": "0" * 64, "dataset_sha256": {"raw": "synthetic"}, "git_check": git_check}


@pytest.fixture
def small(monkeypatch):
    pytest.importorskip("numpy")                     # sampling uses numpy; the stdlib-only .venv skips
    monkeypatch.setitem(ST.SEALED, "per_split", 10)
    monkeypatch.setitem(ST.SEALED, "quotas", {"impact": "all eligible", "other": 2, "harmless_only": 2,
                                              "harmless_with_attack": 1, "min_short_1_4": 2, "min_long_26_200": 1,
                                              "min_unseen_campaign": 1})
    return _ctx()


# ---- the approved parameters (D-083 as amended by D-087) -------------------------------------------------------
def test_sealed_parameters_are_the_approved_ones():
    assert ST.SEALED["split"] == "test" and ST.SEALED["seed"] == 20261113 and ST.SEALED["per_split"] == 100
    assert ST.SEALED["key_prefix"] == "S" and ST.SEALED["campaign_cap"] == 2
    assert ST.SEALED["quotas"] == {"impact": "all eligible", "other": 13, "harmless_only": 10, "harmless_with_attack": 10,
                                   "min_short_1_4": 13, "min_long_26_200": 13, "min_unseen_campaign": 17}
    assert ST.SEALED_ANNOTATION_AUTHORIZED is False
    assert not any("phase 10 sample" in e.lower() for e in ST.SEALED["exclusions"])      # D-087 dropped it


@pytest.mark.skipif(not ST.GUIDELINE_SOURCE.is_file(), reason="guideline v1.1 absent")
def test_guideline_pin_is_v1_1():
    assert gt.sha256_file(ST.GUIDELINE_SOURCE) == ST.GUIDELINE_SHA256


# ---- gt.py hooks stay backward compatible ----------------------------------------------------------------------
def test_assign_keys_default_prefix_unchanged_and_sealed_prefix():
    pytest.importorskip("numpy")
    k = gt.assign_keys([5, 3, 9], 7)
    assert sorted(k.values()) == ["K001", "K002", "K003"]
    s = gt.assign_keys([5, 3, 9], 7, prefix="S")
    assert {r: v[1:] for r, v in s.items()} == {r: v[1:] for r, v in k.items()} and all(v.startswith("S") for v in s.values())


def test_select_sessions_default_quotas_equal_explicit_d076_quotas():
    pytest.importorskip("numpy")
    c = _ctx()
    rows = c["split"]["test"]
    a = gt.select_sessions(c["ds"], rows, set(), 11, 8)
    b = gt.select_sessions(c["ds"], rows, set(), 11, 8, quotas=gt.SAMPLING["quotas"])
    assert a == b


# ---- draw / prepare / validate --------------------------------------------------------------------------------
def test_draw_is_test_only_excludes_d076_sessions_and_texts_and_is_deterministic(small):
    d1, d2 = ST.draw(small), ST.draw(small)
    assert d1["chosen"] == d2["chosen"]
    chosen = set(d1["chosen"])
    assert chosen <= set(small["split"]["test"])
    assert not chosen & {30, 31}                     # D-076 TEST sessions
    assert 32 not in chosen                          # same full text as D-076 VAL session 20
    assert len(chosen) == 10


def test_draw_refuses_a_split_that_does_not_match_the_saved_labels(small):
    small["saved_labels_match"]["test"] = False
    with pytest.raises(SystemExit):
        ST.draw(small)


def test_prepare_then_validate_passes(small, tmp_path):
    out = tmp_path / "sealed"
    summary = ST.prepare(out, small)
    assert summary["sessions"] == 10
    for f in ST.COMMITTED + ["manifest.json"]:
        assert (out / f).is_file()
    km = json.loads((out / "private/key_map.json").read_text())
    assert km and all(k.startswith("S") for k in km) and all(v["split"] == "test" for v in km.values())
    m = json.loads((out / "manifest.json").read_text())
    assert m["annotation_authorized"] is False and m["annotation_passes_started"] is False
    assert m["model_predictions_used"] is False and m["decisions"] == ["D-083", "D-087"]
    res = ST.validate(out, small)
    assert res["checks"].pop("git") is None          # not a git working tree here
    assert all(res["checks"].values()), res["problems"]


def test_prepare_refuses_to_overwrite_a_prepared_sample(small, tmp_path):
    ST.prepare(tmp_path / "s", small)
    with pytest.raises(SystemExit):
        ST.prepare(tmp_path / "s", small)


def test_validate_detects_a_changed_sample(small, tmp_path):
    out = tmp_path / "s"
    ST.prepare(out, small)
    rows = list(csv.DictReader(open(out / "sessions.csv", encoding="utf-8")))
    rows[0]["selection_reason"] = "hand_picked"
    with open(out / "sessions.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    res = ST.validate(out, small)
    assert res["checks"]["sample"] is False and res["checks"]["manifest"] is False


def test_validate_flags_annotation_outputs_before_authorization(small, tmp_path):
    out = tmp_path / "s"
    ST.prepare(out, small)
    (out / "private/final_gt").mkdir()
    assert ST.validate(out, small)["checks"]["sealing"] is False


def test_committed_files_carry_no_raw_commands(small, tmp_path):
    out = tmp_path / "s"
    ST.prepare(out, small)
    committed = "".join((out / f).read_text(encoding="utf-8") for f in ST.COMMITTED if f != gt.GUIDELINE_FILE)
    assert "echo " not in committed and "uname -a" not in committed
