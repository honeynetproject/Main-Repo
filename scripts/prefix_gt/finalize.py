"""Finalize the human-adjudicated prefix ground truth from the two annotation passes and the review workbook.

Reads (private directory, git-ignored; never written to):
  pass_a_output.jsonl, pass_b_output.jsonl, the adjudicated review workbook (.xlsx), ANNOTATION_GUIDELINES.md,
  manifest.json, key_map.json, work_items.jsonl, payloads.jsonl, SAMPLING_REPORT.md, DECISIONS.md

Writes (<private>/final_gt/, git-ignored):
  human_adjudication.jsonl   one record per unique prefix (all of them), whatever its resolution
  prefix_ground_truth.jsonl  only prefixes with a valid, explicit human `accept` or `correct`
  adjudication_report.md     integrity, statistics, quality findings, exclusions, readiness
  FINAL_GT_MANIFEST.json     input/output hashes, counts, validation results, readiness

Principles:
  * Nothing here annotates, resolves an A/B disagreement or chooses between passes. A prefix enters the ground
    truth only through an explicit human decision that passes validation. A missing decision is never inferred,
    and A/B agreement alone never counts as review.
  * An invalid decision is reported, not repaired: an `accept` of a disagreement is not turned into a `correct`.
  * Status is recomputed from the accepted labels with the owner's status precedence (D-079, clarifying D-078):
    LABELED if any label is confirmed, SUSPICIOUS_ONLY only when every label is suspicious. A prefix whose only
    Persistence evidence is a cron listing (PER-01) keeps its mandatory_review flag and enters the ground truth
    only through a documented human review (reviewer and date recorded). The pass outputs are still validated
    against guideline v1.0 as written (gt.validate_pass_output). A status a workbook asks for that contradicts the
    precedence leaves the
    prefix unresolved instead of silently picking one side.
  * Labels come only from pass evidence or from explicit, evidence-backed corrections. Harmless is never
    inferred from the absence of attack behaviour; an empty label set stays empty (INSUFFICIENT_EVIDENCE).
  * No raw command, decoded payload, session identifier or key mapping is written. The key map is read only to
    restore each item's split.

Run with any interpreter that has the standard library (.venv or .venv-ml):
  python -m scripts.prefix_gt.finalize build  [--private-dir D] [--out-dir D] [--annotator-guideline-copy F ...]
                                              [--reference-pass-a F] [--reference-pass-b F]
  python -m scripts.prefix_gt.finalize verify [--private-dir D] [--out-dir D]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import zipfile
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from scripts.prefix_gt import gt

ROOT = gt.ROOT
SCHEMA_ADJUDICATION = "phase10-prefix-gt-adjudication/1.1"   # 1.1: D-079 status precedence, mandatory-review fields
SCHEMA_GROUND_TRUTH = "phase10-prefix-ground-truth/1.1"     # 1.1: status_rule, mandatory_review_documented
SCHEMA_MANIFEST = "phase10-final-gt-manifest/1.0"
PROJECT_ID = "autonomous-cyber-deception-platform/phase10-prefix-ground-truth"
EXPECTED_ITEMS = 120

INPUT_FILES = {
    "pass_a": "pass_a_output.jsonl",
    "pass_b": "pass_b_output.jsonl",
    "workbook": "Pass_AB_Review_Workbook_Adjudicated_Provisional.xlsx",
    "guideline": "ANNOTATION_GUIDELINES.md",
    "manifest": "manifest.json",
    "key_map": "key_map.json",
    "work_items": "work_items.jsonl",
    "payloads": "payloads.jsonl",
    "sampling_report": "SAMPLING_REPORT.md",
    "decisions": "DECISIONS.md",
}
OUTPUT_FILES = ("human_adjudication.jsonl", "prefix_ground_truth.jsonl", "adjudication_report.md",
                "FINAL_GT_MANIFEST.json")
SPLIT_NAMES = {"val": "validation", "test": "test"}

# Workbook decision values. `accept_both` is the workbook's spelling of `accept` (both passes' identical
# proposal is accepted); it is mapped explicitly and reported, never guessed.
DECISION_ALIASES = {"accept": "accept", "accept_both": "accept", "correct": "correct", "ambiguous": "ambiguous",
                    "needs_further_review": "needs_further_review"}
NONSTANDARD_DECISIONS = {"accept_both"}

GT_ACCEPTED = "GROUND_TRUTH_ACCEPTED"
GT_CORRECTED = "GROUND_TRUTH_CORRECTED"
EXCLUDED_AMBIGUOUS = "EXCLUDED_AMBIGUOUS"
EXCLUDED_NEEDS_REVIEW = "EXCLUDED_NEEDS_FURTHER_REVIEW"
NOT_REVIEWED = "NOT_REVIEWED"
UNRESOLVED_MISSING = "UNRESOLVED_MISSING_DECISION"
UNRESOLVED_INVALID = "UNRESOLVED_INVALID_DECISION"
UNRESOLVED_RATIONALE = "UNRESOLVED_MISSING_RATIONALE"
UNRESOLVED_UNSUPPORTED = "UNRESOLVED_UNSUPPORTED_CORRECTION"
UNRESOLVED_RULE_CONFLICT = "UNRESOLVED_STATUS_RULE_CONFLICT"
UNRESOLVED_SOURCE = "UNRESOLVED_SOURCE_MISMATCH"
UNRESOLVED_MANDATORY = "UNRESOLVED_MANDATORY_REVIEW_NOT_DOCUMENTED"
RESOLUTIONS = (GT_ACCEPTED, GT_CORRECTED, EXCLUDED_AMBIGUOUS, EXCLUDED_NEEDS_REVIEW, NOT_REVIEWED,
               UNRESOLVED_MISSING, UNRESOLVED_INVALID, UNRESOLVED_RATIONALE, UNRESOLVED_UNSUPPORTED,
               UNRESOLVED_RULE_CONFLICT, UNRESOLVED_MANDATORY, UNRESOLVED_SOURCE)
IN_GROUND_TRUTH = (GT_ACCEPTED, GT_CORRECTED)
INVALID_DECISION = (UNRESOLVED_INVALID, UNRESOLVED_RATIONALE, UNRESOLVED_UNSUPPORTED)

QUEUE_SHEET = "Human_Review_Queue"
QUEUE_REQUIRED = ("item_key", "checkpoint_k", "PASS_A_labels", "PASS_B_labels", "review_decision", "accepted_labels",
                  "reviewer_notes", "decision_rule")
REVIEWER_COLUMNS = ("review_decision", "accepted_labels", "reviewer_notes", "decision_rule", "reviewer",
                    "review_date")
STATUS_SHEET = "Status_Corrections"
COMPARISON_SHEET = "Prefix_Comparison"
COMMAND_DIFF_SHEET = "Command_Evidence_Diffs"
HASH_SHEET = "Integrity_Hashes"

_TECHNIQUE = re.compile(r"^T\d{4}(?:\.\d{3})?$")
_HEX64 = re.compile(r"\b[0-9a-f]{64}\b")
_PLACEHOLDER_NOTES = {"", "-", "--", "n/a", "na", "none", "ok", "okay", "tbd", "todo", "x", "?", "see above"}
MIN_RATIONALE_CHARS = 12
_LABEL_ALT = "|".join(re.escape(l) for l in sorted(gt.LABELS, key=len, reverse=True))
_LABEL_PART = re.compile(
    r"^(?P<label>[A-Za-z][A-Za-z ]*?)(?:\[(?P<strength>[a-z]+)\])?(?:/(?P<mapping>[A-Z]{3}-\d{2}|UNLISTED))?"
    r"(?:/(?P<technique>T\d{4}(?:\.\d{3})?))?(?:\s+cmds:\s*(?P<cmds>\d+(?:\s*,\s*\d+)*))?$")
EMPTY_LABEL_CELLS = {"(no labels)", "insufficient_evidence", "no labels", "none", "[]"}


STATUS_RULE = "D-079"
STATUS_RULE_TEXT = ("D-079 (clarifies D-078): LABELED if any supported label is confirmed; SUSPICIOUS_ONLY only when "
                    "every supported label is suspicious; INSUFFICIENT_EVIDENCE when there is none. Persistence resting "
                    "only on a cron listing (PER-01) keeps mandatory_review but does not override a confirmed label.")
_REVIEW_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class InputMissing(RuntimeError):
    pass


def final_status(label_strengths: Mapping[str, str]) -> str:
    """D-079 status precedence for the final ground truth. gt.expected_status keeps guideline v1.0's wording (its
    cron-listing override) because it validates pass outputs that were annotated under v1.0."""
    return gt.expected_status(label_strengths, False)


def undocumented_review(human_decision: Optional[Mapping]) -> List[str]:
    """What a review record lacks to document who reviewed and when (the project's review record format)."""
    hd = human_decision or {}
    missing = []
    if not (hd.get("reviewer") or "").strip():
        missing.append("reviewer")
    if not _REVIEW_DATE.match((hd.get("review_date") or "").strip()):
        missing.append("review date")
    return missing


# ---- small helpers -----------------------------------------------------------------------------------------
def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def rel(p: Path) -> str:
    """Path relative to the repository root (with ../ for files outside it, e.g. an annotator's workspace)."""
    return os.path.relpath(Path(p).resolve(), ROOT)


def prefix_id(key: str, k: int) -> str:
    return f"{key}@{k}"


FULL_GROUP = "full session (k=n, not a numbered checkpoint)"


def checkpoint_group(k: int, n: int) -> str:
    return f"k={k}" if k in gt.CHECKPOINTS else FULL_GROUP


def group_order(g: str):
    return (1, 0) if g == FULL_GROUP else (0, int(g[2:]))


def compact_prefixes(pids: Iterable[str]) -> str:
    by = defaultdict(list)
    for pid in pids:
        key, k = pid.split("@")
        by[key].append(int(k))
    return "; ".join(f"{key} k={','.join(map(str, sorted(ks)))}" for key, ks in sorted(by.items())) or "none"


# ---- read-only XLSX reader (standard library; the workbook is never written) --------------------------------
_XNS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
_RNS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"


def _xml(z: zipfile.ZipFile, name: str) -> ET.Element:
    data = z.read(name)
    if b"<!DOCTYPE" in data or b"<!ENTITY" in data:
        raise ValueError(f"workbook part {name} declares a DOCTYPE/ENTITY; refused")
    return ET.fromstring(data)


def _col_index(ref: str) -> int:
    n = 0
    for ch in re.match(r"[A-Z]+", ref).group():
        n = n * 26 + ord(ch) - 64
    return n - 1


def read_xlsx(path: Path) -> Dict[str, dict]:
    """{sheet name: {"rows": [[cell values]], "formulas": [(ref, formula)], "state": visibility}} in workbook
    order. Values: str, int, float, bool or None (cached values for formula cells)."""
    with zipfile.ZipFile(path) as z:
        names = set(z.namelist())
        shared: List[str] = []
        if "xl/sharedStrings.xml" in names:
            for si in _xml(z, "xl/sharedStrings.xml").findall("m:si", _XNS):
                shared.append("".join(t.text or "" for t in si.iter(f"{{{_XNS['m']}}}t")))
        wb = _xml(z, "xl/workbook.xml")
        rels = _xml(z, "xl/_rels/workbook.xml.rels")
        target = {r.get("Id"): r.get("Target") for r in rels}
        out: Dict[str, dict] = {}
        for sh in wb.find("m:sheets", _XNS):
            t = target[sh.get(f"{{{_RNS}}}id")]
            part = t.lstrip("/") if t.startswith("/") else "xl/" + t
            root = _xml(z, part)
            rows, formulas = [], []
            data = root.find("m:sheetData", _XNS)
            for r in (data if data is not None else []):
                vals = {}
                for c in r.findall("m:c", _XNS):
                    typ = c.get("t")
                    f = c.find("m:f", _XNS)
                    if f is not None:
                        formulas.append((c.get("r"), f.text))
                    if typ == "inlineStr":
                        v = "".join(x.text or "" for x in c.iter(f"{{{_XNS['m']}}}t"))
                    else:
                        ve = c.find("m:v", _XNS)
                        v = None if ve is None else ve.text
                        if v is not None:
                            if typ == "s":
                                v = shared[int(v)]
                            elif typ == "b":
                                v = v == "1"
                            elif typ in (None, "n"):
                                v = float(v) if any(ch in v for ch in ".eE") else int(v)
                    vals[_col_index(c.get("r"))] = v
                rows.append([vals.get(i) for i in range(max(vals) + 1)] if vals else [])
            out[sh.get("name")] = {"rows": rows, "formulas": formulas, "state": sh.get("state") or "visible"}
    return out


def sheet_records(sheet: Mapping) -> Tuple[List[str], List[dict]]:
    rows = sheet["rows"]
    if not rows:
        return [], []
    header = [str(h).strip() if h is not None else "" for h in rows[0]]
    recs = []
    for r in rows[1:]:
        if not any(v not in (None, "") for v in r):
            continue
        recs.append({h: (r[i] if i < len(r) else None) for i, h in enumerate(header) if h})
    return header, recs


def cell_text(v) -> str:
    return "" if v is None else str(v).strip()


def cell_int(v) -> Optional[int]:
    if isinstance(v, bool):
        return None
    if isinstance(v, int):
        return v
    if isinstance(v, float) and v.is_integer():
        return int(v)
    s = cell_text(v)
    return int(s) if s.isdigit() else None


# ---- label cells -------------------------------------------------------------------------------------------
def format_prefix_labels(prefix: Optional[Mapping]) -> str:
    """The workbook's rendering of one pass's prefix labels (used to check that the workbook shows the supplied
    pass data): `Label[strength]/MAP/TECH cmds:1,2; ...` or `(no labels)`."""
    if not prefix or not prefix.get("labels"):
        return "(no labels)"
    parts = []
    for e in sorted(prefix["labels"], key=lambda e: e["label"]):
        s = f"{e['label']}[{e['strength']}]/{e.get('mapping_id')}"
        if e.get("technique"):
            s += f"/{e['technique']}"
        parts.append(s + " cmds:" + ",".join(map(str, e.get("evidence_commands") or [])))
    return "; ".join(parts)


def parse_label_cell(text) -> dict:
    """A reviewer's accepted/corrected label cell. Returns {"kind": "empty_cell"|"unresolved"|"no_labels"|
    "labels", "labels": [{"label", "strength", "mapping_id", "technique", "cmds"}], "errors": [...]}.
    Accepted forms: the workbook rendering, bare label names separated by ';' or '|', `(no labels)` or
    `INSUFFICIENT_EVIDENCE`. A cell holding two candidates (`||`) or starting with UNRESOLVED is not a label set."""
    s = cell_text(text)
    if not s:
        return {"kind": "empty_cell", "labels": [], "errors": []}
    if s.upper().startswith("UNRESOLVED") or "||" in s:
        return {"kind": "unresolved", "labels": [], "errors": []}
    if s.lower() in EMPTY_LABEL_CELLS:
        return {"kind": "no_labels", "labels": [], "errors": []}
    labels, errors = [], []
    for part in [p.strip() for p in re.split(r"[;|]", s) if p.strip()]:
        m = _LABEL_PART.match(part)
        if not m:
            errors.append(f"unparseable label entry {part[:60]!r}")
            continue
        lab = m.group("label").strip()
        if lab not in gt.LABELS:
            errors.append(f"label outside the seven-label set: {lab[:40]!r}")
            continue
        st = m.group("strength")
        if st is not None and st not in gt.STRENGTHS:
            errors.append(f"{lab}: strength {st!r} is not confirmed/suspicious")
            continue
        cmds = [int(x) for x in re.split(r"\s*,\s*", m.group("cmds"))] if m.group("cmds") else None
        labels.append({"label": lab, "strength": st, "mapping_id": m.group("mapping"),
                       "technique": m.group("technique"), "cmds": cmds})
    names = [l["label"] for l in labels]
    if len(names) != len(set(names)):
        errors.append("a label is listed twice")
    return {"kind": "labels", "labels": labels, "errors": errors}


def meaningful_rationale(notes: str) -> bool:
    s = cell_text(notes)
    return len(s) >= MIN_RATIONALE_CHARS and s.lower() not in _PLACEHOLDER_NOTES


# ---- pass evidence -----------------------------------------------------------------------------------------
def prefix_of(rec: Optional[Mapping], k: int) -> Optional[Mapping]:
    for p in (rec or {}).get("prefixes", []):
        if p.get("k") == k:
            return p
    return None


def command_entries(rec: Optional[Mapping], label: str, upto: int) -> Dict[int, List[Mapping]]:
    """Command-evidence entries carrying `label` among commands 1..upto of one pass."""
    out: Dict[int, List[Mapping]] = defaultdict(list)
    for ce in (rec or {}).get("command_evidence", []):
        i = ce.get("i")
        if isinstance(i, int) and 1 <= i <= upto:
            for e in ce.get("labels", []):
                if e.get("label") == label:
                    out[i].append(e)
    return out


def evidence_refs(label: str, strength: str, k: int, recs: Mapping[str, Mapping],
                  prefixes: Mapping[str, Optional[Mapping]], extra: Optional[Mapping] = None) -> dict:
    """References (never text) supporting one accepted label: every evidence command cited for it at this
    checkpoint by either pass (or by the reviewer), with the mapping ids and techniques each pass recorded."""
    cited: Dict[int, set] = defaultdict(set)
    for src, p in prefixes.items():
        for e in (p or {}).get("labels", []):
            if e.get("label") == label:
                for i in e.get("evidence_commands") or []:
                    cited[i].add(src)
    if extra and extra.get("cmds"):
        for i in extra["cmds"]:
            cited[i].add("reviewer")
    cmds = []
    for i in sorted(cited):
        mids, techs, sts = set(), set(), set()
        for src in ("pass_a", "pass_b"):
            for e in command_entries(recs.get(src), label, k).get(i, []):
                mids.add(e.get("mapping_id"))
                if e.get("technique"):
                    techs.add(e["technique"])
                sts.add(e.get("strength"))
        if extra and extra.get("cmds") and i in extra["cmds"] and extra.get("mapping_id"):
            mids.add(extra["mapping_id"])
            if extra.get("technique"):
                techs.add(extra["technique"])
        cmds.append({"i": i, "cited_by": sorted(cited[i]), "mapping_ids": sorted(m for m in mids if m),
                     "techniques": sorted(techs), "strengths": sorted(s for s in sts if s)})
    return {"label": label, "strength": strength, "commands": cmds}


def pass_evidence(prefix: Optional[Mapping]) -> Dict[str, dict]:
    """One pass's prefix-level references per label (mapping id, technique, evidence command numbers)."""
    return {e["label"]: {"strength": e.get("strength"), "mapping_id": e.get("mapping_id"),
                         "technique": e.get("technique"), "evidence_commands": e.get("evidence_commands") or []}
            for e in (prefix or {}).get("labels", []) if e.get("label")}


def persistence_support(recs: Mapping[str, Mapping], k: int) -> Dict[str, List[str]]:
    return {src: sorted(m for m in gt.persistence_mappings(recs.get(src) or {}, k) if m) for src in ("pass_a", "pass_b")}


# ---- one prefix ----------------------------------------------------------------------------------------------
def adjudicate_prefix(item: Mapping, k: int, split: str, rec_a: Optional[Mapping], rec_b: Optional[Mapping],
                      row: Optional[Mapping], *, mapping: Mapping[str, Mapping[str, str]],
                      status_instruction: Optional[str] = None, source_issues: Sequence[str] = (),
                      duplicate_rows: int = 1, raw_texts: Sequence[str] = (),
                      statements: Optional[Mapping[int, Sequence[str]]] = None) -> dict:
    """The adjudication record of one prefix. `row` is its review-queue row (None = not in the queue);
    `status_instruction` a status the workbook requires for it; `source_issues` reasons the workbook's view of
    this prefix may not be the supplied pass data; `statements` the item's commands and decoded payload
    statements by command number (used to check evidence a reviewer adds in a correction)."""
    key = item["item_key"]
    n = item["n_commands"]
    recs = {"pass_a": rec_a, "pass_b": rec_b}
    pa, pb = prefix_of(rec_a, k), prefix_of(rec_b, k)
    cron_a = gt.persistence_only_from_cron_listing(rec_a, k) if rec_a else False
    cron_b = gt.persistence_only_from_cron_listing(rec_b, k) if rec_b else False
    merged = gt.merge_prefix(pa, pb, cron_a, cron_b)
    out = {
        "schema": SCHEMA_ADJUDICATION, "prefix_id": prefix_id(key, k), "item_key": key, "split": split,
        "checkpoint_k": k, "n_commands": n, "is_full_session_checkpoint": k == n,
        "checkpoint_group": checkpoint_group(k, n),
        "pass_a": {"labels": merged["pass_a_labels"], "status": merged["pass_a_status"],
                   "confidence": (pa or {}).get("confidence"), "evidence": pass_evidence(pa),
                   "persistence_only_from_cron_listing": cron_a},
        "pass_b": {"labels": merged["pass_b_labels"], "status": merged["pass_b_status"],
                   "confidence": (pb or {}).get("confidence"), "evidence": pass_evidence(pb),
                   "persistence_only_from_cron_listing": cron_b},
        "merge": {"status": merged["annotation_status"], "agreed_labels": merged["agreed_labels"],
                  "proposed_label_strengths": merged["prefix_label_strengths"],
                  "disagreement_labels": merged["disagreement_labels"],
                  "strength_disagreement_labels": merged["strength_disagreement_labels"],
                  "mandatory_review": merged["mandatory_review"]},
        "persistence_support_mapping_ids": persistence_support(recs, k),
        "in_review_queue": row is not None,
        "review_priority": cell_text((row or {}).get("review_priority")) or None,
        "review_flags": cell_text((row or {}).get("review_flags")) or None,
        "human_decision": None, "status_instruction": status_instruction,
        "final_labels": None, "final_label_strengths": None, "evidence": None, "recomputed_status": None,
        "persistence_only_from_cron_listing": None, "mandatory_review": None,
        "mandatory_review_documented": None, "status_rule": STATUS_RULE,
        "resolution_status": None, "in_ground_truth": False, "exclusion_reason": None,
        "validation_errors": [], "warnings": [], "guideline_version": gt.GUIDELINE_VERSION,
    }

    def finish(resolution: str, reason: Optional[str] = None) -> dict:
        out["resolution_status"] = resolution
        out["in_ground_truth"] = resolution in IN_GROUND_TRUTH
        out["exclusion_reason"] = None if out["in_ground_truth"] else reason
        return out

    if row is None:
        return finish(NOT_REVIEWED, "no human review decision exists for this prefix (it is not in the review "
                                    "queue); A/B agreement alone is not review")
    recorded = cell_text(row.get("review_decision"))
    notes = cell_text(row.get("reviewer_notes"))
    note_problems = gt.sanitization_problems(notes, raw_texts) if notes else []
    if note_problems:
        out["warnings"].append(f"reviewer note withheld: it failed the sanitization check {note_problems}")
    out["human_decision"] = {
        "recorded_value": recorded or None,
        "decision": DECISION_ALIASES.get(recorded.lower()) if recorded else None,
        "decision_value_nonstandard": recorded.lower() in NONSTANDARD_DECISIONS,
        "accepted_labels_cell": cell_text(row.get("accepted_labels")) if not note_problems else
        "[withheld with the note]",
        "reviewer_notes": notes if not note_problems else "[withheld: failed the sanitization check]",
        "decision_rule": cell_text(row.get("decision_rule")) or None,
        "reviewer": cell_text(row.get("reviewer")) or None,
        "review_date": cell_text(row.get("review_date")) or None,
    }
    if note_problems:
        out["validation_errors"].append("reviewer note carries raw attacker content")
    decision = out["human_decision"]["decision"]
    if duplicate_rows > 1:
        out["validation_errors"].append(f"{duplicate_rows} review rows exist for this prefix")
        return finish(UNRESOLVED_INVALID, f"{duplicate_rows} review rows for one prefix; no single decision")
    if not recorded:
        return finish(UNRESOLVED_MISSING, "the review row has no decision; none is inferred")
    if decision is None:
        out["validation_errors"].append(f"decision value {recorded[:40]!r} is not a recognised review decision")
        return finish(UNRESOLVED_INVALID, f"unrecognised decision value {recorded[:40]!r}")

    # the workbook must show the supplied pass data for this prefix
    shown_a, shown_b = cell_text(row.get("PASS_A_labels")), cell_text(row.get("PASS_B_labels"))
    mismatch = []
    if shown_a != format_prefix_labels(pa):
        mismatch.append("PASS_A_labels differ from the supplied pass A output")
    if shown_b != format_prefix_labels(pb):
        mismatch.append("PASS_B_labels differ from the supplied pass B output")
    issues = mismatch + list(source_issues)

    if decision in ("ambiguous", "needs_further_review"):
        if not meaningful_rationale(notes):
            out["warnings"].append("no meaningful reviewer rationale recorded")
        if issues:
            out["warnings"].extend(issues)
        res = EXCLUDED_AMBIGUOUS if decision == "ambiguous" else EXCLUDED_NEEDS_REVIEW
        return finish(res, f"human decision '{decision}'" + (f": {notes}" if notes and not note_problems else
                                                              " (no rationale recorded)"))
    if note_problems:
        return finish(UNRESOLVED_INVALID, "the reviewer note failed the sanitization check")
    if issues:
        out["validation_errors"].extend(issues)
        return finish(UNRESOLVED_SOURCE, "the workbook decision was made on data that differs from the supplied "
                                         "pass outputs: " + "; ".join(issues))
    cell = parse_label_cell(row.get("accepted_labels"))

    if decision == "accept":
        if merged["annotation_status"] == "DISAGREEMENT":
            out["validation_errors"].append(
                "accept of an A/B disagreement (labels differ: " + ", ".join(merged["disagreement_labels"]) + ")")
            return finish(UNRESOLVED_INVALID, "'accept' cannot resolve an A/B disagreement; an explicit "
                                              "correction is required (not converted)")
        if cell["kind"] == "unresolved":
            out["validation_errors"].append("accepted_labels cell marks the prefix unresolved")
            return finish(UNRESOLVED_INVALID, "'accept' with an accepted_labels cell that says UNRESOLVED")
        if cell["errors"]:
            out["validation_errors"].extend(cell["errors"])
            return finish(UNRESOLVED_INVALID, "accepted_labels cell is not a valid label set")
        strengths = dict(merged["prefix_label_strengths"])
        if cell["kind"] in ("labels", "no_labels"):
            given = {l["label"]: l["strength"] for l in cell["labels"]}
            if set(given) != set(strengths):
                out["validation_errors"].append("accepted labels differ from the agreed proposal")
                return finish(UNRESOLVED_INVALID, "'accept' with labels that differ from the proposal; that is a "
                                                  "correction, which needs 'correct' and a rationale")
            bad = [l for l, s in given.items() if s is not None and s != strengths[l]]
            if bad:
                out["validation_errors"].append(f"accepted strengths differ from the proposal for {bad}")
                return finish(UNRESOLVED_INVALID, "'accept' with strengths that differ from the proposal")
        cron_only = cron_a or cron_b
        labels = sorted(strengths)
        evidence = [evidence_refs(l, strengths[l], k, recs, {"pass_a": pa, "pass_b": pb}) for l in labels]
        resolution = GT_ACCEPTED
    else:  # correct
        if cell["kind"] in ("empty_cell", "unresolved"):
            out["validation_errors"].append("'correct' without an explicit corrected label set")
            return finish(UNRESOLVED_INVALID, "'correct' needs an explicit corrected label set")
        if cell["errors"]:
            out["validation_errors"].extend(cell["errors"])
            return finish(UNRESOLVED_INVALID, "corrected label set is invalid: " + "; ".join(cell["errors"]))
        if not meaningful_rationale(notes):
            out["validation_errors"].append("correction has no meaningful reviewer rationale")
            return finish(UNRESOLVED_RATIONALE, "a correction needs a reviewer rationale")
        strengths, evidence, unsupported, beyond = {}, [], [], []
        support_ids: Dict[str, set] = {}
        for entry in cell["labels"]:
            lab = entry["label"]
            ids: set = set()
            st: Optional[str] = None
            if entry["cmds"]:
                outside = [i for i in entry["cmds"] if i < 1 or i > k]
                if outside:
                    beyond.append(f"{lab} cites command(s) {outside} outside 1..{k}")
                    continue
            if entry["mapping_id"]:
                mid = entry["mapping_id"]
                if mid == "UNLISTED":
                    st = "suspicious"
                elif mid in mapping and lab in mapping[mid]:
                    st = mapping[mid][lab]
                else:
                    unsupported.append(f"{lab}: mapping {mid} does not exist or does not support this label")
                    continue
                if not entry["cmds"]:
                    unsupported.append(f"{lab}: mapping {mid} given without evidence commands")
                    continue
                if statements is not None:
                    contradicted = [i for i in entry["cmds"] if detector_agrees(mid, statements.get(i, [])) is False]
                    if contradicted:
                        unsupported.append(f"{lab}: {mid} is not matched by the guideline's detector at command(s) "
                                           f"{contradicted}")
                        continue
                ids.add(mid)
            else:
                pass_ev = {**command_entries(rec_a, lab, k)}
                for i, es in command_entries(rec_b, lab, k).items():
                    pass_ev.setdefault(i, []).extend(es)
                if entry["cmds"]:
                    missing = [i for i in entry["cmds"] if i not in pass_ev]
                    if missing:
                        unsupported.append(f"{lab}: cited command(s) {missing} carry no {lab} evidence in either pass")
                        continue
                    pass_ev = {i: pass_ev[i] for i in entry["cmds"]}
                if not pass_ev:
                    unsupported.append(f"{lab}: no evidence for it in commands 1..{k} in either pass, and none given")
                    continue
                for es in pass_ev.values():
                    for e in es:
                        st = gt._stronger(st, e.get("strength")) if st else e.get("strength")
                        ids.add(e.get("mapping_id"))
            if entry["strength"] and entry["strength"] != st:
                unsupported.append(f"{lab}: stated strength {entry['strength']!r} but the evidence gives {st!r}")
                continue
            strengths[lab] = st
            support_ids[lab] = {i for i in ids if i}
            evidence.append(evidence_refs(lab, st, k, recs, {"pass_a": pa, "pass_b": pb}, extra=entry))
        if beyond:
            out["validation_errors"].extend(beyond)
            return finish(UNRESOLVED_INVALID, "correction cites evidence beyond the checkpoint: " + "; ".join(beyond))
        if unsupported:
            out["validation_errors"].extend(unsupported)
            return finish(UNRESOLVED_UNSUPPORTED, "corrected label(s) not supported by evidence visible at this "
                                                  "checkpoint: " + "; ".join(unsupported))
        cron_only = "Persistence" in strengths and support_ids.get("Persistence") == {gt.CRON_LISTING_MAPPING}
        labels = sorted(strengths)
        evidence.sort(key=lambda e: e["label"])
        resolution = GT_CORRECTED

    status = final_status(strengths)
    mandatory = bool(cron_only and "Persistence" in strengths)
    missing_review = undocumented_review(out["human_decision"]) if mandatory else []
    out.update(final_labels=labels, final_label_strengths=strengths, evidence=evidence, recomputed_status=status,
               persistence_only_from_cron_listing=mandatory,
               mandatory_review=gt.MANDATORY_REVIEW_CRON if mandatory else None,
               mandatory_review_documented=(not missing_review) if mandatory else None)
    if status_instruction and status_instruction != status:
        out["validation_errors"].append(f"workbook requires status {status_instruction}; the {STATUS_RULE} status "
                                        f"precedence gives {status}")
        return finish(UNRESOLVED_RULE_CONFLICT,
                      f"status conflict: the workbook requires {status_instruction}, the {STATUS_RULE} precedence gives "
                      f"{status}; the owner must decide which governs")
    if status_instruction:
        out["warnings"].append(f"workbook status instruction {status_instruction} agrees with the recomputed status")
    if missing_review:
        out["validation_errors"].append("mandatory review (Persistence only from a cron listing, PER-01) is not "
                                        "documented: the review row records no " + " or ".join(missing_review))
        return finish(UNRESOLVED_MANDATORY,
                      "mandatory review not established: Persistence rests only on a cron listing (PER-01, D-078/"
                      "D-079) and the review row records no " + " or ".join(missing_review) + "; excluded pending a "
                      "documented human review")
    return finish(resolution)


def ground_truth_record(adj: Mapping) -> dict:
    hd = adj["human_decision"] or {}
    return {
        "schema": SCHEMA_GROUND_TRUTH, "prefix_id": adj["prefix_id"], "item_key": adj["item_key"],
        "split": adj["split"], "checkpoint_k": adj["checkpoint_k"], "n_commands": adj["n_commands"],
        "is_full_session_checkpoint": adj["is_full_session_checkpoint"],
        "labels": adj["final_labels"], "label_strengths": adj["final_label_strengths"], "evidence": adj["evidence"],
        "status": adj["recomputed_status"], "status_rule": STATUS_RULE,
        "status_source": "recomputed from the accepted labels with the D-079 status precedence",
        "persistence_only_from_cron_listing": adj["persistence_only_from_cron_listing"],
        "mandatory_review": adj["mandatory_review"], "mandatory_review_documented": adj["mandatory_review_documented"],
        "human_decision": hd.get("decision"), "human_decision_recorded_value": hd.get("recorded_value"),
        "resolution_status": adj["resolution_status"], "guideline_version": adj["guideline_version"],
    }


# ---- evidence cross-check (independent detectors; warnings only) ---------------------------------------------
def item_statements(item: Mapping, payload_text: Mapping[str, str]) -> Dict[int, List[str]]:
    out = {}
    for c in item["commands"]:
        st = [c["raw"]]
        pid = c.get("decoded_payload")
        if pid and payload_text.get(pid):
            st += [s for s in re.split(r"[\n;]", payload_text[pid]) if s.strip()]
        out[c["i"]] = st
    return out


def detector_agrees(mapping_id: str, statements: Sequence[str]) -> Optional[bool]:
    """The guideline's documented detectors (§13) for the contested mappings; None = no detector."""
    if mapping_id == "PER-01":
        return gt.crontab_use(statements) == "listing_only"
    if mapping_id == "PER-09":
        return gt.crontab_use(statements) == "edits_or_other"
    if mapping_id in ("PER-02", "PER-03"):
        forms = {gt.ssh_form(s) for s in statements}
        return bool(forms & ({"key_write", "delete"} if mapping_id == "PER-02" else {"prepare"}))
    if mapping_id == "EXE-07":
        return gt.download_use(statements, "curl") is not None
    if mapping_id == "HAR-01":
        return any(gt.SCP_SINK.search(s) for s in statements)
    return None


# ---- whole run -------------------------------------------------------------------------------------------------
def input_paths(private: Path, workbook: Optional[str] = None) -> Dict[str, Path]:
    names = dict(INPUT_FILES)
    if workbook:
        names["workbook"] = workbook
    return {k: private / v for k, v in names.items()}


def _check(results: dict, name: str, ok: bool, detail: str = "") -> bool:
    results[name] = {"passed": bool(ok), "detail": detail}
    return bool(ok)


def git_state() -> dict:
    def run(*args):
        try:
            return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, timeout=20).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            return None
    status = run("status", "--porcelain")
    return {"commit": run("rev-parse", "HEAD"), "branch": run("branch", "--show-current"),
            "uncommitted_changes": None if status is None else bool(status),
            "note": "the exporter and its tests are uncommitted working-tree files" if status else None}


