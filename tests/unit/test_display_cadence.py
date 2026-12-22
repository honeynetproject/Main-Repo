"""D-424: display classifications below the D-072 checkpoint, for people only; the agent never reads them."""
import json

import pytest

import ai_core.orchestrator.pipeline as P
from ai_core.orchestrator.checkpoint import TRIGGER_DISPLAY, TRIGGER_FIRST, CheckpointPolicy
from ai_core.service import ServiceSettings
from tests.phase11v3_helpers import LabMC
from tests.phase15v2_helpers import SID, Lab

FIRST = 5
# Early commands the v1 rule fallback labels Persistence (R-PER-001 crontab, R-PER-002 .ssh): if a display row ever
# reached the agent, S-PO-LABEL would raise its stage to POST before the checkpoint.
SCRIPT = ["uname -a", "crontab -l", "cat /root/.ssh/config", "whoami", "ls", "ps", "free -m", "w"]


def run_v1(tmp_path, display):
    tmp_path.mkdir(parents=True, exist_ok=True)
    lab = Lab(tmp_path, checkpoint=CheckpointPolicy(FIRST, display=display))
    lab.send(lab.login())
    lab.pipe.tick()
    for c in SCRIPT:
        lab.send(lab.cmd(c))
        lab.pipe.tick()
    return lab


def agent_view(lab):
    return [(d["state_id"], d["selected_action"], json.loads(d["derivation_json"])["stage"]["rules"])
            for d in lab.rows("SELECT * FROM adaptive_decisions ORDER BY rowid")]


def test_policy_display_is_off_by_default_and_due_only_below_the_checkpoint():
    off, on = CheckpointPolicy(FIRST), CheckpointPolicy(FIRST, display=True)
    open_at = lambda n: {"command_count": n, "status": "active"}      # noqa: E731
    assert not off.display and not off.display_due(open_at(2), None)
    assert [on.display_due(open_at(n), None) for n in (0, 1, 4, 5, 9)] == [False, True, True, False, False]
    assert not on.display_due(open_at(3), 3) and on.display_due(open_at(4), 3)
    assert not on.display_due({"command_count": 2, "status": "closed"}, None)
    assert on.describe()["display"]["read_by_agent"] is False
    with pytest.raises(ValueError):
        CheckpointPolicy(FIRST, display="yes")


def test_display_rows_cover_only_the_commands_below_the_checkpoint(tmp_path):
    lab = run_v1(tmp_path, display=True)
    rows = lab.rows("SELECT trigger, command_count FROM predictions WHERE session_id=? ORDER BY rowid", SID)
    display = [r["command_count"] for r in rows if r["trigger"] == TRIGGER_DISPLAY]
    assert display == [1, 2, 3, 4]
    agent_path = [(r["trigger"], r["command_count"]) for r in rows if r["trigger"] != TRIGGER_DISPLAY]
    assert agent_path[0] == (TRIGGER_FIRST, FIRST)          # the D-072 checkpoint still fires exactly as before


def test_the_agent_decides_identically_with_display_on_and_off(tmp_path):
    on, off = run_v1(tmp_path / "on", True), run_v1(tmp_path / "off", False)
    assert agent_view(on) == agent_view(off) and len(agent_view(on)) >= len(SCRIPT)
    early = [rules for _, _, rules in agent_view(on)[:FIRST]]
    assert all("S-PO-LABEL" not in r for r in early)        # the Persistence display labels never reached the agent
    trig = lambda lab: [r["trigger"] for r in lab.rows(                                          # noqa: E731
        "SELECT trigger FROM predictions WHERE trigger != ? ORDER BY rowid", TRIGGER_DISPLAY)]
    assert trig(on) == trig(off)


def test_agent_v2_decides_identically_with_display_on_and_off(tmp_path):
    views = []
    for display in (True, False):
        (tmp_path / str(display)).mkdir()
        lab = LabMC(tmp_path / str(display), mode="shadow", checkpoint=CheckpointPolicy(FIRST, display=display))
        lab.send(lab.login())
        for c in SCRIPT:
            lab.send(lab.cmd(c))
        views.append([(d["state_id"], d["selected_action"]) for d in lab.rows(
            "SELECT state_id, selected_action FROM adaptive_decisions ORDER BY rowid")])
        n_display = lab.rows("SELECT COUNT(*) AS n FROM predictions WHERE trigger=?", TRIGGER_DISPLAY)[0]["n"]
        assert n_display == (FIRST - 1 if display else 0)
    assert views[0] == views[1] and views[0]


def test_display_never_runs_on_the_decision_path(tmp_path):
    lab = Lab(tmp_path, checkpoint=CheckpointPolicy(FIRST, display=True))
    lab.send(lab.login(), lab.cmd("uname -a"), lab.cmd("crontab -l"))        # on_commit only, no idle tick yet
    assert lab.rows("SELECT COUNT(*) AS n FROM predictions WHERE trigger=?", TRIGGER_DISPLAY)[0]["n"] == 0
    assert lab.rows("SELECT COUNT(*) AS n FROM adaptive_decisions")[0]["n"] >= 1
    lab.pipe.tick()
    assert lab.rows("SELECT command_count FROM predictions WHERE trigger=?", TRIGGER_DISPLAY) == [{"command_count": 2}]


def test_a_tick_classifies_at_most_the_budgeted_number_of_sessions(tmp_path, monkeypatch):
    monkeypatch.setattr(P, "DISPLAY_TICK_MAX", 1)
    lab = Lab(tmp_path, checkpoint=CheckpointPolicy(FIRST, display=True))
    lab.send(lab.login("s1"), lab.cmd("id", "s1"), lab.login("s2"), lab.cmd("id", "s2"))
    lab.pipe.tick()
    assert lab.rows("SELECT COUNT(*) AS n FROM predictions WHERE trigger=?", TRIGGER_DISPLAY)[0]["n"] == 1
    lab.pipe.tick()
    assert lab.rows("SELECT COUNT(*) AS n FROM predictions WHERE trigger=?", TRIGGER_DISPLAY)[0]["n"] == 2


def test_a_closed_session_gets_no_display_classification(tmp_path):
    lab = Lab(tmp_path, checkpoint=CheckpointPolicy(FIRST, display=True))
    lab.send(lab.login(), lab.cmd("uname -a"), lab.close())
    lab.pipe.tick()
    triggers = [r["trigger"] for r in lab.rows("SELECT trigger FROM predictions ORDER BY rowid")]
    assert TRIGGER_DISPLAY not in triggers and triggers == ["close"]


def test_service_setting_is_off_unless_set():
    assert ServiceSettings.from_env({}).display_classification is False
    assert ServiceSettings.from_env({"DISPLAY_CLASSIFICATION": "1"}).display_classification is True
    assert ServiceSettings.from_env({"DISPLAY_CLASSIFICATION": "0"}).display_classification is False
