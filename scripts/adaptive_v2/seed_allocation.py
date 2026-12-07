#!/usr/bin/env python3
"""MC agent v2, Stage 0: the seed allocation of the pre-registration and its overlap check (read-only).

``python3 scripts/adaptive_v2/seed_allocation.py [--write]`` computes, for every range below, the actual persona seeds
(``scripts/phase13c/personas.instances``) and checks that no new range intersects any used range or any other new
range. Positions are per split; the persona seed is a SHA-256 of a split-specific domain, so two splits never share a
seed even at equal positions (checked below as well). Output: ``docs/phases/evidence/mc_v2_seed_allocation.json``.
Standard library only; touches no data.
"""
from __future__ import annotations

import hashlib
import itertools
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "phase13c"))
import personas as P  # noqa: E402

OUT = ROOT / "docs/phases/evidence/mc_v2_seed_allocation.json"

# (label, split, first position, count): ranges already used (burned) by earlier work
USED = [
    ("sim T0 validation", "val", 0, 700), ("sim T1 validation", "val", 0, 280),
    ("sim T1 held-out (one-shot, D-317)", "heldout", 0, 1400), ("sim T1 training, 5 seeds x 30,000", "train", 0, 150000),
    ("live T2 frozen probes", "heldout", 2000, 40), ("live T2 final evaluation", "heldout", 2100, 120),
    ("live T3 action effects", "heldout", 3000, 70), ("live T2 training blocks", "train", 200000, 1500),
    ("audit experiment tuning", "val", 20000, 1400), ("audit experiment policy search", "val", 30000, 1000),
    ("audit experiment fresh in-range", "val", 50000, 1400), ("audit experiment fresh out-of-range", "heldout", 8000, 1400),
    ("audit experiment MC training, 5 seeds", "train", 0, 150000),
]
# the allocation of the MC v2 pre-registration (section 5)
NEW = [("S2 selection (in-range)", "val", 100000, 1000), ("S3a confirmation (in-range)", "val", 110000, 1400),
       ("S3b confirmation (out-of-range, sealed)", "heldout", 120000, 1400),
       ("live frozen probes", "heldout", 4000, 40), ("live A/A (burned after use)", "heldout", 5000, 100),
       ("live pilot (burned after use)", "heldout", 5200, 200), ("live confirmation (sealed, reserved)", "heldout", 6000, 2000),
       ("live training (reserved)", "train", 300000, 100000)]
NEW += [(f"v2 simulator training, seed {k}", "train", 400000 + k * 30000, 30000) for k in range(10)]


def seeds(split: str, start: int, n: int) -> list:
    return [s for _f, s, _j in P.instances(split, n, start)]


def digest(seq) -> str:
    return hashlib.sha256(",".join(map(str, seq)).encode()).hexdigest()


def main(argv=None) -> int:
    write = "--write" in (argv or sys.argv[1:])
    used = {l: (sp, st, n, seeds(sp, st, n)) for l, sp, st, n in USED}
    new = {l: (sp, st, n, seeds(sp, st, n)) for l, sp, st, n in NEW}
    problems = []
    for (a, (_, _, _, x)) in new.items():
        for b, (_, _, _, y) in used.items():
            if set(x) & set(y):
                problems.append(f"new {a!r} overlaps used {b!r}")
    for (a, (_, _, _, x)), (b, (_, _, _, y)) in itertools.combinations(new.items(), 2):
        if set(x) & set(y):
            problems.append(f"new {a!r} overlaps new {b!r}")
    # same positions in two splits (S3a / S3b were equal in Revision 3) never share a persona seed
    same_pos = len(set(seeds("val", 110000, 1400)) & set(seeds("heldout", 110000, 1400)))
    doc = {"version": "cdp-mc-v2-seed-allocation-v1", "personas_library_sha256": P.library_sha256(),
           "used": [{"label": l, "split": sp, "first": st, "count": n, "seeds_sha256": digest(s)}
                    for l, (sp, st, n, s) in used.items()],
           "new": [{"label": l, "split": sp, "first": st, "count": n, "last": st + n - 1, "seeds_sha256": digest(s)}
                   for l, (sp, st, n, s) in new.items()],
           "overlaps": problems, "val_and_heldout_share_no_seed_at_equal_positions": same_pos == 0, "ok": not problems}
    text = json.dumps(doc, indent=1, sort_keys=True) + "\n"
    if write:
        OUT.write_text(text)
    print(json.dumps({"ok": doc["ok"], "overlaps": problems, "ranges": len(NEW), "used_ranges": len(USED)}))
    return 0 if doc["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
