"""Agent v2 (D-330, D-334): the Monte-Carlo update, its configuration, purity and idempotence of a plan, and that
selection is v1's. Pre-registration docs/phases/MC_V2_PREREGISTRATION.md §3 E3."""
import hashlib
import math
import random

import pytest

from ai_core.adaptive import agent as G
from ai_core.adaptive import agent_mc as M
from ai_core.adaptive import store
from ai_core.adaptive.state import StateError


def test_versions_and_configuration_have_no_gamma():
    assert M.AGENT_VERSION == "cdp-adaptive-agent-v2" != G.AGENT_VERSION
    c = M.AgentConfigMC()
    assert "gamma" not in c.to_dict() and c.alpha_power == 0.9 and c.alpha_mode == "visit"
    assert c.sha256() == hashlib.sha256(G.canonical_json(c.to_dict())).hexdigest()
    assert c.sha256() != G.AgentConfig().sha256()
    with pytest.raises(TypeError):
        M.AgentConfigMC(gamma=0.9)


@pytest.mark.parametrize("bad", [{"alpha_mode": "x"}, {"alpha_power": 0.4}, {"alpha": 0}, {"epsilon_start": 1.5},
                                 {"epsilon_floor": 0.3, "epsilon_start": 0.2}, {"seed": True}, {"alpha": True}])
def test_configuration_is_validated(bad):
    with pytest.raises(G.AgentError):
        M.AgentConfigMC(**bad)


def test_v1_configuration_and_one_step_update_are_refused():
    with pytest.raises(G.AgentError):
        M.AdaptiveAgentMC(G.AgentConfig())
    with pytest.raises(G.AgentError):
        M.AdaptiveAgentMC().update(0, 0, 1.0, None, None, True)


def test_every_visit_forward_update_by_hand():
    a = M.AdaptiveAgentMC()
    plan = a.apply_episode([(5, 3, 1.0), (7, 0, -0.5), (5, 3, 2.0)])
    r = plan.records
    assert [x["target"] for x in r] == [2.5, 1.5, 2.0]                   # undiscounted return-to-go
    assert [x["alpha"] for x in r] == [1.0, 1.0, 1 / 2 ** 0.9]           # alpha read before N increments
    assert r[0]["new_q"] == 2.5 and r[2]["old_q"] == 2.5                 # the second visit sees the first
    assert a.q[5][3] == 2.5 + (2.0 - 2.5) / 2 ** 0.9 and a.n[5][3] == 2
    assert a.q[7][0] == 1.5 and a.n[7][0] == 1
    assert a.updates == 3 and plan.updates_before == 0 and plan.updates_after == 3


def test_targets_are_exact_suffix_sums():
    a = M.AdaptiveAgentMC(M.AgentConfigMC(alpha_mode="constant", alpha=1.0))
    rewards = [0.1, 0.2, 0.3, 1e16, -1e16]
    plan = a.plan_episode([(1, 0, r) for r in rewards])
    assert [x["target"] for x in plan.records] == [math.fsum(rewards[t:]) for t in range(5)]


def test_visit_alpha_continues_from_existing_counts():
    a = M.AdaptiveAgentMC(q={4: [0.0] * 9}, n={4: [20] + [0] * 8})       # the warm-start visit cap
    rec = a.plan_episode([(4, 0, 3.0)]).records[0]
    assert rec["alpha"] == 1 / 21 ** 0.9 and rec["new_q"] == 0.0 + rec["alpha"] * (3.0 - 0.0) and rec["visits"] == 21


def test_plan_is_pure_and_apply_is_idempotent():
    a = M.AdaptiveAgentMC(M.AgentConfigMC(seed=3), q={2: [1.0] * 9}, n={2: [1] * 9}, updates=10)
    before = ({s: list(v) for s, v in a.q.items()}, {s: list(v) for s, v in a.n.items()}, a.updates, a.rng.getstate())
    plan = a.plan_episode([(2, 1, 0.5), (3, 0, 0.25)])
    assert ({s: list(v) for s, v in a.q.items()}, {s: list(v) for s, v in a.n.items()}, a.updates,
            a.rng.getstate()) == before
    a.apply(plan)
    snap = ({s: list(v) for s, v in a.q.items()}, {s: list(v) for s, v in a.n.items()}, a.updates)
    a.apply(plan)                                                        # second application: no change
    assert ({s: list(v) for s, v in a.q.items()}, {s: list(v) for s, v in a.n.items()}, a.updates) == snap
    assert a.updates == 12 and set(plan.post) == {2, 3}


def test_a_stale_plan_is_refused():
    a = M.AdaptiveAgentMC()
    stale = a.plan_episode([(1, 0, 1.0)])
    a.apply_episode([(2, 0, 1.0)])
    with pytest.raises(G.AgentError):
        a.apply(stale)


@pytest.mark.parametrize("steps", [[], [(540, 0, 1.0)], [(1, 9, 1.0)], [(1, True, 1.0)], [(1, 0, float("nan"))],
                                   [(1, 0, True)], [(1, 0)], [None]])
def test_bad_episodes_are_refused(steps):
    with pytest.raises((G.AgentError, StateError)):
        M.AdaptiveAgentMC().plan_episode(steps)


def test_selection_is_v1_selection():
    rng = random.Random(7)
    q = {s: [rng.choice([0.0, 1.0, 2.0]) for _ in range(9)] for s in range(0, 540, 7)}
    n = {s: [0] * 9 for s in q}
    v1 = G.AdaptiveAgent(G.AgentConfig(seed=5, epsilon_start=0.5, epsilon_floor=0.1), q=q, n=n, updates=3)
    v2 = M.AdaptiveAgentMC(M.AgentConfigMC(seed=5, epsilon_start=0.5, epsilon_floor=0.1), q=q, n=n, updates=3)
    for i in range(500):
        s, p = rng.choice(sorted(q)), sorted({0, *rng.sample(range(1, 9), rng.randint(0, 8))})
        assert v1.select(s, p, explore=i % 2 == 0) == v2.select(s, p, explore=i % 2 == 0)
    assert v1.epsilon() == v2.epsilon()


def test_v1_store_refuses_a_v2_agent_version():
    doc = store.to_document(G.AdaptiveAgent())
    doc["versions"] = {**doc["versions"], "agent": M.AGENT_VERSION}
    body = {k: v for k, v in doc.items() if k != "payload_sha256"}
    doc["payload_sha256"] = hashlib.sha256(G.canonical_json(body)).hexdigest()
    with pytest.raises(store.IncompatibleError):
        store.from_document(doc)
