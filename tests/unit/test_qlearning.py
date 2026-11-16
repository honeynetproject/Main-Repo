"""Phase 11: epsilon-greedy selection and the Bellman update (D-102 as amended by D-110).
Reference values are worked out by hand in the comments. Standard library only; runs in .venv."""
import math
import random
from collections import Counter

import pytest

from ai_core.rl.agent import LearningParams, QLearningAgent, QLearningValueError, QTable


def agent(alpha=0.1, gamma=0.9, epsilon=0.0, seed=0, table=None):
    return QLearningAgent(LearningParams(alpha, gamma, epsilon), seed=seed, table=table)


def table_with(entries):
    values = [[0.0] * 9 for _ in range(144)]
    for (s, a), v in entries.items():
        values[s][a] = v
    return QTable(values)


# ---- parameters -----------------------------------------------------------------------------------

def test_default_parameters_are_the_approved_values():
    p = LearningParams()
    assert (p.alpha, p.gamma, p.epsilon) == (0.1, 0.9, 0.1)
    assert LearningParams(alpha=1, gamma=0, epsilon=1).to_dict() == {"alpha": 1.0, "gamma": 0.0, "epsilon": 1.0}


@pytest.mark.parametrize("kw", [{"alpha": 0.0}, {"alpha": 1.1}, {"alpha": -0.1}, {"gamma": -0.01}, {"gamma": 1.01},
                                {"epsilon": -0.1}, {"epsilon": 1.5}, {"alpha": math.nan}, {"gamma": math.inf},
                                {"epsilon": True}, {"alpha": "0.1"}, {"gamma": None}])
def test_invalid_parameters_are_rejected(kw):
    with pytest.raises(QLearningValueError):
        LearningParams(**kw)


def test_new_table_is_144_by_9_zeros():
    t = QTable()
    assert len(t.values_copy()) == 144 and all(r == [0.0] * 9 for r in t.values_copy())
    assert all(r == [0] * 9 for r in t.visits_copy())


@pytest.mark.parametrize("values", [[[0.0] * 9] * 143, [[0.0] * 8] * 144, [[math.nan] + [0.0] * 8] + [[0.0] * 9] * 143,
                                    [[True] + [0.0] * 8] + [[0.0] * 9] * 143, "x"])
def test_invalid_tables_are_rejected(values):
    with pytest.raises(QLearningValueError):
        QTable(values)


# ---- selection ------------------------------------------------------------------------------------

def test_exploitation_picks_the_highest_q_value():
    a = agent(table=table_with({(5, 3): 0.7, (5, 6): 0.2, (5, 0): -1.0}))
    sel = a.select_action(5)
    assert (sel.action_id, sel.mode, sel.tied_actions) == (3, "exploit", (3,))
    assert sel.q_values[3] == 0.7


def test_ties_are_broken_uniformly_at_random_among_the_tied_actions_only():
    a = agent(table=table_with({(7, 2): 1.0, (7, 5): 1.0, (7, 8): 1.0, (7, 0): 0.5}), seed=123)
    picks = Counter(a.select_action(7).action_id for _ in range(3000))
    assert set(picks) == {2, 5, 8}                           # never a non-maximal action
    assert all(850 < picks[x] < 1150 for x in (2, 5, 8))     # roughly uniform
    assert a.select_action(7).tied_actions == (2, 5, 8)


def test_all_zero_table_does_not_always_choose_noop():
    a = agent(seed=1)
    assert len({a.select_action(0).action_id for _ in range(200)}) == 9


def test_exploration_is_uniform_over_all_nine_actions():
    a = agent(epsilon=1.0, seed=99, table=table_with({(10, 4): 100.0}))
    sels = [a.select_action(10) for _ in range(9000)]
    assert all(s.mode == "explore" for s in sels)
    counts = Counter(s.action_id for s in sels)
    assert set(counts) == set(range(9)) and all(850 < c < 1150 for c in counts.values())


def test_epsilon_zero_never_explores_and_epsilon_controls_the_rate():
    assert all(agent(epsilon=0.0, seed=s).select_action(0).mode == "exploit" for s in range(50))
    a = agent(epsilon=0.25, seed=7)
    rate = sum(a.select_action(3).mode == "explore" for _ in range(8000)) / 8000
    assert 0.22 < rate < 0.28


def test_same_seed_same_choices_different_seed_different_choices():
    def run(seed):
        a = agent(epsilon=0.3, seed=seed)
        return [a.select_action(s % 144).action_id for s in range(300)]
    assert run(42) == run(42)
    assert run(42) != run(43)


def test_selection_does_not_use_the_global_random_generator():
    random.seed(0)
    before = random.getstate()
    agent(epsilon=0.5, seed=1).select_action(0)
    assert random.getstate() == before


def test_rng_draw_order_is_as_documented():
    # One random() for the explore test, then randrange(9) when exploring.
    rng = random.Random(5)
    u = rng.random()
    expected_explore = u < 0.5
    expected_action = rng.randrange(9) if expected_explore else None
    sel = agent(epsilon=0.5, seed=5).select_action(0)
    assert (sel.mode == "explore") == expected_explore
    if expected_explore:
        assert sel.action_id == expected_action


@pytest.mark.parametrize("bad", [-1, 144, True, 1.5, "0", None])
def test_selection_rejects_invalid_states(bad):
    with pytest.raises(QLearningValueError):
        agent().select_action(bad)


