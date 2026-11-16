"""Phase 11: the offline scripted simulator and the reward interface (D-108).
Standard library only; runs in .venv."""
import json
import os
import socket
import subprocess

import pytest

from ai_core.observations.encoder import decode
from ai_core.rl import reward as R
from ai_core.rl.agent import LearningParams, QLearningAgent
from ai_core.rl.scenarios import SCENARIOS, Scenario, ScriptStep, model, scripted_result
from ai_core.rl.simulator import REQUIRED_LOG_FIELDS, run_simulation
from ai_core.sessions.fullsession import clean_full_session


# ---- reproducibility ------------------------------------------------------------------------------

def test_same_seed_gives_byte_identical_logs_and_tables(tmp_path):
    a = run_simulation(seed=2026, episodes=40, log_path=tmp_path / "a.jsonl")
    b = run_simulation(seed=2026, episodes=40, log_path=tmp_path / "b.jsonl")
    assert (tmp_path / "a.jsonl").read_bytes() == (tmp_path / "b.jsonl").read_bytes()
    assert a.log_sha256 == b.log_sha256 and a.table_sha256 == b.table_sha256
    assert a.transitions == b.transitions and a.agent.table == b.agent.table


def test_different_seed_gives_a_different_run():
    a, b = run_simulation(seed=1, episodes=40), run_simulation(seed=2, episodes=40)
    assert a.log_sha256 != b.log_sha256


def test_log_hash_is_the_hash_of_the_written_file(tmp_path):
    import hashlib
    r = run_simulation(seed=5, episodes=10, log_path=tmp_path / "log.jsonl")
    assert hashlib.sha256((tmp_path / "log.jsonl").read_bytes()).hexdigest() == r.log_sha256


# ---- transition log -------------------------------------------------------------------------------

def test_every_transition_has_the_required_fields(tmp_path):
    r = run_simulation(seed=9, episodes=len(SCENARIOS) * 2, log_path=tmp_path / "log.jsonl")
    lines = [json.loads(l) for l in (tmp_path / "log.jsonl").read_text().splitlines()]
    assert lines == list(r.transitions) and len(lines) == sum(len(s.steps) for s in SCENARIOS) * 2
    for t in lines:
        assert all(k in t for k in REQUIRED_LOG_FIELDS)
        assert decode(t["state_id"]).to_dict() == t["state_features"]
        assert 0 <= t["action_id"] <= 8 and t["action_description"]
        assert isinstance(t["reward"], float) and isinstance(t["terminal"], bool)
        if t["terminal"]:
            assert t["next_state_id"] is None and t["terminal_reason"] == "session_closed"
        else:
            assert 0 <= t["next_state_id"] <= 143 and t["terminal_reason"] is None
            assert decode(t["next_state_id"]).to_dict() == t["next_state_features"]
    assert sum(t["terminal"] for t in lines) == len(SCENARIOS) * 2      # exactly one terminal step per episode


def test_logged_q_values_follow_the_update_rule():
    p = LearningParams(alpha=0.3, gamma=0.8, epsilon=0.2)
    r = run_simulation(seed=4, episodes=30, params=p)
    replay = QLearningAgent(p, seed=999)          # replay the logged transitions on a fresh table
    for t in r.transitions:
        assert replay.table.value(t["state_id"], t["action_id"]) == t["previous_q"]
        u = replay.update(t["state_id"], t["action_id"], t["reward"], t["next_state_id"], t["terminal"])
        assert u.updated_q == t["updated_q"] and u.target == t["target"]
    assert replay.table == r.agent.table


def test_step_numbers_and_episode_ids_are_sequential():
    r = run_simulation(seed=3, episodes=6)
    by_episode = {}
    for t in r.transitions:
        by_episode.setdefault(t["episode_id"], []).append(t["step"])
    assert list(by_episode) == [f"ep-3-{i:05d}" for i in range(6)]
    assert all(steps == list(range(len(steps))) for steps in by_episode.values())


