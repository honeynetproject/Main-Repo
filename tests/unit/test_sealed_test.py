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

REAL_GATE = ST.SEALED_ANNOTATION_AUTHORIZED          # the committed value, captured before any test patches it


@pytest.fixture(autouse=True)
def _gate_closed_by_default(monkeypatch):
    """Synthetic sets model the state before authorization; tests that need the open gate open it themselves."""
    monkeypatch.setattr(ST, "SEALED_ANNOTATION_AUTHORIZED", False)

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
    assert REAL_GATE is True                                   # opened by D-093 (2026-11-14)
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


# ---- authorization transition (D-083): code gate + one-time record bound to the prepared sample ----------------
@pytest.fixture
def decisions(monkeypatch, tmp_path):
    p = tmp_path / "DECISIONS.md"
    p.write_text("| ID | Old | New |\n|---|---|---|\n| D-999 (test: annotation authorized) | - | - |\n", encoding="utf-8")
    monkeypatch.setattr(ST, "DECISIONS_FILE", p)
    return p


@pytest.fixture
def prepared(small, decisions, tmp_path):
    out = tmp_path / "sealed"
    ST.prepare(out, small)
    return out


def _open_gate_and_authorize(monkeypatch, out, decision="D-999"):
    monkeypatch.setattr(ST, "SEALED_ANNOTATION_AUTHORIZED", True)
    return ST.authorize(out, decision, "test owner", "2026-11-14", git_check=False)


def _all_ok(res):
    checks = dict(res["checks"])
    assert checks.pop("git") is None                  # not a git working tree here
    return all(checks.values())


def _write_passes(out, which=("pass_a_output.jsonl", "pass_b_output.jsonl")):
    for f in which:
        (out / "private" / f).write_text("{}\n", encoding="utf-8")


def _write_final_gt(out):
    from scripts.prefix_gt import ai_adjudicate as AJ
    (out / "private/final_gt").mkdir()
    for f in AJ.OUT_FILES:
        (out / "private/final_gt" / f).write_text("x\n", encoding="utf-8")


def test_unauthorized_state_validates_and_cannot_be_authorized_with_the_gate_closed(prepared, small):
    res = ST.validate(prepared, small)
    assert _all_ok(res), res["problems"]
    assert res["annotation"] == {"code_gate_open": False, "authorization_record_present": False, "authorized": False,
                                 "pass_outputs_present": [], "final_gt_present": False}
    with pytest.raises(SystemExit, match="code gate is closed"):
        ST.authorize(prepared, "D-999", "test owner", "2026-11-14", git_check=False)
    assert not (prepared / ST.AUTHORIZATION_FILE).exists()


def test_the_gate_alone_is_not_authorization(prepared, small, monkeypatch):
    monkeypatch.setattr(ST, "SEALED_ANNOTATION_AUTHORIZED", True)
    res = ST.validate(prepared, small)
    assert res["checks"]["authorization"] is False and "no authorization record" in res["problems"]["authorization"][0]
    assert res["checks"]["manifest"] is True                        # the preparation record itself is still fine
    _write_passes(prepared)
    res = ST.validate(prepared, small)
    assert res["checks"]["sealing"] is False and "not authorized" in res["problems"]["sealing"][0]


def test_a_record_with_the_gate_closed_is_inconsistent(prepared, small, monkeypatch):
    _open_gate_and_authorize(monkeypatch, prepared)
    monkeypatch.setattr(ST, "SEALED_ANNOTATION_AUTHORIZED", False)
    res = ST.validate(prepared, small)
    assert res["checks"]["authorization"] is False and "SEALED_ANNOTATION_AUTHORIZED is False" in res["problems"]["authorization"][0]


def test_authorized_state_validates_including_the_unchanged_manifest(prepared, small, monkeypatch):
    """The regression the transition fixes: flipping the gate used to fail the manifest check."""
    before = gt.sha256_file(prepared / "manifest.json")
    rec = _open_gate_and_authorize(monkeypatch, prepared)
    assert gt.sha256_file(prepared / "manifest.json") == before == rec["manifest_sha256"]   # never rewritten
    m = json.loads((prepared / "manifest.json").read_text())
    assert m["annotation_authorized"] is False                      # still the preparation record
    assert rec["committed_files_sha256"] == m["committed_files_sha256"]
    assert rec["private_files_sha256"] == m["private_files_sha256"] and rec["decision_id"] == "D-999"
    res = ST.validate(prepared, small)
    assert _all_ok(res), res["problems"]
    assert res["annotation"]["authorized"] is True and res["checks"]["manifest"] is True


def test_authorized_passes_and_adjudicator_outputs_validate(prepared, small, monkeypatch):
    _open_gate_and_authorize(monkeypatch, prepared)
    _write_passes(prepared)
    _write_final_gt(prepared)
    res = ST.validate(prepared, small)
    assert _all_ok(res), res["problems"]
    assert res["annotation"]["pass_outputs_present"] == ["pass_a_output.jsonl", "pass_b_output.jsonl"]
    assert res["annotation"]["final_gt_present"] is True


def test_incomplete_annotation_is_flagged(prepared, small, monkeypatch):
    _open_gate_and_authorize(monkeypatch, prepared)
    _write_passes(prepared, ["pass_a_output.jsonl"])
    _write_final_gt(prepared)
    res = ST.validate(prepared, small)
    assert res["checks"]["sealing"] is False and "incomplete annotation" in res["problems"]["sealing"][0]


