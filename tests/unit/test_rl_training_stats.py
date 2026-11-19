"""Phase 13A M4: reference statistics (spec §11.4, §12.5; D-167)."""
import math
import random

import pytest

from ai_core.rl_training import stats as S


def test_student_t_matches_tables():
    assert S.t_quantile(0.975, 3) == pytest.approx(3.182446, abs=1e-5)
    assert S.t_quantile(0.975, 10) == pytest.approx(2.228139, abs=1e-5)
    assert S.t_cdf(2.0, 5) == pytest.approx(0.949030, abs=1e-5)
    assert S.t_cdf(0.0, 7) == pytest.approx(0.5) and S.t_cdf(-1.5, 4) == pytest.approx(1 - S.t_cdf(1.5, 4))


def test_slope_ci_and_paired_bootstrap():
    flat = S.slope_ci([1, 2, 3, 4, 5], [10.0, 10.2, 9.9, 10.1, 10.0])
    assert flat["lo"] <= 0.0 <= flat["hi"]
    rising = S.slope_ci([1, 2, 3, 4, 5], [1.0, 2.0, 3.1, 3.9, 5.0])
    assert rising["lo"] > 0
    b = S.paired_bootstrap([1.0] * 20 + [0.0] * 20, 500, "x")
    assert b["mean"] == 0.5 and b["lo"] < 0.5 < b["hi"]
    with pytest.raises(ValueError):
        S.slope_ci([1, 2], [1, 2])


def _crossed(seed, mu=0.5, sa=1.0, sb=2.0, se=0.5, T=10, fams=4, M=30):
    rng = random.Random(seed)
    families = [f"F{k}" for k in range(fams) for _ in range(M)]
    a = [rng.gauss(0, sa) for _ in range(T)]
    b = [rng.gauss(0, sb) for _ in families]
    return [[mu + a[i] + b[j] + rng.gauss(0, se) for j in range(len(families))] for i in range(T)], families


def test_random_effects_recovers_variance_components_and_agrees_with_the_crossed_bootstrap():
    D, fams = _crossed(1)
    re = S.random_effects(D, fams)
    assert re["var_residual"] == pytest.approx(0.25, rel=0.2) and re["df"] > 1 and not re["variance_truncated"]
    boot = S.crossed_bootstrap(D, fams, 2000, "b")
    sd = math.sqrt(sum((x - sum(boot) / len(boot)) ** 2 for x in boot) / len(boot))
    assert sd == pytest.approx(re["se"], rel=0.25)
    assert S.family_weighted_mean(D, fams) == pytest.approx(re["mu"])


def test_bootstrap_p_holm_and_lower_bound():
    assert S.bootstrap_p_one_sided([1.0] * 99) == 1 / 100
    assert S.bootstrap_p_one_sided([-1.0] * 99) == 1.0
    assert S.holm({"a": 0.01, "b": 0.04, "c": 0.03}) == {"a": 0.03, "c": 0.06, "b": 0.06}
    assert S.lower_bound(list(range(100)), 0.05) == 5


def test_artifact_bootstrap_resamples_scenarios_within_families():
    row, fams = [1.0, 2.0, 3.0, 10.0, 20.0, 30.0], ["A", "A", "A", "B", "B", "B"]
    reps = S.artifact_bootstrap(row, fams, 200, "a")
    assert all(1.0 <= (x - 0) for x in reps) and S.family_weighted_mean([row], fams) == pytest.approx(11.0)
    draws = S.artifact_draws(fams, 5, "a")
    assert all(set(c["A"]) <= {0, 1, 2} and set(c["B"]) <= {3, 4, 5} for c in draws)
