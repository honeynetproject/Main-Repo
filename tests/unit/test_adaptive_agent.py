"""Phase 11 v2: decision points, P(s) masking and the cdp-adaptive-agent-v1 learner (AC11v2-3)."""
import random

import pytest

from ai_core.adaptive import agent as G
from ai_core.adaptive import decision_points as D
from tests.adaptive_fakes import HEALTH


def e(kind):
    return {"source_event_type": f"cowrie.{kind}"}


# ---- decision points -------------------------------------------------------------------------------------------------

def test_opening_needs_a_login_success_and_happens_once():
    assert D.decision_kind([e("session.connect")], [e("session.connect")], opened=False) is None
    assert D.decision_kind([e("login.success")], [e("login.success")], opened=False) == "opening"
    both = [e("login.success"), e("command.input")]
    assert D.decision_kind(both, both, opened=False) == "opening"          # one decision per batch
    assert D.decision_kind(both, [e("client.size")], opened=True) is None
    assert D.decision_kind(both, [e("command.input"), e("command.input")], opened=True) == "command"


# ---- permitted set ---------------------------------------------------------------------------------------------------

def test_permitted_set_follows_the_published_mask_and_always_holds_no_op():
    h = {**HEALTH, "mask": {"SAFE": [0, 3, 5], "RISKY": [1, 2]}, "mask_when_risk_unknown": [2]}
    assert D.permitted_set(h, "SAFE") == {0, 3, 5}
    assert D.permitted_set(h, "RISKY") == {0, 1}            # 2 re-selects PROFILE_A, the profile of no entry
    assert D.permitted_set(h, None) == {0}
    assert D.permitted_set(h, "RISKY", active_profile="SAFE_BASELINE") == {0, 2}
    assert D.permitted_set(HEALTH, "SAFE", active_profile="PROFILE_D") == set(range(9)) - {5}


@pytest.mark.parametrize("health", [None, {}, {"mask": "x"}, {"mask": {"SAFE": [0, 9]}}, {"mask": {"SAFE": [True]}},
                                    {"mask": {"RISKY": [0, 1]}}, "health"])
def test_permitted_set_fails_closed(health):
    assert D.permitted_set(health, "SAFE") == {0}


def test_switch_limit_view():
    lim = HEALTH["switch_limit"]
    assert D.switch_allowed(lim, last_change=None, commands_now=0, time_now_us=0)          # opening change
    assert D.switch_allowed(None, last_change=(0, 0), commands_now=0, time_now_us=0)       # no limit published
    assert not D.switch_allowed(lim, last_change=(3, 0), commands_now=4, time_now_us=9_000_000)   # 1 command
    assert not D.switch_allowed(lim, last_change=(3, 0), commands_now=5, time_now_us=4_999_999)   # < 5 s
    assert D.switch_allowed(lim, last_change=(3, 0), commands_now=5, time_now_us=5_000_000)
    assert not D.switch_allowed({"min_commands_between_changes": 2}, last_change=(0, 0), commands_now=9,
                                time_now_us=10 ** 9)                                       # malformed: no change
    assert D.permitted_set(HEALTH, "SAFE", switch_ok=False) == {0}


# ---- selection -----------------------------------------------------------------------------------------------------

def test_selection_never_leaves_the_permitted_set():
    rnd = random.Random(7)
    agent = G.AdaptiveAgent(G.AgentConfig(epsilon_start=1.0, epsilon_floor=0.3, seed=3))
    for s in range(540):
        agent.q[s] = [rnd.uniform(-5, 5) for _ in range(9)]
        agent.n[s] = [0] * 9
    for _ in range(3000):
        p = {0} | set(rnd.sample(range(1, 9), rnd.randint(0, 8)))
        for explore in (True, False):
            assert agent.select(rnd.randrange(540), p, explore=explore)["action"] in p


def test_no_op_only_always_gives_no_op_and_p_must_hold_no_op():
    agent = G.AdaptiveAgent(G.AgentConfig(epsilon_start=1.0))
    assert {agent.select(0, {0}, explore=True)["action"] for _ in range(50)} == {0}
    for bad in ({1, 2}, {0, 9}, set(), {0, True}):
        with pytest.raises(G.AgentError):
            agent.select(0, bad, explore=False)


