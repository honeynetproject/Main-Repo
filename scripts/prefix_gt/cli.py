"""Prefix ground-truth annotation set: command-line steps.

  PY=./.venv-ml/bin/python
  $PY scripts/prefix_gt/cli.py prepare                # sample 60 val + 60 TEST, prefixes, blinded work items, evidence, report
  $PY scripts/prefix_gt/cli.py validate-prep          # re-derive and check every preparation output (exit 1 on any failure)
  $PY scripts/prefix_gt/cli.py guideline-evidence     # only the training-split counts the guideline cites
  # --- only after the owner has approved guideline v1.0 AND the sampling report, and both blinded passes ran ---
  $PY scripts/prefix_gt/cli.py assemble --pass-a FILE --pass-b FILE   # refuses invalid passes; merges mechanically
  $PY scripts/prefix_gt/cli.py review-export          # private review sheet (raw commands) for a team member
  $PY scripts/prefix_gt/cli.py review-import --sheet FILE

`prepare --out-dir DIR` writes everything into DIR instead (reproducibility re-runs; put a copy of the
guideline in DIR first so its hash is recorded the same way).

Committed outputs: <out>/sessions.csv, prefixes.csv, supplementary_sessions.csv, guideline_evidence.json,
SAMPLING_REPORT.md, manifest.json (and later the sanitized annotations and review decisions). Raw commands,
decoded payloads, work items, pass outputs and review sheets live in <out>/private/ (git-ignored, D4-B).
"""
from __future__ import annotations

import argparse
import ast
import json
import subprocess
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from scripts.prefix_gt import gt  # noqa: E402

COMMITTED = ["sessions.csv", "prefixes.csv", "supplementary_sessions.csv", "guideline_evidence.json",
             "SAMPLING_REPORT.md", "ANNOTATION_GUIDELINES.md"]
PRIVATE_FILES = ["commands.jsonl", "work_items.jsonl", "payloads.jsonl", "blobs_full.jsonl", "prefixes_full.jsonl",
                 "key_map.json"]
# Written later (annotation, assembly, review). Listed so validate-prep proves they will be git-ignored too.
PRIVATE_LATER = ["pass_A.jsonl", "pass_B.jsonl", "pass_validation_errors.json", "prefix_annotations_full.csv",
                 "review_sheet.csv"]
SESSION_COLUMNS = ["session_id", "split", "n_commands", "length_bucket", "campaign_key", "campaign_seen_in_train",
                   "selection_reason", "other_reasons", "original_session_labels"]
PREFIX_COLUMNS = ["session_id", "split", "prefix_length", "command_end_segment", "text_fingerprint", "text_chars",
                  "is_full_session", "same_as_checkpoint"]
SUPPLEMENTARY_COLUMNS = ["session_id", "split", "n_segments", "segments_with_inner_semicolon", "exclusion_reasons",
                         "original_session_labels", "in_primary_sample", "primary_metrics", "work_item"]
PREFIX_ORDER = [str(k) for k in gt.CHECKPOINTS] + ["full"]


def _set_out(out_dir):
    if out_dir:
        gt.OUT = Path(out_dir).resolve()
        gt.PRIVATE = gt.OUT / "private"


def saved_labels_match(ds, split) -> dict:
    import numpy as np
    out = {}
    for name, rows in split.items():
        saved = np.load(gt.DATA / f"processed/{name}_labels.npy")
        mine = np.array([[l in ds["labels"][r] for l in gt.LABELS] for r in rows], dtype=saved.dtype)
        out[name] = bool(saved.shape == mine.shape and (saved == mine).all())
    return out


def ds_hashes():
    return {"raw": gt.sha256_file(gt.DATA / "raw/ssh_attacks.parquet"),
            "decoded": gt.sha256_file(gt.DATA / "processed/ssh_attacks_decoded.parquet")}


def impact_counts(sessions) -> dict:
    return {name: sum("Impact" in s["original_session_labels"].split("|") for s in sessions if s["split"] == name)
            for name in ("val", "test")}


def distinct_judgements(prefixes) -> dict:
    """Prefix records minus 'full' records that coincide with a numbered checkpoint (annotated once)."""
    return {name: sum(1 for p in prefixes if p["split"] == name and not (p["prefix_length"] == "full" and p.get("same_as_checkpoint")))
            for name in ("val", "test")}


