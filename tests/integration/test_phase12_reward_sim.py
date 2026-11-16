"""Phase 12: the project reward inside the Phase 11 simulator (D-112, D-122 to D-128).

Offline and synthetic: open-loop scripted personas, IoC evidence unavailable, scripted safety
triggers, simulated action outcomes. Simulated results are experimental evidence of the mechanics,
not of real-world deception effectiveness."""
import hashlib
import json
import math
import os
import socket
import subprocess
import sys
from collections import Counter
from pathlib import Path

import pytest

from ai_core.observations.encoder import N_STATES
from ai_core.rl import LearningParams, QLearningAgent, load_qtable, run_simulation, save_qtable
from ai_core.rl import intent_reward as IR
from ai_core.rl.reward import RewardError
from ai_core.rl.reward_scenarios import (PHASE11_PERSONAS, REWARD_SCENARIOS, RISKY_SAFETY_TRIGGER, RewardScriptStep,
                                         Scenario)
from ai_core.rl.scenarios import SCENARIOS, model
from ai_core.sessions.fullsession import build_full_session, clean_full_session

ROOT = Path(__file__).resolve().parents[2]
PHASE11_LOG = "fe6444a66e51485297fcdc97db32c55437023c14a590b0f832d21bce2282f78e"     # phase11_simulator.json
PHASE11_TABLE = "fdd7ab58113a74ea1fe378c8d9cc44ae875f3608a11961fe1e1d88262a009010"


def project_run(seed=11, episodes=80, config=IR.DEFAULT_CONFIG, **kw):
    kw.setdefault("scenarios", REWARD_SCENARIOS)
    return run_simulation(seed=seed, episodes=episodes, reward_source=IR.IntentAwareReward(config),
                          allow_project_reward=True, **kw)


# ---- Phase 11 compatibility ---------------------------------------------------------------------------

def test_phase11_default_path_is_byte_identical_to_its_evidence():
    r = run_simulation(seed=20261116, episodes=500)
    assert (r.log_sha256, r.table_sha256) == (PHASE11_LOG, PHASE11_TABLE)
    s = r.summary()
    assert s["is_project_reward"] is False and "total_reward" not in s and "outcomes" not in s
    assert set(r.episode_summaries[0]) == {"episode_id", "scenario", "steps", "total_test_reward", "terminal_reason"}


def test_test_sources_with_the_flag_behave_exactly_as_phase11():
    r = run_simulation(seed=20261116, episodes=500, allow_project_reward=True)
    assert (r.log_sha256, r.table_sha256) == (PHASE11_LOG, PHASE11_TABLE)


def test_project_reward_needs_the_explicit_flag():
    with pytest.raises(ValueError, match="test reward"):
        run_simulation(seed=0, episodes=1, reward_source=IR.IntentAwareReward())
    assert project_run(episodes=8).summary()["is_project_reward"] is True


@pytest.mark.parametrize("kw", [dict(reject_rate=-0.1), dict(fail_rate=1.5), dict(reject_rate=0.6, fail_rate=0.6),
                                dict(reject_rate=float("nan")), dict(fail_rate=True), dict(allow_project_reward=1)])
def test_invalid_phase12_arguments(kw):
    with pytest.raises(ValueError):
        run_simulation(seed=0, episodes=1, reward_source=IR.IntentAwareReward(),
                       **{"allow_project_reward": True, **kw})


def test_outcome_rates_need_the_project_reward():
    with pytest.raises(ValueError, match="project reward"):
        run_simulation(seed=0, episodes=1, reject_rate=0.1)


def test_safety_trigger_on_the_first_snapshot_is_refused():
    bad = Scenario("bad", "x", (RewardScriptStep(1.0, 1, "id", None, 0.0, ("id",), True),
                                RewardScriptStep(2.0, 2, "id w", None, 0.0, ("id", "w"))))
    with pytest.raises(ValueError, match="first snapshot"):
        project_run(episodes=1, scenarios=(bad,))


# ---- scenarios ----------------------------------------------------------------------------------------

def test_redeclared_personas_equal_the_phase11_originals():
    assert [s.name for s in PHASE11_PERSONAS] == [s.name for s in SCENARIOS]
    for old, new in zip(SCENARIOS, PHASE11_PERSONAS):
        assert old.description == new.description and len(old.steps) == len(new.steps)
        for a, b in zip(old.steps, new.steps):
            assert (a.elapsed_s, a.command_count, a.full_session, a.classification) == \
                   (b.elapsed_s, b.command_count, b.full_session, b.classification), old.name


