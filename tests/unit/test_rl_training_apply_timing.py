"""Phase 13A M2: delayed-change semantics cdp-apply-timing-v1 (T-RT02-6). Grid levels of d are approved at G2;
these tests cover d = 0..3."""
import pytest

from ai_core.rl_training.apply_timing import ApplyTiming

DELAYS = (0, 1, 2, 3)


@pytest.mark.parametrize("d", DELAYS)
def test_creation_and_effect_point(d):
    t = ApplyTiming(d)
    t.on_decision("applied", "PROFILE_G")
    assert t.state.pending == ("PROFILE_G", d) and t.effective == "PROFILE_A"
    profiles = t.run_commands(["c"] * (d + 2))
    assert profiles == ["PROFILE_A"] * d + ["PROFILE_G", "PROFILE_G"]
    assert t.pending is None and t.effective == "PROFILE_G"


@pytest.mark.parametrize("d", DELAYS)
def test_count_carries_across_steps(d):
    t = ApplyTiming(d)
    t.on_decision("applied", "SAFE_BASELINE")
    seen = []
    for step_commands in (["a"], [], ["b"], ["c", "d"], ["e"]):        # steps with fewer than d commands
        seen += t.run_commands(step_commands)
    assert seen == (["PROFILE_A"] * d + ["SAFE_BASELINE"] * 5)[:5]


@pytest.mark.parametrize("d", (1, 2, 3))
def test_same_target_reapply_does_not_reset(d):
    t = ApplyTiming(d)
    t.on_decision("applied", "PROFILE_G")
    t.run_commands(["x"])
    remaining = t.pending[1]
    t.on_decision("applied", "PROFILE_G")
    assert t.pending == ("PROFILE_G", remaining)


@pytest.mark.parametrize("d", (1, 2, 3))
def test_reapplying_the_effective_profile_discards_the_pending_change(d):
    t = ApplyTiming(d)
    t.on_decision("applied", "PROFILE_G")
    t.on_decision("applied", "PROFILE_A")                               # A is the effective profile
    assert t.pending is None
    assert t.run_commands(["x"] * 4) == ["PROFILE_A"] * 4


@pytest.mark.parametrize("d", (1, 2, 3))
def test_a_different_target_replaces_the_pending_change(d):
    t = ApplyTiming(d)
    t.on_decision("applied", "PROFILE_G")
    t.run_commands(["x"])
    t.on_decision("applied", "SAFE_BASELINE")
    assert t.pending == ("SAFE_BASELINE", d)


@pytest.mark.parametrize("d", DELAYS)
@pytest.mark.parametrize("outcome, target", [("applied", None), ("rejected", "PROFILE_B"), ("failed", "PROFILE_A"),
                                             ("expired", "SAFE_BASELINE"), (None, "PROFILE_G"), (None, None)])
def test_noop_rejected_failed_expired_and_closing_never_touch_the_pending_change(d, outcome, target):
    t = ApplyTiming(d)
    t.on_decision("applied", "PROFILE_G")
    before = t.state
    t.on_decision(outcome, target)
    assert t.state == before
    assert t.run_commands(["c"] * (d + 1))[-1] == "PROFILE_G"


@pytest.mark.parametrize("d", DELAYS)
def test_session_end_discards_the_pending_change(d):
    t = ApplyTiming(d)
    t.on_decision("applied", "PROFILE_G")
    t.end_session()
    assert t.pending is None
    with pytest.raises(RuntimeError):
        t.before_command()


def test_invalid_delay():
    for bad in (-1, 1.0, True):
        with pytest.raises(ValueError):
            ApplyTiming(bad)