# ---- prepare --------------------------------------------------------------------------------------------
def write_guideline_evidence(ds, split) -> dict:
    ev = gt.guideline_evidence(ds, split["train"])
    gt.OUT.mkdir(parents=True, exist_ok=True)
    (gt.OUT / "guideline_evidence.json").write_text(json.dumps(ev, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    return ev


def cmd_guideline_evidence(args):
    _set_out(getattr(args, "out_dir", None))
    ds = gt.load_dataset()
    ev = write_guideline_evidence(ds, gt.reconstruct_split(len(ds["raw"])))
    print(json.dumps(ev["cited"], indent=1))


def cmd_prepare(args):
    _set_out(getattr(args, "out_dir", None))
    ds = gt.load_dataset()
    split = gt.reconstruct_split(len(ds["raw"]))
    match = saved_labels_match(ds, split)
    if not all(match.values()):
        raise SystemExit(f"split does not match the saved label files: {match}")
    train_camps = {gt.campaign_key(gt.split_commands(ds["raw"][r])) for r in split["train"]}
    seed = gt.SAMPLING["seed"]
    chosen = {}
    excluded = {}
    taken_texts = set()                       # no full text twice anywhere in the set (val is sampled first)
    for i, name in enumerate(("val", "test")):
        ex = Counter(gt.eligible(ds, r)[1] or "eligible" for r in split[name])
        excluded[name] = dict(ex)
        sel = gt.select_sessions(ds, split[name], train_camps, seed + 100 * i, gt.SAMPLING["per_split"], taken_texts)
        for r, reasons in sel.items():
            chosen[r] = (name, reasons)
    keys = gt.assign_keys(list(chosen), seed)
    table = gt.PayloadTable()
    sessions, prefixes, commands, work, full_prefixes, key_map = [], [], [], [], [], {}
    for r in sorted(chosen, key=lambda x: keys[x]):           # key order => deterministic payload/blob ids
        name, reasons = chosen[r]
        rec = gt.build_session_records(ds, r)
        sid = ds["session_id"][r]
        sessions.append({"session_id": sid, "split": name, "n_commands": rec["n_commands"],
                         "length_bucket": gt.length_bucket(rec["n_commands"]), "campaign_key": rec["campaign_key"],
                         "campaign_seen_in_train": rec["campaign_key"] in train_camps, "selection_reason": reasons[0],
                         "other_reasons": "|".join(reasons[1:]), "original_session_labels": "|".join(ds["labels"][r])})
        for p in rec["prefixes"]:
            prefixes.append({"session_id": sid, "split": name, **{k: p.get(k) for k in PREFIX_COLUMNS if k in p}})
            full_prefixes.append({"session_id": sid, "split": name, "item_key": keys[r], **p})
        commands.append({"session_id": sid, "row": r, "split": name, "item_key": keys[r], "commands": rec["commands"]})
        work.append(gt.work_item(keys[r], rec, table))
        key_map[keys[r]] = {"session_id": sid, "row": r, "split": name}
    sessions.sort(key=lambda s: (s["split"], int(s["session_id"])))
    prefixes.sort(key=lambda p: (p["split"], int(p["session_id"])))
    work.sort(key=lambda w: w["item_key"])
    gt.OUT.mkdir(parents=True, exist_ok=True)
    gt.write_jsonl(gt.PRIVATE / "payloads.jsonl", table.annotator_rows())
    gt.write_jsonl(gt.PRIVATE / "blobs_full.jsonl", table.private_rows())
    gt.write_csv(gt.OUT / "sessions.csv", sessions, SESSION_COLUMNS)
    gt.write_csv(gt.OUT / "prefixes.csv", prefixes, PREFIX_COLUMNS)
    gt.write_jsonl(gt.PRIVATE / "commands.jsonl", commands)
    gt.write_jsonl(gt.PRIVATE / "work_items.jsonl", work)
    gt.write_jsonl(gt.PRIVATE / "prefixes_full.jsonl", full_prefixes)
    (gt.PRIVATE / "key_map.json").write_text(json.dumps(key_map, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    selected_sids = {s["session_id"] for s in sessions}
    supplementary = gt.supplementary_records(ds, split, selected_sids)
    gt.write_csv(gt.OUT / "supplementary_sessions.csv", supplementary, SUPPLEMENTARY_COLUMNS)
    ambiguous_in_primary = sum(gt.eligible(ds, r)[1] == "ambiguous_boundaries" for r in chosen)
    rare = {}
    for name in ("val", "test"):
        for lab in ("Impact", "Other", "Harmless"):
            rows = [r for r in split[name] if lab in ds["labels"][r]]
            why = Counter()
            for r in rows:
                if ds["session_id"][r] in selected_sids:
                    why["selected"] += 1
                else:
                    reason = gt.eligible(ds, r)[1]
                    why[reason or "eligible_not_selected (quota / campaign cap / duplicate text)"] += 1
            rare[f"{name}:{lab}"] = {"in_split": len(rows), "campaigns": len({gt.campaign_key(gt.split_commands(ds['raw'][r])) for r in rows}),
                                     **dict(why)}
    write_guideline_evidence(ds, split)
    write_sampling_report(sessions, prefixes, excluded, match, rare, supplementary, ambiguous_in_primary)
    write_manifest(ds_hashes(), {"split_matches_saved_labels": match, "excluded_from_sampling": excluded,
                                 "rare_label_selection": rare,
                                 "ambiguous_boundary_sessions_in_primary_sample": ambiguous_in_primary,
                                 "supplementary_sessions": [s["session_id"] for s in supplementary],
                                 "impact_sessions_in_primary_sample": impact_counts(sessions),
                                 "counts": {"sessions": dict(Counter(s["split"] for s in sessions)),
                                            "prefix_records": dict(Counter(p["split"] for p in prefixes)),
                                            "distinct_judgements": distinct_judgements(prefixes),
                                            "work_items": len(work)}})
    print(json.dumps({"sessions": len(sessions), "prefix_records": len(prefixes),
                      "by_split": dict(Counter(s["split"] for s in sessions)),
                      "supplementary": [s["session_id"] for s in supplementary],
                      "ambiguous_in_primary": ambiguous_in_primary, "impact": impact_counts(sessions)}))


LIMITATIONS = [
    "Impact: 5 validation and 1 TEST sessions in the primary sample (every eligible one); no reliable Impact "
    "precision, recall or F1 can be claimed from this sample.",
    "Other (7 / 6) and Harmless (22 / 22) session support is small; figures for them are indicative.",
    "The three Impact sessions with ambiguous command boundaries are a supplementary list only: no work item, "
    "never in primary metrics.",
    "Labels are AI-proposed until a human accepts or corrects them; 'confirmed' strength means dataset-convention "
    "support, not verified ground truth.",
    "Mapping evidence is session-level co-occurrence in the training split; several contested mappings "
    "(EXE-07, HAR-01, PER-01 listing, PER-03) rest on campaign-driven or mixed evidence.",
    "A prefix whose only Persistence evidence is a cron listing (PER-01) is SUSPICIOUS_ONLY and needs mandatory human "
    "review (D-078); unreviewed it is not ground truth.",
]


def write_manifest(dataset_hashes, extra):
    files = {f: gt.sha256_file(gt.OUT / f) for f in COMMITTED if (gt.OUT / f).exists()}
    priv = {f: gt.sha256_file(gt.PRIVATE / f) for f in PRIVATE_FILES if (gt.PRIVATE / f).exists()}
    guide = gt.OUT / gt.GUIDELINE_FILE
    m = {"generated_utc": datetime.now(timezone.utc).isoformat(), "generator": "scripts/prefix_gt/cli.py prepare",
         "dataset_sha256": dataset_hashes, "split": json.loads(gt.PHASE10_CONFIG.read_text())["split"],
         "sampling": gt.SAMPLING, "checkpoints": list(gt.CHECKPOINTS), "labels": list(gt.LABELS),
         "guideline": {"version": gt.GUIDELINE_VERSION, "sha256": gt.sha256_file(guide) if guide.exists() else None,
                       "approval": gt.GUIDELINE_APPROVAL},
         "committed_files_sha256": files, "private_files_sha256": priv,
         "stage": ("prepared - NOT annotated; guideline v1.0 and the sampling report approved (D-078); annotation "
                   "not authorized" if gt.GUIDELINE_APPROVAL.get("status") == "approved" else
                   "prepared - NOT annotated; awaiting owner approval of guideline v1.0 and the sampling report"),
         "annotation_authorized": gt.ANNOTATION_AUTHORIZED, "annotation_passes_started": False, "model_predictions_used": False, "limitations": LIMITATIONS, **extra}
    (gt.OUT / "manifest.json").write_text(json.dumps(m, indent=1, sort_keys=True) + "\n", encoding="utf-8")


def _table(header, rows, align=None):
    align = align or ["---"] * len(header)
    return (["| " + " | ".join(header) + " |", "|" + "|".join(align) + "|"]
            + ["| " + " | ".join(str(c) for c in r) + " |" for r in rows])


def write_sampling_report(sessions, prefixes, excluded, match, rare, supplementary, ambiguous_in_primary):
    L = gt.LABELS
    S = gt.SAMPLING
    imp = impact_counts(sessions)
    n_split = Counter(s["split"] for s in sessions)
    n_pref = Counter(p["split"] for p in prefixes)
    dj = distinct_judgements(prefixes)
    ex_keys = sorted({k for v in excluded.values() for k in v})
    amb = {name: excluded[name].get("ambiguous_boundaries", 0) for name in ("val", "test")}
    lines = ["# Sampling report — prefix ground-truth annotation set", "",
             (f"**Status:** approved by the project owner on {gt.GUIDELINE_APPROVAL['date']}, together with "
              f"`ANNOTATION_GUIDELINES.md` v{gt.GUIDELINE_VERSION} ({gt.GUIDELINE_APPROVAL['record']}); the approved SHA-256 "
              "values are recorded in `manifest.json` and the decision register. **Neither annotation pass has started**; "
              "annotation needs a separate explicit instruction from the owner.  "
              if gt.GUIDELINE_APPROVAL.get("status") == "approved" else
              "**Status:** for owner review, together with `ANNOTATION_GUIDELINES.md` v1.0. **Neither annotation pass has "
              "started.** Both wait for your explicit approval of the guidelines and of this report.  "),
             f"Generated by `scripts/prefix_gt/cli.py prepare` · seeds {S['seed']} (val), {S['seed'] + 100} (TEST), "
             f"{S['seed'] + 1} (annotation keys) · no raw commands, decoded payloads, URLs or IP addresses in this file.", "",
             "## Summary", ""]
    lines += _table(["Item", "Value"], [
        ["Primary sample", f"{n_split['val']} validation + {n_split['test']} TEST = {len(sessions)} sessions"],
        ["Prefix records", f"{n_pref['val']} validation + {n_pref['test']} TEST = {len(prefixes)} "
                           f"(checkpoints 1, 2, 3, 5, 10, 15 and full, where the session reaches them)"],
        ["Distinct judgements per pass", f"{dj['val']} + {dj['test']} = {dj['val'] + dj['test']} (a full session that "
                                         "equals a numbered checkpoint is judged once)"],
        ["Blinded work items", f"{len(sessions)} (one per session, opaque keys, no ids, labels or model output)"],
        ["Ambiguous-boundary sessions in val / TEST", f"{amb['val']} + {amb['test']} = {amb['val'] + amb['test']}; "
                                                      f"**in the primary sample: {ambiguous_in_primary}**"],
        ["Supplementary list (not annotated, never in primary metrics)",
         f"{len(supplementary)} sessions: " + ", ".join(f"{s['session_id']} ({s['split']})" for s in supplementary)],
        ["Impact sessions in the primary sample", f"**{imp['val']} validation, {imp['test']} TEST**. Too few for any "
                                                  "reliable Impact metric (see *Impact limitation*)"],
        ["Split check", "the reconstruction equals the saved label files: "
                        + ", ".join(f"{k} {'yes' if v else 'NO'}" for k, v in match.items())],
    ])
    lines += ["", "## Method", "",
              "- **Split.** The training notebook's split is reused, as in Phase 10. Validation sessions are for "
              "checkpoint selection; TEST sessions are reserved for the final evaluation.",
              f"- **Per split: {S['per_split']} sessions**, chosen by deterministic quota sampling over a seeded random "
              "order. The quotas are filled in this order:",
              "  1. every eligible Impact session;",
              f"  2. {S['quotas']['other']} Other sessions;",
              f"  3. {S['quotas']['harmless_only']} Harmless-only sessions;",
              f"  4. {S['quotas']['harmless_with_attack']} Harmless sessions that also have attack labels;",
              f"  5. at least {S['quotas']['min_short_1_4']} short sessions (1–4 commands);",
              f"  6. at least {S['quotas']['min_long_26_200']} long sessions (26–200 commands);",
              f"  7. at least {S['quotas']['min_unseen_campaign']} sessions from campaigns that never appear in training;",
              "  8. the rest round-robin over the original label combinations.",
              f"- **Constraints:** at most {S['campaign_cap']} sessions per campaign (the sequence of command names), "
              "and no full text twice anywhere in the set.",
              "- **Original labels** are used only to choose sessions. Annotators never see them: work items carry "
              "opaque keys and commands only, and the guidelines forbid opening this report.",
              "- **Eligibility rules** (a session must pass all of them): " + "; ".join(S["exclusions"]) + ".", "",
              "Eligibility of all validation and TEST sessions (first rule that excludes each one):", ""]
    lines += _table(["Split"] + ex_keys, [[name] + [f"{excluded[name].get(k, 0):,}" for k in ex_keys]
                                          for name in ("val", "test")], ["---"] + ["---:"] * len(ex_keys))
    lines += ["", "## Ambiguous command boundaries: exclusion check", "",
              "A session has ambiguous boundaries when a `;` sits inside one of its `' ; '`-separated commands, so the "
              "command count, and therefore every prefix, depends on an unstated splitting rule.",
              "",
              f"- Validation has {amb['val']} such sessions and TEST has {amb['test']}. `validate-prep` re-checks every "
              f"sampled session against the dataset; **{ambiguous_in_primary} of the {len(sessions)} primary sessions "
              "have ambiguous boundaries.**",
              f"- {len(supplementary)} of those sessions carry Impact (every Impact session the rule excluded); they are the "
              "three ambiguous-boundary sessions flagged in the audit. They are excluded from the primary sample and from "
              "every primary metric, and are listed here only so the exclusion is traceable and the Impact shortfall is "
              f"explained. The other {amb['val'] + amb['test'] - len(supplementary)} carry no Impact and are simply ineligible.",
              ""]
    lines += _table(["session_id", "split", "segments", "segments with an inner `;`", "exclusion rules met",
                     "original session labels", "in primary sample", "work item"],
                    [[s["session_id"], s["split"], s["n_segments"], s["segments_with_inner_semicolon"],
                      s["exclusion_reasons"].replace("|", ", "), s["original_session_labels"].replace("|", ", "),
                      s["in_primary_sample"], "none"] for s in supplementary],
                    ["---", "---", "---:", "---:", "---", "---", "---", "---"])
    lines += ["", "If these sessions are ever annotated, that needs a separately approved boundary rule, and their results "
              "must be reported on their own, never pooled with the primary 120."]
    for name in ("val", "test"):
        ss = [s for s in sessions if s["split"] == name]
        lab = Counter(l for s in ss for l in s["original_session_labels"].split("|"))
        lb = Counter(s["length_bucket"] for s in ss)
        reason = Counter(s["selection_reason"].split(":")[0] for s in ss)
        pref = Counter(p["prefix_length"] for p in prefixes if p["split"] == name)
        lines += ["", f"## {'Validation' if name == 'val' else 'TEST'} sample ({len(ss)} sessions)", "",
                  "Original session-label support (each session counts once per label):", ""]
        lines += _table(list(L), [[lab.get(l, 0) for l in L]], ["---:"] * len(L))
        lines += ["", f"- **Campaigns:** {len({s['campaign_key'] for s in ss})} distinct; "
                      f"{sum(s['campaign_seen_in_train'] == 'False' or s['campaign_seen_in_train'] is False for s in ss)} "
                      "sessions come from campaigns never seen in training.",
                  f"- **Distinct original label combinations:** {len({s['original_session_labels'] for s in ss})}.", ""]
        lines += _table(["short (1–4)", "medium (5–25)", "long (26–200)"],
                        [[lb.get("short_1_4", 0), lb.get("medium_5_25", 0), lb.get("long_26_200", 0)]], ["---:"] * 3)
        lines += ["", "Main selection reason (the quota that took the session):", ""]
        rk = sorted(reason)
        lines += _table(rk, [[reason[k] for k in rk]], ["---:"] * len(rk))
        lines += ["", "Prefix records by checkpoint:", ""]
        lines += _table(PREFIX_ORDER, [[pref.get(k, 0) for k in PREFIX_ORDER]], ["---:"] * len(PREFIX_ORDER))
    lines += ["", "## Rare-label support (read before using any result)", "",
              "Rare-label sessions in each split, and why each was or was not selected:", ""]
    rows = []
    for k, v in rare.items():
        outcome = "; ".join(f"{kk}: {vv}" for kk, vv in v.items() if kk not in ("in_split", "campaigns"))
        rows.append([k, v["in_split"], v["campaigns"], outcome])
    lines += _table(["Split:label", "In split", "Campaigns", "Outcome"], rows, ["---", "---:", "---:", "---"])
    oth = {n: sum("Other" in s["original_session_labels"].split("|") for s in sessions if s["split"] == n) for n in ("val", "test")}
    har = {n: sum("Harmless" in s["original_session_labels"].split("|") for s in sessions if s["split"] == n) for n in ("val", "test")}
    lines += ["", "### Impact limitation", "",
              f"- The primary sample has **{imp['val']} validation and {imp['test']} TEST Impact sessions**. That is every "
              "eligible Impact session in those splits; the only Impact sessions not taken are the three ambiguous-boundary "
              "sessions above.",
              "- These are session-level labels. The number of Impact *prefixes* will be the same or smaller once the "
              "annotations exist, and it may be zero at early checkpoints.",
              "- **No reliable Impact precision, recall or F1 can be claimed from this sample**, on validation or TEST. "
              f"A TEST figure would rest on {imp['test']} session.",
              "- Reporting rule for any future evaluation: give Impact support and raw counts (true positives, false "
              "positives, false negatives) only, marked *insufficient support*. Exclude Impact from macro-averages, or "
              "report macro-averages both with and without it.",
              "",
              "### Other and Harmless",
              "",
              f"- **Other:** {oth['val']} validation / {oth['test']} TEST sessions. They are concentrated in very few campaigns, "
              f"so the per-campaign cap ({S['campaign_cap']}) limits how many can be selected.",
              f"- **Harmless:** {har['val']} validation / {har['test']} TEST sessions. In this dataset `Harmless` is not a "
              "verdict that a session is benign: it often co-occurs with attack labels.",
              "- Both are small samples; any per-label figure for them is indicative only and must carry its support.",
              "", "## Guidance for the future prefix-level evaluation", "",
              "These rules apply when the reviewed annotations are used. They restate the guidelines (§12–13) for the "
              "person running the evaluation.",
              "",
              "1. **Ground truth is only what a human accepted or corrected.** AI-proposed, unreviewed, `DISAGREEMENT`, "
              "`ambiguous` and `needs_further_review` prefixes are not ground truth. Report how many usable prefixes "
              "each split and checkpoint has.",
              "2. **Validation selects, TEST reports.** Choose any policy or threshold on validation only, and use TEST "
              "once for the final figures.",
              "3. **Never substitute full-session dataset labels for prefix labels.** Where reviewed prefix labels "
              "differ from the dataset's session labels, report the difference; it is not an annotation error by "
              "itself.",
              "4. **Impact:** follow the reporting rule above. **Other and Harmless:** report support with every figure.",
              "5. **`confirmed` is not verification.** It means strong support from the dataset's labelling "
              "conventions. Metrics are computed on reviewed label sets, never on evidence strength.",
              "6. **Contested mappings, sensitivity analysis.** Also report the results with labels removed where "
              "the only evidence is one of these rows: EXE-07 (a `curl` download), HAR-01 (`scp -t`), PER-01 "
              "(a cron listing only), or PER-03 (SSH directory preparation). Their dataset support is "
              "campaign-driven or mixed (guidelines §13). Prefixes whose only Persistence evidence is PER-01 are "
              "`SUSPICIOUS_ONLY`, flagged `mandatory_review`, and not ground truth until a human accepts or corrects them.",
              "7. **Supplementary sessions** are never pooled with the primary sample.",
              "8. **Campaigns.** The sample has few campaigns per label, so report campaign-weighted figures next to "
              "uniform ones, as Phase 10 did.",
              "9. **Model input limit.** At 10 and 15 commands many prefixes already exceed the model's 128-token "
              "input (Phase 10 report §4), so later checkpoints cannot change its prediction.",
              "10. **AI-to-AI agreement** between pass A and pass B is not human inter-annotator agreement, and is "
              "reported as such.",
              "", "## Selected sessions", ""]
    lines += _table(["session_id", "split", "commands", "length", "campaign seen in train", "selection reason",
                     "original session labels"],
                    [[s["session_id"], s["split"], s["n_commands"], s["length_bucket"], s["campaign_seen_in_train"],
                      s["selection_reason"], s["original_session_labels"].replace("|", ", ")] for s in sessions],
                    ["---", "---", "---:", "---", "---", "---", "---"])
    lines += ["", "## Reproducibility", "",
              "- `manifest.json` records the dataset SHA-256 values, the split parameters, the sampling configuration, "
              "the guideline version, SHA-256 and approval state, and the SHA-256 of every committed and private "
              "output.",
              "- `./.venv-ml/bin/python scripts/prefix_gt/cli.py validate-prep` re-derives the split, every sampled "
              "session, every prefix text, every work item, the supplementary list, the Impact counts and the guideline "
              "evidence from the dataset, then checks the hashes, the sanitization of committed files and the "
              "git-ignore rules. It exits 1 on any failure.",
              "- `prepare --out-dir <dir>` (an empty directory holding only a copy of the guidelines) reproduces every "
              "output byte for byte, apart from the manifest's `generated_utc` timestamp."]
    (gt.OUT / "SAMPLING_REPORT.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


# ---- validate preparation -----------------------------------------------------------------------------
def _git_ignored(path: Path) -> bool:
    return subprocess.run(["git", "check-ignore", "-q", str(path)], cwd=ROOT).returncode == 0


def cmd_validate_prep(args):
    _set_out(getattr(args, "out_dir", None))
    checks = {}
    ds = gt.load_dataset()
    split = gt.reconstruct_split(len(ds["raw"]))
    split_of = {r: n for n, rows in split.items() for r in rows}
    row_of = {s: i for i, s in enumerate(ds["session_id"])}
    checks["split_matches_saved_labels"] = all(saved_labels_match(ds, split).values())
    sessions = gt.read_csv(gt.OUT / "sessions.csv")
    prefixes = gt.read_csv(gt.OUT / "prefixes.csv")
    work = {w["item_key"]: w for w in gt.read_jsonl(gt.PRIVATE / "work_items.jsonl")}
    key_map = json.loads((gt.PRIVATE / "key_map.json").read_text())
    full = gt.read_jsonl(gt.PRIVATE / "prefixes_full.jsonl")
    m = json.loads((gt.OUT / "manifest.json").read_text())
    problems = defaultdict(list)
    sids = [s["session_id"] for s in sessions]
    if len(sids) != len(set(sids)):
        problems["sessions"].append("duplicate session ids")
    if Counter(s["split"] for s in sessions) != Counter({"val": gt.SAMPLING["per_split"], "test": gt.SAMPLING["per_split"]}):
        problems["sessions"].append("not 60 + 60")
    camp = Counter((s["split"], s["campaign_key"]) for s in sessions)
    if max(camp.values()) > gt.SAMPLING["campaign_cap"]:
        problems["sessions"].append("campaign cap exceeded")
    texts = set()
    ambiguous_in_primary = 0
    for s in sessions:
        r = row_of.get(s["session_id"])
        if r is None:
            problems["sessions"].append(f"{s['session_id']} not in dataset"); continue
        if split_of[r] != s["split"]:
            problems["sessions"].append(f"{s['session_id']} is not in split {s['split']}")
        if not gt.eligible(ds, r)[0]:
            problems["sessions"].append(f"{s['session_id']} is not eligible ({gt.eligible(ds, r)[1]})")
        if "ambiguous_boundaries" in gt.exclusion_reasons(ds, r):
            ambiguous_in_primary += 1
            problems["sessions"].append(f"{s['session_id']} has ambiguous command boundaries")
        if "|".join(ds["labels"][r]) != s["original_session_labels"]:
            problems["sessions"].append(f"{s['session_id']} original labels differ from the dataset")
        t = gt.build_full_session(gt.split_commands(ds["raw"][r]))
        if t in texts:
            problems["sessions"].append(f"{s['session_id']} duplicate full text")
        texts.add(t)
    if m.get("ambiguous_boundary_sessions_in_primary_sample") != ambiguous_in_primary:
        problems["sessions"].append("manifest ambiguous-boundary count differs from the recomputation")
    # supplementary list: exactly the rule's sessions, never in the primary set, never given work items
    sup = gt.read_csv(gt.OUT / "supplementary_sessions.csv")
    want = gt.supplementary_records(ds, split, sids)
    if [(s["session_id"], s["split"]) for s in sup] != [(s["session_id"], s["split"]) for s in want]:
        problems["supplementary"].append("supplementary list differs from the recomputed rule")
    mapped_sids = {v["session_id"] for v in key_map.values()}
    full_sids = {p["session_id"] for p in full}
    for s in sup:
        if s["session_id"] in set(sids) or s["session_id"] in mapped_sids or s["session_id"] in full_sids:
            problems["supplementary"].append(f"{s['session_id']} leaked into the primary sample, work items or prefixes")
        if s["primary_metrics"] != "False" or s["work_item"] != "False":
            problems["supplementary"].append(f"{s['session_id']} is not marked as excluded from primary metrics")
        r = row_of[s["session_id"]]
        if "ambiguous_boundaries" not in gt.exclusion_reasons(ds, r) or "Impact" not in ds["labels"][r]:
            problems["supplementary"].append(f"{s['session_id']} does not meet the supplementary rule")
    if m.get("supplementary_sessions") != [s["session_id"] for s in sup]:
        problems["supplementary"].append("manifest supplementary list differs")
    # Impact counts: sample file, dataset, manifest and report agree
    imp = impact_counts(sessions)
    imp_ds = {n: sum("Impact" in ds["labels"][row_of[s["session_id"]]] for s in sessions if s["split"] == n) for n in ("val", "test")}
    report = (gt.OUT / "SAMPLING_REPORT.md").read_text(encoding="utf-8")
    if imp != imp_ds or m.get("impact_sessions_in_primary_sample") != imp:
        problems["impact"].append(f"Impact counts disagree: sample {imp}, dataset {imp_ds}, manifest {m.get('impact_sessions_in_primary_sample')}")
    if f"{imp['val']} validation and {imp['test']} TEST Impact sessions" not in report:
        problems["impact"].append("the sampling report does not state the Impact counts")
    # prefixes: recompute every one from the dataset
    by_sid = defaultdict(list)
    for p in full:
        by_sid[p["session_id"]].append(p)
    for sid, ps in by_sid.items():
        r = row_of[sid]
        cmds = gt.split_commands(ds["raw"][r])
        n = len(gt.counted_positions(cmds))
        prev = ""
        for p in sorted(ps, key=lambda x: x["k"] if x["prefix_length"] != "full" else 10 ** 9):
            k = p["k"]
            seg = cmds if p["prefix_length"] == "full" else gt.prefix_segments(cmds, k)
            if seg is None or k > n:
                problems["prefixes"].append(f"{sid}: prefix {p['prefix_length']} not supported by session length {n}"); continue
            t = gt.build_full_session(seg)
            if t != p["cumulative_command_text"] or gt.fingerprint(t) != p["text_fingerprint"]:
                problems["prefixes"].append(f"{sid}: prefix {p['prefix_length']} text differs from the dataset")
            if not t.startswith(prev):
                problems["prefixes"].append(f"{sid}: prefix {p['prefix_length']} does not extend the previous prefix (order)")
            prev = t
        if {p["prefix_length"] for p in ps} != {str(k) for k in gt.CHECKPOINTS if k <= n} | {"full"}:
            problems["prefixes"].append(f"{sid}: checkpoint set wrong for n={n}")
    if set(by_sid) != set(sids):
        problems["prefixes"].append("prefix records and sampled sessions differ")
    if len(prefixes) != len(full):
        problems["prefixes"].append("committed prefix index and private prefixes differ in size")
    # work items: blinded, complete, faithful
    if set(work) != set(key_map):
        problems["work_items"].append("work items and key map differ")
    blob_text = {b["id"]: b["text"] for b in gt.read_jsonl(gt.PRIVATE / "blobs_full.jsonl")}
    payload_text = {p["id"]: p["text"] for p in gt.read_jsonl(gt.PRIVATE / "payloads.jsonl") if p["kind"] == "decoded_payload"}
    for key, w in work.items():
        if set(w) != gt.WORK_ITEM_KEYS:
            problems["work_items"].append(f"{key}: unexpected fields {sorted(set(w) - gt.WORK_ITEM_KEYS)}")
        for c in w["commands"]:
            if not set(c) <= gt.WORK_COMMAND_KEYS:
                problems["work_items"].append(f"{key}: unexpected command fields")
        r = key_map[key]["row"]
        cmds = [c for c in gt.split_commands(ds["raw"][r]) if c.strip()]
        shown = [gt.expand_display(c["raw"], blob_text) for c in w["commands"]]
        if shown != cmds or [c["i"] for c in w["commands"]] != list(range(1, len(cmds) + 1)):
            problems["work_items"].append(f"{key}: commands differ from the dataset or are out of order")
        cps = {p["k"] for p in full if p["item_key"] == key}
        if sorted(cps) != w["checkpoints"]:
            problems["work_items"].append(f"{key}: checkpoints differ from the prefix records")
        for c, orig in zip(w["commands"], cmds):
            want_d = gt.decoded_view(orig)
            got = payload_text.get(c.get("decoded_payload")) if c.get("decoded_payload") else None
            if want_d != got:
                problems["work_items"].append(f"{key}: decoded payload for command {c['i']} differs from the training decode")
        blob = json.dumps(w)
        for lab in gt.LABELS:
            if f'"{lab}"' in blob:
                problems["work_items"].append(f"{key}: a label name appears as a JSON string")
        for forbidden in ("session_id", "row", "split", "labels", "scores", "predicted", "rule"):
            if f'"{forbidden}"' in blob:
                problems["work_items"].append(f"{key}: forbidden field {forbidden!r}")
    # guideline: version, mapping table, cited evidence recomputed from the training split
    guide = (gt.OUT / gt.GUIDELINE_FILE).read_text(encoding="utf-8")
    if f"**Version:** {gt.GUIDELINE_VERSION} " not in guide:
        problems["guideline"].append(f"the guideline header does not state version {gt.GUIDELINE_VERSION}")
    if m["guideline"]["version"] != gt.GUIDELINE_VERSION or m["guideline"].get("approval") != gt.GUIDELINE_APPROVAL:
        problems["guideline"].append("manifest guideline version/approval differs from the code")
    if gt.GUIDELINE_APPROVAL.get("status") == "approved":
        problems["approval"].extend(gt.approval_problems())          # approval must name the current file hashes
    if m.get("annotation_authorized") != gt.ANNOTATION_AUTHORIZED:
        problems["approval"].append("manifest annotation_authorized differs from the code")
    try:
        table = gt.parse_mapping_table(guide)
        if len(table) < 40:
            problems["guideline"].append(f"mapping table parsed only {len(table)} rows")
    except ValueError as e:
        problems["guideline"].append(f"mapping table does not parse: {e}")
    ev = gt.guideline_evidence(ds, split["train"])
    stored = json.loads((gt.OUT / "guideline_evidence.json").read_text())
    if stored != json.loads(json.dumps(ev)):
        problems["guideline"].append("guideline_evidence.json differs from a recomputation on the training split")
    for name, fig in ev["cited"].items():
        if fig not in guide:
            problems["guideline"].append(f"guideline does not quote the evidence figure {name}: {fig}")
    # committed files: no raw command text, no decoded payload text, no opaque keys
    raw_cmds = [c for s in sessions for c in gt.split_commands(ds["raw"][row_of[s["session_id"]]]) if c.strip()]
    raw_cmds += list(payload_text.values())
    for f in COMMITTED + ["manifest.json"]:
        if not (gt.OUT / f).exists():
            problems["committed_text"].append(f"{f}: missing")
            continue
        txt = (gt.OUT / f).read_text(encoding="utf-8")
        # the guideline quotes short generic patterns on purpose; it is still checked for URLs, IPs and blobs
        pr = gt.sanitization_problems(txt, () if f == gt.GUIDELINE_FILE else raw_cmds)
        if pr:
            problems["committed_text"].append(f"{f}: {pr}")
        if any(k in txt for k in key_map):
            problems["blinding"].append(f"{f}: contains opaque annotation keys")
    # git: everything private (now and later) is ignored; every committed file is not
    for f in PRIVATE_FILES + PRIVATE_LATER:
        if not _git_ignored(gt.PRIVATE / f):
            problems["git"].append(f"private/{f} is not git-ignored")
    for f in COMMITTED + ["manifest.json"]:
        if _git_ignored(gt.OUT / f):
            problems["git"].append(f"{f} is git-ignored but must be committed")
    # manifest hashes
    for f, h in m["committed_files_sha256"].items():
        if gt.sha256_file(gt.OUT / f) != h:
            problems["manifest"].append(f"{f} hash differs")
    if set(m["committed_files_sha256"]) != set(COMMITTED):
        problems["manifest"].append("manifest does not hash every committed file")
    for f, h in m["private_files_sha256"].items():
        if gt.sha256_file(gt.PRIVATE / f) != h:
            problems["manifest"].append(f"private/{f} hash differs")
    if m["guideline"]["sha256"] != gt.sha256_file(gt.OUT / gt.GUIDELINE_FILE):
        problems["manifest"].append("guideline hash differs from the manifest")
    if m["dataset_sha256"] != ds_hashes():
        problems["manifest"].append("dataset hash differs from the manifest (dataset modified?)")
    if m.get("annotation_passes_started") is not False:
        problems["manifest"].append("manifest does not record that annotation has not started")
    # independence from model code and model outputs
    for p in (ROOT / "scripts/prefix_gt").glob("*.py"):
        tree = ast.parse(p.read_text())
        for node in ast.walk(tree):
            mod = node.module if isinstance(node, ast.ImportFrom) else None
            names = [a.name for a in node.names] if isinstance(node, (ast.Import, ast.ImportFrom)) else []
            if (mod and mod.startswith("ai_core.classifier")) or any(n.startswith("ai_core.classifier") for n in names):
                problems["independence"].append(f"{p.name} imports ai_core.classifier")
        if "reports/phase10" in p.read_text() and p.name != "cli.py":
            problems["independence"].append(f"{p.name} references Phase 10 model outputs")
    names = ("sessions", "supplementary", "impact", "prefixes", "work_items", "guideline", "approval", "committed_text",
             "blinding", "git", "manifest", "independence")
    for name in names:
        checks[name] = not problems[name]
    out = {"checks": checks, "problems": {k: v[:20] for k, v in problems.items() if v},
           "counts": {"sessions": dict(Counter(s["split"] for s in sessions)), "prefix_records": len(prefixes),
                      "work_items": len(work), "ambiguous_boundary_sessions_in_primary": ambiguous_in_primary,
                      "supplementary": [(s["session_id"], s["split"]) for s in sup], "impact": imp}}
    print(json.dumps(out, indent=1))
    if not all(checks.values()):
        raise SystemExit(1)


# ---- after annotation: assemble, validate, review ---------------------------------------------------------
def _load_pass(path):
    data = gt.read_jsonl(Path(path))
    keys = [d.get("item_key") for d in data]
    dup = sorted(k for k, c in Counter(keys).items() if c > 1)
    return {d["item_key"]: d for d in data}, dup


def _raw_texts_by(field):
    """Raw commands and decoded payload texts per item_key or session_id (sanitization reference)."""
    out = {}
    p = gt.PRIVATE / "commands.jsonl"
    if p.exists():
        for c in gt.read_jsonl(p):
            out[c[field]] = [x["raw"] for x in c["commands"] if x["raw"].strip()] + [x["decoded"] for x in c["commands"] if x.get("decoded")]
    return out


def _check_approved():
    if not gt.ANNOTATION_AUTHORIZED:
        raise SystemExit("annotation is not authorized (needs a separate explicit owner instruction); nothing may be assembled")
    problems = gt.approval_problems()
    if problems:
        raise SystemExit(f"guideline approval does not cover the current files: {problems}")
    m = json.loads((gt.OUT / "manifest.json").read_text())
    if m["guideline"]["sha256"] != gt.sha256_file(gt.OUT / gt.GUIDELINE_FILE):
        raise SystemExit("the guideline changed after the manifest recorded it; re-validate before assembling")


def cmd_assemble(args):
    _check_approved()
    work = {w["item_key"]: w for w in gt.read_jsonl(gt.PRIVATE / "work_items.jsonl")}
    key_map = json.loads((gt.PRIVATE / "key_map.json").read_text())
    full = {(p["item_key"], p["prefix_length"]): p for p in gt.read_jsonl(gt.PRIVATE / "prefixes_full.jsonl")}
    sessions = {s["session_id"]: s for s in gt.read_csv(gt.OUT / "sessions.csv")}
    mapping = gt.load_mapping_table()
    raw_by_key = _raw_texts_by("item_key")
    (a, dup_a), (b, dup_b) = _load_pass(args.pass_a), _load_pass(args.pass_b)
    errors = {}
    for name, p, dup in (("A", a, dup_a), ("B", b, dup_b)):
        if dup:
            errors.setdefault(name, []).append(f"duplicate item keys {dup}")
        for key in sorted(set(p) - set(work)):
            errors.setdefault(name, []).append(f"{key}: not a work item")
        for key, item in work.items():
            if key not in p:
                errors.setdefault(name, []).append(f"{key}: missing")
                continue
            e = gt.validate_pass_output(p[key], item, mapping, raw_by_key.get(key, ()))
            if p[key].get("annotator_pass") != name:
                e.append(f"{key}: annotator_pass is {p[key].get('annotator_pass')!r} in the pass-{name} file")
            if e:
                errors.setdefault(name, []).extend(e)
    if errors:
        # nothing committed: an invalid pass could carry unsanitized text or break the blinding
        (gt.PRIVATE / "pass_validation_errors.json").write_text(json.dumps(errors, indent=1), encoding="utf-8")
        print(json.dumps({"pass_validation_errors": {k: len(v) for k, v in errors.items()},
                          "details": str(gt.PRIVATE / "pass_validation_errors.json"), "assembled": False}))
        raise SystemExit(1)
    committed, private = [], []
    for (key, plen), pref in sorted(full.items(), key=lambda kv: (kv[0][0], kv[1]["k"], kv[0][1] == "full")):
        k = pref["k"]
        pa = next((x for x in a[key].get("prefixes", []) if x.get("k") == k), None)
        pb = next((x for x in b[key].get("prefixes", []) if x.get("k") == k), None)
        merged = gt.merge_prefix(pa, pb, gt.persistence_only_from_cron_listing(a[key], k),
                                 gt.persistence_only_from_cron_listing(b[key], k))
        sid = key_map[key]["session_id"]
        ev = {n: [{"label": e["label"], "strength": e["strength"], "commands": e.get("evidence_commands", []),
                   "mapping": e.get("mapping_id"), "technique": e.get("technique")} for e in (px or {}).get("labels", [])]
              for n, px in (("A", pa), ("B", pb))}
        disagreement = merged["annotation_status"] == "DISAGREEMENT"
        row = {"annotation_id": f"{sid}:{plen}", "session_id": sid, "split": key_map[key]["split"], "prefix_length": plen,
               "text_fingerprint": pref["text_fingerprint"], "original_session_labels": sessions[sid]["original_session_labels"],
               # a DISAGREEMENT has no proposal (empty); agreed_labels is informational only
               "prefix_labels": "" if disagreement else ("|".join(merged["prefix_labels"]) or "INSUFFICIENT_EVIDENCE"),
               "agreed_labels": "|".join(merged["agreed_labels"]),
               "prefix_label_strengths": merged["prefix_label_strengths"], "annotation_status": merged["annotation_status"],
               "pass_a_labels": merged["pass_a_labels"], "pass_b_labels": merged["pass_b_labels"],
               "disagreement_labels": "|".join(merged["disagreement_labels"]),
               "strength_disagreement_labels": "|".join(merged["strength_disagreement_labels"]),
               "evidence": ev, "reasoning": {"A": (pa or {}).get("reasoning", ""), "B": (pb or {}).get("reasoning", "")},
               "confidence": merged["confidence"], "mandatory_review": merged["mandatory_review"],
               "annotator": args.annotator,
               "review_status": "unreviewed", "model_predictions_used": False, "guideline_version": gt.GUIDELINE_VERSION}
        committed.append(row)
        private.append({**row, "cumulative_command_text": pref["cumulative_command_text"]})
    cols = list(committed[0].keys())
    gt.write_csv(gt.OUT / "prefix_annotations.csv", committed, cols)
    gt.write_jsonl(gt.OUT / "prefix_annotations.jsonl", committed)
    gt.write_csv(gt.PRIVATE / "prefix_annotations_full.csv", private, cols + ["cumulative_command_text"])
    pairs = [(r["pass_a_labels"], r["pass_b_labels"]) for r in committed]
    (gt.OUT / "ai_pass_agreement.json").write_text(json.dumps(gt.label_agreement(pairs), indent=1) + "\n", encoding="utf-8")
    print(json.dumps({"records": len(committed), "assembled": True,
                      "status": dict(Counter(r["annotation_status"] for r in committed))}))


def _evidence_mappings(evidence_json: str) -> str:
    try:
        ev = json.loads(evidence_json or "{}")
    except ValueError:
        return ""
    return "; ".join(f"{n}: " + ", ".join(f"{e['label']}={e.get('mapping')}" for e in ev.get(n, [])) for n in ("A", "B"))


def cmd_review_export(args):
    rows = gt.read_csv(gt.PRIVATE / "prefix_annotations_full.csv")
    out = [{**{c: r.get(c, "") for c in gt.REVIEW_COLUMNS}, "proposed_labels": r["prefix_labels"],
            "proposed_status": r["annotation_status"], "evidence_mappings": _evidence_mappings(r.get("evidence")),
            "cumulative_command_text": r["cumulative_command_text"]} for r in rows]
    gt.write_csv(gt.PRIVATE / "review_sheet.csv", out, gt.REVIEW_COLUMNS + ["cumulative_command_text"])
    print(f"wrote {gt.PRIVATE / 'review_sheet.csv'} ({len(out)} rows) - fill review_decision/reviewed_labels/reviewer/review_date/review_notes")


def cmd_review_import(args):
    rows = gt.read_csv(Path(args.sheet))
    raw_by_sid = _raw_texts_by("session_id")
    assembled_path = gt.OUT / "prefix_annotations.csv"
    assembled = {r["annotation_id"]: r for r in gt.read_csv(assembled_path)} if assembled_path.exists() else None
    errs = []
    ids = [r.get("annotation_id") for r in rows]
    if len(ids) != len(set(ids)):
        errs.append("repeated annotation_id in the sheet")
    if assembled is not None:
        missing = sorted(set(assembled) - set(ids))
        if missing:
            errs.append(f"sheet lacks {len(missing)} assembled prefixes, e.g. {missing[:3]}")
    for r in rows:
        if assembled is not None:
            a = assembled.get(r.get("annotation_id"))
            if a is None:
                errs.append(f"{r.get('annotation_id')}: not an assembled prefix")
            elif r.get("proposed_labels", "") != a["prefix_labels"] or r.get("proposed_status", "") != a["annotation_status"]:
                errs.append(f"{r.get('annotation_id')}: proposed labels/status were edited in the sheet")
        errs.extend(gt.validate_review_row(r, raw_by_sid.get(r.get("session_id"), ())))
    if errs:
        print(json.dumps({"errors": errs[:50], "imported": False}, indent=1))
        raise SystemExit(1)
    out = [{c: r.get(c, "") for c in gt.REVIEW_COLUMNS} for r in rows]       # no raw text in the committed file
    gt.write_csv(gt.OUT / "reviewed_annotations.csv", out, gt.REVIEW_COLUMNS)
    print(json.dumps({"rows": len(out), "imported": True,
                      "decisions": dict(Counter(r["review_decision"] or "unreviewed" for r in out)),
                      "usable_as_ground_truth": sum(gt.reviewed_ground_truth(r) is not None for r in out),
                      "mandatory_review_rows": sum(bool(r.get("mandatory_review")) for r in out),
                      "mandatory_review_unreviewed": sum(bool(r.get("mandatory_review")) and gt.reviewed_ground_truth(r) is None
                                                         for r in out)}))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("prepare", "validate-prep", "guideline-evidence"):
        sp = sub.add_parser(name)
        sp.add_argument("--out-dir", default=None)
    pa = sub.add_parser("assemble")
    pa.add_argument("--pass-a", required=True)
    pa.add_argument("--pass-b", required=True)
    pa.add_argument("--annotator", default="AI pass A + AI pass B (AI-proposed, unreviewed)")
    sub.add_parser("review-export")
    pr = sub.add_parser("review-import")
    pr.add_argument("--sheet", required=True)
    args = ap.parse_args(argv)
    {"prepare": cmd_prepare, "validate-prep": cmd_validate_prep, "guideline-evidence": cmd_guideline_evidence,
     "assemble": cmd_assemble, "review-export": cmd_review_export, "review-import": cmd_review_import}[args.cmd](args)


if __name__ == "__main__":
    main()
