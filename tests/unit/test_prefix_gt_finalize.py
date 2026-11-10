"""UNIT tests for the prefix ground-truth finalization (scripts/prefix_gt/finalize.py).

Synthetic fixtures only: tiny work items, two mechanically generated "passes", a hand-made guideline table and
a minimal XLSX workbook written with the standard library. No dataset, model or real annotation is read; the
real-data run is in tests/integration/test_prefix_gt_finalize_real.py. Standard library only (.venv and .venv-ml).
"""
import ast
import json
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

import pytest

from scripts.prefix_gt import finalize as F
from scripts.prefix_gt import gt

ROOT = Path(__file__).resolve().parents[2]
MAPPING = {"DIS-01": {"Discovery": "confirmed"}, "PER-01": {"Persistence": "suspicious"},
           "PER-02": {"Persistence": "confirmed"}, "PER-03": {"Persistence": "suspicious"},
           "PER-09": {"Persistence": "confirmed"}, "HAR-01": {"Harmless": "suspicious"},
           "EXE-02": {"Execution": "confirmed"}}
GUIDELINE = """# Synthetic guideline for tests

SUSPICIOUS_ONLY also when Persistence rests only on PER-01, even if other labels are `confirmed` (D-078).

| ID | Behaviour | Label(s) and strength |
|---|---|---|
| DIS-01 | system information | Discovery — confirmed |
| PER-01 | cron listing | Persistence — suspicious |
| PER-02 | key write | Persistence — confirmed |
| PER-03 | key store preparation | Persistence — suspicious |
| PER-09 | cron change | Persistence — confirmed |
| HAR-01 | scp sink | Harmless — suspicious |
| EXE-02 | run a file | Execution — confirmed |
"""


# ---- fixtures ---------------------------------------------------------------------------------------------
def item(key, commands, checkpoints=None):
    cmds = [{"i": i, "raw": c} for i, c in enumerate(commands, 1)]
    return {"item_key": key, "n_commands": len(cmds), "checkpoints": checkpoints or list(range(1, len(cmds) + 1)),
            "commands": cmds}


def make_pass(it, letter, evidence, confidence="medium"):
    """evidence: {command i: [(label, mapping_id)]}. Builds a pass output that satisfies gt.validate_pass_output."""
    rec = {"item_key": it["item_key"], "annotator_pass": letter, "guideline_version": gt.GUIDELINE_VERSION,
           "files_read": list(gt.ANNOTATOR_READABLE), "command_evidence": [], "prefixes": []}
    for i, labs in sorted(evidence.items()):
        rec["command_evidence"].append({"i": i, "labels": [
            {"label": l, "strength": MAPPING[m][l], "mapping_id": m, "technique": "T1082",
             "rationale": f"command {i} matches mapping {m}"} for l, m in labs]})
    for k in it["checkpoints"]:
        per = {}
        for i, labs in evidence.items():
            if i <= k:
                for l, m in labs:
                    e = per.setdefault(l, {"label": l, "strength": MAPPING[m][l], "evidence_commands": [],
                                           "mapping_id": m, "technique": "T1082", "rationale": f"mapping {m}"})
                    e["evidence_commands"].append(i)
                    e["strength"] = gt._stronger(e["strength"], MAPPING[m][l])
        strengths = {l: e["strength"] for l, e in per.items()}
        status = gt.expected_status(strengths, gt.persistence_only_from_cron_listing(rec, k))
        rec["prefixes"].append({"k": k, "labels": [per[l] for l in sorted(per)], "status": status,
                                "confidence": confidence, "reasoning": f"checkpoint {k} reviewed by number"})
    return rec


def row(it, k, pa, pb, decision="", labels="", notes="", **extra):
    r = {"item_key": it["item_key"], "checkpoint_k": k, "PASS_A_labels": F.format_prefix_labels(F.prefix_of(pa, k)),
         "PASS_B_labels": F.format_prefix_labels(F.prefix_of(pb, k)), "review_decision": decision,
         "accepted_labels": labels, "reviewer_notes": notes, "decision_rule": "test rule"}
    r.update(extra)
    return r


def adj(it, k, pa, pb, r, **kw):
    kw.setdefault("mapping", MAPPING)
    return F.adjudicate_prefix(it, k, "validation", pa, pb, r, **kw)


ITEM = item("K001", ["uname -a", "crontab -l", "cd /tmp"])
EV = {1: [("Discovery", "DIS-01")], 2: [("Persistence", "PER-01")]}
PA, PB = make_pass(ITEM, "A", EV), make_pass(ITEM, "B", EV)
DIS_ITEM = item("K002", ["uname -a", "chmod +x run", "./run"])
DA = make_pass(DIS_ITEM, "A", {1: [("Discovery", "DIS-01")]})
DB = make_pass(DIS_ITEM, "B", {1: [("Discovery", "DIS-01")], 3: [("Execution", "EXE-02")]})


