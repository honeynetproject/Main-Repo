"""Audit remediation F-03/F-18 (D-179, D-181): AI Core read API, read-only dashboard client, Streamlit app."""
import json
import os
import threading
from pathlib import Path

import pytest

from ai_core.api.server import ApiContext, make_server
from ai_core.normalizer.follower import LogFollower
from ai_core.persistence import connect, init_schema
from dashboard.api_client import AiCoreClient, ApiError, decision_rows
from tests.conftest import line, make_event

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def api(tmp_path, cowrie_fixture_path):
    db = tmp_path / "platform.sqlite3"
    conn = connect(db); init_schema(conn)
    log = tmp_path / "cowrie.json"
    log.write_bytes(cowrie_fixture_path.read_bytes() + line(make_event(
        session="pw1", eventid="cowrie.login.failed", ts="2026-11-19T10:00:00.000000Z", username="root",
        password="hunter2")))
    LogFollower(conn, log).replay()
    srv = make_server(ApiContext(db, report_dir=tmp_path, status_provider=lambda: {"classifier_mode": "rule_fallback",
                                                                                     "orchestrator_mode": "shadow"}),
                      "127.0.0.1", 0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}", conn
    srv.shutdown(); conn.close()


def test_client_reads_sessions_detail_and_status(api):
    url, _ = api
    c = AiCoreClient(url, token="")
    st = c.status()
    assert st["sessions_total"] == 15 and st["classifier_mode"] == "rule_fallback" and st["ai_core_status"] == "ok"
    items = c.sessions("closed")
    assert len(items) == 14 and all(i["status"] == "closed" for i in items)
    d = c.session("df4e2975db2d")
    assert d["command_count"] >= 1 and isinstance(d["commands"], list) and d["decisions"] == []
    assert c.health()["classifier_mode"] == "rule_fallback"
    with pytest.raises(ApiError):
        c.session("no-such-session")


def test_events_never_expose_attacker_passwords(api):
    url, conn = api
    evs = AiCoreClient(url, token="").events("pw1")
    assert evs[0]["raw_event"]["password"] == "REDACTED" and evs[0]["raw_event"]["username"] == "root"
    assert "hunter2" in conn.execute("SELECT raw_event FROM events WHERE session_id='pw1'").fetchone()[0]   # evidence kept


def test_api_rejects_bad_input_and_requires_its_token_when_set(api, tmp_path):
    url, _ = api
    c = AiCoreClient(url, token="")
    with pytest.raises(ApiError, match="400"):
        c._get("/api/v1/sessions", {"status": "bogus"})
    srv = make_server(ApiContext(tmp_path / "platform.sqlite3", token="s" * 40), "127.0.0.1", 0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        with pytest.raises(ApiError, match="401"):
            AiCoreClient(f"http://127.0.0.1:{srv.server_address[1]}", token="wrong").status()
    finally:
        srv.shutdown()


def test_api_opens_the_database_read_only(api, tmp_path):
    url, conn = api
    before = conn.execute("SELECT COUNT(*) FROM events").fetchone()[0]
    for path in ("/api/v1/status", "/api/v1/sessions", "/api/v1/reports", "/api/v1/containments"):
        AiCoreClient(url, token="")._get(path)
    assert conn.execute("SELECT COUNT(*) FROM events").fetchone()[0] == before


def test_decision_rows_never_show_accepted_as_applied():
    rows = decision_rows([{"selected_action": 1, "table_action": 1, "status": "accepted", "mode": "act"},
                          {"selected_action": 0, "table_action": 1, "status": "not_submitted", "mode": "act"}])
    assert [r["controller"] for r in rows] == ["accepted", "not_submitted"]
    assert [r["masked"] for r in rows] == [False, True]


def test_streamlit_app_renders_against_the_api(api, monkeypatch):
    pytest.importorskip("streamlit", reason="streamlit is installed only in the dashboard image (D-181)")
    from streamlit.testing.v1 import AppTest
    url, _ = api
    monkeypatch.setenv("AI_CORE_API_URL", url)
    at = AppTest.from_file(str(ROOT / "dashboard/app.py"), default_timeout=30).run()
    assert not at.exception, at.exception
    labels = {m.label: m.value for m in at.metric}
    assert labels["Classifier"] == "rule_fallback" and labels["Pipeline mode"] == "shadow"
    assert any("rule fallback" in w.value for w in at.warning)
