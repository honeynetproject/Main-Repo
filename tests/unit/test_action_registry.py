"""Phase 11: the nine-action registry and the containment boundary (D-029, D-103, D-110).
Standard library only; runs in .venv."""
import re
from pathlib import Path

import pytest

from ai_core.rl import actions as A
from ai_core.rl.actions import REGISTRY, InvalidActionError

ROOT = Path(__file__).resolve().parents[2]

EXPECTED = [  # DECISIONS.md section 4.2 / D-103
    (0, "NO_OP", "none", None),
    (1, "RETURN_TO_SAFE_PROFILE", "set_profile", "SAFE_BASELINE"),
    (2, "PROFILE_A_DEFAULT_LOW_INTERACTION", "set_profile", "PROFILE_A"),
    (3, "PROFILE_B_HIGH_ENGAGEMENT", "set_profile", "PROFILE_B"),
    (4, "PROFILE_C_DELAYED_RESPONSE", "set_profile", "PROFILE_C"),
    (5, "PROFILE_D_DECOY_RICH", "set_profile", "PROFILE_D"),
    (6, "PROFILE_E_VERBOSE_OUTPUT_TELEMETRY", "set_profile", "PROFILE_E"),
    (7, "PROFILE_F_PERSONA_BANNER", "set_profile", "PROFILE_F"),
    (8, "PROFILE_G_CONTEXTUAL_RESPONSES", "set_profile", "PROFILE_G"),
]


def test_nine_actions_with_unchanged_ids_codes_and_effects():
    assert REGISTRY.ids == tuple(range(9)) and len(REGISTRY) == A.N_ACTIONS == 9
    assert [(a.action_id, a.code, a.effect, a.target_profile) for a in REGISTRY] == EXPECTED


def test_names_and_descriptions_follow_the_decision_register():
    names = {a.action_id: a.name for a in REGISTRY}
    assert names[0] == "No-op" and names[1] == "Return-to-safe-profile"
    for i, letter, words in ((2, "A", "Default/Low-Interaction"), (3, "B", "High-Engagement"),
                             (4, "C", "Delayed Response"), (5, "D", "Decoy-Rich"),
                             (6, "E", "Verbose Output/Telemetry"), (7, "F", "Persona/Banner"),
                             (8, "G", "Contextual Responses")):
        assert names[i] == f"Profile {letter} - {words}"
    d = {a.action_id: a.description for a in REGISTRY}
    assert "unchanged" in d[0] and "restricted safe baseline" in d[1] and "baseline response profile" in d[2]
    assert "bounded" in d[4] and "maximum" in d[4]
    assert "audit logging stays enabled" in d[6]
    assert "allowlisted command-response templates" in d[8] and "no arbitrary command execution" in d[8]


def test_phase0_names_are_kept_as_aliases():
    doc = (ROOT / "phase0_contracts/docs/rl-state-action.md").read_text()
    phase0 = {int(i): code for i, code in re.findall(r"^\|\s*(\d)\s*\|\s*`([A-Z_]+)`", doc, re.M)}
    assert phase0 == {a.action_id: a.phase0_code for a in REGISTRY}


def test_noop_safe_baseline_and_profile_a_are_distinct():
    noop, safe, a = REGISTRY.get(0), REGISTRY.get(1), REGISTRY.get(2)
    assert noop.effect == "none" and noop.target_profile is None
    assert safe.target_profile == A.SAFE_BASELINE != a.target_profile == "PROFILE_A"
    assert len({noop.target_profile, safe.target_profile, a.target_profile}) == 3
    assert len({x.target_profile for x in REGISTRY}) == 9          # every action has a distinct outcome


def test_every_action_keeps_audit_logging_and_awaits_the_controller():
    assert all(a.audit_logging == "unchanged" for a in REGISTRY)
    assert all(a.controller_support == "not_implemented" for a in REGISTRY)


@pytest.mark.parametrize("bad", [-1, 9, 100, True, False, 1.0, "1", None])
def test_invalid_action_ids_are_rejected(bad):
    with pytest.raises(InvalidActionError):
        REGISTRY.get(bad)
    with pytest.raises(InvalidActionError):
        REGISTRY.validate(bad)


@pytest.mark.parametrize("params", [{"command": "uname -a"}, {"delay_ms": 10}, {"template": "x"}, "ls", ["x"], 0])
def test_no_action_accepts_parameters_or_command_strings(params):
    for a in REGISTRY:
        with pytest.raises(InvalidActionError):
            REGISTRY.validate(a.action_id, params)
    assert REGISTRY.validate(8, {}) is REGISTRY.get(8) and REGISTRY.validate(8, None) is REGISTRY.get(8)


def test_containment_is_not_in_the_action_space():
    # Effects are only "keep" or "select a predefined profile"; nothing blocks, disconnects or contains.
    assert {a.effect for a in REGISTRY} == {"none", "set_profile"}
    assert set(A.PROFILES) == {a.target_profile for a in REGISTRY if a.target_profile}
    forbidden = re.compile(r"block|terminat|disconnect|kill|contain|firewall", re.I)
    for a in REGISTRY:
        assert not forbidden.search(a.code) and not forbidden.search(a.target_profile or "")
    # no public operation in the RL or observation packages can request containment
    for p in list((ROOT / "ai_core/rl").glob("*.py")) + list((ROOT / "ai_core/observations").glob("*.py")):
        defs = re.findall(r"^\s*def\s+([a-zA-Z_]\w*)", p.read_text(), re.M)
        assert not [d for d in defs if forbidden.search(d)], p


@pytest.mark.parametrize("mutate,msg", [
    (lambda acts: acts[:8], "0..8"),
    (lambda acts: (acts[1], acts[0]) + acts[2:], "0..8"),
    (lambda acts: acts[:2] + (A.ActionSpec(2, "NO_OP", "x", "x", "set_profile", "PROFILE_A", "x"),) + acts[3:], "unique"),
    (lambda acts: acts[:3] + (A.ActionSpec(3, "B", "x", "x", "set_profile", "PROFILE_A", "x"),) + acts[4:], "distinct"),
    (lambda acts: acts[:3] + (A.ActionSpec(3, "B", "x", "x", "set_profile", "BLOCK_IP", "x"),) + acts[4:], "unknown"),
    (lambda acts: acts[:3] + (A.ActionSpec(3, "B", "x", "x", "contain", "PROFILE_B", "x"),) + acts[4:], "only"),
    (lambda acts: acts[:3] + (A.ActionSpec(3, "B", "x", "x", "set_profile", "PROFILE_B", "x", audit_logging="off"),)
     + acts[4:], "only"),
    (lambda acts: (A.ActionSpec(0, "NO_OP", "x", "x", "none", "PROFILE_A", "x"),) + acts[1:], "no target"),
])
def test_registry_refuses_a_malformed_action_table(mutate, msg):
    with pytest.raises(ValueError, match=msg):
        A.ActionRegistry(mutate(A.ACTIONS))


def test_agent_action_space_is_the_registry():
    from ai_core.rl.agent import QLearningAgent
    agent = QLearningAgent(seed=0)
    seen = {agent.select_action(s).action_id for s in range(144) for _ in range(5)}
    assert seen <= set(REGISTRY.ids)