def test_fixture_passes_are_valid():
    for it, p in ((ITEM, PA), (ITEM, PB), (DIS_ITEM, DA), (DIS_ITEM, DB)):
        assert gt.validate_pass_output(p, it, MAPPING) == []


# ---- decisions --------------------------------------------------------------------------------------------
def test_agreement_with_accept_enters_ground_truth_with_recomputed_status():
    a = adj(ITEM, 1, PA, PB, row(ITEM, 1, PA, PB, "accept"))
    assert a["resolution_status"] == F.GT_ACCEPTED and a["in_ground_truth"]
    assert a["final_labels"] == ["Discovery"] and a["recomputed_status"] == "LABELED"
    assert a["evidence"][0]["commands"] == [{"i": 1, "cited_by": ["pass_a", "pass_b"], "mapping_ids": ["DIS-01"],
                                             "techniques": ["T1082"], "strengths": ["confirmed"]}]
    g = F.ground_truth_record(a)
    assert g["split"] == "validation" and g["human_decision"] == "accept" and g["status"] == "LABELED"


def test_accept_both_is_recorded_verbatim_and_mapped_to_accept():
    a = adj(ITEM, 1, PA, PB, row(ITEM, 1, PA, PB, "accept_both", "Discovery[confirmed]/DIS-01/T1082 cmds:1"))
    hd = a["human_decision"]
    assert hd["recorded_value"] == "accept_both" and hd["decision"] == "accept" and hd["decision_value_nonstandard"]
    assert a["resolution_status"] == F.GT_ACCEPTED


def test_disagreement_with_valid_correction_enters_ground_truth():
    r = row(DIS_ITEM, 3, DA, DB, "correct", "Discovery; Execution", "command 3 runs the dropped file, as pass B says")
    a = adj(DIS_ITEM, 3, DA, DB, r)
    assert a["merge"]["status"] == "DISAGREEMENT"
    assert a["resolution_status"] == F.GT_CORRECTED
    assert a["final_label_strengths"] == {"Discovery": "confirmed", "Execution": "confirmed"}
    assert a["recomputed_status"] == "LABELED"
    ex = next(e for e in a["evidence"] if e["label"] == "Execution")
    assert ex["commands"][0]["i"] == 3 and ex["commands"][0]["mapping_ids"] == ["EXE-02"]


def test_accept_of_a_disagreement_is_invalid_and_not_converted():
    a = adj(DIS_ITEM, 3, DA, DB, row(DIS_ITEM, 3, DA, DB, "accept"))
    assert a["resolution_status"] == F.UNRESOLVED_INVALID and not a["in_ground_truth"]
    assert a["final_labels"] is None and a["human_decision"]["decision"] == "accept"
    assert "not converted" in a["exclusion_reason"]


@pytest.mark.parametrize("decision,resolution", [("ambiguous", F.EXCLUDED_AMBIGUOUS),
                                                 ("needs_further_review", F.EXCLUDED_NEEDS_REVIEW)])
def test_ambiguous_and_needs_further_review_are_excluded_with_their_reason(decision, resolution):
    a = adj(DIS_ITEM, 3, DA, DB, row(DIS_ITEM, 3, DA, DB, decision, "", "commands do not settle the label"))
    assert a["resolution_status"] == resolution and not a["in_ground_truth"]
    assert "commands do not settle the label" in a["exclusion_reason"]
    assert a["human_decision"]["reviewer_notes"] == "commands do not settle the label"


def test_missing_decision_and_prefix_outside_the_queue_are_never_inferred():
    a = adj(ITEM, 1, PA, PB, row(ITEM, 1, PA, PB, ""))
    assert a["resolution_status"] == F.UNRESOLVED_MISSING and a["final_labels"] is None
    b = adj(ITEM, 1, PA, PB, None)                    # A and B agree, but nobody reviewed it
    assert b["resolution_status"] == F.NOT_REVIEWED and not b["in_ground_truth"] and b["human_decision"] is None
    c = adj(ITEM, 1, PA, PB, row(ITEM, 1, PA, PB, "approve"))
    assert c["resolution_status"] == F.UNRESOLVED_INVALID


