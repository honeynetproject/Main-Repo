"""Schema version 5 (D-345): the integration of the two version-4 schemas (agent v2, D-342; Phase 17 reports,
D-366). A database at version 3, at the agent-v2 version 4 (the lab database, migrated on 2026-11-27), at the Phase 17
version 4, or at a version 4 holding both (the lab database after the Phase 17 build) reaches version 5 with every
table and column of both, after one backup copy. [IMPL]"""
import sqlite3

import pytest

from ai_core.persistence import connect, init_schema
from ai_core.persistence import db as DB

V2_TABLES = ("adaptive_steps", "adaptive_episodes", "adaptive_session_state", "adaptive_update_journal",
             "adaptive_rollbacks")
REPORT_COLUMNS = {"status", "error", "attempts", "generated_at"}
V3_DDL = DB.DDL.split("-- Agent v2, Phase 11 v3")[0]


def _db(tmp_path, *, v2_tables: bool, report_columns: bool, version: str):
    path = tmp_path / "platform.sqlite3"
    conn = connect(path)
    conn.executescript(DB.DDL if v2_tables else V3_DDL)
    if report_columns:
        for table, column, decl in DB._MIGRATIONS:
            if table == "reports":
                conn.execute(f"ALTER TABLE reports ADD COLUMN {column} {decl}")
    conn.execute("INSERT INTO meta(key, value) VALUES('schema_version', ?)", (version,))
    conn.execute("INSERT INTO reports(report_id, session_id, content_sha256, stix_path, pdf_path, stix_sha256, "
                 "pdf_sha256, created_at) VALUES('r1','s1','c','a.stix.json','a.pdf','x','y','2026-11-01T00:00:00Z')")
    return path, conn


@pytest.mark.parametrize("v2_tables,report_columns,version", [
    (False, False, "3"),     # before both
    (True, False, "4"),      # agent-v2 version 4 (mc-agent-v2 build, OT-20)
    (False, True, "4"),      # Phase 17 version 4
    (True, True, "4"),       # both, still labelled 4 (the lab after the Phase 17 build, OT-28)
])
def test_every_earlier_database_reaches_version_5_with_both_parts(tmp_path, v2_tables, report_columns, version):
    path, conn = _db(tmp_path, v2_tables=v2_tables, report_columns=report_columns, version=version)
    init_schema(conn)
    assert DB.SCHEMA_VERSION == 5
    assert conn.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()[0] == "5"
    names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert set(V2_TABLES) <= names
    assert REPORT_COLUMNS <= {r[1] for r in conn.execute("PRAGMA table_info(reports)")}
    assert tuple(conn.execute("SELECT status, pdf_path FROM reports").fetchone()) == ("ready", "a.pdf")
    backups = list(tmp_path.glob(f"platform.sqlite3.bak-schema{version}-*"))
    assert len(backups) == 1
    old = sqlite3.connect(backups[0])
    assert old.execute("SELECT value FROM meta").fetchone()[0] == version
    old.close()
    init_schema(conn)
    assert len(list(tmp_path.glob("platform.sqlite3.bak-*"))) == 1             # idempotent: no second copy
