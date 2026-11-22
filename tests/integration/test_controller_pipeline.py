"""Phase 13 integration: agent -> pipeline -> ExecutingControllerPort -> RLController -> adapter.

Specification section 5 (integration list). The adapter is a controlled fake: these tests prove the
hand-off, dispatch, record-keeping and Phase 12 accounting, not that Cowrie behaviour changes."""
import hashlib
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

import controller as C
from ai_core.rl import DecisionPipeline, LearningParams, QLearningAgent, TransitionContext
from ai_core.rl import intent_reward as IR
from ai_core.rl.actions import PROFILES, REGISTRY, SAFE_BASELINE
from ai_core.rl.reward_scenarios import REWARD_SCENARIOS
from ai_core.rl.scenarios import scripted_result
from ai_core.rl.simulator import RULE_ID
from controller.adapter import AdapterOutcome
from tests.controller_fakes import (FIXED_NOW, FIXED_NOW_ISO, FakeCowrieAdapter, ScriptedAgent, StrictFakeAdapter,
                                    fixed_clock, session_rows)

ROOT = Path(__file__).resolve().parents[2]
START = datetime(2026, 11, 16, 9, 0, 0, tzinfo=timezone.utc)

# Phase 11/12 files that Phase 13 must leave untouched (SHA-256 at the Phase 12 completion commit e16f22f).
PROTECTED = {
    "ai_core/rl/intent_reward.py": "91bf1bfa758aa36608fb759469fa740081d3e015bbe97c771e7d97b4f3dbc202",
    "ai_core/rl/reward.py": "604dbbf495e3f97f86760f449d3fa70dae3126c9a4f6ebb9c1b7810d43a01150",
    "ai_core/rl/simulator.py": "377916dc9222c29323ba07cdd0a1182e8edeb05f8b79ee917966552446765b1d",
    "ai_core/rl/actions.py": "f5dc9e2e5e1992ce7f7f553bcc8f1783995fd3a2d4e63c8268585946278ee4a4",
    "ai_core/rl/agent.py": "6e59fea93d51d28e85b7ccf0103159757baee55fea6ac491b148c89da732d9cb",
    "ai_core/rl/store.py": "d57b44f491c6ffc74da053412f0f5951361e7216b088b5816e56803ee303870d",
    "ai_core/rl/controller_port.py": "716df73ea7f77fb0f4c8ec312521886d72842fada5f671d89ebdfe99b279c3ee",
    "ai_core/rl/pipeline.py": "62ded9e718b8a8cd935169b5051839498cac2846a4b325a9951037dc612f6aa1",
    "ai_core/rl/reward_scenarios.py": "2ed17600add61581de553a4690df0bc115136ee6745707542d7a1540dcba324f",
    "ai_core/rl/scenarios.py": "c076d3545a6c5ed49d137d94acefb797ede85bdb9666f663ffcd3bbe7ddaa6f5",
    "tests/unit/test_reward_components.py": "8fae85268f7d961eeb517937ccee95633656472f3ca776339a68a444d0f3e940",
    "tests/unit/test_reward_function.py": "a87e967bfa3d7f9fb18fc51e3263eccd27da5930c1d303d262bfa6c050662a80",
    "tests/integration/test_phase12_reward_sim.py": "7f6a755140dfe43917d52d1b67ccbb434cad8ba977ac0c7c1c4ddd7474271118",
    "tests/unit/test_action_registry.py": "a6cde0738c71c0d177ac29d84321a818fb9e895d8a1992091b71a6737004a2ea",
    "tests/unit/test_qlearning.py": "109ef2bd2009735129aa4544c8a08c618aaece44cb71a6f86859264f8a3de348",
    "tests/unit/test_qtable_store.py": "a9df6a9161fdd631a4c1a4a5cc0cc366fe78f872001a33c59643fbffd73e46e2",
    "tests/unit/test_simulator.py": "ab8226cac146cb6a0cfa9a7d477f2ecd6b9eea73ab8a42b1fb0d440f2a9bb469",
    "tests/unit/test_phase11_schemas.py": "abacf442e5137e3e13f0e776413440155dce33f466d39d21ede3a87663a4e0d7",
    # D-151 (2026-11-17): revised pin after the guard exemption for ai_core/rl_training/ (was 9764f11f...).
    # D-173 (2026-11-19): revised again after the guard exemption for ai_core/orchestrator/ (was 2f1d195e...).
    # D-251 (2026-11-22): revised again after the guard exemption for ai_core/adaptive/ (was f7d01b98...).
    "tests/integration/test_phase11_pipeline.py": "2adfcc2ca4e59fd2ff2afe2b40f179a611cb6ab7c60b11bca5fa95b2cd903d07",
}


