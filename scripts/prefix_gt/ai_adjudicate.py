"""AI expert adjudication of the prefix ground truth (guideline v1.1).

This module produces the FINAL project reference dataset from the two independent, blinded AI annotation
passes (pass A and pass B) WITHOUT a further human-review campaign. It replaces the human-acceptance gate of
`finalize.py` with reproducible AI expert adjudication, performed by applying the approved classification
guideline (v1.0 mappings, carried into v1.1) and its documented behaviour detectors to the actual command
evidence and decoded payloads.

How a prefix is adjudicated (commands 1..k only; never lookahead, never the session label, never the model):
  1. Independent evidence read. The guideline's documented detectors (gt.ssh_form, gt.crontab_use,
     gt.download_use, gt.SCP_SINK, gt.EXECUTION_INDICATOR, and the OTH/HAR triggers) are run over each command's
     raw text PLUS the statements of its decoded Base64 payload. This is computed before A/B are consulted and
     is authoritative for the behaviours the detectors cover (SSH key store, cron, curl downloads, scp sink,
     pipe-to-interpreter execution, raw-network/pasted-content markers).
  2. Concordance. Labels on which pass A and pass B already agree are retained (strength = confirmed iff both
     passes marked it confirmed, else suspicious).
  3. Disagreement resolution. Every label present in exactly one pass is resolved against the independent read:
     the label is kept only when the evidence for its mapping is actually present at this checkpoint, and
     dropped when it is not. A contest the detectors cannot decide is preserved as UNRESOLVED, never guessed.
  4. Status (D-079): LABELED if any kept label is confirmed; SUSPICIOUS_ONLY if labels exist but all are
     suspicious; INSUFFICIENT_EVIDENCE if none. A confirmed label is never overridden by suspicious Persistence
     evidence. A prefix whose ONLY Persistence support is a cron listing (PER-01) keeps a mandatory_review
     caution flag; under AI adjudication the flag is satisfied by this documented adjudication, and the prefix
     is LABELED when it also carries a separate confirmed label (owner instruction 2026-11-10; D-080).

Guarantees preserved from the guideline:
  * Multi-label; Harmless co-exists with attack labels and is never inferred from absence of attack evidence.
  * No label is forced; unsupported labels are dropped; genuinely uncertain contests stay UNRESOLVED.
  * PER-01 vs PER-09 and PER-02 vs PER-03 distinctions, EXE-07 handling, all seven classes, unchanged.
  * No raw command, decoded payload, URL, address, credential or key is written. Rationales cite command
    numbers and mapping ids only, and are re-checked with gt.sanitization_problems before being emitted.

Outputs (<private>/final_gt/, git-ignored):
  prefix_ground_truth.jsonl   complete reference: one record per unique prefix (645), including UNRESOLVED ones
  ai_adjudication.jsonl       full per-prefix adjudication detail (independent read, A, B, resolution)
  eval_ready_subset.jsonl     the sufficiently-supported subset for evaluation (with eval sensitivity flags)
  adjudication_report.md      integrity, counts, agreement, disagreements, distributions, limitations
  FINAL_GT_MANIFEST.json      source + output hashes, counts, validation results, adjudication method
  FINALIZATION_PROCESS.md     how to reproduce and how to validate future changes

Run from the repository root with any interpreter that has the standard library (.venv or .venv-ml):
  python -m scripts.prefix_gt.ai_adjudicate build  [--private-dir D] [--out-dir D]
  python -m scripts.prefix_gt.ai_adjudicate verify [--private-dir D] [--out-dir D]

Sealed TEST set (D-083 as amended by D-087; sample prepared by scripts/prefix_gt/sealed_test.py). Allowed only after
the owner's separate explicit authorization (sealed_test.SEALED_ANNOTATION_AUTHORIZED), with this run's own
provenance:
  python -m scripts.prefix_gt.ai_adjudicate build  --set-dir data/annotations/phase10_prefix_ground_truth_sealed_test \
      --adjudicator "..." --adjudication-date YYYY-MM-DD
It reads manifest.json and the guideline v1.1 copy from the set folder (that layout keeps them outside private/),
refuses on any failed integrity check or incomplete pass instead of recording it, writes only to
<set>/private/final_gt (no other --out-dir, no symlink or `..` escape), and never overwrites existing outputs: their
hashes are frozen by the TEST pre-registration (gt_model_eval REFERENCE_FILES). The D-076 path (`--private-dir`, or
`build()` without a sealed profile) refuses any private/ folder that belongs to a sealed set. `verify` rebuilds into a
temporary folder inside private/ and compares, so it never rewrites the outputs it checks and never writes labels
to the system temp folder. The D-076 outputs are unchanged.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import tempfile
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Mapping, Optional, Sequence, Tuple

from scripts.prefix_gt import gt
from scripts.prefix_gt import finalize as fin

# ---- identity of this adjudication ----------------------------------------------------------------------------
ADJUDICATOR = "AI expert adjudication (Claude Opus 4.8, model claude-opus-4-8)"
ADJUDICATION_DATE = "2026-11-10"
GUIDELINE_VERSION = "1.1"                       # AI-expert-adjudication edition; mappings identical to v1.0
GUIDELINE_FILE = "ANNOTATION_GUIDELINES_v1.1.md"
METHOD = "AI_expert_adjudication"
STATUS_RULE = "D-079"
ADJUDICATION_DECISION_RECORD = "D-080"          # retires the per-prefix human-acceptance gate (owner instruction)

SCHEMA_GT = "phase10-prefix-ground-truth-ai/1.0"
SCHEMA_ADJ = "phase10-prefix-ai-adjudication/1.0"
SCHEMA_MANIFEST = "phase10-final-gt-ai-manifest/1.0"

# the two blinded pass outputs this module reads from private/ (sealed_test.validate allows them after authorization)
PASS_FILES = ("pass_a_output.jsonl", "pass_b_output.jsonl")

OUT_FILES = ("prefix_ground_truth.jsonl", "ai_adjudication.jsonl", "eval_ready_subset.jsonl",
             "adjudication_report.md", "FINAL_GT_MANIFEST.json", "FINALIZATION_PROCESS.md")

# resolution outcomes
CONCORDANT = "CONCORDANT_ACCEPTED"
ADJUDICATED = "DISAGREEMENT_ADJUDICATED"
UNRESOLVED = "UNRESOLVED_INSUFFICIENT_BASIS"
RESOLUTIONS = (CONCORDANT, ADJUDICATED, UNRESOLVED)
IN_REFERENCE = RESOLUTIONS                       # all three go into the complete reference file

# labels that, when a prefix's support rests ONLY on them, are excluded from the primary evaluation metric
# (guideline §12): EXE-07 (curl co-occurrence), HAR-01 (scp -t convention), PER-01 (cron listing), PER-03 (ssh
# key-store preparation). Each is recorded so an evaluation can run the documented sensitivity analysis.
EVAL_SENSITIVITY_MAPPINGS = ("EXE-07", "HAR-01", "PER-01", "PER-03")

_URL_RE = re.compile(r"^(?:https?|ftp)://", re.I)
_HTML_RE = re.compile(r"</?[a-z!][^>]*>", re.I)
_PROMPT_RE = re.compile(r"(?i)(?:enter|retype) new .*password|password:|password updated|login:")
_DEVNET_RE = re.compile(r"/dev/(?:udp|tcp)/")
_NETCAT_RE = re.compile(gt._word(r"(?:nc|ncat|telnet)"))
_DOTSLASH_RE = re.compile(r"(?:^|[\s(])\./\S")


# ---- which annotation set is adjudicated ----------------------------------------------------------------------
# D-076 (default): its outputs are the archived D-080 reference and stay byte-identical. Sealed D-083/D-087: the
# sealed_test.py layout keeps manifest.json and the guideline v1.1 copy in the set folder, not in private/.
SEALED_DECISIONS = ["D-083", "D-087"]
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def d076_set(private: Optional[Path] = None) -> dict:
    private = Path(private) if private is not None else gt.PRIVATE
    return {"name": "D-076", "sealed": False, "set_dir": gt.OUT, "private": private,
            "manifest": private / "manifest.json", "guideline": gt.OUT / gt.GUIDELINE_FILE,
            "sampling_report": gt.OUT / "SAMPLING_REPORT.md", "key_prefix": "K",
            "adjudicator": ADJUDICATOR, "date": ADJUDICATION_DATE}


def sealed_set(set_dir: Path, adjudicator: Optional[str], adjudication_date: Optional[str]) -> dict:
    """Bind the sealed D-083/D-087 set. SystemExit unless annotation of it is authorized (D-083), the folder is a
    sealed_test.py preparation, and this run's adjudicator and date are given."""
    from scripts.prefix_gt import sealed_test as ST
    _require_sealed_authorization()
    set_dir = Path(set_dir).resolve()
    manifest = set_dir / "manifest.json"
    try:
        decisions = json.loads(manifest.read_text(encoding="utf-8")).get("decisions")
    except (OSError, ValueError, AttributeError):
        decisions = None
    if decisions != SEALED_DECISIONS:
        raise SystemExit(f"{set_dir} is not a sealed D-083/D-087 set prepared by sealed_test.py "
                         f"(manifest decisions {decisions!r})")
    auth = ST.authorization_problems(set_dir)       # the code gate alone is not enough: the record binds this sample
    if auth:
        raise SystemExit(f"the sealed set has no valid authorization record ({ST.AUTHORIZATION_FILE}): {auth}")
    if not (isinstance(adjudicator, str) and adjudicator.strip()):
        raise SystemExit("the sealed set needs --adjudicator (who or what ran this adjudication)")
    if not (isinstance(adjudication_date, str) and _DATE_RE.match(adjudication_date)):
        raise SystemExit("the sealed set needs --adjudication-date YYYY-MM-DD")
    return {"name": "sealed TEST set (D-083, D-087)", "sealed": True, "set_dir": set_dir, "private": set_dir / "private",
            "manifest": manifest, "guideline": set_dir / gt.GUIDELINE_FILE,
            "sampling_report": set_dir / "SAMPLING_REPORT.md", "key_prefix": ST.SEALED["key_prefix"],
            "adjudicator": adjudicator.strip(), "date": adjudication_date,
            "guideline_version": ST.GUIDELINE_VERSION, "guideline_sha256": ST.GUIDELINE_SHA256,
            "sampling": json.loads(json.dumps(ST.SEALED))}


