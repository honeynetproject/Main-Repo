"""Audit remediation 2026-11-19: regression tests for the ingestion findings F-06, F-07, F-11, F-12,
F-13, F-18 and F-22, plus the post-commit hook used by the live pipeline (F-01)."""
import json
import os
import random
import sqlite3
import stat

import pytest

from ai_core.config import Settings
from ai_core.normalizer import follower as follower_mod
from ai_core.normalizer.follower import LogFollower
from ai_core.persistence import connect, init_schema
from ai_core.persistence.db import SCHEMA_VERSION
from ai_core.sessions.fullsession import build_full_session
from ai_core.sessions.manager import CLOSURE_INFERRED_TIMEOUT, get_commands, get_session
from tests.conftest import ingest_dicts, line, make_event


def errors(conn):
    return [tuple(r) for r in conn.execute("SELECT error_type, byte_offset FROM normalization_errors ORDER BY error_id")]


def sessions(conn):
    return sorted(r[0] for r in conn.execute("SELECT session_id FROM sessions"))


def append(path, *chunks):
    with open(path, "ab") as f:
        for c in chunks:
            f.write(c if isinstance(c, bytes) else line(c))


# ---- F-06 -----------------------------------------------------------------------------------------

def test_f06_oversize_line_is_skipped_and_later_sessions_are_ingested(conn, tmp_path):
    log = tmp_path / "cowrie.json"
    first = line(make_event(session="s1", eventid="cowrie.session.connect"))
    append(log, first, b"x" * 5000 + b"\n", make_event(session="s2", eventid="cowrie.session.connect"))
    f = LogFollower(conn, log, read_chunk=256, max_line_bytes=2048)
    for _ in range(3):
        f.replay()
    assert sessions(conn) == ["s1", "s2"]
    assert errors(conn) == [("oversize_line_skipped", len(first))]
    cur = conn.execute("SELECT committed_offset FROM follower_cursors").fetchone()[0]
    assert cur == log.stat().st_size


def test_f06_unterminated_oversize_line_waits_then_is_skipped_when_its_newline_arrives(conn, tmp_path):
    log = tmp_path / "cowrie.json"
    first = line(make_event(session="s1", eventid="cowrie.session.connect"))
    append(log, first, b"y" * 5000)
    f = LogFollower(conn, log, read_chunk=256, max_line_bytes=2048)
    f.replay(); f.replay()
    assert errors(conn) == [("oversize_partial_line", len(first))]
    append(log, b"y" * 100 + b"\n", make_event(session="s3", eventid="cowrie.session.connect"))
    f.replay()
    assert sessions(conn) == ["s1", "s3"]
    assert [e[0] for e in errors(conn)] == ["oversize_partial_line", "oversize_line_skipped"]


def test_f06_oversize_line_at_end_of_rotated_file_finishes_the_generation(conn, tmp_path):
    log = tmp_path / "cowrie.json"
    append(log, make_event(session="s1", eventid="cowrie.session.connect"), b"z" * 5000)
    f = LogFollower(conn, log, read_chunk=256, max_line_bytes=2048)
    f.replay()
    os.rename(log, tmp_path / "cowrie.json.1")
    append(log, make_event(session="s2", eventid="cowrie.session.connect"))
    f.replay()
    assert sessions(conn) == ["s1", "s2"]
    assert "oversize_line_skipped" in [e[0] for e in errors(conn)]


# ---- F-07 -----------------------------------------------------------------------------------------

def test_f07_generation_with_a_very_long_first_line_is_identified_and_ingested(conn, tmp_path, monkeypatch):
    monkeypatch.setattr(follower_mod, "IDENT_LIMIT", 512)
    log = tmp_path / "cowrie.json"
    long_input = make_event(session="s1", input="echo " + "a" * 2000)
    append(log, long_input, make_event(session="s1", eventid="cowrie.session.connect"))
    ident = LogFollower.identify(log)
    assert ident is not None and ident[0].startswith("sha256-prefix:")
    stats = LogFollower(conn, log).replay()
    assert stats.events_inserted == 2 and errors(conn) == []
    append(log, make_event(session="s2", eventid="cowrie.session.connect"))
    assert LogFollower.identify(log)[0] == ident[0]                 # stable while the file grows
    assert LogFollower(conn, log).replay().events_inserted == 1


