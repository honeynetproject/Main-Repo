"""Phase 13A M2: artifact validator and fail-closed decision function (spec §13.2 T-S4, §14.3; AC-9, AC-10)."""
import json
from pathlib import Path

import pytest

from ai_core.observations.encoder import N_STATES, decode
from ai_core.observations.features import BehavioralRisk
from ai_core.rl.agent import LearningParams, QTable
from ai_core.rl.store import build_payload
from ai_core.rl_training import validator as V
from ai_core.rl_training.canonical import canonical_bytes, sha256_json
from ai_core.rl_training.decision import DecisionFunction

ROOT = Path(__file__).resolve().parents[2]


def trained_table():
    values = [[0.0] * 9 for _ in range(N_STATES)]
    visits = [[0] * 9 for _ in range(N_STATES)]
    for s in range(0, N_STATES, 5):
        values[s] = [0.1 * ((s + a) % 7) for a in range(9)]
        visits[s] = [40] * 9
    return QTable(values, visits)


@pytest.fixture
def bundle(tmp_path):
    V.write_bundle(tmp_path / "b", trained_table(), alpha=0.1, gamma=0.9, date_yyyymmdd="20261118")
    return tmp_path / "b"


def edit_json(path: Path, fn, *, resign_policy=False):
    d = json.loads(path.read_text())
    fn(d)
    if resign_policy:
        d["sha256"] = sha256_json({k: v for k, v in d.items() if k != "sha256"})
    path.write_bytes(canonical_bytes(d) + b"\n")


def deployment_resign(b: Path):
    pol = json.loads((b / "policy_table.json").read_text())
    edit_json(b / "deployment.json", lambda d: d.update(policy_table_sha256=pol["sha256"]))


def test_a_valid_bundle_validates_and_loads(bundle):
    v = V.validate_bundle(bundle)
    assert v.ok and v.cause is None and v.deployment["epsilon"] == 0.0 and v.deployment["learning"] is False
    df = DecisionFunction.load(bundle)
    assert df.mode == "policy_table" and not df.degraded and V.POLICY_ID.match(df.policy_id)
    assert {df.decide(s).action_id for s in range(N_STATES)} <= {0, 1, 2, 8}
    assert json.loads((bundle / "qtable.json").read_text())["params"]["epsilon"] == 0.0


def tamper_cases():
    def missing(b):
        (b / "policy_table.json").unlink()

    def bad_json(b):
        (b / "deployment.json").write_text("{not json")
        V.write_sums(b)

    def bad_sum(b):
        (b / "deployment.json").write_text((b / "deployment.json").read_text() + " ")

    def eps(b):
        edit_json(b / "deployment.json", lambda d: d.update(epsilon=0.1))
        V.write_sums(b)

    def qeps(b):
        st = json.loads((b / "qtable.json").read_text())
        payload = build_payload(trained_table(), LearningParams(epsilon=0.1))
        (b / "qtable.json").write_bytes(canonical_bytes(payload) + b"\n")
        V.write_sums(b)

    def entry(b):
        edit_json(b / "policy_table.json", lambda d: d["entries"][3].update(action_id=5), resign_policy=True)
        deployment_resign(b)
        V.write_sums(b)

    def length(b):
        edit_json(b / "policy_table.json", lambda d: d["entries"].pop(), resign_policy=True)
        deployment_resign(b)
        V.write_sums(b)

    def version(b):
        edit_json(b / "policy_table.json", lambda d: d.update(version="cdp-policy-table-v9"), resign_policy=True)
        deployment_resign(b)
        V.write_sums(b)

    def policy_id(b):
        edit_json(b / "deployment.json", lambda d: d.update(policy_id="cdp-policy-20261118-000000000000"))
        V.write_sums(b)

    def qsha(b):
        edit_json(b / "deployment.json", lambda d: d.update(qtable_sha256="0" * 64))
        V.write_sums(b)

    def encoding(b):
        edit_json(b / "policy_table.json", lambda d: d["actions"]["items"][2].update(description="x"),
                  resign_policy=True)
        deployment_resign(b)
        V.write_sums(b)

    def registry_qtable(b):
        payload = build_payload(trained_table(), LearningParams(epsilon=0.0))
        payload["actions"]["items"][1]["code"] = "OTHER"
        payload.pop("sha256")
        payload["sha256"] = sha256_json(payload)
        (b / "qtable.json").write_bytes(canonical_bytes(payload) + b"\n")
        V.write_sums(b)

    def checksum_policy(b):
        edit_json(b / "policy_table.json", lambda d: d["entries"][0].update(reason="edited"))
        V.write_sums(b)

    def regeneration(b):
        edit_json(b / "policy_table.json", lambda d: d["entries"][0].update(reason="edited"), resign_policy=True)
        deployment_resign(b)
        V.write_sums(b)

    def learning(b):
        edit_json(b / "deployment.json", lambda d: d.update(learning=True))
        V.write_sums(b)

    return {"missing_file": missing, "invalid_json": bad_json, "checksum_mismatch": bad_sum, "epsilon_not_zero": eps,
            "qtable_epsilon": qeps, "unsupported_action": entry, "wrong_length": length, "unknown_version": version,
            "policy_id_mismatch": policy_id, "qtable_sha256_mismatch": qsha,
            "encoding_or_registry_mismatch": encoding, "qtable_registry": registry_qtable,
            "policy_checksum": checksum_policy, "regeneration_mismatch": regeneration, "deployment_invalid": learning}


EXPECTED = {"qtable_epsilon": "epsilon_not_zero", "qtable_registry": "encoding_or_registry_mismatch",
            "policy_checksum": "checksum_mismatch"}


@pytest.mark.parametrize("case", sorted(tamper_cases()))
def test_t_s4_each_failure_cause_fails_closed(bundle, case):
    tamper_cases()[case](bundle)
    expected = EXPECTED.get(case, case)
    v = V.validate_bundle(bundle)
    assert not v.ok and v.cause == expected, (v.cause, v.detail)
    df = DecisionFunction.load(bundle)                       # never raises
    assert df.degraded and df.mode == f"policy_unavailable:{expected}"
    for s in range(N_STATES):
        d = df.decide(s)
        risky = decode(s).behavioral_risk is BehavioralRisk.RISKY
        assert (d.action_id, d.source, d.reason) == (1 if risky else 0, "fallback", "cdp-fallback-v1")


def test_the_phase11_table_is_never_accepted(bundle, monkeypatch):
    payload = json.loads((bundle / "qtable.json").read_text())["sha256"]
    monkeypatch.setitem(V.PHASE11_TABLE, "payload_sha256", payload)
    assert V.validate_bundle(bundle).cause == "phase11_table"


def test_validator_errors_never_reach_the_caller(bundle, monkeypatch):
    def boom(_):
        raise RuntimeError("unexpected")
    monkeypatch.setattr("ai_core.rl_training.decision.validate_bundle", boom)
    df = DecisionFunction.load(bundle)
    assert df.degraded and df.mode == "policy_unavailable:validator_error:RuntimeError"
    assert df.decide(0).source == "fallback"


def test_a_missing_bundle_directory_fails_closed(tmp_path):
    df = DecisionFunction.load(tmp_path / "nothing-here")
    assert df.mode == "policy_unavailable:missing_file"
