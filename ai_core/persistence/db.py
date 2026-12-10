"""SQLite persistence for Phase 7. One AI Core writer process owns the DB.

Schema version 2 (audit remediation, D-168..D-170) adds, without touching any version-1 column:
``sessions.last_activity_us``, ``sessions.commands_total`` and ``sessions.incr_state`` (the
incremental full_session state, F-22). ``init_schema`` migrates a version-1 database in place with
``ALTER TABLE ... ADD COLUMN`` only, so a version-1 writer that is still running keeps working.

Schema version 3 (Phase 15 v2, D-278) adds three tables and changes nothing else: ``adaptive_decisions``,
``adaptive_transitions`` and ``agent_checkpoints``. Before it migrates an existing database from an older version,
``init_schema`` copies it to ``<file>.bak-schema<old>-<UTC>`` (0600, SQLite backup API); a database already at
the current version is never copied again, so the migration is idempotent.

Schema version 4 was assigned on two branches, each additive: agent v2 (D-342, below) and Phase 17 (D-366, below).
Schema version 5 (integration of both, D-345) is the union and changes nothing else. Every step is idempotent
(``CREATE TABLE IF NOT EXISTS`` and a column check before each ``ALTER TABLE ... ADD COLUMN``), so a database at
version 3, or at either version 4, reaches version 5 with every table and column of both; one backup copy is made
first (``.bak-schema<old>-<UTC>``).

Agent v2 part (Phase 11 v3, D-342) adds five tables for the Monte-Carlo agent and changes nothing else:
``adaptive_steps`` (one row per closed window, written when it closes; its reward is authoritative),
``adaptive_episodes`` (the episode ledger), ``adaptive_session_state`` (the write-ahead snapshot of each open
act-learn session), ``adaptive_update_journal`` (exactly-once table updates, Revision 3 §7.4) and
``adaptive_rollbacks``. Every v3 table, column and row is untouched.

Phase 17 part (D-366) changes one table and adds nothing else: ``reports`` gains ``status`` (``pending``,
``ready`` or ``failed``; a row written before version 4 had its files, so it is ``ready``), ``error`` (the exception
category of a failed attempt), ``attempts`` and ``generated_at`` (the time the files were written), by
``ALTER TABLE ... ADD COLUMN`` only. A pending or failed row has empty path and hash columns (they stay NOT NULL).

The database file holds attacker-typed passwords in ``events.raw_event`` (Cowrie login events; the
raw log stays the evidence source, D-040), so ``connect`` creates it, and tightens an existing file
it owns, to mode 0600 (F-18). API projections redact credentials (``redact.py``).
"""
from __future__ import annotations

import os
import sqlite3
import stat
from contextlib import contextmanager
from datetime import datetime, timezone

SCHEMA_VERSION = 5
DB_FILE_MODE = 0o600

DDL = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);

