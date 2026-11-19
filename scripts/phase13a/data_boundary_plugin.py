"""Phase 13A data-boundary guard (D-150), loaded into every 13A regression run as a pytest plugin:

    PYTHONPATH=scripts/phase13a python -m pytest -p data_boundary_plugin $(grep -v '^#' scripts/phase13a/regression_exclusions.txt)

It installs an audit hook that refuses (PermissionError) every Python-level ``open()`` of Phase 10
TEST-derived or annotation material in the repository and counts the attempts. A blocked open fails
the test that tried it, and the terminal summary reports the count: any blocked open fails the run.
``stat``/``exists`` are metadata and stay allowed. Readers implemented in C (pyarrow, torch) bypass
audit hooks, so the modules that use them are excluded by ``regression_exclusions.txt`` instead.

The repository root defaults to this file's grandparent; ``CDP_DATA_BOUNDARY_ROOT`` overrides it
(used by the plugin's own test on a synthetic directory).
"""
import os
import sys
from pathlib import Path

REPO = os.path.realpath(os.environ.get("CDP_DATA_BOUNDARY_ROOT") or Path(__file__).resolve().parents[2])
PROHIBITED = tuple(os.path.join(REPO, p) for p in (
    "models/data", "models/prefix_out", "models/models/eval", "models/models/model_evaluation.pkl",
    "data/annotations", "reports/phase10", "reports/phase10_rerun",
    "tests/fixtures/model/reference_samples.jsonl",
    "docs/phases/PHASE10_SEALED_TEST_SESSION_SUMMARY.md", "scripts/phase10/test_preregistration.DRAFT.json"))
HITS = []


def blocked(path: str) -> bool:
    if path in PROHIBITED or any(path.startswith(p + os.sep) for p in PROHIBITED):
        return True
    return path.startswith(REPO + os.sep) and (os.sep + "private" + os.sep) in path[len(REPO):]


def _hook(event, args):
    if event != "open" or not args or isinstance(args[0], int):
        return
    try:
        path = os.path.realpath(os.fsdecode(args[0]))
    except Exception:
        return
    if blocked(path):
        rel = path[len(REPO) + 1:]
        HITS.append(rel)
        raise PermissionError(f"Phase 13A data boundary (D-150): open of {rel} blocked")


sys.addaudithook(_hook)


def pytest_terminal_summary(terminalreporter):
    terminalreporter.write_line(f"CDP-DATA-BOUNDARY: blocked opens = {len(HITS)}")
    for h in sorted(set(HITS)):
        terminalreporter.write_line(f"CDP-DATA-BOUNDARY: blocked {h}")


def pytest_sessionfinish(session, exitstatus):
    if HITS and session.exitstatus == 0:
        session.exitstatus = 1               # a blocked open is never a pass
