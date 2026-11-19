"""Phase 13A M2: persona generators cdp-personas-v1 and splits (D-141, D-149; spec §10.1, §10.2, §10.4, §12.6;
AC-5 mechanics). No test seed set is ever derived here: the sealed-derivation mechanics are exercised only
with a synthetic document and nonce under a separate self-test domain."""
import json
import re

import pytest

from ai_core.rl_training import personas as P
from ai_core.rl_training import splits as S
from ai_core.sessions.fullsession import build_full_session, clean_full_session

URL_HOST = re.compile(r"[a-z]+://([^/\s]+)")
IPV4 = re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}\b")


def all_instances(n=40):
    return [P.generate(f, s * 104729 + 7, split="train", timing_range=(0.75, 1.25)) for f in P.FAMILIES for s in range(n)]


def test_generation_is_deterministic_and_seed_sensitive():
    a = P.generate("F2", 123, split="val", timing_range=(0.75, 1.25))
    b = P.generate("F2", 123, split="val", timing_range=(0.75, 1.25))
    c = P.generate("F2", 124, split="val", timing_range=(0.75, 1.25))
    assert a == b and a.content_sha256 != c.content_sha256


def test_texts_are_section0_fixed_points_built_from_cumulative_commands():
    for inst in all_instances():
        prev = ()
        for st in inst.scenario.steps:
            assert st.full_session == build_full_session(st.commands)
            assert " ".join(clean_full_session(st.full_session)) == st.full_session
            assert st.command_count == len(st.commands) and st.commands[:len(prev)] == prev   # cumulative (D-128)
            prev = st.commands


def test_every_host_is_example_invalid_and_nothing_is_dataset_derived():
    for inst in all_instances():
        for st in inst.scenario.steps:
            for c in st.commands:
                assert all(h == "example.invalid" for h in URL_HOST.findall(c)), c
                assert not IPV4.search(c), c
                if c.split(" ")[0] in ("tftp", "ftpget", "wget", "curl"):
                    assert "example.invalid" in c, c
    src = open(P.__file__).read() + open(S.__file__).read()
    for word in ("parquet", "models/data", "data/annotations", "test_labels", "reference_samples"):
        assert word not in src


def test_d135_limits_first_step_and_triggers():
    for inst in all_instances():
        st = inst.scenario.steps
        assert st and not st[0].safety_trigger
        assert st[0].elapsed_s <= P.MAX_GAP_S and st[-1].elapsed_s <= P.MAX_ELAPSED_S
        assert all(b.elapsed_s - a.elapsed_s <= P.MAX_GAP_S + 1e-6 for a, b in zip(st, st[1:]))
        if inst.family != "F9":
            assert not any(s.safety_trigger for s in st)                # scripted triggers only in F9 (D-124)
    assert any(any(s.safety_trigger for s in i.scenario.steps) for i in all_instances() if i.family == "F9")


def test_family_specific_structure():
    insts = all_instances(25)
    droppers = [i for i in insts if i.family in ("F2", "F10")]
    assert all(len(i.branches["downloaders"]) >= 2 for i in droppers)
    f10 = [i.scenario.steps[-1].elapsed_s for i in insts if i.family == "F10"]
    f2 = [i.scenario.steps[-1].elapsed_s for i in insts if i.family == "F2"]
    assert min(f10) > max(f2)                                          # hybrid: dropper commands at human timing
    f8 = [i for i in insts if i.family == "F8"]
    assert all(i.scenario.steps[0].classification is None for i in f8)  # unclassified start
    assert max(len(i.scenario.steps) for i in insts) <= 50             # never truncated at max_steps 50


def test_split_seed_domains_are_disjoint_and_content_hashes_do_not_overlap():
    val = S.materialize("val", S.PROPOSED_TRAINING_FAMILIES, 20)
    plan = S.materialize("plan", list(P.FAMILIES), 20)
    train = [S.training_instance(m, e, S.PROPOSED_TRAINING_FAMILIES[e % 8]) for m in (1, 2) for e in range(200)]
    report = S.check_disjoint({"train": train, "val": val, "plan": plan}, agent_seeds=[1, 2, 1302, 20261116])
    assert report["ok"], report
    assert all(v == 0 for v in report["duplicates_within"].values())
    assert report["sizes"] == {"plan": 200, "train": 400, "val": 160}


