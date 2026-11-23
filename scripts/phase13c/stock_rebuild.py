#!/usr/bin/env python3
"""Phase 13C step 1, the stock rebuild (PHASE13C_ACCEPTANCE_PLAN §1; D-325). Standard library only.

``sim.py build-stock`` reads the pinned Cowrie source and the OT-09/Phase 13 lab transcripts but not the persona
runner's transcripts, and overwriting ``stock_model.json`` would break the T0/T1 evidence that pins it. So (owner,
2026-11-23, "Separate file"):

* this tool calls ``sim.build_stock`` unchanged (the same base the committed ``stock_model.json`` was built from,
  checked byte-equal before anything is added), then adds the runner's **stock sessions** (plan items without a
  schedule, agent ``off``) as the source ``lab:runner``;
* the result goes to a separate file, ``scripts/phase13c/stock_model_lab.json`` (still ``cdp-sim-stock-v1``), whose
  SHA-256 is recorded in ``docs/phases/evidence/phase13c_stock_rebuild.json`` before step 2. ``sim.py`` and
  ``stock_model.json`` stay byte-identical, so T0 and T1 still reproduce (AC13C-8);
* the fidelity gate's simulator half loads it with ``fidelity.py sim --stock``.

What the runner's transcripts replace: the recorded output of every simple command typed in a stock session (no
``;``, ``|``, ``>``; not an egress tool, which the extension's core answers; not a command the simulator computes on
its virtual filesystem), the most frequent output when sessions differ; and the contents of the ``declared:`` stock
files that a stock session printed with ``cat <path>``. Exit codes are not in a transcript: an existing entry keeps
its code, a new one gets 0. Every entry it writes says ``lab:runner`` with its support (``n of m`` sessions).

    python3 scripts/phase13c/stock_rebuild.py --runs reports/phase13c/stock-a reports/phase13c/stock-b \\
        --reports ~/projects/Main-Repo/reports --out scripts/phase13c/stock_model_lab.json \\
        --evidence docs/phases/evidence/phase13c_stock_rebuild.json
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Dict, List, Optional

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import personas as P  # noqa: E402
import sim as S  # noqa: E402

REBUILD_VERSION = "cdp-13c-stock-rebuild-v1"
LAB_MODEL = HERE / "stock_model_lab.json"
OPERATORS = frozenset(";|>&<`$")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def stock_records(run_dir: Path) -> List[dict]:
    """The runner's completed, mapped stock sessions (no schedule) of one run folder."""
    run_dir = Path(run_dir)
    mapped = {}
    for line in (run_dir / "sessions.jsonl").read_text().splitlines():
        r = json.loads(line)
        mapped[r["index"]] = r.get("cowrie_session")
    out = []
    for p in sorted((run_dir / "transcripts").glob("*.json")):
        rec = json.loads(p.read_text())
        if rec.get("ok") and rec.get("schedule") is None and mapped.get(rec["index"]):
            out.append(rec)
    return out


def observations(records: List[dict]) -> tuple:
    """(outputs: cmd -> Counter(text), files: path -> Counter(text), sessions: cmd -> number of sessions)."""
    outputs: Dict[str, Counter] = defaultdict(Counter)
    files: Dict[str, Counter] = defaultdict(Counter)
    for rec in records:
        for ln in rec["lines"]:
            if ln.get("kind") != "cmd" or "output" not in ln:
                continue
            cmd = " ".join(str(ln["text"]).split())
            argv = cmd.split()
            if not argv or any(ch in cmd for ch in OPERATORS) or argv[0] in S.dc.EGRESS_TOOLS:
                continue
            text = P.clean(ln["output"]).strip("\n")
            if argv[0] == "cat" and len(argv) == 2 and argv[1] in S.DECLARED_FILES:
                files[argv[1]][text] += 1
            if argv[0] in S.NATIVE_STOCK:
                continue                       # computed on the simulator's virtual filesystem
            outputs[cmd][text] += 1
    return outputs, files


def _pick(counter: Counter) -> tuple:
    """Most frequent text; ties broken by the text itself, so the result does not depend on run order."""
    best = sorted(counter.items(), key=lambda kv: (-kv[1], kv[0]))[0]
    return best[0], best[1], sum(counter.values()), len(counter)


