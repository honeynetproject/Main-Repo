"""Sealed TEST prefix ground-truth sample (D-083 as amended by D-087; tooling of D-086 part 3).

  PY=./.venv-ml/bin/python
  $PY scripts/prefix_gt/sealed_test.py prepare    # draw the sample: sessions, prefixes, blinded work items (no annotation)
  $PY scripts/prefix_gt/sealed_test.py validate   # re-derive and check every preparation output (exit 1 on any failure)

Both take --out-dir DIR (default data/annotations/phase10_prefix_ground_truth_sealed_test). The approved D-076
pipeline (cli.py) is unchanged; this module reuses its library (gt.py) and helpers.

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
# Separate from D-086: annotation passes on this set need the owner's explicit instruction (D-083).
SEALED_ANNOTATION_AUTHORIZED = False
COMMITTED = ["sessions.csv", "prefixes.csv", "supplementary_sessions.csv", "SAMPLING_REPORT.md", gt.GUIDELINE_FILE]
PRIVATE_FILES = list(cli.PRIVATE_FILES)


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
    # --- git: private files ignored, committed files not ---
    if ctx.get("git_check", True):
        for f in PRIVATE_FILES + cli.PRIVATE_LATER:
            if not cli._git_ignored(priv / f):
                problems["git"].append(f"private/{f} is not git-ignored")
        for f in COMMITTED + ["manifest.json"]:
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
    if m.get("annotation_authorized") is not SEALED_ANNOTATION_AUTHORIZED or m.get("annotation_passes_started") is not False \
            or m.get("model_predictions_used") is not False:
        problems["manifest"].append("manifest annotation/model flags are wrong")
    # allowlist: before authorization private/ holds exactly what prepare wrote. Anything else (pass outputs under
    # any name, e.g. the adjudicator's pass_a_output.jsonl / pass_b_output.jsonl, final_gt/, stray files) is flagged.
    unexpected = sorted(p.name for p in priv.iterdir() if p.name not in PRIVATE_FILES) if priv.is_dir() else []
    if unexpected:
        problems["sealing"].append("annotation or reference outputs exist although annotation is not authorized: "
                                   f"unexpected entries in private/: {unexpected[:10]}")
    names = ("split", "sample", "supplementary", "prefixes", "work_items", "guideline", "committed_text", "git",
             "manifest", "sealing")
    checks = {n: not problems[n] for n in names}
    if not ctx.get("git_check", True):
        checks["git"] = None                            # not checked (outside a git working tree)
    return {"checks": checks, "problems": {k: v[:20] for k, v in problems.items() if v},
            "counts": {"sessions": len(sessions), "prefix_records": len(prefixes), "work_items": len(work),
                       "supplementary": [s["session_id"] for s in sup]}}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("cmd", choices=("prepare", "validate"))
    ap.add_argument("--out-dir", default=str(DEFAULT_OUT))
    a = ap.parse_args(argv)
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