def test_empty_label_sets_stay_empty_and_never_become_harmless():
    it = item("K003", ["cd /tmp", "ls"])
    pa, pb = make_pass(it, "A", {}), make_pass(it, "B", {})
    a = adj(it, 2, pa, pb, row(it, 2, pa, pb, "accept", "(no labels)"))
    assert a["resolution_status"] == F.GT_ACCEPTED and a["final_labels"] == []
    assert a["recomputed_status"] == "INSUFFICIENT_EVIDENCE"
    c = adj(ITEM, 1, PA, PB, row(ITEM, 1, PA, PB, "correct", "INSUFFICIENT_EVIDENCE", "uname alone is not enough here"))
    assert c["resolution_status"] == F.GT_CORRECTED and c["final_labels"] == [] and c["recomputed_status"] == "INSUFFICIENT_EVIDENCE"
    h = adj(it, 2, pa, pb, row(it, 2, pa, pb, "correct", "Harmless", "looks like a harmless admin session"))
    assert h["resolution_status"] == F.UNRESOLVED_UNSUPPORTED      # Harmless needs evidence, never absence


def test_correction_with_a_label_outside_the_seven_is_invalid():
    a = adj(ITEM, 2, PA, PB, row(ITEM, 2, PA, PB, "correct", "Discovery; Exfiltration", "adds exfiltration"))
    assert a["resolution_status"] == F.UNRESOLVED_INVALID and "seven-label" in a["exclusion_reason"]


def test_correction_without_supporting_evidence_is_unsupported():
    a = adj(ITEM, 1, PA, PB, row(ITEM, 1, PA, PB, "correct", "Discovery; Execution", "reviewer thinks it ran code"))
    assert a["resolution_status"] == F.UNRESOLVED_UNSUPPORTED and not a["in_ground_truth"]
    # evidence a pass recorded only AFTER the checkpoint is not visible at it
    b = adj(DIS_ITEM, 2, DA, DB, row(DIS_ITEM, 2, DA, DB, "correct", "Discovery; Execution", "execution is coming"))
    assert b["resolution_status"] == F.UNRESOLVED_UNSUPPORTED


def test_correction_citing_commands_beyond_the_checkpoint_is_invalid():
    r = row(DIS_ITEM, 2, DA, DB, "correct", "Discovery; Execution[confirmed]/EXE-02 cmds:3", "uses command three")
    a = adj(DIS_ITEM, 2, DA, DB, r)
    assert a["resolution_status"] == F.UNRESOLVED_INVALID and "beyond the checkpoint" in a["exclusion_reason"]


def test_correction_needs_a_rationale():
    a = adj(DIS_ITEM, 3, DA, DB, row(DIS_ITEM, 3, DA, DB, "correct", "Discovery; Execution", "ok"))
    assert a["resolution_status"] == F.UNRESOLVED_RATIONALE


def test_accept_with_labels_different_from_the_proposal_is_invalid():
    a = adj(ITEM, 2, PA, PB, row(ITEM, 2, PA, PB, "accept", "Discovery"))
    assert a["resolution_status"] == F.UNRESOLVED_INVALID and "correction" in a["exclusion_reason"]
    b = adj(ITEM, 1, PA, PB, row(ITEM, 1, PA, PB, "accept", "UNRESOLVED — PASS A candidate: x || PASS B candidate: y"))
    assert b["resolution_status"] == F.UNRESOLVED_INVALID


def test_cron_listing_does_not_override_a_confirmed_label_and_keeps_mandatory_review():
    """D-079: confirmed Discovery + Persistence only from a cron listing is LABELED; PER-01 stays suspicious and the
    prefix keeps mandatory_review, so it enters the ground truth only with a documented review."""
    a = adj(ITEM, 2, PA, PB, row(ITEM, 2, PA, PB, "accept_both"), status_instruction="LABELED")
    assert PA["prefixes"][1]["status"] == "SUSPICIOUS_ONLY"                 # the pass followed v1.0 as written
    assert a["recomputed_status"] == "LABELED" and a["final_label_strengths"]["Persistence"] == "suspicious"
    assert a["mandatory_review"] == gt.MANDATORY_REVIEW_CRON and a["persistence_only_from_cron_listing"]
    assert a["resolution_status"] == F.UNRESOLVED_MANDATORY and not a["in_ground_truth"]
    assert a["mandatory_review_documented"] is False and "reviewer" in a["exclusion_reason"]
    ok = adj(ITEM, 2, PA, PB, row(ITEM, 2, PA, PB, "accept", reviewer="Reviewer One", review_date="2026-11-10"),
             status_instruction="LABELED")
    assert ok["resolution_status"] == F.GT_ACCEPTED and ok["recomputed_status"] == "LABELED"
    g = F.ground_truth_record(ok)
    assert g["mandatory_review"] == gt.MANDATORY_REVIEW_CRON and g["mandatory_review_documented"] is True
    assert g["status_rule"] == "D-079"
    bad_date = adj(ITEM, 2, PA, PB, row(ITEM, 2, PA, PB, "accept", reviewer="Reviewer One", review_date="10/11/2026"))
    assert bad_date["resolution_status"] == F.UNRESOLVED_MANDATORY