def rebuild(base: dict, records: List[dict]) -> tuple:
    doc = json.loads(json.dumps(base))
    outputs, files = observations(records)
    changes = {"declared_replaced": [], "lab_changed": [], "added": [], "files_replaced": [], "variants": {}}
    for cmd in sorted(outputs):
        text, n, m, k = _pick(outputs[cmd])
        old = doc["outputs"].get(cmd)
        entry = {"stdout": text + ("\n" if text else ""), "exit": (old or {}).get("exit", 0),
                 "source": f"lab:runner#{n}/{m}"}
        if old is None:
            changes["added"].append(cmd)
        elif old["source"] == "declared":
            changes["declared_replaced"].append(cmd)
        elif old["stdout"] != entry["stdout"]:
            changes["lab_changed"].append(cmd)
        if k > 1:
            changes["variants"][cmd] = k
        doc["outputs"][cmd] = entry
    for path in sorted(files):
        text, n, m, k = _pick(files[path])
        doc["files"][path] = {"data": text + ("\n" if text else ""), "mode": doc["files"][path].get("mode", "0644"),
                              "source": f"lab:runner#{n}/{m}"}
        changes["files_replaced"].append(path)
        if k > 1:
            changes["variants"][f"cat {path}"] = k
    doc["note"] = (base.get("note", "") + " Rebuilt for the fidelity gate (step 1, D-325): lab:runner entries come "
                   "from the persona runner's stock sessions (agent off, no schedule).").strip()
    still = {"outputs": sorted(k for k, v in doc["outputs"].items() if v["source"] == "declared"),
             "files": sorted(k for k, v in doc["files"].items() if v["source"] == "declared")}
    return doc, changes, still


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--runs", nargs="+", required=True, type=Path)
    ap.add_argument("--reports", type=Path, default=S.ROOT / "reports",
                    help="where the OT-09/Phase 13 lab transcripts are (the base of stock_model.json)")
    ap.add_argument("--cowrie", type=Path, default=None)
    ap.add_argument("--out", type=Path, default=LAB_MODEL)
    ap.add_argument("--evidence", type=Path, default=None)
    args = ap.parse_args(argv)
    base = S.build_stock(args.reports.expanduser(), args.cowrie or S.cowrie_source_dir())
    committed = json.loads(S.STOCK_MODEL.read_text())
    if base != committed:
        raise SystemExit("the base rebuild differs from the committed stock_model.json: wrong --reports or Cowrie "
                         "source; nothing written")
    records: List[dict] = []
    runs = []
    for run in args.runs:
        recs = stock_records(run)
        summary = json.loads((Path(run) / "summary.json").read_text())
        runs.append({"run": str(run), "summary_sha256": sha256_bytes((Path(run) / "summary.json").read_bytes()),
                     "plan_sha256": summary.get("plan_sha256"), "sessions": summary.get("sessions"),
                     "sessions_ok": summary.get("sessions_ok"), "mapped": summary.get("mapped"),
                     "stock_sessions_used": len(recs)})
        records.extend(recs)
    if not records:
        raise SystemExit("no completed, mapped stock session in the given runs; nothing written")
    doc, changes, still = rebuild(base, records)
    data = (json.dumps(doc, indent=1, sort_keys=True) + "\n").encode()
    args.out.write_bytes(data)
    evidence = {"version": REBUILD_VERSION, "label": "[LAB] -> [SIM] input", "decision": "D-325",
                "plan_step": "PHASE13C_ACCEPTANCE_PLAN §1 step 1",
                "base": {"file_sha256": sha256_bytes(S.STOCK_MODEL.read_bytes()),
                         "content_sha256": S.StockModel(committed).sha256},
                "rebuilt": {"path": str(args.out.name), "file_sha256": sha256_bytes(data),
                            "content_sha256": S.StockModel(doc).sha256},
                "runs": runs, "sessions_used": len(records),
                "families": dict(sorted(Counter(r["family"] for r in records).items())),
                "changes": {k: v for k, v in changes.items()}, "still_declared": still,
                "code_sha256": {f: sha256_bytes((HERE / f).read_bytes())
                                for f in ("stock_rebuild.py", "sim.py", "personas.py", "persona_runner.py")}}
    if args.evidence:
        args.evidence.write_text(json.dumps(evidence, indent=1, sort_keys=True) + "\n")
    print(json.dumps({"rebuilt": evidence["rebuilt"], "sessions_used": len(records),
                      "declared_replaced": changes["declared_replaced"], "files_replaced": changes["files_replaced"],
                      "added": len(changes["added"]), "lab_changed": changes["lab_changed"],
                      "still_declared": still}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
