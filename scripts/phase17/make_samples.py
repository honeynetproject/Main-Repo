#!/usr/bin/env python3
"""Write sample incident reports (PDF and STIX) from the synthetic test world into a directory (OT-27; D-370) [SIM].

    .venv/bin/python scripts/phase17/make_samples.py --out ~/cdp-phase17-samples

The sessions are the synthetic ones of the Phase 16 test seed, so every datum in the samples carries [SIM], never [LAB]:
one normal session without containment and two contained ones (a failed block with a verified disconnect, and a fully
verified one). Nothing here is lab data. The files are written deterministically; run it twice and the bytes are equal.
"""
from __future__ import annotations

import argparse
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from ai_core.reports.service import report_id_for  # noqa: E402
from tests.phase17_helpers import H, at, copy_world, seed_world, service  # noqa: E402

SAMPLES = (("normal", H.A), ("contained-block-failed", H.C), ("contained-verified", H.E))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args(argv)
    a.out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="cdp-p17-samples-") as tmp:
        base = seed_world(Path(tmp) / "base")
        conn, lookup = copy_world(base, Path(tmp) / "w")
        conn.execute("UPDATE follower_cursors SET updated_at=?", (at(0),))      # the seed stamps the wall clock; fix it
        svc = service(conn, Path(tmp) / "w" / "reports", lookup, data_label="SIM")
        for name, sid in SAMPLES:
            assert svc.generate(sid) is not None, sid
            rid = report_id_for(sid)
            for ext in ("pdf", "stix.json"):
                shutil.copyfile(Path(tmp) / "w" / "reports" / f"{rid}.{ext}", a.out / f"sample-{name}.{ext}")
            print(f"sample-{name}.pdf and .stix.json  (session {sid}, synthetic [SIM])")
        conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