def test_greedy_takes_the_masked_best_and_breaks_ties_with_its_own_rng():
    agent = G.AdaptiveAgent(G.AgentConfig(seed=1), q={4: [0, 9, 1, 5, 5, 0, 0, 0, 0]}, n={4: [0] * 9})
    assert agent.select(4, {0, 2, 3}, explore=False)["action"] == 3        # 1 has the global max but is masked
    picks = {agent.select(4, {0, 3, 4}, explore=False)["action"] for _ in range(200)}
    assert picks == {3, 4}                                                 # a 5-5 tie, both chosen


def test_epsilon_schedule_and_greedy_modes():
    a = G.AdaptiveAgent(G.AgentConfig(epsilon_start=0.2, epsilon_floor=0.05, epsilon_decay=0.5))
    assert a.epsilon() == 0.2
    a.updates = 1
    assert a.epsilon() == 0.1
    a.updates = 10
    assert a.epsilon() == 0.05
    assert a.select(0, range(9), explore=False)["epsilon"] == 0.0


def test_exploration_rate_is_epsilon():
    agent = G.AdaptiveAgent(G.AgentConfig(epsilon_start=0.2, epsilon_floor=0.2, seed=11))
    explored = sum(agent.select(0, range(9), explore=True)["explored"] for _ in range(20000))
    assert 0.18 < explored / 20000 < 0.22


def test_same_seed_same_selections():
    def run(seed):
        a = G.AdaptiveAgent(G.AgentConfig(epsilon_start=0.5, epsilon_floor=0.5, seed=seed))
        return [a.select(i % 540, range(9), explore=True)["action"] for i in range(500)]
    assert run(5) == run(5) and run(5) != run(6)


# ---- update --------------------------------------------------------------------------------------------------------

def test_bellman_update_matches_a_reference_computation():
    cfg = G.AgentConfig(gamma=0.9)
    a = G.AdaptiveAgent(cfg, q={1: [0.0] * 9, 2: [0.0, 4.0, 10.0, -1, 0, 0, 0, 0, 0]},
                        n={1: [0, 0, 0, 3, 0, 0, 0, 0, 0], 2: [0] * 9})
    a.q[1][3] = 2.0
    rec = a.update(1, 3, 1.5, 2, {0, 1, 3}, terminal=False)      # max over P(s') = {0,1,3} is 4.0, not the masked 10
    target = 1.5 + 0.9 * 4.0
    alpha = 1 / (1 + 3) ** 0.8
    assert rec["target"] == pytest.approx(target) and rec["alpha"] == pytest.approx(alpha)
    assert a.q[1][3] == pytest.approx(2.0 + alpha * (target - 2.0)) and a.n[1][3] == 4 and a.updates == 1
    assert rec["old_q"] == 2.0 and rec["new_q"] == a.q[1][3] and rec["visits"] == 4


def test_terminal_target_is_the_reward_and_first_visit_alpha_is_one():
    a = G.AdaptiveAgent()
    rec = a.update(7, 0, -1.25, None, None, terminal=True)
    assert rec["target"] == -1.25 and rec["alpha"] == 1.0 and a.q[7][0] == -1.25 and rec["next_state_id"] is None


def test_constant_alpha():
    a = G.AdaptiveAgent(G.AgentConfig(alpha_mode="constant", alpha=0.1))
    a.update(0, 2, 10.0, None, None, terminal=True)
    a.update(0, 2, 10.0, None, None, terminal=True)
    assert a.q[0][2] == pytest.approx(1.0 + 0.1 * 9.0)


@pytest.mark.parametrize("kw", [dict(executed=9), dict(executed=True), dict(reward=float("nan")),
                                dict(reward=float("inf")), dict(state_id=540)])
def test_update_refuses_bad_input(kw):
    args = {"state_id": 0, "executed": 1, "reward": 0.0, "next_state": None, "next_permitted": None,
            "terminal": True, **kw}
    with pytest.raises(ValueError):
        G.AdaptiveAgent().update(**args)


@pytest.mark.parametrize("kw", [dict(gamma=1.5), dict(alpha_mode="adam"), dict(alpha=0), dict(epsilon_floor=0.5),
                                dict(seed=1.5), dict(epsilon_decay=-1)])
def test_config_validation(kw):
    with pytest.raises(G.AgentError):
        G.AgentConfig(**kw)


def test_config_hash_identifies_the_configuration():
    assert G.AgentConfig().sha256() == G.AgentConfig().sha256() != G.AgentConfig(gamma=0.8).sha256()
