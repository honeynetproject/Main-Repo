"""Phase 13C: fidelity tooling (D-316), analysis helpers (D-315) and the T0/T1 evidence (D-314, D-317 to D-319).
[IMPL] The evidence files are [SIM]; these tests check that they still describe the current code."""
from __future__ import annotations

import copy
import json
import math
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "phase13c"))
import analysis as A  # noqa: E402
import fidelity as F  # noqa: E402
import personas as P  # noqa: E402
import train as T  # noqa: E402
from ai_core.adaptive import reward as RW  # noqa: E402

EVIDENCE = ROOT / "docs" / "phases" / "evidence"


# ---- fidelity ---------------------------------------------------------------------------------------------------

def test_the_plan_has_k_paired_seeds_per_family_and_a_schedule_each():
    plan = F.make_plan(4)
    assert len(plan["items"]) == 4 * len(P.FAMILIES) and plan["library_sha256"] == P.library_sha256()
    seeds = {it["seed"] for it in plan["items"]}
    assert not seeds & ({s for _f, s, _j in P.instances("val", 400)} | {s for _f, s, _j in P.instances("train", 400)})
    assert [it["schedule"] for it in plan["items"][:4]] == [[2, "SAFE_BASELINE"], [2, "PROFILE_A"], [2, "PROFILE_B"],
                                                           [2, "PROFILE_C"]]


@pytest.fixture(scope="module")
def sim_half():
    return F.run_sim(F.make_plan(3))


def test_the_sim_half_agrees_with_itself_and_divergence_is_caught(sim_half):
    ok = F.compare(sim_half, sim_half)
    assert all(v["pass"] and v["command_agreement"] == 1.0 for v in ok["families"].values())
    live = copy.deepcopy(sim_half)
    live["label"] = "[LAB]"
    live["records"][0]["commands"][1] = "something else"
    live["records"][4]["step_events"][0] = ["cdp.deception.friction"]
    del live["records"][-1]
    rep = F.compare(sim_half, live)
    fam0, fam1 = live["records"][0]["family"], live["records"][4]["family"]
    assert rep["families"][fam0]["command_agreement"] < 1 and rep["families"][fam0]["first_divergence"][0]["step"] == 1
    assert rep["families"][fam1]["event_agreement"] < 1
    assert rep["families"][sim_half["records"][-1]["family"]]["missing"] == 1
    assert set(rep["excluded_families"]) >= {fam0, fam1}


def test_the_live_half_cuts_cowrie_events_by_send_time(tmp_path):
    run = tmp_path / "run"
    (run / "transcripts").mkdir(parents=True)
    log = tmp_path / "cowrie.json"
    (run / "summary.json").write_text(json.dumps({"args": {"cowrie_log": str(log)}}))
    (run / "sessions.jsonl").write_text(json.dumps({"index": 0, "cowrie_session": "s1"}) + "\n")
    lines = [{"k": 0, "kind": "cmd", "text": "wget http://a.example/x", "sent_at": "2026-11-22T00:00:01.000000Z"},
             {"k": 1, "kind": "cmd", "text": "exit", "sent_at": "2026-11-22T00:00:05.000000Z"}]
    (run / "transcripts" / "000000.json").write_text(json.dumps({"index": 0, "family": "P2", "seed": 9,
                                                                 "schedule": None, "lines": lines}))
    log.write_text("\n".join(json.dumps(e) for e in [
        {"eventid": "cdp.deception.net_blocked", "session": "s1", "timestamp": "2026-11-22T00:00:01.200000Z"},
        {"eventid": "cdp.deception.profile_applied", "session": "s1", "timestamp": "2026-11-22T00:00:02.000000Z"},
        {"eventid": "cdp.deception.net_blocked", "session": "other", "timestamp": "2026-11-22T00:00:01.300000Z"}]))
    rec = F.run_live(run)["records"][0]
    assert rec["commands"] == ["wget http://a.example/x", "exit"]
    assert rec["step_events"] == [["cdp.deception.net_blocked"], []]


# ---- analysis ---------------------------------------------------------------------------------------------------