def test_a_status_instruction_contradicting_the_precedence_is_a_conflict():
    a = adj(ITEM, 2, PA, PB, row(ITEM, 2, PA, PB, "accept", reviewer="R", review_date="2026-11-10"),
            status_instruction="SUSPICIOUS_ONLY")
    assert a["resolution_status"] == F.UNRESOLVED_RULE_CONFLICT and "D-079" in a["exclusion_reason"]


def test_persistence_only_from_a_cron_listing_with_nothing_else_is_suspicious_only():
    it = item("K005", ["crontab -l", "cd /tmp"])
    ev = {1: [("Persistence", "PER-01")]}
    pa, pb = make_pass(it, "A", ev), make_pass(it, "B", ev)
    a = adj(it, 2, pa, pb, row(it, 2, pa, pb, "accept", reviewer="R", review_date="2026-11-10"))
    assert a["resolution_status"] == F.GT_ACCEPTED and a["recomputed_status"] == "SUSPICIOUS_ONLY"
    assert a["mandatory_review"] == gt.MANDATORY_REVIEW_CRON


def test_confirmed_discovery_with_other_suspicious_persistence_is_labeled():
    it = item("K004", ["uname -a", "mkdir .ssh"])
    ev = {1: [("Discovery", "DIS-01")], 2: [("Persistence", "PER-03")]}
    pa, pb = make_pass(it, "A", ev), make_pass(it, "B", ev)
    a = adj(it, 2, pa, pb, row(it, 2, pa, pb, "accept"), status_instruction="LABELED")
    assert a["recomputed_status"] == "LABELED" and a["resolution_status"] == F.GT_ACCEPTED
    assert not a["persistence_only_from_cron_listing"] and a["mandatory_review"] is None


def test_duplicate_review_rows_are_invalid():
    a = adj(ITEM, 1, PA, PB, row(ITEM, 1, PA, PB, "accept"), duplicate_rows=2)
    assert a["resolution_status"] == F.UNRESOLVED_INVALID


def test_a_workbook_showing_other_pass_data_is_a_source_mismatch():
    r = row(ITEM, 1, PA, PB, "accept")
    r["PASS_B_labels"] = "(no labels)"
    a = adj(ITEM, 1, PA, PB, r)
    assert a["resolution_status"] == F.UNRESOLVED_SOURCE
    b = adj(ITEM, 1, PA, PB, row(ITEM, 1, PA, PB, "accept"), source_issues=["command 1 differs"])
    assert b["resolution_status"] == F.UNRESOLVED_SOURCE


def test_reviewer_note_with_raw_content_is_withheld():
    r = row(ITEM, 1, PA, PB, "needs_further_review", "", "see http://198.51.100.7/x for the payload")
    a = adj(ITEM, 1, PA, PB, r)
    assert "198.51.100.7" not in json.dumps(a) and "http" not in json.dumps(a)
    assert a["resolution_status"] == F.EXCLUDED_NEEDS_REVIEW


def test_reviewer_added_mapping_contradicted_by_the_detector_is_unsupported():
    stm = {1: ["uname -a"], 2: ["crontab -l"], 3: ["cd /tmp"]}
    r = row(ITEM, 3, PA, PB, "correct", "Discovery; Persistence[confirmed]/PER-09 cmds:2", "cron was changed")
    a = adj(ITEM, 3, PA, PB, r, statements=stm)
    assert a["resolution_status"] == F.UNRESOLVED_UNSUPPORTED      # crontab -l is a listing, not a change
    r2 = row(ITEM, 3, PA, PB, "correct", "Discovery; Persistence[confirmed]/PER-09 cmds:3", "cron was changed")
    stm2 = {**stm, 3: ["(crontab -l; echo job) | crontab -"]}
    b = adj(ITEM, 3, PA, PB, r2, statements=stm2)
    assert b["resolution_status"] == F.GT_CORRECTED and b["recomputed_status"] == "LABELED"


def test_parse_label_cell_forms():
    assert F.parse_label_cell("")["kind"] == "empty_cell"
    assert F.parse_label_cell("(no labels)")["kind"] == "no_labels"
    assert F.parse_label_cell("UNRESOLVED — a || b")["kind"] == "unresolved"
    c = F.parse_label_cell("Discovery[confirmed]/DIS-03/T1082 cmds:1,5; Persistence[suspicious]/PER-01/T1053.003 cmds:9")
    assert [(l["label"], l["strength"], l["mapping_id"], l["cmds"]) for l in c["labels"]] == [
        ("Discovery", "confirmed", "DIS-03", [1, 5]), ("Persistence", "suspicious", "PER-01", [9])]
    assert F.parse_label_cell("Defense Evasion | Harmless")["labels"][0]["label"] == "Defense Evasion"
    assert F.parse_label_cell("Discovery; Discovery")["errors"]
    assert F.format_prefix_labels(F.prefix_of(PA, 2)) == ("Discovery[confirmed]/DIS-01/T1082 cmds:1; "
                                                          "Persistence[suspicious]/PER-01/T1082 cmds:2")


