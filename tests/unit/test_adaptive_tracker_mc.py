"""Agent v2 (D-330, D-334): the episode tracker — no update at window close, one Monte-Carlo update per eligible
episode at the terminal event, attribution of selected, executed and failed actions, discard reasons, modes. The
reward is the interface double in tests/adaptive_fakes.py (+1 per command, -0.25 per change, -1 per failure)."""
import dataclasses
import itertools
import math
import types

import pytest

from ai_core.adaptive import agent as G
from ai_core.adaptive import agent_mc as M
from ai_core.adaptive import tracker as TR
from ai_core.adaptive import tracker_mc as TM
from tests import adaptive_fakes as FK

T0 = 1_700_000_000_000_000
_off = itertools.count()


def ev(kind, t_s, command=None):
    eventid = kind if kind.startswith(("cowrie.", "cdp.")) else f"cowrie.{kind}"
    return {"source_event_type": eventid, "timestamp_us": T0 + int(t_s * 1_000_000), "command": command,
            "is_command_input": int(eventid == "cowrie.command.input"), "file_seq": 1, "byte_offset_start": next(_off)}


class Session:
    def __init__(self, tracker, sid, health=FK.HEALTH_NO_LIMIT):
        self.t, self.sid, self.rows, self.health = tracker, sid, [ev("session.connect", 0)], health

    def batch(self, *rows, **kw):
        self.rows += rows
        return self.t.step(self.sid, list(self.rows), health=self.health, **kw)


def greedy_to(agent, action):
    for s in range(540):
        agent.q[s] = [0.0] * 9
        agent.q[s][action] = 1.0
        agent.n[s] = [0] * 9


def make(mode="act-learn", reward=FK.REWARD, learn=True, **cfg):
    cfg = {"epsilon_start": 0.0, "epsilon_floor": 0.0, **cfg}
    FK.CALLS.clear()
    return TM.EpisodeTracker(M.AdaptiveAgentMC(M.AgentConfigMC(**cfg)), mode=mode, reward=reward, learn=learn)


def snapshot(agent):
    return {s: list(v) for s, v in agent.q.items()}, {s: list(v) for s, v in agent.n.items()}, agent.updates


def three_step_session(tr, sid="s1", status="applied", action=3):
    """Opening (``action``, then ``status``), two command batches choosing No-op, then exit and close: three
    windows, the last terminal. Also returns the table as it was before the terminal event."""
    greedy_to(tr.agent, action)
    s = Session(tr, sid)
    d0 = s.batch(ev("login.success", 1)).decision
    if status:
        tr.record_result(sid, d0["decision_id"], status)
    greedy_to(tr.agent, 0)                                               # later decisions: No-op, never submitted
    pre = snapshot(tr.agent)
    st1 = s.batch(ev("command.input", 2, "ls"), ev("command.input", 2.5, "id"))
    st2 = s.batch(ev("command.input", 3, "uname"))
    out = s.batch(ev("command.input", 4, "exit"), ev("session.closed", 5))
    return s, d0, st1, st2, out, pre


def test_closing_a_window_does_not_touch_the_table():
    tr = make()
    greedy_to(tr.agent, 3)
    before = snapshot(tr.agent)
    s = Session(tr, "s1")
    s.batch(ev("login.success", 1))
    u = s.batch(ev("command.input", 2, "ls")).update
    assert snapshot(tr.agent) == before
    assert u["deferred"] is True and not {"target", "old_q", "new_q", "alpha", "visits"} & set(u)
    assert u["reward"] == 1.0 - 1.0 and u["result"] == "expired" and u["executed_action"] == 0
    assert len(tr.sessions["s1"].trajectory) == 1


def test_terminal_event_applies_the_whole_episode_once():
    tr = make()
    s, d0, st1, st2, out, pre = three_step_session(tr)
    u = out.update
    assert out.terminal == "session_closed" and u["terminal"] is True and u["terminal_reason"] == "session_closed"
    ep = u["episode"]
    assert ep["status"] == "applied" and ep["reason"] is None and ep["steps"] == 3
    rewards = [st1.update["reward"], st2.update["reward"], u["reward"]]
    assert rewards == [2.0 - 0.25, 1.0, 1.0]                             # the opening's change is charged once
    assert ep["return"] == math.fsum(rewards) and [x["target"] for x in ep["updates"]] == [3.75, 2.0, 1.0]
    # the same episode through a fresh agent from the table as it was before the terminal event gives the same table
    ref = M.AdaptiveAgentMC(M.AgentConfigMC(epsilon_start=0.0, epsilon_floor=0.0), q=pre[0], n=pre[1])
    ref.apply_episode([(x["state_id"], x["executed_action"], x["reward"]) for x in ep["updates"]])
    assert snapshot(ref) == snapshot(tr.agent) and tr.agent.updates == 3 == ep["updates_after"]
    assert ep["updates"][0]["executed_action"] == 3 and ep["updates"][0]["decision_id"] == "s1#0"
    assert s.batch(ev("command.input", 9, "late")) == TR.Step()          # an ended episode never decides again
    assert tr.end("s1", s.rows, "inferred_timeout") is None and tr.agent.updates == 3