def compare_reference(supplied: Path, reference: Path) -> dict:
    """Record-level description of how a supplied pass file differs from the file the workbook audited:
    which items and which field paths (values only for short structured fields, lengths for free text)."""
    a = supplied.read_text(encoding="utf-8").splitlines()
    b = reference.read_text(encoding="utf-8").splitlines()
    diffs = []

    def walk(x, y, path):
        if type(x) is not type(y):
            diffs.append({"path": path, "change": "type"})
        elif isinstance(x, dict):
            for kk in sorted(set(x) | set(y)):
                if x.get(kk) != y.get(kk):
                    walk(x.get(kk), y.get(kk), f"{path}.{kk}")
        elif isinstance(x, list) and len(x) == len(y):
            for i, (u, v) in enumerate(zip(x, y)):
                walk(u, v, f"{path}[{i}]")
        elif x != y:
            leaf = path.rsplit(".", 1)[-1]
            if leaf in ("technique", "mapping_id", "label", "strength", "status", "confidence", "k", "i"):
                diffs.append({"path": path, "audited_value": y, "supplied_value": x})
            else:
                diffs.append({"path": path, "audited_length": len(str(y)), "supplied_length": len(str(x))})

    items = []
    for la, lb in zip(a, b):
        if la != lb:
            ja, jb = json.loads(la), json.loads(lb)
            diffs = []
            walk(ja, jb, "")
            items.append({"item_key": ja.get("item_key"), "differences": diffs})
    return {"reference_file": rel(reference), "reference_sha256": gt.sha256_file(reference),
            "records_supplied": len(a), "records_reference": len(b),
            "records_identical": sum(x == y for x, y in zip(a, b)), "differing_items": items}


