"""Phase 13A pre-M6 (D-206): train the §9 diagnostic learners L_p, L_b and L_pb on the 10 final seeds.

    python3 scripts/phase13a/m6_learners.py          # resumable: finished learners are kept

Each learner trains on the M5 E1 configuration of its seed (D-197, D-198: same episodes, router cache, schedules
and 240,000-episode budget). Tables go to the git-ignored `reports/phase13a/m6/learners/`, and `learners.json`
lists their SHA-256 and coverage. They are diagnostic only: never `cdp-qtable`, never deployed.
"""
from __future__ import annotations

import json
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import m5_final as M5  # noqa: E402

OUT = ROOT / "reports/phase13a/m6/learners"


def _job(job):
    import diagnostic_learners as diagnostic
    from ai_core.rl_training.canonical import sha256_file
    kind, seed = job
    path = OUT / f"{kind}-{seed}.json"
    t0 = time.perf_counter()
    if not path.exists():
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(diagnostic.train(M5.e1_config(seed), kind).to_doc(), sort_keys=True))
        tmp.replace(path)
    pol = diagnostic.DiagnosticPolicy(json.loads(path.read_text()))
    return {"kind": kind, "seed": seed, "file": path.name, "sha256": sha256_file(path),
            "elapsed_s": round(time.perf_counter() - t0, 1), **pol.coverage()}


def main() -> int:
    from diagnostic_learners import KINDS
    from run_phase13a import git_info
    OUT.mkdir(parents=True, exist_ok=True)
    res = []
    with ProcessPoolExecutor(max_workers=4) as pool:
        for r in pool.map(_job, [(k, s) for s in M5.SEEDS for k in KINDS]):
            print(r, flush=True)
            res.append(r)
    (OUT / "learners.json").write_text(json.dumps({"git": git_info(), "episodes": M5.EPISODES, "learners": res},
                                                  indent=1) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