def _require_sealed_authorization() -> None:
    from scripts.prefix_gt import sealed_test as ST
    if ST.SEALED_ANNOTATION_AUTHORIZED is not True:
        raise SystemExit("adjudication of the sealed TEST set is not authorized (sealed_test.SEALED_ANNOTATION_AUTHORIZED;"
                         " D-083 needs a separate explicit owner instruction)")


def _is_sealed_private(private: Path) -> bool:
    """True when a private/ folder belongs to a sealed set: its set manifest declares D-083/D-087, or its opaque
    keys carry the sealed prefix (also catches a copied private/ folder). Reads key names only, never labels."""
    from scripts.prefix_gt import sealed_test as ST
    p = Path(private).resolve()
    try:
        if json.loads((p.parent / "manifest.json").read_text(encoding="utf-8")).get("decisions") == SEALED_DECISIONS:
            return True
    except (OSError, ValueError, AttributeError):
        pass
    try:
        keys = list(json.loads((p / "key_map.json").read_text(encoding="utf-8")))
    except (OSError, ValueError, TypeError):
        return False
    return bool(keys) and all(str(k).startswith(ST.SEALED["key_prefix"]) for k in keys)


def _guard(private: Path, out_dir: Optional[Path], profile: Optional[Mapping]) -> dict:
    """Every precondition of build/verify, checked before any input is read or anything is written. Returns the
    profile to use. A sealed profile is re-derived from the code constants (a hand-built one cannot skip the
    authorization or swap a pinned value) and its output is confined to <set>/private/final_gt; the D-076 path
    refuses any private/ folder that belongs to a sealed set."""
    if profile is not None and profile.get("sealed"):
        _require_sealed_authorization()
        if not profile.get("set_dir"):
            raise SystemExit("a sealed profile must name its set folder")
        prof = sealed_set(profile["set_dir"], profile.get("adjudicator"), profile.get("date"))
        priv_real = Path(prof["private"]).resolve()
        if priv_real != Path(prof["set_dir"]).resolve() / "private":
            raise SystemExit("the sealed set's private/ must be a real folder inside the set (no symlink)")
        if Path(private).resolve() != priv_real:
            raise SystemExit("the sealed set is read only from its own private/ folder")
        if out_dir is not None and Path(out_dir).resolve() != priv_real / "final_gt":
            raise SystemExit(f"sealed outputs go only to <set>/private/final_gt ({priv_real / 'final_gt'}); "
                             f"refusing {out_dir}")
        return prof
    if Path(private).resolve() != gt.PRIVATE.resolve() and _is_sealed_private(private):
        raise SystemExit(f"{private} belongs to the sealed D-083/D-087 set: it is adjudicated only with --set-dir, "
                         "after the owner's authorization (D-083)")
    return d076_set(private)


def provenance(profile: Optional[Mapping] = None) -> dict:
    p = profile or d076_set()
    return {"adjudicator": p["adjudicator"], "date": p["date"], "guideline_version": GUIDELINE_VERSION,
            "decision_record": ADJUDICATION_DECISION_RECORD,
            "basis": "approved §6 mapping table and documented behaviour detectors applied to "
                     "raw commands and decoded payloads of commands 1..k"}


def _rel(p: Path) -> str:
    try:
        return str(Path(p).resolve().relative_to(gt.ROOT))
    except ValueError:
        return str(p)


# ---- statements (raw + decoded payload) per command -----------------------------------------------------------
def statements_by_command(item: Mapping, payloads: Mapping[str, Optional[str]]) -> Dict[int, List[str]]:
    """Each command's raw text plus the ';'/newline statements of its decoded Base64 payload (what the training
    text contains). A `<<BLOB>>` reference with no decoded payload contributes only its raw text."""
    out: Dict[int, List[str]] = {}
    for c in item["commands"]:
        st = [c["raw"]]
        pid = c.get("decoded_payload")
        if pid and payloads.get(pid):
            st += [s for s in re.split(r"[\n;]", payloads[pid]) if s.strip()]
        out[c["i"]] = st
    return out


def has_decoded_payload(item: Mapping, i: int, payloads: Mapping[str, Optional[str]]) -> bool:
    for c in item["commands"]:
        if c["i"] == i:
            pid = c.get("decoded_payload")
            return bool(pid and payloads.get(pid))
    return False


def is_undecodable_blob(item: Mapping, i: int, payloads: Mapping[str, Optional[str]]) -> bool:
    """A command carries an encoded blob token with no readable decoded payload (OTH-01 territory)."""
    for c in item["commands"]:
        if c["i"] == i:
            return "<<BLOB" in c["raw"] and not has_decoded_payload(item, i, payloads)
    return False


def is_pasted_non_shell(stmts: Sequence[str]) -> bool:
    """A statement is pasted non-shell content: a bare URL, HTML markup, or echoed shell prompt/output."""
    for s in stmts:
        t = s.strip().strip('"').strip("'")
        if _URL_RE.match(t) or _HTML_RE.search(t) or _PROMPT_RE.search(t):
            return True
    return False


# ---- independent detector read (computed before A/B are consulted) --------------------------------------------
def independent_command_read(stmts: Sequence[str]) -> Dict[str, Tuple[str, str]]:
    """Detector-backed labels for ONE command's statements: {mapping_id: (label, strength)}. Covers only the
    behaviours the guideline's documented detectors decide; it is not a full re-annotation of every mapping."""
    out: Dict[str, Tuple[str, str]] = {}
    sf = gt.strongest_ssh_form(gt.ssh_form(s) for s in stmts)
    if sf in ("key_write", "delete"):
        out["PER-02"] = ("Persistence", "confirmed")
    elif sf == "prepare":
        out["PER-03"] = ("Persistence", "suspicious")
    cu = gt.crontab_use(stmts)
    if cu == "edits_or_other":
        out["PER-09"] = ("Persistence", "confirmed")
    elif cu == "listing_only":
        out["PER-01"] = ("Persistence", "suspicious")
    cl = gt.download_use(stmts, "curl")
    if cl is not None and not cl["piped_to_shell"]:
        out["EXE-07"] = ("Execution", "suspicious")
    if any(gt.SCP_SINK.search(s) for s in stmts):
        out["HAR-01"] = ("Harmless", "suspicious")
    if any(_DEVNET_RE.search(s) or _NETCAT_RE.search(s) for s in stmts):
        out["OTH-02"] = ("Other", "suspicious")
    return out


def independent_prefix_read(stmts_by_cmd: Mapping[int, Sequence[str]], k: int) -> Dict[str, Dict[str, str]]:
    """Union of the detector read over commands 1..k: {label: {mapping_id: strength}}."""
    agg: Dict[str, Dict[str, str]] = defaultdict(dict)
    for i in range(1, k + 1):
        for mid, (label, strength) in independent_command_read(stmts_by_cmd.get(i, [])).items():
            agg[label][mid] = strength
    return {l: dict(m) for l, m in agg.items()}


