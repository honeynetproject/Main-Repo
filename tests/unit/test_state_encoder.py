"""Phase 11: the 144-state encoding cdp-state-v1 (D-102). Standard library only; runs in .venv."""
import itertools
import json
from pathlib import Path

import pytest

from ai_core.observations import encoder as E
from ai_core.observations.encoder import StateEncodingError, StateFeatures, decode, encode
from ai_core.observations.features import (AttackerProfile, BehavioralRisk, EngagementDepth, ModelConfidence,
                                           SessionPhase, ThreatTier)

ROOT = Path(__file__).resolve().parents[2]
ENUMS = (ThreatTier, SessionPhase, AttackerProfile, BehavioralRisk, EngagementDepth, ModelConfidence)


def every_combination():
    for values in itertools.product(*ENUMS):
        yield StateFeatures(*values)


def test_exactly_144_states_and_the_approved_values():
    assert E.N_STATES == 3 * 3 * 2 * 2 * 2 * 2 == 144
    assert E.FEATURE_NAMES == ("threat_tier", "session_phase", "attacker_profile", "behavioral_risk",
                               "engagement_depth", "model_confidence")
    assert [[m.value for m in e] for e in ENUMS] == [["LOW", "MEDIUM", "HIGH"], ["RECON", "EXPLOIT", "PERSIST"],
                                                    ["AUTOMATED", "HUMAN"], ["SAFE", "RISKY"], ["SHALLOW", "DEEP"],
                                                    ["LOW", "HIGH"]]


def test_all_144_combinations_encode_to_unique_ids_0_to_143():
    ids = [encode(f) for f in every_combination()]
    assert len(ids) == 144 and sorted(ids) == list(range(144))     # no collisions, no gaps


def test_round_trip_for_every_state():
    for f in every_combination():
        assert decode(encode(f)) == f
    for i in range(144):
        assert encode(decode(i)) == i
        assert StateFeatures.from_dict(decode(i).to_dict()) == decode(i)


def test_encoding_formula_and_order():
    for f in every_combination():
        t, p, a, b, e, c = (list(type(v)).index(v) for v in (f.threat_tier, f.session_phase, f.attacker_profile,
                                                             f.behavioral_risk, f.engagement_depth, f.model_confidence))
        assert encode(f) == ((((t * 3 + p) * 2 + a) * 2 + b) * 2 + e) * 2 + c
    assert decode(0).to_dict() == {"threat_tier": "LOW", "session_phase": "RECON", "attacker_profile": "AUTOMATED",
                                   "behavioral_risk": "SAFE", "engagement_depth": "SHALLOW", "model_confidence": "LOW"}
    assert decode(143).to_dict() == {"threat_tier": "HIGH", "session_phase": "PERSIST", "attacker_profile": "HUMAN",
                                     "behavioral_risk": "RISKY", "engagement_depth": "DEEP", "model_confidence": "HIGH"}
    assert decode(1).model_confidence is ModelConfidence.HIGH and decode(48).threat_tier is ThreatTier.MEDIUM


def test_encoding_is_deterministic():
    first = [encode(f) for f in every_combination()]
    assert first == [encode(f) for f in every_combination()]
    assert E.all_states() == tuple(decode(i) for i in range(144))


@pytest.mark.parametrize("bad", [-1, 144, 1000, True, False, 1.0, "3", None])
def test_invalid_state_ids_are_rejected(bad):
    with pytest.raises(StateEncodingError):
        decode(bad)
    with pytest.raises(StateEncodingError):
        E.validate_state_id(bad)


def test_invalid_feature_values_are_rejected():
    good = decode(0)
    with pytest.raises(StateEncodingError):     # a plain string, even a valid one
        StateFeatures("LOW", *(getattr(good, n) for n in E.FEATURE_NAMES[1:]))
    with pytest.raises(StateEncodingError):     # ModelConfidence.LOW == "LOW" but is the wrong feature
        StateFeatures(ModelConfidence.LOW, *(getattr(good, n) for n in E.FEATURE_NAMES[1:]))
    with pytest.raises(StateEncodingError):
        encode({"threat_tier": "LOW"})
    for bad in ({**good.to_dict(), "threat_tier": "CRITICAL"}, {**good.to_dict(), "extra": "x"},
                {k: v for k, v in good.to_dict().items() if k != "model_confidence"},
                {**good.to_dict(), "session_phase": 1}, "LOW", None):
        with pytest.raises(StateEncodingError):
            StateFeatures.from_dict(bad)


def test_encoding_spec_matches_the_code():
    spec = E.encoding_spec()
    assert spec["version"] == "cdp-state-v1" and spec["n_states"] == 144
    assert [f["name"] for f in spec["features"]] == list(E.FEATURE_NAMES)


def test_committed_state_table_evidence_matches_the_code():
    path = ROOT / "docs/phases/evidence/phase11_states.json"
    if not path.exists():
        pytest.skip("evidence not generated yet (scripts/phase11/run_phase11.py states)")
    data = json.loads(path.read_text())
    assert data["encoding"] == E.encoding_spec()
    assert [s["state_id"] for s in data["states"]] == list(range(144))
    assert all(decode(s["state_id"]).to_dict() == s["features"] for s in data["states"])
