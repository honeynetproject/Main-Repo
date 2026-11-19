"""Phase 13A M3: E1 — mechanical layer (V1), catalogue and regimes, circularity guard (V3), null-reaction
equivalence (V2), traceability (V4), reaction semantics, lab replay (V5), classification cadences and D-153."""
import ast
import inspect
import json
import sys
from pathlib import Path

import pytest

from ai_core.rl.intent_reward import DEFAULT_CONFIG
from ai_core.rl_training import ac3, e1, mechanical as M, personas, policies, response_model as RM, splits
from ai_core.rl_training.classification import (ClassificationSource, ClassificationSourceError, CadenceState,
                                                D072_FIRST_AT)
from ai_core.rl_training.environments import PersonaEnvironment
from ai_core.rl_training.stepping import EpisodeRun
from ai_core.rl_training.canonical import sha256_file
from ai_core.rl_training.support import SupportModel

ROOT = Path(__file__).resolve().parents[2]
LAB = ROOT / "reports/phase13/cowrie_lab_sessions.json"
SUP = SupportModel(master_seed=5)


def test_v1_names_equal_the_extension():
    sys.path.insert(0, str(ROOT / "cowrie/extension"))
    import cdpcontrol_core as X
    assert M.EGRESS_NAMES == X.PINNED_SAFE_BASELINE_DENY and len(M.EGRESS_NAMES) == 15
    assert {k: tuple(v) for k, v in M.TEMPLATE_COMMANDS.items()} == {k: tuple(v) for k, v in X.PROFILE_G_TEMPLATES.items()}


@pytest.mark.skipif(not LAB.is_file(), reason="Phase 13 lab report absent (owner-run lab data)")
def test_v1_classes_match_the_lab_outputs():
    lab = json.loads(LAB.read_text())
    raw = lab["raw"]
    verdict = {}
    for item in lab["items"]:
        if item["id"].startswith("B") and item["pass"]:
            cmd = item["check"].split("'")[1]
            # B14 reads "never runs its argument"; B6 (`wget &`) is judged from its exact JSONL events (rejected in S1)
            verdict[cmd] = "suppressed in S1" in item["check"] or item["id"] == "B6"
    script_files = {"/tmp/cdp_dl.sh", "sh /tmp/cdp_dl.sh"}             # documented limitation (contents unknown)
    for b in raw["bypass"]:
        if b["command"] in script_files:
            continue
        assert (M.response_class(b["command"], "SAFE_BASELINE") == M.EGRESS_NOT_FOUND) == verdict[b["command"]], \
            b["command"]
        assert M.response_class(b["command"], "PROFILE_A") == M.STOCK
    assert len(verdict) >= 30
    for cmd in raw["G_S1"]:
        assert M.response_class(cmd, "PROFILE_G") == M.TEMPLATE and raw["G_S1"][cmd] != raw["baseline_S2"].get(cmd)


@pytest.mark.skipif(not LAB.is_file(), reason="Phase 13 lab report absent (owner-run lab data)")
def test_v5_lab_replay_predicts_every_failed_event():
    sys.path.insert(0, str(ROOT / "scripts/phase13a"))
    import lab_replay_v5
    res = lab_replay_v5.replay()
    s1, s2 = res["sessions"]["S1"], res["sessions"]["S2"]
    assert res["v5_holds"] and s1["input_events"] == 140 and s1["nested_input_events"] == 5
    ev, vd = s1["cowrie_event_channel"], s1["lab_terminal_verdict_channel"]
    # F-01: 27 Cowrie failed events; 7 further suppressions evidenced by the lab's terminal verdicts, never by events
    assert (ev["cowrie_failed_events"], ev["on_lab_issued_inputs"], ev["on_nested_inputs"]) == (27, 22, 5)
    assert (vd["predicted_suppressions_without_own_cowrie_event"], vd["of_which_shell_c_with_nested_cowrie_event"],
            vd["of_which_wrapper_no_cowrie_event"]) == (7, 3, 4)
    assert s1["predicted_suppressions"] == s1["combined_predicted_suppressions_evidenced"] == 34
    assert s1["script_file_inputs_excluded"] == 2 and s2["predicted_suppressions"] == 0 and s2["equal"]


def test_catalogue_structure_and_grid():
    d = RM.catalogue_description()
    assert {e["category"] for e in d["e_entries"]} == {"E"} and {r["category"] for r in d["s_rules"]} == {"S"}
    assert all(set(p) >= {"levels", "default", "regimes"} and p["default"] in p["levels"] for p in RM.H_PARAMS.values())
    assert RM.RULES_BY_REGIME["R0"] == ("SA-06",) and set(RM.RULES_BY_REGIME["R-"]) == {"SA-02", "SA-04", "SA-06"}
    assert [len(RM.grid(r)) for r in RM.REGIMES] == [3, 27, 81] and len(RM.grid()) == 111
    assert RM.catalogue_sha256() == RM.catalogue_sha256()