def ids(prefix="00000000"):
    n = iter(range(10 ** 6))
    return lambda: f"{prefix}-0000-4000-8000-{next(n):012d}"


def make_pipeline(agent, adapter=None, statuses=None, **kw):
    adapter = FakeCowrieAdapter() if adapter is None else adapter
    status = C.StaticSessionStatus(statuses if statuses is not None else {})
    ctrl = C.RLController(adapter, session_status=status, clock=fixed_clock, **kw)
    port = C.ExecutingControllerPort(ctrl, episode_id=kw.get("episode_id"))
    pipe = DecisionPipeline(agent, port=port, id_factory=ids(), clock=lambda: FIXED_NOW_ISO)
    return pipe, ctrl, adapter, status


def _iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def scenario_snapshots(scenario, session_id):
    """Rows and classifications for one Phase 12 persona, as the simulator builds them."""
    out = []
    for t, step in enumerate(scenario.steps):
        last = START + timedelta(seconds=step.elapsed_s)
        row = {"session_id": session_id, "started_at_utc": _iso(START), "last_activity_at_utc": _iso(last),
               "command_count": step.command_count, "full_session": step.full_session, "full_session_rule": RULE_ID,
               "status": "closed" if t == len(scenario.steps) - 1 else "active"}
        cls = scripted_result(session_id, step.command_count, step.classification, ids("1" * 8)()) \
            if step.classification is not None else None
        out.append((row, cls, step))
    return out


# ---- hand-off and dispatch ----------------------------------------------------------------------

def test_agent_selection_reaches_the_controller_without_adapter_access():
    sessions = {f"s{i:02d}": "active" for i in range(12)}
    pipe, ctrl, adapter, _ = make_pipeline(QLearningAgent(LearningParams(epsilon=0.5), seed=3), statuses=sessions)
    decisions = [pipe.decide(session_rows(sid)) for sid in sessions for _ in range(3)]
    assert {d.submission.port for d in decisions} == {"controller"}
    for d in decisions:
        r = ctrl.result(d.decision_id)
        assert r is not None and d.submission.status == r.status in C.FINAL_STATUSES
        assert (r.action_id, r.session_id, r.idempotency_key) == (d.action_id, d.session_id, d.request.idempotency_key)
        assert d.to_dict()["submission"]["status"] == r.status
    assert len(adapter.calls) == sum(1 for r in ctrl.results if r.adapter_invoked)
    for (sid, profile, previous, deadline), r in zip(adapter.calls, [r for r in ctrl.results if r.adapter_invoked]):
        assert (sid, profile, previous) == (r.session_id, r.requested_profile, r.previous_profile)
    # the agent, the pipeline and its memory hold no reference to the adapter or the controller
    for obj in (pipe.agent, pipe.builder, pipe.agent.table):
        assert not any(v is adapter or v is ctrl for v in vars(obj).values())
    assert isinstance(vars(pipe)["port"], C.ExecutingControllerPort)
    assert {d.action_id for d in decisions} >= {0, 1, 2} and {r.status for r in ctrl.results} == {"applied"}