CREATE TABLE IF NOT EXISTS events (
    event_uid          TEXT PRIMARY KEY,
    raw_fingerprint    TEXT NOT NULL,
    schema_version     INTEGER NOT NULL,
    uid_version        TEXT NOT NULL,
    source             TEXT NOT NULL,
    source_event_type  TEXT,
    timestamp_original TEXT,
    timestamp_utc      TEXT,
    timestamp_us       INTEGER,
    session_id         TEXT,
    source_ip          TEXT,
    username           TEXT,
    message            TEXT,
    command            TEXT,
    is_command_input   INTEGER NOT NULL,
    orphan_reason      TEXT,
    validation_errors  TEXT NOT NULL,
    raw_event          TEXT NOT NULL,
    raw_line           TEXT NOT NULL,
    log_file_id        TEXT NOT NULL,
    file_seq           INTEGER NOT NULL,
    byte_offset_start  INTEGER NOT NULL,
    byte_offset_end    INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_events_session ON events(session_id, timestamp_us);
CREATE INDEX IF NOT EXISTS idx_events_fingerprint ON events(raw_fingerprint);

CREATE TABLE IF NOT EXISTS sessions (
    session_id            TEXT PRIMARY KEY,
    source_ip             TEXT,
    started_at_utc        TEXT,
    last_activity_at_utc  TEXT,
    event_count           INTEGER NOT NULL DEFAULT 0,
    command_count         INTEGER NOT NULL DEFAULT 0,
    unique_command_count  INTEGER NOT NULL DEFAULT 0,
    full_session          TEXT,
    full_session_rule     TEXT,
    status                TEXT NOT NULL DEFAULT 'active',
    closure_reason        TEXT,
    closed_at_utc         TEXT,
    duration_ms           INTEGER,
    has_downloads         INTEGER,
    download_count        INTEGER,
    is_complete           INTEGER NOT NULL DEFAULT 0,
    last_activity_us      INTEGER,
    commands_total        INTEGER,
    incr_state            TEXT
);

CREATE TABLE IF NOT EXISTS commands (
    event_uid          TEXT PRIMARY KEY REFERENCES events(event_uid),
    session_id         TEXT NOT NULL REFERENCES sessions(session_id),
    command_text       TEXT NOT NULL,
    is_empty           INTEGER NOT NULL,
    timestamp_utc      TEXT NOT NULL,
    timestamp_us       INTEGER NOT NULL,
    file_seq           INTEGER NOT NULL,
    byte_offset_start  INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_commands_order
    ON commands(session_id, timestamp_us, file_seq, byte_offset_start);

CREATE TABLE IF NOT EXISTS follower_cursors (
    log_file_id       TEXT PRIMARY KEY,
    file_seq          INTEGER NOT NULL UNIQUE,
    inode             INTEGER,
    path              TEXT,
    committed_offset  INTEGER NOT NULL,
    last_size         INTEGER NOT NULL DEFAULT 0,
    is_current        INTEGER NOT NULL,
    finished          INTEGER NOT NULL DEFAULT 0,
    updated_at        TEXT NOT NULL
);

-- Live pipeline records (schema v2, audit F-01/F-03, D-173). Written only by the AI Core process.
CREATE TABLE IF NOT EXISTS predictions (
    classification_id  TEXT PRIMARY KEY,
    session_id         TEXT NOT NULL,
    command_count      INTEGER NOT NULL,
    trigger            TEXT NOT NULL,
    method             TEXT,
    status             TEXT,
    predicted_labels   TEXT NOT NULL,
    token_count        INTEGER,
    truncated          INTEGER,
    result_json        TEXT NOT NULL,
    created_at         TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_predictions_session ON predictions(session_id, created_at);

CREATE TABLE IF NOT EXISTS rl_decisions (
    decision_id        TEXT PRIMARY KEY,
    session_id         TEXT NOT NULL,
    classification_id  TEXT,
    state_id           INTEGER NOT NULL,
    policy_id          TEXT NOT NULL,
    policy_sha256      TEXT NOT NULL,
    table_action       INTEGER NOT NULL,
    selected_action    INTEGER NOT NULL,
    submitted          INTEGER NOT NULL,
    selection_source   TEXT NOT NULL,
    mode               TEXT NOT NULL,
    reason_codes       TEXT NOT NULL,
    observation_json   TEXT NOT NULL,
    created_at         TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_rl_decisions_session ON rl_decisions(session_id, created_at);

CREATE TABLE IF NOT EXISTS action_results (
    decision_id   TEXT PRIMARY KEY,
    session_id    TEXT NOT NULL,
    status        TEXT NOT NULL,
    result_code   TEXT,
    result_json   TEXT NOT NULL,
    recorded_at   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_action_results_session ON action_results(session_id, recorded_at);

CREATE TABLE IF NOT EXISTS session_finalization (
    session_id    TEXT PRIMARY KEY,
    finalized_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS reports (
    report_id       TEXT PRIMARY KEY,
    session_id      TEXT NOT NULL UNIQUE,
    content_sha256  TEXT NOT NULL,
    stix_path       TEXT NOT NULL,
    pdf_path        TEXT NOT NULL,
    stix_sha256     TEXT NOT NULL,
    pdf_sha256      TEXT NOT NULL,
    created_at      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS normalization_errors (
    error_id     INTEGER PRIMARY KEY AUTOINCREMENT,
    log_file_id  TEXT NOT NULL,
    byte_offset  INTEGER NOT NULL,
    error_type   TEXT NOT NULL,
    error_detail TEXT NOT NULL,
    raw_line     TEXT NOT NULL,
    created_at   TEXT NOT NULL,
    UNIQUE (log_file_id, byte_offset, error_type)
);
-- Phase 15 v2 (D-278): the adaptive live loop. Written only by the AI Core process.
CREATE TABLE IF NOT EXISTS adaptive_decisions (
    decision_id       TEXT PRIMARY KEY,
    step_id           TEXT NOT NULL,
    session_id        TEXT NOT NULL,
    kind              TEXT NOT NULL,
    mode              TEXT NOT NULL,
    policy            TEXT NOT NULL,
    state_version     TEXT NOT NULL,
    state_id          INTEGER NOT NULL,
    features_json     TEXT NOT NULL,
    derivation_json   TEXT NOT NULL,
    permitted_json    TEXT NOT NULL,
    switch_allowed    INTEGER NOT NULL,
    selected_action   INTEGER NOT NULL,
    explored          INTEGER NOT NULL,
    epsilon           REAL NOT NULL,
    q_values_json     TEXT NOT NULL,
    submitted         INTEGER NOT NULL,
    target_profile    TEXT,
    qtable_sha256     TEXT,
    config_sha256     TEXT NOT NULL,
    committed_at      TEXT NOT NULL,
    decided_at        TEXT NOT NULL,
    applied_at        TEXT,
    effect_event_at   TEXT,
    first_command_at  TEXT
);
CREATE INDEX IF NOT EXISTS idx_adaptive_decisions_session ON adaptive_decisions(session_id, decided_at);

CREATE TABLE IF NOT EXISTS adaptive_transitions (
    decision_id           TEXT PRIMARY KEY,
    session_id            TEXT NOT NULL,
    closed_by             TEXT,
    state_id              INTEGER NOT NULL,
    selected_action       INTEGER NOT NULL,
    executed_action       INTEGER NOT NULL,
    result                TEXT NOT NULL,
    reward                REAL NOT NULL,
    components_json       TEXT NOT NULL,
    reason_codes_json     TEXT NOT NULL,
    reward_version        TEXT NOT NULL,
    reward_config_sha256  TEXT NOT NULL,
    next_state_id         INTEGER,
    terminal              INTEGER NOT NULL,
    terminal_reason       TEXT,
    target                REAL NOT NULL,
    old_q                 REAL NOT NULL,
    new_q                 REAL NOT NULL,
    alpha                 REAL NOT NULL,
    visits                INTEGER NOT NULL,
    window_events         INTEGER NOT NULL,
    updates               INTEGER NOT NULL,
    created_at            TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_adaptive_transitions_session ON adaptive_transitions(session_id, created_at);

CREATE TABLE IF NOT EXISTS agent_checkpoints (
    checkpoint_id        INTEGER PRIMARY KEY AUTOINCREMENT,
    reason               TEXT NOT NULL,
    path                 TEXT NOT NULL,
    file_sha256          TEXT NOT NULL,
    payload_sha256       TEXT NOT NULL,
    config_sha256        TEXT NOT NULL,
    agent_config_sha256  TEXT NOT NULL,
    updates              INTEGER NOT NULL,
    states               INTEGER NOT NULL,
    episodes             INTEGER NOT NULL,
    created_at           TEXT NOT NULL
);

-- Agent v2, Phase 11 v3 (D-342): the Monte-Carlo agent's records. Written only by the AI Core process.
CREATE TABLE IF NOT EXISTS adaptive_steps (
    decision_id           TEXT PRIMARY KEY,
    session_id            TEXT NOT NULL,
    seq                   INTEGER NOT NULL,
    step_id               TEXT NOT NULL,
    state_id              INTEGER NOT NULL,
    selected_action       INTEGER NOT NULL,
    executed_action       INTEGER NOT NULL,
    result                TEXT NOT NULL,
    reward                REAL,
    components_json       TEXT NOT NULL,
    reason_codes_json     TEXT NOT NULL,
    reward_version        TEXT,
    reward_config_sha256  TEXT,
    next_state_id         INTEGER,
    terminal              INTEGER NOT NULL,
    window_events         INTEGER NOT NULL,
    explored              INTEGER NOT NULL,
    forced                INTEGER NOT NULL,
    created_at            TEXT NOT NULL,
    UNIQUE (session_id, seq)
);

CREATE TABLE IF NOT EXISTS adaptive_episodes (
    episode_id         TEXT PRIMARY KEY,
    session_id         TEXT NOT NULL UNIQUE,
    trajectory_sha256  TEXT NOT NULL,
    status             TEXT NOT NULL,
    reason             TEXT,
    terminal_reason    TEXT,
    steps              INTEGER NOT NULL,
    episode_return     REAL,
    contained          INTEGER NOT NULL,
    late_applied       INTEGER NOT NULL,
    failed_attempts    INTEGER NOT NULL,
    journal_seq        INTEGER,
    created_at         TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS adaptive_session_state (
    session_id     TEXT PRIMARY KEY,
    snapshot_json  TEXT NOT NULL,
    versions_json  TEXT NOT NULL,
    config_sha256  TEXT NOT NULL,
    updated_at     TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS adaptive_update_journal (
    journal_seq        INTEGER PRIMARY KEY,
    episode_id         TEXT NOT NULL UNIQUE,
    session_id         TEXT NOT NULL,
    trajectory_sha256  TEXT NOT NULL,
    pre_table_sha256   TEXT NOT NULL,
    deltas_json        TEXT NOT NULL,
    payload_json       TEXT NOT NULL,
    status             TEXT NOT NULL CHECK (status IN ('PREPARED', 'COMMITTED', 'ROLLED_BACK', 'DISCARDED', 'CONFLICT')),
    created_at         TEXT NOT NULL,
    committed_at       TEXT
);

CREATE TABLE IF NOT EXISTS adaptive_rollbacks (
    rollback_id               INTEGER PRIMARY KEY AUTOINCREMENT,
    checkpoint                TEXT NOT NULL,
    checkpoint_payload_sha256 TEXT NOT NULL,
    journal_seq_kept          INTEGER NOT NULL,
    rows_rolled_back          INTEGER NOT NULL,
    created_at                TEXT NOT NULL
);
"""


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


# Columns added after schema version 1, in order: (table, column, declaration).
_MIGRATIONS = (("sessions", "last_activity_us", "INTEGER"), ("sessions", "commands_total", "INTEGER"),
               ("sessions", "incr_state", "TEXT"),
               ("reports", "status", "TEXT NOT NULL DEFAULT 'ready'"), ("reports", "error", "TEXT"),
               ("reports", "attempts", "INTEGER NOT NULL DEFAULT 0"), ("reports", "generated_at", "TEXT"))


def _secure_file(path: str) -> None:
    """Create the DB file 0600, or tighten an existing one this user owns (and its WAL/SHM files)."""
    try:
        fd = os.open(path, os.O_RDWR | os.O_CREAT, DB_FILE_MODE)
        os.close(fd)
    except OSError:
        return                       # read-only directory or file: sqlite3 reports the real problem
    for p in (path, path + "-wal", path + "-shm"):
        try:
            st = os.stat(p)
            if st.st_uid == os.getuid() and stat.S_IMODE(st.st_mode) & 0o077:
                os.chmod(p, DB_FILE_MODE)
        except OSError:
            pass


def connect(path) -> sqlite3.Connection:
    """Open the DB in autocommit mode; transactions are explicit."""
    if str(path) != ":memory:":
        _secure_file(str(path))
    conn = sqlite3.connect(str(path), isolation_level=None, timeout=30)
    conn.row_factory = sqlite3.Row
    if str(path) != ":memory:":
        conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=FULL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def _schema_version(conn: sqlite3.Connection):
    try:
        row = conn.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()
    except sqlite3.OperationalError:
        return None                  # a new database: nothing to back up
    return int(row[0]) if row else None


def backup_before_migration(conn: sqlite3.Connection, old_version: int):
    """Copy a file database (0600) before migrating it; returns the copy's path, or None for an in-memory one."""
    path = conn.execute("PRAGMA database_list").fetchone()[2]
    if not path:
        return None
    dest = f"{path}.bak-schema{old_version}-{datetime.now(timezone.utc):%Y%m%dT%H%M%S%fZ}"
    os.close(os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL, DB_FILE_MODE))
    copy = sqlite3.connect(dest)
    try:
        conn.backup(copy)
    finally:
        copy.close()
    return dest


def init_schema(conn: sqlite3.Connection) -> None:
    old = _schema_version(conn)
    if old is not None and old < SCHEMA_VERSION:
        backup_before_migration(conn, old)
    conn.executescript(DDL)
    for table, column, decl in _MIGRATIONS:
        have = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
        if column not in have:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {decl}")
    conn.execute("INSERT OR IGNORE INTO meta(key, value) VALUES('schema_version', ?)", (str(SCHEMA_VERSION),))
    conn.execute("UPDATE meta SET value=? WHERE key='schema_version' AND CAST(value AS INTEGER) < ?",
                 (str(SCHEMA_VERSION), SCHEMA_VERSION))


@contextmanager
def transaction(conn: sqlite3.Connection):
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    else:
        conn.execute("COMMIT")


# ---- cursor helpers -------------------------------------------------------

def get_cursor(conn, log_file_id: str):
    return conn.execute("SELECT * FROM follower_cursors WHERE log_file_id=?", (log_file_id,)).fetchone()


def get_current_cursor(conn):
    return conn.execute(
        "SELECT * FROM follower_cursors WHERE is_current=1 ORDER BY file_seq DESC LIMIT 1").fetchone()


def next_file_seq(conn) -> int:
    row = conn.execute("SELECT COALESCE(MAX(file_seq),0)+1 AS n FROM follower_cursors").fetchone()
    return int(row["n"])


def create_cursor(conn, log_file_id: str, inode, path: str, size: int) -> int:
    seq = next_file_seq(conn)
    conn.execute(
        "INSERT INTO follower_cursors(log_file_id,file_seq,inode,path,committed_offset,last_size,is_current,finished,updated_at)"
        " VALUES(?,?,?,?,0,?,1,0,?)", (log_file_id, seq, inode, path, size, now_iso()))
    return seq


def set_cursor_offset(conn, log_file_id: str, offset: int, size: int) -> None:
    conn.execute("UPDATE follower_cursors SET committed_offset=?, last_size=?, updated_at=? WHERE log_file_id=?",
                 (offset, size, now_iso(), log_file_id))


def finish_cursor(conn, log_file_id: str) -> None:
    conn.execute("UPDATE follower_cursors SET is_current=0, finished=1, updated_at=? WHERE log_file_id=?",
                 (now_iso(), log_file_id))


def record_error(conn, log_file_id: str, byte_offset: int, error_type: str, detail: str, raw_line: str) -> None:
    conn.execute(
        "INSERT OR IGNORE INTO normalization_errors(log_file_id,byte_offset,error_type,error_detail,raw_line,created_at)"
        " VALUES(?,?,?,?,?,?)", (log_file_id, byte_offset, error_type, detail, raw_line, now_iso()))