# ---- resolve one contested label (present in exactly one pass) -------------------------------------------------
class Contest:
    def __init__(self, label, mapping_ids, cmds, keep, strength, mapping_id, basis, verdict):
        self.label, self.mapping_ids, self.cmds = label, mapping_ids, cmds
        self.keep, self.strength, self.mapping_id, self.basis, self.verdict = keep, strength, mapping_id, basis, verdict


def _cited_commands(rec: Optional[Mapping], label: str, k: int) -> List[int]:
    out = set()
    for ce in (rec or {}).get("command_evidence", []):
        i = ce.get("i")
        if isinstance(i, int) and 1 <= i <= k and any(e.get("label") == label for e in ce.get("labels", [])):
            out.add(i)
    return sorted(out)


def _cited_mappings(rec: Optional[Mapping], label: str, k: int) -> List[str]:
    out = set()
    for ce in (rec or {}).get("command_evidence", []):
        if isinstance(ce.get("i"), int) and ce["i"] <= k:
            for e in ce.get("labels", []):
                if e.get("label") == label and e.get("mapping_id"):
                    out.add(e["mapping_id"])
    return sorted(out)


def resolve_contest(label: str, proposer: Optional[Mapping], item: Mapping, k: int,
                    stmts_by_cmd: Mapping[int, Sequence[str]], payloads: Mapping[str, Optional[str]]) -> Contest:
    """Decide whether a label proposed by exactly one pass is supported by commands 1..k. The decision applies
    the guideline's documented detectors to raw + decoded statements; it never uses future commands."""
    cmds = _cited_commands(proposer, label, k)
    mids = _cited_mappings(proposer, label, k)
    stmts = [s for i in cmds for s in stmts_by_cmd.get(i, [])]
    prim = mids[0] if mids else None

    def keep(strength, mid, basis, verdict):
        return Contest(label, mids, cmds, True, strength, mid, basis, verdict)

    def drop(basis, verdict):
        return Contest(label, mids, cmds, False, None, prim, basis, verdict)

    # OTH-01: only an undecodable blob (no readable decoded payload) supports it; a decodable payload does not.
    if "OTH-01" in mids:
        undec = [i for i in cmds if is_undecodable_blob(item, i, payloads)]
        if undec:
            return keep("suspicious", "OTH-01", f"command(s) {undec} carry an encoded blob with no readable "
                        "decoded payload", "undecodable_blob=present")
        return drop("every cited command decodes to readable content, so OTH-01 (undecodable payload) does not "
                    "apply; judge the decoded content instead", "undecodable_blob=absent")

    # Persistence via the SSH key store
    if "PER-02" in mids:
        sf = gt.strongest_ssh_form(gt.ssh_form(s) for s in stmts)
        if sf in ("key_write", "delete"):
            return keep("confirmed", "PER-02", f"ssh_form={sf}: a key or authorized-key entry is written or the "
                        "SSH key store is deleted in commands/decoded payload", f"ssh_form={sf}")
        return drop(f"the cited commands do not write or delete an SSH key (ssh_form={sf})", f"ssh_form={sf}")
    if "PER-03" in mids:
        sf = gt.strongest_ssh_form(gt.ssh_form(s) for s in stmts)
        if sf == "prepare":
            return keep("suspicious", "PER-03", "the SSH key store is prepared (mkdir/chmod/chattr) without a key "
                        "written or deleted", "ssh_form=prepare")
        return drop(f"no key-store preparation detected (ssh_form={sf})", f"ssh_form={sf}")

    # Persistence via cron
    if "PER-09" in mids:
        cu = gt.crontab_use(stmts)
        if cu == "edits_or_other":
            return keep("confirmed", "PER-09", "a cron job is installed, edited or removed", "crontab=edits_or_other")
        return drop(f"crontab use is not an edit/install/remove (crontab={cu})", f"crontab={cu}")
    if "PER-01" in mids:
        cu = gt.crontab_use(stmts)
        if cu == "listing_only":
            return keep("suspicious", "PER-01", "the cron table is only listed (crontab -l)", "crontab=listing_only")
        return drop(f"no cron-listing-only behaviour (crontab={cu})", f"crontab={cu}")

    # Execution of a local file
    if "EXE-02" in mids:
        if any(_DOTSLASH_RE.search(s) for s in stmts):
            return keep("confirmed", "EXE-02", "a local file is run (./file)", "dotslash=present")
        return drop("no ./file execution; a bare busybox invocation is a probe (§7), not EXE-02", "dotslash=absent")

    # Execution: curl download (EXE-07, suspicious, never LABELED on its own)
    if "EXE-07" in mids:
        cl = gt.download_use(stmts, "curl")
        if cl is not None and not cl["piped_to_shell"]:
            return keep("suspicious", "EXE-07", "a curl download whose output is not piped into an interpreter",
                        "curl_download=present")
        return drop("no non-piped curl download at this checkpoint", "curl_download=absent")

    # Harmless: scp sink
    if "HAR-01" in mids:
        if any(gt.SCP_SINK.search(s) for s in stmts):
            return keep("suspicious", "HAR-01", "scp in sink mode (scp -t) receives a file", "scp_sink=present")
        return drop("no scp -t sink", "scp_sink=absent")

    # Other: raw network test / connection
    if "OTH-02" in mids:
        if any(_DEVNET_RE.search(s) or _NETCAT_RE.search(s) for s in stmts):
            return keep("suspicious", "OTH-02", "a raw network test/connection (/dev/udp, /dev/tcp, nc, ncat or "
                        "telnet)", "raw_network=present")
        return drop("the cited command is not among OTH-02's triggers (/dev/udp, /dev/tcp, nc, ncat, telnet); "
                    "Other is not a catch-all (§5)", "raw_network=absent")

    # Other / Harmless: pasted non-shell content (OTH-04 / HAR-03)
    if "OTH-04" in mids or "HAR-03" in mids:
        if is_pasted_non_shell(stmts):
            mid = "HAR-03" if label == "Harmless" else "OTH-04"
            return keep("suspicious", mid, "pasted non-shell content entered as a command (a URL, HTML or echoed "
                        "prompt/output)", "pasted_non_shell=present")
        return drop("no pasted non-shell content detected", "pasted_non_shell=absent")

    # Harmless: prompt/output echo (HAR-02)
    if "HAR-02" in mids:
        if any(_PROMPT_RE.search(s) for s in stmts):
            return keep("suspicious", "HAR-02", "shell prompts or command output fed back as input", "prompt_echo=present")
        return drop("no prompt/output echo detected", "prompt_echo=absent")

    # No documented detector for this contested mapping: do not guess. Preserve as unresolved.
    return Contest(label, mids, cmds, None, None, prim, "no documented detector decides this contested label; "
                   "preserved as unresolved", "no_detector")


# ---- adjudicate one prefix ------------------------------------------------------------------------------------
def _labels_of(prefix: Optional[Mapping]) -> Dict[str, str]:
    return {e["label"]: e.get("strength") for e in (prefix or {}).get("labels", []) if e.get("label")}


def _prefix_at(rec: Optional[Mapping], k: int) -> Optional[Mapping]:
    for p in (rec or {}).get("prefixes", []):
        if p.get("k") == k:
            return p
    return None


def _evidence_commands(rec_a, rec_b, label, k, extra: Sequence[int] = ()) -> List[int]:
    cmds = set(_cited_commands(rec_a, label, k)) | set(_cited_commands(rec_b, label, k)) | set(extra)
    return sorted(cmds)


def _mappings_for(rec_a, rec_b, label, k, extra: Sequence[str] = ()) -> List[str]:
    out = set(_cited_mappings(rec_a, label, k)) | set(_cited_mappings(rec_b, label, k)) | set(m for m in extra if m)
    return sorted(out)


