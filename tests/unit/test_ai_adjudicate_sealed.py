"""UNIT tests: AI expert adjudication on the sealed TEST set layout (D-083 as amended by D-087).

Synthetic only. The sealed set is produced by the real sealed_test.prepare on the synthetic sessions of
tests/unit/test_sealed_test.py (no dataset, no attacker content); the two passes are hand-built. No real sealed
sample, reference label, model or model output is read. Covers: binding the sealed layout (guideline v1.1 copy and
manifest in the set folder), the authorization gate, fail-closed integrity checks, counts from the set's own
private/ folder, provenance, no overwrite of frozen outputs, verify without rewriting, and that the outputs are
the input format of the gated `gt_model_eval test-run` (split, key map, prefix table, sessions). The D-076 run's
byte-identity is covered by tests/integration/test_ai_adjudicate_real.py.
"""
import json

import pytest

from scripts.prefix_gt import ai_adjudicate as AJ
from scripts.prefix_gt import gt
from scripts.prefix_gt import sealed_test as ST


@pytest.fixture(autouse=True)
def _gate_closed_by_default(monkeypatch):
    """Synthetic sets are prepared before authorization; tests open the gate themselves (D-091 transition)."""
    monkeypatch.setattr(ST, "SEALED_ANNOTATION_AUTHORIZED", False)

FILES_READ = ["ANNOTATION_GUIDELINES.md", "work_items.jsonl", "payloads.jsonl"]
CANDIDATE = ("../prefix_out/PREFIX_checkpoint.pth", "708946fa589bc5fe0e87ce16086225b680e8264cf06c884941e93350e43544b3")


# ---- the D-076 binding is unchanged; the sealed one is gated (standard library only) ---------------------------
def test_d076_binding_and_provenance_are_the_archived_ones():
    p = AJ.d076_set()
    assert p["sealed"] is False and p["private"] == gt.PRIVATE and p["manifest"] == gt.PRIVATE / "manifest.json"
    assert p["guideline"] == gt.OUT / "ANNOTATION_GUIDELINES.md" and p["sampling_report"] == gt.OUT / "SAMPLING_REPORT.md"
    assert AJ.provenance() == {"adjudicator": AJ.ADJUDICATOR, "date": "2026-11-10", "guideline_version": "1.1",
                               "decision_record": "D-080",
                               "basis": "approved §6 mapping table and documented behaviour detectors applied to raw "
                                        "commands and decoded payloads of commands 1..k"}


def test_sealed_binding_refuses_while_annotation_is_not_authorized(tmp_path):
    assert ST.SEALED_ANNOTATION_AUTHORIZED is False             # closed by the autouse fixture
    with pytest.raises(SystemExit, match="not authorized"):
        AJ.sealed_set(tmp_path, "someone", "2026-11-13")
    with pytest.raises(SystemExit, match="not authorized"):
        AJ.main(["build", "--set-dir", str(tmp_path), "--adjudicator", "x", "--adjudication-date", "2026-11-13"])
    assert list(tmp_path.iterdir()) == []


def test_cli_keeps_the_d076_provenance_fixed():
    with pytest.raises(SystemExit, match="need --set-dir"):
        AJ.main(["build", "--adjudicator", "x"])


# ---- synthetic sealed set ------------------------------------------------------------------------------------
def _pass(item, letter):
    """Both passes: Discovery (DIS-01, confirmed) at command 1. Pass B also proposes Other (OTH-02, suspicious) at
    command 2, which no OTH-02 trigger supports, so adjudication must drop it."""
    ev = {1: [("Discovery", "confirmed", "DIS-01")]}
    if letter == "B" and item["n_commands"] >= 2:
        ev[2] = [("Other", "suspicious", "OTH-02")]
    rec = {"item_key": item["item_key"], "annotator_pass": letter, "guideline_version": "1.0",
           "files_read": list(FILES_READ), "command_evidence": [], "prefixes": []}
    for i, labs in sorted(ev.items()):
        rec["command_evidence"].append({"i": i, "labels": [
            {"label": l, "strength": s, "mapping_id": m, "rationale": f"command {i} matches mapping {m}"}
            for l, s, m in labs]})
    for k in item["checkpoints"]:
        labels = [{"label": l, "strength": s, "mapping_id": m, "evidence_commands": [i]}
                  for i, labs in sorted(ev.items()) if i <= k for l, s, m in labs]
        rec["prefixes"].append({"k": k, "labels": labels,
                                "status": gt.expected_status({e["label"]: e["strength"] for e in labels}),
                                "confidence": "medium", "reasoning": "synthetic judgement"})
    return rec


