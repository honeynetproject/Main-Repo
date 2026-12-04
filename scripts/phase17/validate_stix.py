#!/usr/bin/env python3
"""Check STIX bundles with the project check and, when installed, the official OASIS validator (OT-27; D-370).

    python3 scripts/phase17/validate_stix.py [--dir reports/generated] [--out result.json] [--require-official]

The official validator is the ``stix2-validator`` package (a download the owner approves and installs in a scratch
virtual environment, see docs/OWNER_TASKS.md OT-27). Without it only the project check runs and the exit status is 2
when ``--require-official`` is given. Output: one line per bundle; ``--out`` writes the same as JSON.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from ai_core.reports import stix  # noqa: E402


def official(path: Path):
    """(available, ok, messages) from stix2-validator for STIX 2.1."""
    try:
        import stix2validator
    except ImportError:
        return False, None, ["stix2-validator is not installed"]
    options = stix2validator.ValidationOptions(version="2.1")
    result = stix2validator.validate_file(str(path), options)
    msgs = [str(e) for e in getattr(result, "errors", [])]
    for obj in getattr(result, "object_results", []) or []:
        msgs += [f"{getattr(obj, 'object_id', '')}: {e}" for e in getattr(obj, "errors", [])]
    return True, bool(result.is_valid), msgs


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--dir", type=Path, default=ROOT / "reports/generated")
    ap.add_argument("--out", type=Path)
    ap.add_argument("--require-official", action="store_true")
    a = ap.parse_args(argv)
    out, bad, missing = {}, 0, False
    files = sorted(a.dir.glob("*.stix.json"))
    if not files:                                   # nothing to validate is a failure, never a pass
        print(f"no *.stix.json file in {a.dir}: nothing was validated")
        return 1
    for p in files:
        problems = stix.validate_bundle(json.loads(p.read_text()))
        have, ok, msgs = official(p)
        missing |= not have
        out[p.name] = {"project_check": "pass" if not problems else "fail", "project_problems": problems,
                       "official": "not installed" if not have else ("pass" if ok else "fail"), "official_messages": msgs}
        bad += bool(problems) or ok is False
        print(f"{p.name}  project: {out[p.name]['project_check']}  official: {out[p.name]['official']}")
    if a.out:
        a.out.write_text(json.dumps(out, indent=1, sort_keys=True) + "\n")
    print(f"{len(out)} bundles, {bad} failing")
    return 1 if bad else (2 if missing and a.require_official else 0)


if __name__ == "__main__":
    sys.exit(main())
