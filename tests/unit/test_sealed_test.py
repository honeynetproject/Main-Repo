"""UNIT tests for the sealed TEST prefix sample tooling (scripts/prefix_gt/sealed_test.py, D-083/D-087/D-086 part 3)
and its two backward-compatible hooks in scripts/prefix_gt/gt.py.

Synthetic sessions only (no dataset, no attacker content); the real-data draw is checked in
tests/integration/test_sealed_test_real.py.
"""
import csv
import itertools
import json
from collections import Counter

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


# ---- sealing allowlist: anything but the prepare outputs in private/ is flagged before authorization -----------
@pytest.mark.parametrize("name", ["pass_a_output.jsonl", "pass_b_output.jsonl",    # what ai_adjudicate reads
                                  "pass_A.jsonl", "pass_B.jsonl",                  # the D-076 cli names
                                  "notes.txt"])                                    # anything else
def test_validate_flags_any_unexpected_private_file_before_authorization(small, tmp_path, name):
    out = tmp_path / "s"
    ST.prepare(out, small)
    (out / "private" / name).write_text("{}\n", encoding="utf-8")
    res = ST.validate(out, small)
    assert res["checks"]["sealing"] is False and name in res["problems"]["sealing"][0]


def test_validate_flags_final_gt_and_the_clean_preparation_still_passes(small, tmp_path):
    out = tmp_path / "s"
    ST.prepare(out, small)
    assert ST.validate(out, small)["checks"]["sealing"] is True
    assert sorted(p.name for p in (out / "private").iterdir()) == sorted(ST.PRIVATE_FILES)    # the allowlist
    (out / "private/final_gt").mkdir()
    res = ST.validate(out, small)
    assert res["checks"]["sealing"] is False and "final_gt" in res["problems"]["sealing"][0]


# ---- the selection at the full D-087 size, on synthetic sessions (routine runs never draw the real sample) -----
WORDS2 = ["".join(p) for p in itertools.product("abcdefghijklmnop", repeat=3)]     # digit-free: survive section0


D076_TEST = range(400, 460)                                                      # partition indices


def _cmds(verbs, arg):
    return " ; ".join(f"{v} {arg}" for v in verbs) + " ;"


def _full_ctx():
    """740 synthetic sessions: 200 train, 40 val, 500 TEST. TEST rows 400-459 of the partition are the 'D-076
    TEST' sessions; a D-076 VAL session shares the full text of TEST row `dup`. TEST strata: 3 Impact, 20 Other (6 of them
    in one campaign, to exercise the cap), 15 Harmless-only, 15 Harmless+attack, 25 long, 30 short, 60 unseen
    campaigns, plus ineligible sessions (ambiguous boundary, > 200 commands). Real D-087 parameters, no patching."""
    raw, labels = [], []
    w = iter(WORDS2)
    train_camps = [[next(w) for _ in range(6)] for _ in range(200)]
    for i in range(200):                                                   # train
        raw.append(_cmds(train_camps[i], "t" + WORDS2[i])); labels.append(("Discovery",))
    for i in range(40):                                                    # val
        raw.append(_cmds([next(w) for _ in range(6)], "v")); labels.append(("Discovery",))
    test0 = len(raw)
    cap_group = [next(w) for _ in range(6)]
    for j in range(500):                                                   # TEST
        lab = ("Discovery",)
        verbs = train_camps[j % 200]                                       # seen campaign by default
        if j < 3:
            lab = ("Execution", "Impact")
        elif j < 17:
            lab = ("Discovery", "Other")
        elif j < 23:
            lab, verbs = ("Discovery", "Other"), cap_group                 # one campaign, six sessions
        elif j < 38:
            lab = ("Harmless",)
        elif j < 53:
            lab = ("Discovery", "Harmless")
        if 60 <= j < 85:
            verbs = [next(w) for _ in range(30)]                           # long, unseen
        elif 85 <= j < 115:
            verbs = [next(w) for _ in range(1 + j % 3)]                    # short, unseen
        elif 115 <= j < 120:
            verbs = [next(w) for _ in range(5)]                            # unseen, medium
        raw.append(_cmds(verbs, "x" + WORDS2[j])); labels.append(lab)
    raw[test0 + 490] = "echo a;b ; uname x ;"                              # ambiguous boundary: ineligible
    raw[test0 + 491] = _cmds([next(w) for _ in range(201)], "z")           # > 200 commands: ineligible
    dup = test0 + 300
    raw[200] = raw[dup]                                                    # D-076 VAL text == TEST row dup
    ds = {"session_id": [str(5000 + i) for i in range(len(raw))], "raw": raw, "labels": labels}
    split = {"train": list(range(200)), "val": list(range(200, 240)), "test": list(range(test0, len(raw)))}
    d076 = [{"session_id": ds["session_id"][test0 + j], "split": "test"} for j in D076_TEST] + \
           [{"session_id": ds["session_id"][200], "split": "val"}]
    ctx = {"ds": ds, "split": split, "saved_labels_match": {"train": True, "val": True, "test": True}, "d076": d076,
           "d076_sha256": "0" * 64, "dataset_sha256": {"raw": "synthetic"}, "git_check": False}
    return ctx, {"test0": test0, "dup": dup, "cap_group": cap_group}