def test_controller_validates_and_dispatches_the_scripted_sequence():
    pipe, ctrl, adapter, _ = make_pipeline(ScriptedAgent([2, 3, 0, 1, 5, 5, 0]), statuses={"s1": "active"})
    results = [ctrl.result(pipe.decide(session_rows("s1")).decision_id) for _ in range(7)]
    assert [r.status for r in results] == ["applied"] * 7
    assert [r.result_code for r in results] == ["profile_already_active", "profile_applied", "no_op", "profile_applied",
                                                "profile_applied", "profile_already_active", "no_op"]
    assert [r.active_profile for r in results] == ["PROFILE_A", "PROFILE_B", "PROFILE_B", SAFE_BASELINE, "PROFILE_D",
                                                   "PROFILE_D", "PROFILE_D"]
    assert [c[1] for c in adapter.calls] == ["PROFILE_A", "PROFILE_B", SAFE_BASELINE, "PROFILE_D", "PROFILE_D"]
    assert adapter.state["s1"] == ctrl.profile_state("s1").active_profile == "PROFILE_D"


def test_adapter_is_reached_only_through_its_protocol():
    adapter = StrictFakeAdapter()
    pipe, ctrl, _, _ = make_pipeline(ScriptedAgent([3, 4, 0, 1]), adapter=adapter, statuses={"s1": "active"})
    for _ in range(4):
        pipe.decide(session_rows("s1"))
    assert set(adapter.accessed) <= {"name", "version", "mechanism", "cowrie_version", "supported_profiles", "apply_profile"}
    assert len(adapter.calls) == 3 and adapter.accessed.count("apply_profile") == 4     # one callable check, three calls


def test_resulting_active_profile_matches_the_controller_record():
    pipe, ctrl, adapter, _ = make_pipeline(ScriptedAgent([3, 6, 0, 8, 1]), statuses={"a": "active", "b": "active"})
    for sid in ("a", "b"):
        for _ in range(5):
            r = ctrl.result(pipe.decide(session_rows(sid)).decision_id)
            assert r.active_profile == ctrl.profile_state(sid).active_profile == adapter.state.get(sid, "PROFILE_A")
    assert ctrl.profile_state("a").active_profile == SAFE_BASELINE and ctrl.profile_state("b").active_profile == SAFE_BASELINE


def test_failure_paths_preserve_the_last_known_valid_profile():
    adapter = FakeCowrieAdapter()
    pipe, ctrl, _, _ = make_pipeline(ScriptedAgent([3, 4, 5, 0, 1]), adapter=adapter, statuses={"s1": "active"})
    ok = ctrl.result(pipe.decide(session_rows("s1")).decision_id)
    adapter.fail_next = AdapterOutcome(False, "adapter_error", "refused")
    failed = ctrl.result(pipe.decide(session_rows("s1")).decision_id)
    adapter.fail_next = RuntimeError("partial")
    crashed = ctrl.result(pipe.decide(session_rows("s1")).decision_id)
    noop = ctrl.result(pipe.decide(session_rows("s1")).decision_id)
    safe = ctrl.result(pipe.decide(session_rows("s1")).decision_id)
    assert (ok.status, failed.status, crashed.status, noop.status, safe.status) == ("applied", "failed", "failed", "applied", "applied")
    assert failed.active_profile == crashed.active_profile == noop.active_profile == "PROFILE_B"
    assert crashed.rollback == "restored" and failed.rollback is None
    assert safe.active_profile == SAFE_BASELINE and adapter.state["s1"] == SAFE_BASELINE
    assert [d for d in (failed, crashed) if d.profile_applied] == []


def test_noop_and_safe_baseline_remain_distinct_end_to_end():
    pipe, ctrl, adapter, _ = make_pipeline(ScriptedAgent([0, 1, 2, 0]), statuses={"s1": "active"})
    r = [ctrl.result(pipe.decide(session_rows("s1")).decision_id) for _ in range(4)]
    assert (r[0].requested_profile, r[1].requested_profile, r[2].requested_profile) == (None, SAFE_BASELINE, "PROFILE_A")
    assert (r[0].active_profile, r[1].active_profile, r[2].active_profile, r[3].active_profile) == \
        ("PROFILE_A", SAFE_BASELINE, "PROFILE_A", "PROFILE_A")
    assert [c[1] for c in adapter.calls] == [SAFE_BASELINE, "PROFILE_A"]
    assert len({r[0].result_code, r[1].result_code}) == 2 and SAFE_BASELINE != "PROFILE_A"