def test_f07_incomplete_long_first_line_is_still_identified_and_waits(conn, tmp_path, monkeypatch):
    monkeypatch.setattr(follower_mod, "IDENT_LIMIT", 512)
    log = tmp_path / "cowrie.json"
    append(log, b'{"session": "s1", "input": "' + b"b" * 1000)
    assert LogFollower.identify(log)[0].startswith("sha256-prefix:")
    assert LogFollower(conn, log).replay().events_inserted == 0
    assert conn.execute("SELECT COUNT(*) FROM follower_cursors").fetchone()[0] == 1


def test_f07_short_first_line_keeps_the_phase7_identity(tmp_path):
    log = tmp_path / "cowrie.json"
    append(log, make_event())
    import hashlib
    expected = "sha256:" + hashlib.sha256(log.read_bytes().split(b"\n")[0]).hexdigest()
    assert LogFollower.identify(log)[0] == expected


# ---- F-13 -----------------------------------------------------------------------------------------

@pytest.mark.parametrize("raw,expected,warning", [
    ("abc", 1.0, "FOLLOW_POLL_INTERVAL_S_invalid"), ("-5", 0.1, "FOLLOW_POLL_INTERVAL_S_clamped"),
    ("nan", 1.0, "FOLLOW_POLL_INTERVAL_S_invalid"), ("1e9", 60.0, "FOLLOW_POLL_INTERVAL_S_clamped"),
    ("2.5", 2.5, None)])
def test_f13_poll_interval_is_validated_and_clamped(raw, expected, warning):
    s = Settings.from_env({"FOLLOW_POLL_INTERVAL_S": raw})
    assert s.poll_interval_s == expected
    assert s.config_warnings == ((warning,) if warning else ())


def test_f13_batch_size_and_timeout_are_validated():
    s = Settings.from_env({"FOLLOW_BATCH_LINES": "0", "SESSION_INFERRED_TIMEOUT_S": "x"})
    assert s.batch_lines == 1 and s.inferred_timeout_s == 1500.0
    assert set(s.config_warnings) == {"FOLLOW_BATCH_LINES_clamped", "SESSION_INFERRED_TIMEOUT_S_invalid"}
    assert Settings.from_env({"SESSION_INFERRED_TIMEOUT_S": "0"}).inferred_timeout_s is None
    assert Settings.from_env({}).config_warnings == ()


# ---- F-11 -----------------------------------------------------------------------------------------

def _connect_only(sid, ts):
    return make_event(session=sid, eventid="cowrie.session.connect", ts=ts)


def test_f11_session_without_close_event_is_closed_by_the_inferred_timeout(conn, tmp_path):
    log = tmp_path / "cowrie.json"
    append(log, _connect_only("dead", "2026-11-19T10:00:00.000000Z"),
           _connect_only("live", "2026-11-19T10:24:00.000000Z"))
    LogFollower(conn, log, inferred_timeout_s=1500).replay()
    assert get_session(conn, "dead")["status"] == "active"           # 1440 s < 1500 s
    append(log, _connect_only("live", "2026-11-19T10:26:00.000000Z"))
    LogFollower(conn, log, inferred_timeout_s=1500).replay()
    dead, live = get_session(conn, "dead"), get_session(conn, "live")
    assert (dead["status"], dead["closure_reason"], dead["is_complete"]) == ("closed", CLOSURE_INFERRED_TIMEOUT, 0)
    assert dead["closed_at_utc"] == dead["last_activity_at_utc"]
    assert live["status"] == "active"


def test_f11_a_late_event_reopens_and_replay_converges(conn, tmp_path):
    log = tmp_path / "cowrie.json"
    evs = [_connect_only("a", "2026-11-19T10:00:00.000000Z"), _connect_only("b", "2026-11-19T11:00:00.000000Z"),
           make_event(session="a", ts="2026-11-19T10:59:00.000000Z", input="id")]
    append(log, evs[0], evs[1])
    LogFollower(conn, log, inferred_timeout_s=1500).replay()
    assert get_session(conn, "a")["status"] == "closed"
    append(log, evs[2])
    LogFollower(conn, log, inferred_timeout_s=1500).replay()
    assert get_session(conn, "a")["status"] == "active"              # 60 s before the high-water mark
    one_shot = connect(tmp_path / "one.sqlite3"); init_schema(one_shot)
    LogFollower(one_shot, log, inferred_timeout_s=1500).replay()
    snap = lambda c: {r["session_id"]: dict(r) for r in c.execute("SELECT * FROM sessions")}  # noqa: E731
    assert snap(one_shot) == snap(conn)


