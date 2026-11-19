"""Phase 13A M1: the isolated agent adapter (D-147, RT-12 option A): contract, RNG state, params, isolation."""
import json
import random
import re
from pathlib import Path

import pytest

from ai_core.rl.agent import LearningParams, QLearningAgent
from ai_core.rl_training import agent_adapter as AA

ROOT = Path(__file__).resolve().parents[2]
PKG = ROOT / "ai_core/rl_training"


def test_contract_holds_for_the_pinned_agent():
    info = AA.check_agent_contract()
    assert info["agent_sha256"] == AA.PINNED_AGENT_SHA256 == "6e59fea93d51d28e85b7ccf0103159757baee55fea6ac491b148c89da732d9cb"
    assert AA.check_agent_contract(QLearningAgent(seed=3))["rng_type"] == "random.Random"


def test_contract_fails_closed_on_a_changed_agent(monkeypatch):
    monkeypatch.setattr(AA, "agent_source_sha256", lambda: "0" * 64)
    with pytest.raises(AA.AgentContractError):
        AA.check_agent_contract()


def test_contract_fails_closed_on_an_unexpected_shape():
    agent = QLearningAgent(seed=3)
    agent._rng = random.SystemRandom()
    with pytest.raises(AA.AgentContractError):
        AA.check_agent_contract(agent)
    agent = QLearningAgent(seed=3)
    agent.params = {"alpha": 0.1}
    with pytest.raises(AA.AgentContractError):
        AA.check_agent_contract(agent)


def test_rng_state_round_trip_through_json_continues_the_exact_sequence():
    a = QLearningAgent(LearningParams(epsilon=0.5), seed=42)
    for s in range(30):
        a.select_action(s)
    saved = json.loads(json.dumps(AA.get_rng_state(a)))
    expected = [a.select_action(s % 144).action_id for s in range(200)]
    b = QLearningAgent(LearningParams(epsilon=0.5), seed=999)
    AA.set_rng_state(b, saved)
    assert [b.select_action(s % 144).action_id for s in range(200)] == expected


@pytest.mark.parametrize("mutate", [
    lambda s: s.pop("gauss_next"),
    lambda s: s.update(format="other"),
    lambda s: s.update(version=True),
    lambda s: s.update(version=2),
    lambda s: s["internal"].pop(),
    lambda s: s["internal"].__setitem__(0, 2 ** 32),
    lambda s: s["internal"].__setitem__(0, True),
    lambda s: s["internal"].__setitem__(-1, 625),
    lambda s: s.update(gauss_next=float("nan")),
])
def test_malformed_rng_states_are_refused_without_touching_the_agent(mutate):
    agent = QLearningAgent(seed=1)
    state = AA.get_rng_state(agent)
    before = agent._rng.getstate()
    mutate(state)
    with pytest.raises(AA.RngStateError):
        AA.set_rng_state(agent, state)
    assert agent._rng.getstate() == before


def test_set_params_validates_and_takes_effect_at_the_next_update():
    agent = QLearningAgent(LearningParams(alpha=0.1), seed=1)
    with pytest.raises(TypeError):
        AA.set_params(agent, {"alpha": 0.5})
    AA.set_params(agent, LearningParams(alpha=0.5, gamma=0.0, epsilon=0.0))
    upd = agent.update(0, 0, 2.0, 1, False)
    assert upd.updated_q == 1.0                                   # 0 + 0.5 * (2 + 0 * max - 0)


def test_only_the_adapter_touches_agent_internals():
    # Spec §6.1: no module but agent_adapter.py may touch ``_rng`` or assign ``.params``. The private attribute is
    # matched wherever it is not part of a longer identifier (``agent._rng``, ``"_rng"``), so the adapter's own
    # public API (get_rng_state / set_rng_state, named by the spec) and the state key ``agent_rng`` stay usable.
    pattern = re.compile(r"(?<![A-Za-z0-9])_rng\b|\.params\s*=(?!=)|setattr\([^)]*['\"]params['\"]|__dict__")
    offenders = []
    for p in sorted(PKG.rglob("*.py")):
        if p.name == "agent_adapter.py":
            continue
        for n, line in enumerate(p.read_text().splitlines(), 1):
            if pattern.search(line):
                offenders.append(f"{p.relative_to(ROOT)}:{n}: {line.strip()}")
    assert offenders == []


def test_the_runner_never_reimplements_selection_or_update():
    src = "\n".join(p.read_text() for p in PKG.rglob("*.py"))
    assert "randrange(N_ACTIONS)" not in src and ".epsilon:" not in src
    runner = (PKG / "runner.py").read_text()
    assert runner.count("agent.select_action(") == 1 and runner.count("agent.update(") == 1