@pytest.fixture
def sealed(monkeypatch, tmp_path):
    pytest.importorskip("numpy")                     # sealed_test.prepare samples with numpy; the stdlib .venv skips
    from tests.unit.test_sealed_test import _ctx
    monkeypatch.setitem(ST.SEALED, "per_split", 10)
    monkeypatch.setitem(ST.SEALED, "quotas", {"impact": "all eligible", "other": 2, "harmless_only": 2,
                                              "harmless_with_attack": 1, "min_short_1_4": 2, "min_long_26_200": 1,
                                              "min_unseen_campaign": 1})
    decisions = tmp_path / "DECISIONS.md"
    decisions.write_text("| D-999 (test: annotation authorized) | - |\n", encoding="utf-8")
    monkeypatch.setattr(ST, "DECISIONS_FILE", decisions)
    set_dir = tmp_path / "sealed"
    ST.prepare(set_dir, _ctx())
    priv = set_dir / "private"
    monkeypatch.setattr(ST, "SEALED_ANNOTATION_AUTHORIZED", True)          # the D-083 transition: gate, then record
    ST.authorize(set_dir, "D-999", "test owner", "2026-11-14", git_check=False)
    work = gt.read_jsonl(priv / "work_items.jsonl")
    for letter in ("A", "B"):                                               # passes only after authorization
        gt.write_jsonl(priv / f"pass_{letter.lower()}_output.jsonl", [_pass(w, letter) for w in work])
    profile = AJ.sealed_set(set_dir, "synthetic test adjudicator", "2026-11-13")
    return set_dir, priv, profile, work


def test_sealed_build_binds_the_sealed_layout_and_adjudicates(sealed):
    set_dir, priv, profile, work = sealed
    out = priv / "final_gt"
    summary = AJ.build(priv, out, profile)
    checks = summary["integrity"]["checks"]
    assert AJ.integrity_failures(summary["integrity"]) == []
    for name in ("guideline_sha256_matches_v1_1", "guideline_matches_manifest", "sampling_report_matches_manifest",
                 "sampling_parameters_match_d087", "commands.jsonl_matches_manifest", "work_items.jsonl_matches_manifest",
                 "sessions.csv_matches_manifest", "prefixes.csv_matches_manifest", "authorization_record_valid"):
        assert checks[name] is True, name
    assert "guideline_sha256_matches_approval" not in checks          # the D-076 v1.0 approval is not consulted
    assert summary["integrity"]["hashes"]["ANNOTATION_GUIDELINES.md"] == ST.GUIDELINE_SHA256
    assert checks["pass_a_structural_errors"] == checks["pass_b_structural_errors"] == 0
    assert checks["pass_a_coverage_errors"] == checks["pass_b_coverage_errors"] == 0
    c = summary["counts"]                                              # from the sealed private/, not D-076's
    assert c["work_items"] == len(work) == 10
    assert c["prefixes_full_rows"] == len(gt.read_jsonl(priv / "prefixes_full.jsonl"))
    assert c["expected_checkpoints"] == c["pass_a_judgements"] == c["pass_b_judgements"] == c["prefixes_full_minus_coincident"]
    v, s = summary["validation"], summary["statistics"]
    assert v["invalid"] == 0 and v["coverage_ok"] and not v["duplicate_prefix_ids"]
    recs = gt.read_jsonl(out / "prefix_ground_truth.jsonl")
    assert len(recs) == c["expected_checkpoints"] and s["unresolved"] == 0
    assert all(r["split"] == "test" and r["prefix_id"].startswith("S") for r in recs)
    assert all(r["labels"] == ["Discovery"] and r["status"] == "LABELED" for r in recs)        # OTH-02 dropped
    assert s["resolution"] == {AJ.CONCORDANT: sum(r["checkpoint_k"] == 1 for r in recs),
                               AJ.ADJUDICATED: sum(r["checkpoint_k"] > 1 for r in recs)}
    assert all(r["adjudication_provenance"]["adjudicator"] == "synthetic test adjudicator"
               and r["adjudication_provenance"]["date"] == "2026-11-13" for r in recs)
    m = json.loads((out / "FINAL_GT_MANIFEST.json").read_text())
    assert m["reference_set"]["decisions"] == ["D-083", "D-087"] and m["adjudicator"] == "synthetic test adjudicator"
    report = (out / "adjudication_report.md").read_text()
    assert "S###@k" in report and "K###@k" not in report and "120 work items" not in report
    assert "on 2026-11-13" in report and "sealed TEST set" in report
    assert "--set-dir" in (out / "FINALIZATION_PROCESS.md").read_text()