def test_v3_circularity_guard_api_and_imports():
    params = list(inspect.signature(RM.react).parameters)
    assert params == ["regime", "point", "state", "command", "response_class", "chooser"]
    tree = ast.parse(Path(RM.__file__).read_text())
    imported = {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)} | \
               {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    for banned in ("intent_reward", "actions", "observations", "support", "stepping", "policies", "agent"):
        assert not any(m and banned in m for m in imported), banned
    src = Path(RM.__file__).read_text()
    for word in ("alignment_table", "risk_exposing", "high_resource", "state_id", "outcome_code", "action_id"):
        assert word not in src, word



# The documented per-step inputs of the reaction function (spec §7.4 item 3 as amended at G2, finding F-02).
PERSONA_STATE_FIELDS = {"family", "downloaders", "payload", "exploration", "fired", "attempts", "skipping_payload"}


def test_v3_persona_state_and_chooser_expose_only_the_documented_inputs():
    import dataclasses
    assert {f.name for f in dataclasses.fields(RM.PersonaState)} == PERSONA_STATE_FIELDS
    assert [n for n in vars(RM.Chooser) if not n.startswith("_")] == ["fires"]


@pytest.mark.parametrize("regime", ["R-", "R+"])
def test_v3_every_e1_call_passes_only_the_documented_inputs(monkeypatch, regime):
    """Runtime check of the boundary: E1 calls ``react`` with the run's fixed (regime, point), the persona's state,
    one of the persona's own commands, that command's response class and a chooser over the step's reaction stream."""
    from ai_core.rl_training.streams import STREAM_REACTION, step_random
    reaction_rngs, calls, real = {}, [], RM.react
    orig_rng = e1.ReactiveEpisode._reaction_rng

    def tagged(self, step):
        r = orig_rng(self, step)
        assert r.getstate() == step_random(self._master, STREAM_REACTION, self._ep, step).getstate()
        reaction_rngs[id(r)] = r
        return r

    def recorder(*args, **kwargs):
        calls.append((args, kwargs))
        return real(*args, **kwargs)
    monkeypatch.setattr(e1.ReactiveEpisode, "_reaction_rng", tagged)
    monkeypatch.setattr(RM, "react", recorder)
    insts = [i for f in ("F2", "F4", "F10") for i in ac3.instances_for(f, 6)]
    env = e1.E1Environment(master_seed=3, run_id="v3", max_steps=50, regime=regime, point={}, apply_delay=0,
                           instances=insts)
    for i, inst in enumerate(insts):
        own = set(inst.scenario.steps[-1].commands or ())
        st0 = RM.initial_state(inst.family, inst.seed, inst.branches, tuple(own))
        own |= set(st0.exploration) | {personas.fetch_command(d, st0.payload) for d in st0.downloaders if st0.payload}
        start = len(calls)
        run = EpisodeRun(env, i, SUP, DEFAULT_CONFIG)
        while not run.done:
            run.decide((1, 8, 2, 0)[run.t % 4])
        for args, kwargs in calls[start:]:
            assert not kwargs and len(args) == 6
            reg, point, state, command, cls, chooser = args
            assert reg == regime and point == RM.resolve_point(regime, {})
            assert isinstance(state, RM.PersonaState) and state.family == inst.family
            assert isinstance(command, str) and command in own
            assert cls in M.CLASSES
            assert type(chooser) is RM.Chooser and id(chooser._draw.__self__) in reaction_rngs
    assert calls


def trace(env, i, policy):
    run = EpisodeRun(env, i, SUP, DEFAULT_CONFIG)
    out = []
    while not run.done:
        s = run.current.build.state_id
        tr = run.decide(policy(s, run.t))
        out.append((s, tr.current.facts, tr.reward, tr.advance.reason, tr.breakdown.profile_after, tr.timing_after,
                    tr.command_profiles, tr.outcome))
    return out, run.ledger


@pytest.mark.parametrize("delay", [0, 2])
def test_v2_r0_reproduces_e0_exactly(delay):
    inst = splits.materialize("val", splits.PROPOSED_TRAINING_FAMILIES, 6)
    e0 = PersonaEnvironment(master_seed=9, run_id="v2", max_steps=50, apply_delay=delay, instances=inst)
    r0 = e1.E1Environment(master_seed=9, run_id="v2", max_steps=50, regime="R0", point={}, apply_delay=delay,
                          instances=inst)
    for pol in (lambda s, t: policies.Myopic().decide(s, t, 0), lambda s, t: (1, 8, 2, 0, 5)[t % 5]):
        for i in range(len(inst)):
            assert trace(e0, i, pol) == trace(r0, i, pol)


def first_dropper(fam="F2"):
    return [i for i in splits.materialize("val", [fam], 6)]


def run_actions(env, i, actions):
    run = EpisodeRun(env, i, SUP, DEFAULT_CONFIG)
    trs = []
    while not run.done:
        trs.append(run.decide(actions(run.t)))
    return trs


def test_v4_and_reactions_droppers():
    inst = first_dropper()
    plus = e1.E1Environment(master_seed=3, run_id="r", max_steps=50, regime="R+", point={"HD-01": 3, "HD-03": 4},
                            apply_delay=0, instances=inst)
    trs = run_actions(plus, 0, lambda t: 1 if t == 0 else 0)          # SAFE_BASELINE before the fetch step
    fetch = trs[0]
    assert fetch.response_classes and M.EGRESS_NOT_FOUND in fetch.response_classes
    assert "SA-01" in fetch.fired_rules                               # V4: classes and fired rules logged
    assert len(fetch.response_classes) == len(fetch.command_profiles)
    minus = e1.E1Environment(master_seed=3, run_id="r", max_steps=50, regime="R-", point={"HD-02": 1.0},
                             apply_delay=0, instances=inst)
    trs = run_actions(minus, 0, lambda t: 1 if t == 0 else 0)
    assert trs[0].fired_rules == ("SA-02",)
    assert trs[1].advance.reason == "session_closed" and trs[1].outcome is None    # abort = session close
    neutral = e1.E1Environment(master_seed=3, run_id="r", max_steps=50, regime="R0", point={}, apply_delay=0,
                               instances=inst)
    assert run_actions(neutral, 0, lambda t: 1 if t == 0 else 0)[0].fired_rules == ()


def test_skip_payload_and_trigger_only_when_reached():
    f9 = [i for i in splits.materialize("val", ["F9"], 12) if any(s.safety_trigger for s in i.scenario.steps)]
    reached = skipped = 0
    for idx, inst in enumerate(f9):
        trig = next(k for k, s in enumerate(inst.scenario.steps) if s.safety_trigger)
        env = e1.E1Environment(master_seed=4, run_id="t", max_steps=50, regime="R-", point={"HD-02": 0.5},
                               apply_delay=0, instances=f9)
        trs = run_actions(env, idx, lambda t: 1 if t == 0 else 0)
        ends = [t.advance.reason for t in trs]
        if "safety_guard" in ends:
            reached += 1
        else:
            skipped += 1
            assert ends[-1] == "session_closed"
    assert reached + skipped == len(f9) and skipped > 0


def test_reactive_episode_rejects_use_after_end():
    inst = first_dropper()
    env = e1.E1Environment(master_seed=3, run_id="r", max_steps=50, regime="R+", point={}, apply_delay=0, instances=inst)
    ep = env.begin(0)
    while True:
        adv = ep.advance(0, "applied" if not ep.is_closing_decision() else None)
        if adv.terminal:
            break
    with pytest.raises(RuntimeError):
        ep.advance(0, "applied")


def test_enumeration_covers_every_live_rendering():
    inst = first_dropper("F2")[:2] + first_dropper("F4")[:2]
    for i, ins in enumerate(inst):
        enumerated = {tuple(s.commands for s in p) for p in e1.enumerate_paths(ins)}
        for regime, point in (("R0", {}), ("R-", {"HD-02": 0.5}), ("R+", {"HD-01": 1, "HD-03": 4})):
            env = e1.E1Environment(master_seed=11, run_id="c", max_steps=50, regime=regime, point=point,
                                   apply_delay=0, instances=inst)
            for acts in (lambda t: 1, lambda t: 8, lambda t: 0, lambda t: (1, 8)[t % 2]):
                run = EpisodeRun(env, i, SUP, DEFAULT_CONFIG)
                seen = [run.episode.first_render.commands]
                while not run.done:
                    tr = run.decide(acts(run.t))
                    if tr.advance.next is not None:
                        seen.append(tr.advance.next.facts and run.episode._prev_commands)
                assert any(tuple(seen) == p[:len(seen)] for p in enumerated), (regime, ins.family)


class _Tokens:
    def __init__(self, n):
        self.n = n

    def count(self, text):
        return self.n


def test_d072_cadence():
    src = ClassificationSource("scripted", "d072_provisional", tokens=_Tokens(50))
    from ai_core.rl.scenarios import model
    spec = model(Discovery=0.9)
    st = CadenceState()
    ids = iter(f"00000000-0000-4000-8000-{i:012d}" for i in range(100))
    nxt = lambda: next(ids)  # noqa: E731
    assert src.result(st, session_id="s1", full_session="a", count=3, closing=False, spec=spec, new_id=nxt) is None
    first = src.result(st, session_id="s1", full_session="a b", count=D072_FIRST_AT, closing=False, spec=spec, new_id=nxt)
    assert first is not None and st.classified == 1
    long = ClassificationSource("scripted", "d072_provisional", tokens=_Tokens(200))
    st2 = CadenceState()
    r1 = long.result(st2, session_id="s1", full_session="x", count=16, closing=False, spec=spec, new_id=nxt)
    r2 = long.result(st2, session_id="s1", full_session="x y", count=18, closing=False, spec=spec, new_id=nxt)
    assert r2 is r1                                                   # over 128 tokens: carried, not re-classified
    r3 = long.result(st2, session_id="s1", full_session="x y z", count=19, closing=True, spec=spec, new_id=nxt)
    assert r3 is not r1 and st2.classified == 2                       # always at session close


def test_d153_rebinding_only_touches_identity_fields(tmp_path):
    sys.path.insert(0, str(ROOT / "scripts/phase13a"))
    import build_router_cache as B
    from ai_core.rl_training.classification import RouterCache, cache_key
    res = {"schema_version": "1.1", "session_id": "cache", "classification_id": "00000000-0000-4000-8000-000000000009",
           "method": "rule_fallback", "status": "degraded", "predicted_labels": ["Discovery"], "latency_ms": 0.1}
    key = cache_key("uname -a", 1, "section0-v1", None)
    path = tmp_path / "c.sqlite"
    B.write_db(path, {"format": "cdp-router-cache-v1", "variant": "rules"},
               "CREATE TABLE entries (key TEXT PRIMARY KEY, result TEXT NOT NULL)", [(key, json.dumps(res))],
               "INSERT INTO entries VALUES (?, ?)")
    cache = RouterCache(path)
    src = ClassificationSource("router-cache", "every_snapshot", cache=cache)
    out = src.result(CadenceState(), session_id="sess-7", full_session="uname -a", count=1, closing=False, spec=None,
                     new_id=lambda: "00000000-0000-4000-8000-000000000042")
    assert {k for k in res if out[k] != res[k]} == {"session_id", "classification_id"}
    assert cache.get(key) == res                                      # the stored dict is unchanged
    with pytest.raises(ClassificationSourceError):
        src.result(CadenceState(), session_id="s", full_session="other", count=2, closing=False, spec=None,
                   new_id=lambda: "x")
    with pytest.raises(ClassificationSourceError):
        RouterCache(path, "0" * 64)                                   # pinned hash mismatch


def test_cache_content_hash_ignores_only_identity_and_latency(tmp_path):
    sys.path.insert(0, str(ROOT / "scripts/phase13a"))
    import build_router_cache as B
    from ai_core.rl_training.classification import cache_key
    key = cache_key("uname -a", 1, "section0-v1", None)

    def build(name, **over):
        res = {"schema_version": "1.1", "session_id": "cache", "classification_id": "00000000-0000-4000-8000-000000000001",
               "method": "rule_fallback", "predicted_labels": ["Discovery"], "latency_ms": 0.1, **over}
        path = tmp_path / name
        B.write_db(path, {"format": "cdp-router-cache-v1", "build": name},
                   "CREATE TABLE entries (key TEXT PRIMARY KEY, result TEXT NOT NULL)", [(key, json.dumps(res))],
                   "INSERT INTO entries VALUES (?, ?)")
        return path
    a = build("a.sqlite")
    b = build("b.sqlite", classification_id="00000000-0000-4000-8000-000000000002", latency_ms=7.5)
    c = build("c.sqlite", predicted_labels=["Execution"])
    assert sha256_file(a) != sha256_file(b)                           # rebuilds differ as files (D-153)
    assert B.content_sha256(a) == B.content_sha256(b)                 # but not in content
    assert B.content_sha256(a) != B.content_sha256(c)                 # a real result change is visible


def test_cache_builder_routes_only_through_the_router():
    src = (ROOT / "scripts/phase13a/build_router_cache.py").read_text()
    imports = [l.strip() for l in src.splitlines() if l.strip().startswith(("from ai_core.classifier", "import ai_core.classifier"))]
    assert imports == ["from ai_core.classifier import ClassificationMetadata, ClassifierRouter"]
    import_lines = [l for l in src.splitlines() if l.strip().startswith(("import ", "from "))]
    assert not any(w in l for l in import_lines for w in ("loader", "SessionClassifier", "adapter"))