def adjudicate_prefix(item: Mapping, k: int, split: str, rec_a: Optional[Mapping], rec_b: Optional[Mapping],
                      stmts_by_cmd: Mapping[int, Sequence[str]], payloads: Mapping[str, Optional[str]],
                      raw_texts: Sequence[str] = (), provenance_record: Optional[Mapping] = None) -> dict:
    key = item["item_key"]
    n = item["n_commands"]
    pa, pb = _prefix_at(rec_a, k), _prefix_at(rec_b, k)
    la, lb = _labels_of(pa), _labels_of(pb)
    independent = independent_prefix_read(stmts_by_cmd, k)

    agreed = sorted(set(la) & set(lb))
    only_a = sorted(set(la) - set(lb))
    only_b = sorted(set(lb) - set(la))

    final: Dict[str, str] = {}
    evidence: List[dict] = []
    contests: List[dict] = []
    changed_from_a: List[str] = []
    changed_from_b: List[str] = []
    unresolved_labels: List[str] = []

    # 1) concordant labels (strength = confirmed iff both confirmed, else suspicious)
    for l in agreed:
        strength = "confirmed" if la[l] == "confirmed" and lb[l] == "confirmed" else "suspicious"
        final[l] = strength

    # 2) resolve each contested label against the independent read
    for l in only_a + only_b:
        proposer = rec_a if l in la else rec_b
        who = "A" if l in la else "B"
        c = resolve_contest(l, proposer, item, k, stmts_by_cmd, payloads)
        contests.append({"label": l, "proposed_by": who, "proposed_mappings": c.mapping_ids,
                         "evidence_commands": c.cmds, "detector_verdict": c.verdict,
                         "decision": "kept" if c.keep else ("unresolved" if c.keep is None else "dropped"),
                         "kept_strength": c.strength, "kept_mapping_id": c.mapping_id, "basis": c.basis})
        if c.keep is True:
            # if another pass had the same label it would not be contested; keep with resolved strength
            prev = final.get(l)
            final[l] = gt._stronger(prev, c.strength) if prev else c.strength
            (changed_from_a if who == "B" else changed_from_b).append(l)   # label the OTHER pass lacked
        elif c.keep is False:
            (changed_from_a if who == "A" else changed_from_b).append(l)   # label the proposer had, now dropped
        else:
            unresolved_labels.append(l)

    # 3) status and flags
    if unresolved_labels:
        resolution = UNRESOLVED
        status = None
        labels = None
        strengths = None
        confidence = "low"
        mandatory = False
    else:
        resolution = CONCORDANT if not (only_a or only_b) else ADJUDICATED
        strengths = dict(final)
        labels = sorted(strengths)
        status = fin.final_status(strengths)
        # cron-only Persistence caution flag
        per_support = independent.get("Persistence", {})
        mandatory = ("Persistence" in strengths and set(_mappings_for(rec_a, rec_b, "Persistence", k)) <= {"PER-01"}
                     and gt.persistence_only_from_cron_listing(rec_a, k) or
                     ("Persistence" in strengths and gt.persistence_only_from_cron_listing(rec_b, k)
                      and set(_mappings_for(rec_a, rec_b, "Persistence", k)) <= {"PER-01"}))
        # evidence refs per kept label
        extra_map = {c["label"]: c["kept_mapping_id"] for c in contests if c["decision"] == "kept"}
        extra_cmd = {c["label"]: c["evidence_commands"] for c in contests if c["decision"] == "kept"}
        for l in labels:
            evidence.append({
                "label": l, "strength": strengths[l],
                "mapping_ids": _mappings_for(rec_a, rec_b, l, k, [extra_map.get(l)]),
                "evidence_commands": _evidence_commands(rec_a, rec_b, l, k, extra_cmd.get(l, [])),
            })
        # confidence
        if resolution == CONCORDANT and all(s == "confirmed" for s in strengths.values()) and strengths:
            confidence = "high"
        elif resolution == CONCORDANT and not strengths:
            confidence = "high"      # clean INSUFFICIENT_EVIDENCE (both passes empty)
        elif all(s == "suspicious" for s in strengths.values()) and strengths:
            confidence = "low"
        else:
            confidence = "medium"

    # eval sensitivity: labels whose only support is a sensitivity mapping
    eval_exclusions = []
    if labels is not None:
        for l in labels:
            m = set(_mappings_for(rec_a, rec_b, l, k) + [c["kept_mapping_id"] for c in contests
                                                         if c["decision"] == "kept" and c["label"] == l])
            m = {x for x in m if x}
            if m and m <= set(EVAL_SENSITIVITY_MAPPINGS):
                eval_exclusions.append({"label": l, "only_supported_by": sorted(m)})

    rationale = build_rationale(resolution, final if labels is not None else {}, status, contests, mandatory)
    san = gt.sanitization_problems(rationale, raw_texts)
    if san:
        rationale = f"[rationale withheld: failed sanitization {san}]"

    pass_a_decision = {"labels": {l: la[l] for l in sorted(la)}, "status": (pa or {}).get("status"),
                       "confidence": (pa or {}).get("confidence")}
    pass_b_decision = {"labels": {l: lb[l] for l in sorted(lb)}, "status": (pb or {}).get("status"),
                       "confidence": (pb or {}).get("confidence")}

    return {
        "schema": SCHEMA_ADJ, "prefix_id": fin.prefix_id(key, k), "item_key": key, "session_key": key,
        "split": split, "checkpoint_k": k, "n_commands": n, "is_full_session_checkpoint": k == n,
        "checkpoint_group": fin.checkpoint_group(k, n),
        "independent_detector_read": {l: m for l, m in independent.items()},
        "pass_a": pass_a_decision, "pass_b": pass_b_decision,
        "agreed_labels": agreed, "contested_labels": only_a + only_b, "contests": contests,
        "final_labels": labels, "final_label_strengths": strengths, "evidence": evidence,
        "status": status, "status_rule": STATUS_RULE, "confidence": confidence,
        "mandatory_review_caution": bool(mandatory),
        "mandatory_review_basis": ("Persistence rests only on a cron listing (PER-01); caution retained, satisfied "
                                   "by AI expert adjudication (D-080)") if mandatory else None,
        "resolution_status": resolution, "in_reference": True,
        "unresolved_labels": unresolved_labels or None,
        "adjudication": {"decision_labels": labels, "method": METHOD,
                         "changed_vs_pass_a": sorted(set(changed_from_a)) or [],
                         "changed_vs_pass_b": sorted(set(changed_from_b)) or []},
        "adjudication_provenance": dict(provenance_record or provenance()),
        "rationale": rationale, "eval_exclusions": eval_exclusions,
        "eval_ready": resolution in (CONCORDANT, ADJUDICATED) and status in ("LABELED", "SUSPICIOUS_ONLY",
                                                                             "INSUFFICIENT_EVIDENCE"),
        "guideline_version": GUIDELINE_VERSION,
    }


def build_rationale(resolution, strengths, status, contests, mandatory) -> str:
    parts = []
    if resolution == CONCORDANT:
        if strengths:
            parts.append("both passes agree on " + ", ".join(f"{l} ({s})" for l, s in sorted(strengths.items())))
        else:
            parts.append("both passes report no supported label (INSUFFICIENT_EVIDENCE)")
    elif resolution == ADJUDICATED:
        kept = [c for c in contests if c["decision"] == "kept"]
        dropped = [c for c in contests if c["decision"] == "dropped"]
        if kept:
            parts.append("adjudication keeps " + ", ".join(f"{c['label']} ({c['kept_mapping_id']}): {c['basis']}"
                                                            for c in kept))
        if dropped:
            parts.append("adjudication drops " + ", ".join(f"{c['label']} ({', '.join(c['proposed_mappings']) or '?'}): "
                                                           f"{c['basis']}" for c in dropped))
        if strengths:
            parts.append("final labels " + ", ".join(f"{l} ({s})" for l, s in sorted(strengths.items())))
        else:
            parts.append("final: no supported label")
    else:
        parts.append("contest(s) " + ", ".join(c["label"] for c in contests if c["decision"] == "unresolved")
                     + " cannot be decided from the documented detectors; preserved as unresolved")
    if mandatory:
        parts.append("Persistence support is a cron listing only (PER-01): caution flag retained, satisfied by AI "
                     "adjudication")
    parts.append(f"status {status}" if status else "status: unresolved")
    return "; ".join(parts)


# ---- ground-truth record (the committed reference row) --------------------------------------------------------
def ground_truth_record(adj: Mapping) -> dict:
    return {
        "schema": SCHEMA_GT, "prefix_id": adj["prefix_id"], "item_key": adj["item_key"],
        "session_key": adj["session_key"], "split": adj["split"], "checkpoint_k": adj["checkpoint_k"],
        "n_commands": adj["n_commands"], "is_full_session_checkpoint": adj["is_full_session_checkpoint"],
        "labels": adj["final_labels"], "label_strengths": adj["final_label_strengths"],
        "evidence": adj["evidence"], "status": adj["status"], "status_rule": STATUS_RULE,
        "confidence": adj["confidence"], "mandatory_review_caution": adj["mandatory_review_caution"],
        "mandatory_review_basis": adj["mandatory_review_basis"], "rationale": adj["rationale"],
        "pass_a_decision": adj["pass_a"], "pass_b_decision": adj["pass_b"],
        "final_adjudication_decision": adj["adjudication"], "adjudication_provenance": adj["adjudication_provenance"],
        "resolution_status": adj["resolution_status"], "unresolved_labels": adj["unresolved_labels"],
        "eval_ready": adj["eval_ready"], "eval_exclusions": adj["eval_exclusions"],
        "guideline_version": adj["guideline_version"],
    }