def test_reward_scenarios_are_consistent_synthetic_and_benign():
    assert [s.name for s in REWARD_SCENARIOS[5:]] == ["repeat_farmer", "long_dwell", "risky_safety_trigger"]
    for sc in REWARD_SCENARIOS:
        prev = None
        for i, st in enumerate(sc.steps):
            assert isinstance(st, RewardScriptStep) and st.commands is not None
            assert st.full_session == build_full_session(st.commands) and st.command_count == len(st.commands)
            assert clean_full_session(st.full_session) == st.full_session.split(" ")
            assert all("example.invalid" in t for t in st.full_session.split(" ") if "http" in t)
            assert all("example.invalid" in c for c in st.commands if "http" in c)
            if prev is not None:
                IR.command_delta(prev, st.commands)                          # cumulative lists only grow
            assert st.safety_trigger is (sc is RISKY_SAFETY_TRIGGER and i == 3)
            prev = st.commands
        assert [s.elapsed_s for s in sc.steps] == sorted(s.elapsed_s for s in sc.steps)
    assert max(s.elapsed_s for s in REWARD_SCENARIOS[5].steps) > 300 and REWARD_SCENARIOS[6].steps[-1].elapsed_s == 900


# ---- reproducibility (P12-11) -------------------------------------------------------------------------

def test_same_seed_gives_byte_identical_logs_and_tables(tmp_path):
    a = project_run(seed=5, log_path=tmp_path / "a.jsonl", reject_rate=0.05, fail_rate=0.05)
    b = project_run(seed=5, log_path=tmp_path / "b.jsonl", reject_rate=0.05, fail_rate=0.05)
    assert (tmp_path / "a.jsonl").read_bytes() == (tmp_path / "b.jsonl").read_bytes()
    assert a.log_sha256 == b.log_sha256 == hashlib.sha256((tmp_path / "a.jsonl").read_bytes()).hexdigest()
    assert a.table_sha256 == b.table_sha256 and a.summary() == b.summary()
    assert project_run(seed=6, reject_rate=0.05, fail_rate=0.05).log_sha256 != a.log_sha256


# ---- transition records -------------------------------------------------------------------------------

def test_every_transition_logs_its_components_and_they_add_up():
    r = project_run(seed=3, episodes=160, reject_rate=0.05, fail_rate=0.05)
    c = IR.DEFAULT_CONFIG
    lo, hi = c.transition_bounds()
    for t in r.transitions:
        bd = t["reward_components"]
        assert t["reward_source"] == "cdp-reward-v1" and bd["total"] == t["reward"]
        assert sum(bd["weighted"].values()) == pytest.approx(t["reward"]) and lo <= t["reward"] <= hi
        assert (bd["episode_id"], bd["step"], bd["state_id"], bd["action_id"]) == \
               (t["episode_id"], t["step"], t["state_id"], t["action_id"])
        assert t["outcome"] == bd["outcome"] and (t["outcome"] is None) == (t["terminal_reason"] == "session_closed")
        if t["action_id"] == 0:
            assert t["outcome"] in ("applied", None)
        if bd["flags"]["action_failed"]:
            assert bd["profile_after"] == bd["profile_before"]
    for e in r.episode_summaries:
        assert e["total_reward"] <= c.episode_positive_max(ioc_available=False) + 1e-9
        assert e["total_reward"] >= c.episode_negative_min(e["transitions"]) - 1e-9
        assert sum(e["weighted_components"].values()) == pytest.approx(e["total_reward"])


def test_logged_q_values_replay_to_the_same_table():
    r = project_run(seed=9, episodes=120)
    fresh = QLearningAgent(LearningParams(), seed=0)
    for t in r.transitions:
        upd = fresh.update(t["state_id"], t["action_id"], t["reward"], t["next_state_id"], t["terminal"])
        assert (upd.previous_q, upd.target, upd.updated_q) == (t["previous_q"], t["target"], t["updated_q"])
    assert fresh.table == r.agent.table


def test_safety_trigger_ends_the_episode_with_no_positive_reward():
    r = project_run(seed=4, episodes=8, scenarios=(RISKY_SAFETY_TRIGGER,))
    by_ep = {}
    for t in r.transitions:
        by_ep.setdefault(t["episode_id"], []).append(t)
    for steps in by_ep.values():
        assert [t["step"] for t in steps] == [0, 1, 2] and steps[-1]["terminal_reason"] == "safety_guard"
        last = steps[-1]
        assert last["terminal"] and last["next_state_id"] is None and last["next_state_features"] is None
        w = last["reward_components"]["weighted"]
        assert w["engagement"] == w["intent"] == w["ioc"] == 0.0 and w["alignment"] <= 0.0 and last["reward"] <= 0.0
    assert {e["terminal_reason"] for e in r.episode_summaries} == {"safety_guard"}