@pytest.mark.parametrize("tamper", ["stray_private_file", "stray_final_gt_file", "symlinked_pass", "final_gt_is_a_file"])
def test_files_outside_the_authorized_workflow_are_flagged(prepared, small, monkeypatch, tmp_path, tamper):
    import os
    _open_gate_and_authorize(monkeypatch, prepared)
    priv = prepared / "private"
    if tamper == "stray_private_file":
        _write_passes(prepared)
        (priv / "notes.txt").write_text("x", encoding="utf-8")
    elif tamper == "stray_final_gt_file":
        _write_passes(prepared)
        _write_final_gt(prepared)
        (priv / "final_gt/extra.jsonl").write_text("x", encoding="utf-8")
    elif tamper == "symlinked_pass":
        (tmp_path / "elsewhere.jsonl").write_text("{}\n", encoding="utf-8")
        os.symlink(tmp_path / "elsewhere.jsonl", priv / "pass_a_output.jsonl")
    else:
        (priv / "final_gt").write_text("x", encoding="utf-8")
    assert ST.validate(prepared, small)["checks"]["sealing"] is False


@pytest.mark.parametrize("case", ["record_exists", "pass_before_authorization", "tampered_committed_file",
                                  "tampered_private_file", "manifest_flag_changed", "decision_not_recorded",
                                  "bad_date"])
def test_authorize_refuses_and_writes_nothing(prepared, monkeypatch, case):
    monkeypatch.setattr(ST, "SEALED_ANNOTATION_AUTHORIZED", True)
    kw = {"decision_id": "D-999", "date": "2026-11-14"}
    if case == "record_exists":
        ST.authorize(prepared, "D-999", "test owner", "2026-11-14", git_check=False)
        before = (prepared / ST.AUTHORIZATION_FILE).read_bytes()
    elif case == "pass_before_authorization":
        _write_passes(prepared, ["pass_a_output.jsonl"])
    elif case == "tampered_committed_file":
        with open(prepared / "sessions.csv", "a", encoding="utf-8") as f:
            f.write("\n")
    elif case == "tampered_private_file":
        with open(prepared / "private/payloads.jsonl", "a", encoding="utf-8") as f:
            f.write("\n")
    elif case == "manifest_flag_changed":
        m = json.loads((prepared / "manifest.json").read_text())
        m["annotation_authorized"] = True
        (prepared / "manifest.json").write_text(json.dumps(m), encoding="utf-8")
    elif case == "decision_not_recorded":
        kw["decision_id"] = "D-998"
    else:
        kw["date"] = "14/11/2026"
    with pytest.raises(SystemExit):
        ST.authorize(prepared, kw["decision_id"], "test owner", kw["date"], git_check=False)
    if case == "record_exists":
        assert (prepared / ST.AUTHORIZATION_FILE).read_bytes() == before        # never replaced
    else:
        assert not (prepared / ST.AUTHORIZATION_FILE).exists()


def test_authorize_requires_a_committed_sample_by_default(prepared, monkeypatch):
    monkeypatch.setattr(ST, "SEALED_ANNOTATION_AUTHORIZED", True)
    with pytest.raises(SystemExit, match="outside the repository"):
        ST.authorize(prepared, "D-999", "test owner", "2026-11-14")              # git_check=True
    assert not (prepared / ST.AUTHORIZATION_FILE).exists()


@pytest.mark.parametrize("tamper", ["record_field", "manifest", "committed_file", "private_file", "decision_removed"])
def test_tampering_after_authorization_revokes_it(prepared, small, decisions, monkeypatch, tamper):
    _open_gate_and_authorize(monkeypatch, prepared)
    _write_passes(prepared)
    if tamper == "record_field":
        r = json.loads((prepared / ST.AUTHORIZATION_FILE).read_text())
        r["private_files_sha256"]["work_items.jsonl"] = "0" * 64
        (prepared / ST.AUTHORIZATION_FILE).write_text(json.dumps(r), encoding="utf-8")
    elif tamper == "manifest":
        (prepared / "manifest.json").write_text((prepared / "manifest.json").read_text() + " ", encoding="utf-8")
    elif tamper == "committed_file":
        with open(prepared / "prefixes.csv", "a", encoding="utf-8") as f:
            f.write("\n")
    elif tamper == "private_file":
        with open(prepared / "private/work_items.jsonl", "a", encoding="utf-8") as f:
            f.write("\n")
    else:
        decisions.write_text("no decisions here\n", encoding="utf-8")
    assert ST.authorization_problems(prepared)
    res = ST.validate(prepared, small)
    assert res["checks"]["authorization"] is False and res["annotation"]["authorized"] is False
    assert res["checks"]["sealing"] is False                              # the passes are no longer allowed


def test_prepare_refuses_once_the_gate_is_open(small, tmp_path, monkeypatch):
    monkeypatch.setattr(ST, "SEALED_ANNOTATION_AUTHORIZED", True)
    with pytest.raises(SystemExit, match="before annotation is authorized"):
        ST.prepare(tmp_path / "s", small)
    assert not (tmp_path / "s").exists()
