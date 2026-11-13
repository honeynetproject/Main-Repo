"""Sealed TEST prefix ground-truth sample (D-083 as amended by D-087; tooling of D-086 part 3).

  PY=./.venv-ml/bin/python
  $PY scripts/prefix_gt/sealed_test.py prepare    # draw the sample: sessions, prefixes, blinded work items (no annotation)
  $PY scripts/prefix_gt/sealed_test.py validate   # re-derive and check every preparation output (exit 1 on any failure)

  $PY scripts/prefix_gt/sealed_test.py authorize --decision D-0xx --authorized-by "..." --date YYYY-MM-DD
                                                  # record the owner's annotation authorization (standard library only)

All take --out-dir DIR (default data/annotations/phase10_prefix_ground_truth_sealed_test). The approved D-076
pipeline (cli.py) is unchanged; this module reuses its library (gt.py) and helpers.

Authorization transition (D-083: annotation needs the owner's separate explicit instruction). manifest.json is the
immutable preparation record and always says annotation_authorized = False: it describes the sample as drawn, not the
current state. Authorization is two things together: the code gate (SEALED_ANNOTATION_AUTHORIZED = True, set by the
owner's instruction recorded in docs/DECISIONS.md) and a one-time committed record, ANNOTATION_AUTHORIZATION.json,
written by `authorize`. The record binds the authorization to this exact sample: the manifest's SHA-256, every
preparation file's SHA-256 (re-verified against the manifest when written), guideline v1.1, the DECISIONS entry and
git HEAD. `authorize` refuses unless the gate is open, the sample is untouched and committed, private/ holds only the
preparation files and the DECISIONS entry exists; it never replaces an existing record. With a valid record,
`validate` also accepts the two pass outputs and final_gt/ (adjudicator outputs only, and only next to both passes);
without one, anything beyond the preparation files is a sealing failure. ai_adjudicate refuses the sealed set unless
the record is valid.

The sample (D-083, D-087): TEST partition of the notebook split only, seed 20261113, 100 sessions, the D-076
eligibility rules and campaign cap 2, quotas scaled from 60 to 100 sessions, opaque keys S001... Excluded: the 60
D-076 TEST sessions and every session whose full training text equals that of any D-076 session (validation or
TEST). Annotators read guideline v1.1, copied in as ANNOTATION_GUIDELINES.md.

Sealing: this module never reads reference labels, model code or model outputs. Annotation is NOT authorized by
D-086: SEALED_ANNOTATION_AUTHORIZED stays False until the owner's separate explicit instruction (D-083), and the only
model run ever allowed on this set is `python -m scripts.phase10.gt_model_eval test-run` (D-085).

Committed: sessions.csv, prefixes.csv, supplementary_sessions.csv, SAMPLING_REPORT.md, ANNOTATION_GUIDELINES.md,
manifest.json. Raw commands, decoded payloads, work items and the key map live in <out>/private/ (git-ignored, D-077).
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from scripts.prefix_gt import cli, gt  # noqa: E402

DEFAULT_OUT = ROOT / "data/annotations/phase10_prefix_ground_truth_sealed_test"
D076_SESSIONS = gt.OUT / "sessions.csv"
GUIDELINE_SOURCE = gt.OUT / "ANNOTATION_GUIDELINES_v1.1.md"
GUIDELINE_VERSION = "1.1"
GUIDELINE_SHA256 = "7172f3f3d5fbf11380e3972edb4c82d83fdda936a6e355b80611136aa941b673"
SEALED = {
    "decisions": ["D-083", "D-087"],
    "split": "test",
    "seed": 20261113,
    "per_split": 100,
    "key_prefix": "S",
    "max_commands": gt.SAMPLING["max_commands"],
    "campaign_cap": gt.SAMPLING["campaign_cap"],
    "quotas": {"impact": "all eligible", "other": 13, "harmless_only": 10, "harmless_with_attack": 10,
               "min_short_1_4": 13, "min_long_26_200": 13, "min_unseen_campaign": 17},
    "exclusions": list(gt.SAMPLING["exclusions"]) + [
        "the 60 D-076 TEST sessions (data/annotations/phase10_prefix_ground_truth/sessions.csv)",
        "any session whose full training text equals that of any D-076 session (validation or TEST)"],
}
# Separate from D-086: annotation passes on this set need the owner's explicit instruction (D-083). Opened by D-093
# (project owner, chat, 2026-11-14); effective only together with the committed ANNOTATION_AUTHORIZATION.json (D-091).
SEALED_ANNOTATION_AUTHORIZED = True
COMMITTED = ["sessions.csv", "prefixes.csv", "supplementary_sessions.csv", "SAMPLING_REPORT.md", gt.GUIDELINE_FILE]
PRIVATE_FILES = list(cli.PRIVATE_FILES)
AUTHORIZATION_FILE = "ANNOTATION_AUTHORIZATION.json"            # committed, written once by `authorize`
AUTHORIZATION_SCHEMA = "sealed-annotation-authorization/1.0"
AUTHORIZATION_SCOPE = ("two independent blinded AI annotation passes under guideline v1.1 and AI expert adjudication "
                       "(scripts/prefix_gt/ai_adjudicate.py) of this prepared sample only; not a model run, not the "
                       "TEST evaluation")
DECISIONS_FILE = ROOT / "docs/DECISIONS.md"
# what prepare records in manifest.json, once; never compared with the current code gate
PREPARATION_FLAGS = {"annotation_authorized": False, "annotation_passes_started": False, "model_predictions_used": False}


def _decision_listed(decision_id: str) -> bool:
    try:
        text = Path(DECISIONS_FILE).read_text(encoding="utf-8")
    except OSError:
        return False
    return re.search(rf"^\| {re.escape(decision_id)}\b", text, re.M) is not None


def preparation_problems(out: Path) -> list:
    """The prepared sample is exactly what manifest.json recorded: every committed and private preparation file
    matches its manifest hash, the manifest is a D-083/D-087 preparation and still carries the preparation flags.
    Standard library only (no dataset)."""
    out = Path(out)
    try:
        m = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ["manifest.json missing or unreadable"]
    probs = []
    if m.get("decisions") != SEALED["decisions"]:
        probs.append("manifest is not a D-083/D-087 preparation")
    if any(m.get(k) is not v for k, v in PREPARATION_FLAGS.items()):
        probs.append("manifest preparation flags changed")
    for key, base, names in (("committed_files_sha256", out, COMMITTED), ("private_files_sha256", out / "private", PRIVATE_FILES)):
        recorded = m.get(key) or {}
        if set(recorded) != set(names):
            probs.append(f"manifest {key} does not list exactly the preparation files")
        for f in names:
            p = base / f
            if not p.is_file() or gt.sha256_file(p) != recorded.get(f):
                probs.append(f"{p.relative_to(out)} differs from its manifest hash")
    guide = out / gt.GUIDELINE_FILE
    if not guide.is_file() or gt.sha256_file(guide) != GUIDELINE_SHA256:
        probs.append("ANNOTATION_GUIDELINES.md is not guideline v1.1")
    return probs


def authorization_problems(out: Path) -> list:
    """Why the committed authorization record does not (or no longer) authorize annotation of this exact sample.
    Empty list = valid. Standard library only."""
    out = Path(out)
    path = out / AUTHORIZATION_FILE
    if path.is_symlink() or not path.is_file():
        return [f"no authorization record ({AUTHORIZATION_FILE})"]
    try:
        rec = json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        return ["the authorization record is not valid JSON"]
    if not isinstance(rec, dict):
        return ["the authorization record is not a JSON object"]
    probs = []
    if rec.get("schema") != AUTHORIZATION_SCHEMA or rec.get("decisions") != SEALED["decisions"] \
            or rec.get("scope") != AUTHORIZATION_SCOPE:
        probs.append("the authorization record has the wrong schema, decisions or scope")
    did = rec.get("decision_id")
    if not (isinstance(did, str) and re.fullmatch(r"D-\d{3}", did)):
        probs.append("the authorization record names no decision (D-0xx)")
    elif not _decision_listed(did):
        probs.append(f"{did} is not in docs/DECISIONS.md")
    if not (isinstance(rec.get("authorized_by"), str) and rec["authorized_by"].strip()):
        probs.append("the authorization record names no approver")
    try:
        datetime.strptime(str(rec.get("date")), "%Y-%m-%d")
    except ValueError:
        probs.append("the authorization record has no valid date")
    man = out / "manifest.json"
    if not man.is_file() or rec.get("manifest_sha256") != gt.sha256_file(man):
        probs.append("the authorization was granted for a different manifest.json")
    else:
        m = json.loads(man.read_text(encoding="utf-8"))
        if rec.get("committed_files_sha256") != m.get("committed_files_sha256") \
                or rec.get("private_files_sha256") != m.get("private_files_sha256"):
            probs.append("the authorization record's file hashes differ from the manifest")
    if rec.get("guideline_sha256") != GUIDELINE_SHA256:
        probs.append("the authorization record does not pin guideline v1.1")
    return probs + preparation_problems(out)


def _git(*args) -> "subprocess.CompletedProcess":
    import subprocess
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, timeout=30)


def _committed_and_clean(paths) -> list:
    probs = []
    for p in paths:
        try:
            rel = str(Path(p).resolve().relative_to(ROOT))
        except ValueError:
            probs.append(f"{p} is outside the repository")
            continue
        if _git("ls-files", "--error-unmatch", rel).returncode != 0:
            probs.append(f"{rel} is not committed")
        elif _git("status", "--porcelain", "--", rel).stdout.strip():
            probs.append(f"{rel} differs from its committed version")
    return probs


def authorize(out: Path, decision_id: str, authorized_by: str, date: str, git_check: bool = True) -> dict:
    """Write the one-time authorization record. Refuses unless the code gate is open, the decision is recorded,
    the prepared sample is untouched (and, with git_check, committed and clean) and private/ holds only the
    preparation files. Never replaces an existing record."""
    out = Path(out)
    if SEALED_ANNOTATION_AUTHORIZED is not True:
        raise SystemExit("the code gate is closed: set sealed_test.SEALED_ANNOTATION_AUTHORIZED = True by the owner's "
                         "recorded instruction (docs/DECISIONS.md) before authorizing")
    path = out / AUTHORIZATION_FILE
    if path.exists() or path.is_symlink():
        raise SystemExit(f"{path} exists: the authorization record is written once and never replaced")
    probs = preparation_problems(out)
    priv = out / "private"
    extra = sorted(p.name for p in priv.iterdir() if p.name not in PRIVATE_FILES) if priv.is_dir() else ["private/"]
    if extra:
        probs.append(f"private/ holds more than the preparation files: {extra[:10]}")
    if not (isinstance(decision_id, str) and re.fullmatch(r"D-\d{3}", decision_id)):
        probs.append("--decision must be a decision ID such as D-091")
    elif not _decision_listed(decision_id):
        probs.append(f"{decision_id} is not in docs/DECISIONS.md: record the owner's instruction first")
    if not (isinstance(authorized_by, str) and authorized_by.strip()):
        probs.append("--authorized-by is required")
    try:
        datetime.strptime(str(date), "%Y-%m-%d")
    except ValueError:
        probs.append("--date must be YYYY-MM-DD")
    head = None
    if git_check:
        probs += _committed_and_clean([out / f for f in COMMITTED + ["manifest.json"]])
        head = _git("rev-parse", "HEAD").stdout.strip() or None
    if probs:
        raise SystemExit(f"refusing to authorize: {probs}")
    m = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    rec = {"schema": AUTHORIZATION_SCHEMA, "decisions": SEALED["decisions"], "decision_id": decision_id,
           "authorization_record": f"docs/DECISIONS.md {decision_id}", "authorized_by": authorized_by.strip(),
           "date": date, "scope": AUTHORIZATION_SCOPE, "manifest_sha256": gt.sha256_file(out / "manifest.json"),
           "committed_files_sha256": m["committed_files_sha256"], "private_files_sha256": m["private_files_sha256"],
           "guideline_sha256": GUIDELINE_SHA256, "git_head_at_authorization": head,
           "created_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
    path.write_text(json.dumps(rec, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    left = authorization_problems(out)
    if left:                                    # cannot happen unless something changed during the write
        raise SystemExit(f"authorization record written but does not verify: {left}")
    return rec


def _sid_key(sid: str):
    return (0, int(sid), "") if sid.isdigit() else (1, 0, sid)


def load_context() -> dict:
    """Everything prepare/validate read from the dataset and the D-076 set (injectable for tests)."""
    ds = gt.load_dataset()
    split = gt.reconstruct_split(len(ds["raw"]))
    return {"ds": ds, "split": split, "saved_labels_match": cli.saved_labels_match(ds, split),
            "d076": gt.read_csv(D076_SESSIONS), "d076_sha256": gt.sha256_file(D076_SESSIONS),
            "dataset_sha256": cli.ds_hashes(), "git_check": True}


def full_text(ds, row: int) -> str:
    return gt.build_full_session(gt.split_commands(ds["raw"][row]))


def draw(ctx: dict) -> dict:
    """Deterministic D-083/D-087 selection from the TEST partition. Returns row -> selection reasons plus context."""
    ds, split = ctx["ds"], ctx["split"]
    if not all(ctx["saved_labels_match"].values()):
        raise SystemExit(f"split does not match the saved label files: {ctx['saved_labels_match']}")
    row_of = {s: i for i, s in enumerate(ds["session_id"])}
    test_rows = [int(r) for r in split["test"]]
    test_set = set(test_rows)
    d076_test = {row_of[s["session_id"]] for s in ctx["d076"] if s["split"] == "test"}
    if not d076_test <= test_set:
        raise SystemExit("a D-076 TEST session is not in the TEST partition")
    d076_texts = {full_text(ds, row_of[s["session_id"]]) for s in ctx["d076"]}
    pool = [r for r in test_rows if r not in d076_test]
    train_camps = {gt.campaign_key(gt.split_commands(ds["raw"][r])) for r in split["train"]}
    chosen = gt.select_sessions(ds, pool, train_camps, SEALED["seed"], SEALED["per_split"], set(d076_texts),
                                quotas=SEALED["quotas"])
    return {"chosen": chosen, "train_camps": train_camps, "d076_test_rows": d076_test, "d076_texts": d076_texts,
            "pool": pool, "test_rows": test_rows}


def supplementary_list(ds, split, primary_ids) -> list:
    return [s for s in gt.supplementary_records(ds, split, primary_ids) if s["split"] == "test"]


def sample_summary(ds, sessions, prefixes, work, supplementary, d) -> dict:
    """Counts only (committed): what was requested, what the pool offered, what was selected."""
    pool_ok = [r for r in d["pool"] if gt.eligible(ds, r)[0] and full_text(ds, r) not in d["d076_texts"]]
    camp = lambda r: gt.campaign_key(gt.split_commands(ds["raw"][r]))
    labs = lambda r: set(ds["labels"][r])
    n_cmd = lambda r: len(gt.counted_positions(gt.split_commands(ds["raw"][r])))
    sel_labels = [set(s["original_session_labels"].split("|")) for s in sessions]
    strata = {
        "Impact": (sum("Impact" in labs(r) for r in pool_ok), sum("Impact" in l for l in sel_labels)),
        "Other": (sum("Other" in labs(r) for r in pool_ok), sum("Other" in l for l in sel_labels)),
        "Harmless only": (sum(labs(r) == {"Harmless"} for r in pool_ok), sum(l == {"Harmless"} for l in sel_labels)),
        "Harmless with an attack label": (sum("Harmless" in labs(r) and len(labs(r)) > 1 for r in pool_ok),
                                          sum("Harmless" in l and len(l) > 1 for l in sel_labels)),
        "short (1-4 commands)": (sum(n_cmd(r) <= 4 for r in pool_ok), sum(int(s["n_commands"]) <= 4 for s in sessions)),
        "long (26-200 commands)": (sum(n_cmd(r) >= 26 for r in pool_ok), sum(int(s["n_commands"]) >= 26 for s in sessions)),
        "unseen campaign": (sum(camp(r) not in d["train_camps"] for r in pool_ok),
                            sum(str(s["campaign_seen_in_train"]) == "False" for s in sessions)),
    }
    return {"test_partition_sessions": len(d["test_rows"]),
            "d076_test_sessions_excluded": len(d["d076_test_rows"]),
            "d076_full_texts_excluded": len(d["d076_texts"]),
            "pool_after_exclusions": len(d["pool"]),
            "pool_eligible_with_new_text": len(pool_ok),
            "pool_excluded_by_eligibility": dict(Counter(gt.eligible(ds, r)[1] for r in d["pool"] if not gt.eligible(ds, r)[0])),
            "pool_campaigns": len({camp(r) for r in pool_ok}),
            "sessions": len(sessions), "prefix_records": len(prefixes),
            "distinct_judgements": cli.distinct_judgements(prefixes)["test"], "work_items": len(work),
            "selection_reason": dict(Counter(s["selection_reason"] for s in sessions)),
            "length_bucket": dict(Counter(s["length_bucket"] for s in sessions)),
            "campaigns": len({s["campaign_key"] for s in sessions}),
            "session_label_counts": dict(Counter(l for ls in sel_labels for l in ls)),
            "strata_available_vs_selected": {k: {"available": a, "selected": b} for k, (a, b) in strata.items()},
            "supplementary_sessions": [s["session_id"] for s in supplementary]}


def render_report(summary: dict) -> str:
    q = SEALED["quotas"]
    want = {"Impact": q["impact"], "Other": q["other"], "Harmless only": q["harmless_only"],
            "Harmless with an attack label": q["harmless_with_attack"], "short (1-4 commands)": f">= {q['min_short_1_4']}",
            "long (26-200 commands)": f">= {q['min_long_26_200']}", "unseen campaign": f">= {q['min_unseen_campaign']}"}
    L = ["# Sealed TEST prefix sample — sampling report (D-083, D-087)", "",
         "Prepared, NOT annotated. Annotation needs the owner's separate explicit instruction (D-083). The only model run "
         "ever allowed on this set is the pre-registered one-shot `gt_model_eval test-run` (D-085).", "",
         "## Parameters", "",
         f"- TEST partition of the notebook split ({summary['test_partition_sessions']} sessions); seed {SEALED['seed']}; "
         f"{SEALED['per_split']} sessions; campaign cap {SEALED['campaign_cap']}; opaque annotation keys with the prefix "
         f"'{SEALED['key_prefix']}'.",
         f"- Excluded: the {summary['d076_test_sessions_excluded']} D-076 TEST sessions and any session whose full training text "
         f"equals that of one of the {summary['d076_full_texts_excluded']} D-076 sessions; D-076 eligibility rules "
         f"(ambiguous command boundaries, more than {SEALED['max_commands']} commands, empty text).",
         f"- Pool after exclusions: {summary['pool_after_exclusions']} sessions, {summary['pool_eligible_with_new_text']} eligible "
         f"with a new full text, {summary['pool_campaigns']} campaigns. Ineligible: "
         + (", ".join(f"{k} {v}" for k, v in sorted(summary["pool_excluded_by_eligibility"].items())) or "none") + ".",
         "- Annotators read guideline v1.1 (`ANNOTATION_GUIDELINES.md`, SHA-256 " f"`{GUIDELINE_SHA256}`).", "",
         "## Strata: quota, available, selected", "",
         "| stratum | quota (D-087) | available in pool | selected |", "|---|---|---:|---:|"]
    for k, v in summary["strata_available_vs_selected"].items():
        L.append(f"| {k} | {want[k]} | {v['available']} | {v['selected']} |")
    L += ["", "## Sample", "",
          f"- {summary['sessions']} sessions, {summary['prefix_records']} prefix records ({summary['distinct_judgements']} distinct "
          f"judgements), {summary['work_items']} work items, {summary['campaigns']} campaigns.",
          "- First selection reason: " + ", ".join(f"{k} {v}" for k, v in sorted(summary["selection_reason"].items())) + ".",
          "- Length buckets: " + ", ".join(f"{k} {v}" for k, v in sorted(summary["length_bucket"].items())) + ".",
          "- Original full-session dataset labels (session counts; never prefix ground truth): "
          + ", ".join(f"{k} {v}" for k, v in sorted(summary["session_label_counts"].items())) + ".",
          f"- Supplementary (Impact sessions with ambiguous boundaries; no work item, never in metrics): "
          f"{len(summary['supplementary_sessions'])}.", "",
          "## Limitations", "",
          "- Impact: the whole TEST partition holds very few eligible Impact sessions; counts only.",
          "- Other and Harmless supports are small; their figures will be indicative only.",
          "- Strata are filled in the D-076 order; a stratum can stay below quota when the pool is exhausted or the campaign "
          "cap binds (see the table).", ""]
    return "\n".join(L)


def write_manifest(out: Path, ctx: dict, summary: dict) -> None:
    priv = out / "private"
    m = {"generated_utc": datetime.now(timezone.utc).isoformat(), "generator": "scripts/prefix_gt/sealed_test.py prepare",
         "decisions": SEALED["decisions"], "dataset_sha256": ctx["dataset_sha256"],
         "split": json.loads(gt.PHASE10_CONFIG.read_text())["split"], "split_matches_saved_labels": ctx["saved_labels_match"],
         "sampling": SEALED, "checkpoints": list(gt.CHECKPOINTS), "labels": list(gt.LABELS),
         "d076_sessions_sha256": ctx["d076_sha256"],
         "guideline": {"version": GUIDELINE_VERSION, "sha256": gt.sha256_file(out / gt.GUIDELINE_FILE),
                       "source": "guideline v1.1 of the D-076 annotation folder, copied verbatim"},
         "committed_files_sha256": {f: gt.sha256_file(out / f) for f in COMMITTED},
         "private_files_sha256": {f: gt.sha256_file(priv / f) for f in PRIVATE_FILES},
         "stage": "prepared - NOT annotated; annotation not authorized (D-083 needs a separate owner instruction)",
         "annotation_authorized": SEALED_ANNOTATION_AUTHORIZED, "annotation_passes_started": False,
         "model_predictions_used": False,
         "sealing": "no reference labels exist yet; the only model run ever allowed on this set is the pre-registered "
                    "gt_model_eval test-run (D-085)",
         "summary": summary}
    (out / "manifest.json").write_text(json.dumps(m, indent=1, sort_keys=True) + "\n", encoding="utf-8")


def prepare(out: Path, ctx: dict) -> dict:
    out = Path(out)
    priv = out / "private"
    if SEALED_ANNOTATION_AUTHORIZED:
        raise SystemExit("prepare runs only before annotation is authorized (the preparation record must precede it)")
    if (priv / "work_items.jsonl").exists() or (out / "sessions.csv").exists():
        raise SystemExit(f"{out} already holds a prepared sample; remove it deliberately before re-drawing")
    d = draw(ctx)
    ds, split, chosen = ctx["ds"], ctx["split"], d["chosen"]
    keys = gt.assign_keys(list(chosen), SEALED["seed"], prefix=SEALED["key_prefix"])
    table = gt.PayloadTable()
    sessions, prefixes, commands, work, full_prefixes, key_map = [], [], [], [], [], {}
    for r in sorted(chosen, key=lambda x: keys[x]):          # key order => deterministic payload/blob ids
        reasons = chosen[r]
        rec = gt.build_session_records(ds, r)
        sid = ds["session_id"][r]
        sessions.append({"session_id": sid, "split": "test", "n_commands": rec["n_commands"],
                         "length_bucket": gt.length_bucket(rec["n_commands"]), "campaign_key": rec["campaign_key"],
                         "campaign_seen_in_train": rec["campaign_key"] in d["train_camps"], "selection_reason": reasons[0],
                         "other_reasons": "|".join(reasons[1:]), "original_session_labels": "|".join(ds["labels"][r])})
        for p in rec["prefixes"]:
            prefixes.append({"session_id": sid, "split": "test", **{k: p.get(k) for k in cli.PREFIX_COLUMNS if k in p}})
            full_prefixes.append({"session_id": sid, "split": "test", "item_key": keys[r], **p})
        commands.append({"session_id": sid, "row": r, "split": "test", "item_key": keys[r], "commands": rec["commands"]})
        work.append(gt.work_item(keys[r], rec, table))
        key_map[keys[r]] = {"session_id": sid, "row": r, "split": "test"}
    sessions.sort(key=lambda s: _sid_key(s["session_id"]))
    prefixes.sort(key=lambda p: _sid_key(p["session_id"]))
    work.sort(key=lambda w: w["item_key"])
    priv.mkdir(parents=True, exist_ok=True)
    gt.write_jsonl(priv / "payloads.jsonl", table.annotator_rows())
    gt.write_jsonl(priv / "blobs_full.jsonl", table.private_rows())
    gt.write_jsonl(priv / "commands.jsonl", commands)
    gt.write_jsonl(priv / "work_items.jsonl", work)
    gt.write_jsonl(priv / "prefixes_full.jsonl", full_prefixes)
    (priv / "key_map.json").write_text(json.dumps(key_map, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    gt.write_csv(out / "sessions.csv", sessions, cli.SESSION_COLUMNS)
    gt.write_csv(out / "prefixes.csv", prefixes, cli.PREFIX_COLUMNS)
    supplementary = supplementary_list(ds, split, {s["session_id"] for s in sessions})
    gt.write_csv(out / "supplementary_sessions.csv", supplementary, cli.SUPPLEMENTARY_COLUMNS)
    shutil.copyfile(GUIDELINE_SOURCE, out / gt.GUIDELINE_FILE)
    summary = sample_summary(ds, sessions, prefixes, work, supplementary, d)
    (out / "SAMPLING_REPORT.md").write_text(render_report(summary), encoding="utf-8")
    write_manifest(out, ctx, summary)
    return summary


def validate(out: Path, ctx: dict) -> dict:
    """Re-derive the sample from the dataset and check every preparation output. Returns checks/problems/counts."""
    out = Path(out)
    priv = out / "private"
    ds, split = ctx["ds"], ctx["split"]
    problems = defaultdict(list)
    row_of = {s: i for i, s in enumerate(ds["session_id"])}
    test_set = {int(r) for r in split["test"]}
    if not all(ctx["saved_labels_match"].values()):
        problems["split"].append(f"split does not match the saved label files: {ctx['saved_labels_match']}")
    sessions = gt.read_csv(out / "sessions.csv")
    prefixes = gt.read_csv(out / "prefixes.csv")
    work = {w["item_key"]: w for w in gt.read_jsonl(priv / "work_items.jsonl")}
    key_map = json.loads((priv / "key_map.json").read_text())
    full = gt.read_jsonl(priv / "prefixes_full.jsonl")
    m = json.loads((out / "manifest.json").read_text())
    # --- the sample is exactly the deterministic re-draw, and obeys every D-083/D-087 rule ---
    d = draw(ctx)
    want = sorted((ds["session_id"][r], reasons[0]) for r, reasons in d["chosen"].items())
    got = sorted((s["session_id"], s["selection_reason"]) for s in sessions)
    if want != got:
        problems["sample"].append("sessions.csv differs from the deterministic re-draw (seed, quotas or exclusions changed?)")
    sids = [s["session_id"] for s in sessions]
    if len(sids) != len(set(sids)):
        problems["sample"].append("duplicate session ids")
    if len(sessions) != SEALED["per_split"]:
        problems["sample"].append(f"{len(sessions)} sessions, expected {SEALED['per_split']}")
    if any(s["split"] != "test" for s in sessions):
        problems["sample"].append("a session is not labelled as TEST")
    camp = Counter(s["campaign_key"] for s in sessions)
    if camp and max(camp.values()) > SEALED["campaign_cap"]:
        problems["sample"].append("campaign cap exceeded")
    texts = set()
    for s in sessions:
        r = row_of.get(s["session_id"])
        if r is None:
            problems["sample"].append(f"{s['session_id']} not in dataset")
            continue
        if r not in test_set:
            problems["sample"].append(f"{s['session_id']} is not in the TEST partition")
        if r in d["d076_test_rows"]:
            problems["sample"].append(f"{s['session_id']} is a D-076 TEST session")
        if not gt.eligible(ds, r)[0]:
            problems["sample"].append(f"{s['session_id']} is not eligible ({gt.eligible(ds, r)[1]})")
        if "|".join(ds["labels"][r]) != s["original_session_labels"]:
            problems["sample"].append(f"{s['session_id']} original labels differ from the dataset")
        t = full_text(ds, r)
        if t in d["d076_texts"]:
            problems["sample"].append(f"{s['session_id']} has the full text of a D-076 session")
        if t in texts:
            problems["sample"].append(f"{s['session_id']} duplicate full text")
        texts.add(t)
    # --- supplementary list ---
    sup = gt.read_csv(out / "supplementary_sessions.csv")
    if [s["session_id"] for s in sup] != [s["session_id"] for s in supplementary_list(ds, split, sids)]:
        problems["supplementary"].append("supplementary list differs from the recomputed rule")
    mapped = {v["session_id"] for v in key_map.values()}
    for s in sup:
        if s["session_id"] in set(sids) or s["session_id"] in mapped:
            problems["supplementary"].append(f"{s['session_id']} leaked into the sample or the work items")
    # --- prefixes recomputed from the dataset ---
    by_sid = defaultdict(list)
    for p in full:
        by_sid[p["session_id"]].append(p)
    for sid, ps in by_sid.items():
        cmds = gt.split_commands(ds["raw"][row_of[sid]])
        n = len(gt.counted_positions(cmds))
        prev = ""
        for p in sorted(ps, key=lambda x: x["k"] if x["prefix_length"] != "full" else 10 ** 9):
            seg = cmds if p["prefix_length"] == "full" else gt.prefix_segments(cmds, p["k"])
            if seg is None or p["k"] > n:
                problems["prefixes"].append(f"{sid}: prefix {p['prefix_length']} not supported by n={n}")
                continue
            t = gt.build_full_session(seg)
            if t != p["cumulative_command_text"] or gt.fingerprint(t) != p["text_fingerprint"]:
                problems["prefixes"].append(f"{sid}: prefix {p['prefix_length']} text differs from the dataset")
            if not t.startswith(prev):
                problems["prefixes"].append(f"{sid}: prefix {p['prefix_length']} does not extend the previous prefix")
            prev = t
        if {p["prefix_length"] for p in ps} != {str(k) for k in gt.CHECKPOINTS if k <= n} | {"full"}:
            problems["prefixes"].append(f"{sid}: checkpoint set wrong for n={n}")
    if set(by_sid) != set(sids) or len(prefixes) != len(full):
        problems["prefixes"].append("prefix records and the sample (or the committed index) differ")
    # --- work items: blinded, complete, faithful ---
    if set(work) != set(key_map) or any(not k.startswith(SEALED["key_prefix"]) for k in key_map):
        problems["work_items"].append(f"work items and key map differ, or keys do not start with {SEALED['key_prefix']}")
    if any(v["split"] != "test" for v in key_map.values()) or {v["session_id"] for v in key_map.values()} != set(sids):
        problems["work_items"].append("key map does not cover exactly the TEST sample")
    blob_text = {b["id"]: b["text"] for b in gt.read_jsonl(priv / "blobs_full.jsonl")}
    payload_text = {p["id"]: p["text"] for p in gt.read_jsonl(priv / "payloads.jsonl") if p["kind"] == "decoded_payload"}
    for key, w in work.items():
        if set(w) != gt.WORK_ITEM_KEYS or any(not set(c) <= gt.WORK_COMMAND_KEYS for c in w["commands"]):
            problems["work_items"].append(f"{key}: unexpected fields")
        cmds = [c for c in gt.split_commands(ds["raw"][key_map[key]["row"]]) if c.strip()]
        shown = [gt.expand_display(c["raw"], blob_text) for c in w["commands"]]
        if shown != cmds or [c["i"] for c in w["commands"]] != list(range(1, len(cmds) + 1)):
            problems["work_items"].append(f"{key}: commands differ from the dataset or are out of order")
        if sorted({p["k"] for p in full if p["item_key"] == key}) != w["checkpoints"]:
            problems["work_items"].append(f"{key}: checkpoints differ from the prefix records")
        for c, orig in zip(w["commands"], cmds):
            got_d = payload_text.get(c.get("decoded_payload")) if c.get("decoded_payload") else None
            if gt.decoded_view(orig) != got_d:
                problems["work_items"].append(f"{key}: decoded payload for command {c['i']} differs from the training decode")
        blob = json.dumps(w)
        if any(f'"{lab}"' in blob for lab in gt.LABELS):
            problems["work_items"].append(f"{key}: a label name appears as a JSON string")
        for forbidden in ("session_id", "row", "split", "labels", "scores", "predicted", "rule"):
            if f'"{forbidden}"' in blob:
                problems["work_items"].append(f"{key}: forbidden field {forbidden!r}")
    # --- guideline v1.1 ---
    if gt.sha256_file(out / gt.GUIDELINE_FILE) != GUIDELINE_SHA256:
        problems["guideline"].append("ANNOTATION_GUIDELINES.md is not guideline v1.1")
    if m["guideline"]["sha256"] != GUIDELINE_SHA256 or m["guideline"]["version"] != GUIDELINE_VERSION:
        problems["guideline"].append("manifest guideline differs from v1.1")
    # --- committed files: no raw command or payload text, no opaque keys ---
    raw_cmds = [c for s in sessions if s["session_id"] in row_of
                for c in gt.split_commands(ds["raw"][row_of[s["session_id"]]]) if c.strip()] + list(payload_text.values())
    for f in COMMITTED + ["manifest.json"]:
        txt = (out / f).read_text(encoding="utf-8")
        pr = gt.sanitization_problems(txt, () if f == gt.GUIDELINE_FILE else raw_cmds)
        if pr:
            problems["committed_text"].append(f"{f}: {pr}")
        if any(k in txt for k in key_map):
            problems["committed_text"].append(f"{f}: contains opaque annotation keys")
    # --- authorization state (D-083). manifest.json is the immutable preparation record; authorization is the code
    # gate plus the committed record bound to that manifest. Either one alone is an inconsistent state. ---
    from scripts.prefix_gt import ai_adjudicate as AJ
    gate = SEALED_ANNOTATION_AUTHORIZED is True
    record_present = (out / AUTHORIZATION_FILE).exists() or (out / AUTHORIZATION_FILE).is_symlink()
    if gate:
        problems["authorization"].extend(authorization_problems(out))
    elif record_present:
        problems["authorization"].append("an authorization record exists but sealed_test.SEALED_ANNOTATION_AUTHORIZED is False")
    authorized = gate and not problems["authorization"]
    # --- git: private files ignored, committed files not ---
    if ctx.get("git_check", True):
        for f in PRIVATE_FILES + cli.PRIVATE_LATER + list(AJ.PASS_FILES) + ["final_gt/prefix_ground_truth.jsonl"]:
            if not cli._git_ignored(priv / f):
                problems["git"].append(f"private/{f} is not git-ignored")
        for f in COMMITTED + ["manifest.json"] + ([AUTHORIZATION_FILE] if record_present else []):
            if cli._git_ignored(out / f):
                problems["git"].append(f"{f} is git-ignored but must be committed")
    # --- manifest ---
    for f, h in m["committed_files_sha256"].items():
        if gt.sha256_file(out / f) != h:
            problems["manifest"].append(f"{f} hash differs")
    for f, h in m["private_files_sha256"].items():
        if gt.sha256_file(priv / f) != h:
            problems["manifest"].append(f"private/{f} hash differs")
    if set(m["committed_files_sha256"]) != set(COMMITTED) or set(m["private_files_sha256"]) != set(PRIVATE_FILES):
        problems["manifest"].append("manifest does not hash every file")
    if m["dataset_sha256"] != ctx["dataset_sha256"] or m["d076_sessions_sha256"] != ctx["d076_sha256"]:
        problems["manifest"].append("dataset or D-076 session list changed since preparation")
    if m["sampling"] != json.loads(json.dumps(SEALED)):
        problems["manifest"].append("manifest sampling parameters differ from the code")
    # the preparation-time flags, as recorded once by prepare (compared with the record, never with the current gate)
    if any(m.get(k) is not v for k, v in PREPARATION_FLAGS.items()):
        problems["manifest"].append("manifest annotation/model flags are wrong")
    # sealing allowlist. Before (valid) authorization private/ holds exactly what prepare wrote: anything else (pass
    # outputs under any name, final_gt/, stray files) is flagged. After it, the two pass outputs (regular files) and
    # final_gt/ (adjudicator outputs only, and only next to both passes) are also allowed; nothing else is.
    allowed = set(PRIVATE_FILES) | ((set(AJ.PASS_FILES) | {"final_gt"}) if authorized else set())
    unexpected = sorted(p.name for p in priv.iterdir() if p.name not in allowed) if priv.is_dir() else []
    if unexpected:
        problems["sealing"].append(
            ("files outside the authorized annotation workflow" if authorized else
             "annotation or reference outputs exist although annotation is not authorized")
            + f": unexpected entries in private/: {unexpected[:10]}")
    passes_present = [f for f in AJ.PASS_FILES if (priv / f).exists() or (priv / f).is_symlink()]
    final_gt = priv / "final_gt"
    if authorized:
        for f in passes_present:
            if (priv / f).is_symlink() or not (priv / f).is_file():
                problems["sealing"].append(f"private/{f} must be a regular file")
        if final_gt.exists() or final_gt.is_symlink():
            if final_gt.is_symlink() or not final_gt.is_dir():
                problems["sealing"].append("private/final_gt must be a real folder")
            else:
                extra = sorted(p.name for p in final_gt.iterdir() if p.name not in AJ.OUT_FILES)
                if extra:
                    problems["sealing"].append(f"final_gt/ holds files the adjudicator does not write: {extra[:10]}")
                missing = [f for f in AJ.PASS_FILES if not (priv / f).is_file()]
                if missing:
                    problems["sealing"].append(f"final_gt/ exists but pass output(s) {missing} are missing "
                                               "(incomplete annotation)")
    names = ("split", "sample", "supplementary", "prefixes", "work_items", "guideline", "committed_text", "git",
             "manifest", "authorization", "sealing")
    checks = {n: not problems[n] for n in names}
    if not ctx.get("git_check", True):
        checks["git"] = None                            # not checked (outside a git working tree)
    return {"checks": checks, "problems": {k: v[:20] for k, v in problems.items() if v},
            "counts": {"sessions": len(sessions), "prefix_records": len(prefixes), "work_items": len(work),
                       "supplementary": [s["session_id"] for s in sup]},
            "annotation": {"code_gate_open": gate, "authorization_record_present": record_present,
                           "authorized": authorized, "pass_outputs_present": passes_present,
                           "final_gt_present": final_gt.exists()}}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("cmd", choices=("prepare", "validate", "authorize"))
    ap.add_argument("--out-dir", default=str(DEFAULT_OUT))
    ap.add_argument("--decision", help="authorize: the docs/DECISIONS.md entry recording the owner's instruction")
    ap.add_argument("--authorized-by", help="authorize: who authorized annotation")
    ap.add_argument("--date", help="authorize: date of the authorization, YYYY-MM-DD")
    a = ap.parse_args(argv)
    if a.cmd == "authorize":                            # standard library only: no dataset is loaded
        rec = authorize(Path(a.out_dir), a.decision, a.authorized_by, a.date)
        print(json.dumps({"authorized": True, "record": str(Path(a.out_dir) / AUTHORIZATION_FILE),
                          "decision_id": rec["decision_id"], "manifest_sha256": rec["manifest_sha256"]}, indent=1))
        return
    ctx = load_context()
    if a.cmd == "prepare":
        print(json.dumps(prepare(Path(a.out_dir), ctx), indent=1, sort_keys=True))
        return
    res = validate(Path(a.out_dir), ctx)
    print(json.dumps(res, indent=1, sort_keys=True))
    if not all(v is not False for v in res["checks"].values()):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