# ---- XLSX reader ------------------------------------------------------------------------------------------
def _cell(ref, v, shared):
    if v is None:
        return ""
    if isinstance(v, bool):
        return f'<c r="{ref}" t="b"><v>{int(v)}</v></c>'
    if isinstance(v, (int, float)):
        return f'<c r="{ref}"><v>{v}</v></c>'
    if shared is not None:
        shared.append(v)
        return f'<c r="{ref}" t="s"><v>{len(shared) - 1}</v></c>'
    return f'<c r="{ref}" t="inlineStr"><is><t>{escape(str(v))}</t></is></c>'


def write_xlsx(path, sheets, use_shared=False):
    ns = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    rns = 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
    shared = [] if use_shared else None
    with zipfile.ZipFile(path, "w") as z:
        sheet_xml, rels = [], []
        for n, (name, rows) in enumerate(sheets.items(), 1):
            body = []
            for ri, r in enumerate(rows, 1):
                cells = "".join(_cell(f"{chr(65 + ci)}{ri}" if ci < 26 else f"A{chr(39 + ci)}{ri}", v, shared)
                                for ci, v in enumerate(r))
                body.append(f'<row r="{ri}">{cells}</row>')
            z.writestr(f"xl/worksheets/sheet{n}.xml", f"<worksheet {ns}><sheetData>{''.join(body)}</sheetData></worksheet>")
            sheet_xml.append(f'<sheet name="{escape(name)}" sheetId="{n}" r:id="rId{n}"/>')
            rels.append(f'<Relationship Id="rId{n}" Type="worksheet" Target="/xl/worksheets/sheet{n}.xml"/>')
        z.writestr("xl/workbook.xml", f"<workbook {ns} {rns}><sheets>{''.join(sheet_xml)}</sheets></workbook>")
        z.writestr("xl/_rels/workbook.xml.rels", "<Relationships xmlns=\"http://schemas.openxmlformats.org/package/"
                   f"2006/relationships\">{''.join(rels)}</Relationships>")
        if use_shared:
            si = "".join(f"<si><t>{escape(s)}</t></si>" for s in shared)
            z.writestr("xl/sharedStrings.xml", f"<sst {ns}>{si}</sst>")


@pytest.mark.parametrize("use_shared", [False, True])
def test_read_xlsx_round_trip(tmp_path, use_shared):
    p = tmp_path / "w.xlsx"
    write_xlsx(p, {"S": [["a", "b", "c"], ["x", 3, True], [None, 2.5, "z & y"]]}, use_shared)
    wb = F.read_xlsx(p)
    assert wb["S"]["rows"] == [["a", "b", "c"], ["x", 3, True], [None, 2.5, "z & y"]]
    header, recs = F.sheet_records(wb["S"])
    assert header == ["a", "b", "c"] and recs[1] == {"a": None, "b": 2.5, "c": "z & y"}


def test_read_xlsx_refuses_entity_declarations(tmp_path):
    p = tmp_path / "w.xlsx"
    write_xlsx(p, {"S": [["a"]]})
    with zipfile.ZipFile(p, "a") as z:
        z.writestr("xl/sharedStrings.xml", '<!DOCTYPE x [<!ENTITY a "aaaa">]><sst/>')
    with pytest.raises(ValueError):
        F.read_xlsx(p)


# ---- end to end -------------------------------------------------------------------------------------------
D079 = "| D-079 (clarifies D-078) | PER-01-only Persistence no longer overrides a confirmed label: LABELED |\n"
QUEUE_HEADER = list(F.QUEUE_REQUIRED) + ["review_priority", "review_flags"]


