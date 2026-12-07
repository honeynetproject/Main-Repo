"""MC agent v2, Stage 5 tooling (D-347): the chi-square bound, the pinned n procedure (E1, E2) against the
pre-registration's reference table, the A/A drift rule, the pilot's sealing, the arm switch with a fake host and the
pins. [IMPL]; no live run, no Docker, no confirmation seed."""
import importlib.util
import json
import math
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("adaptive_v2_stage5", ROOT / "scripts/adaptive_v2/stage5.py")
S5 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(S5)


@pytest.mark.parametrize("k,ref", [(99, 81.44925275098248), (149, 127.34931138601192), (199, 173.89952613733632),
                                   (249, 220.8633696114233)])
def test_chi_square_lower_quantile_matches_scipy(k, ref):
    assert math.isclose(S5.chi2_ppf(0.10, k), ref, rel_tol=1e-9)       # reference values from scipy.stats.chi2.ppf


def test_sigma_upper_bound_uses_the_lower_tail():
    assert math.isclose(S5.sigma_upper(1.0, 200), 1.0697377918970987, rel_tol=1e-9)   # pre-registration E7
    assert S5.sigma_upper(1.0, 100) > S5.sigma_upper(1.0, 200) > 1.0


@pytest.mark.parametrize("sd,n_target,n_run", [(0.5, 120, 140), (1.0, 120, 140), (2.0, 280, 320), (3.2, 720, 800)])
def test_n_reproduces_the_pre_registered_reference_table(sd, n_target, n_run):
    c = S5.compute_n(sd)
    assert (c["n_target"], c["n_run"], c["feasible"]) == (n_target, n_run, True)      # pre-registration §3 E1
    assert c["conjunction_power_at_n_target"] >= 0.80 and c["confirmation_positions"] == ["heldout", 6000, n_run]


def test_the_cap_makes_the_claim_infeasible_and_no_looser_margin_is_used():
    c = S5.compute_n(4.5)
    assert c["n_target"] > 1200 and not c["feasible"] and c["confirmation_positions"] is None
    assert c["outcome"].startswith("not performed")


def test_conjunction_power_is_the_product_and_n_is_raised_when_it_falls_short():
    comps = {"a": (0.3, 2.0), "b": (0.84, 2.52), "c": (1.07, 1.57)}
    p = S5.conjunction_power(280, comps)
    za = S5.NormalDist().inv_cdf(0.95)
    assert math.isclose(p, math.prod(S5.NormalDist().cdf(e * math.sqrt(280) / s - za) for e, s in comps.values()))
    weak = {**S5.PLAN, "planning": {"random": {"effect": 0.42, "sd": 2.52}, "static-a": {"effect": 0.27, "sd": 1.57}}}
    c = S5.compute_n(1.0, weak)                                         # two comparisons near 0.8 each
    assert c["raised_for_conjunction_steps"] > 0 and c["conjunction_power_at_n_target"] >= 0.80


def test_resampling_check_ignores_the_pilot_mean():
    shifted = [d + 5.0 for d in (-0.4, 0.2, 0.1, -0.1, 0.3, -0.2)] * 20
    plain = [d for d in (-0.4, 0.2, 0.1, -0.1, 0.3, -0.2)] * 20
    assert S5.resampling_power(shifted, 120, 0.3) == S5.resampling_power(plain, 120, 0.3) > 0.9


def ep(fam, seed, ret, aligned=True):
    return {"family": fam, "seed": seed, "split": "heldout", "return": ret, "aligned": aligned}


def arm(eps, **kw):
    return {"dir": "d", "episodes": eps, "records": len(eps), "not_ok": 0, "unmapped": 0, "misaligned": 0,
            "wrong_arm": [], **kw}


def test_aa_drift_rule_and_pairing():
    a = arm([ep("P1", i, 7.0 + (i % 3) * 0.1) for i in range(40)] + [ep("P2", 99, 1.0, aligned=False)])
    same = arm([ep("P1", i, 7.0 + (i % 3) * 0.1 + (0.05 if i % 2 else -0.05)) for i in range(40)])
    res = S5.analyse_aa(a, same)
    assert res["pairs"] == 40 and not res["drift_found"] and res["confirmation_arm_order"] == "sequential"
    drifted = arm([ep("P1", i, 7.0 + (i % 3) * 0.1 - 0.3) for i in range(40)])
    res = S5.analyse_aa(a, drifted)
    assert res["drift_found"] and res["confirmation_arm_order"] == "interleaved by block" and res["valid"]
    assert not S5.analyse_aa(a, arm(drifted["episodes"], wrong_arm=[{"session": "x"}]))["valid"]


def test_pilot_evidence_holds_no_mean_and_the_sealed_file_does():
    cand = arm([ep("P1", i, 8.0 + (i % 5) * 0.2) for i in range(60)])
    exp = arm([ep("P1", i, 7.9 + (i % 4) * 0.2) for i in range(60)])
    ev, sealed = S5.analyse_pilot(cand, exp)
    text = json.dumps(ev)
    assert ev["pairs"] == 60 and ev["sigma_ub_90"] > ev["sigma_d"] > 0 and ev["valid"]
    assert "mean" not in text.replace("mean difference and both arm means", "")
    assert sealed["mean_difference_candidate_minus_rule_v2"] == pytest.approx(
        sum(sealed["differences"]) / 60) and len(sealed["differences"]) == 60