def build(private: Path, out_dir: Path, *, workbook: Optional[str] = None, approval: Optional[Mapping] = None,
          annotation_authorized: Optional[bool] = None, annotator_guideline_copies: Sequence[Path] = (),
          reference_passes: Optional[Mapping[str, Path]] = None, now: Optional[str] = None,
          sessions_csv: Optional[Path] = gt.OUT / "sessions.csv",
          repo_decisions: Optional[Path] = ROOT / "docs/DECISIONS.md",
          expected_items: Optional[int] = EXPECTED_ITEMS) -> dict:
    """Run every phase and write the four outputs. Returns a summary (readiness, counts, checks).
    `sessions_csv` (the committed sample list) cross-checks each item's split and `repo_decisions` the private
    DECISIONS.md copy; None skips either check. `expected_items` is the sample size (None: no size check)."""
    approval = dict(approval or gt.GUIDELINE_APPROVAL)
    annotation_authorized = gt.ANNOTATION_AUTHORIZED if annotation_authorized is None else annotation_authorized
    paths = input_paths(private, workbook)
    checks: dict = {}
    blockers: List[str] = []
    warnings: List[str] = []
    findings: Dict[str, list] = defaultdict(list)
    out_dir.mkdir(parents=True, exist_ok=True)
    generated = now or datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")

    missing = [f"{k}: {rel(p)}" for k, p in paths.items() if not p.is_file()]
    if not _check(checks, "inputs_present", not missing,
                  "; ".join(missing) if missing else f"all {len(paths)} input files present"):
        blockers.append("required input file(s) missing (no substitute used): " + "; ".join(missing))
        summary = {"readiness": "BLOCKED", "blockers": blockers, "warnings": warnings, "checks": checks,
                   "counts": {}, "input_sha256": {k: gt.sha256_file(p) for k, p in paths.items() if p.is_file()},
                   "generated_utc": generated, "approval": approval}
        _write_blocked_without_inputs(out_dir, summary, paths)
        return summary
    input_sha = {k: gt.sha256_file(p) for k, p in paths.items()}
    before = dict(input_sha)

    # ---- Phase A: guideline approval and source integrity -------------------------------------------------
    manifest = json.loads(paths["manifest"].read_text(encoding="utf-8"))
    m_appr = (manifest.get("guideline") or {}).get("approval") or {}
    decisions_text = paths["decisions"].read_text(encoding="utf-8")
    g_sha, s_sha = input_sha["guideline"], input_sha["sampling_report"]
    d078 = next((l for l in decisions_text.splitlines() if l.startswith("| D-078")), "")
    d079 = next((l for l in decisions_text.splitlines() if l.startswith(f"| {STATUS_RULE}")), "")
    if not _check(checks, "status_precedence_decision_recorded", "PER-01" in d079 and "LABELED" in d079,
                  f"{STATUS_RULE} {'found' if d079 else 'not found'} in DECISIONS.md"):
        blockers.append(f"the status precedence decision {STATUS_RULE} is not recorded in DECISIONS.md, so the final "
                        "status rule cannot be applied")
    guideline_ok = _check(
        checks, "guideline_sha256_matches_approval",
        approval.get("status") == "approved" and g_sha == approval.get("guideline_sha256")
        == m_appr.get("guideline_sha256") and g_sha in d078,
        f"supplied {g_sha}; gt.GUIDELINE_APPROVAL {approval.get('guideline_sha256')}; manifest "
        f"{m_appr.get('guideline_sha256')}; in DECISIONS.md D-078: {g_sha in d078}")
    if not guideline_ok:
        blockers.append("the supplied ANNOTATION_GUIDELINES.md does not match the approved SHA-256 recorded in "
                        "gt.GUIDELINE_APPROVAL, manifest.json and DECISIONS.md D-078 (or the approval is not recorded)")
    if not _check(checks, "sampling_report_sha256_matches_approval",
                  s_sha == approval.get("sampling_report_sha256") == m_appr.get("sampling_report_sha256")
                  and s_sha in d078, f"supplied {s_sha}"):
        blockers.append("SAMPLING_REPORT.md does not match the approved SHA-256")
    copies = {rel(p): gt.sha256_file(p) for p in annotator_guideline_copies if Path(p).is_file()}
    if annotator_guideline_copies:
        absent = [str(p) for p in annotator_guideline_copies if not Path(p).is_file()]
        if not _check(checks, "annotator_guideline_copies_match_approval",
                      not absent and all(v == approval.get("guideline_sha256") for v in copies.values()),
                      json.dumps(copies) + (f"; missing {absent}" if absent else "")):
            blockers.append("a guideline copy given to an annotator does not match the approved SHA-256")
    guideline_text = paths["guideline"].read_text(encoding="utf-8")
    mapping = gt.parse_mapping_table(guideline_text)
    per_ok = (mapping.get("PER-01") == {"Persistence": "suspicious"}
              and mapping.get("PER-09") == {"Persistence": "confirmed"})
    if not _check(checks, "approved_cron_rules_in_guideline", per_ok and "PER-01" in guideline_text
                  and "even if other labels are `confirmed`" in guideline_text,
                  f"PER-01 {mapping.get('PER-01')}, PER-09 {mapping.get('PER-09')}, {len(mapping)} mapping rows"):
        blockers.append("the guideline does not carry the approved PER-01 (cron listing = suspicious, "
                        "SUSPICIOUS_ONLY) / PER-09 (cron change = confirmed) rules")
    priv_hashes = manifest.get("private_files_sha256") or {}
    for k in ("work_items", "payloads", "key_map"):
        name = INPUT_FILES[k]
        if not _check(checks, f"{k}_sha256_matches_manifest", priv_hashes.get(name) == input_sha[k],
                      f"supplied {input_sha[k]}; manifest {priv_hashes.get(name)}"):
            blockers.append(f"{name} differs from the hash recorded in manifest.json at preparation")
    if repo_decisions is not None and Path(repo_decisions).is_file() and gt.sha256_file(repo_decisions) != input_sha["decisions"]:
        warnings.append("the private DECISIONS.md copy differs from docs/DECISIONS.md")
    _check(checks, "annotation_authorization_recorded", bool(annotation_authorized) and
           bool(manifest.get("annotation_authorized")),
           f"gt.ANNOTATION_AUTHORIZED={annotation_authorized}; manifest annotation_authorized="
           f"{manifest.get('annotation_authorized')}; annotation_passes_started={manifest.get('annotation_passes_started')}")
    if not checks["annotation_authorization_recorded"]["passed"]:
        warnings.append("the project records still say annotation was NOT authorized and NOT started "
                        "(gt.ANNOTATION_AUTHORIZED, manifest.json, DECISIONS.md D-078), although both pass outputs "
                        "exist; the owner should record the authorization as a dated decision entry")

    work = {w["item_key"]: w for w in gt.read_jsonl(paths["work_items"])}
    key_map = json.loads(paths["key_map"].read_text(encoding="utf-8"))
    payload_text = {p["id"]: p.get("text") or "" for p in gt.read_jsonl(paths["payloads"])}
    expected = {(key, k) for key, w in work.items() for k in w["checkpoints"]}
    split_of = {key: SPLIT_NAMES.get((key_map.get(key) or {}).get("split")) for key in work}
    if sessions_csv is not None and not Path(sessions_csv).is_file():
        _check(checks, "key_map_split_matches_sessions_csv", False, f"{rel(sessions_csv)} is missing")
        blockers.append("sessions.csv (the committed sample list) is missing, so splits cannot be cross-checked")
    elif sessions_csv is not None:
        csv_split = {r["session_id"]: r["split"] for r in gt.read_csv(sessions_csv)}
        bad_split = sorted(k for k in work if SPLIT_NAMES.get(csv_split.get(str((key_map.get(k) or {}).get("session_id"))))
                           != split_of[k])
        _check(checks, "key_map_split_matches_sessions_csv", not bad_split,
               ("items " + ", ".join(bad_split)) if bad_split else "every item's split agrees with sessions.csv")
        if bad_split:
            blockers.append("key_map.json splits disagree with sessions.csv")
    if not _check(checks, "every_item_has_a_split", all(split_of.values()) and set(work) == set(key_map),
                  f"{len(work)} work items, {len(key_map)} key-map entries"):
        blockers.append("key_map.json does not give a validation/test split for every work item")

    passes: Dict[str, Dict[str, dict]] = {}
    pass_errors: Dict[str, List[str]] = {}
    for src, letter in (("pass_a", "A"), ("pass_b", "B")):
        errs, recs = [], {}
        lines = paths[src].read_text(encoding="utf-8").splitlines()
        for ln, line in enumerate(lines, 1):
            if not line.strip():
                continue
            try:
                r = json.loads(line)
            except json.JSONDecodeError as e:
                errs.append(f"line {ln}: not JSON ({e.msg})")
                continue
            if r.get("item_key") in recs:
                errs.append(f"duplicate work-item key {r.get('item_key')}")
            recs[r.get("item_key")] = r
        if set(recs) != set(work):
            errs.append(f"work-item keys: missing {sorted(set(work) - set(recs))}, extra {sorted(set(recs) - set(work))}")
        if expected_items is not None and len(recs) != expected_items:
            errs.append(f"{len(recs)} work items, expected {expected_items}")
        n_pref = sum(len(r.get("prefixes", [])) for r in recs.values())
        uniq = {(key, p.get("k")) for key, r in recs.items() for p in r.get("prefixes", [])}
        if uniq != expected or n_pref != len(expected):
            errs.append(f"{n_pref} prefix judgments ({len(uniq)} unique); expected exactly {len(expected)}")
        for key, r in recs.items():
            if r.get("annotator_pass") != letter:
                errs.append(f"{key}: annotator_pass {r.get('annotator_pass')!r}, expected {letter!r}")
            if key in work:
                item = work[key]
                raw = [c["raw"] for c in item["commands"]] + [payload_text.get(c.get("decoded_payload"), "")
                                                             for c in item["commands"]]
                errs += gt.validate_pass_output(r, item, mapping, raw)
            for ce in r.get("command_evidence", []):
                for e in ce.get("labels", []):
                    t = e.get("technique")
                    if t and not _TECHNIQUE.match(str(t)):
                        findings["malformed_technique"].append({"source": src, "item_key": key, "i": ce.get("i"),
                                                                "technique": str(t)[:40]})
        passes[src], pass_errors[src] = recs, errs
        if not _check(checks, f"{src}_structure_and_validation", not errs,
                      f"{len(recs)} items, {n_pref} prefix judgments, {len(errs)} validation errors"):
            blockers.append(f"{INPUT_FILES[src]} fails structural/guideline validation ({len(errs)} errors)")
    for f in findings["malformed_technique"]:
        warnings.append(f"{INPUT_FILES[f['source']]}: {f['item_key']} command {f['i']} has a malformed ATT&CK "
                        f"technique id {f['technique']!r}")

    # ---- Phase B: the workbook -------------------------------------------------------------------------
    wb_info: dict = {"file": rel(paths["workbook"]), "sha256": input_sha["workbook"], "sheets": []}
    queue_rows: Dict[Tuple[str, int], List[dict]] = defaultdict(list)
    status_instr: Dict[Tuple[str, int], str] = {}
    source_issue: Dict[Tuple[str, int], List[str]] = defaultdict(list)
    try:
        wb = read_xlsx(paths["workbook"])
    except (zipfile.BadZipFile, KeyError, ValueError, ET.ParseError) as e:
        wb = None
        blockers.append(f"the workbook cannot be read: {e}")
        _check(checks, "workbook_readable", False, str(e))
    if wb is not None:
        _check(checks, "workbook_readable", True, f"{len(wb)} sheets")
        for name, sh in wb.items():
            header, recs = sheet_records(sh)
            wb_info["sheets"].append({"name": name, "state": sh["state"], "data_rows": len(recs),
                                      "columns": header, "formulas": len(sh["formulas"])})
        if QUEUE_SHEET not in wb:
            blockers.append(f"the workbook has no {QUEUE_SHEET} sheet")
            _check(checks, "workbook_queue_columns", False, "sheet missing")
        else:
            header, recs = sheet_records(wb[QUEUE_SHEET])
            miss = [c for c in QUEUE_REQUIRED if c not in header]
            if not _check(checks, "workbook_queue_columns", not miss, f"missing {miss}" if miss else
                          f"{len(recs)} review rows"):
                blockers.append(f"{QUEUE_SHEET} lacks required column(s) {miss}")
            else:
                orphans = []
                for r in recs:
                    key, k = cell_text(r.get("item_key")), cell_int(r.get("checkpoint_k"))
                    if (key, k) not in expected:
                        orphans.append(f"{key}@{k}")
                        continue
                    queue_rows[(key, k)].append(r)
                wb_info["queue_rows"] = len(recs)
                wb_info["queue_unique_prefixes"] = len(queue_rows)
                wb_info["queue_orphan_rows"] = orphans
                wb_info["reviewer_columns_present"] = [c for c in REVIEWER_COLUMNS if c in header]
                wb_info["reviewer_columns_absent"] = [c for c in REVIEWER_COLUMNS if c not in header]
                wb_info["decision_values"] = dict(Counter(cell_text(r.get("review_decision")) or "(empty)"
                                                          for r in recs))
                wb_info["decision_rules"] = dict(Counter(cell_text(r.get("decision_rule")) or "(empty)"
                                                         for r in recs))
                wb_info["distinct_reviewer_notes"] = len({cell_text(r.get("reviewer_notes")) for r in recs})
                wb_info["formulas_in_queue"] = len(wb[QUEUE_SHEET]["formulas"])
                nonstd = sum(1 for r in recs if cell_text(r.get("review_decision")).lower() in NONSTANDARD_DECISIONS)
                if nonstd:
                    warnings.append(f"{nonstd} review decisions use the non-standard value(s) "
                                    f"{sorted(NONSTANDARD_DECISIONS)}, mapped explicitly to 'accept' (the approved "
                                    "vocabulary is accept / correct / ambiguous / needs_further_review)")
                if orphans:
                    warnings.append(f"{len(orphans)} review row(s) name a prefix that does not exist: "
                                    f"{', '.join(orphans[:10])}")
                if wb_info["reviewer_columns_absent"]:
                    warnings.append("the review queue records no " + " / ".join(
                        c for c in ("reviewer", "review_date") if c in wb_info["reviewer_columns_absent"])
                        + "; who reviewed and when cannot be traced from the workbook")
        if STATUS_SHEET in wb:
            header, recs = sheet_records(wb[STATUS_SHEET])
            if "required_status" in header:
                for r in recs:
                    key, k = cell_text(r.get("item_key")), cell_int(r.get("checkpoint_k"))
                    req = cell_text(r.get("required_status"))
                    if req:
                        if req not in gt.STATUSES:
                            warnings.append(f"{STATUS_SHEET}: {key}@{k} requires unknown status {req!r}")
                        status_instr[(key, k)] = req
            wb_info["status_instructions"] = len(status_instr)
        if COMPARISON_SHEET in wb:
            header, recs = sheet_records(wb[COMPARISON_SHEET])
            comp = Counter((cell_text(r.get("item_key")), cell_int(r.get("checkpoint_k"))) for r in recs)
            wb_info["comparison_rows"] = len(recs)
            _check(checks, "workbook_comparison_covers_every_prefix",
                   set(comp) == expected and all(v == 1 for v in comp.values()),
                   f"{len(recs)} rows, {len(comp)} unique; expected {len(expected)}")
        if HASH_SHEET in wb:
            header, recs = sheet_records(wb[HASH_SHEET])
            recorded = {}
            for r in recs:
                vals = [cell_text(v) for v in r.values()]
                hx = next((m.group() for v in vals for m in [_HEX64.search(v)] if m), None)
                if hx:
                    recorded[vals[0]] = hx
            wb_info["recorded_hashes"] = recorded
            for src in ("pass_a", "pass_b"):
                rec_hash = recorded.get(INPUT_FILES[src])
                if rec_hash:
                    ok = rec_hash == input_sha[src]
                    _check(checks, f"workbook_audited_supplied_{src}", ok,
                           f"workbook recorded {rec_hash}; supplied {input_sha[src]}")
                    if not ok:
                        warnings.append(f"the workbook audited a different {INPUT_FILES[src]} (SHA-256 {rec_hash}) "
                                        f"than the one supplied ({input_sha[src]})")
            other = {n: h for n, h in recorded.items() if "guideline" in n.lower() and h != approval.get("guideline_sha256")}
            if other:
                findings["workbook_reference_guideline"] = [{"name": n, "sha256": h} for n, h in other.items()]
                warnings.append("the workbook was prepared against a guideline copy that is NOT the approved one ("
                                + "; ".join(f"{n}: {h}" for n, h in other.items()) + ")")
        if COMMAND_DIFF_SHEET in wb and passes.get("pass_a") and passes.get("pass_b"):
            header, recs = sheet_records(wb[COMMAND_DIFF_SHEET])
            sheet_pos = {(cell_text(r.get("item_key")), cell_int(r.get("command_index"))) for r in recs}

            def cmdmap(r):
                return {c.get("i"): sorted((e.get("label"), e.get("strength"), e.get("mapping_id"), e.get("technique"))
                                           for e in c.get("labels", [])) for c in r.get("command_evidence", [])}
            supplied_pos = set()
            for key in work:
                ca, cb = cmdmap(passes["pass_a"].get(key, {})), cmdmap(passes["pass_b"].get(key, {}))
                supplied_pos |= {(key, i) for i in set(ca) | set(cb) if ca.get(i, []) != cb.get(i, [])}
            new, gone = sorted(supplied_pos - sheet_pos), sorted(sheet_pos - supplied_pos)
            wb_info["command_diff_positions"] = {"workbook": len(sheet_pos), "recomputed_from_supplied": len(supplied_pos),
                                                 "not_in_workbook": [f"{k}#{i}" for k, i in new],
                                                 "only_in_workbook": [f"{k}#{i}" for k, i in gone]}
            _check(checks, "workbook_command_diffs_match_supplied_passes", not new and not gone,
                   f"workbook {len(sheet_pos)}, recomputed {len(supplied_pos)}, differing {len(new) + len(gone)}")
            for key, i in new + gone:
                for (kk, k) in expected:
                    if kk == key and k >= i:
                        source_issue[(kk, k)].append(f"command {i} evidence differs between the supplied passes "
                                                     "and the workbook's command-difference sheet")
            if new or gone:
                warnings.append("the workbook's command-level A/B differences do not match the supplied passes at "
                                + ", ".join(f"{k} command {i}" for k, i in new + gone))
    for f in findings["malformed_technique"]:
        for (kk, k) in expected:
            if kk == f["item_key"] and isinstance(f["i"], int) and k >= f["i"]:
                source_issue[(kk, k)].append(f"malformed technique id at command {f['i']} in {INPUT_FILES[f['source']]}")

    refs = {}
    for src, ref in (reference_passes or {}).items():
        if ref and Path(ref).is_file():
            refs[src] = compare_reference(paths[src], Path(ref))
            recorded_hash = (wb_info.get("recorded_hashes") or {}).get(INPUT_FILES[src])
            refs[src]["reference_matches_workbook_recorded_hash"] = recorded_hash == refs[src]["reference_sha256"]

    # ---- Phases C and D: adjudication records and ground truth -------------------------------------------
    adjudication: List[dict] = []
    blocked = bool(blockers)
    all_raw: List[str] = []
    if not blocked:
        for key in sorted(work):
            item = work[key]
            raw = [c["raw"] for c in item["commands"]] + [payload_text.get(c.get("decoded_payload"), "")
                                                         for c in item["commands"]]
            all_raw += raw
            stm = item_statements(item, payload_text)
            for k in sorted(item["checkpoints"]):
                rows = queue_rows.get((key, k), [])
                adjudication.append(adjudicate_prefix(
                    item, k, split_of[key], passes["pass_a"].get(key), passes["pass_b"].get(key),
                    rows[0] if rows else None, mapping=mapping, status_instruction=status_instr.get((key, k)),
                    source_issues=source_issue.get((key, k), []), duplicate_rows=max(1, len(rows)), raw_texts=raw,
                    statements=stm))
        # independent detector cross-check of accepted evidence (warnings only; human decisions are kept)
        for a in adjudication:
            if not a["in_ground_truth"]:
                continue
            stm = item_statements(work[a["item_key"]], payload_text)
            for ev in a["evidence"]:
                for c in ev["commands"]:
                    for mid in c["mapping_ids"]:
                        agree = detector_agrees(mid, stm.get(c["i"], []))
                        if agree is False:
                            msg = f"{mid} at command {c['i']} is not matched by the guideline's detector"
                            a["warnings"].append(msg)
                            findings["detector_disagreements"].append({"prefix_id": a["prefix_id"], "mapping_id": mid,
                                                                       "i": c["i"]})
    gt_records = [ground_truth_record(a) for a in adjudication if a["in_ground_truth"]]
    untraced = [a for a in adjudication if a["in_ground_truth"] and undocumented_review(a["human_decision"])]
    if untraced:
        warnings.append(f"{len(untraced)} ground-truth prefixes were accepted from review rows that record no reviewer "
                        "or review date. They are included because the owner designated the workbook as the "
                        "authoritative human review; under the documented review record format they are not "
                        "traceable to a named reviewer and date")
    if not blocked and not gt_records:
        blockers.append("no prefix has a valid human accept/correct decision")

    # ---- readiness -----------------------------------------------------------------------------------------
    res = Counter(a["resolution_status"] for a in adjudication)
    resolved = all(a["resolution_status"] in IN_GROUND_TRUTH + (EXCLUDED_AMBIGUOUS,) for a in adjudication)
    if blockers:
        readiness = "BLOCKED"
    elif resolved and not warnings and adjudication:
        readiness = "READY"
    else:
        readiness = "PARTIALLY_READY"

    # ---- outputs -------------------------------------------------------------------------------------------
    adj_path, gt_path = out_dir / OUTPUT_FILES[0], out_dir / OUTPUT_FILES[1]
    gt.write_jsonl(adj_path, adjudication)
    gt.write_jsonl(gt_path, gt_records)
    counts = statistics(adjudication, gt_records, len(expected))
    summary = {"readiness": readiness, "blockers": blockers, "warnings": warnings, "checks": checks,
               "counts": counts, "input_sha256": input_sha, "generated_utc": generated, "workbook": wb_info,
               "findings": {k: v for k, v in findings.items()}, "pass_errors": {k: v[:50] for k, v in pass_errors.items()},
               "reference_comparison": refs, "annotator_guideline_copies": copies, "approval": approval,
               "output_sha256": {OUTPUT_FILES[0]: gt.sha256_file(adj_path), OUTPUT_FILES[1]: gt.sha256_file(gt_path)}}
    report = render_report(summary, adjudication, gt_records, paths)
    probs = report_sanitization_problems(report, paths, out_dir, all_raw)
    if probs:
        raise RuntimeError(f"report failed the sanitization check {probs}; nothing published")
    (out_dir / OUTPUT_FILES[2]).write_text(report, encoding="utf-8")
    summary["output_sha256"][OUTPUT_FILES[2]] = gt.sha256_file(out_dir / OUTPUT_FILES[2])
    after = {k: gt.sha256_file(p) for k, p in paths.items()}
    summary["inputs_unchanged"] = after == before
    if after != before:
        raise RuntimeError("an input file changed during the run")
    write_manifest(out_dir, summary, paths)
    return summary


