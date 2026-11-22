"""Phase 11 v2: the sanitized Phase 5/6 lab capture through real Phase 7 ingestion (one committed batch per line) into
the tracker. Replay convergence: the same events give the same decisions and the same table in act-learn with a
fixed seed (spec §5). The reward is the interface double, so no reward value here means anything [IMPL]."""
from ai_core.adaptive import store as ST
from ai_core.adaptive.agent import AdaptiveAgent, AgentConfig
from ai_core.adaptive.tracker import TransitionTracker
from tests.adaptive_fakes import REWARD, ScriptedController, replay

OUTCOMES = {4: "rejected", 7: "failed", 6: "expired"}      # the rest are applied


def run(fixture, tmp_path, name, seed=20261122, mode="act-learn"):
    agent = AdaptiveAgent(AgentConfig(epsilon_start=0.5, epsilon_floor=0.1, seed=seed))
    tr = TransitionTracker(agent, mode=mode, reward=REWARD)
    ctrl = ScriptedController(OUTCOMES)
    decisions, updates = replay(fixture, tmp_path / f"{name}.sqlite3", tr, controller=ctrl)
    return agent, tr, ctrl, decisions, updates


def strip(d):
    return {k: d[k] for k in ("decision_id", "kind", "state_id", "permitted", "selected_action", "explored")}


def test_replay_converges_to_the_same_decisions_and_table(cowrie_fixture_path, tmp_path):
    a1, _, c1, d1, u1 = run(cowrie_fixture_path, tmp_path, "one")
    a2, _, c2, d2, u2 = run(cowrie_fixture_path, tmp_path, "two")
    assert [strip(d) for d in d1] == [strip(d) for d in d2] and c1.submitted == c2.submitted
    assert u1 == u2
    assert ST.to_document(a1) == ST.to_document(a2)
    a3, *_ = run(cowrie_fixture_path, tmp_path, "three", seed=1)
    assert ST.to_document(a3) != ST.to_document(a1)                   # the seed matters


def test_replay_decision_points_masking_and_transitions(cowrie_fixture_path, tmp_path):
    agent, tr, ctrl, decisions, updates = run(cowrie_fixture_path, tmp_path, "one")
    openings = [d for d in decisions if d["kind"] == "opening"]
    assert len(openings) == 13                                        # 13 sessions log in, one only fails to
    assert len({d["session_id"] for d in openings}) == 13
    assert len(decisions) == 13 + 39                                  # plus one per command batch (39 commands)
    assert all(d["selected_action"] in d["permitted"] and 0 in d["permitted"] for d in decisions)
    assert all(d["features"]["engaged"] == "NO" for d in decisions)   # the capture has no cdp.deception.* events
    # every opened transition is closed: at the next decision or terminally at cowrie.session.closed
    assert len(updates) == len(decisions) == agent.updates
    assert sum(u["terminal"] for u in updates) == 13 and tr.sessions == {}
    for u in updates:
        if u["result"] == "applied":
            assert u["executed_action"] == u["selected_action"] != 0
        else:
            assert u["executed_action"] == 0
    assert {u["result"] for u in updates} >= {"noop", "applied"}


def test_shadow_replay_never_submits_or_learns(cowrie_fixture_path, tmp_path):
    agent, tr, ctrl, decisions, updates = run(cowrie_fixture_path, tmp_path, "s", mode="shadow")
    assert len(decisions) == 52 and updates == [] and ctrl.submitted == [] and agent.updates == 0
    assert {d["features"]["profile_family"] for d in decisions} == {"BASELINE"}