# ---- Bellman update: hand-calculated references --------------------------------------------------

def test_positive_reward_terminal():
    a = agent()                                   # Q=0, r=1, terminal: 0 + 0.1*(1 - 0) = 0.1
    u = a.update(0, 0, 1.0, None, True)
    assert (u.previous_q, u.target, u.updated_q) == (0.0, 1.0, pytest.approx(0.1))
    assert a.table.value(0, 0) == pytest.approx(0.1) and a.table.visits(0, 0) == 1


def test_negative_reward_with_bootstrap():
    # Q(s,a)=0.5, r=-1, max Q(s')=2.0: target = -1 + 0.9*2.0 = 0.8; Q = 0.5 + 0.1*(0.8-0.5) = 0.53
    a = agent(table=table_with({(3, 2): 0.5, (9, 4): 2.0, (9, 1): -3.0}))
    u = a.update(3, 2, -1, 9, False)
    assert u.target == pytest.approx(0.8, abs=1e-15) and u.updated_q == pytest.approx(0.53, abs=1e-15)


def test_zero_reward_with_bootstrap():
    # Q=0.2, r=0, max Q(s')=0.4: target = 0.36; Q = 0.2 + 0.1*0.16 = 0.216
    a = agent(table=table_with({(1, 1): 0.2, (2, 7): 0.4}))
    assert a.update(1, 1, 0, 2, False).updated_q == pytest.approx(0.216, abs=1e-15)


def test_negative_terminal_ignores_the_next_state():
    # Q=0.3, r=-2, terminal: target = -2 (no bootstrap even though Q(s') is large); Q = 0.3 + 0.1*(-2.3) = 0.07
    a = agent(table=table_with({(4, 0): 0.3, (5, 0): 100.0}))
    u = a.update(4, 0, -2.0, 5, True)
    assert u.target == -2.0 and u.updated_q == pytest.approx(0.07, abs=1e-15) and u.next_state_id == 5


def test_bootstrap_uses_the_max_over_all_nine_actions_of_the_next_state():
    # D-110: all nine actions are available in every state, so the max is over all nine.
    a = agent(alpha=1.0, gamma=0.5, table=table_with({(20, 8): 4.0, (20, 0): -9.0}))
    assert a.update(10, 3, 1.0, 20, False).updated_q == 1.0 + 0.5 * 4.0


def test_multi_step_sequence_matches_manual_calculation():
    a = agent(alpha=0.5, gamma=0.9)
    # step 1: Q(0,1) = 0 + 0.5*(1 + 0.9*0 - 0) = 0.5
    # step 2: Q(1,2) = 0 + 0.5*(2 + 0.9*0 - 0) = 1.0                     (terminal)
    # step 3: Q(0,1) = 0.5 + 0.5*(1 + 0.9*max Q(1,.)=1.0 - 0.5) = 0.5 + 0.5*1.4 = 1.2
    a.update(0, 1, 1, 1, False)
    a.update(1, 2, 2, None, True)
    u = a.update(0, 1, 1, 1, False)
    assert u.previous_q == 0.5 and u.updated_q == pytest.approx(1.2, abs=1e-15)
    assert a.table.visits(0, 1) == 2 and a.table.visits(1, 2) == 1


@pytest.mark.parametrize("reward", [math.nan, math.inf, -math.inf, True, False, "1", None, [1], 10 ** 400])
def test_invalid_rewards_are_rejected_and_the_table_is_unchanged(reward):
    a = agent(table=table_with({(0, 0): 0.25}))
    before = a.table.values_copy(), a.table.visits_copy()
    with pytest.raises(QLearningValueError):
        a.update(0, 0, reward, 1, False)
    assert (a.table.values_copy(), a.table.visits_copy()) == before


def test_non_finite_result_is_rejected_and_the_table_is_unchanged():
    a = agent(alpha=1.0, gamma=1.0, table=table_with({(1, 0): 1e308}))
    before = a.table.values_copy()
    with pytest.raises(QLearningValueError, match="non-finite"):
        a.update(0, 0, 1e308, 1, False)         # 1e308 + 1e308 overflows to inf
    assert a.table.values_copy() == before


@pytest.mark.parametrize("args", [
    (-1, 0, 0.0, 1, False), (144, 0, 0.0, 1, False), (0, -1, 0.0, 1, False), (0, 9, 0.0, 1, False),
    (0, True, 0.0, 1, False), (0, 0, 0.0, None, False), (0, 0, 0.0, 144, False), (0, 0, 0.0, 1, 1),
    (0, 0, 0.0, 1, None), (0, 0, 0.0, 200, True)])
def test_invalid_update_arguments_are_rejected(args):
    a = agent()
    with pytest.raises(QLearningValueError):
        a.update(*args)
    assert a.table == QTable()


def test_greedy_action_is_deterministic_lowest_id():
    a = agent(table=table_with({(0, 4): 1.0, (0, 6): 1.0}))
    assert a.greedy_action(0) == 4 and a.greedy_action(1) == 0


def test_agent_validates_construction():
    with pytest.raises(QLearningValueError):
        QLearningAgent(params={"alpha": 0.1})
    with pytest.raises(QLearningValueError):
        QLearningAgent(seed="7")
