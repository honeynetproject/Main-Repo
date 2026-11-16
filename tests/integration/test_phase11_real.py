"""Phase 11 REAL-ARTIFACT integration: the captured Cowrie fixture through Phase 7, the real Phase 8
checkpoint behind the Phase 9 ClassifierRouter, then the Phase 11 Observation Builder, encoder, agent
and recording port. Run with -s to see the per-session evidence. Skipped (loudly) only when torch or
the artifacts are absent."""
import json
import os
from pathlib import Path

import pytest

torch = pytest.importorskip("torch")
pytest.importorskip("transformers")

from ai_core.classifier import ClassificationMetadata, ClassifierRouter  # noqa: E402
from ai_core.normalizer.follower import LogFollower  # noqa: E402
from ai_core.rl import DecisionPipeline, LearningParams, QLearningAgent  # noqa: E402
from tests.integration.test_router_isolation import db_fingerprint  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
REAL = Path(os.environ.get("MODEL_DIR", ROOT / "models/models"))
pytestmark = pytest.mark.skipif(not ((REAL / "RESCUED_checkpoint.pth").is_file()
                                     and (REAL / "distilbert-base-uncased" / "vocab.txt").is_file()),
                                reason=f"real model artifacts not found under {REAL}")


@pytest.fixture(scope="module")
def router():
    r = ClassifierRouter()
    assert r.health().mode == "distilbert", r.health().to_dict()
    return r


def test_real_model_sessions_become_valid_states_and_requests(conn, cowrie_fixture_path, router):
    LogFollower(conn, cowrie_fixture_path).replay()
    before = db_fingerprint(conn)
    pipe = DecisionPipeline(QLearningAgent(LearningParams(epsilon=0.0), seed=1))
    try:
        import jsonschema
        obs_v = jsonschema.Draft202012Validator(
            json.loads((ROOT / "phase0_contracts/schemas/observation.schema.json").read_text()))
    except ImportError:
        obs_v = None
    rows = [dict(r) for r in conn.execute("SELECT * FROM sessions ORDER BY started_at_utc")]
    print()
    for row in rows:
        result = router.classify(row["session_id"], row["full_session"], ClassificationMetadata.from_session(row))
        d = pipe.decide(row, result.to_dict())
        der, f = d.build.derivation, d.build.features
        if row["full_session"]:
            assert result.method.value == "distilbert" and der.classification_available
            assert der.threat_source == "model_scores"
        else:
            assert der.classification_reason == "classification_failed"
        assert 0 <= d.state_id <= 143 and d.submission.status == "requested"
        if obs_v is not None:
            obs_v.validate(d.build.observation.to_dict())
        print(f"  {row['session_id']} cmds={row['command_count']:>2} labels={list(der.active_labels)} "
              f"R={der.threat_risk if der.threat_risk is None else round(der.threat_risk, 3)} "
              f"-> {f.threat_tier.value}/{f.session_phase.value}/{f.attacker_profile.value}/"
              f"{f.behavioral_risk.value}/{f.engagement_depth.value}/{f.model_confidence.value} "
              f"state={d.state_id} action={d.action_id}")
    assert db_fingerprint(conn) == before
    assert len(pipe.port.requests) == len(rows) == 14
