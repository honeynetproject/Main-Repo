"""D-227 regression entry point for the v2 work (Phases 11-15 v2). Run it at every milestone and before a commit:

    python3 scripts/regression_v2.py [--out DIR] [--venv-root DIR] [--skip-venv-ml]

1. Byte-identity control (D-227): the inputs of the D-150-excluded tests are identical to the v2 base 3d2ec71
   (tracked files by ``git diff``; no unexpected untracked file in those paths), and the model checkpoint has the
   pinned SHA-256 (docs/MODEL_CONTRACT.md).
2. Both virtualenvs in the D-150 form: ``PYTHONPATH=scripts/phase13a``, ``-p data_boundary_plugin``,
   ``-p no:cacheprovider`` and the 14 exclusions of ``scripts/phase13a/regression_exclusions.txt``. TMPDIR and
   ``--basetemp`` live under ``~/.cache`` and are removed afterwards (``/tmp`` is a small tmpfs).

Writes ``summary.json`` (the JUnit counts per venv and the control) plus each venv's JUnit XML and raw pytest output
under ``--out`` (default: a new directory under the git-ignored ``reports/regression_v2/``). Exit status 0 only if the
control passes and every suite has no failure, no error and no blocked open. ``--venv-root`` names the checkout
that holds ``.venv``/``.venv-ml`` (a git worktree has none of its own). ``scripts/phase13a/regression.py`` stays the
unchanged historical 13A tool; its helpers are reused here by import.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/phase13a"))
from regression import MODEL_SHA256, exclusions, junit_outcomes, sha256_file  # noqa: E402  (frozen 13A helpers)

BASE_COMMIT = "3d2ec71e44102d676a149c92ea5896de75a2cdd8"   # D-227: the reconstruction commit, base of the v2 work
CONTROLLED = ("ai_core/classifier", "ai_core/sessions/fullsession.py", "scripts/phase8", "scripts/phase10",
              "scripts/prefix_gt", "tests/fixtures/model", "tests/conftest.py")
PREEXISTING_UNTRACKED = frozenset({"scripts/phase10/test_preregistration.DRAFT.json"})   # owner-local, never read
MODEL_REL = "models/models/RESCUED_checkpoint.pth"
VENVS = (".venv", ".venv-ml")


def git(root: Path, *args) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True)


def control(root: Path = ROOT, base: str = BASE_COMMIT, model_sha256: str = MODEL_SHA256) -> dict:
    diff = git(root, "diff", "--quiet", base, "--", *CONTROLLED)
    untracked = set(git(root, "ls-files", "--others", "--exclude-standard", "--", *CONTROLLED).stdout.split())
    model = root / MODEL_REL
    out = {"decision": "D-227", "base_commit": base, "paths": list(CONTROLLED),
           "tracked_inputs_identical_to_base": diff.returncode == 0,
           "unexpected_untracked_inputs": sorted(untracked - PREEXISTING_UNTRACKED),
           "model_sha256_ok": model.is_file() and sha256_file(model) == model_sha256}
    out["ok"] = (out["tracked_inputs_identical_to_base"] and not out["unexpected_untracked_inputs"]
                 and out["model_sha256_ok"])
    return out


def pytest_command(python: Path, junit: Path, basetemp: Path) -> list:
    return [str(python), "-m", "pytest", "-q", "-rfEsxX", "-p", "data_boundary_plugin", "-p", "no:cacheprovider",
            f"--basetemp={basetemp}", f"--junitxml={junit}", *exclusions()]


def blocked_opens(stdout: str):
    hits = [l for l in stdout.splitlines() if l.startswith("CDP-DATA-BOUNDARY: blocked opens = ")]
    return int(hits[-1].rsplit("=", 1)[1]) if hits else None


def suite_ok(res: dict) -> bool:
    c = res["counts"]
    return res["exit"] == 0 and c["passed"] > 0 and c["failure"] == 0 and c["error"] == 0 and res["blocked_opens"] == 0


def run_suite(venv: str, venv_root: Path, out_dir: Path) -> dict:
    tag = venv.strip(".")
    junit, log = out_dir / f"junit_{tag}.xml", out_dir / f"pytest_{tag}.txt"
    tmp = Path.home() / ".cache" / f"regression-v2-{os.getpid()}-{tag}"
    tmp.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, "PYTHONPATH": str(ROOT / "scripts/phase13a"), "TMPDIR": str(tmp)}
    started = datetime.now(timezone.utc)
    try:
        proc = subprocess.run(pytest_command(venv_root / venv / "bin/python", junit, tmp / "bt"), cwd=ROOT, env=env,
                              capture_output=True, text=True)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    log.write_text(proc.stdout + proc.stderr)
    outcomes = junit_outcomes(junit) if junit.is_file() else {}
    res = {"venv": venv, "exit": proc.returncode,
           "counts": {k: sum(1 for v in outcomes.values() if v == k) for k in ("passed", "failure", "error", "skipped")},
           "summary_line": (proc.stdout.strip().splitlines() or [""])[-1], "blocked_opens": blocked_opens(proc.stdout),
           "seconds": round((datetime.now(timezone.utc) - started).total_seconds(), 1),
           "not_passing": sorted(k for k, v in outcomes.items() if v in ("failure", "error")),
           "junit": junit.name, "log": log.name}
    res["ok"] = suite_ok(res)
    return res


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--venv-root", type=Path, default=ROOT)
    ap.add_argument("--skip-venv-ml", action="store_true", help="only for quick local checks; never for evidence")
    args = ap.parse_args(argv)
    venvs = VENVS[:1] if args.skip_venv_ml else VENVS
    out_dir = args.out or ROOT / "reports/regression_v2" / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out_dir.mkdir(parents=True, exist_ok=True)
    summary = {"decisions": ["D-150", "D-227"], "exclusions": exclusions(), "control": control(),
               "suites": [run_suite(v, args.venv_root, out_dir) for v in venvs]}
    summary["ok"] = summary["control"]["ok"] and all(s["ok"] for s in summary["suites"]) and not args.skip_venv_ml
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps(summary, indent=2))
    return 0 if summary["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