def statistics(adjudication: Sequence[Mapping], gt_records: Sequence[Mapping], total: int) -> dict:
    res = Counter(a["resolution_status"] for a in adjudication)
    by_prefix = {a["prefix_id"]: a["human_decision"] for a in adjudication}
    dec = Counter((a["human_decision"] or {}).get("decision") for a in adjudication if a["in_review_queue"])
    reviewed = sum(1 for a in adjudication if a["in_review_queue"] and (a["human_decision"] or {}).get("decision"))
    by = lambda f: dict(sorted(Counter(f(r) for r in gt_records).items()))
    labels = Counter(l for r in gt_records for l in r["labels"])
    return {
        "total_unique_prefixes": total, "adjudication_records": len(adjudication),
        "in_review_queue": sum(a["in_review_queue"] for a in adjudication),
        "reviewed_with_a_decision": reviewed,
        "decisions": {d or "(none)": c for d, c in sorted(dec.items(), key=lambda x: str(x[0]))},
        "accepted": res[GT_ACCEPTED], "corrected": res[GT_CORRECTED],
        "accept_decisions_recorded": dec.get("accept", 0), "correct_decisions_recorded": dec.get("correct", 0),
        "ambiguous": res[EXCLUDED_AMBIGUOUS], "needs_further_review": res[EXCLUDED_NEEDS_REVIEW],
        "not_reviewed": res[NOT_REVIEWED], "missing_decision": res[UNRESOLVED_MISSING],
        "invalid_decisions": sum(res[r] for r in INVALID_DECISION),
        "status_rule_conflicts": res[UNRESOLVED_RULE_CONFLICT], "source_mismatch": res[UNRESOLVED_SOURCE],
        "mandatory_review_not_documented": res[UNRESOLVED_MANDATORY], "status_rule": STATUS_RULE,
        "ground_truth_with_mandatory_review": sum(1 for r in gt_records if r["mandatory_review"]),
        "final_ground_truth": len(gt_records), "excluded_or_unresolved": len(adjudication) - len(gt_records),
        "resolution": dict(sorted(res.items())),
        "ground_truth_by_split": by(lambda r: r["split"]),
        "ground_truth_by_checkpoint": dict(sorted(Counter(checkpoint_group(r["checkpoint_k"], r["n_commands"])
                                                          for r in gt_records).items(), key=lambda x: group_order(x[0]))),
        "ground_truth_by_status": by(lambda r: r["status"]),
        "ground_truth_by_label": {l: labels.get(l, 0) for l in gt.LABELS},
        "ground_truth_empty_label_sets": sum(1 for r in gt_records if not r["labels"]),
        "all_by_split_and_resolution": {f"{s}: {r}": c for (s, r), c in sorted(
            Counter((a["split"], a["resolution_status"]) for a in adjudication).items())},
        "all_by_checkpoint_and_resolution": {f"{g}: {r}": c for (g, r), c in sorted(
            Counter((a["checkpoint_group"], a["resolution_status"]) for a in adjudication).items(),
            key=lambda x: (group_order(x[0][0]), x[0][1]))},
        "ground_truth_by_decision_rule": dict(Counter(
            (by_prefix.get(r["prefix_id"]) or {}).get("decision_rule") or "(none recorded)" for r in gt_records)),
    }


