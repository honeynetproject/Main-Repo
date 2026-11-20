"""Phase 13A E2 (spec §10.5, D-206): evaluation-only replay of the 31 closed lab sessions (906 commands).

    .venv/bin/python scripts/phase13a/e2_replay.py      # torch-free, so the router runs on its rules fallback

**Inputs.** The raw Cowrie logs are copied to a temporary directory and replayed into a temporary SQLite database.
The live database is never opened. The script stops if the closed sessions are not exactly 31 with 906 commands.

**Snapshots.** One snapshot per non-empty command (the session's `command_count`). The observation is built from the session's first k commands, as
E1 builds it:
- the cadence is `every_snapshot`;
- classification comes from the `rules` router (`model_runtime_missing`), the primary mode;
- the session memory is carried from one snapshot to the next.

Each of the ten M5 policy tables then decides.

**Reported:**
- item 1: the state distribution and the share of snapshots in states covered by training;
- item 2: deployed actions, unsupported actions (must be 0), fallback use, and determinism (two passes equal).

Item 3 (V5) is the M3 evidence. Only counts and state IDs leave this script. These are not attacker sessions, and
nothing here is a reward or performance claim.
"""
from __future__ import annotations

import importlib.util
import json
import shutil
import sys
import tempfile
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import data_boundary_plugin  # noqa: E402,F401  - installs the D-150 open() guard for this process

LOG_DIR = ROOT / "data/cowrie/var/log/cowrie"
TABLES = ROOT / "reports/phase13a/m5/policy_tables"
EXPECTED = {"sessions": 31, "commands": 906}                 # spec §10.5


def snapshot_states(conn) -> dict:
    """session_id -> state IDs of its command snapshots (closed sessions only)."""
    from ai_core.classifier import ClassificationMetadata, ClassifierRouter
    from ai_core.observations.builder import ObservationBuilder, SessionMemory
    from ai_core.sessions.fullsession import RULE_ID, build_full_session
    from ai_core.sessions.manager import get_commands, get_session
    router = ClassifierRouter()
    ids = iter(range(10 ** 9))
    builder = ObservationBuilder(id_factory=lambda: f"00000000-0000-4000-8000-{next(ids):012d}",
                                 clock=lambda: "2026-11-20T00:00:00.000000Z")
    out = {}
    for (sid,) in conn.execute("SELECT session_id FROM sessions WHERE status = 'closed' "
                               "ORDER BY started_at_utc, session_id"):
        s, memory, states = get_session(conn, sid), SessionMemory(), []
        cmds = [c for c in get_commands(conn, sid) if not c["is_empty"]]      # what the session's count counts
        if len(cmds) != s["command_count"]:
            raise SystemExit(f"command rows differ from the session's command_count in {sid}")
        texts = [c["command_text"] for c in cmds]
        for k in range(1, len(cmds) + 1):
            row = {"session_id": sid, "command_count": k, "full_session": build_full_session(texts[:k]),
                   "full_session_rule": RULE_ID, "started_at_utc": s["started_at_utc"],
                   "last_activity_at_utc": cmds[k - 1]["timestamp_utc"]}
            res = router.classify(sid, row["full_session"],
                                  ClassificationMetadata.from_session(row, None if k == 1 else 1)).to_dict()
            build = builder.build(row, res, memory)
            memory = build.memory
            states.append(build.state_id)
        out[sid] = states
    return out


def replay() -> dict:
    from ai_core.normalizer.follower import LogFollower
    from ai_core.persistence import connect, init_schema
    with tempfile.TemporaryDirectory() as tmp:
        conn = connect(Path(tmp) / "e2.sqlite3")
        init_schema(conn)
        for f in sorted(LOG_DIR.glob("cowrie.json*"), key=lambda f: (f.name == "cowrie.json", f.name)):  # oldest first
            shutil.copy(f, Path(tmp) / f.name)
            LogFollower(conn, Path(tmp) / f.name).replay()
        states = snapshot_states(conn)
        conn.close()
    return states


def main() -> int:
    from ai_core.rl_training.canonical import sha256_file
    from ai_core.rl_training.policy_table import fallback_action
    from ai_core.rl_training.support import SUPPORTED_ACTIONS
    from run_phase13a import EVIDENCE, git_info
    if importlib.util.find_spec("torch") is not None:
        raise SystemExit("run in the torch-free .venv: E2 uses the primary `rules` mode (model_runtime_missing)")
    first, second = replay(), replay()
    found = {"sessions": len(first), "commands": sum(map(len, first.values()))}
    if found != EXPECTED:
        raise SystemExit(f"closed lab sessions {found} differ from spec §10.5 {EXPECTED}; stopping (nothing written)")
    snaps = [s for v in first.values() for s in v]
    tables = {p.stem: json.loads(p.read_text()) for p in sorted(TABLES.glob("*.json"))}
    learned = {seed: {i for i, e in enumerate(t["entries"]) if e["source"] == "learned"} for seed, t in tables.items()}
    audit = {}
    for seed, t in tables.items():
        acts = [t["entries"][s]["action_id"] for s in snaps]
        audit[seed] = {"policy_table_sha256": sha256_file(TABLES / f"{seed}.json"),
                       "actions": dict(sorted(Counter(map(str, acts)).items())),
                       "unsupported": sum(a not in SUPPORTED_ACTIONS for a in acts),
                       "fallback_share": sum(t["entries"][s]["source"] == "fallback" for s in snaps) / len(snaps),
                       "fallback_actions_match_cdp_fallback_v1": all(
                           t["entries"][s]["action_id"] == fallback_action(s) for s in snaps
                           if t["entries"][s]["source"] == "fallback")}
    data = {"phase": "13A", "item": "E2 lab replay audit (spec §10.5; D-206)", "git": git_info(),
            "note": "Owner-run lab traffic, not attackers; evaluation-only; no reward or performance claim.",
            "sessions": found["sessions"], "command_snapshots": found["commands"],
            "sessions_without_commands": sum(not v for v in first.values()),
            "state_distribution": dict(sorted(Counter(map(str, snaps)).items(), key=lambda kv: -kv[1])),
            "covered_share_by_seed": {seed: sum(s in learned[seed] for s in snaps) / len(snaps) for seed in tables},
            "decision_audit": audit, "deterministic": first == second}
    data["checks"] = {"unsupported_zero": all(a["unsupported"] == 0 for a in audit.values()),
                      "deterministic": data["deterministic"], "ten_tables": len(tables) == 10,
                      "fallback_is_cdp_fallback_v1": all(a["fallback_actions_match_cdp_fallback_v1"]
                                                         for a in audit.values())}
    (EVIDENCE / "phase13a_e2.json").write_text(json.dumps(data, indent=2) + "\n")
    print(json.dumps({**data["checks"], "covered_share_by_seed": data["covered_share_by_seed"]}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