@pytest.mark.parametrize("status,executed,failed", [("applied", 3, 0), ("rejected", 0, 1), ("failed", 0, 1),
                                                    ("expired", 0, 1), (None, 0, 1)])
def test_attribution_credits_the_executed_action(status, executed, failed):
    tr = make()
    _s, d0, _st1, _st2, out, pre = three_step_session(tr, status=status)
    ups = out.update["episode"]["updates"]
    first = ups[0]
    assert (first["selected_action"], first["executed_action"], first["result"]) == (3, executed, status or "expired")
    assert first["state_id"] == d0["state_id"]
    assert first["reward"] == 2.0 + (-0.25 if executed else 0.0) - failed  # the failure penalty stays in r_t
    cell = (d0["state_id"], executed)
    visits = sum(1 for x in ups if (x["state_id"], x["executed_action"]) == cell)
    assert tr.agent.n[cell[0]][executed] == pre[1][cell[0]][executed] + visits
    assert out.update["episode"]["failed_attempts"] == failed


def test_a_late_result_never_rewrites_the_closed_step():
    tr = make()
    greedy_to(tr.agent, 3)
    s = Session(tr, "s1")
    d0 = s.batch(ev("login.success", 1)).decision
    u1 = s.batch(ev("command.input", 2, "ls")).update                    # closes as expired
    tr.record_result("s1", d0["decision_id"], "applied")                 # arrives after the close
    d2 = s.batch(ev("command.input", 3, "id")).decision
    assert d2["features"]["profile_family"] == "ENGAGE"                  # the session's real profile moved
    ep = s.batch(ev("session.closed", 4)).update["episode"]
    assert u1["result"] == "expired" and ep["updates"][0]["result"] == "expired"
    assert ep["updates"][0]["executed_action"] == 0 and ep["late_applied"] == 1 and ep["status"] == "applied"


@pytest.mark.parametrize("how,reason", [("contained", "contained"), ("timeout", "inferred_timeout")])
def test_other_terminal_reasons_are_eligible(how, reason):
    tr = make()
    greedy_to(tr.agent, 0)
    s = Session(tr, "s1")
    s.batch(ev("login.success", 1))
    s.batch(ev("command.input", 2, "ls"))
    if how == "contained":
        u = s.batch(ev("command.input", 3, "x"), contained=True).update
    else:
        u = tr.end("s1", s.rows + [ev("command.input", 3, "x")], reason)
    ep = u["episode"]
    assert ep["status"] == "applied" and ep["terminal_reason"] == reason and ep["contained"] is (reason == "contained")
    assert ep["steps"] == 2 and tr.agent.updates == 2


def test_a_session_without_decision_has_no_episode():
    tr = make()
    s = Session(tr, "s1")
    assert s.batch(ev("session.closed", 1)).update is None
    assert tr.end("never-seen", [], "inferred_timeout") is None and tr.agent.updates == 0


def test_interleaved_sessions_learn_their_own_trajectories():
    tr = make()
    greedy_to(tr.agent, 3)
    a, b = Session(tr, "A"), Session(tr, "B")
    da = a.batch(ev("login.success", 1)).decision
    db = b.batch(ev("login.success", 1.5)).decision
    tr.record_result("A", da["decision_id"], "applied")
    tr.record_result("B", db["decision_id"], "rejected")
    b.batch(ev("command.input", 2, "ls"))
    a.batch(ev("command.input", 3, "uname"))
    eb = b.batch(ev("session.closed", 4)).update["episode"]
    assert "A" in tr.sessions and tr.agent.updates == 2
    ea = a.batch(ev("session.closed", 5)).update["episode"]
    assert [x["decision_id"] for x in ea["updates"]] == ["A#0", "A#1"]
    assert [x["decision_id"] for x in eb["updates"]] == ["B#0", "B#1"]
    assert ea["episode_id"] != eb["episode_id"] and tr.agent.updates == 4


@pytest.mark.parametrize("mode", ["shadow", "act-frozen"])
def test_shadow_and_frozen_keep_no_trajectory(mode):
    tr = TM.EpisodeTracker(M.AdaptiveAgentMC(), mode=mode)
    greedy_to(tr.agent, 3)
    before = snapshot(tr.agent)
    s = Session(tr, "s1")
    d = s.batch(ev("login.success", 1)).decision
    tr.record_result("s1", d["decision_id"], "applied")
    assert s.batch(ev("command.input", 2, "ls")).update is None
    assert s.batch(ev("session.closed", 3)).update is None and snapshot(tr.agent) == before


