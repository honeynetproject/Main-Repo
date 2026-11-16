"""Phase 11 records against the Phase 0 contracts (observation v1.0, action-request v1.0,
classification-result v1.1). The structural checks run everywhere; the JSON-Schema conformance tests
need `jsonschema` (installed in .venv-ml) and are skipped, with a reason, where it is absent."""
import json
from pathlib import Path

import pytest

from ai_core.observations import ObservationBuilder, decode
from ai_core.observations.builder import Observation
from ai_core.rl import DecisionPipeline, QLearningAgent
from ai_core.rl.controller_port import ActionRequest, ActionRequestError, RecordingControllerPort
from ai_core.rl.scenarios import SCENARIOS, scripted_result

ROOT = Path(__file__).resolve().parents[2]
SCHEMAS = ROOT / "phase0_contracts" / "schemas"
UUID = "12345678-1234-4123-8123-123456789abc"
NOW = "2026-11-16T10:00:00.000000Z"
ROW = {"session_id": "307491d7cd54", "command_count": 7, "full_session": "id uname -a ls -la pwd whoami exit",
       "full_session_rule": "section0-v1", "started_at_utc": "2026-11-04T20:33:27.991783Z",
       "last_activity_at_utc": "2026-11-04T20:34:06.461977Z"}


def schema(name):
    return json.loads((SCHEMAS / name).read_text())


def validator(name):
    js = pytest.importorskip("jsonschema", reason="jsonschema not installed in this environment")
    s = schema(name)
    js.Draft202012Validator.check_schema(s)
    return js.Draft202012Validator(s, format_checker=js.Draft202012Validator.FORMAT_CHECKER)


def request(**kw):
    args = dict(decision_id=UUID, idempotency_key="cdp-dec-" + UUID, session_id="s1", state_id=5, action_id=2,
                requested_at=NOW, reason_codes=("selection_exploit",))
    args.update(kw)
    return ActionRequest(**args)


# ---- structural (stdlib) --------------------------------------------------------------------------

def test_observation_fields_and_enums_match_the_schema():
    s = schema("observation.schema.json")
    d = Observation("s1", UUID, NOW, 143, decode(143)).to_dict()
    assert set(d) == set(s["required"]) == set(s["properties"])
    fs = s["properties"]["features"]
    assert set(d["features"]) == set(fs["required"]) == set(fs["properties"])
    for name, prop in fs["properties"].items():
        assert prop["enum"] == [m.value for m in type(getattr(decode(0), name))]
    assert s["properties"]["state_id"]["maximum"] == 143 and d["schema_version"] == s["properties"]["schema_version"]["const"]


def test_action_request_fields_match_the_schema():
    s = schema("action-request.schema.json")
    d = request().to_dict()
    assert set(d) == set(s["required"]) == set(s["properties"])
    assert s["properties"]["action_id"]["maximum"] == 8 and s["properties"]["state_id"]["maximum"] == 143


@pytest.mark.parametrize("kw", [{"decision_id": "not-a-uuid"}, {"decision_id": UUID.upper()}, {"idempotency_key": "short"},
                                {"session_id": ""}, {"state_id": 144}, {"action_id": 9}, {"action_id": True},
                                {"parameters": {"command": "ls"}}, {"requested_at": "yesterday"},
                                {"requested_at": "2026-11-16T10:00:00"}, {"reason_codes": ["list"]},
                                {"schema_version": "2.0"}])
def test_invalid_action_requests_cannot_be_built(kw):
    with pytest.raises(ActionRequestError):
        request(**kw)


def test_recording_port_reports_requested_only_and_is_idempotent():
    port = RecordingControllerPort()
    rec = port.submit(request())
    assert rec.status == "requested" and port.submit(request()) is rec and len(port.requests) == 1
    assert port.submit(request(decision_id=UUID[:-1] + "d", idempotency_key="other-key-1")).status == "requested"
    with pytest.raises(ActionRequestError):
        port.submit({"action_id": 1})


# ---- JSON Schema conformance (.venv-ml) -----------------------------------------------------------

def test_every_state_produces_a_schema_valid_observation():
    v = validator("observation.schema.json")
    for i in range(144):
        v.validate(Observation("s1", UUID, NOW, i, decode(i)).to_dict())


def test_builder_and_pipeline_outputs_are_schema_valid():
    obs_v, req_v = validator("observation.schema.json"), validator("action-request.schema.json")
    pipe = DecisionPipeline(QLearningAgent(seed=1))
    for cls in (None, scripted_result("307491d7cd54", 7, SCENARIOS[0].steps[2].classification, UUID)):
        d = pipe.decide(ROW, cls)
        obs_v.validate(d.build.observation.to_dict())
        req_v.validate(d.request.to_dict())
    obs_v.validate(ObservationBuilder().build(ROW, None).observation.to_dict())


def test_scripted_classification_results_are_schema_valid_and_accepted_by_the_builder():
    from ai_core.observations import interpret_classification
    v = validator("classification-result.schema.json")
    n = 0
    for sc in SCENARIOS:
        for st in sc.steps:
            if st.classification is not None:
                d = scripted_result("sim-1", st.command_count, st.classification, UUID)
                v.validate(d)
                view = interpret_classification(d, "sim-1")
                assert view.reason != "classification_invalid"
                assert view.available == (st.classification.kind in ("model", "rule"))
                n += 1
    assert n >= 20
