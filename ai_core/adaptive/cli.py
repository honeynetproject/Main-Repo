"""Phase 11 v2: operator commands for the adaptive agent's table (RL_ADAPTIVE_AGENT §6).

    python -m ai_core.adaptive.cli [--state-dir DIR] status
    python -m ai_core.adaptive.cli [--state-dir DIR] checkpoints
    python -m ai_core.adaptive.cli [--state-dir DIR] rollback --to <checkpoint file name>
    python -m ai_core.adaptive.cli validate-bundle <bundle dir>
    python -m ai_core.adaptive.cli [--state-dir DIR] export --out <dir> [--from <checkpoint>]
                                   --commit C --persona-set P --seeds S --episodes N
    python -m ai_core.adaptive.cli probe-table --prefer <action 1..8> --out <new file>

``probe-table`` (Phase 15 v2, OT-11, D-285) writes a hand-made table for the act-frozen lab check, never a learned
one: Q = 1 for the preferred action and 0.5 for No-op in every state, so the greedy choice is that action wherever
P(s) holds it and No-op otherwise. It refuses to overwrite a file.

``--state-dir`` defaults to ``$STATE_DIR`` (else ``data/app/state``); the files live in its ``adaptive/``
subdirectory. Everything is read-only except ``rollback`` (which refuses while ai-core holds the writer lock) and
``export`` (which writes only into an empty ``--out``) and ``probe-table`` (a new file only). Output is JSON; exit status 0 on success, 1 on failure.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import store
from .actions import N_ACTIONS
from .agent import AdaptiveAgent
from .state import N_STATES


def _status(adir: Path) -> dict:
    live = adir / store.TABLE_FILE
    if not live.is_file():
        return {"table": str(live), "exists": False}
    a = store.load(live)
    return {"table": str(live), "exists": True, "file_sha256": store.file_sha256(live), "versions": store.VERSIONS,
            "config_sha256": a.config.sha256(), "updates": a.updates, "epsilon": a.epsilon(),
            "states_reached": len(a.q), "visits": sum(map(sum, a.n.values()))}


def _probe(action: int, out: Path) -> dict:
    if not 1 <= action < N_ACTIONS:
        raise store.StoreError(f"--prefer must be a profile action 1..{N_ACTIONS - 1}")
    if out.exists():
        raise store.StoreError(f"{out} exists")
    row = [1.0 if a == action else 0.5 if a == 0 else 0.0 for a in range(N_ACTIONS)]
    agent = AdaptiveAgent(q={s: list(row) for s in range(N_STATES)}, n={s: [0] * N_ACTIONS for s in range(N_STATES)})
    doc = store.save(agent, out)
    return {"path": str(out), "prefer": action, "file_sha256": store.file_sha256(out),
            "payload_sha256": doc["payload_sha256"]}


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
    pt = sub.add_parser("probe-table")
    pt.add_argument("--prefer", type=int, required=True)
    pt.add_argument("--out", type=Path, required=True)
    args = ap.parse_args(argv)
    adir = args.state_dir / "adaptive" if args.state_dir else store.adaptive_dir()
    try:
        if args.cmd == "status":
            out = _status(adir)
        elif args.cmd == "checkpoints":
            out = {"checkpoints": store.list_checkpoints(adir)}
        elif args.cmd == "rollback":
            out = {"rolled_back": store.rollback(adir, args.to)}
        elif args.cmd == "probe-table":
            out = {"probe_table": _probe(args.prefer, args.out)}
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