def test_max_steps_ends_episodes_with_the_max_steps_reason():
    r = run_simulation(seed=1, episodes=5, max_steps=2)
    terminal = [t for t in r.transitions if t["terminal"]]
    assert len(terminal) == 5 and {t["terminal_reason"] for t in terminal} == {"max_steps"}
    assert all(t["step"] == 1 for t in terminal)
    assert r.summary()["terminal_reasons"] == {"max_steps": 5}


def test_scripted_rewards_are_used_and_labelled_as_test_rewards():
    r = run_simulation(seed=0, episodes=len(SCENARIOS))
    expected = [s.test_reward for sc in SCENARIOS for s in sc.steps]
    assert [t["reward"] for t in r.transitions] == expected
    assert {t["reward_source"] for t in r.transitions} == {"test:scripted-step"}
    assert r.summary()["is_project_reward"] is False and "not of real-world" in r.summary()["note"]


def test_outage_scenario_logs_unknown_classification_explicitly():
    outage = next(s for s in SCENARIOS if s.name == "classifier_outage")
    r = run_simulation(seed=0, episodes=1, scenarios=[outage])
    reasons = [t["classification_reason"] for t in r.transitions]
    assert reasons == ["classification_none", None, "classification_fallback_uncertain", "classification_failed", None]
    unknown = [t for t in r.transitions if not t["classification_available"]]
    assert all(t["state_features"]["model_confidence"] == "LOW" for t in unknown)
    # step 0: nothing known yet -> MEDIUM/RECON; steps 2-3 carry the rule result (Execution -> HIGH, EXPLOIT)
    assert (unknown[0]["state_features"]["threat_tier"], unknown[0]["state_features"]["session_phase"]) == ("MEDIUM", "RECON")
    assert all((t["state_features"]["threat_tier"], t["state_features"]["session_phase"]) == ("HIGH", "EXPLOIT")
               for t in unknown[1:])


# ---- reward interface -----------------------------------------------------------------------------

def test_reward_sources_satisfy_the_interface_and_are_never_project_rewards():
    ctx = R.TransitionContext("ep", 0, 1, 2, 3, False, None, scripted_reward=0.5)
    for src in (R.ScriptedTestReward(), R.TableTestReward({(1, 2): -1.0}), R.ConstantTestReward(0.25)):
        assert isinstance(src, R.RewardSource) and src.is_project_reward is False and src.name.startswith("test:")
    assert R.ScriptedTestReward().reward(ctx) == 0.5
    assert R.TableTestReward({(1, 2): -1.0}).reward(ctx) == -1.0
    assert R.TableTestReward({}, default=0.1).reward(ctx) == 0.1
    assert R.ConstantTestReward(0.25).reward(ctx) == 0.25


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), True, "1", None])
def test_reward_sources_reject_unusable_values(bad):
    with pytest.raises(R.RewardError):
        R.checked_reward(bad)
    with pytest.raises(R.RewardError):
        R.ScriptedTestReward().reward(R.TransitionContext("ep", 0, 1, 2, None, True, "x", scripted_reward=bad))


def test_simulator_refuses_a_project_reward_source():
    class ProjectLike:
        name, is_project_reward = "phase12", True

        def reward(self, ctx):
            return 0.0
    with pytest.raises(ValueError, match="test reward"):
        run_simulation(seed=0, episodes=1, reward_source=ProjectLike())


def test_table_reward_source_drives_learning_towards_the_rewarded_action():
    # gamma=0 isolates the immediate test reward: a tried action with -0.1 drops below the untried zeros,
    # random tie-breaking then tries the others, and action 5 (+1) wins in every well-visited state.
    from collections import Counter
    src = R.TableTestReward({(s, 5): 1.0 for s in range(144)}, default=-0.1)
    r = run_simulation(seed=11, episodes=300, reward_source=src, params=LearningParams(gamma=0.0, epsilon=0.2))
    visits = Counter(t["state_id"] for t in r.transitions)
    well_visited = [s for s, n in visits.items() if n >= 20]
    assert well_visited and all(r.agent.greedy_action(s) == 5 for s in well_visited)