def test_f11_policy_is_off_without_explicit_configuration(conn, tmp_path):
    log = tmp_path / "cowrie.json"
    append(log, _connect_only("a", "2026-11-19T10:00:00.000000Z"), _connect_only("b", "2026-11-20T10:00:00.000000Z"))
    LogFollower(conn, log).replay()
    assert get_session(conn, "a")["status"] == "active"


def test_f11_a_real_close_event_wins(conn):
    ingest_dicts(conn, [_connect_only("a", "2026-11-19T10:00:00.000000Z"),
                        make_event(session="a", eventid="cowrie.session.closed", ts="2026-11-19T10:00:05.000000Z",
                                   duration_ms=5000)])
    s = get_session(conn, "a")
    assert (s["status"], s["closure_reason"], s["is_complete"]) == ("closed", "cowrie.session.closed", 1)


# ---- F-12 -----------------------------------------------------------------------------------------

def test_f12_downloads_count_only_url_bearing_file_download_events(conn):
    ingest_dicts(conn, [
        make_event(session="a", input="wget http://198.51.100.7/x"),
        make_event(session="a", eventid="cowrie.session.file_download", ts="2026-11-04T10:00:01.000000Z",
                   url="http://198.51.100.7/x", outfile="var/lib/cowrie/downloads/ab", shasum="ab"),
        make_event(session="a", eventid="cowrie.session.file_download", ts="2026-11-04T10:00:02.000000Z",
                   outfile="var/lib/cowrie/downloads/cd", shasum="cd", destfile="/tmp/x",
                   message="Saved redir contents with SHA-256 cd to var/lib/cowrie/downloads/cd"),
        make_event(session="b", input="echo hi > /tmp/f"),
        make_event(session="b", eventid="cowrie.session.file_download", ts="2026-11-04T10:00:03.000000Z",
                   outfile="o", shasum="ef", destfile="/tmp/f")])
    a, b = get_session(conn, "a"), get_session(conn, "b")
    assert (a["has_downloads"], a["download_count"]) == (1, 1)
    assert (b["has_downloads"], b["download_count"]) == (0, 0)


# ---- F-18 -----------------------------------------------------------------------------------------

def test_f18_new_database_file_is_private(tmp_path):
    p = tmp_path / "p.sqlite3"
    c = connect(p); init_schema(c); c.close()
    assert stat.S_IMODE(p.stat().st_mode) == 0o600


def test_f18_existing_world_readable_database_is_tightened(tmp_path):
    p = tmp_path / "p.sqlite3"
    sqlite3.connect(p).close()
    os.chmod(p, 0o644)
    connect(p).close()
    assert stat.S_IMODE(p.stat().st_mode) == 0o600


def test_f18_redaction_projection_hides_credentials():
    from ai_core.persistence.redact import redact_event
    ev = {"eventid": "cowrie.login.failed", "username": "root", "password": "hunter2", "session": "s"}
    out = redact_event(ev)
    assert out["password"] == "REDACTED" and out["username"] == "root" and ev["password"] == "hunter2"
    assert redact_event({"eventid": "cowrie.command.input", "input": "id"}) == {"eventid": "cowrie.command.input",
                                                                               "input": "id"}


# ---- schema migration -----------------------------------------------------------------------------

V1_SESSIONS = """CREATE TABLE sessions (session_id TEXT PRIMARY KEY, source_ip TEXT, started_at_utc TEXT,
 last_activity_at_utc TEXT, event_count INTEGER NOT NULL DEFAULT 0, command_count INTEGER NOT NULL DEFAULT 0,
 unique_command_count INTEGER NOT NULL DEFAULT 0, full_session TEXT, full_session_rule TEXT,
 status TEXT NOT NULL DEFAULT 'active', closure_reason TEXT, closed_at_utc TEXT, duration_ms INTEGER,
 has_downloads INTEGER, download_count INTEGER, is_complete INTEGER NOT NULL DEFAULT 0)"""


