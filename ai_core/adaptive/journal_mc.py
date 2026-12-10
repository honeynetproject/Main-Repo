"""Agent v2 live: exactly-once table updates with a write-ahead journal, start-up reconciliation, checkpoints and
rollback (Revision 3 §7.4; D-342). Standard library plus ``ai_core.persistence``.

The table file and SQLite are separate stores. One terminal event applies one planned episode in four steps:

1. the plan is pure (``AdaptiveAgentMC.plan_episode``), computed from the table as it is;
2. **T1**: the journal row is inserted ``PREPARED`` with the table's payload SHA-256 before the update, the absolute
   post-values (``deltas_json``) and everything step 4 writes (``payload_json``);
3. the post-values are applied in memory and the table is saved atomically, carrying the episode ID in
   ``applied_episodes`` and the journal sequence number;
4. **T2**: the row becomes ``COMMITTED`` and the ledger, the transitions, the episode's last step row and the removal
   of the session's snapshot are written, in one transaction, from ``payload_json`` only.

``reconcile`` runs before anything else at start: a ``PREPARED`` row whose episode is in the table only needs T2
(order A); one whose episode is absent while the table still has the pre-update SHA-256 is re-applied from its
absolute values, saved and finished (order B); anything else becomes ``CONFLICT``. A ``COMMITTED`` episode missing
from the table, a rolled-back episode still in it, or any ``CONFLICT`` row refuses learning (``JournalConflict``); the
service then runs as shadow until the owner rolls back to a checkpoint. ``rollback`` marks the journal rows after the
checkpoint ``ROLLED_BACK`` (and ``CONFLICT`` rows), records the rollback, then writes the table; if it stops halfway,
reconciliation detects it and running it again completes it.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional

from ai_core.persistence.db import transaction

from . import store_mc
from .agent_mc import AdaptiveAgentMC, EpisodePlan
from .store import StoreError, WriterLock, _encode, _read, atomic_write, file_sha256

TAIL = store_mc.APPLIED_TAIL


class JournalConflict(RuntimeError):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


@dataclass
class TableState:
    """The live agent-v2 table and its exactly-once fields, as saved in ``path``."""
    agent: AdaptiveAgentMC
    path: Optional[Path]
    applied: List[str] = field(default_factory=list)
    journal_seq: int = 0

    @classmethod
    def load(cls, path: Path, **kw) -> "TableState":
        agent, applied, seq = store_mc.load(path, **kw)
        return cls(agent, Path(path), list(applied), seq)

    def document(self) -> dict:
        return store_mc.to_document(self.agent, self.applied, self.journal_seq)

    def payload_sha256(self) -> str:
        return self.document()["payload_sha256"]

    def save(self) -> dict:
        return store_mc.save(self.agent, self.path, self.applied, self.journal_seq)

    def _set(self, deltas: dict, episode_id: str, seq: int) -> None:
        for s, (q, n) in deltas["post"].items():
            self.agent.q[int(s)], self.agent.n[int(s)] = [float(v) for v in q], list(n)
        self.agent.updates = deltas["updates_after"]
        self.applied = (self.applied + [episode_id])[-TAIL:]
        self.journal_seq = seq


def deltas_of(plan: EpisodePlan) -> dict:
    return {"post": {str(s): [list(q), list(n)] for s, (q, n) in sorted(plan.post.items())},
            "updates_before": plan.updates_before, "updates_after": plan.updates_after}


# ---- T1 and T2 ----------------------------------------------------------------------------------------------------

def prepare(conn, ts: TableState, episode_id: str, session_id: str, trajectory_sha256: str, plan: EpisodePlan,
            payload: dict) -> int:
    if ts.agent.updates != plan.updates_before:
        raise JournalConflict("the plan was computed from another table state")
    with transaction(conn):
        cur = conn.execute(
            "INSERT INTO adaptive_update_journal(episode_id, session_id, trajectory_sha256, pre_table_sha256, "
            "deltas_json, payload_json, status, created_at) VALUES(?,?,?,?,?,?, 'PREPARED', ?)",
            (episode_id, session_id, trajectory_sha256, ts.payload_sha256(), json.dumps(deltas_of(plan)),
             json.dumps(payload, sort_keys=True), _now()))
        return cur.lastrowid


def apply_and_save(ts: TableState, episode_id: str, seq: int, deltas: dict) -> None:
    ts._set(deltas, episode_id, seq)
    ts.save()


def finish(conn, seq: int) -> None:
    """T2, from the journal row alone (the same code runs at a normal terminal event and in recovery)."""
    row = conn.execute("SELECT * FROM adaptive_update_journal WHERE journal_seq=?", (seq,)).fetchone()
    p = json.loads(row["payload_json"])
    now = _now()
    with transaction(conn):
        conn.execute("UPDATE adaptive_update_journal SET status='COMMITTED', committed_at=? WHERE journal_seq=?",
                     (now, seq))
        write_terminal_records(conn, p, now, journal_seq=seq)


def write_terminal_records(conn, p: dict, now: str, journal_seq: Optional[int] = None) -> None:
    """The ledger row, the transitions (applied episodes only), the last step row and the snapshot removal."""
    led = p["ledger"]
    conn.execute(
        "INSERT INTO adaptive_episodes(episode_id, session_id, trajectory_sha256, status, reason, terminal_reason, "
        "steps, episode_return, contained, late_applied, failed_attempts, journal_seq, created_at) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (led["episode_id"], led["session_id"], led["trajectory_sha256"], led["status"], led["reason"],
         led["terminal_reason"], led["steps"], led["return"], int(led["contained"]), led["late_applied"],
         led["failed_attempts"], journal_seq, now))
    if p.get("last_step") is not None:
        insert_step(conn, p["last_step"], now)
    for t in p.get("transitions", ()):
        conn.execute(
            "INSERT INTO adaptive_transitions(decision_id, session_id, closed_by, state_id, selected_action, "
            "executed_action, result, reward, components_json, reason_codes_json, reward_version, "
            "reward_config_sha256, next_state_id, terminal, terminal_reason, target, old_q, new_q, alpha, visits, "
            "window_events, updates, created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (t["decision_id"], t["session_id"], t["closed_by"], t["state_id"], t["selected_action"],
             t["executed_action"], t["result"], t["reward"], t["components_json"], t["reason_codes_json"],
             t["reward_version"], t["reward_config_sha256"], t["next_state_id"], t["terminal"], t["terminal_reason"],
             t["target"], t["old_q"], t["new_q"], t["alpha"], t["visits"], t["window_events"], t["updates"], now))
    conn.execute("DELETE FROM adaptive_session_state WHERE session_id=?", (led["session_id"],))


def insert_step(conn, s: dict, now: str) -> None:
    conn.execute(
        "INSERT INTO adaptive_steps(decision_id, session_id, seq, step_id, state_id, selected_action, executed_action,"
        " result, reward, components_json, reason_codes_json, reward_version, reward_config_sha256, next_state_id, "
        "terminal, window_events, explored, forced, created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (s["decision_id"], s["session_id"], s["seq"], s["step_id"], s["state_id"], s["selected_action"],
         s["executed_action"], s["result"], s["reward"], s["components_json"], s["reason_codes_json"],
         s["reward_version"], s["reward_config_sha256"], s["next_state_id"], s["terminal"], s["window_events"],
         s["explored"], s["forced"], now))


# ---- start-up reconciliation --------------------------------------------------------------------------------------

def reconcile(conn, ts: TableState) -> dict:
    """Resolve every ``PREPARED`` row and verify the journal against the table; raises ``JournalConflict``."""
    out = {"order_a": 0, "order_b": 0}
    for r in conn.execute("SELECT * FROM adaptive_update_journal WHERE status='PREPARED' ORDER BY journal_seq").fetchall():
        if r["episode_id"] in ts.applied:
            finish(conn, r["journal_seq"])
            out["order_a"] += 1
        elif ts.payload_sha256() == r["pre_table_sha256"]:
            apply_and_save(ts, r["episode_id"], r["journal_seq"], json.loads(r["deltas_json"]))
            finish(conn, r["journal_seq"])
            out["order_b"] += 1
        else:
            with transaction(conn):
                conn.execute("UPDATE adaptive_update_journal SET status='CONFLICT' WHERE journal_seq=?",
                             (r["journal_seq"],))
    if conn.execute("SELECT 1 FROM adaptive_update_journal WHERE status='CONFLICT' LIMIT 1").fetchone():
        raise JournalConflict("the journal has CONFLICT rows: roll back to a checkpoint to resolve")
    applied = set(ts.applied)
    committed = [r[0] for r in conn.execute("SELECT episode_id FROM adaptive_update_journal WHERE status='COMMITTED' "
                                            "ORDER BY journal_seq DESC LIMIT ?", (TAIL,))]
    missing = [e for e in committed if e not in applied]
    if missing:
        raise JournalConflict(f"{len(missing)} committed episode(s) are not in the table (lost write or restore)")
    rolled = [r[0] for r in conn.execute("SELECT episode_id FROM adaptive_update_journal WHERE status='ROLLED_BACK'")]
    if any(e in applied for e in rolled):
        raise JournalConflict("a rollback did not complete: rolled-back episodes are still in the table; run it again")
    return out


# ---- checkpoints and rollback ---------------------------------------------------------------------------------------

def checkpoint(ts: TableState, adir: Path) -> Path:
    doc = ts.document()
    path = Path(adir) / "checkpoints" / f"{datetime.now(timezone.utc):%Y%m%dT%H%M%S%fZ}-{doc['payload_sha256'][:12]}.json"
    atomic_write(path, _encode(doc))
    return path


def rollback(conn, adir: Path, name: str, table_file: str = "qtable.json") -> dict:
    """Replace the live table by ``checkpoints/<name>`` and mark every later journal row (and every CONFLICT row)
    ``ROLLED_BACK``. Takes the writer lock, so it refuses while ai-core runs."""
    adir = Path(adir)
    if Path(name).name != name or not name.endswith(".json"):
        raise StoreError("give a checkpoint file name from the checkpoints directory")
    src = adir / "checkpoints" / name
    doc = _read(src)
    _agent, _applied, kept = store_mc.from_document(doc)
    with WriterLock(adir):
        with transaction(conn):
            cur = conn.execute("UPDATE adaptive_update_journal SET status='ROLLED_BACK' WHERE (status IN "
                               "('COMMITTED', 'PREPARED') AND journal_seq > ?) OR status='CONFLICT'", (kept,))
            n = cur.rowcount
            conn.execute("UPDATE adaptive_episodes SET status='rolled_back' WHERE journal_seq IN (SELECT journal_seq "
                         "FROM adaptive_update_journal WHERE status='ROLLED_BACK')")
            conn.execute("INSERT INTO adaptive_rollbacks(checkpoint, checkpoint_payload_sha256, journal_seq_kept, "
                         "rows_rolled_back, created_at) VALUES(?,?,?,?,?)", (name, doc["payload_sha256"], kept, n, _now()))
        atomic_write(adir / table_file, src.read_bytes())
    return {"checkpoint": name, "journal_seq_kept": kept, "rows_rolled_back": n,
            "table_sha256": file_sha256(adir / table_file)}