def report_sanitization_problems(report: str, paths: Mapping[str, Path], out_dir: Path,
                                 raw_texts: Sequence[str]) -> List[str]:
    """The report must not carry raw attacker content. Our own file paths are removed first: they are long
    path tokens that the encoded-token heuristic would otherwise flag."""
    text = report
    for p in sorted([*paths.values(), *(out_dir / n for n in OUTPUT_FILES)], key=lambda p: -len(rel(p))):
        text = text.replace(rel(p), "<path>")
    text = text.replace(str(ROOT), "<root>")
    return gt.sanitization_problems(text, raw_texts)


def _write_blocked_without_inputs(out_dir: Path, summary: dict, paths: Mapping[str, Path]):
    """Missing inputs: no adjudication or ground truth is generated. Both JSONL outputs are written EMPTY so that
    a stale earlier output can never be mistaken for the result of this run."""
    gt.write_jsonl(out_dir / OUTPUT_FILES[0], [])
    gt.write_jsonl(out_dir / OUTPUT_FILES[1], [])
    lines = ["# Prefix ground-truth adjudication report", "", f"Generated {summary['generated_utc']}.", "",
             "## F. Readiness conclusion", "", "**BLOCKED**", "",
             "Required input file(s) are missing. No adjudication record or ground truth was generated (both JSONL "
             "outputs are empty), and no substitute file was used.", ""] + [f"- {b}" for b in summary["blockers"]]
    (out_dir / OUTPUT_FILES[2]).write_text("\n".join(lines) + "\n", encoding="utf-8")
    summary["output_sha256"] = {n: gt.sha256_file(out_dir / n) for n in OUTPUT_FILES[:3]}
    write_manifest(out_dir, summary, paths)


