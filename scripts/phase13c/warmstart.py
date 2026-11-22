#!/usr/bin/env python3
"""Phase 13C warm start for live act-learn (PHASE13C_ACCEPTANCE_PLAN §7.1-§7.2; owner decision D-321).

The live table starts from the candidate bundle's Q-values with every visit count capped at 20 (so the visit-count
step size alpha = 1/(1+N)^0.8 starts near 0.09 instead of near zero), under the live configuration of the plan:
gamma 0.9, visit alpha power 0.8, epsilon = max(0.05, 0.2 * 0.999^updates), seed 1, and the update counter at 0 so
live epsilon starts at 0.2.

    python3 scripts/phase13c/warmstart.py --bundle artifacts/rl/cdp-adaptive-bundle-v1-20261122-46792148dfd5 \\
        --out reports/phase13c/warmstart

writes ``qtable.json`` (``cdp-adaptive-qtable-v1``, atomic) and ``warmstart.json`` (provenance) into an empty
``--out``. Installing the table as ``$STATE_DIR/adaptive/qtable.json`` for T2 is a live step (session 6). The bundle
is refused unless ``validate_bundle`` passes (versions, hashes, configuration).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from ai_core.adaptive import store  # noqa: E402
from ai_core.adaptive.agent import AdaptiveAgent, AgentConfig  # noqa: E402

WARMSTART_VERSION = "cdp-13c-warmstart-v1"
VISIT_CAP = 20                                              # D-321
LIVE_CONFIG = AgentConfig(seed=1)                           # plan §7.2: the AgentConfig defaults with seed 1
LIVE_CONFIG_SHA256 = "2f2368680b09d62123abef786dd988e2609f632de6df0635a1bbf30d113e3251"
PLAN_SHA256 = "53e6688ebac3131705ded31046ce3b8866eebf6539e02639ed16cc9da794bd1a"     # approved at OT-14 (D-321)


def warm_start(bundle_dir: Path, cap: int = VISIT_CAP) -> tuple:
    """(live agent, provenance) from a validated bundle."""
    if LIVE_CONFIG.sha256() != LIVE_CONFIG_SHA256:
        raise SystemExit("the live configuration differs from the one approved at OT-14 (D-321)")
    if not isinstance(cap, int) or isinstance(cap, bool) or cap < 1:
        raise ValueError("cap must be a positive int")
    sim_agent, manifest = store.validate_bundle(Path(bundle_dir))
    q = {s: list(v) for s, v in sim_agent.q.items()}
    n = {s: [min(c, cap) for c in v] for s, v in sim_agent.n.items()}
    live = AdaptiveAgent(LIVE_CONFIG, q=q, n=n, updates=0)
    prov = {"version": WARMSTART_VERSION, "decision": "D-321", "plan_sha256": PLAN_SHA256, "visit_cap": cap,
            "bundle": str(bundle_dir), "bundle_manifest_sha256": store.file_sha256(Path(bundle_dir) / "manifest.json"),
            "bundle_qtable_sha256": manifest["sha256sums"]["qtable.json"],
            "bundle_config_sha256": manifest["config_sha256"], "bundle_updates": manifest["updates"],
            "live_config": LIVE_CONFIG.to_dict(), "live_config_sha256": LIVE_CONFIG_SHA256,
            "states": len(q), "visits_capped": sum(1 for v in sim_agent.n.values() for c in v if c > cap)}
    return live, prov


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--bundle", required=True, type=Path)
    ap.add_argument("--out", required=True, type=Path)
    args = ap.parse_args(argv)
    if args.out.exists() and any(args.out.iterdir()):
        raise SystemExit(f"{args.out} is not empty")
    args.out.mkdir(parents=True, exist_ok=True)
    live, prov = warm_start(args.bundle)
    store.save(live, args.out / "qtable.json")
    prov["qtable_sha256"] = store.file_sha256(args.out / "qtable.json")
    data = json.dumps(prov, indent=1, sort_keys=True).encode() + b"\n"
    store.atomic_write(args.out / "warmstart.json", data)
    print(json.dumps({k: prov[k] for k in ("qtable_sha256", "live_config_sha256", "states", "visits_capped")}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