def _reward_with(fn):
    return types.SimpleNamespace(**{**vars(FK.REWARD), "compute_window_reward": fn})


@pytest.mark.parametrize("why,fn", [
    ("version_mismatch", lambda e, o, st: (dataclasses.replace(FK.RewardBreakdown(1.0), version="v0"), st)),
    ("reward_unavailable", lambda e, o, st: (FK.RewardBreakdown(float("inf")), st)),
    ("reward_unavailable", lambda e, o, st: (_ for _ in ()).throw(RuntimeError("boom"))),
])
def test_a_bad_reward_discards_the_whole_trajectory(why, fn):
    tr = make(reward=_reward_with(fn))
    greedy_to(tr.agent, 0)
    before = snapshot(tr.agent)
    s = Session(tr, "s1")
    s.batch(ev("login.success", 1))
    s.batch(ev("command.input", 2, "ls"))
    ep = s.batch(ev("session.closed", 3)).update["episode"]
    assert ep["status"] == "discarded" and ep["reason"] == why and ep["return"] is None
    assert snapshot(tr.agent) == before


def test_mixed_reward_configurations_are_discarded():
    calls = itertools.count()

    def fn(e, o, st):
        return FK.RewardBreakdown(1.0, config_sha256=str(next(calls)) * 64), st
    tr = make(reward=_reward_with(fn))
    greedy_to(tr.agent, 0)
    s = Session(tr, "s1")
    s.batch(ev("login.success", 1))
    s.batch(ev("command.input", 2, "ls"))
    assert s.batch(ev("session.closed", 3)).update["episode"]["reason"] == "version_mismatch"
    assert tr.agent.updates == 0


def test_a_broken_sequence_is_discarded():
    tr = make()
    greedy_to(tr.agent, 0)
    s = Session(tr, "s1")
    s.batch(ev("login.success", 1))
    s.batch(ev("command.input", 2, "ls"))
    tr.sessions["s1"].trajectory[0]["decision_id"] = "s1#5"           # a gap
    assert s.batch(ev("session.closed", 3)).update["episode"]["reason"] == "sequence_broken"
    assert tr.agent.updates == 0


def test_the_same_episode_is_never_applied_twice():
    class AlreadyApplied(set):
        def __contains__(self, item):
            return True
    tr = make()
    greedy_to(tr.agent, 0)
    tr.applied = AlreadyApplied()
    s = Session(tr, "s1")
    s.batch(ev("login.success", 1))
    s.batch(ev("command.input", 2, "ls"))
    ep = s.batch(ev("session.closed", 3)).update["episode"]
    assert ep["reason"] == "duplicate" and ep["status"] == "discarded" and tr.agent.updates == 0


def test_forced_and_explored_flags_are_recorded():
    tr = make(epsilon_start=1.0, epsilon_floor=1.0, seed=2)            # always explores
    only_noop = {**FK.HEALTH_NO_LIMIT, "mask": {"SAFE": [0], "RISKY": [0]}, "mask_when_risk_unknown": [0]}
    s = Session(tr, "s1", health=only_noop)
    d = s.batch(ev("login.success", 1)).decision
    assert d["permitted"] == [0] and d["explored"] is True
    w = s.batch(ev("session.closed", 2)).update
    assert w["forced"] is True and w["explored"] is True and w["episode"]["updates"][0]["executed_action"] == 0


def test_learning_needs_an_agent_v2_and_learn_false_only_records():
    with pytest.raises(TR.TrackerError):
        TM.EpisodeTracker(G.AdaptiveAgent(), mode="act-learn", reward=FK.REWARD)
    tr = make(learn=False)
    out = three_step_session(tr)[4]
    ep = out.update["episode"]
    assert ep["status"] == "not_learning" and ep["return"] == 3.75 and tr.agent.updates == 0


def test_identical_runs_give_identical_episodes_and_tables():
    def run():
        global _off
        _off = itertools.count()
        tr = make(epsilon_start=0.5, epsilon_floor=0.5, seed=11)
        out = three_step_session(tr)[4]
        return out.update["episode"]["episode_id"], snapshot(tr.agent)
    assert run() == run()


def test_window_records_sum_to_the_episode_return():
    tr = make()
    _s, _d0, st1, st2, out, _pre = three_step_session(tr)
    assert st1.update["reward"] + st2.update["reward"] + out.update["reward"] == out.update["episode"]["return"]
