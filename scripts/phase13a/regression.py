"""Phase 13A regression check under D-150 (run at every milestone and at final verification).

    python3 scripts/phase13a/regression.py [--out DIR] [--baseline DIR] [--skip-venv-ml]

1. Compensating control (D-150): the inputs of the excluded tests are byte-identical to the branch
   base 071a254 (tracked files, by ``git diff``; untracked files limited to the pre-existing ones),
   the model checkpoint SHA-256 is the pinned one, and both virtualenvs' sorted ``pip freeze --all``
   hashes are unchanged.
2. The 13A regression set in ``.venv`` and ``.venv-ml``: every existing test except the D-150
   exclusions, with the data-boundary plugin loaded (a blocked open fails the run).
3. No new regressions (AC-12(e) as amended by D-150): every test that passed in the compliant G0
   baseline (``reports/phase13a/g0_final/g0_junit_*.xml``) still passes, or its replacement in the G3-27
   rename map (``RENAMES``, D-208) passes.

Writes a summary JSON plus raw pytest output and JUnit files under ``--out`` (default: a new
directory under the git-ignored ``reports/phase13a/regression/``). Exit status 0 only if every
check passes. It never edits, skips or re-thresholds a test.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
BASE_COMMIT = "1150b356946dcd321bfdcb255082ed8f5c7365cd"   # D-192 (2026-11-19): re-based from c509b03 to the re-audit fix commit (D-183 before)
MODEL = ROOT / "models/models/RESCUED_checkpoint.pth"
MODEL_SHA256 = "d2087f59d336150ac07d4a10903862a0467d53f56b6699d21d4199a261bb9ee1"     # docs/MODEL_CONTRACT.md
PIP_FREEZE_SHA256 = {".venv": "bf63cbbe15172f771767666043abd676d87ccd152bd2186d6c42e1ff054e2f15",
                     ".venv-ml": "e33cf0a2a7ab18ac5d07ad07877be0767cdfb12c8f4c4dde5a0fc7e04d02c233"}   # D-150, G0
CONTROLLED = ["ai_core", ":(exclude)ai_core/rl_training", "scripts/phase8", "scripts/phase10", "scripts/prefix_gt",
              "tests/fixtures", "tests/conftest.py", ":(glob)tests/*_fakes.py", "phase0_contracts"]
PREEXISTING_UNTRACKED = {"scripts/phase10/test_preregistration.DRAFT.json"}       # present at the base, never read
# G3-27 (D-202, D-208): G0-passing IDs renamed deliberately (D-192); the replacement must pass in their place
_CLOSED = "tests.unit.test_controller_unit::test_closed_unknown_or_unavailable_sessions_fail_closed[{}-statuses2-rejected-{}]"
RENAMES = {"tests.integration.test_router_isolation::test_dashboard_and_safety_guard_are_not_implemented_yet":
           "tests.integration.test_router_isolation::test_dashboard_and_safety_guard_keep_their_boundaries",
           "tests.integration.test_sessions::test_downloads_unknown_not_invented":
           "tests.integration.test_sessions::test_downloads_are_counted_only_from_verified_download_events",
           **{_CLOSED.format(i, "session_status_invalid"): _CLOSED.format(i, "session_contained") for i in (0, 1, 3)}}


def git(*args) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True)


def exclusions() -> list:
    return [l.strip() for l in (HERE / "regression_exclusions.txt").read_text().splitlines()
            if l.strip() and not l.startswith("#")]


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def pip_freeze_sha256(venv: str) -> str:
    out = subprocess.run([str(ROOT / venv / "bin/python"), "-m", "pip", "freeze", "--all"], cwd=ROOT,
                         capture_output=True, text=True, check=True).stdout
    return hashlib.sha256("".join(l + "\n" for l in sorted(out.splitlines())).encode()).hexdigest()


def control(venvs) -> dict:
    diff = git("diff", "--quiet", BASE_COMMIT, "--", *CONTROLLED)
    untracked = set(git("ls-files", "--others", "--exclude-standard", "--", *CONTROLLED).stdout.split())
    out = {"tracked_inputs_identical_to_base": diff.returncode == 0, "base_commit": BASE_COMMIT,
           "unexpected_untracked_inputs": sorted(untracked - PREEXISTING_UNTRACKED),
           "model_sha256_ok": MODEL.is_file() and sha256_file(MODEL) == MODEL_SHA256,
           "pip_freeze": {v: {"sha256": pip_freeze_sha256(v), "expected": PIP_FREEZE_SHA256[v]} for v in venvs}}
    out["ok"] = (out["tracked_inputs_identical_to_base"] and not out["unexpected_untracked_inputs"]
                 and out["model_sha256_ok"] and all(p["sha256"] == p["expected"] for p in out["pip_freeze"].values()))
    return out


def junit_outcomes(path: Path) -> dict:
    out = {}
    for c in ET.parse(path).getroot().iter("testcase"):
        tags = [x.tag for x in c if x.tag in ("failure", "error", "skipped")]
        out[f"{c.get('classname')}::{c.get('name')}"] = tags[0] if tags else "passed"
    return out


def lost_tests(before: dict, now: dict) -> list:
    """G0-passing IDs that pass neither under their own ID nor under their G3-27 replacement."""
    return sorted(k for k, o in before.items() if o == "passed" and now.get(k) != "passed"
                  and now.get(RENAMES.get(k)) != "passed")


def run_suite(venv: str, out_dir: Path) -> dict:
    junit, log = out_dir / f"junit_{venv.strip('.')}.xml", out_dir / f"pytest_{venv.strip('.')}.txt"
    tmp = Path.home() / ".cache" / f"phase13a-regression-{os.getpid()}-{venv.strip('.')}"
    env = {**os.environ, "PYTHONPATH": str(HERE), "TMPDIR": str(tmp)}
    tmp.mkdir(parents=True, exist_ok=True)
    cmd = [str(ROOT / venv / "bin/python"), "-m", "pytest", "-q", "-rfEsxX", "-p", "data_boundary_plugin",
           "-p", "no:cacheprovider", f"--basetemp={tmp / 'bt'}", f"--junitxml={junit}", *exclusions()]
    started = datetime.now(timezone.utc)
    proc = subprocess.run(cmd, cwd=ROOT, env=env, capture_output=True, text=True)
    log.write_text(proc.stdout + proc.stderr)
    shutil.rmtree(tmp, ignore_errors=True)
    outcomes = junit_outcomes(junit) if junit.is_file() else {}
    counts = {k: sum(1 for v in outcomes.values() if v == k) for k in ("passed", "failure", "error", "skipped")}
    blocked = [l for l in proc.stdout.splitlines() if l.startswith("CDP-DATA-BOUNDARY: blocked opens = ")]
    return {"venv": venv, "exit": proc.returncode, "counts": counts, "summary_line": (proc.stdout.strip().splitlines()
            or [""])[-1], "blocked_opens": int(blocked[-1].rsplit("=", 1)[1]) if blocked else None,
            "seconds": round((datetime.now(timezone.utc) - started).total_seconds(), 1),
            "_outcomes": outcomes, "junit": junit.name, "log": log.name}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--baseline", type=Path, default=ROOT / "reports/phase13a/g0_final")
    ap.add_argument("--skip-venv-ml", action="store_true", help="only for quick local checks; never for evidence")
    args = ap.parse_args(argv)
    venvs = [".venv"] + ([] if args.skip_venv_ml else [".venv-ml"])
    out_dir = args.out or ROOT / "reports/phase13a/regression" / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out_dir.mkdir(parents=True, exist_ok=True)
    summary = {"decision": "D-150", "exclusions": exclusions(), "control": control(venvs), "suites": []}
    for v in venvs:
        res = run_suite(v, out_dir)
        base = args.baseline / f"g0_junit_{'venv' if v == '.venv' else 'ml'}.xml"
        if base.is_file():
            before = junit_outcomes(base)
            now = res["_outcomes"]
            lost = lost_tests(before, now)
            res["baseline"] = {"file": str(base.relative_to(ROOT)) if base.is_relative_to(ROOT) else str(base),
                               "baseline_passed": sum(1 for o in before.values() if o == "passed"),
                               "previously_passing_not_passing_now": lost,
                               "renamed_and_passing": {k: v for k, v in RENAMES.items()
                                                       if before.get(k) == "passed" and k not in now
                                                       and now.get(v) == "passed"}}
        else:
            res["baseline"] = None
        res.pop("_outcomes")
        res["ok"] = (res["exit"] == 0 and res["counts"]["failure"] == 0 and res["counts"]["error"] == 0
                     and res["blocked_opens"] == 0 and res["baseline"] is not None
                     and not res["baseline"]["previously_passing_not_passing_now"])
        summary["suites"].append(res)
    summary["ok"] = summary["control"]["ok"] and all(s["ok"] for s in summary["suites"]) and not args.skip_venv_ml
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps(summary, indent=2))
    return 0 if summary["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