def test_overlap_is_detected():
    a = S.materialize("val", ["F1"], 3)
    report = S.check_disjoint({"x": a, "y": a[:1]}, agent_seeds=[a[0].seed])
    assert not report["ok"] and report["seed_overlaps"]["x&y"] == 1 and report["content_hash_overlaps"]["x&y"] == 1
    assert report["agent_seed_overlap"] == [a[0].seed]


def test_held_out_families_never_in_validation_or_training():
    assert S.PROPOSED_HELD_OUT_FAMILIES == ("F3", "F10")
    with pytest.raises(S.SplitError):
        S.materialize("val", ["F3"], 2)
    with pytest.raises(S.SplitError):
        S.training_families(["F1", "F10"])
    with pytest.raises(S.SplitError):
        S.materialize("test", ["F1"], 2)                               # the test split is never materialised directly
    assert S.split_spec()["status"].startswith("held-out families and timing ranges are PROPOSED")


def _record(tmp_path, nonce, doc_text="pre-registration (synthetic self-test document)\n", **over):
    doc = tmp_path / "doc.md"
    doc.write_text(doc_text)
    from ai_core.rl_training.canonical import sha256_file
    rec = {"k": 1, "document_sha256": sha256_file(doc), "nonce_hex": nonce, "approved_at_utc": "2026-01-01T00:00:00Z",
           "approver_quote": "self-test"}
    rec.update(over)
    (tmp_path / "rec.json").write_text(json.dumps(rec))
    return tmp_path / "rec.json", doc


def test_sealed_derivation_mechanics_with_a_synthetic_record(tmp_path):
    rec_path, doc = _record(tmp_path, "ab" * 16)
    rec = S.load_approval_record(rec_path, doc)
    comp = {"F1": {"count": 3, "timing_range": [1.5, 2.0]}, "F3": {"count": 2, "timing_range": [0.75, 1.25]}}
    a = S.derive_test_instances(rec, comp, domain="cdp-13a-test-selftest")
    b = S.derive_test_instances(rec, comp, domain="cdp-13a-test-selftest")
    assert [i.content_sha256 for i in a] == [i.content_sha256 for i in b] and len(a) == 5
    sub = tmp_path / "second"
    sub.mkdir()
    other, doc2 = _record(sub, "cd" * 16)
    c = S.derive_test_instances(S.load_approval_record(other, doc2), comp, domain="cdp-13a-test-selftest")
    assert {i.seed for i in a}.isdisjoint({i.seed for i in c})        # a new nonce gives a fresh set
    val = S.materialize("val", S.PROPOSED_TRAINING_FAMILIES, 10)
    assert S.check_disjoint({"test": a, "val": val})["ok"]


@pytest.mark.parametrize("nonce, over, fragment", [
    ("ab" * 15, {}, "128 bits"),                          # 120 bits
    ("AB" * 16, {}, "128 bits"),                          # not lowercase hex
    ("ab" * 16, {"document_sha256": "0" * 64}, "does not match"),
    ("ab" * 16, {"k": 0}, "k must be"),
    ("ab" * 16, {"extra": 1}, "exactly"),
])
def test_approval_records_are_strict(tmp_path, nonce, over, fragment):
    rec_path, doc = _record(tmp_path, nonce, **over)
    with pytest.raises(S.SplitError) as e:
        S.load_approval_record(rec_path, doc)
    assert fragment in str(e.value)


def test_catalogue_hash_is_stable_and_described():
    assert P.catalogue_sha256() == P.catalogue_sha256()
    d = P.catalogue_description()
    assert d["id"] == "cdp-personas-v1" and set(d["families"]) == set(P.FAMILIES) and d["host"] == "example.invalid"