def test_outcome_rates_produce_rejections_and_failures_only_when_asked():
    plain = project_run(seed=2, episodes=160)
    assert set(Counter(t["outcome"] for t in plain.transitions)) <= {"applied", None}
    r1 = project_run(seed=2, episodes=160, reject_rate=0.05, fail_rate=0.05)
    outcomes = Counter(t["outcome"] for t in r1.transitions)
    assert outcomes["rejected"] > 0 and outcomes["failed"] > 0
    assert all(t["reward_components"]["raw"]["action_failure"] == 2.0
               for t in r1.transitions if t["outcome"] in ("rejected", "failed"))


def test_unknown_classification_never_pays_intent_or_becomes_harmless():
    outage = [s for s in REWARD_SCENARIOS if s.name == "classifier_outage"]
    r = project_run(seed=1, episodes=6, scenarios=outage)
    for t in r.transitions:
        bd = t["reward_components"]
        if any(x in bd["reasons"] for x in ("classification_failed", "classification_fallback_uncertain",
                                            "classification_none")):
            assert bd["raw"]["intent"] == 0.0 and "Harmless" not in bd["new_labels"]


def test_repeat_farmer_hits_the_repeat_floor_and_the_engagement_cap():
    farmer = [s for s in REWARD_SCENARIOS if s.name == "repeat_farmer"]
    r = project_run(seed=1, episodes=3, scenarios=farmer, jitter=0.0)
    for e in r.episode_summaries:
        steps = [t["reward_components"] for t in r.transitions if t["episode_id"] == e["episode_id"]]
        assert sum(b["raw"]["repeat"] for b in steps) == -10.0
        assert sum(b["raw"]["engagement"] for b in steps) == pytest.approx(10 * (1 - 5 / 300))


def test_a_shrinking_cumulative_snapshot_stops_the_run_before_the_update():
    bad = Scenario("bad", "commands vanish", (
        RewardScriptStep(1.0, 2, "uname -a id", model(Discovery=0.7), 0.0, ("uname -a", "id")),
        RewardScriptStep(2.0, 1, "uname -a", model(Discovery=0.7), 0.0, ("uname -a",))))
    agent = QLearningAgent(LearningParams(), seed=0)
    with pytest.raises(RewardError, match="lost"):
        run_simulation(seed=0, episodes=1, scenarios=(bad,), agent=agent, reward_source=IR.IntentAwareReward(),
                       allow_project_reward=True)
    assert all(v == 0.0 for row in agent.table.values_copy() for v in row)


def test_project_run_tables_persist_and_reload(tmp_path):
    r = project_run(seed=8, episodes=80)
    save_qtable(tmp_path / "q.json", r.agent.table, r.params)
    loaded = load_qtable(tmp_path / "q.json")
    assert loaded.table == r.agent.table and len(loaded.table.values_copy()) == N_STATES


def test_project_run_has_no_external_side_effects(tmp_path, monkeypatch):
    def forbidden(*a, **k):
        raise AssertionError("the simulator tried to reach outside the process")
    monkeypatch.setattr(socket, "socket", forbidden)
    monkeypatch.setattr(socket, "create_connection", forbidden)
    monkeypatch.setattr(subprocess, "Popen", forbidden)
    monkeypatch.setattr(os, "system", forbidden)
    monkeypatch.chdir(tmp_path)
    assert project_run(episodes=16).transitions and list(tmp_path.iterdir()) == []
    project_run(episodes=2, log_path=tmp_path / "only.jsonl")
    assert [p.name for p in tmp_path.iterdir()] == ["only.jsonl"]
    assert all(json.loads(line)["reward_components"] for line in (tmp_path / "only.jsonl").read_text().splitlines())


def test_phase12_modules_load_no_torch_numpy_or_classifier():
    code = ("import sys, ai_core.rl.intent_reward, ai_core.rl.reward_scenarios; "
            "print(sorted(m for m in sys.modules if m.split('.')[0] in ('torch', 'transformers', 'numpy') "
            "or m.startswith('ai_core.classifier')))")
    out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "[]"


def test_all_rewards_are_finite_over_every_experiment_configuration():
    from ai_core.rl.reward_scenarios import EXPERIMENTS
    for exp in EXPERIMENTS:
        r = project_run(seed=1, episodes=40, config=exp.config, reject_rate=exp.reject_rate, fail_rate=exp.fail_rate)
        assert all(math.isfinite(t["reward"]) for t in r.transitions)