def write_manifest(out_dir: Path, summary: Mapping, paths: Mapping[str, Path]):
    counts = summary.get("counts") or {}
    approval = summary.get("approval") or gt.GUIDELINE_APPROVAL
    ish = summary.get("input_sha256") or {}
    m = {
        "manifest_schema_version": SCHEMA_MANIFEST, "generated_utc": summary["generated_utc"],
        "project": PROJECT_ID, "generator": {"script": rel(Path(__file__)), "sha256": gt.sha256_file(Path(__file__))},
        "guideline_version": gt.GUIDELINE_VERSION,
        "approved_guideline_sha256": approval.get("guideline_sha256"),
        "approved_sampling_report_sha256": approval.get("sampling_report_sha256"),
        "approval_record": approval.get("record"),
        "inputs": {k: {"path": rel(p), "sha256": ish.get(k)} for k, p in paths.items()},
        "pass_a_sha256": ish.get("pass_a"), "pass_b_sha256": ish.get("pass_b"),
        "adjudicated_workbook_sha256": ish.get("workbook"), "work_items_sha256": ish.get("work_items"),
        "payload_table_sha256": ish.get("payloads"), "key_map_sha256": ish.get("key_map"),
        "sampling_report_sha256": ish.get("sampling_report"), "guideline_sha256": ish.get("guideline"),
        "annotator_guideline_copies_sha256": summary.get("annotator_guideline_copies") or {},
        "outputs": {name: {"path": rel(out_dir / name), "sha256": h}
                    for name, h in (summary.get("output_sha256") or {}).items()},
        "schemas": {"human_adjudication.jsonl": SCHEMA_ADJUDICATION, "prefix_ground_truth.jsonl": SCHEMA_GROUND_TRUTH},
        "total_unique_prefixes": counts.get("total_unique_prefixes"),
        "human_reviewed_prefixes": counts.get("reviewed_with_a_decision"),
        "included_in_final_ground_truth": counts.get("final_ground_truth"),
        "excluded_or_unresolved": counts.get("excluded_or_unresolved"),
        "counts": counts,
        "validation_results": {k: v["passed"] for k, v in (summary.get("checks") or {}).items()},
        "validation_details": summary.get("checks") or {},
        "inputs_unchanged_during_run": summary.get("inputs_unchanged"),
        "blockers": summary.get("blockers") or [], "warnings": summary.get("warnings") or [],
        "readiness": summary["readiness"], "git": git_state(),
        "notes": ["Raw commands, decoded payloads, session identifiers and the key mapping are not included.",
                  "The manifest does not hash itself; FINALIZATION_PROCESS.md, if present, is not an output."],
    }
    (out_dir / OUTPUT_FILES[3]).write_text(json.dumps(m, indent=2, sort_keys=True, ensure_ascii=False) + "\n",
                                           encoding="utf-8")