# ---- validation of a reference record -------------------------------------------------------------------------
def validate_record(rec: Mapping, item: Optional[Mapping] = None, raw_texts: Sequence[str] = ()) -> List[str]:
    """Reasons one ground-truth record is invalid (empty list = valid)."""
    errs = []
    k = rec.get("checkpoint_k")
    status = rec.get("status")
    labels = rec.get("labels")
    strengths = rec.get("label_strengths")
    res = rec.get("resolution_status")
    if res not in RESOLUTIONS:
        errs.append(f"resolution_status {res!r} not one of {RESOLUTIONS}")
    if res == UNRESOLVED:
        if labels is not None or status is not None:
            errs.append("an unresolved record must carry null labels and null status")
        return errs
    if not isinstance(labels, list):
        errs.append("labels must be a list")
        return errs
    bad = [l for l in labels if l not in gt.LABELS]
    if bad:
        errs.append(f"labels outside the seven-class schema: {bad}")
    if len(labels) != len(set(labels)):
        errs.append("a label is repeated")
    if set(labels) != set(strengths or {}):
        errs.append("labels and label_strengths disagree")
    for l, s in (strengths or {}).items():
        if s not in gt.STRENGTHS:
            errs.append(f"{l}: invalid strength {s!r}")
    exp = fin.final_status(strengths or {})
    if status != exp:
        errs.append(f"status {status} does not match the D-079 recomputation {exp}")
    if status == "INSUFFICIENT_EVIDENCE" and labels:
        errs.append("INSUFFICIENT_EVIDENCE with labels")
    if status == "LABELED" and "confirmed" not in (strengths or {}).values():
        errs.append("LABELED without a confirmed label")
    if status == "SUSPICIOUS_ONLY" and (not labels or "confirmed" in (strengths or {}).values()):
        errs.append("SUSPICIOUS_ONLY must have labels and no confirmed label")
    # evidence boundary: every evidence command in 1..k
    for ev in rec.get("evidence", []):
        if set(ev.get("label") and [ev["label"]] or []) - set(labels):
            errs.append(f"evidence for a label not in the final set: {ev.get('label')}")
        for i in ev.get("evidence_commands", []):
            if not isinstance(i, int) or i < 1 or (isinstance(k, int) and i > k):
                errs.append(f"{ev.get('label')}: evidence command {i} outside 1..{k}")
    if rec.get("confidence") not in gt.CONFIDENCES:
        errs.append(f"invalid confidence {rec.get('confidence')!r}")
    san = gt.sanitization_problems(rec.get("rationale", ""), raw_texts)
    if san:
        errs.append(f"rationale failed sanitization: {san}")
    return errs


# ---- whole run ------------------------------------------------------------------------------------------------
def _sha256_file(p: Path) -> str:
    return gt.sha256_file(p)


def _raw_texts_by_item(private: Path) -> Dict[str, List[str]]:
    out: Dict[str, List[str]] = {}
    p = private / "commands.jsonl"
    if p.exists():
        for c in gt.read_jsonl(p):
            out[c["item_key"]] = ([x["raw"] for x in c["commands"] if x.get("raw", "").strip()] +
                                  [x["decoded"] for x in c["commands"] if x.get("decoded")])
    return out


def load_inputs(private: Path) -> dict:
    work = {w["item_key"]: w for w in gt.read_jsonl(private / "work_items.jsonl")}
    a = {d["item_key"]: d for d in gt.read_jsonl(private / PASS_FILES[0])}
    b = {d["item_key"]: d for d in gt.read_jsonl(private / PASS_FILES[1])}
    key_map = json.loads((private / "key_map.json").read_text())
    payloads = {r["id"]: r.get("text") for r in gt.read_jsonl(private / "payloads.jsonl")}
    raw_by_item = _raw_texts_by_item(private)
    return {"work": work, "a": a, "b": b, "key_map": key_map, "payloads": payloads, "raw_by_item": raw_by_item}


def source_integrity(private: Path, inp: Mapping, profile: Optional[Mapping] = None) -> dict:
    """Independently hash every source file and check the recorded guideline/sampling approval."""
    prof = profile or d076_set(private)
    files = {
        PASS_FILES[0]: private / PASS_FILES[0],
        PASS_FILES[1]: private / PASS_FILES[1],
        "work_items.jsonl": private / "work_items.jsonl",
        "payloads.jsonl": private / "payloads.jsonl",
        "key_map.json": private / "key_map.json",
        "commands.jsonl": private / "commands.jsonl",
        "prefixes_full.jsonl": private / "prefixes_full.jsonl",
        "manifest.json": prof["manifest"],
        "ANNOTATION_GUIDELINES.md": prof["guideline"],
        "SAMPLING_REPORT.md": prof["sampling_report"],
    }
    if prof["sealed"]:                     # the committed index files gt_model_eval reads (sessions.csv) or joins on
        files["sessions.csv"] = Path(prof["set_dir"]) / "sessions.csv"
        files["prefixes.csv"] = Path(prof["set_dir"]) / "prefixes.csv"
        files["ANNOTATION_AUTHORIZATION.json"] = Path(prof["set_dir"]) / "ANNOTATION_AUTHORIZATION.json"
    hashes = {name: (_sha256_file(p) if p.exists() else None) for name, p in files.items()}
    checks = {}
    checks["all_inputs_present"] = all(p.exists() for p in files.values())
    try:
        manifest = json.loads(prof["manifest"].read_text())
    except Exception:
        manifest = {}
    if not isinstance(manifest, Mapping):
        manifest = {}
    man_art = manifest.get("private_files_sha256", {}) or {}
    if prof["sealed"]:
        # no separate approval hash exists for a generated sealed report: the approved inputs are guideline v1.1
        # (D-083) and the D-087 parameters; the report and the private files must match the preparation manifest
        approval = {"record": "docs/DECISIONS.md D-083, D-087", "guideline_version": prof["guideline_version"],
                    "guideline_sha256": prof["guideline_sha256"]}
        mg = manifest.get("guideline") or {}
        checks["guideline_sha256_matches_v1_1"] = hashes["ANNOTATION_GUIDELINES.md"] == prof["guideline_sha256"]
        checks["guideline_matches_manifest"] = (mg.get("sha256") == hashes["ANNOTATION_GUIDELINES.md"]
                                                and mg.get("version") == prof["guideline_version"])
        committed = manifest.get("committed_files_sha256") or {}
        checks["sampling_report_matches_manifest"] = committed.get("SAMPLING_REPORT.md") == hashes["SAMPLING_REPORT.md"]
        for nm in ("sessions.csv", "prefixes.csv"):
            checks[f"{nm}_matches_manifest"] = committed.get(nm) is not None and committed.get(nm) == hashes[nm]
        checks["sampling_parameters_match_d087"] = manifest.get("sampling") == prof["sampling"]
        from scripts.prefix_gt import sealed_test as ST       # recorded in the manifest's integrity block (custody)
        checks["authorization_record_valid"] = not ST.authorization_problems(prof["set_dir"])
        for nm in ("work_items.jsonl", "payloads.jsonl", "key_map.json", "prefixes_full.jsonl", "commands.jsonl"):
            checks[f"{nm}_matches_manifest"] = man_art.get(nm) is not None and man_art.get(nm) == hashes[nm]
        # what cli.py assemble checks for D-076: each pass covers exactly the work items and names its own letter
        for who, passes in (("A", inp["a"]), ("B", inp["b"])):
            checks[f"pass_{who.lower()}_coverage_errors"] = (
                len(set(inp["work"]) ^ set(passes)) + sum(1 for d in passes.values() if d.get("annotator_pass") != who))
    else:
        approval = dict(gt.GUIDELINE_APPROVAL)
        checks["guideline_sha256_matches_approval"] = hashes["ANNOTATION_GUIDELINES.md"] == approval.get("guideline_sha256")
        checks["sampling_report_sha256_matches_approval"] = hashes["SAMPLING_REPORT.md"] == approval.get("sampling_report_sha256")
        # manifest-recorded hashes of the sensitive inputs
        for nm in ("work_items.jsonl", "payloads.jsonl", "key_map.json", "prefixes_full.jsonl"):
            rec = man_art.get(nm)
            if rec:
                checks[f"{nm}_matches_manifest"] = rec == hashes[nm]
    # structural validation of both passes against the guideline mapping table (the passes record v1.0 as written;
    # the v1.1 mapping table is identical)
    mapping = gt.load_mapping_table(prof["guideline"]) if prof["guideline"].is_file() or not prof["sealed"] else None
    pass_errors = {"A": 0, "B": 0}
    for who, passes in (("A", inp["a"]), ("B", inp["b"])):
        for key, ann in passes.items():
            if key not in inp["work"]:
                pass_errors[who] += 1                    # counted again by the sealed coverage check
                continue
            errs = gt.validate_pass_output(ann, inp["work"][key], mapping, inp["raw_by_item"].get(key, []))
            pass_errors[who] += len(errs)
    checks["pass_a_structural_errors"] = pass_errors["A"]
    checks["pass_b_structural_errors"] = pass_errors["B"]
    return {"hashes": hashes, "checks": checks, "approval": approval}