def make_private(tmp_path, decisions, *, status_rows=(), reviewer=False, extra_items=True):
    """A complete synthetic private directory. decisions: {(key, k): (decision, labels, notes)}."""
    priv = tmp_path / "private"
    priv.mkdir()
    items = [ITEM, DIS_ITEM] if extra_items else [ITEM]
    passes = {"K001": (PA, PB), "K002": (DA, DB)}
    key_map = {"K001": {"row": 1, "session_id": "101", "split": "val"}, "K002": {"row": 2, "session_id": "202", "split": "test"}}
    key_map = {k: v for k, v in key_map.items() if k in {i["item_key"] for i in items}}
    gt.write_jsonl(priv / "work_items.jsonl", items)
    gt.write_jsonl(priv / "payloads.jsonl", [])
    (priv / "key_map.json").write_text(json.dumps(key_map))
    gt.write_jsonl(priv / "pass_a_output.jsonl", [passes[i["item_key"]][0] for i in items])
    gt.write_jsonl(priv / "pass_b_output.jsonl", [passes[i["item_key"]][1] for i in items])
    (priv / "ANNOTATION_GUIDELINES.md").write_text(GUIDELINE)
    (priv / "SAMPLING_REPORT.md").write_text("# synthetic sampling report\n")
    g, s = gt.sha256_file(priv / "ANNOTATION_GUIDELINES.md"), gt.sha256_file(priv / "SAMPLING_REPORT.md")
    approval = dict(gt.GUIDELINE_APPROVAL, guideline_sha256=g, sampling_report_sha256=s)
    (priv / "DECISIONS.md").write_text(f"| D-078 (approved) | guideline `{g}` and report `{s}` |\n{D079}")
    (priv / "manifest.json").write_text(json.dumps({
        "guideline": {"approval": approval}, "annotation_authorized": True, "annotation_passes_started": True,
        "private_files_sha256": {n: gt.sha256_file(priv / n) for n in ("work_items.jsonl", "payloads.jsonl", "key_map.json")}}))
    header = QUEUE_HEADER + (["reviewer", "review_date"] if reviewer else [])
    rows = [header]
    for it in items:
        pa, pb = passes[it["item_key"]]
        for k in it["checkpoints"]:
            if (it["item_key"], k) in decisions:
                d, labs, notes = decisions[(it["item_key"], k)]
                r = row(it, k, pa, pb, d, labs, notes, review_priority="Required", review_flags="")
                vals = [r.get(c) for c in QUEUE_HEADER] + (["Reviewer One", "2026-11-10"] if reviewer else [])
                rows.append(vals)
    sheets = {F.QUEUE_SHEET: rows,
              F.HASH_SHEET: [["File", "SHA-256", "Notes"],
                             ["pass_a_output.jsonl", gt.sha256_file(priv / "pass_a_output.jsonl"), ""],
                             ["pass_b_output.jsonl", gt.sha256_file(priv / "pass_b_output.jsonl"), ""]]}
    if status_rows:
        sheets[F.STATUS_SHEET] = [["item_key", "checkpoint_k", "required_status"], *status_rows]
    write_xlsx(priv / F.INPUT_FILES["workbook"], sheets)
    return priv, approval


ALL_DECIDED = {("K001", 1): ("accept", "", ""), ("K001", 2): ("accept", "", ""), ("K001", 3): ("accept", "", ""),
               ("K002", 1): ("accept", "", ""), ("K002", 2): ("accept", "", ""),
               ("K002", 3): ("ambiguous", "", "execution evidence is unclear without the binary")}


def run(tmp_path, decisions, **kw):
    authorized = kw.pop("annotation_authorized", True)
    priv, approval = make_private(tmp_path, decisions, **kw)
    out = priv / "final_gt"
    s = F.build(priv, out, approval=approval, annotation_authorized=authorized, sessions_csv=None,
                repo_decisions=None, expected_items=None, now="2026-11-10T00:00:00Z")
    return priv, out, s


def test_end_to_end_partial_and_verified(tmp_path):
    before = None
    priv, out, s = run(tmp_path, {("K001", 1): ("accept", "", ""), ("K002", 3): ("accept", "", "")})
    assert s["readiness"] == "PARTIALLY_READY"
    c = s["counts"]
    assert (c["total_unique_prefixes"], c["final_ground_truth"], c["not_reviewed"], c["invalid_decisions"]) == (6, 1, 4, 1)
    assert sorted(p.name for p in out.iterdir()) == sorted(F.OUTPUT_FILES)
    ok, res = F.verify(priv, out)
    assert ok, res
    man = json.loads((out / "FINAL_GT_MANIFEST.json").read_text())
    assert man["readiness"] == "PARTIALLY_READY" and man["included_in_final_ground_truth"] == 1
    assert all(not v["path"].startswith("/") for v in man["inputs"].values())
    for name in F.OUTPUT_FILES[:3]:
        assert man["outputs"][name]["sha256"] == gt.sha256_file(out / name)
    text = "".join((out / n).read_text() for n in F.OUTPUT_FILES)
    assert "session_id" not in (out / "prefix_ground_truth.jsonl").read_text()
    for raw in ("101", "202"):                         # synthetic session ids never written
        assert f'"{raw}"' not in text
    gtr = gt.read_jsonl(out / "prefix_ground_truth.jsonl")
    assert [(r["prefix_id"], r["split"]) for r in gtr] == [("K001@1", "validation")]


def test_end_to_end_ready_only_when_everything_is_decided_and_clean(tmp_path):
    priv, out, s = run(tmp_path, ALL_DECIDED, reviewer=True,
                       status_rows=[["K001", 2, "LABELED"]])
    assert s["readiness"] == "READY", (s["blockers"], s["warnings"])
    assert s["counts"]["final_ground_truth"] == 5 and s["counts"]["ambiguous"] == 1
    assert F.verify(priv, out)[0]


