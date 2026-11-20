"""Phase 13A M3: AC-3 statistics on synthetic data (spec §15, §17.1): a known difference is detected, no difference
rejects at about the nominal rate, Holm and the binomial calibration bound, pooling keeps the reaction branch."""
import random

import pytest

from ai_core.rl_training import ac3


def pairs_with(p_diff: float, n: int, seed: int):
    rng = random.Random(seed)
    out = []
    for _ in range(n):
        base = (rng.randrange(3), 1, "none")
        other = (base[0], 1, "SA-01") if rng.random() < p_diff else base
        out.append((other, base))
    return out


def test_known_difference_is_detected():
    pairs = pairs_with(0.6, 200, 1)
    st = ac3.permutation_test(ac3.pool(pairs), 1000, "t")
    ci = ac3.bootstrap_ci(ac3.pool(pairs), st["null_mean"], 500, "b")
    assert st["p"] < 0.01 and st["tv_bc"] >= 0.1 and ci[0] > 0


def test_no_difference_rejects_at_about_the_nominal_rate():
    rejections = 0
    for k in range(40):
        rng = random.Random(100 + k)
        pairs = [((rng.randrange(4), rng.randrange(2), "none"), (rng.randrange(4), rng.randrange(2), "none"))
                 for _ in range(120)]
        rejections += ac3.permutation_test(ac3.pool(pairs), 300, f"null{k}")["p"] < 0.05
    assert rejections <= ac3.binomial_upper(40, 0.05)


def test_exact_identity_gives_zero():
    pairs = [((1, 2, "none"), (1, 2, "none"))] * 50
    assert ac3.tv([a for a, _ in pairs], [b for _, b in pairs]) == 0.0


def test_holm_and_binomial_bound():
    adj = ac3.holm({"a": 0.01, "b": 0.04, "c": 0.03})
    assert adj == {"a": 0.03, "c": 0.06, "b": 0.06}
    assert ac3.binomial_upper(20, 0.05) == 3                    # spec §17.1: at most 3 of K_nc = 20


def test_pooling_keeps_the_reaction_branch():
    pairs = [((i, 1, "SA-02"), (1000 + i, 1, "none")) for i in range(40)]      # every state category is rare
    pooled = ac3.pool(pairs)
    assert {a for a, _ in pooled} == {("pooled", 1, "SA-02")} and {b for _, b in pooled} == {("pooled", 1, "none")}
    assert ac3.tv([a for a, _ in pooled], [b for _, b in pooled]) == 1.0


def _calibration_pairs(family, regime, n=40, offset=0, independent=True, limit=None):
    from ai_core.rl.intent_reward import DEFAULT_CONFIG
    from ai_core.rl_training.e1 import E1Environment
    from ai_core.rl_training.support import SupportModel
    insts = ac3.instances_for(family, n, offset=offset)
    tup = ac3.Tuple3("t", family, regime, 8 if family in ("F4", "F7") else 1, 8 if family in ("F4", "F7") else 1,
                     "before_first_template" if family in ("F4", "F7") else "before_fetch")
    mk = lambda arm: E1Environment(master_seed=4501 + 7919 * arm, run_id="ac3", max_steps=50, regime=regime,  # noqa: E731
                                   point={}, apply_delay=0, instances=insts)
    return ac3.paired_observations(mk, insts, tup, SupportModel(master_seed=4501), DEFAULT_CONFIG, independent, limit)


def test_every_calibration_control_can_vary_between_independent_arms():
    """A calibration control whose arms can never differ cannot reject, so it would not check calibration. Under the
    D-158 descriptor every registered context varies (D-159); under the literal M3 reading the abort-only contexts
    (droppers and F7 in R-) could not, which is why the descriptor decision and the composition go together."""
    from ai_core.rl_training import response_model as RM
    contexts = sorted({(t["family"], t["regime"]) for t in RM.AC3_CALIBRATION_CONTROLS})
    assert contexts == [("F2", "R-"), ("F4", "R+"), ("F4", "R-"), ("F7", "R+"), ("F7", "R-"), ("F9", "R-")]
    for fam, reg in contexts:
        assert any(a != b for a, b in _calibration_pairs(fam, reg)["pairs"]), (fam, reg)
    for fam in ("F2", "F7"):
        out = _calibration_pairs(fam, "R-")
        assert all(a == b for a, b in out["literal"]) and any(a != b for a, b in out["pairs"])


def test_descriptor_shows_a_closing_next_snapshot_as_session_closed():
    from ai_core.rl_training import response_model as RM
    assert "session_closed" in RM.AC3_DESCRIPTOR and "D-158" in RM.AC3_DESCRIPTOR
    out = _calibration_pairs("F2", "R-", n=30)
    for (a, b), (la, lb), (ca, cb) in zip(out["pairs"], out["literal"], out["closing"]):
        assert a == (("session_closed",) + la[1:] if ca else la) and b == (("session_closed",) + lb[1:] if cb else lb)


