"""D-167: the numpy planning implementation equals the standard-library reference on identical inputs and
resampling indices (runs where numpy is installed, i.e. `.venv-ml`)."""
import random
import sys
from pathlib import Path

import pytest

np = pytest.importorskip("numpy")
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts/phase13a/planning"))
import stats_np  # noqa: E402

from ai_core.rl_training import stats as S  # noqa: E402


def _data(seed=3, T=6, fams=3, M=7):
    rng = random.Random(seed)
    families = [f"F{k}" for k in range(fams) for _ in range(M)] + ["F9"] * 4          # unequal family sizes
    return [[rng.gauss(0.3, 1) for _ in families] for _ in range(T)], families


def test_crossed_bootstrap_matches_on_shared_draws():
    D, fams = _data()
    draws = S.crossed_draws(len(D), fams, 300, "eq")
    ref = S.crossed_bootstrap(D, fams, 300, "eq", draws=draws)
    got = stats_np.crossed_bootstrap_from_draws(D, fams, draws)
    assert np.allclose(ref, got, atol=1e-12)
    assert stats_np.family_weighted_mean(D, fams) == pytest.approx(S.family_weighted_mean(D, fams), abs=1e-12)


def test_random_effects_and_holm_match():
    D, fams = _data(5)
    ref, got = S.random_effects(D, fams), stats_np.random_effects(D, fams)
    for k in ("mu", "se", "df", "ms_a", "ms_b", "ms_e", "variance_truncated"):
        assert got[k] == pytest.approx(ref[k], rel=1e-10, abs=1e-12)
    p = {"a": 0.01, "b": 0.04, "c": 0.03, "d": 0.2}
    assert list(stats_np.holm(list(p.values()))) == pytest.approx(list(S.holm(p).values()))
