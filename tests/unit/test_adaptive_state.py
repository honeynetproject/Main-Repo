"""Phase 11 v2: the action registry cdp-actions-v2 and the state encoding cdp-adaptive-state-v1 (AC11v2-2)."""
import importlib.util
import itertools

import pytest

from ai_core.adaptive import actions as A
from ai_core.adaptive import state as S


def test_registry_is_the_cdp_actions_v2_catalogue():
    expected = [(0, "NO_OP", None, None), (1, "RETURN_TO_SAFE_PROFILE", "SAFE_BASELINE", "SAFE"),
                (2, "PROFILE_A_DEFAULT", "PROFILE_A", "BASELINE"), (3, "PROFILE_B_HIGH_ENGAGEMENT", "PROFILE_B", "ENGAGE"),
                (4, "PROFILE_C_DELAYED_RESPONSE", "PROFILE_C", "FRICTION"), (5, "PROFILE_D_DECOY_RICH", "PROFILE_D", "LURE"),
                (6, "PROFILE_E_INFORMATIVE_BREADCRUMBS", "PROFILE_E", "LURE"),
                (7, "PROFILE_F_CONTROLLED_FRICTION", "PROFILE_F", "FRICTION"),
                (8, "PROFILE_G_CONTEXTUAL_RESPONSES", "PROFILE_G", "ENGAGE")]
    assert [(a.action_id, a.code, a.target_profile, a.family) for a in A.ACTIONS] == expected
    assert A.REGISTRY_VERSION == "cdp-actions-v2" and A.REGISTRY.ids == tuple(range(9))
    assert A.ACTIONS[0].effect == "none" and all(a.effect == "set_profile" for a in A.ACTIONS[1:])
    assert not any("CONTAIN" in a.code or "BLOCK" in a.code for a in A.ACTIONS)


def test_no_action_takes_parameters():
    for a in range(9):
        assert A.REGISTRY.validate(a, {}).action_id == a
        with pytest.raises(A.InvalidActionError):
            A.REGISTRY.validate(a, {"delay_ms": 1})
    for bad in (-1, 9, True, 1.0, "1"):
        with pytest.raises(A.InvalidActionError):
            A.REGISTRY.get(bad)


def test_the_controller_uses_this_registry_itself():
    """Phase 15 v2 (D-283): controller/actions_v2.py (the Phase 13 v2 copy) is gone; the controller imports this module,
    so the agent's and the controller's catalogues are one object and cannot drift."""
    import controller.core
    import controller.profiles
    import controller.service
    assert controller.core.actions_v2 is A and controller.profiles.actions_v2 is A and controller.service.actions_v2 is A
    assert controller.service.actions_v2.REGISTRY.snapshot() == A.REGISTRY.snapshot()
    assert importlib.util.find_spec("controller.actions_v2") is None


def test_encoder_is_a_bijection_over_all_540_states():
    domains = [d for _, d in S.FEATURES]
    combos = list(itertools.product(*domains))
    assert len(combos) == S.N_STATES == 540
    ids = [S.encode(dict(zip(S.FEATURE_NAMES, c))) for c in combos]
    assert ids == list(range(540))                       # mixed radix in the listed order, stage most significant
    assert all(S.encode(S.decode(i)) == i for i in range(540))


def test_encoding_formula_matches_the_contract():
    v = {"stage": "POST", "tempo": "INTERACTIVE_LIKE", "last_reaction": "PROGRESSED", "engaged": "YES",
         "profile_family": "LURE", "risk": "RISKY"}
    assert S.encode(v) == (((((2 * 3 + 2) * 3 + 1) * 2 + 1) * 5 + 3) * 2 + 1)


@pytest.mark.parametrize("bad", [-1, 540, True, 1.5, "3", None])
def test_invalid_state_ids_are_refused(bad):
    with pytest.raises(S.StateError):
        S.decode(bad)


def test_invalid_feature_values_are_refused():
    v = S.decode(0)
    with pytest.raises(S.StateError):
        S.encode({**v, "stage": "EXPLOIT"})
    with pytest.raises(S.StateError):
        S.encode({k: v[k] for k in list(v)[:-1]})
    rec = S.observation(v, {"x": 1})
    assert rec["version"] == "cdp-adaptive-state-v1" and rec["state_id"] == 0
