"""Phase 11 v2: operator commands for the adaptive agent's table (RL_ADAPTIVE_AGENT §6).

    python -m ai_core.adaptive.cli [--state-dir DIR] status
    python -m ai_core.adaptive.cli [--state-dir DIR] checkpoints
    python -m ai_core.adaptive.cli [--state-dir DIR] rollback --to <checkpoint file name>
    python -m ai_core.adaptive.cli validate-bundle <bundle dir>
    python -m ai_core.adaptive.cli [--state-dir DIR] export --out <dir> [--from <checkpoint>]
                                   --commit C --persona-set P --seeds S --episodes N

``--state-dir`` defaults to ``$STATE_DIR`` (else ``data/app/state``); the files live in its ``adaptive/``
subdirectory. Everything is read-only except ``rollback`` (which refuses while ai-core holds the writer lock) and
``export`` (which writes only into an empty ``--out``). Output is JSON; exit status 0 on success, 1 on failure.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import store


def _status(adir: Path) -> dict:
    live = adir / store.TABLE_FILE
    if not live.is_file():
        return {"table": str(live), "exists": False}
    a = store.load(live)
    return {"table": str(live), "exists": True, "file_sha256": store.file_sha256(live), "versions": store.VERSIONS,
            "config_sha256": a.config.sha256(), "updates": a.updates, "epsilon": a.epsilon(),
            "states_reached": len(a.q), "visits": sum(map(sum, a.n.values()))}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m ai_core.adaptive.cli", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--state-dir", type=Path)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    sub.add_parser("checkpoints")
    rb = sub.add_parser("rollback")
    rb.add_argument("--to", required=True)
    vb = sub.add_parser("validate-bundle")
    vb.add_argument("bundle", type=Path)
    ex = sub.add_parser("export")
    ex.add_argument("--out", type=Path, required=True)
    ex.add_argument("--from", dest="source")
    for k in ("commit", "persona-set", "seeds"):
        ex.add_argument(f"--{k}", required=True)
    ex.add_argument("--episodes", type=int, required=True)
    args = ap.parse_args(argv)
    adir = args.state_dir / "adaptive" if args.state_dir else store.adaptive_dir()
    try:
        if args.cmd == "status":
            out = _status(adir)
        elif args.cmd == "checkpoints":
            out = {"checkpoints": store.list_checkpoints(adir)}
        elif args.cmd == "rollback":
            out = {"rolled_back": store.rollback(adir, args.to)}
        elif args.cmd == "validate-bundle":
            agent, manifest = store.validate_bundle(args.bundle)
            out = {"valid": True, "manifest": manifest, "states": len(agent.q)}
        else:
            src = adir / "checkpoints" / args.source if args.source else adir / store.TABLE_FILE
            out = {"exported": store.export_bundle(src, args.out, {
                "commit": args.commit, "persona_set": args.persona_set, "seeds": args.seeds,
                "episodes": args.episodes})}
    except (store.StoreError, OSError) as e:
        print(json.dumps({"ok": False, "error": f"{type(e).__name__}: {e}"}))
        return 1
    print(json.dumps({"ok": True, **out}, indent=1, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
