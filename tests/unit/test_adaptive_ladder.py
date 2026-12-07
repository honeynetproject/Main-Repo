"""MC agent v2, Stage 2 tooling (D-339): scripts/adaptive_v2/ladder.py at toy scale. [IMPL]; numbers are [SIM].
Every set used here is on the train split at positions 900000 and above, outside every pre-registered range; no
command of the CLI is run and nothing under docs/ is written."""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
for p in (ROOT / "scripts" / "phase13c", ROOT / "scripts" / "adaptive_v2"):
    sys.path.insert(0, str(p))
import ladder as L  # noqa: E402
import sim as S  # noqa: E402
from ai_core.adaptive import store_mc  # noqa: E402

TOY = {**L.PLAN, "agent_seeds": [0, 1], "episodes": 8, "train_start": 950000, "train_stride": 100,
       "eval_every": 4, "curve_set": ["train", 900000, 4], "selection_set": ["train", 910000, 6],
       "confirm_sets": {"A": ["train", 920000, 6], "B": ["train", 930000, 6]}}


@pytest.fixture(scope="module")
def world():
    return S.World.load()


@pytest.fixture(scope="module")
def toy_tables(world, tmp_path_factory):
    out = tmp_path_factory.mktemp("train")
    docs = [L.train_seed(s, plan=TOY, out_dir=out, world=world) for s in TOY["agent_seeds"]]
    return docs, L.load_tables({"seeds": docs})


def _ranges(plan):
    sets = [plan["curve_set"], plan["selection_set"], *plan["confirm_sets"].values()]
    sets += [["train", plan["train_start"] + k * plan["train_stride"], plan["episodes"]] for k in plan["agent_seeds"]]
    return sets


def test_toy_sets_never_touch_a_pre_registered_range():
    for split, a, n in _ranges(TOY):
        for split2, b, m in _ranges(L.PLAN):
            assert split != split2 or a + n <= b or b + m <= a, ((split, a, n), (split2, b, m))


def test_plan_matches_the_pinned_seed_allocation():
    alloc = {e["label"]: e for e in json.loads((L.EVIDENCE / "mc_v2_seed_allocation.json").read_text())["new"]}
    for k in L.PLAN["agent_seeds"]:
        e = alloc[f"v2 simulator training, seed {k}"]
        assert [e["split"], e["first"], e["count"]] == ["train", 400000 + 30000 * k, L.PLAN["episodes"]]
    assert [alloc["S2 selection (in-range)"][x] for x in ("split", "first", "count")] == L.PLAN["selection_set"]
    assert [alloc["S3a confirmation (in-range)"][x] for x in ("split", "first", "count")] == L.PLAN["confirm_sets"]["S3a"]
    assert [alloc["S3b confirmation (out-of-range, sealed)"][x] for x in ("split", "first", "count")] == \
        L.PLAN["confirm_sets"]["S3b"]
    assert L.PLAN["delta_sim"] == 0.05 and L.PLAN["alpha_power"] == 0.9 and len(L.PLAN["agent_seeds"]) == 10


def test_epsilon_reaches_the_floor_at_sixty_percent_of_the_expected_updates():
    c = L.agent_config(3)
    total = 30000 * 8.0 * 0.6
    assert c.epsilon_start == 1.0 and c.epsilon_floor == 0.05 and c.alpha_power == 0.9 and c.seed == 3
    assert math.isclose(c.epsilon_decay ** total, 0.05, rel_tol=1e-3)
    assert len({L.agent_config(s).sha256() for s in range(10)}) == 10


def test_training_is_deterministic_and_writes_v2_tables(world, toy_tables, tmp_path):
    docs, tables = toy_tables
    again = L.train_seed(0, plan=TOY, out_dir=tmp_path, world=world)
    assert again["qtable_sha256"] == docs[0]["qtable_sha256"] and again["payload_sha256"] == docs[0]["payload_sha256"]
    d = docs[0]
    assert d["train_positions"] == [950000, 950007] and len(d["curve"]) == 2 and d["curve"][-1]["episodes"] == 8
    assert sum(d["ledger"].values()) == 8 and d["ledger"].get("applied", 0) > 0 and d["updates"] == tables[0].updates
    agent, applied, seq = store_mc.load(Path(d["qtable"]))
    assert agent.updates == d["updates"] and applied == [] and seq == 0