def test_unrecorded_annotation_authorization_prevents_ready(tmp_path):
    priv, out, s = run(tmp_path, ALL_DECIDED, reviewer=True, annotation_authorized=False)
    assert s["readiness"] == "PARTIALLY_READY"
    assert any("NOT authorized" in w for w in s["warnings"])


def test_status_conflict_from_the_workbook_is_reported(tmp_path):
    priv, out, s = run(tmp_path, ALL_DECIDED, reviewer=True, status_rows=[["K001", 2, "SUSPICIOUS_ONLY"]])
    assert s["readiness"] == "PARTIALLY_READY" and s["counts"]["status_rule_conflicts"] == 1
    report = (out / "adjudication_report.md").read_text()
    assert "K001 k=2" in report and "UNRESOLVED_STATUS_RULE_CONFLICT" in report


TAMPER = {
    "split": lambda r: r.update(split="test"),
    "status": lambda r: r.update(status="SUSPICIOUS_ONLY"),
    "label": lambda r: r.update(labels=r["labels"] + ["Exfiltration"]),
    "harmless": lambda r: (r["labels"].append("Harmless"), r["label_strengths"].update(Harmless="suspicious"),
                           r["evidence"].append({"label": "Harmless", "strength": "suspicious",
                                                 "commands": [{"i": 1, "mapping_ids": ["DIS-01"]}]})),
    "beyond": lambda r: r["evidence"][0]["commands"].append({"i": 9, "mapping_ids": ["DIS-01"]}),
    "decision": lambda r: r.update(human_decision="needs_further_review"),
}


@pytest.mark.parametrize("what", sorted(TAMPER) + ["duplicate", "unresolved", "hash"])
def test_verify_detects_tampering(tmp_path, what):
    priv, out, s = run(tmp_path, ALL_DECIDED, reviewer=True, status_rows=[["K001", 2, "LABELED"]])
    p = out / "prefix_ground_truth.jsonl"
    recs = gt.read_jsonl(p)
    if what in TAMPER:
        TAMPER[what](recs[0])
    elif what == "duplicate":
        recs.append(recs[0])
    elif what == "unresolved":
        adjs = gt.read_jsonl(out / "human_adjudication.jsonl")
        amb = next(a for a in adjs if a["resolution_status"] == F.EXCLUDED_AMBIGUOUS)
        recs.append(dict(recs[0], prefix_id=amb["prefix_id"], item_key=amb["item_key"], checkpoint_k=amb["checkpoint_k"]))
    gt.write_jsonl(p, recs)
    if what != "hash":                                   # re-hash so only the targeted check can fail
        man = json.loads((out / "FINAL_GT_MANIFEST.json").read_text())
        man["outputs"]["prefix_ground_truth.jsonl"]["sha256"] = gt.sha256_file(p)
        (out / "FINAL_GT_MANIFEST.json").write_text(json.dumps(man))
    else:
        p.write_text(p.read_text() + "\n")
    ok, res = F.verify(priv, out)
    assert not ok, res


def test_cron_prefixes_without_a_documented_review_stay_out(tmp_path):
    priv, out, s = run(tmp_path, ALL_DECIDED, reviewer=False, status_rows=[["K001", 2, "LABELED"]])
    assert s["counts"]["mandatory_review_not_documented"] == 2 and s["counts"]["status_rule_conflicts"] == 0
    ids = [r["prefix_id"] for r in gt.read_jsonl(out / "prefix_ground_truth.jsonl")]
    assert "K001@2" not in ids and "K001@3" not in ids and "K001@1" in ids
    assert any("no reviewer or review date" in w for w in s["warnings"])
    assert F.verify(priv, out)[0]


@pytest.mark.parametrize("what", ["flag_dropped", "review_undocumented"])
def test_mandatory_review_tampering_is_detected(tmp_path, what):
    priv, out, s = run(tmp_path, ALL_DECIDED, reviewer=True, status_rows=[["K001", 2, "LABELED"]])
    name = "prefix_ground_truth.jsonl" if what == "flag_dropped" else "human_adjudication.jsonl"
    p = out / name
    recs = gt.read_jsonl(p)
    if what == "flag_dropped":
        next(r for r in recs if r["mandatory_review"])["mandatory_review"] = None
        check = "mandatory_review_flag_retained"
    else:
        next(r for r in recs if r["mandatory_review"] and r["in_ground_truth"])["human_decision"]["reviewer"] = None
        check = "mandatory_review_documented_for_included"
    gt.write_jsonl(p, recs)
    man = json.loads((out / "FINAL_GT_MANIFEST.json").read_text())
    man["outputs"][name]["sha256"] = gt.sha256_file(p)
    (out / "FINAL_GT_MANIFEST.json").write_text(json.dumps(man))
    ok, res = F.verify(priv, out)
    assert not ok and res[check].startswith("FAIL"), res