def test_full_size_draw_obeys_every_d083_d087_rule_on_synthetic_sessions():
    pytest.importorskip("numpy")
    assert ST.SEALED["per_split"] == 100                                   # the real parameters, not patched
    ctx, meta = _full_ctx()
    ds, t0 = ctx["ds"], meta["test0"]
    chosen = ST.draw(ctx)["chosen"]
    assert len(chosen) == 100 and set(chosen) <= set(ctx["split"]["test"])
    assert not set(chosen) & {t0 + j for j in D076_TEST}                   # D-076 TEST sessions
    assert meta["dup"] not in chosen                                       # full text of a D-076 session
    assert not {t0 + 490, t0 + 491} & set(chosen)                          # ineligible
    texts = [ST.full_text(ds, r) for r in chosen]
    assert len(set(texts)) == 100
    camp = [gt.campaign_key(gt.split_commands(ds["raw"][r])) for r in chosen]
    assert max(camp.count(c) for c in camp) <= ST.SEALED["campaign_cap"]
    assert camp.count(gt.campaign_key(meta["cap_group"])) <= 2
    labs = [set(ds["labels"][r]) for r in chosen]
    n = [len(gt.counted_positions(gt.split_commands(ds["raw"][r]))) for r in chosen]
    train = {gt.campaign_key(gt.split_commands(ds["raw"][r])) for r in ctx["split"]["train"]}
    q = ST.SEALED["quotas"]
    assert sum("Impact" in l for l in labs) == 3                           # all eligible Impact
    assert sum("Other" in l for l in labs) >= q["other"]
    assert sum(l == {"Harmless"} for l in labs) >= q["harmless_only"]
    assert sum("Harmless" in l and len(l) > 1 for l in labs) >= q["harmless_with_attack"]
    assert sum(x <= 4 for x in n) >= q["min_short_1_4"] and sum(x >= 26 for x in n) >= q["min_long_26_200"]
    assert sum(c not in train for c in camp) >= q["min_unseen_campaign"]
    assert ST.draw(ctx)["chosen"] == chosen                                # deterministic


def test_full_size_prepare_then_validate_passes_on_synthetic_sessions(tmp_path):
    pytest.importorskip("numpy")
    ctx, _ = _full_ctx()
    out = tmp_path / "sealed"
    summary = ST.prepare(out, ctx)
    assert summary["sessions"] == 100 and summary["work_items"] == 100
    res = ST.validate(out, ctx)
    assert res["checks"].pop("git") is None and all(res["checks"].values()), res["problems"]


def test_d088_single_campaign_rare_strata_give_exactly_the_cap_and_the_sample_stays_at_100():
    """D-088 (accepted shortfall) as implemented: when every Other / Harmless-only session sits in one campaign (the
    real pool's situation) and no Impact session is eligible, the draw takes exactly campaign_cap of each, reserves no
    slot for the missing quota, and fills the sample to 100 with the later strata and the label-combination
    round-robin. Quotas and cap are the real D-087 values."""
    pytest.importorskip("numpy")
    ctx, meta = _full_ctx()
    ds, t0 = ctx["ds"], meta["test0"]
    other_camp, harmless_camp = meta["cap_group"], WORDS2[-6:]           # WORDS2 tail is unused by _full_ctx
    for j in range(38):
        if j < 23:                                                       # 23 Other sessions, one campaign, no Impact
            ds["raw"][t0 + j], ds["labels"][t0 + j] = _cmds(other_camp, "o" + WORDS2[j]), ("Discovery", "Other")
        else:                                                            # 15 Harmless-only sessions, one campaign
            ds["raw"][t0 + j] = _cmds(harmless_camp, "h" + WORDS2[j])
    chosen = ST.draw(ctx)["chosen"]
    labs = [set(ds["labels"][r]) for r in chosen]
    cap = ST.SEALED["campaign_cap"]
    assert len(chosen) == ST.SEALED["per_split"] == 100
    assert sum("Impact" in l for l in labs) == 0
    assert sum("Other" in l for l in labs) == cap < ST.SEALED["quotas"]["other"]
    assert sum(l == {"Harmless"} for l in labs) == cap < ST.SEALED["quotas"]["harmless_only"]
    reasons = Counter(v[0].split(":")[0] for v in chosen.values())
    assert reasons["rare_label"] == cap and reasons["harmless_only"] == cap
    assert reasons["label_combination"] > 0                              # the unfilled slots went to the round-robin