def test_version1_database_is_migrated_in_place(tmp_path, cowrie_fixture_path):
    p = tmp_path / "v1.sqlite3"
    raw = sqlite3.connect(p)
    raw.execute(V1_SESSIONS)
    raw.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    raw.execute("INSERT INTO meta VALUES('schema_version','1')")
    raw.execute("INSERT INTO sessions(session_id, full_session) VALUES('old', 'id')")
    raw.commit(); raw.close()
    c = connect(p); init_schema(c)
    cols = {r[1] for r in c.execute("PRAGMA table_info(sessions)")}
    assert {"last_activity_us", "commands_total", "incr_state"} <= cols
    assert c.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()[0] == str(SCHEMA_VERSION)
    log = tmp_path / "cowrie.json"
    log.write_bytes(cowrie_fixture_path.read_bytes())
    assert LogFollower(c, log).replay().events_inserted == 156


# ---- F-22: incremental full_session is exactly the full rebuild -----------------------------------

POOL = ["id", "uname -a", "cat /etc/passwd;ls", "x=1 y2", "", "   ", "123", "wget http://h/a1",
        "echo aWQ= | base64 --decode | sh", "echo", "#!/bin/bash", "echo hello", "cd /tmp && ./run9",
        "echo 'dW5hbWUgLWE=' | base64 --decode", "a;b;;c", "busybox ECCHI"]


@pytest.mark.parametrize("seed", range(25))
def test_f22_incremental_full_session_equals_full_rebuild(tmp_path, seed):
    rng = random.Random(seed)
    c = connect(tmp_path / f"i{seed}.sqlite3"); init_schema(c)
    n = rng.randint(1, 30)
    evs = [make_event(session="s", ts=f"2026-11-19T10:{i // 60:02d}:{i % 60:02d}.000000Z", input=rng.choice(POOL))
           for i in range(n)]
    order = list(range(n))
    if rng.random() < 0.5:
        rng.shuffle(order)                       # late events: arrival order differs from timestamp order
    start, pos = 0, 0
    while pos < n:
        k = rng.randint(1, 4)
        batch = [evs[i] for i in order[pos:pos + k]]
        ingest_dicts(c, batch, start=start)
        start += 100_000
        pos += k
        s = get_session(c, "s")
        expected = build_full_session([r["command_text"] for r in get_commands(c, "s")])
        assert s["full_session"] == expected
        assert s["commands_total"] == len(get_commands(c, "s"))
    c.close()


def test_f22_foreign_writer_forces_a_full_rebuild(conn):
    ingest_dicts(conn, [make_event(session="s", input="id")])
    conn.execute("UPDATE sessions SET full_session='tampered' WHERE session_id='s'")
    ingest_dicts(conn, [make_event(session="s", ts="2026-11-04T10:00:05.000000Z", input="whoami")], start=500)
    assert get_session(conn, "s")["full_session"] == "id whoami"


# ---- F-01 hook ------------------------------------------------------------------------------------

def test_on_commit_receives_touched_sessions_and_its_failures_never_stop_ingestion(conn, tmp_path):
    log = tmp_path / "cowrie.json"
    append(log, make_event(session="a"), make_event(session="b"))
    seen = []
    LogFollower(conn, log, on_commit=lambda sids: seen.append(list(sids))).replay()
    assert seen == [["a", "b"]]

    def boom(_):
        raise RuntimeError("downstream down")
    append(log, make_event(session="c"))
    assert LogFollower(conn, log, on_commit=boom).replay().events_inserted == 1
    assert sessions(conn) == ["a", "b", "c"]


def test_f22_appending_commands_does_not_rebuild_from_every_command(conn, monkeypatch):
    from ai_core.sessions import manager
    sizes = []
    real = manager.build_full_session
    monkeypatch.setattr(manager, "build_full_session", lambda cmds: (sizes.append(len(list(cmds))), real(cmds))[1])
    for i in range(40):
        ingest_dicts(conn, [make_event(session="s", ts=f"2026-11-04T10:00:{i:02d}.000000Z", input=f"cmd{i} -x")],
                     start=i * 1000)
    assert max(sizes) == 1 and len(sizes) == 40          # one new command per recompute, never the whole session
    assert get_session(conn, "s")["full_session"] == real([f"cmd{i} -x" for i in range(40)])