# ---- scenarios ------------------------------------------------------------------------------------

def test_scenario_texts_are_section0_fixed_points_and_benign():
    for sc in SCENARIOS:
        assert len(sc.steps) >= 4
        for st in sc.steps:
            tokens = st.full_session.split(" ")
            assert clean_full_session(st.full_session) == tokens, (sc.name, st.full_session)
            assert all("example.invalid" in t for t in tokens if "http" in t)    # reserved, non-resolving domain
        counts = [st.command_count for st in sc.steps]
        assert counts == sorted(counts) and [st.elapsed_s for st in sc.steps] == sorted(st.elapsed_s for st in sc.steps)


def test_scenarios_cover_all_seven_labels_and_every_result_kind():
    labels, kinds = set(), set()
    for sc in SCENARIOS:
        for st in sc.steps:
            if st.classification is None:
                kinds.add("none")
                continue
            kinds.add(st.classification.kind)
            labels |= {l for l, v in st.classification.scores.items() if v >= 0.5} | set(st.classification.labels)
    assert labels == {"Persistence", "Discovery", "Defense Evasion", "Execution", "Impact", "Other", "Harmless"}
    assert kinds == {"model", "rule", "rule_uncertain", "failed", "none"}


def test_injected_classifier_is_used_instead_of_the_script():
    seen = []

    def classify(row):
        seen.append(row["session_id"])
        return scripted_result(row["session_id"], row["command_count"], model(Impact=0.95),
                               "00000000-0000-4000-8000-000000000001")
    r = run_simulation(seed=0, episodes=2, classify=classify)
    assert len(seen) == len(r.transitions)
    assert {t["state_features"]["threat_tier"] for t in r.transitions} == {"HIGH"}


@pytest.mark.parametrize("kw", [{"seed": "1"}, {"episodes": 0}, {"max_steps": 0}, {"jitter": 1.0}, {"scenarios": []},
                                {"scenarios": [Scenario("empty", "no steps", ())]}])
def test_invalid_simulation_arguments(kw):
    args = {"seed": 1, "episodes": 1, **kw}
    with pytest.raises(ValueError):
        run_simulation(**args)


# ---- no external side effects ---------------------------------------------------------------------

def test_simulation_has_no_external_side_effects(tmp_path, monkeypatch):
    def forbidden(*a, **k):
        raise AssertionError("the simulator tried to reach outside the process")
    monkeypatch.setattr(socket, "socket", forbidden)
    monkeypatch.setattr(socket, "create_connection", forbidden)
    monkeypatch.setattr(subprocess, "Popen", forbidden)
    monkeypatch.setattr(os, "system", forbidden)
    monkeypatch.chdir(tmp_path)
    r = run_simulation(seed=8, episodes=20)                       # no log path: nothing is written
    assert r.transitions and list(tmp_path.iterdir()) == []
    run_simulation(seed=8, episodes=2, log_path=tmp_path / "only.jsonl")
    assert [p.name for p in tmp_path.iterdir()] == ["only.jsonl"]


def test_custom_scenario_and_jitter_are_seed_controlled():
    sc = Scenario("edge", "rate near the 10/minute boundary", (
        ScriptStep(30.0, 5, "uname -a whoami id", model(Discovery=0.9), 0.0),
        ScriptStep(60.0, 10, "uname -a whoami id ls pwd", model(Discovery=0.9), 0.0)))
    a = run_simulation(seed=21, episodes=30, scenarios=[sc], jitter=0.3)
    b = run_simulation(seed=21, episodes=30, scenarios=[sc], jitter=0.3)
    profiles = {t["state_features"]["attacker_profile"] for t in a.transitions}
    assert a.log_sha256 == b.log_sha256 and profiles == {"AUTOMATED", "HUMAN"}    # jitter crosses the boundary
    flat = run_simulation(seed=21, episodes=30, scenarios=[sc], jitter=0.0)
    assert {t["state_features"]["attacker_profile"] for t in flat.transitions} == {"HUMAN"}   # exactly 10/minute
