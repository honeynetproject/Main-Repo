"""MC agent v2, Stage 1b (D-338): the simulator runner scripts/adaptive_v2/sim_mc.py. [IMPL]; numbers are [SIM].
Uses only train-split positions 0-19; never a sealed or pre-registered evaluation range."""
from __future__ import annotations

import hashlib
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "phase13c"))
sys.path.insert(0, str(ROOT / "scripts" / "adaptive_v2"))
import personas as P  # noqa: E402
import sim as S  # noqa: E402
import sim_mc as R  # noqa: E402
from ai_core.adaptive.agent import AdaptiveAgent, AgentConfig  # noqa: E402
from ai_core.adaptive.agent_mc import AdaptiveAgentMC, AgentConfigMC  # noqa: E402
from ai_core.adaptive.tracker import TrackerError, TransitionTracker  # noqa: E402

SPECS = [S.EpisodeSpec(f, s, "train") for f, s, _j in P.instances("train", 20, 0)]


@pytest.fixture(scope="module")
def world():
    return S.World.load()


def table(agent):
    return {s: list(v) for s, v in agent.q.items()}, {s: list(v) for s, v in agent.n.items()}, agent.updates


def learner(seed=1):
    return AdaptiveAgentMC(AgentConfigMC(seed=seed, epsilon_start=1.0, epsilon_floor=0.05, epsilon_decay=0.99))


def test_sim_is_rebound_only_during_a_call(world):
    R.run_episode(world, SPECS[0], policy=learner())
    assert S.TransitionTracker is TransitionTracker
    with pytest.raises(TrackerError):
        R.run_episode(world, SPECS[0], policy=learner(), mode="bogus")
    assert S.TransitionTracker is TransitionTracker
    with R.episode_tracker(True):
        with pytest.raises(R.RunnerError):
            R.run_episode(world, SPECS[0], policy=learner())
    assert S.TransitionTracker is TransitionTracker


def test_a_learning_episode_is_applied_once_at_the_end(world):
    agent = learner()
    out = R.run_episode(world, SPECS[1], policy=agent)
    ep = out["episode"]
    assert out["runner"] == R.RUNNER_VERSION and ep["status"] == "applied" and ep["terminal_reason"] == "session_closed"
    assert agent.updates == ep["steps"] == len(out["decisions"]) == len(out["updates"])
    assert all(u["deferred"] for u in out["updates"]) and out["return"] == pytest.approx(ep["return"], abs=1e-9)
    assert [u["decision_id"] for u in ep["updates"]] == [d["decision_id"] for d in out["decisions"]]


def test_training_is_deterministic(world):
    def train():
        agent = learner(seed=7)
        for spec in SPECS[:12]:
            R.run_episode(world, spec, policy=agent)
        return table(agent)
    a, b = train(), train()
    assert a == b and a[2] > 0


@pytest.mark.parametrize("name", ["rule-v2", "random", "static-a"])
def test_baselines_match_the_v1_tracker_exactly(world, name):
    for spec in SPECS[:4]:
        v1 = S.run_episode(world, spec, policy=S.Policy(name, seed=spec.seed))
        v2 = R.run_episode(world, spec, policy=S.Policy(name, seed=spec.seed))
        assert v2["return"] == v1["return"]
        assert [d["selected_action"] for d in v2["decisions"]] == [d["selected_action"] for d in v1["decisions"]]
        assert [u["reward"] for u in v2["updates"]] == [u["reward"] for u in v1["updates"]]
        assert [u["executed_action"] for u in v2["updates"]] == [u["executed_action"] for u in v1["updates"]]
        assert v2["episode"]["status"] == "not_learning"


def test_greedy_evaluation_never_touches_the_table(world):
    agent = learner(seed=3)
    for spec in SPECS[:5]:
        R.run_episode(world, spec, policy=agent)
    before = table(agent)
    out = R.run_episode(world, SPECS[6], policy=S.Policy("greedy", agent=agent))
    assert table(agent) == before and out["episode"]["status"] == "not_learning"
    assert all(d["explored"] is False for d in out["decisions"])


@pytest.mark.parametrize("mode", ["shadow", "act-frozen"])
def test_shadow_and_frozen_pass_through(world, mode):
    agent = learner()
    before = table(agent)
    out = R.run_episode(world, SPECS[2], policy=agent, mode=mode)
    assert out["updates"] == [] and out["episode"] is None and table(agent) == before
    assert out["decisions"] and all(d["mode"] == mode for d in out["decisions"])


def test_v1_agents_and_mode_none_are_refused_and_v1_runs_are_unchanged(world):
    with pytest.raises(R.RunnerError):
        R.run_episode(world, SPECS[0], policy=AdaptiveAgent())
    with pytest.raises(R.RunnerError):
        R.run_episode(world, SPECS[0], policy=learner(), mode="none")
    v1 = AdaptiveAgent(AgentConfig(seed=1))
    out = S.run_episode(world, SPECS[3], policy=v1)                      # the 13C path, per-window updates
    assert v1.updates == len(out["updates"]) > 0 and all("target" in u for u in out["updates"])


def test_sim_py_is_the_pinned_13c_file():
    doc = __import__("json").loads((ROOT / "docs/phases/evidence/phase12v2_calibration.json").read_text())
    pinned = doc["code_sha256"]["scripts/phase13c/sim.py"]
    assert hashlib.sha256((ROOT / "scripts/phase13c/sim.py").read_bytes()).hexdigest() == pinned
