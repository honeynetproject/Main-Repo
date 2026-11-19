"""Phase 13A M4: study driver logic (D-164, D-165, D-166): the candidate grid of spec §11.2, labels, and the
ranking that applies the §11.2 selection rule."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts/phase13a"))
import m4_study as M  # noqa: E402


def test_stage1_grid_is_every_alpha_epsilon_pair_at_gamma_09():
    cands = M.stage_configs(1)
    assert len(M.ALPHAS) == 5 and len(M.EPSILONS) == 17 and len(cands) == 85
    assert {c[2] for c in cands} == {0.9} and len({M._label(*c) for c in cands}) == 85
    decays = [e for e in M.EPSILONS if e["kind"] != "constant"]
    assert {e["decay_episodes"] for e in decays} == {60000, 96000}               # f x the 120k pilot cap
    assert M.CAP_EPISODES == 120_000 and M.CAP_SECONDS == 1800 and M.WORKERS == 4 and len(M.PILOT_SEEDS) == 5


def _result(label, seed, safe=True, conv=True, dims=5, val=10.0):
    names = ("C-Q", "C-P", "C-C", "C-V", "C-S")
    return {"label": label, "seed": seed, "converged": conv, "convergence_episode": 4000 if conv else None,
            "stop_reason": "converged" if conv else "hard_cap",
            "final": {"safety": {"ok": safe}, "dims": {n: k < dims for k, n in enumerate(names)},
                      "validation_return": val}}


def test_ranking_puts_safety_before_convergence_before_return_and_ties_to_the_simpler_configuration():
    a = (M.ALPHAS[0], M.EPSILONS[0], 0.9)          # baseline: constant alpha 0.1, constant epsilon 0.1
    b = (M.ALPHAS[3], M.EPSILONS[1], 0.9)          # decaying alpha and epsilon
    c = (M.ALPHAS[1], M.EPSILONS[0], 0.9)
    la, lb, lc = M._label(*a), M._label(*b), M._label(*c)
    res = [_result(la, 1, val=9.0), _result(la, 2, val=9.0),
           _result(lb, 1, val=50.0), _result(lb, 2, safe=False, val=50.0),       # unsafe on one seed
           _result(lc, 1, val=9.0), _result(lc, 2, val=9.0)]
    order = [r["label"] for r in M.rank(res, [a, b, c])]
    assert order[-1] == lb                          # no reward compensates a safety failure
    assert order[:2] == [la, lc]                    # equal return: the baseline values win the tie
    res2 = [_result(la, 1, conv=False, dims=4, val=99.0), _result(la, 2, val=99.0),
            _result(lc, 1, val=1.0), _result(lc, 2, val=1.0)]
    assert [r["label"] for r in M.rank(res2, [a, c])] == [lc, la]                # converged before return


def test_stage_3b_takes_the_all_safe_stage2_configurations_that_stage3_did_not_carry(tmp_path, monkeypatch):
    import json
    cfgs = [[M.ALPHAS[4], e, 0.5] for e in M.EPSILONS[:5]]
    ranking = [{"config": c, "safe_all_seeds": k < 4} for k, c in enumerate(cfgs)]     # top 3 go to stage 3
    (tmp_path / "stage2.json").write_text(json.dumps({"ranking": ranking}))
    monkeypatch.setattr(M, "M4", tmp_path)
    assert M.stage_configs(3) == [tuple(c) for c in cfgs[:3]]
    assert M.stage_configs("3b") == [tuple(cfgs[3])]                                   # safe, not carried; unsafe dropped
    assert M.STAGE_SEEDS["3b"] == M.PILOT_SEEDS


def test_sealed_test_composition_and_verify_only_after_first_derivation(tmp_path, monkeypatch):
    import json
    import run_phase13a as R
    from ai_core.rl_training import personas, splits
    from ai_core.rl_training.canonical import sha256_file, sha256_json
    doc = tmp_path / "doc.md"
    doc.write_text("self-test document\n")
    rec = tmp_path / "rec.json"
    rec.write_text(json.dumps({"k": 1, "document_sha256": sha256_file(doc), "nonce_hex": "ab" * 16,
                               "approved_at_utc": "2000-01-01T00:00:00Z", "approver_quote": "self-test"}))
    insts = R.test_instances(splits.load_approval_record(rec, doc))
    assert len(insts) == 10 * 30 and {x["family"] for x in insts} == set(personas.FAMILIES)
    assert all(x["timing_range"] == list(splits.PROPOSED_TIMING["in_range" if x["j"] < 15 else "held_out"])
               for x in insts)
    assert len({x["instance"].seed for x in insts}) == 300
    rows = [{"family": x["family"], "j": x["j"], "seed": x["instance"].seed, "timing_range": x["timing_range"],
             "content_sha256": x["instance"].content_sha256} for x in insts]
    man = tmp_path / "manifest.json"
    man.write_text(json.dumps({"instances": rows, "set_sha256": sha256_json(rows)}))
    for name, val in (("APPROVAL_RECORD", rec), ("PREREG", doc), ("TEST_MANIFEST", man),
                      ("TEST_ACCESS_LOG", tmp_path / "log.jsonl")):
        monkeypatch.setattr(R, name, val)
    monkeypatch.setattr(R, "git_info", lambda: {"commit": "self-test"})
    assert R.cmd_seal_test(None) == 0                       # an existing manifest is only verified, never rewritten
    man.write_text(json.dumps({"instances": rows[1:], "set_sha256": sha256_json(rows)}))
    assert R.cmd_seal_test(None) == 1
    assert [json.loads(line)["action"] for line in (tmp_path / "log.jsonl").read_text().splitlines()] == ["verify"] * 2