def test_sealed_outputs_are_the_test_run_input_format(sealed):
    """gt_model_eval's TEST path reads exactly these files and joins them as below (its build_inputs needs the real
    dataset, so the joins are checked here without it)."""
    from scripts.phase10 import gt_model_eval as ME
    set_dir, priv, profile, _ = sealed
    AJ.build(priv, priv / "final_gt", profile)
    assert all((priv / "final_gt" / n).is_file() for n in ME.REFERENCE_FILES)       # every frozen reference file
    try:
        ME.configure(checkpoint=CANDIDATE[0], sha256=CANDIDATE[1], set_dir=set_dir, out_dir=priv / "eval", split="test")
        refs, info = ME.load_reference()
        assert len(refs) == info["records_total"] == info["records_test"] and info["records_validation_excluded"] == 0
        key_map = json.loads((ME.PRIVATE / "key_map.json").read_text())
        full = {(p["item_key"], p["prefix_length"]) for p in gt.read_jsonl(ME.PRIVATE / "prefixes_full.jsonl")}
        sessions = ME.session_table()
        for r in refs:
            km = key_map[r["item_key"]]
            assert km["split"] == "test" and km["session_id"] in sessions
            k, n = r["checkpoint_k"], r["n_commands"]
            assert (r["item_key"], str(k)) in full or (k == n and (r["item_key"], "full") in full)
            assert len(ME.ref_matrix(r)) == len(ME.sensitivity_mask(r)) == len(gt.LABELS)
            assert ME.phase_of(r["labels"]) == ME.PHASE_STAGE["Discovery"]
    finally:
        ME.configure()


def test_sealed_build_never_overwrites_and_verify_never_rewrites(sealed):
    set_dir, priv, profile, _ = sealed
    out = priv / "final_gt"
    AJ.build(priv, out, profile)
    before = {n: gt.sha256_file(out / n) for n in AJ.OUT_FILES}
    with pytest.raises(SystemExit, match="already holds outputs"):
        AJ.build(priv, out, profile)
    ok, results = AJ.verify(priv, out, profile)
    assert ok and results["prefix_ground_truth.jsonl"] is True and results["adjudication_report.md"] is True
    assert {n: gt.sha256_file(out / n) for n in AJ.OUT_FILES} == before          # manifest timestamp untouched


def test_sealed_build_refuses_a_changed_guideline(sealed):
    set_dir, priv, profile, _ = sealed
    g = set_dir / gt.GUIDELINE_FILE
    g.write_text(g.read_text(encoding="utf-8") + "\nedited\n", encoding="utf-8")
    with pytest.raises(SystemExit, match="no valid authorization record"):    # the record no longer verifies
        AJ.build(priv, priv / "final_gt", profile)
    assert not (priv / "final_gt").exists()
    checks = AJ.source_integrity(priv, AJ.load_inputs(priv), profile)["checks"]   # and the integrity check agrees
    assert checks["guideline_sha256_matches_v1_1"] is False and checks["authorization_record_valid"] is False


def test_sealed_build_refuses_an_incomplete_or_mislabelled_pass(sealed):
    set_dir, priv, profile, work = sealed
    gt.write_jsonl(priv / "pass_a_output.jsonl", [_pass(w, "A") for w in work[1:]])           # one item missing
    gt.write_jsonl(priv / "pass_b_output.jsonl", [_pass(w, "A") for w in work])               # wrong letter
    with pytest.raises(SystemExit) as e:
        AJ.build(priv, priv / "final_gt", profile)
    assert "pass_a_coverage_errors" in str(e.value) and "pass_b_coverage_errors" in str(e.value)
    assert not (priv / "final_gt").exists()


def test_sealed_binding_rejects_the_d076_folder(monkeypatch):
    monkeypatch.setattr(ST, "SEALED_ANNOTATION_AUTHORIZED", True)
    with pytest.raises(SystemExit, match="not a sealed D-083/D-087 set"):
        AJ.sealed_set(gt.OUT, "x", "2026-11-13")


# ---- R1: no authorization bypass -------------------------------------------------------------------------------
def _snapshot(root):
    """Every path under root with its symlink flag and content hash: proves a refusal wrote nothing."""
    out = {}
    for p in sorted(root.rglob("*")):
        out[str(p.relative_to(root))] = (p.is_symlink(), gt.sha256_file(p) if p.is_file() else None)
    return out


def test_d076_guard_fast_path_is_untouched():
    p = AJ._guard(gt.PRIVATE, gt.PRIVATE / "final_gt", None)
    assert p == AJ.d076_set(gt.PRIVATE) and p["sealed"] is False


