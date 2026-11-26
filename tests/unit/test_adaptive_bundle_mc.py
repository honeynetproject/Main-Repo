"""MC agent v2, Stage 3 (D-341): the bundle cdp-adaptive-bundle-v2 and the validation tool. [IMPL]; numbers are [SIM].
Toy runs use train-split positions 950000 and above and the T1 curve set only; nothing under docs/ or artifacts/ is
written."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
for p in (ROOT / "scripts" / "phase13c", ROOT / "scripts" / "adaptive_v2"):
    sys.path.insert(0, str(p))
import bundle as B  # noqa: E402
import ladder as L  # noqa: E402
import sim as S  # noqa: E402
from ai_core.adaptive import bundle_mc, store, store_mc  # noqa: E402
from ai_core.adaptive.agent_mc import AdaptiveAgentMC, AgentConfigMC  # noqa: E402

TOY = {**L.PLAN, "agent_seeds": [0], "episodes": 8, "train_start": 960000, "train_stride": 100, "eval_every": 4,
       "curve_set": ["train", 901000, 4]}
PROV = {"commit": {}, "persona_set": {}, "seeds": {"agent_seed": 0}, "episodes": 8, "candidate": {}}


@pytest.fixture(scope="module")
def world():
    return S.World.load()


def table(tmp_path, applied=()):
    a = AdaptiveAgentMC(AgentConfigMC(seed=2))
    a.apply_episode([(3, 1, 1.5), (8, 0, 0.5)])
    p = tmp_path / "src" / "qtable.json"
    store_mc.save(a, p, applied)
    return a, p


def test_export_and_validate_round_trip(tmp_path):
    a, p = table(tmp_path)
    m = bundle_mc.export_bundle(p, tmp_path / "b", PROV)
    agent, m2 = bundle_mc.validate_bundle(tmp_path / "b")
    assert m == m2 and m["format"] == "cdp-adaptive-bundle-v2" and m["versions"]["agent"] == "cdp-adaptive-agent-v2"
    assert (agent.q, agent.n, agent.updates) == (a.q, a.n, a.updates)
    with pytest.raises(store.StoreError):
        bundle_mc.export_bundle(p, tmp_path / "b", PROV)                     # not empty
    with pytest.raises(store.StoreError):
        bundle_mc.export_bundle(p, tmp_path / "c", {"commit": {}})            # provenance incomplete


def test_a_bundle_must_be_a_starting_table(tmp_path):
    _a, p = table(tmp_path, applied=["a" * 64])
    with pytest.raises(store.StoreError):
        bundle_mc.export_bundle(p, tmp_path / "b", PROV)


def test_tampering_is_refused(tmp_path):
    _a, p = table(tmp_path)
    bundle_mc.export_bundle(p, tmp_path / "b", PROV)
    (tmp_path / "b" / "qtable.json").write_text((tmp_path / "b" / "qtable.json").read_text() + " ")
    with pytest.raises(store.CorruptError):
        bundle_mc.validate_bundle(tmp_path / "b")
    bundle_mc.export_bundle(p, tmp_path / "c", PROV)
    m = json.loads((tmp_path / "c" / "manifest.json").read_text())
    m["updates"] += 1
    (tmp_path / "c" / "manifest.json").write_text(json.dumps(m))
    with pytest.raises(store.CorruptError):
        bundle_mc.validate_bundle(tmp_path / "c")


def test_v1_and_v2_bundles_refuse_each_other(tmp_path):
    _a, p = table(tmp_path)
    bundle_mc.export_bundle(p, tmp_path / "b", PROV)
    with pytest.raises(store.CorruptError):
        store.validate_bundle(tmp_path / "b")
    with pytest.raises(store.CorruptError):
        bundle_mc.validate_bundle(L.V1_SIM_BUNDLE)
    store.validate_bundle(L.V1_SIM_BUNDLE)                                    # the v1 bundle itself stays valid


def test_reproduction_follows_the_training_code_path(world, tmp_path):
    doc = L.train_seed(0, plan=TOY, out_dir=tmp_path / "t", world=world)
    agent, lo, hi = B.reproduce(0, TOY, world)
    store_mc.save(agent, tmp_path / "r.json")
    assert L.sha256(tmp_path / "r.json") == doc["qtable_sha256"] and lo <= hi


def test_validate_at_toy_scale(world, tmp_path):
    doc = L.train_seed(0, plan=TOY, out_dir=tmp_path / "t", world=world)
    bundle_mc.export_bundle(Path(doc["qtable"]), tmp_path / "b", PROV)
    res = B.validate(tmp_path / "b", plan=TOY, world=world, repro_dir=tmp_path / "repro")
    assert res["ok"] and all(res["checks"].values()) and res["qtable_sha256"] == doc["qtable_sha256"]
    assert res["act_frozen_pin"]["ADAPTIVE_QTABLE_SHA256"] == doc["qtable_sha256"]
    assert res["warm_start_cap"]["alpha_at_cap_v2"] == 1 / 21 ** 0.9 and res["visits"]["states"] > 0


@pytest.mark.skipif(not (L.REPORTS / "train" / "seed8" / "qtable.json").is_file(),
                    reason="the Stage 2 tables are git-ignored and exist only where Stage 2 ran")
def test_the_candidate_record_is_the_confirmed_seed():
    s, prov = B.candidate_record()
    assert s["seed"] == 8 and set(prov) == set(bundle_mc.PROVENANCE_KEYS)
    assert prov["candidate"]["simulator_gate"] == "PASS" and len(prov["seeds"]["all_k_tables_sha256"]) == 10
