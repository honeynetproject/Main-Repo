"""Phase 13C: the approved warm start (acceptance plan §7.1-§7.2, D-321). [IMPL]"""
from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "phase13c"))
import warmstart as W  # noqa: E402
from ai_core.adaptive import store  # noqa: E402

BUNDLE = ROOT / "artifacts" / "rl" / "cdp-adaptive-bundle-v1-20261122-46792148dfd5"


def test_the_live_configuration_is_the_approved_one():
    c = W.LIVE_CONFIG
    assert c.sha256() == W.LIVE_CONFIG_SHA256
    assert (c.gamma, c.alpha_mode, c.alpha_power, c.epsilon_start, c.epsilon_floor, c.epsilon_decay, c.seed) == (
        0.9, "visit", 0.8, 0.2, 0.05, 0.999, 1)


def test_warm_start_copies_q_caps_visits_and_resets_the_counter():
    sim_agent, _m = store.validate_bundle(BUNDLE)
    live, prov = W.warm_start(BUNDLE)
    assert live.q == sim_agent.q and live.updates == 0 and live.epsilon() == pytest.approx(0.2)
    for s, counts in sim_agent.n.items():
        assert live.n[s] == [min(c, 20) for c in counts]
    assert prov["visits_capped"] > 0 and prov["bundle_qtable_sha256"].startswith("46792148dfd5")
    assert prov["live_config_sha256"] == W.LIVE_CONFIG_SHA256 and prov["decision"] == "D-321"


def test_the_written_table_loads_under_the_live_configuration(tmp_path):
    assert W.main(["--bundle", str(BUNDLE), "--out", str(tmp_path / "ws")]) == 0
    agent = store.load(tmp_path / "ws" / "qtable.json", expected_config_sha256=W.LIVE_CONFIG_SHA256)
    prov = json.loads((tmp_path / "ws" / "warmstart.json").read_text())
    assert prov["qtable_sha256"] == store.file_sha256(tmp_path / "ws" / "qtable.json") and agent.updates == 0
    with pytest.raises(SystemExit):
        W.main(["--bundle", str(BUNDLE), "--out", str(tmp_path / "ws")])            # never overwrites


def test_a_damaged_bundle_is_refused(tmp_path):
    bad = tmp_path / "bundle"
    shutil.copytree(BUNDLE, bad)
    doc = json.loads((bad / "qtable.json").read_text())
    doc["counters"]["updates"] += 1
    (bad / "qtable.json").write_text(json.dumps(doc))
    with pytest.raises(store.StoreError):
        W.warm_start(bad)