def test_sampling_stops_at_the_requested_number_of_pairs():
    out = _calibration_pairs("F4", "R+", n=60, limit=25)
    assert len(out["pairs"]) == 25 and out["examined"] == 25 + out["skipped"]


def test_diagnostics_report_components_and_the_closing_reading():
    """Diagnostics never enter the pass criterion; they show which component of X carries a difference and what
    the literal M3 reading (closing snapshot keeps its state ID) would give."""
    assert ac3.with_closing((5, 1, "SA-02"), True) == ("session_closed", 1, "SA-02")
    assert ac3.with_closing((5, 1, "SA-02"), False) == (5, 1, "SA-02")
    pairs = [((5, 1, "SA-02"), (5, 1, "none"))] * 30                       # only the branch differs
    closing = [(True, False)] * 15 + [(False, False)] * 15
    d = ac3.diagnostics(pairs, closing, 200, "t")
    comp = d["components"]
    assert comp["state"]["tv"] == comp["commands_added"]["tv"] == comp["state_and_commands_added"]["tv"] == 0.0
    assert comp["branch"]["tv"] == 1.0 and comp["closing"]["tv"] == 0.5
    assert d["closing_share_arm1"] == 0.5 and d["closing_share_arm2"] == 0.0 and d["x_literal"]["differs_from_x"]


def test_heldout_ac3_domain_is_disjoint_from_the_other_domains():
    """D-156: F3 and F10 AC-3 instances come from a dedicated domain, never from train, val or plan. The test domain
    is not derived here: its seeds need the owner's G3 nonce, and its domain string differs by construction."""
    from ai_core.rl_training import splits
    from ai_core.rl_training.personas import FAMILIES
    assert ac3.HELD_OUT_DOMAIN not in (splits.DOMAIN_TRAIN, splits.DOMAIN_VAL, splits.DOMAIN_PLAN, splits.DOMAIN_TEST)
    heldout = ac3.instances_for("F3", 800) + ac3.instances_for("F10", 800)          # up to 2 * n_min per tuple
    assert all(i.family in ("F3", "F10") for i in heldout)
    res = splits.check_disjoint({
        "ac3_heldout": heldout,
        "val": splits.materialize("val", splits.PROPOSED_TRAINING_FAMILIES, 200),
        "plan": splits.materialize("plan", list(FAMILIES), 200),
        "train": [splits.training_instance(1311, k, f) for k in range(200) for f in FAMILIES]})
    assert res["ok"], res


# ---- final G2 verification: domain namespace, sampling and the frozen calibration registry -----------------

def test_seed_namespace_isolates_every_domain_without_deriving_test_seeds():
    """Every registered domain is distinct and separator-free, so it is exactly the first field of every seed
    preimage: two domains never share a preimage. The test domain is checked through its definition only."""
    import hashlib
    import inspect
    from ai_core.rl_training import response_model as RM, splits
    doms = splits.DOMAINS
    assert set(doms) == {"train", "val", "plan", "test", "ac3_heldout"} and len(set(doms.values())) == 5
    assert ac3.HELD_OUT_DOMAIN == doms["ac3_heldout"] == "cdp-13a-ac3-heldout-v1"
    assert doms["ac3_heldout"] in RM.AC3_INSTANCE_SOURCE and splits.split_spec()["domains"] == doms
    for d in doms.values():
        assert splits.SEED_SEPARATOR not in d
        assert splits.seed_preimage(d, "F3", 7).decode().split(splits.SEED_SEPARATOR, 1)[0] == d
    with pytest.raises(splits.SplitError):
        splits.seed_preimage("a|b", 1)
    # unchanged seed values (the registry refactor must not move any instance)
    assert splits.scenario_seed("cdp-13a-val-v1", "F2", 3) == int.from_bytes(
        hashlib.sha256(b"cdp-13a-val-v1|F2|3").digest()[:8], "big")
    # the test set is derived only in its own namespace (definition check; no record, nonce or seed is created)
    assert inspect.signature(splits.derive_test_seed).parameters["domain"].default == splits.DOMAIN_TEST
    assert "return scenario_seed(domain, record.k, record.document_sha256, record.nonce_hex, family, j)" in \
        inspect.getsource(splits.derive_test_seed)
    assert "AC-3 held-out instances" in splits.split_spec()["test_derivation"]


def test_run_suite_refuses_n_below_n_min():
    from ai_core.rl.intent_reward import DEFAULT_CONFIG
    from ai_core.rl_training.support import SupportModel
    with pytest.raises(ac3.AC3Error):
        ac3.run_suite(399, support=SupportModel(master_seed=1), cfg=DEFAULT_CONFIG)


SMALL = {**ac3.PROPOSED, "n_min": 30, "permutations": 50, "bootstrap": 20, "component_permutations": 20}