@pytest.mark.parametrize("authorized", [False, True])
def test_the_d076_path_refuses_a_sealed_private_folder(sealed, monkeypatch, tmp_path, authorized):
    set_dir, priv, profile, _ = sealed
    monkeypatch.setattr(ST, "SEALED_ANNOTATION_AUTHORIZED", authorized)
    before = _snapshot(tmp_path)
    for call in (lambda: AJ.build(priv, priv / "final_gt"),                         # no profile
                 lambda: AJ.build(priv, priv / "final_gt", AJ.d076_set(priv)),      # explicit D-076 profile
                 lambda: AJ.verify(priv, priv / "final_gt"),
                 lambda: AJ.main(["build", "--private-dir", str(priv)]),
                 lambda: AJ.main(["verify", "--private-dir", str(priv)])):
        with pytest.raises(SystemExit, match="belongs to the sealed D-083/D-087 set"):
            call()
    assert _snapshot(tmp_path) == before


def test_a_copied_sealed_private_folder_is_refused_by_its_keys(sealed, tmp_path):
    import shutil
    set_dir, priv, profile, _ = sealed
    copy = tmp_path / "elsewhere" / "private"                 # no sealed manifest next to it
    shutil.copytree(priv, copy)
    before = _snapshot(tmp_path)
    with pytest.raises(SystemExit, match="belongs to the sealed"):
        AJ.build(copy, copy / "final_gt")
    assert _snapshot(tmp_path) == before


def test_a_hand_built_sealed_profile_cannot_skip_authorization(sealed, monkeypatch, tmp_path):
    set_dir, priv, profile, _ = sealed
    monkeypatch.setattr(ST, "SEALED_ANNOTATION_AUTHORIZED", False)
    before = _snapshot(tmp_path)
    forged = dict(profile)                                    # was valid while authorized
    for call in (lambda: AJ.build(priv, priv / "final_gt", forged),
                 lambda: AJ.verify(priv, priv / "final_gt", forged),
                 lambda: AJ.build(priv, priv / "final_gt", {"sealed": True, "set_dir": set_dir})):
        with pytest.raises(SystemExit, match="not authorized"):
            call()
    assert _snapshot(tmp_path) == before


def test_hand_built_profile_values_are_rederived_from_the_code(sealed, tmp_path):
    set_dir, priv, profile, _ = sealed
    decoy = tmp_path / "decoy_guideline.md"
    decoy.write_text("not the guideline\n", encoding="utf-8")
    forged = dict(profile, guideline=decoy, guideline_sha256=gt.sha256_file(decoy), sampling={}, key_prefix="K")
    summary = AJ.build(priv, priv / "final_gt", forged)
    assert summary["integrity"]["hashes"]["ANNOTATION_GUIDELINES.md"] == ST.GUIDELINE_SHA256
    assert summary["integrity"]["checks"]["sampling_parameters_match_d087"] is True
    assert all(r["prefix_id"].startswith("S") for r in gt.read_jsonl(priv / "final_gt/prefix_ground_truth.jsonl"))


# ---- R2: sealed outputs only in <set>/private/final_gt ----------------------------------------------------------
@pytest.mark.parametrize("where", ["outside", "traversal", "sibling", "set_folder", "private_itself"])
def test_sealed_output_outside_private_final_gt_is_refused(sealed, tmp_path, where):
    set_dir, priv, profile, _ = sealed
    target = {"outside": tmp_path / "elsewhere", "traversal": priv / "final_gt" / ".." / ".." / "leak",
              "sibling": priv / "final_gt2", "set_folder": set_dir / "final_gt", "private_itself": priv}[where]
    before = _snapshot(tmp_path)
    for call in (lambda: AJ.build(priv, target, profile), lambda: AJ.verify(priv, target, profile)):
        with pytest.raises(SystemExit, match="sealed outputs go only to"):
            call()
    assert _snapshot(tmp_path) == before


def test_a_symlinked_final_gt_escape_is_refused(sealed, tmp_path):
    import os
    set_dir, priv, profile, _ = sealed
    outside = tmp_path / "outside"
    outside.mkdir()
    os.symlink(outside, priv / "final_gt")
    with pytest.raises(SystemExit, match="sealed outputs go only to"):
        AJ.build(priv, priv / "final_gt", profile)
    assert list(outside.iterdir()) == []


