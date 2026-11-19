"""Phase 13A M1: counter-based random streams (spec §6.4) and alpha/epsilon schedules (D-146)."""
import math

import pytest

from ai_core.rl_training.outcomes import UniformRateOutcomes
from ai_core.rl_training.schedules import alpha_for, epsilon_at
from ai_core.rl_training.streams import episode_random, step_random


def draws(rng, n=5):
    return [rng.random() for _ in range(n)]


def test_episode_streams_are_reproducible_and_independent():
    assert draws(episode_random(7, "scenario", 3)) == draws(episode_random(7, "scenario", 3))
    distinct = {tuple(draws(episode_random(7, s, 3))) for s in ("scenario", "generator", "timing", "ids")}
    assert len(distinct) == 4
    assert draws(episode_random(7, "timing", 3)) != draws(episode_random(7, "timing", 4))
    assert draws(episode_random(7, "timing", 3)) != draws(episode_random(8, "timing", 3))


def test_step_streams_are_per_episode_and_step():
    assert draws(step_random(7, "outcome", 2, 5)) == draws(step_random(7, "outcome", 2, 5))
    assert draws(step_random(7, "outcome", 2, 5)) != draws(step_random(7, "outcome", 2, 6))
    assert draws(step_random(7, "outcome", 2, 5)) != draws(step_random(7, "reaction", 2, 5))


@pytest.mark.parametrize("call", [lambda: episode_random(7, "outcome", 0), lambda: step_random(7, "ids", 0, 0),
                                  lambda: episode_random(True, "ids", 0), lambda: episode_random(7, "ids", -1),
                                  lambda: step_random(7, "outcome", 0, -1)])
def test_invalid_stream_requests_are_rejected(call):
    with pytest.raises(ValueError):
        call()


def test_counter_outcomes_do_not_depend_on_history_and_deterministic_outcomes_draw_nothing():
    m = UniformRateOutcomes(0.3, 0.3, master_seed=11, sequential=False)
    first = [m.outcome(5, 4, s) for s in range(6)]
    for _ in range(50):                                   # any amount of other use changes nothing
        m.outcome(3, 9, 2)
    assert [m.outcome(5, 4, s) for s in range(6)] == first
    assert m.outcome(0, 4, 2) == ("applied", None)        # No-op never draws
    zero = UniformRateOutcomes(0.0, 0.0, master_seed=11, sequential=False)
    assert all(zero.outcome(a, 1, 1) == ("applied", None) for a in range(9))


def test_sequential_outcomes_reproduce_phase12_semantics():
    import random
    m = UniformRateOutcomes(0.0, 0.0, master_seed=20261116, sequential=True)
    m.outcome(3, 0, 0)
    m.outcome(0, 0, 1)                                    # No-op: no draw (D-122)
    ref = random.Random("20261116:outcomes")
    ref.random()
    assert m._generator.random() == ref.random()               # actions 1-8 advance the stream even at zero rates


def test_epsilon_schedules():
    const = {"kind": "constant", "value": 0.1}
    assert epsilon_at(const, 0) == epsilon_at(const, 10 ** 6) == 0.1
    lin = {"kind": "linear_decay", "start": 1.0, "end": 0.05, "decay_episodes": 100}
    assert epsilon_at(lin, 0) == 1.0 and epsilon_at(lin, 100) == 0.05 and epsilon_at(lin, 5000) == 0.05
    assert math.isclose(epsilon_at(lin, 50), 0.525)
    exp = {"kind": "exponential_decay", "start": 0.3, "end": 0.01, "decay_episodes": 80}
    assert epsilon_at(exp, 0) == 0.3 and math.isclose(epsilon_at(exp, 80), 0.01) and epsilon_at(exp, 9999) <= 0.3
    assert math.isclose(epsilon_at(exp, 40), math.sqrt(0.3 * 0.01))
    seq = [epsilon_at(exp, i) for i in range(0, 120, 7)]
    assert seq == sorted(seq, reverse=True) and all(0.01 <= e <= 0.3 for e in seq)


def test_alpha_schedules():
    assert alpha_for({"kind": "constant", "value": 0.2}, 999) == 0.2
    vc = {"kind": "visit_count", "omega": 0.8}
    assert alpha_for(vc, 0) == 1.0
    assert alpha_for(vc, 3) == 1.0 / 4.0 ** 0.8
    assert all(0.0 < alpha_for(vc, n) <= 1.0 for n in (0, 1, 10, 10 ** 6))