def test_the_selection_rule():
    cmp = {0: {"one_sided_lower": -0.05}, 1: {"one_sided_lower": -0.04}, 2: {"one_sided_lower": 0.1},
           3: {"one_sided_lower": -0.049}}
    assert L.choose(cmp, {0: 9.0, 1: 7.0, 2: 7.0, 3: 6.0}, 0.05) == 1          # -0.05 is not > -0.05; tie -> lowest
    assert L.choose({0: {"one_sided_lower": -1.0}}, {0: 9.0}, 0.05) is None


@pytest.mark.parametrize("ci,delta,expected", [((-0.04, 0.2), 0.05, "PASS"), ((-0.06, 0.2), 0.05, "INCONCLUSIVE"),
                                               ((-0.3, -0.06), 0.05, "FAIL"), ((0.01, 0.2), 0.0, "SUPERIOR"),
                                               ((-0.2, -0.01), 0.0, "INFERIOR"),
                                               ((-0.1, 0.1), 0.0, "NOT DISTINGUISHABLE")])
def test_labels(ci, delta, expected):
    assert L.label({"ci90": ci}, delta) == expected


def test_select_and_confirm_at_toy_scale(world, toy_tables, tmp_path):
    _docs, tables = toy_tables
    sel = L.select(world, tables, TOY)
    assert set(sel["tables"]) == {"0", "1"} and sel["candidate_seed"] in (0, 1, None)
    assert len(sel["s2_returns"]["rule-v2"]) == 6 and set(sel["s2_returns"]) == {"rule-v2", "table:0", "table:1"}
    cand = 0 if sel["candidate_seed"] is None else sel["candidate_seed"]
    marker = tmp_path / ".marker"
    with pytest.raises(L.LadderError):
        L.confirm(world, tables, 7, sel, plan=TOY, marker=marker)          # not one of the K tables: no marker
    assert not marker.exists()
    doc = L.confirm(world, tables, cand, sel, plan=TOY, marker=marker, v1_reference=tables[1])
    assert marker.exists() and isinstance(doc["gate_pass"], bool) and set(doc["sets"]) == {"A", "B"}
    a = doc["sets"]["A"]
    assert set(a["candidate_vs"]) == {"rule-v2", "random", "static-a", "v1-sim-table"}
    assert a["labels"]["non_inferiority_vs_rule_v2"] in ("PASS", "FAIL", "INCONCLUSIVE")
    assert set(a["training_seed_variability"]["per_table"]) == {"0", "1"} and len(a["recipe_level_95"]) == 2
    assert doc["gate_pass"] == all(s["labels"]["non_inferiority_vs_rule_v2"] == "PASS" for s in doc["sets"].values())
    with pytest.raises(L.LadderError):
        L.confirm(world, tables, cand, sel, plan=TOY, marker=marker)        # one shot


def test_pins_guard_the_commands(tmp_path):
    pin = tmp_path / "pin.json"
    pin.write_text(json.dumps({"sha256": {}, "addenda": []}))
    with pytest.raises(L.LadderError):
        L.check_code(pin)                                                   # no addendum 1
    add = tmp_path / "add1.json"
    add.write_text(json.dumps({"code_sha256": L.code_hashes()}))
    L.add_pin(pin, add, "addendum1")
    assert L.check_code(pin)["code_sha256"] == L.code_hashes()
    with pytest.raises(L.LadderError):
        L.add_pin(pin, add, "addendum1")                                    # never pinned twice
    add.write_text(json.dumps({"code_sha256": {**L.code_hashes(), "scripts/adaptive_v2/ladder.py": "0" * 64}}))
    with pytest.raises(L.LadderError):
        L.check_code(pin)                                                   # addendum changed after pinning
    bad = {"sha256": {"docs/phases/MC_V2_PREREGISTRATION.md": "0" * 64}, "addenda": []}
    pin.write_text(json.dumps(bad))
    with pytest.raises(L.LadderError):
        L.check_code(pin)                                                   # Stage 0 pin broken


def test_addendum1_content():
    a = L.addendum1()
    assert set(a["code_sha256"]) == set(L.CODE) and a["plan"] == L.PLAN and len(a["agent_config_sha256"]) == 10
    assert a["confirmation_marker"] == "docs/phases/evidence/.mc_v2_confirmation_done"
    assert a["reward_config_sha256"].startswith("985bd78c")
