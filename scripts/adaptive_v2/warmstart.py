#!/usr/bin/env python3
"""MC agent v2: warm start for live act-learn from a validated agent-v2 bundle (Revision 3 §8.3; D-321 cap; D-342).

    python3 scripts/adaptive_v2/warmstart.py --bundle artifacts/rl/cdp-adaptive-bundle-v2-20261126-5c786a8782b9 \\
        --out reports/adaptive_v2/warmstart

writes into an empty ``--out``:
* ``qtable.json``: ``cdp-adaptive-qtable-v2`` with the bundle's Q-values, every visit count capped at 20, the update
  counter at 0 (live epsilon starts at 0.2), no applied episodes, journal sequence 0;
* ``config.json``: the matching ``cdp-adaptive-config-v2`` for ``ADAPTIVE_CONFIG`` (live configuration:
  ``AgentConfigMC`` defaults with seed 1);
* ``warmstart.json``: provenance.

Installing them under ``$STATE_DIR/adaptive/`` and switching modes are owner steps. The bundle is refused unless
``bundle_mc.validate_bundle`` passes. [IMPL].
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
from ai_core.adaptive import bundle_mc, store, store_mc  # noqa: E402
from ai_core.adaptive.agent_mc import AdaptiveAgentMC, AgentConfigMC  # noqa: E402
from ai_core.adaptive.config_mc import AdaptiveConfigMC  # noqa: E402

WARMSTART_VERSION = "cdp-mc-v2-warmstart-v1"
VISIT_CAP = 20
LIVE_AGENT = AgentConfigMC(seed=1)


def warm_start(bundle_dir: Path, cap: int = VISIT_CAP) -> tuple:
    if not isinstance(cap, int) or isinstance(cap, bool) or cap < 1:
        raise ValueError("cap must be a positive int")
    sim, manifest = bundle_mc.validate_bundle(Path(bundle_dir))
    live = AdaptiveAgentMC(LIVE_AGENT, q={s: list(v) for s, v in sim.q.items()},
                           n={s: [min(c, cap) for c in v] for s, v in sim.n.items()}, updates=0)
    config = AdaptiveConfigMC(agent=LIVE_AGENT)
    prov = {"version": WARMSTART_VERSION, "visit_cap": cap, "bundle": str(bundle_dir),
            "bundle_manifest_sha256": store.file_sha256(Path(bundle_dir) / bundle_mc.MANIFEST_FILE),
            "bundle_qtable_sha256": manifest["sha256sums"]["qtable.json"], "bundle_updates": manifest["updates"],
            "live_agent_config": LIVE_AGENT.to_dict(), "live_agent_config_sha256": LIVE_AGENT.sha256(),
            "live_config_sha256": config.sha256(), "states": len(live.q),
            "visits_capped": sum(1 for v in sim.n.values() for c in v if c > cap),
            "alpha_at_cap": 1 / (1 + cap) ** LIVE_AGENT.alpha_power}
    return live, config, prov


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--bundle", required=True, type=Path)
    ap.add_argument("--out", required=True, type=Path)
    args = ap.parse_args(argv)
    if args.out.exists() and any(args.out.iterdir()):
        raise SystemExit(f"{args.out} is not empty")
    live, config, prov = warm_start(args.bundle)
    store_mc.save(live, args.out / "qtable.json")
    store.atomic_write(args.out / "config.json", json.dumps(config.to_dict(), indent=1, sort_keys=True).encode() + b"\n")
    prov["qtable_sha256"] = hashlib.sha256((args.out / "qtable.json").read_bytes()).hexdigest()
    store.atomic_write(args.out / "warmstart.json", json.dumps(prov, indent=1, sort_keys=True).encode() + b"\n")
    print(json.dumps({"qtable_sha256": prov["qtable_sha256"], "live_config_sha256": prov["live_config_sha256"]}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