def test_paired_bootstrap():
    same = A.paired_bootstrap([1.0, 2.0, 3.0], [1.0, 2.0, 3.0], seed="x")
    assert same["mean_diff"] == 0 and same["ci"] == [0, 0] and same["share_zero"] == 1
    shift = A.paired_bootstrap([x + 0.5 for x in range(50)], list(range(50)), seed="y")
    assert shift["mean_diff"] == pytest.approx(0.5) and shift["one_sided_lower"] == pytest.approx(0.5)
    assert A.paired_bootstrap([1, 5, 2, 9], [0, 1, 3, 2], seed="z") == A.paired_bootstrap([1, 5, 2, 9], [0, 1, 3, 2],
                                                                                         seed="z")
    with pytest.raises(ValueError):
        A.paired_bootstrap([1.0], [])


def test_collapse_separates_forced_noops():
    recs = [{"family": "P1", "decisions": [{"state_id": 1, "selected_action": 0, "permitted": [0]},
                                           {"state_id": 1, "selected_action": 3, "permitted": [0, 3, 5]},
                                           {"state_id": 2, "selected_action": 5, "permitted": [0, 5]}],
             "updates": [{"reward_components": {"novelty": 1.0, "switch_cost": -0.25}}]}]
    c = A.unforced_collapse(recs)
    assert c["forced_noop_share"] == pytest.approx(1 / 3) and c["unforced"]["n"] == 2
    assert c["unforced"]["largest_share"] == 0.5 and c["permitted_size"] == {1: 1, 2: 1, 3: 1}
    assert A.family_component_shares(recs)["P1"] == {"novelty": 0.8, "switch_cost": 0.2}


# ---- the T0 evidence and the T1 configuration ---------------------------------------------------------------------

@pytest.mark.parametrize("name", ["phase11v2_state_gate_sim.json", "phase12v2_calibration.json"])
def test_t0_evidence_describes_the_current_code(name):
    doc = json.loads((EVIDENCE / name).read_text())
    assert doc["code_sha256"] == T.code_hashes(), "code changed since T0: rerun `train.py t0` (and record why)"
    assert doc["criteria"] == T.CRITERIA and doc["t0"] == T.T0 and doc["personas_sha256"] == P.library_sha256()
    assert "[SIM]" in doc["evidence_label"]


def test_t0_calibration_froze_the_default_reward_configuration():
    cal = json.loads((EVIDENCE / "phase12v2_calibration.json").read_text())
    assert cal["reward_version"] == RW.REWARD_VERSION == "cdp-adaptive-reward-v2"
    assert cal["config_sha256"] == RW.DEFAULT_CONFIG.config_sha256() and cal["config"]["novelty_weight"] == 0.8
    assert cal["C1_pass"] and cal["C2_pass"] and cal["C3_pass"] and cal["C1_scope"].startswith("pooled")
    assert [r["run"] for r in cal["calibration_log"]] == [1, 2, 3, 4]
    gate = json.loads((EVIDENCE / "phase11v2_state_gate_sim.json").read_text())
    assert gate["criterion"]["pass"] and gate["state_version"] == "cdp-adaptive-state-v1"


def test_a_small_t0_run_is_deterministic(monkeypatch):
    monkeypatch.setitem(T.T0, "val_sessions", 20)
    a, b = T.t0()[:2], T.t0()[:2]
    assert json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)


def test_epsilon_reaches_its_floor_at_the_declared_share():
    c = T.agent_config(0)
    u = T.T1["episodes"] * T.T1["updates_per_episode_estimate"] * T.T1["epsilon_reaches_floor_at_share"]
    assert c.epsilon_start == 1.0 and math.isclose(c.epsilon_decay ** u, 0.05, rel_tol=1e-3)


def test_the_heldout_evaluation_refuses_to_run_twice(tmp_path, monkeypatch):
    monkeypatch.setattr(T, "EVIDENCE", tmp_path)
    (tmp_path / ".phase13c_heldout_done").write_text("{}\n")
    with pytest.raises(SystemExit, match="already run once"):
        T.heldout({"reward_config_sha256": "x", "seeds": [], "candidate_seed": 0}, RW.DEFAULT_CONFIG)