def test_a_symlinked_private_folder_is_refused(sealed, tmp_path):
    import os
    import shutil
    set_dir, priv, profile, _ = sealed
    moved = tmp_path / "moved_private"
    shutil.move(str(priv), str(moved))
    os.symlink(moved, priv)
    before = _snapshot(moved)
    with pytest.raises(SystemExit, match="real folder inside the set"):
        AJ.build(priv, priv / "final_gt", profile)
    assert _snapshot(moved) == before


def test_a_dotted_path_that_resolves_to_final_gt_is_accepted(sealed):
    set_dir, priv, profile, _ = sealed
    AJ.build(priv, priv / "sub" / ".." / "final_gt", profile)
    assert (priv / "final_gt/prefix_ground_truth.jsonl").is_file() and not (priv / "sub").exists()


# ---- R3: verify's temporary files stay inside private/ ----------------------------------------------------------
def test_verify_builds_inside_private_and_leaves_nothing_behind(sealed, monkeypatch):
    import tempfile
    set_dir, priv, profile, _ = sealed
    AJ.build(priv, priv / "final_gt", profile)
    entries = sorted(p.name for p in priv.iterdir())
    real, used = tempfile.TemporaryDirectory, []

    def spy(*a, **kw):
        used.append(kw.get("dir"))
        return real(*a, **kw)
    monkeypatch.setattr(tempfile, "TemporaryDirectory", spy)
    ok, _ = AJ.verify(priv, priv / "final_gt", profile)
    assert ok and used == [str(priv.resolve())]
    assert sorted(p.name for p in priv.iterdir()) == entries               # the temporary folder is gone


# ---- R4: the committed index files are part of the sealed integrity check ---------------------------------------
@pytest.mark.parametrize("name", ["sessions.csv", "prefixes.csv"])
def test_a_changed_index_file_is_refused(sealed, name):
    set_dir, priv, profile, _ = sealed
    with open(set_dir / name, "a", encoding="utf-8") as f:
        f.write("\n")
    with pytest.raises(SystemExit, match="no valid authorization record"):
        AJ.build(priv, priv / "final_gt", profile)
    assert not (priv / "final_gt").exists()
    checks = AJ.source_integrity(priv, AJ.load_inputs(priv), profile)["checks"]
    assert checks[f"{name}_matches_manifest"] is False and AJ.integrity_failures({"checks": checks})


# ---- the authorization record is required, not just the code gate ------------------------------------------------
@pytest.mark.parametrize("case", ["record_missing", "record_tampered", "decision_removed"])
def test_adjudication_needs_a_valid_authorization_record(sealed, tmp_path, case):
    set_dir, priv, profile, _ = sealed
    rec = set_dir / ST.AUTHORIZATION_FILE
    if case == "record_missing":
        rec.unlink()
    elif case == "record_tampered":
        r = json.loads(rec.read_text())
        r["manifest_sha256"] = "0" * 64
        rec.write_text(json.dumps(r), encoding="utf-8")
    else:
        ST.DECISIONS_FILE.write_text("nothing recorded\n", encoding="utf-8")
    before = _snapshot(tmp_path)
    for call in (lambda: AJ.build(priv, priv / "final_gt", profile),
                 lambda: AJ.verify(priv, priv / "final_gt", profile),
                 lambda: AJ.main(["build", "--set-dir", str(set_dir), "--adjudicator", "x",
                                  "--adjudication-date", "2026-11-14"])):
        with pytest.raises(SystemExit, match="no valid authorization record"):
            call()
    assert _snapshot(tmp_path) == before


def test_the_reference_manifest_records_the_authorization(sealed):
    set_dir, priv, profile, _ = sealed
    summary = AJ.build(priv, priv / "final_gt", profile)
    integ = summary["integrity"]
    assert integ["hashes"]["ANNOTATION_AUTHORIZATION.json"] == gt.sha256_file(set_dir / ST.AUTHORIZATION_FILE)
    assert integ["checks"]["authorization_record_valid"] is True
    m = json.loads((priv / "final_gt/FINAL_GT_MANIFEST.json").read_text())
    assert m["integrity"]["hashes"]["ANNOTATION_AUTHORIZATION.json"] == integ["hashes"]["ANNOTATION_AUTHORIZATION.json"]


def test_an_authorized_and_adjudicated_set_still_validates(sealed):
    """End to end on synthetic data: prepare -> gate -> authorize -> passes -> adjudicate -> validate passes."""
    from tests.unit.test_sealed_test import _ctx
    set_dir, priv, profile, _ = sealed
    AJ.build(priv, priv / "final_gt", profile)
    res = ST.validate(set_dir, _ctx())
    assert res["checks"].pop("git") is None and all(res["checks"].values()), res["problems"]
    assert res["annotation"]["authorized"] and res["annotation"]["final_gt_present"]