def test_missing_status_precedence_decision_blocks(tmp_path):
    priv, approval = make_private(tmp_path, ALL_DECIDED)
    (priv / "DECISIONS.md").write_text((priv / "DECISIONS.md").read_text().replace(D079, ""))
    s = F.build(priv, priv / "final_gt", approval=approval, annotation_authorized=True, sessions_csv=None,
                repo_decisions=None, expected_items=None)
    assert s["readiness"] == "BLOCKED" and not s["checks"]["status_precedence_decision_recorded"]["passed"]


def test_missing_input_blocks_without_substitution(tmp_path):
    priv, approval = make_private(tmp_path, ALL_DECIDED)
    (priv / "pass_b_output.jsonl").rename(priv / "pass_b_output_old.jsonl")     # a similarly named file is not used
    out = priv / "final_gt"
    s = F.build(priv, out, approval=approval, annotation_authorized=True, sessions_csv=None, repo_decisions=None,
                expected_items=None)
    assert s["readiness"] == "BLOCKED" and "pass_b" in s["blockers"][0]
    assert gt.read_jsonl(out / "prefix_ground_truth.jsonl") == [] and gt.read_jsonl(out / "human_adjudication.jsonl") == []
    assert F.verify(priv, out)[0]


def test_guideline_hash_mismatch_blocks_ground_truth(tmp_path):
    priv, approval = make_private(tmp_path, ALL_DECIDED)
    stale = dict(approval, guideline_sha256="0" * 64)
    s = F.build(priv, priv / "final_gt", approval=stale, annotation_authorized=True, sessions_csv=None, repo_decisions=None,
                expected_items=None)
    assert s["readiness"] == "BLOCKED" and not s["checks"]["guideline_sha256_matches_approval"]["passed"]
    assert gt.read_jsonl(priv / "final_gt" / "prefix_ground_truth.jsonl") == []


def test_outdated_guideline_with_confirmed_cron_listing_blocks(tmp_path):
    priv, approval = make_private(tmp_path, ALL_DECIDED)
    old = GUIDELINE.replace("| PER-01 | cron listing | Persistence — suspicious |", "| PER-01 | cron listing | Persistence — confirmed |")
    (priv / "ANNOTATION_GUIDELINES.md").write_text(old)
    approval = dict(approval, guideline_sha256=gt.sha256_file(priv / "ANNOTATION_GUIDELINES.md"))
    d = (priv / "DECISIONS.md").read_text().split("`")
    (priv / "DECISIONS.md").write_text(f"| D-078 | `{approval['guideline_sha256']}` `{approval['sampling_report_sha256']}` |\n")
    m = json.loads((priv / "manifest.json").read_text())
    m["guideline"]["approval"] = approval
    (priv / "manifest.json").write_text(json.dumps(m))
    s = F.build(priv, priv / "final_gt", approval=approval, annotation_authorized=True, sessions_csv=None, repo_decisions=None,
                expected_items=None)
    assert s["readiness"] == "BLOCKED" and not s["checks"]["approved_cron_rules_in_guideline"]["passed"]


def test_invalid_pass_output_blocks(tmp_path):
    priv, approval = make_private(tmp_path, ALL_DECIDED)
    recs = gt.read_jsonl(priv / "pass_b_output.jsonl")
    recs[0]["prefixes"].pop()                          # a missing checkpoint judgment
    gt.write_jsonl(priv / "pass_b_output.jsonl", recs)
    s = F.build(priv, priv / "final_gt", approval=approval, annotation_authorized=True, sessions_csv=None, repo_decisions=None,
                expected_items=None)
    assert s["readiness"] == "BLOCKED" and not s["checks"]["pass_b_structure_and_validation"]["passed"]


def test_inputs_are_never_modified(tmp_path):
    priv, approval = make_private(tmp_path, ALL_DECIDED)
    before = {p.name: gt.sha256_file(p) for p in priv.iterdir() if p.is_file()}
    F.build(priv, priv / "final_gt", approval=approval, annotation_authorized=True, sessions_csv=None, repo_decisions=None,
                expected_items=None)
    assert {p.name: gt.sha256_file(p) for p in priv.iterdir() if p.is_file()} == before


def test_finalize_never_imports_the_classifier_or_model_code():
    tree = ast.parse((ROOT / "scripts/prefix_gt/finalize.py").read_text())
    mods = {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)} | {
        a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    assert not {m for m in mods if m and (m.startswith("ai_core.classifier") or m.split(".")[0] in
                                          ("torch", "transformers", "numpy", "openpyxl"))}