def _suite():
    from ai_core.rl.intent_reward import DEFAULT_CONFIG
    from ai_core.rl_training.support import SupportModel
    return ac3.run_suite(30, support=SupportModel(master_seed=4501), cfg=DEFAULT_CONFIG, params=SMALL)


def test_a_shortfall_fails_ac3_and_skips_are_reported_by_tuple_family_and_regime(monkeypatch):
    monkeypatch.setattr(ac3, "DRAW_FACTOR", 1)            # cap = n: F4/F7 instances that skip cannot be replaced
    res = _suite()
    short = res["shortfalls"]
    assert short and all(res["sampling"][k]["family"] in ("F4", "F7") for k in short)
    assert not res["ac3_pass"] and any(f.startswith("shortfall: ") for f in res["failures"])
    for k in short:
        if k in res["tuples"]:
            assert res["tuples"][k]["shortfall"] and not res["tuples"][k]["passes"]
    rec = res["sampling"]["AC3-F4-R-"]
    assert (rec["family"], rec["regime"], rec["target"], rec["draw_cap"]) == ("F4", "R-", 30, 30)
    assert rec["examined"] == rec["pairs"] + rec["skipped"] and rec["skipped"] > 0
    assert res["skips"]["by_family"]["main"]["F4"]["skipped"] > 0 and "R-" in res["skips"]["by_regime"]["main"]
    assert set(res["skips"]["by_tuple"]) == set(res["sampling"])
    assert {v["kind"] for v in res["sampling"].values()} == {"main", "identity", "calibration"}


def test_sampling_is_deterministic_and_reaches_n_within_its_own_cap():
    a, b = _suite(), _suite()
    assert a == b                                         # same instances, same selection, same statistics
    assert a["n_reached_everywhere"] and a["min_n"] == 30
    for v in a["sampling"].values():
        assert v["pairs"] == 30 and v["examined"] <= v["draw_cap"] == 60
    cal = [v["instance_indices"] for k, v in sorted(a["sampling"].items()) if v["kind"] == "calibration"]
    assert all(lo >= 60 for lo, _ in cal) and len({lo for lo, _ in cal}) == 20       # disjoint from main, each other


def test_calibration_registry_allocation_and_order_are_frozen():
    """D-159 as approved at G2 (spec §17.1): NC-i uses context i mod 6 in this order; allocation 4, 4, 3, 3, 3, 3."""
    from collections import Counter
    from ai_core.rl_training import response_model as RM
    order = [("F2", "R-", 1, "before_fetch"), ("F9", "R-", 1, "before_fetch"),
             ("F4", "R-", 8, "before_first_template"), ("F4", "R+", 8, "before_first_template"),
             ("F7", "R-", 8, "before_first_template"), ("F7", "R+", 8, "before_first_template")]
    expected = [{"id": f"NC-{i:02d}", "family": order[i % 6][0], "regime": order[i % 6][1], "a1": order[i % 6][2],
                 "a2": order[i % 6][2], "context": order[i % 6][3]} for i in range(20)]
    assert list(RM.AC3_CALIBRATION_CONTROLS) == expected
    alloc = Counter((c["family"], c["regime"]) for c in RM.AC3_CALIBRATION_CONTROLS)
    assert [alloc[(f, r)] for f, r, _, _ in order] == [4, 4, 3, 3, 3, 3] and sum(alloc.values()) == 20
    assert RM.catalogue_sha256() == "cbac87dbcfbb0756d90575ba919ca1492a52a88c61199faf9c2af7ad3edf63ee"   # approved at G2


def test_a5_no_branch_tests_join_the_holm_family_and_both_gate_each_family():
    from ai_core.rl_training import response_model as RM
    res = _suite()
    ids = [t["id"] for t in RM.AC3_TUPLES]
    assert set(res["tuples"]) == set(ids) | {i + ac3.NO_BRANCH for i in ids}            # 24 tests, one Holm family
    for f, ok in res["family_has_passing_tuple"].items():
        assert ok == (res["family_composite_pass"][f] and res["family_no_branch_pass"][f])


def test_the_ac3_cache_spec_lists_every_instance_the_suite_draws():
    from ai_core.rl_training import e1
    have = {i.content_sha256 for i in e1.instance_set({"ac3_n": 30})}
    for rec in _suite()["sampling"].values():
        lo, hi = rec["instance_indices"]
        assert {i.content_sha256 for i in ac3.instances_for(rec["family"], hi - lo, offset=lo)} <= have


def test_nested_ci_is_zero_without_a_difference_and_high_with_full_separation():
    assert ac3.nested_bootstrap_ci([("x", "x")] * 40, 20, 20, "t") == (0.0, 0.0)
    lo, hi = ac3.nested_bootstrap_ci([("x", "y")] * 40, 20, 20, "t")
    assert 0.5 < lo <= hi <= 1.0
