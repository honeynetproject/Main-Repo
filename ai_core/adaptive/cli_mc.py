"""Agent v2: operator commands for the live table and its journal (D-342).

    python -m ai_core.adaptive.cli_mc [--state-dir DIR | --adaptive-dir DIR] status
    python -m ai_core.adaptive.cli_mc [--state-dir DIR] checkpoints
    python -m ai_core.adaptive.cli_mc [--state-dir DIR] journal --db <platform.sqlite3>
    python -m ai_core.adaptive.cli_mc [--state-dir DIR] rollback --to <checkpoint file name> --db <platform.sqlite3>
    python -m ai_core.adaptive.cli_mc validate-bundle <bundle dir>
    python -m ai_core.adaptive.cli_mc probe-table --prefer <action 1..8> --out <new file>

``probe-table`` writes a hand-made agent-v2 table for an act-frozen lab check, never a learned one (as the v1
``cli probe-table``, D-285): Q = 1 for the preferred action and 0.5 for No-op in every state, so the greedy choice is
that action wherever P(s) holds it and No-op otherwise. It refuses to overwrite a file.

``rollback`` is also how a journal conflict is resolved: it marks every journal row after the checkpoint (and every
CONFLICT row) ROLLED_BACK, records the rollback, then replaces the table; it takes the writer lock, so it refuses
while ai-core runs, and running it again completes an interrupted rollback. Everything else is read-only. Output is
JSON; exit status 0 on success, 1 on failure.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from ai_core.persistence import connect

from . import bundle_mc, journal_mc, store, store_mc
from .actions import N_ACTIONS
from .agent_mc import AdaptiveAgentMC
from .state import N_STATES


def _status(adir: Path) -> dict:
    live = adir / store.TABLE_FILE
    if not live.is_file():
        return {"table": str(live), "exists": False}
    a, applied, seq = store_mc.load(live)
    return {"table": str(live), "exists": True, "file_sha256": store.file_sha256(live), "versions": store_mc.VERSIONS,
            "config_sha256": a.config.sha256(), "updates": a.updates, "epsilon": a.epsilon(),
            "states_reached": len(a.q), "applied_episodes": len(applied), "journal_seq": seq}


def _checkpoints(adir: Path) -> list:
    out = []
    for p in sorted((adir / "checkpoints").glob("*.json")):
        try:
            a, applied, seq = store_mc.load(p)
            out.append({"name": p.name, "ok": True, "updates": a.updates, "journal_seq": seq,
                        "file_sha256": store.file_sha256(p)})
        except (store.StoreError, OSError) as e:
            out.append({"name": p.name, "ok": False, "error": str(e)})
    return out


def _journal(db: Path) -> dict:
    conn = connect(db)
    try:
        counts = {r[0]: r[1] for r in conn.execute("SELECT status, COUNT(*) FROM adaptive_update_journal GROUP BY status")}
        last = conn.execute("SELECT MAX(journal_seq) FROM adaptive_update_journal").fetchone()[0]
        return {"counts": counts, "last_journal_seq": last}
    finally:
        conn.close()


def _probe_table(prefer: int, out: Path) -> dict:
    if not 1 <= prefer < N_ACTIONS:
        raise ValueError("--prefer must be an action ID 1..8")
    if Path(out).exists():
        raise store.StoreError(f"{out} exists; the probe table is always a new file")
    row = [1.0 if a == prefer else 0.5 if a == 0 else 0.0 for a in range(N_ACTIONS)]
    agent = AdaptiveAgentMC(q={s: list(row) for s in range(N_STATES)}, n={s: [0] * N_ACTIONS for s in range(N_STATES)})
    store_mc.save(agent, Path(out))
    return {"probe_table": str(out), "prefer": prefer, "file_sha256": store.file_sha256(Path(out))}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--state-dir", type=Path, default=None)
    ap.add_argument("--adaptive-dir", type=Path, default=None,
                    help="the table's directory when it is not <state dir>/adaptive (e.g. /app/state/adaptive/v2)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    sub.add_parser("checkpoints")
    sub.add_parser("journal").add_argument("--db", type=Path, required=True)
    rb = sub.add_parser("rollback")
    rb.add_argument("--to", required=True)
    rb.add_argument("--db", type=Path, required=True)
    sub.add_parser("validate-bundle").add_argument("bundle", type=Path)
    pt = sub.add_parser("probe-table")
    pt.add_argument("--prefer", type=int, required=True)
    pt.add_argument("--out", type=Path, required=True)
    args = ap.parse_args(argv)
    adir = args.adaptive_dir or ((args.state_dir / "adaptive") if args.state_dir else store.adaptive_dir())
    try:
        if args.cmd == "status":
            out = _status(adir)
        elif args.cmd == "checkpoints":
            out = _checkpoints(adir)
        elif args.cmd == "journal":
            out = _journal(args.db)
        elif args.cmd == "rollback":
            conn = connect(args.db)
            try:
                out = journal_mc.rollback(conn, adir, args.to)
            finally:
                conn.close()
        elif args.cmd == "probe-table":
            out = _probe_table(args.prefer, args.out)
        else:
            _agent, m = bundle_mc.validate_bundle(args.bundle)
            out = {"ok": True, "versions": m["versions"], "updates": m["updates"],
                   "qtable_sha256": m["sha256sums"]["qtable.json"]}
    except (store.StoreError, OSError, ValueError) as e:
        print(json.dumps({"ok": False, "error": str(e)}))
        return 1
    print(json.dumps(out, indent=1, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