# ---- Phase 12 accounting --------------------------------------------------------------------------

def run_episode_with_reward(scenario, episode_id, adapter_faults=None):
    """Decide every snapshot of a persona through the controller, then pay the Phase 12 reward with the
    controller's real outcomes. Returns (results, breakdowns, ledgers_after_each_step)."""
    adapter = FakeCowrieAdapter()
    sid = f"{episode_id}-session"
    pipe, ctrl, _, status = make_pipeline(ScriptedAgent([3, 0, 1, 2, 5, 8, 0, 6]), adapter=adapter)
    reward = IR.IntentAwareReward()
    snaps = scenario_snapshots(scenario, sid)
    builds, results, outcomes = [], [], []
    for t, (row, cls, step) in enumerate(snaps):
        status.set(sid, row["status"])
        if adapter_faults and t in adapter_faults:
            adapter.fail_next = adapter_faults[t]
        d = pipe.decide(row, cls)
        builds.append(d.build)
        results.append(ctrl.result(d.decision_id))
    breakdowns, ledgers = [], []
    for t in range(len(snaps)):
        closing = t == len(snaps) - 1
        end = IR.END_SESSION_CLOSED if closing else None
        outcome = C.reward_outcome(results[t], closing_decision=closing)
        outcomes.append(outcome)
        before = IR.snapshot_facts(builds[t], commands=snaps[t][2].commands,
                                   previous_commands=snaps[t - 1][2].commands if t else None, ioc=IR.IOC_UNAVAILABLE)
        after = None if closing else IR.snapshot_facts(builds[t + 1], commands=snaps[t + 1][2].commands,
                                                       previous_commands=snaps[t][2].commands, ioc=IR.IOC_UNAVAILABLE)
        ev = IR.RewardEvidence(episode_id, t, builds[t].state_id, results[t].action_id, outcome, end, before, after)
        ctx = TransitionContext(episode_id, t, builds[t].state_id, results[t].action_id,
                                None if closing else builds[t + 1].state_id, closing, end, evidence=ev)
        reward.reward(ctx)
        breakdowns.append(reward.last_breakdown)
        ledgers.append(reward.ledger(episode_id))
    return results, breakdowns, ledgers, outcomes


def test_phase12_receives_the_real_outcomes_and_its_profile_in_effect_agrees_with_the_controller():
    scenario = max(REWARD_SCENARIOS, key=lambda s: len(s.steps))
    faults = {2: AdapterOutcome(False, "adapter_error", "refused")}      # the 3rd decision (Return-to-safe) fails
    results, breakdowns, ledgers, outcomes = run_episode_with_reward(scenario, "ep-agree", faults)
    assert len(results) == len(scenario.steps) >= 5
    for t, (r, b) in enumerate(zip(results, breakdowns)):
        closing = t == len(results) - 1
        assert b.outcome == outcomes[t] == (None if closing else r.status)
        assert b.action_id == r.action_id and b.profile_after == r.active_profile
        assert b.flags["action_failed"] == (r.status in IR.FAILED_OUTCOMES and not closing)
        assert b.raw["action_failure"] == (IR.DEFAULT_CONFIG.action_failure_penalty if b.flags["action_failed"] else 0.0)
        if ledgers[t] is not None:
            assert ledgers[t].profile == r.active_profile
    assert results[2].status == "failed" and results[2].requested_profile == SAFE_BASELINE
    assert results[2].active_profile == results[1].active_profile == "PROFILE_B"
    assert breakdowns[2].profile_before == breakdowns[2].profile_after == "PROFILE_B" and breakdowns[2].total < 0
    assert results[-1].status == "expired" and outcomes[-1] is None and breakdowns[-1].total == 0.0