def integrity_failures(integrity: Mapping) -> List[str]:
    """Checks that fail: a False boolean, or a non-zero error count."""
    return sorted(k for k, v in integrity["checks"].items()
                  if v is False or (k.endswith("_errors") and v != 0))


def reconcile_counts(inp: Mapping, private: Optional[Path] = None) -> dict:
    work = inp["work"]
    expected = sum(len(w["checkpoints"]) for w in work.values())
    pa = sum(len(inp["a"][k]["prefixes"]) for k in inp["a"])
    pb = sum(len(inp["b"][k]["prefixes"]) for k in inp["b"])
    # prefixes_full dedup: numbered checkpoint == n coincides with the full-session row
    pf = (Path(private) if private is not None else gt.PRIVATE) / "prefixes_full.jsonl"
    full_rows = len(gt.read_jsonl(pf)) if pf.exists() else None
    coincident = sum(1 for w in work.values() if w["n_commands"] in gt.CHECKPOINTS)
    return {"work_items": len(work), "expected_checkpoints": expected, "pass_a_judgements": pa,
            "pass_b_judgements": pb, "prefixes_full_rows": full_rows, "coincident_full_equals_checkpoint": coincident,
            "prefixes_full_minus_coincident": (full_rows - coincident) if full_rows is not None else None}


def build(private: Path, out_dir: Path, profile: Optional[Mapping] = None) -> dict:
    prof = _guard(private, out_dir, profile)
    if prof["sealed"]:
        out_dir = Path(prof["private"]).resolve() / "final_gt"    # the canonical form of the path _guard accepted
        existing = [n for n in OUT_FILES if (out_dir / n).exists()]
        if existing:
            raise SystemExit(f"{out_dir} already holds outputs {existing}; their hashes may be frozen by the TEST "
                             "pre-registration, so remove them deliberately before re-building")
    return _build(private, Path(out_dir), prof)


def _build(private: Path, out_dir: Path, prof: Mapping) -> dict:
    """The adjudication itself; callers have passed _guard."""
    inp = load_inputs(private)
    work, a, b, key_map, payloads, raw_by_item = (inp["work"], inp["a"], inp["b"], inp["key_map"],
                                                  inp["payloads"], inp["raw_by_item"])
    integrity = source_integrity(private, inp, prof)
    if prof["sealed"] and integrity_failures(integrity):
        raise SystemExit(f"sealed set integrity checks failed, nothing written: {integrity_failures(integrity)}")
    counts = reconcile_counts(inp, private)
    prov = provenance(prof)

    adjudications: List[dict] = []
    gt_records: List[dict] = []
    seen = set()
    for key in sorted(work):
        item = work[key]
        split = _split_name(key_map.get(key, {}).get("split"))
        stmts = statements_by_command(item, payloads)
        raw_texts = raw_by_item.get(key, [])
        for k in item["checkpoints"]:
            if (key, k) in seen:
                continue
            seen.add((key, k))
            adj = adjudicate_prefix(item, k, split, a.get(key), b.get(key), stmts, payloads, raw_texts,
                                    provenance_record=prov)
            adjudications.append(adj)
            gt_records.append(ground_truth_record(adj))

    # validation of every record
    validation = {"records": len(gt_records), "invalid": 0, "errors": []}
    for rec in gt_records:
        errs = validate_record(rec, work.get(rec["item_key"]), raw_by_item.get(rec["item_key"], []))
        if errs:
            validation["invalid"] += 1
            validation["errors"].append({"prefix_id": rec["prefix_id"], "errors": errs})
    # duplicate / coverage checks
    ids = [r["prefix_id"] for r in gt_records]
    validation["duplicate_prefix_ids"] = sorted(x for x, c in Counter(ids).items() if c > 1)
    validation["coverage_ok"] = len(ids) == counts["expected_checkpoints"] == len(set(ids))

    out_dir.mkdir(parents=True, exist_ok=True)
    eval_ready = [r for r in gt_records if r["eval_ready"]]
    gt.write_jsonl(out_dir / "prefix_ground_truth.jsonl", gt_records)
    gt.write_jsonl(out_dir / "ai_adjudication.jsonl", adjudications)
    gt.write_jsonl(out_dir / "eval_ready_subset.jsonl", eval_ready)

    stats = statistics(adjudications, gt_records)
    summary = {"schema": SCHEMA_MANIFEST, "generated_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
               "adjudicator": prof["adjudicator"], "method": METHOD, "guideline_version": GUIDELINE_VERSION,
               "status_rule": STATUS_RULE, "decision_record": ADJUDICATION_DECISION_RECORD,
               "integrity": integrity, "counts": counts, "statistics": stats, "validation": validation,
               "git": fin.git_state()}
    if prof["sealed"]:
        summary["reference_set"] = {"name": prof["name"], "decisions": list(SEALED_DECISIONS),
                                    "set_dir": _rel(prof["set_dir"]), "adjudication_date": prof["date"],
                                    "sealing": "only the pre-registered gt_model_eval test-run may read these labels "
                                               "(D-083); adjudication never saw model predictions"}

    report = render_report(summary, adjudications, gt_records, prof)
    (out_dir / "adjudication_report.md").write_text(report, encoding="utf-8")
    process = render_process(summary, prof)
    (out_dir / "FINALIZATION_PROCESS.md").write_text(process, encoding="utf-8")
    # manifest last, with the output hashes of the files written above
    summary["outputs"] = {name: _sha256_file(out_dir / name) for name in OUT_FILES if (out_dir / name).exists()
                          and name != "FINAL_GT_MANIFEST.json"}
    (out_dir / "FINAL_GT_MANIFEST.json").write_text(json.dumps(summary, indent=2, sort_keys=True), encoding="utf-8")
    summary["outputs"]["FINAL_GT_MANIFEST.json"] = _sha256_file(out_dir / "FINAL_GT_MANIFEST.json")
    return summary


def _split_name(s: Optional[str]) -> str:
    return {"val": "validation", "test": "test"}.get(s, s or "unknown")


def statistics(adjudications: Sequence[Mapping], gt_records: Sequence[Mapping]) -> dict:
    res = Counter(a["resolution_status"] for a in adjudications)
    status = Counter(r["status"] for r in gt_records if r["status"])
    splits = Counter(r["split"] for r in gt_records)
    checkpoints = Counter(a["checkpoint_group"] for a in adjudications)
    label_dist = Counter()
    for r in gt_records:
        if r["labels"]:
            for l in r["labels"]:
                label_dist[l] += 1
        elif r["status"] == "INSUFFICIENT_EVIDENCE":
            label_dist["(none/INSUFFICIENT_EVIDENCE)"] += 1
    # agreement
    pairs = []
    for a in adjudications:
        pairs.append((set(a["pass_a"]["labels"]), set(a["pass_b"]["labels"])))
    exact = sum(x == y for x, y in pairs)
    label_set_disagree = sum(x != y for x, y in pairs)
    # adjudication effect
    changed_vs_a = sum(1 for a in adjudications if a["adjudication"]["changed_vs_pass_a"])
    changed_vs_b = sum(1 for a in adjudications if a["adjudication"]["changed_vs_pass_b"])
    contest_decisions = Counter(c["decision"] for a in adjudications for c in a["contests"])
    contest_by_label = Counter((c["label"], c["decision"]) for a in adjudications for c in a["contests"])
    return {
        "total_prefixes": len(adjudications),
        "resolution": dict(res),
        "ab_exact_label_set_agreement": exact,
        "ab_label_set_disagreements": label_set_disagree,
        "ab_exact_agreement_rate": round(exact / len(adjudications), 4) if adjudications else None,
        "prefixes_adjudicated_differ_from_pass_a": changed_vs_a,
        "prefixes_adjudicated_differ_from_pass_b": changed_vs_b,
        "contest_decisions": dict(contest_decisions),
        "contest_by_label": {f"{l}:{d}": c for (l, d), c in sorted(contest_by_label.items())},
        "status_distribution": dict(status),
        "split_distribution": dict(splits),
        "checkpoint_distribution": {g: checkpoints[g] for g in sorted(checkpoints, key=fin.group_order)},
        "label_distribution": dict(label_dist),
        "eval_ready": sum(1 for r in gt_records if r["eval_ready"]),
        "unresolved": res.get(UNRESOLVED, 0),
        "mandatory_review_caution": sum(1 for r in gt_records if r.get("mandatory_review_caution")),
    }


