"""Audit remediation F-04/F-20/F-21 (D-173, D-174, D-178): live policy, checkpoint policy, decision gating."""
import json

import pytest

from ai_core.observations.encoder import N_STATES, StateFeatures, decode, encode
from ai_core.observations.features import BehavioralRisk, SessionPhase
from ai_core.orchestrator.checkpoint import CheckpointPolicy
from ai_core.orchestrator.pipeline import LivePipeline, _usable
from ai_core.orchestrator.policy import DEFAULT_POLICY_PATH, LivePolicy, PolicyError
from ai_core.persistence import connect, init_schema
from tests.conftest import ingest_dicts, make_event


@pytest.fixture(scope="module")
def policy():
    return LivePolicy.load()


def test_committed_policy_is_rb2_and_every_entry_is_a_bound_action(policy):
    assert policy.policy_id == "RB-2"
    doc = policy.doc
    assert {e["action_id"] for e in doc["entries"]} <= {0, 1, 2, 8}
    for s in range(N_STATES):
        f = decode(s)
        want = 1 if f.behavioral_risk is BehavioralRisk.RISKY else (2 if f.session_phase is SessionPhase.RECON else 8)
        assert doc["entries"][s]["action_id"] == want


def test_policy_matches_the_offline_rb2_definition(policy):
    from ai_core.rl_training.policies import myopic_table
    t = myopic_table()
    for s in range(N_STATES):
        f = decode(s)
        assert policy.doc["entries"][s]["action_id"] == t[(f.session_phase.value, f.behavioral_risk.value)]


def test_tampered_policy_is_refused(tmp_path):
    doc = json.loads(DEFAULT_POLICY_PATH.read_text())
    doc["entries"][0]["action_id"] = 5
    p = tmp_path / "p.json"
    p.write_text(json.dumps(doc))
    with pytest.raises(PolicyError, match="SHA-256"):
        LivePolicy.load(p)
    with pytest.raises(PolicyError):
        LivePolicy.load(tmp_path / "missing.json")


def test_selection_is_masked_to_verified_actions(policy):
    risky = next(s for s in range(N_STATES) if decode(s).behavioral_risk is BehavioralRisk.RISKY)
    assert policy.select(risky, {0, 1, 2, 8}).action_id == 1
    sel = policy.select(risky, {0, 2})
    assert (sel.table_action, sel.action_id, sel.masked) == (1, 0, True)       # fallback 1 unsupported -> No-op
    with pytest.raises(PolicyError):
        policy.select(144, {0})


def test_an_unsupported_table_action_is_never_selected(policy):
    for s in range(N_STATES):
        for supported in ({0}, {0, 1}, {0, 2, 8}, {0, 1, 2, 8}):
            assert policy.select(s, supported).action_id in supported | {0}


@pytest.mark.parametrize("session,last,closed,expected", [
    ({"command_count": 14, "status": "active"}, None, False, None),
    ({"command_count": 15, "status": "active"}, None, False, "first_checkpoint"),
    ({"command_count": 16, "status": "active"}, {"command_count": 15, "method": "distilbert", "truncated": 0}, False,
     "growth"),
    ({"command_count": 16, "status": "active"}, {"command_count": 15, "method": "distilbert", "truncated": 1}, False,
     None),
    ({"command_count": 16, "status": "active"}, {"command_count": 15, "method": "rule_fallback", "truncated": None},
     False, "growth"),
    ({"command_count": 15, "status": "active"}, {"command_count": 15, "method": "rule_fallback"}, False, None),
    ({"command_count": 3, "status": "closed"}, None, False, "close"),
    ({"command_count": 3, "status": "closed"}, None, True, None),
    ({"command_count": 0, "status": "closed"}, None, False, None),
])
def test_d072_live_checkpoint_policy(session, last, closed, expected):
    assert CheckpointPolicy().trigger(session, last, closed) == expected


def test_checkpoint_policy_is_configurable_and_validated():
    assert CheckpointPolicy(5).trigger({"command_count": 5, "status": "active"}, None, False) == "first_checkpoint"
    with pytest.raises(ValueError):
        CheckpointPolicy(0)


def test_usable_classification_definition():
    assert _usable({"status": "ok", "predicted_labels": ["Discovery"]})
    assert _usable({"status": "degraded", "predicted_labels": ["Execution"]})
    assert not _usable({"status": "uncertain", "predicted_labels": []})
    assert not _usable({"status": "failed", "predicted_labels": []})


class UncertainRouter:
    """Every classification is 'uncertain' (no label): F-21 says no decision may follow."""

    def classify(self, sid, text, md):
        class R:
            def to_dict(self_inner):
                return {"classification_id": f"c-{sid}-{md.command_count_total}", "status": "uncertain",
                        "method": "rule_fallback", "predicted_labels": [], "schema_version": "1.1"}
        return R()

    def health(self):
        raise AssertionError("unused")


def test_no_decision_before_the_first_usable_classification(tmp_path, policy):
    conn = connect(tmp_path / "p.sqlite3"); init_schema(conn)
    ingest_dicts(conn, [make_event(session="s", ts=f"2026-11-19T10:00:{i:02d}.000000Z", input=f"echo {chr(97 + i)}")
                        for i in range(16)])
    pipe = LivePipeline(conn, router_factory=UncertainRouter, policy=policy, mode="shadow")
    pipe.process(["s"])
    assert conn.execute("SELECT COUNT(*) FROM predictions").fetchone()[0] == 1
    assert conn.execute("SELECT COUNT(*) FROM rl_decisions").fetchone()[0] == 0
    assert pipe.counters["decisions_skipped_before_first_usable_classification"] == 1


def test_a_failing_session_never_stops_the_others(tmp_path, policy, monkeypatch):
    conn = connect(tmp_path / "p.sqlite3"); init_schema(conn)
    pipe = LivePipeline(conn, router_factory=UncertainRouter, policy=policy, mode="shadow")
    monkeypatch.setattr(pipe, "_process_one", lambda sid: (_ for _ in ()).throw(RuntimeError("x")))
    pipe.process(["a", "b"])
    assert pipe.counters["session_errors"] == 2


def test_act_mode_requires_a_controller(tmp_path, policy):
    conn = connect(tmp_path / "p.sqlite3"); init_schema(conn)
    with pytest.raises(ValueError):
        LivePipeline(conn, router_factory=UncertainRouter, policy=policy, mode="act")


def test_service_settings_fall_back_safely():
    from ai_core.service import ServiceSettings
    s = ServiceSettings.from_env({"ORCHESTRATOR_MODE": "act"})                 # act without a controller URL
    assert s.mode == "shadow" and "ORCHESTRATOR_MODE_act_without_CONTROLLER_URL" in s.warnings
    s = ServiceSettings.from_env({"ORCHESTRATOR_MODE": "bogus", "API_PORT": "99999"})
    assert s.mode == "shadow" and s.api_port == 8000 and len(s.warnings) == 2