def test_simulated_outcome_rates_stay_separate_from_real_controller_outcomes():
    # The simulator's outcome generator (D-122) is untouched by Phase 13 and never consults a controller.
    src = (ROOT / "ai_core/rl/simulator.py").read_text()
    assert "_simulated_outcome" in src and "controller" not in src.lower().replace("controller_port", "").replace("controllerport", "")
    from ai_core.rl import run_simulation
    r = run_simulation(seed=20261116, episodes=500)
    assert (r.log_sha256, r.table_sha256) == ("fe6444a66e51485297fcdc97db32c55437023c14a590b0f832d21bce2282f78e",
                                             "fdd7ab58113a74ea1fe378c8d9cc44ae875f3608a11961fe1e1d88262a009010")


def test_phase11_and_phase12_code_and_tests_are_unchanged():
    for rel, digest in PROTECTED.items():
        assert hashlib.sha256((ROOT / rel).read_bytes()).hexdigest() == digest, rel


# ---- production configuration -----------------------------------------------------------------

def test_production_adapter_through_the_pipeline_never_reports_applied_for_a_profile():
    pipe, ctrl, _, _ = make_pipeline(QLearningAgent(LearningParams(epsilon=1.0), seed=5), adapter=C.UnverifiedCowrieAdapter(),
                                     statuses={"s1": "active"})
    decisions = [pipe.decide(session_rows("s1")) for _ in range(40)]
    assert {d.action_id for d in decisions} == set(range(9))
    for d in decisions:
        r = ctrl.result(d.decision_id)
        if d.action_id == 0:
            assert d.submission.status == "applied" and r.result_code == "no_op"
        else:
            assert d.submission.status == "rejected" and r.result_code == "profile_unsupported" and not r.adapter_invoked
    assert ctrl.profile_state("s1").active_profile == "PROFILE_A" and ctrl.profile_state("s1").source == "assumed_initial"
    assert [b.support for b in ctrl.allowlist] == ["unverified"] * 8


def test_sqlite_status_source_expires_closed_sessions_through_the_pipeline(conn, tmp_path):
    from tests.conftest import ingest_dicts, make_event
    ingest_dicts(conn, [make_event("live01", "cowrie.session.connect"), make_event("live01", input="id"),
                        make_event("gone01", "cowrie.session.connect"), make_event("gone01", input="id"),
                        make_event("gone01", "cowrie.session.closed")])
    ctrl = C.RLController(FakeCowrieAdapter(), session_status=C.SQLiteSessionStatus(tmp_path / "t.sqlite3"),
                          clock=fixed_clock)
    pipe = DecisionPipeline(ScriptedAgent([3, 3]), port=C.ExecutingControllerPort(ctrl), id_factory=ids(),
                            clock=lambda: FIXED_NOW_ISO)
    live = pipe.decide(session_rows("live01"))
    gone = pipe.decide(session_rows("gone01", status="closed"))
    assert live.submission.status == "applied" and ctrl.result(live.decision_id).active_profile == "PROFILE_B"
    assert gone.submission.status == "expired" and ctrl.result(gone.decision_id).result_code == "session_closed"


# ---- package boundaries ---------------------------------------------------------------------------

def test_controller_package_loads_no_ml_library_and_ai_core_never_imports_it():
    code = ("import sys, controller; "
            "print(sorted(m for m in sys.modules if m.split('.')[0] in ('torch', 'transformers', 'numpy') "
            "or m.startswith('ai_core.classifier')))")
    out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "[]"
    for p in (ROOT / "ai_core").rglob("*.py"):
        assert not re.search(r"^\s*(import|from)\s+controller\b", p.read_text(), re.M), p
    # Phase 15 v2 (D-283): plus ai_core.adaptive, restricted to its actions and state modules by test_phase13v2_scans.
    allowed = re.compile(r"^\s*(?:from|import)\s+(ai_core\.rl|ai_core\.observations|ai_core\.adaptive|\.|controller\.)")
    # D-179 (2026-11-19): the controller service adds standard-library modules (argparse, hmac, logging, queue,
    # signal); the intent is unchanged - standard library only - so the hand-written list became the interpreter's.
    stdlib = set(sys.stdlib_module_names)
    for p in (ROOT / "controller").glob("*.py"):
        for m in re.finditer(r"^\s*(?:from\s+(\S+)\s+import|import\s+(\S+))", p.read_text(), re.M):
            mod = (m.group(1) or m.group(2)).split(".")[0]
            assert allowed.match(m.group(0)) or mod in stdlib, (p, m.group(0))
    assert not list((ROOT / "controller").rglob("*.py.orig"))