# ---- report --------------------------------------------------------------------------------------------------
def _table(rows: Sequence[Sequence], header: Sequence[str]) -> List[str]:
    out = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    for r in rows:
        out.append("| " + " | ".join(str(c).replace("|", "\\|") for c in r) + " |")
    return out


def render_report(s: Mapping, adjudication: Sequence[Mapping], gt_records: Sequence[Mapping],
                  paths: Mapping[str, Path]) -> str:
    c = s["counts"]
    wb = s["workbook"]
    L: List[str] = ["# Prefix ground-truth adjudication report", "",
                    f"Generated {s['generated_utc']} by `scripts/prefix_gt/finalize.py`. Readiness: **{s['readiness']}**.",
                    "", "No raw command, decoded payload, URL, address, credential or session identifier appears "
                        "here; prefixes are named by their anonymous item key and checkpoint (`K###@k`).", ""]
    # A
    L += ["## A. Source integrity", ""]
    L += _table([(INPUT_FILES.get(k, k), f"`{rel(p)}`", f"`{s['input_sha256'].get(k)}`") for k, p in paths.items()],
                ["input", "path", "SHA-256"])
    appr = s["approval"]
    L += ["", f"- Guideline version {gt.GUIDELINE_VERSION}; approved SHA-256 `{appr.get('guideline_sha256')}` "
              f"({appr.get('record')}). Sampling report approved SHA-256 `{appr.get('sampling_report_sha256')}`."]
    for name, ch in s["checks"].items():
        L.append(f"- {'PASS' if ch['passed'] else 'FAIL'} `{name}`: {ch['detail']}")
    if s.get("annotator_guideline_copies"):
        L.append("- Guideline copies in the annotators' workspaces: " + "; ".join(
            f"`{p}` `{h}`" for p, h in s["annotator_guideline_copies"].items()))
    for src, ref in (s.get("reference_comparison") or {}).items():
        L += ["", f"**{INPUT_FILES[src]}: supplied file vs the file the workbook audited** (`{ref['reference_file']}`, "
                  f"`{ref['reference_sha256']}`, matches the workbook's recorded hash: "
                  f"{ref['reference_matches_workbook_recorded_hash']}). {ref['records_identical']} of "
                  f"{ref['records_supplied']} records are byte-identical."]
        for it in ref["differing_items"]:
            for d in it["differences"]:
                L.append(f"- {it['item_key']} `{d['path']}`: " + (
                    f"`{d['audited_value']}` → `{d['supplied_value']}`" if "audited_value" in d else
                    f"free text changed ({d.get('audited_length')} → {d.get('supplied_length')} characters)"))
    L += ["", "**Workbook.** " + f"`{wb.get('file')}`; sheets:"]
    L += _table([(sh["name"], sh["state"], sh["data_rows"], sh["formulas"], ", ".join(sh["columns"])[:300])
                 for sh in wb.get("sheets", [])], ["sheet", "state", "data rows", "formulas", "columns"])
    L += ["", f"- Review queue: {wb.get('queue_rows')} rows, {wb.get('queue_unique_prefixes')} unique prefixes, "
              f"orphan rows {len(wb.get('queue_orphan_rows') or [])}; prefix comparison rows {wb.get('comparison_rows')}.",
          f"- Reviewer-entered columns present: {', '.join(wb.get('reviewer_columns_present') or []) or 'none'}; "
          f"absent: {', '.join(wb.get('reviewer_columns_absent') or []) or 'none'}.",
          f"- Decision values: {json.dumps(wb.get('decision_values'), sort_keys=True)}.",
          f"- Distinct reviewer notes: {wb.get('distinct_reviewer_notes')}; status instructions "
          f"({STATUS_SHEET}): {wb.get('status_instructions', 0)}.",
          "- Decision rules recorded:"]
    for rule, n in sorted((wb.get("decision_rules") or {}).items(), key=lambda x: -x[1]):
        L.append(f"  - {n} × {rule}")
    if wb.get("command_diff_positions"):
        d = wb["command_diff_positions"]
        L.append(f"- Command-level A/B differences: workbook {d['workbook']}, recomputed from the supplied passes "
                 f"{d['recomputed_from_supplied']}; not in the workbook: {', '.join(d['not_in_workbook']) or 'none'}; "
                 f"only in the workbook: {', '.join(d['only_in_workbook']) or 'none'}.")
    # B
    L += ["", "## B. Adjudication statistics", ""]
    L += _table([("Total unique prefixes", c.get("total_unique_prefixes")),
                 ("In the review queue", c.get("in_review_queue")),
                 ("Reviewed (queue row with a decision)", c.get("reviewed_with_a_decision")),
                 ("`accept` decisions recorded (incl. `accept_both`)", c.get("accept_decisions_recorded")),
                 ("Accepted into ground truth", c.get("accepted")),
                 ("`correct` decisions recorded", c.get("correct_decisions_recorded")),
                 ("Corrected into ground truth", c.get("corrected")),
                 ("Ambiguous", c.get("ambiguous")), ("Needs further review", c.get("needs_further_review")),
                 ("Not reviewed", c.get("not_reviewed")), ("Missing decision in a queue row", c.get("missing_decision")),
                 ("Invalid decisions", c.get("invalid_decisions")),
                 ("Status-rule conflicts (unresolved)", c.get("status_rule_conflicts")),
                 ("Mandatory review not documented (unresolved)", c.get("mandatory_review_not_documented")),
                 ("Source mismatch (unresolved)", c.get("source_mismatch")),
                 ("**Final ground truth**", f"**{c.get('final_ground_truth')}**"),
                 ("Excluded or unresolved", c.get("excluded_or_unresolved"))], ["measure", "count"])
    # C
    L += ["", "## C. Breakdown", "", "Ground truth by split, checkpoint, status and label:", ""]
    L += _table(sorted(c.get("ground_truth_by_split", {}).items()), ["split", "prefixes"])
    L += [""] + _table(list(c.get("ground_truth_by_checkpoint", {}).items()), ["checkpoint", "prefixes"])
    L += [""] + _table(sorted(c.get("ground_truth_by_status", {}).items()), ["recomputed status", "prefixes"])
    L += [""] + _table(list(c.get("ground_truth_by_label", {}).items()) +
                       [("(empty label set, INSUFFICIENT_EVIDENCE)", c.get("ground_truth_empty_label_sets"))],
                       ["label", "prefixes carrying it"])
    L += ["", "Ground truth by the decision rule the workbook recorded for it:", ""]
    L += _table(sorted(c.get("ground_truth_by_decision_rule", {}).items(), key=lambda x: -x[1]),
                ["recorded decision rule", "prefixes"])
    L += ["", "All prefixes by split and resolution:", ""]
    L += _table([tuple(k.split(": ", 1)) + (v,) for k, v in c.get("all_by_split_and_resolution", {}).items()],
                ["split", "resolution", "prefixes"])
    L += ["", "All prefixes by checkpoint and resolution:", ""]
    L += _table([tuple(k.split(": ", 1)) + (v,) for k, v in c.get("all_by_checkpoint_and_resolution", {}).items()],
                ["checkpoint", "resolution", "prefixes"])
    # D
    by_res = defaultdict(list)
    for a in adjudication:
        by_res[a["resolution_status"]].append(a)
    L += ["", "## D. Quality findings", ""]
    inv = [a for r in INVALID_DECISION for a in by_res[r]]
    L.append(f"- **Invalid decisions ({len(inv)}):** " + ("; ".join(f"{a['prefix_id']}: {a['exclusion_reason']}"
                                                                     for a in inv) or "none."))
    dis = [a for a in adjudication if a["merge"]["status"] == "DISAGREEMENT"]
    dis_open = [a for a in dis if not a["in_ground_truth"]]
    L.append(f"- **A/B label-set disagreements:** {len(dis)}; resolved by a valid correction "
             f"{len(dis) - len(dis_open)}; unresolved {len(dis_open)} ({compact_prefixes(a['prefix_id'] for a in dis_open)}).")
    miss_rat = [a for a in adjudication if any("rationale" in w for w in a["warnings"] + a["validation_errors"])]
    L.append(f"- **Missing rationales:** {len(miss_rat)}" + (f" ({compact_prefixes(a['prefix_id'] for a in miss_rat)})"
                                                            if miss_rat else "."))
    L.append(f"- **Unsupported corrected labels:** {len(by_res[UNRESOLVED_UNSUPPORTED])}"
             + (f" ({compact_prefixes(a['prefix_id'] for a in by_res[UNRESOLVED_UNSUPPORTED])})"
                if by_res[UNRESOLVED_UNSUPPORTED] else "."))
    beyond = [a for a in adjudication if any("outside 1.." in e or "outside the prefix" in e for e in a["validation_errors"])]
    L.append(f"- **Evidence beyond the checkpoint:** {len(beyond)} in decisions; both pass outputs passed the "
             "evidence-bound check (every evidence command within 1..k).")
    conf = by_res[UNRESOLVED_RULE_CONFLICT]
    L.append(f"- **Status recomputation:** every recomputed status follows {STATUS_RULE_TEXT} Status conflicts with a "
             f"workbook instruction: {len(conf)}" + (f" ({compact_prefixes(a['prefix_id'] for a in conf)})." if conf else "."))
    for a in conf[:1]:
        L.append(f"  - Example {a['prefix_id']}: {a['exclusion_reason']}")
    recomputed = [a for a in adjudication if a["recomputed_status"]]
    changed = [a for a in recomputed if a["recomputed_status"] not in (a["pass_a"]["status"],) or
               a["recomputed_status"] != a["pass_b"]["status"]]
    L.append(f"- **Status-recomputation corrections** (recomputed status differs from a pass's status, which followed "
             f"guideline v1.0 as written): {len(changed)}"
             + (f" ({compact_prefixes(a['prefix_id'] for a in changed)}); in the ground truth: "
                f"{sum(a['in_ground_truth'] for a in changed)}." if changed else "."))
    cron = [a for a in adjudication if a["merge"]["mandatory_review"] or a["persistence_only_from_cron_listing"]]
    L.append(f"- **Cron-listing prefixes (Persistence only from PER-01, mandatory review):** {len(cron)}.")
    if cron:
        L += [""] + _table([(a["prefix_id"], ", ".join(f"{l} ({s})" for l, s in sorted((a["final_label_strengths"] or
                                                                                         a["pass_a"]["labels"]).items())),
                             f"{a['pass_a']['status']} / {a['pass_b']['status']}", a["recomputed_status"] or "—",
                             a["status_instruction"] or "—", {True: "yes", False: "no"}.get(a["mandatory_review_documented"], "—"),
                             a["resolution_status"]) for a in cron],
                           ["prefix", "labels (strength)", "pass A / B status (v1.0)", f"recomputed ({STATUS_RULE})",
                            "workbook instruction", "review documented", "resolution"]) + [""]
    src = by_res[UNRESOLVED_SOURCE]
    L.append(f"- **Source mismatches blocking a decision:** {len(src)}"
             + (f" ({compact_prefixes(a['prefix_id'] for a in src)})" if src else "."))
    det = s["findings"].get("detector_disagreements") or []
    L.append(f"- **Detector cross-check of accepted evidence** (PER-01, PER-02, PER-03, PER-09, EXE-07, HAR-01 against "
             f"the guideline's documented detectors): {len(det)} disagreement(s)"
             + (": " + "; ".join(f"{d['prefix_id']} {d['mapping_id']}@{d['i']}" for d in det[:40]) if det else "."))
    L += ["", "**Warnings and limitations:**", ""] + [f"- {w}" for w in s["warnings"]]
    if s["blockers"]:
        L += ["", "**Blockers:**", ""] + [f"- {b}" for b in s["blockers"]]
    # E
    L += ["", "## E. Exclusions", "", "Every prefix not in `prefix_ground_truth.jsonl`, by resolution and reason "
                                       "(each reason is recorded per prefix in `human_adjudication.jsonl`):", ""]
    for r in RESOLUTIONS:
        if r in IN_GROUND_TRUTH or not by_res[r]:
            continue
        L.append(f"### {r} ({len(by_res[r])})")
        L.append("")
        reasons = defaultdict(list)
        for a in by_res[r]:
            reasons[a["exclusion_reason"]].append(a["prefix_id"])
        for reason, pids in sorted(reasons.items(), key=lambda x: (-len(x[1]), str(x[0]))):
            L.append(f"- {len(pids)} × {reason}")
            L.append(f"  - {compact_prefixes(pids)}")
        L.append("")
    # F
    L += ["## F. Readiness conclusion", "", f"**{s['readiness']}**", ""]
    if s["readiness"] == "BLOCKED":
        L.append("Safe generation is prevented: " + "; ".join(s["blockers"]) + ".")
    elif s["readiness"] == "PARTIALLY_READY":
        L.append(f"A validated human-adjudicated subset of {c.get('final_ground_truth')} of "
                 f"{c.get('total_unique_prefixes')} prefixes exists; {c.get('excluded_or_unresolved')} remain excluded "
                 "or unresolved, so this is not the complete intended dataset. It must not be described as complete.")
    else:
        L.append("All required checks passed and every prefix carries a valid human decision.")
    return "\n".join(L) + "\n"