def test_env_rewrite_keeps_every_other_key():
    text = "GUARD_MODE=detect\nAI_CORE_API_TOKEN=secret\nORCHESTRATOR_MODE=shadow\nADAPTIVE_AGENT=v2\nADAPTIVE_POLICY=random\n"
    out = S5.rewrite_env(text, S5.env_lines("rule-v2"))
    assert "GUARD_MODE=detect" in out and "AI_CORE_API_TOKEN=secret" in out
    assert out.count("ORCHESTRATOR_MODE=") == 1 and "ORCHESTRATOR_MODE=act-frozen" in out
    assert f"ADAPTIVE_QTABLE_SHA256={S5.WARM_START_SHA256}" in out and "ADAPTIVE_POLICY=rule-v2" in out
    back = S5.rewrite_env(out, S5.env_lines("shadow"))
    assert "ADAPTIVE_POLICY" not in back and "ADAPTIVE_QTABLE_SHA256" not in back and "ORCHESTRATOR_MODE=shadow" in back
    with pytest.raises(SystemExit):
        S5.env_lines("expert")


class FakeHost:
    def __init__(self, status):
        self.status, self.calls = status, []

    def sudo_ready(self):
        pass

    def egress(self, label):
        p = S5.ROOT / "reports" / "adaptive_v2" / "egress" / f"test-{label}.txt"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("")
        return p

    def compose(self, *a):
        self.calls.append(a)

    def agent_status(self):
        return self.status


def test_switch_with_a_fake_host(tmp_path, monkeypatch):
    monkeypatch.setattr(S5, "REPORTS", tmp_path / "reports")
    env = tmp_path / ".env"
    env.write_text("GUARD_MODE=detect\nORCHESTRATOR_MODE=shadow\n")
    env.chmod(0o600)
    good = {"mode": "act-frozen", "policy": "rule-v2", "qtable_loaded_sha256": S5.WARM_START_SHA256,
            "versions": {"agent": "cdp-adaptive-agent-v2"}}
    host = FakeHost(good)
    try:
        rec = S5.switch("rule-v2", host=host, env_path=env, wait=lambda s: None)
        assert rec["check"] == "OK" and host.calls == [("up", "-d", "--no-deps", "ai-core")]
        assert oct(env.stat().st_mode & 0o777) == "0o600" and "ADAPTIVE_POLICY=rule-v2" in env.read_text()
        bad = S5.switch("agent", host=FakeHost(good), env_path=env, wait=lambda s: None)
        assert bad["check"].startswith("MISMATCH")
        assert len((tmp_path / "reports" / "stage5-switch-log.jsonl").read_text().splitlines()) == 2
    finally:
        for p in (S5.ROOT / "reports" / "adaptive_v2" / "egress").glob("test-switch-*.txt"):
            p.unlink()


def test_arm_episodes_flags_a_run_that_is_not_the_arm(monkeypatch):
    import live as LV
    run = {"records": [{"ok": True, "cowrie_session": "a"}, {"ok": False}, {"ok": True, "cowrie_session": None}]}
    monkeypatch.setattr(LV, "load_run", lambda d: run)
    monkeypatch.setattr(LV, "frozen_episodes", lambda lab, r: [
        {**ep("P1", 1, 7.0), "session": "a", "modes": ["act-frozen"], "policies": ["agent"],
         "qtables": [S5.WARM_START_SHA256]}])
    res = S5.arm_episodes(Path("x"), policy="rule-v2", lab=object())
    assert res["not_ok"] == 1 and res["unmapped"] == 1 and len(res["wrong_arm"]) == 1
    assert not S5.arm_episodes(Path("x"), policy="agent", lab=object())["wrong_arm"]


def test_run_commands_use_only_the_pre_registered_sets():
    assert "--set heldout --start 5000 --sessions 100" in S5.run_command("aa-1")
    assert "--set heldout --start 5200 --sessions 200" in S5.run_command("pilot-expert")
    for name in S5.RUNS:
        assert "6000" not in S5.run_command(name)                      # never a confirmation seed


def test_addendum_and_pin_guard(tmp_path):
    add = S5.addendum_stage5()
    assert set(add["code_sha256"]) == set(S5.CODE) and add["plan"]["delta_live"] == 0.3
    L = S5._ladder()
    pin = tmp_path / "pin.json"
    pin.write_text(json.dumps({"sha256": {}, "addenda": []}))
    with pytest.raises(SystemExit):
        S5.check_pins(pin)
    f = tmp_path / "a.json"
    f.write_text(json.dumps(add))
    L.add_pin(pin, f, "stage5")
    assert S5.check_pins(pin)["tool"] == S5.STAGE5_VERSION