# ---- second pass: the pipeline through the HTTP adapter and a backend restart (design v3 P1-P2) ----

def test_p1_pipeline_through_the_http_adapter_and_a_backend_restart():
    from controller.cowrie_http_adapter import CowrieHttpAdapter
    from tests.controller_fakes import FAKE_TOKEN, FakeExtensionServer
    server = FakeExtensionServer().start()
    try:
        server.live.update({"s1", "s2"})
        adapter = CowrieHttpAdapter(server.base_url, FAKE_TOKEN, timeout_s=2.0)
        status = C.StaticSessionStatus({"s1": "active", "s2": "active"})
        ctrl = C.RLController(adapter, session_status=status, clock=fixed_clock)
        pipe = DecisionPipeline(ScriptedAgent([8, 1, 0, 3]), port=C.ExecutingControllerPort(ctrl), id_factory=ids(),
                                clock=lambda: FIXED_NOW_ISO)
        results = [ctrl.result(pipe.decide(session_rows("s1")).decision_id) for _ in range(4)]
        assert [r.status for r in results] == ["applied", "applied", "applied", "rejected"]      # PROFILE_B is unbound
        assert [r.result_code for r in results] == ["profile_applied", "profile_applied", "no_op", "profile_unsupported"]
        assert server.entries["s1"] == "SAFE_BASELINE" == ctrl.profile_state("s1").active_profile
        assert ctrl.profile_state("s1").adapter_instance == "ext-1" and [b.support for b in ctrl.allowlist] == \
            ["verified", "verified", "unverified", "unverified", "unverified", "unverified", "unverified", "verified"]
        server.restart("ext-2")
        gone = ctrl.result(pipe.decide(session_rows("s1")).decision_id)                        # PROFILE_G again
        assert (gone.status, gone.result_code) == ("expired", "session_not_found")
        assert ctrl.profile_state("s1").source == "reset_after_adapter_restart" and ctrl.profile_state("s1").closed_at_adapter
        assert any(rec["record"] == "adapter_instance_changed" for rec in ctrl.audit.records)
        server.live.add("s2")
        fresh = ctrl.result(pipe.decide(session_rows("s2")).decision_id)                       # Return-to-safe on s2
        assert fresh.status == "applied" and server.entries["s2"] == "SAFE_BASELINE"
        assert C.reward_outcome(gone) is None and C.reward_outcome(fresh) == "applied"
    finally:
        server.stop()


def test_p2_a_session_not_found_result_is_a_closing_transition_for_phase12():
    adapter = FakeCowrieAdapter(instance_id="i1")
    pipe, ctrl, _, _ = make_pipeline(ScriptedAgent([8]), adapter=adapter, statuses={"s1": "active"})
    adapter.fail_next = AdapterOutcome(False, "session_not_found")
    d = pipe.decide(session_rows("s1"))
    r = ctrl.result(d.decision_id)
    assert r.result_code == "session_not_found" and C.reward_outcome(r) is None
    reward = IR.IntentAwareReward()
    before = IR.snapshot_facts(d.build, commands=("id", "uname -a"), ioc=IR.IOC_UNAVAILABLE)
    ev = IR.RewardEvidence("ep-p2", 0, d.build.state_id, r.action_id, None, IR.END_SESSION_CLOSED, before, None)
    total = reward.reward(TransitionContext("ep-p2", 0, d.build.state_id, r.action_id, None, True, IR.END_SESSION_CLOSED,
                                            evidence=ev))
    assert total == 0.0 and reward.episode_ended("ep-p2") and reward.last_breakdown.flags["action_failed"] is False