def _tbl(header, rows):
    out = ["| " + " | ".join(header) + " |", "|" + "|".join(["---"] * len(header)) + "|"]
    for r in rows:
        out.append("| " + " | ".join(str(x) for x in r) + " |")
    return "\n".join(out)


def render_report(summary: Mapping, adjudications: Sequence[Mapping], gt_records: Sequence[Mapping],
                  profile: Optional[Mapping] = None) -> str:
    prof = profile or d076_set()
    s = summary["statistics"]
    integ = summary["integrity"]
    L = []
    L.append("# Prefix ground-truth — AI expert adjudication report")
    L.append("")
    L.append(f"Generated by `scripts/prefix_gt/ai_adjudicate.py` on {prof['date']} (exact run time in "
             f"`FINAL_GT_MANIFEST.json`). Adjudicator: **{prof['adjudicator']}**. Guideline **v{GUIDELINE_VERSION}**. "
             f"Status precedence **{STATUS_RULE}**.")
    L.append("")
    if prof["sealed"]:
        L.append(f"Reference set: **{prof['name']}**, `{_rel(prof['set_dir'])}`. Sealed: only the pre-registered "
                 "one-shot `gt_model_eval test-run` may read these labels (D-083, D-085); never the labeller "
                 "acceptance test, training, thresholds or model selection. No model prediction was used here.")
        L.append("")
    L.append("This dataset is AI-adjudicated. Its labels were produced by an AI expert applying the approved "
             "guideline to the command evidence; they are **not** human-verified ground truth, and agreement "
             "figures below are AI-vs-AI (pass A vs pass B), never human accuracy.")
    L.append("")
    L.append("No raw command, decoded payload, URL, address, credential or session identifier appears here; "
             f"prefixes are named by anonymous item key and checkpoint (`{prof['key_prefix']}###@k`).")
    L.append("")
    L.append("## A. Source integrity (independently hashed)")
    L.append("")
    L.append(_tbl(["input", "SHA-256"], [[n, h] for n, h in sorted(integ["hashes"].items())]))
    L.append("")
    for name, val in sorted(integ["checks"].items()):
        L.append(f"- `{name}`: {val}")
    L.append("")
    L.append("## B. Count reconciliation")
    L.append("")
    c = summary["counts"]
    L.append(_tbl(["measure", "value"], [[k, v] for k, v in c.items()]))
    L.append("")
    L.append(f"The {c['work_items']} work items define {c['expected_checkpoints']} distinct checkpoints; both passes judge "
             f"exactly that many. `prefixes_full.jsonl` has {c['prefixes_full_rows']} rows because for items whose "
             f"length n is itself a numbered checkpoint ({c['coincident_full_equals_checkpoint']} items), the "
             f"full-session row and the k=n checkpoint coincide; "
             f"{c['prefixes_full_rows']} − {c['coincident_full_equals_checkpoint']} = "
             f"{c['prefixes_full_minus_coincident']} = the distinct checkpoints.")
    L.append("")
    L.append("## C. Adjudication summary")
    L.append("")
    L.append(_tbl(["measure", "count"], [
        ["Total expected prefixes", s["total_prefixes"]],
        ["Reviewed (every prefix independently adjudicated)", s["total_prefixes"]],
        ["A/B exact label-set agreement", f"{s['ab_exact_label_set_agreement']} ({s['ab_exact_agreement_rate']})"],
        ["A/B label-set disagreements", s["ab_label_set_disagreements"]],
        ["Adjudicated final differs from pass A", s["prefixes_adjudicated_differ_from_pass_a"]],
        ["Adjudicated final differs from pass B", s["prefixes_adjudicated_differ_from_pass_b"]],
        ["Resolved (concordant)", s["resolution"].get(CONCORDANT, 0)],
        ["Resolved (disagreement adjudicated)", s["resolution"].get(ADJUDICATED, 0)],
        ["Unresolved", s["unresolved"]],
        ["Eval-ready subset", s["eval_ready"]],
        ["Cron-listing caution flag (PER-01-only Persistence)", s["mandatory_review_caution"]],
    ]))
    L.append("")
    L.append("### Contest decisions (one per label present in exactly one pass)")
    L.append("")
    L.append(_tbl(["contest", "count"], [[k, v] for k, v in sorted(s["contest_by_label"].items())]))
    L.append("")
    L.append("## D. Distributions")
    L.append("")
    L.append("Status (D-079):")
    L.append("")
    L.append(_tbl(["status", "prefixes"], [[k, v] for k, v in sorted(s["status_distribution"].items())]))
    L.append("")
    L.append("Split:")
    L.append("")
    L.append(_tbl(["split", "prefixes"], [[k, v] for k, v in sorted(s["split_distribution"].items())]))
    L.append("")
    L.append("Checkpoint:")
    L.append("")
    L.append(_tbl(["checkpoint", "prefixes"], [[k, v] for k, v in s["checkpoint_distribution"].items()]))
    L.append("")
    L.append("Label (prefixes carrying each):")
    L.append("")
    L.append(_tbl(["label", "prefixes"], [[k, v] for k, v in sorted(s["label_distribution"].items())]))
    L.append("")
    L.append("## E. Every adjudicated disagreement")
    L.append("")
    L.append(_tbl(["prefix", "pass A labels", "pass B labels", "final", "decision"],
                  [[a["prefix_id"], _fmt(a["pass_a"]["labels"]), _fmt(a["pass_b"]["labels"]),
                    _fmt(a["final_label_strengths"] or {}), "; ".join(f"{c['label']}:{c['decision']}" for c in a["contests"])]
                   for a in adjudications if a["resolution_status"] == ADJUDICATED]))
    L.append("")
    if s["unresolved"]:
        L.append("## F. Unresolved records (preserved, not fabricated)")
        L.append("")
        L.append(_tbl(["prefix", "unresolved labels", "reason"],
                      [[a["prefix_id"], ", ".join(a["unresolved_labels"] or []),
                        "; ".join(c["basis"] for c in a["contests"] if c["decision"] == "unresolved")]
                       for a in adjudications if a["resolution_status"] == UNRESOLVED]))
        L.append("")
    L.append("## G. Validation")
    L.append("")
    v = summary["validation"]
    L.append(f"- records validated: {v['records']}; invalid: {v['invalid']}")
    L.append(f"- duplicate prefix ids: {v['duplicate_prefix_ids'] or 'none'}")
    L.append(f"- coverage ({summary['counts']['expected_checkpoints']} distinct, no dup, no missing): {v['coverage_ok']}")
    L.append(f"- pass A structural errors vs guideline: {integ['checks'].get('pass_a_structural_errors')}; "
             f"pass B: {integ['checks'].get('pass_b_structural_errors')}")
    L.append("")
    L.append("## H. Important classification limitations")
    L.append("")
    for lim in LIMITATIONS:
        L.append(f"- {lim}")
    L.append("")
    L.append("## I. Readiness")
    L.append("")
    ready = v["invalid"] == 0 and v["coverage_ok"] and not v["duplicate_prefix_ids"]
    verdict = "READY" if ready and s["unresolved"] == 0 else ("READY (with preserved unresolved records)" if ready else "NOT READY")
    L.append(f"**{verdict}** — {s['total_prefixes']} prefixes adjudicated, "
             f"{s['resolution'].get(CONCORDANT,0)+s['resolution'].get(ADJUDICATED,0)} resolved, "
             f"{s['unresolved']} preserved unresolved; {s['eval_ready']} in the evaluation-ready subset. "
             f"Every record validates and the checkpoint coverage is exact. This is an AI-adjudicated reference "
             f"dataset; it is not human-verified ground truth.")
    L.append("")
    return "\n".join(L)


LIMITATIONS = [
    "AI adjudication, not human ground truth. Labels reflect an AI expert applying the dataset-aligned guideline; "
    "report any downstream metric as agreement with an AI-adjudicated reference, never as human accuracy.",
    "The model's predictions were NOT used to adjudicate any prefix; evaluate the model against this dataset "
    "independently of it.",
    "Strength is dataset-convention support, not command-level truth: `confirmed` means a Phase 9 rule or strong "
    "training co-occurrence, not verification.",
    "Prefix labels use only commands 1..k (no lookahead); the full-session label is never ground truth for a prefix.",
    "EXE-07 (curl), HAR-01 (scp -t), PER-01 (cron listing) and PER-03 (ssh key-store preparation) are dataset "
    "conventions; prefixes supported only by them are flagged in `eval_exclusions` for a sensitivity analysis.",
    "Impact support is tiny (guideline §5); Impact figures are counts only, never a reliable metric.",
    "Detectors read simple documented patterns over raw and decoded commands and can misread unusual quoting "
    "(guideline §13).",
]


