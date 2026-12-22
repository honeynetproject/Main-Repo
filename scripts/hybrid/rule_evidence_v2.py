"""TEST-free evidence for the fallback ruleset ``cdp-rules-v2`` (hybrid classification plan, D-422).

Why a new script: ``scripts/phase9/rule_evidence.py`` loads the whole notebook dataset, TEST split included, and reports
TEST figures, which the owner data rule forbids. This script reads ONE file, the incremental-prefix training set
``models/data/processed/prefix_training/prefix_train.parquet``. Its manifest certifies training rows only
(``only_training_rows``, ``val_or_test_rows_in_output`` 0); both facts and the file's SHA-256 are checked before it is
opened. Labels are guideline v1.1 prefix labels (the labels the prefix model learned and the D-421 reference uses).

Method (the Phase 9 bar, docs/CLASSIFICATION_RULES.md section 2, applied per prefix and weighted by ``count``):
precision P(rule label in prefix labels | rule matches) >= 0.95 and support >= 50 distinct prefixes, plus a plausible
behaviour. Candidates are declared in ``CANDIDATES`` below; they were chosen after a look at the command contexts of
``crontab`` and ``.ssh`` in this TRAINING file only (disclosed in the evidence). Matching uses the production matcher
(``ai_core.classifier.rules.Rule``). No command text is written to the output, only counts.

    .venv-ml/bin/python scripts/hybrid/rule_evidence_v2.py [--out docs/phases/evidence/hybrid_rule_evidence_v2.json]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from ai_core.classifier.rules import RULES, Rule  # noqa: E402
from ai_core.orchestrator.fallback_rules import R_PER_002_V2, RuleEngineV2  # noqa: E402

DATA_DIR = ROOT / "models/data/processed/prefix_training"
PARQUET = DATA_DIR / "prefix_train.parquet"
MANIFEST = DATA_DIR / "manifest.json"
PARQUET_SHA256 = "263b8fc6531646729a3eb39b72ac7c00ab6c865ec49643f15a9c69665f86b46b"   # D-081 / training report
MIN_PRECISION, MIN_SUPPORT = 0.95, 50


def _c(cid, label, kind, patterns, note):
    return Rule(cid, 1, label, kind, tuple(patterns), note, "candidate")


# Candidate IDs reuse the rule-id grammar (R-XXX-9nn = candidate, never a production id).
CANDIDATES = (
    _c("R-PER-901", "Persistence", "sequence", ["crontab -"], "installs a cron table from stdin (echo ... | crontab -)"),
    _c("R-PER-902", "Persistence", "sequence", ["crontab -e"], "edits the cron table"),
    _c("R-PER-903", "Persistence", "sequence", ["crontab -r"], "removes the cron table (often before installing one)"),
    _c("R-PER-904", "Persistence", "substring", ["/var/spool/cron"], "writes or reads the cron spool"),
    _c("R-PER-905", "Persistence", "substring", ["/etc/cron"], "system cron files (/etc/crontab, /etc/cron.d)"),
    _c("R-PER-906", "Persistence", "sequence", ["rm -rf .ssh", "rm -rf /.ssh"], "deletes the .ssh directory (key reset)"),
    _c("R-PER-907", "Persistence", "sequence", ["mkdir .ssh", "mkdir /.ssh", "mkdir -p /.ssh", "mkdir -p .ssh"],
       "creates an .ssh directory"),
    _c("R-PER-908", "Persistence", "sequence", ["chmod -R go /.ssh", "chmod /.ssh", "chmod .ssh"],
       "changes .ssh permissions (key planting)"),
    _c("R-DIS-901", "Discovery", "sequence", ["crontab -l"], "lists the cron table (read only)"),
)
V1 = {r.rule_id: r for r in RULES}
COMPARED_V1 = ("R-PER-001", "R-PER-002", "R-PER-003")


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def check_source() -> dict:
    man = json.loads(MANIFEST.read_text())
    lc = man.get("leakage_controls", {})
    if lc.get("only_training_rows") is not True or lc.get("val_or_test_rows_in_output") != 0:
        raise SystemExit("the prefix training manifest does not certify training rows only; refusing to read it")
    if man.get("outputs_sha256", {}).get("prefix_train.parquet") != PARQUET_SHA256 or sha256(PARQUET) != PARQUET_SHA256:
        raise SystemExit("prefix_train.parquet differs from its pinned SHA-256; refusing to read it")
    return {"file": str(PARQUET.relative_to(ROOT)), "sha256": PARQUET_SHA256, "manifest_sha256": sha256(MANIFEST),
            "only_training_rows": True, "val_or_test_rows": 0, "labels": "guideline v1.1 (prefix_labeler.py)"}


def measure(rules, texts, labels, counts):
    out = {}
    for r in rules:
        sup_w = sup_d = hit_w = 0
        for t, ls, c in zip(texts, labels, counts):
            if r.first_match(f" {t} ") is not None:
                sup_d += 1
                sup_w += c
                hit_w += c if r.label in ls else 0
        out[r.rule_id] = {"label": r.label, "kind": r.kind, "patterns": list(r.patterns), "description": r.description,
                          "support_distinct": sup_d, "support_weighted": sup_w,
                          "precision": round(hit_w / sup_w, 4) if sup_w else None}
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path, default=ROOT / "docs/phases/evidence/hybrid_rule_evidence_v2.json")
    a = ap.parse_args(argv)
    source = check_source()
    import pyarrow.parquet as pq
    t = pq.read_table(PARQUET, columns=["prefix_text", "labels", "count"]).to_pydict()
    texts, labels, counts = t["prefix_text"], [set(x) for x in t["labels"]], t["count"]
    total = sum(counts)
    base = {lab: round(sum(c for ls, c in zip(labels, counts) if lab in ls) / total, 4)
            for lab in ("Persistence", "Discovery")}
    cand = measure(CANDIDATES, texts, labels, counts)
    for v in cand.values():
        v["lift"] = round(v["precision"] / base[v["label"]], 4) if v["precision"] is not None else None
        v["passes_bar"] = bool(v["precision"] is not None and v["precision"] >= MIN_PRECISION
                               and v["support_distinct"] >= MIN_SUPPORT)
    v1 = measure([V1[i] for i in COMPARED_V1], texts, labels, counts)
    # what v1's broad patterns match once the narrowed candidates and R-PER-003 are taken away
    cron_edit = [r for r in CANDIDATES if r.rule_id in ("R-PER-901", "R-PER-902", "R-PER-903", "R-PER-904", "R-PER-905")]
    ssh_edit = [r for r in CANDIDATES if r.rule_id in ("R-PER-906", "R-PER-907", "R-PER-908")] + [V1["R-PER-003"]]
    residual = {}
    for name, broad, narrow in (("crontab without an edit form", V1["R-PER-001"], cron_edit),
                                (".ssh without a change form or authorized keys", V1["R-PER-002"], ssh_edit)):
        sw = hw = sd = 0
        for txt, ls, c in zip(texts, labels, counts):
            p = f" {txt} "
            if broad.first_match(p) is not None and not any(r.first_match(p) is not None for r in narrow):
                sd += 1
                sw += c
                hw += c if "Persistence" in ls else 0
        residual[name] = {"support_distinct": sd, "support_weighted": sw,
                          "persistence_rate": round(hw / sw, 4) if sw else None}
    # the production rule (ai_core/orchestrator/fallback_rules.py) and what v1's ".ssh" still matched that it drops
    final = measure([R_PER_002_V2], texts, labels, counts)[R_PER_002_V2.rule_id]
    final.update(version=R_PER_002_V2.version, lift=round(final["precision"] / base["Persistence"], 4),
                 passes_bar=final["precision"] >= MIN_PRECISION and final["support_distinct"] >= MIN_SUPPORT)
    sw = hw = sd = 0
    for txt, ls, c in zip(texts, labels, counts):
        p = f" {txt} "
        if (V1["R-PER-002"].first_match(p) is not None and R_PER_002_V2.first_match(p) is None
                and V1["R-PER-003"].first_match(p) is None):
            sd, sw, hw = sd + 1, sw + c, hw + (c if "Persistence" in ls else 0)
    final["dropped_v1_matches"] = {"support_distinct": sd, "support_weighted": sw,
                                   "persistence_rate": round(hw / sw, 4) if sw else None}
    doc = {"generated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "script": "scripts/hybrid/rule_evidence_v2.py",
           "ruleset": RuleEngineV2().version, "production_rule": final,
           "decision": "D-422", "source": source, "rows_distinct": len(texts), "rows_weighted": total,
           "selection_bar": {"min_precision": MIN_PRECISION, "min_support_distinct": MIN_SUPPORT, "unit": "prefix, weighted by count"},
           "base_rates": base, "candidates": cand, "v1_rules_on_this_data": v1, "v1_residual_after_narrowing": residual,
           "disclosure": "candidates chosen after inspecting crontab and .ssh command contexts in this training file only; "
                         "no validation or TEST data was read"}
    a.out.write_text(json.dumps(doc, indent=1, sort_keys=True) + "\n")
    print(json.dumps({"ruleset": doc["ruleset"], "production_rule": {k: final[k] for k in ("precision", "support_distinct",
                                                                                         "passes_bar", "dropped_v1_matches")},
                      "base_rates": base, "candidates": {k: (v["precision"], v["support_distinct"], v["passes_bar"])
                                                          for k, v in cand.items()},
                      "v1": {k: (v["precision"], v["support_distinct"]) for k, v in v1.items()}, "residual": residual},
                     indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