# ---- independent verification of written outputs --------------------------------------------------------------
def verify(private: Path, out_dir: Path, *, workbook: Optional[str] = None) -> Tuple[bool, Dict[str, str]]:
    """Re-check the written outputs from the files alone (not from the build's in-memory state)."""
    res: Dict[str, str] = {}
    ok = True

    def check(name, cond, detail=""):
        nonlocal ok
        res[name] = ("PASS " if cond else "FAIL ") + detail
        ok = ok and bool(cond)

    paths = input_paths(private, workbook)
    man_p = out_dir / OUTPUT_FILES[3]
    if not man_p.is_file():
        return False, {"manifest": "FAIL missing"}
    man = json.loads(man_p.read_text(encoding="utf-8"))
    for name, meta in man["outputs"].items():
        check(f"hash:{name}", (out_dir / name).is_file() and gt.sha256_file(out_dir / name) == meta["sha256"])
    for k, meta in man["inputs"].items():
        if meta.get("sha256") is not None:
            check(f"input_hash:{k}", paths[k].is_file() and gt.sha256_file(paths[k]) == meta["sha256"])

    def load(name):
        recs, errs = [], 0
        for line in (out_dir / name).read_text(encoding="utf-8").splitlines():
            try:
                recs.append(json.loads(line))
            except json.JSONDecodeError:
                errs += 1
        return recs, errs
    adj, e1 = load(OUTPUT_FILES[0])
    gtr, e2 = load(OUTPUT_FILES[1])
    check("every_line_parses", e1 == 0 and e2 == 0, f"{e1} + {e2} unparseable lines")
    if man["readiness"] == "BLOCKED":
        check("blocked_run_has_no_ground_truth", not gtr, f"{len(gtr)} records")
        return ok, res
    work = {w["item_key"]: w for w in gt.read_jsonl(paths["work_items"])}
    key_map = json.loads(paths["key_map"].read_text(encoding="utf-8"))
    expected = {(key, k) for key, w in work.items() for k in w["checkpoints"]}
    adj_ids = [(a["item_key"], a["checkpoint_k"]) for a in adj]
    gt_ids = [(r["item_key"], r["checkpoint_k"]) for r in gtr]
    check("no_duplicate_prefixes", len(adj_ids) == len(set(adj_ids)) and len(gt_ids) == len(set(gt_ids)))
    check("adjudication_covers_every_prefix", set(adj_ids) == expected, f"{len(set(adj_ids))}/{len(expected)}")
    check("ground_truth_maps_to_work_items", all(key in work and k in work[key]["checkpoints"] for key, k in gt_ids))
    split_ok = all(SPLIT_NAMES.get((key_map.get(r["item_key"]) or {}).get("split")) == r["split"] for r in gtr + adj)
    check("split_preserved", split_ok)
    by_id = {(a["item_key"], a["checkpoint_k"]): a for a in adj}
    check("ground_truth_count_matches_adjudication", len(gtr) == sum(a["in_ground_truth"] for a in adj))
    check("no_unresolved_prefix_in_ground_truth",
          all(by_id.get(i, {}).get("resolution_status") in IN_GROUND_TRUTH for i in gt_ids))
    check("explicit_accept_or_correct", all(r["human_decision"] in ("accept", "correct") and
                                            (by_id[(r["item_key"], r["checkpoint_k"])]["human_decision"] or {})
                                            .get("decision") == r["human_decision"] for r in gtr))
    check("labels_within_seven", all(set(r["labels"]) <= set(gt.LABELS) and set(r["label_strengths"]) == set(r["labels"])
                                     and set(r["label_strengths"].values()) <= set(gt.STRENGTHS) for r in gtr))
    ev_ok = all(set(e["label"] for e in r["evidence"]) == set(r["labels"]) and all(e["commands"] for e in r["evidence"])
                for r in gtr)
    check("every_label_has_evidence", ev_ok)
    check("evidence_within_checkpoint", all(1 <= c["i"] <= r["checkpoint_k"] for r in gtr for e in r["evidence"]
                                            for c in e["commands"]))
    passes = {src: {x["item_key"]: x for x in gt.read_jsonl(paths[src])} for src in ("pass_a", "pass_b")}
    mapping = gt.parse_mapping_table(paths["guideline"].read_text(encoding="utf-8"))
    st_bad, flag_bad, review_bad = [], [], []
    for r in gtr:
        key, k = r["item_key"], r["checkpoint_k"]
        if r["human_decision"] == "accept":
            cron = any(gt.persistence_only_from_cron_listing(passes[s].get(key), k) for s in passes)
        else:
            ids = {m for e in r["evidence"] if e["label"] == "Persistence" for c in e["commands"] for m in c["mapping_ids"]}
            cron = ids == {gt.CRON_LISTING_MAPPING}
        cron = cron and "Persistence" in r["labels"]
        if r["status"] != final_status(r["label_strengths"]) or r.get("status_rule") != STATUS_RULE:
            st_bad.append(r["prefix_id"])
        if bool(r.get("mandatory_review")) != cron:
            flag_bad.append(r["prefix_id"])
        if cron and undocumented_review(by_id[(key, k)]["human_decision"]):
            review_bad.append(r["prefix_id"])
    check("status_recomputed", not st_bad, compact_prefixes(st_bad) if st_bad else f"{STATUS_RULE} precedence")
    check("mandatory_review_flag_retained", not flag_bad, compact_prefixes(flag_bad) if flag_bad else "")
    check("mandatory_review_documented_for_included", not review_bad, compact_prefixes(review_bad) if review_bad else "")
    harmless_bad = [r["prefix_id"] for r in gtr if "Harmless" in r["labels"] and not any(
        e["label"] == "Harmless" and any(m.startswith("HAR-") or m == "UNLISTED" for c in e["commands"]
                                         for m in c["mapping_ids"]) for e in r["evidence"])]
    empty_bad = [r["prefix_id"] for r in gtr if not r["labels"] and r["status"] != "INSUFFICIENT_EVIDENCE"]
    check("no_absence_based_harmless", not harmless_bad and not empty_bad, compact_prefixes(harmless_bad + empty_bad))
    map_bad = [r["prefix_id"] for r in gtr for e in r["evidence"] for c in e["commands"] for m in c["mapping_ids"]
               if m != "UNLISTED" and (m not in mapping or e["label"] not in mapping[m])]
    check("evidence_mappings_exist_in_approved_table", not map_bad, compact_prefixes(map_bad))
    leak = [r for r in gtr + adj if "session_id" in json.dumps(r) or "row" in r]
    check("no_session_identifiers", not leak)
    return ok, res


# ---- CLI --------------------------------------------------------------------------------------------------------
def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m scripts.prefix_gt.finalize", description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--private-dir", type=Path, default=gt.PRIVATE)
        p.add_argument("--out-dir", type=Path, default=None, help="default: <private-dir>/final_gt")
        p.add_argument("--workbook", default=None, help=f"workbook file name in the private dir "
                                                        f"(default {INPUT_FILES['workbook']})")
        if name == "build":
            p.add_argument("--annotator-guideline-copy", type=Path, action="append", default=[],
                           help="a guideline copy an annotator used; its SHA-256 must equal the approved one")
            p.add_argument("--reference-pass-a", type=Path, default=None,
                           help="the pass A file the workbook audited, to describe differences (read only)")
            p.add_argument("--reference-pass-b", type=Path, default=None,
                           help="the pass B file the workbook audited, to describe differences (read only)")
    a = ap.parse_args(argv)
    out = a.out_dir or (a.private_dir / "final_gt")
    if a.cmd == "build":
        s = build(a.private_dir, out, workbook=a.workbook, annotator_guideline_copies=a.annotator_guideline_copy,
                  reference_passes={"pass_a": a.reference_pass_a, "pass_b": a.reference_pass_b})
        ok, vres = verify(a.private_dir, out, workbook=a.workbook)
        print(json.dumps({"readiness": s["readiness"], "counts": {k: v for k, v in s["counts"].items()
                                                                   if not isinstance(v, dict)},
                          "blockers": s["blockers"], "warnings": s["warnings"], "verify_ok": ok}, indent=2))
        if not ok:
            print(json.dumps(vres, indent=2), file=sys.stderr)
            return 1
        return 2 if s["readiness"] == "BLOCKED" else 0
    ok, vres = verify(a.private_dir, out, workbook=a.workbook)
    print(json.dumps({"ok": ok, "checks": vres}, indent=2))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