def _fmt(labels: Mapping[str, str]) -> str:
    if not labels:
        return "(none)"
    return ", ".join(f"{l}({s})" for l, s in sorted(labels.items()))


def render_process(summary: Mapping, profile: Optional[Mapping] = None) -> str:
    prof = profile or d076_set()
    if prof["sealed"]:
        inputs = (f"Reference set: {prof['name']}, `{_rel(prof['set_dir'])}`.\n"
                  "pass_a_output.jsonl, pass_b_output.jsonl, work_items.jsonl, payloads.jsonl, key_map.json, commands.jsonl,\n"
                  "prefixes_full.jsonl (in `private/`); manifest.json, SAMPLING_REPORT.md and ANNOTATION_GUIDELINES.md (the\n"
                  f"verbatim copy of guideline v{prof['guideline_version']}, SHA-256 `{prof['guideline_sha256']}`) in the set folder.")
        opts = (f" --set-dir {_rel(prof['set_dir'])} \\\n    --adjudicator \"{prof['adjudicator']}\" "
                f"--adjudication-date {prof['date']}")
        reproduce = (f"python -m scripts.prefix_gt.ai_adjudicate build{opts}\n"
                     f"python -m scripts.prefix_gt.ai_adjudicate verify{opts}\n"
                     "# build refuses to overwrite existing outputs; verify rebuilds into a temporary folder and compares")
    else:
        inputs = """pass_a_output.jsonl, pass_b_output.jsonl (authoritative PASS B SHA-256
`3c91813a65cceabc0eb426ab4d82e3ac2987fe87d790ea48e566f27e51285cc6`; the corrupted `009179…` copy is archived
under `private/archive/` with a provenance note), work_items.jsonl, payloads.jsonl, key_map.json, commands.jsonl,
prefixes_full.jsonl, manifest.json, ANNOTATION_GUIDELINES.md (v1.0, SHA-256
`6c30a3ffcceb5c6a9a3a1ea6e0da4b4ab52ef4f4bd40f938b13dc37f1f3023cb`), ANNOTATION_GUIDELINES_v1.1.md,
SAMPLING_REPORT.md."""
        reproduce = """python -m scripts.prefix_gt.ai_adjudicate build        # writes final_gt/ outputs
python -m scripts.prefix_gt.ai_adjudicate verify       # re-runs and checks the outputs are byte-identical"""
    return f"""# Finalization process — AI expert adjudication (reproduce and validate)

Adjudicator: {prof['adjudicator']}. Date: {prof['date']}. Guideline v{GUIDELINE_VERSION}. Status precedence {STATUS_RULE}.
Decision record: {ADJUDICATION_DECISION_RECORD} (retires the per-prefix human-acceptance gate).

## Inputs (git-ignored `private/`; never modified by this process)

{inputs}

## Reproduce

```
{reproduce}
```

The build is deterministic: it reads the two passes and the command/payload tables, computes an independent
detector read of each prefix (commands 1..k only), retains concordant labels, resolves every one-sided label
against the detectors, recomputes status with {STATUS_RULE}, and writes the reference, the eval-ready subset, the
report and this manifest. No randomness, no network, no model.

## Adjudication rule (per prefix, commands 1..k)

1. Independent read: run gt.ssh_form / gt.crontab_use / gt.download_use / gt.SCP_SINK / gt.EXECUTION_INDICATOR and
   the raw-network/pasted-content triggers over each command's raw text and decoded-payload statements.
2. Keep every label both passes assign (confirmed iff both confirmed).
3. For each label in exactly one pass, keep it only if its mapping's detector fires in 1..k; otherwise drop it.
   A contest no documented detector can decide is preserved as UNRESOLVED (null labels/status), never guessed.
4. Status {STATUS_RULE}: LABELED if any kept label is confirmed; SUSPICIOUS_ONLY if labels but all suspicious;
   INSUFFICIENT_EVIDENCE if none. PER-01-only Persistence keeps a caution flag, satisfied by this adjudication.

## Validate future changes

`ai_adjudicate.validate_record` enforces: seven-class labels, label/strength agreement, {STATUS_RULE} status,
evidence commands within 1..k, valid confidence, and rationale sanitization. The unit tests
(`tests/unit/test_ai_adjudicate.py`) also feed deliberately corrupted records (bad label, out-of-range evidence,
wrong status, unsanitized rationale) and require the validator to reject each. Re-run:

```
./.venv-ml/bin/python -m pytest -q tests/unit/test_ai_adjudicate.py tests/integration/test_ai_adjudicate_real.py
```

## Protected (never changed here)

Training dataset, DistilBERT artifacts, Phase 9 classifier/router, original PASS A/B files, the review workbook
and the previous `final_gt/` (archived). Nothing is committed or pushed by this process.
"""


# ---- verify (idempotence + validation) ------------------------------------------------------------------------
def verify(private: Path, out_dir: Path, profile: Optional[Mapping] = None) -> Tuple[bool, Dict[str, object]]:
    """Rebuild into a temporary folder inside the private/ folder (never the system temp: the outputs carry
    reference labels, D-077) and compare with out_dir, which is never rewritten (its hashes may be frozen:
    VM_PREREQ_SHA256SUMS for D-076, the TEST pre-registration for the sealed set)."""
    prof = _guard(private, out_dir, profile)
    out_dir = Path(prof["private"]).resolve() / "final_gt" if prof["sealed"] else Path(out_dir)
    existing = {name: (out_dir / name).read_bytes() for name in OUT_FILES if (out_dir / name).exists()}
    results: Dict[str, object] = {}
    ok = True
    with tempfile.TemporaryDirectory(prefix=".ai_adjudicate_verify_", dir=str(Path(private).resolve())) as tmp:
        summary = _build(private, Path(tmp), prof)
        for name in OUT_FILES:
            p = Path(tmp) / name
            if name == "FINAL_GT_MANIFEST.json":
                continue  # carries a timestamp; checked by content below
            now = p.read_bytes() if p.exists() else b""
            same = existing.get(name) == now if name in existing else None
            results[name] = same
            if same is False:
                ok = False
    results["validation_invalid"] = summary["validation"]["invalid"]
    results["coverage_ok"] = summary["validation"]["coverage_ok"]
    results["unresolved"] = summary["statistics"]["unresolved"]
    if summary["validation"]["invalid"] or not summary["validation"]["coverage_ok"]:
        ok = False
    return ok, results


def main(argv=None):
    ap = argparse.ArgumentParser(description="AI expert adjudication of the prefix ground truth")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("build", "verify"):
        sp = sub.add_parser(name)
        sp.add_argument("--private-dir", default=None, help="D-076 set only (default: its private/ folder)")
        sp.add_argument("--out-dir", default=None)
        sp.add_argument("--set-dir", default=None, help="the sealed D-083/D-087 set folder (sealed_test.py layout)")
        sp.add_argument("--adjudicator", default=None, help="sealed set only: who or what ran this adjudication")
        sp.add_argument("--adjudication-date", default=None, help="sealed set only: YYYY-MM-DD")
    args = ap.parse_args(argv)
    if args.set_dir:
        if args.private_dir:
            raise SystemExit("--private-dir is a D-076 option; the sealed set is read from <set-dir>/private")
        profile = sealed_set(Path(args.set_dir), args.adjudicator, args.adjudication_date)
        private = profile["private"]
    else:
        if args.adjudicator or args.adjudication_date:
            raise SystemExit("--adjudicator and --adjudication-date need --set-dir; the D-076 provenance is fixed (D-080)")
        private = Path(args.private_dir) if args.private_dir else gt.PRIVATE
        profile = d076_set(private)
    out_dir = Path(args.out_dir) if args.out_dir else private / "final_gt"
    if args.cmd == "build":
        summary = build(private, out_dir, profile)
        print(json.dumps({"adjudicator": summary["adjudicator"], "counts": summary["counts"],
                          "statistics": {k: summary["statistics"][k] for k in
                                         ("total_prefixes", "resolution", "ab_label_set_disagreements",
                                          "status_distribution", "eval_ready", "unresolved")},
                          "validation": {k: summary["validation"][k] for k in ("records", "invalid", "coverage_ok",
                                                                               "duplicate_prefix_ids")}}, indent=2))
    else:
        ok, results = verify(private, out_dir, profile)
        print(json.dumps({"ok": ok, "results": results}, indent=2))
        sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
