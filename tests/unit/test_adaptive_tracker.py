"""Phase 11 v2: the transition tracker — executed-action resolution, terminal handling, interleaved sessions, the
confirmed profile and modes (AC11v2-3). The reward is the interface double in tests/adaptive_fakes.py."""
import dataclasses
import itertools
import types

import pytest

from ai_core.adaptive import agent as G
from ai_core.adaptive import tracker as TR
from tests import adaptive_fakes as FK

T0 = 1_700_000_000_000_000
_off = itertools.count()


def ev(kind, t_s, command=None):
    eventid = kind if kind.startswith(("cowrie.", "cdp.")) else f"cowrie.{kind}"
    return {"source_event_type": eventid, "timestamp_us": T0 + int(t_s * 1_000_000), "command": command,
            "is_command_input": int(eventid == "cowrie.command.input"), "file_seq": 1, "byte_offset_start": next(_off)}


class Session:
    """Cumulative stored rows of one session, stepped batch by batch."""

    def __init__(self, tracker, sid, health=FK.HEALTH_NO_LIMIT):
        self.t, self.sid, self.rows, self.health = tracker, sid, [ev("session.connect", 0)], health

    def batch(self, *rows, **kw):
        self.rows += rows
        return self.t.step(self.sid, list(self.rows), health=self.health, **kw)


def make(mode="act-learn", **cfg):
    """Greedy unless a test asks for exploration, so selections follow ``greedy_to``."""
    cfg = {"epsilon_start": 0.0, "epsilon_floor": 0.0, **cfg}
    FK.CALLS.clear()
    return TR.TransitionTracker(G.AdaptiveAgent(G.AgentConfig(**cfg)), mode=mode, reward=FK.REWARD)


def greedy_to(agent, action):
    """Make ``action`` the unique greedy choice everywhere."""
    for s in range(540):
        agent.q[s] = [0.0] * 9
        agent.q[s][action] = 1.0
        agent.n[s] = [0] * 9


def opened(tr, sid="s1", action=3, **kw):
    greedy_to(tr.agent, action)
    s = Session(tr, sid, **kw)
    return s, s.batch(ev("login.success", 1))


@pytest.mark.parametrize("status,executed,changed,failed,profile", [
    ("applied", 3, True, False, "PROFILE_B"),
    ("rejected", 0, False, True, None),
    ("failed", 0, False, True, None),
    ("expired", 0, False, True, None),
    (None, 0, False, True, None),          # no result by the next decision point: counts as expired
])
def test_executed_action_resolution(status, executed, changed, failed, profile):
    tr = make()
    s, st = opened(tr)
    d = st.decision
    assert d["kind"] == "opening" and d["selected_action"] == 3 and d["submit"] and d["target_profile"] == "PROFILE_B"
    if status:
        tr.record_result("s1", d["decision_id"], status)
    st2 = s.batch(ev("command.input", 2, "ls"))
    u = st2.update
    assert u["executed_action"] == executed and u["selected_action"] == 3 and u["result"] == (status or "expired")
    assert FK.CALLS[-1][1] == FK.WindowOutcome(profile_changed=changed, action_failed=failed)
    assert u["reward"] == 1.0 + (-0.25 if changed else 0.0) + (-1.0 if failed else 0.0)
    assert u["terminal"] is False and u["next_state_id"] == st2.decision["state_id"]
    assert st2.decision["features"]["profile_family"] == {"PROFILE_B": "ENGAGE", None: "BASELINE"}[profile]
    assert tr.agent.n[d["state_id"]][executed] == 1


def test_no_op_is_never_submitted_and_executes_as_no_op_without_penalty():
    tr = make()
    s, st = opened(tr, action=0)
    assert st.decision["selected_action"] == 0 and not st.decision["submit"]
    u = s.batch(ev("command.input", 2, "ls")).update
    assert (u["executed_action"], u["result"]) == (0, "noop") and FK.CALLS[-1][1] == FK.WindowOutcome(False, False)


def test_profile_family_follows_only_the_confirmed_profile():
    tr = make()
    s, st = opened(tr, action=5)                                       # requests PROFILE_D (LURE)
    st2 = s.batch(ev("command.input", 2, "ls"))
    assert st2.decision["features"]["profile_family"] == "BASELINE"    # no result yet: nothing confirmed
    tr.record_result("s1", st.decision["decision_id"], "applied")      # late result still moves the real profile
    assert st2.update["result"] == "expired"
    st3 = s.batch(ev("command.input", 3, "id"))
    assert st3.decision["features"]["profile_family"] == "LURE"
    assert 5 not in st3.decision["permitted"]                          # re-selecting PROFILE_D is a No-op


def test_window_holds_only_rows_after_the_decision():
    tr = make()
    s, _ = opened(tr, action=0)
    s.batch(ev("command.input", 2, "ls"), ev("command.input", 3, "id"))
    assert FK.CALLS[-1][0] == 2
    s.batch(ev("client.size", 4))                                       # no decision point: window stays open
    s.batch(ev("command.input", 5, "w"))
    assert FK.CALLS[-1][0] == 2                                         # client.size + the command


@pytest.mark.parametrize("how,reason", [("closed", "session_closed"), ("contained", "contained"),
                                        ("timeout", "inferred_timeout")])
def test_terminal_transitions(how, reason):
    tr = make()
    s, st = opened(tr, action=3)
    tr.record_result("s1", st.decision["decision_id"], "applied")
    s.batch(ev("command.input", 2, "ls"))
    if how == "closed":
        out = s.batch(ev("command.input", 3, "exit"), ev("session.closed", 4))
        u = out.update
        assert out.terminal == reason and out.decision is None
    elif how == "contained":
        out = s.batch(ev("command.input", 3, "x"), contained=True)
        u = out.update
        assert out.terminal == reason and out.decision is None
    else:
        u = tr.end("s1", s.rows + [ev("command.input", 3, "x")], reason)
    assert u["terminal"] is True and u["terminal_reason"] == reason and u["next_state_id"] is None
    assert u["target"] == u["reward"] and "s1" not in tr.sessions
    assert s.batch(ev("command.input", 9, "late")) == TR.Step()          # an ended episode never decides again


def test_terminal_without_pending_transition_learns_nothing():
    tr = make()
    assert tr.end("never-seen", [], "inferred_timeout") is None
    with pytest.raises(TR.TrackerError):
        tr.end("x", [], "guard_said_so")


def test_interleaved_sessions_keep_separate_transitions():
    tr = make(seed=4)
    greedy_to(tr.agent, 3)
    a, b = Session(tr, "A"), Session(tr, "B")
    da = a.batch(ev("login.success", 1)).decision
    db = b.batch(ev("login.success", 1.5)).decision
    tr.record_result("A", da["decision_id"], "applied")
    tr.record_result("B", db["decision_id"], "rejected")
    ub = b.batch(ev("command.input", 2, "ls"), ev("command.input", 2.5, "id")).update
    ua = a.batch(ev("command.input", 3, "uname")).update
    assert (ua["decision_id"], ua["result"], ua["executed_action"]) == ("A#0", "applied", 3)
    assert (ub["decision_id"], ub["result"], ub["executed_action"]) == ("B#0", "rejected", 0)
    assert ua["window_events"] == 1 and ub["window_events"] == 2
    tr.record_result("A", db["decision_id"], "applied")                 # B's decision ID is unknown to A
    assert tr.sessions["A"].profile == "PROFILE_B" and tr.sessions["B"].profile is None


def test_switch_limit_masks_to_no_op_after_a_change():
    tr = make()
    s, st = opened(tr, action=3, health=FK.HEALTH)
    tr.record_result("s1", st.decision["decision_id"], "applied")
    d = s.batch(ev("command.input", 2, "ls")).decision
    assert d["permitted"] == [0] and d["switch_allowed"] is False      # 1 command and 1 s since the change
    d = s.batch(ev("command.input", 10, "id")).decision
    assert d["switch_allowed"] is True and 3 not in d["permitted"] and len(d["permitted"]) == 8


@pytest.mark.parametrize("mode", ["shadow", "act-frozen"])
def test_shadow_and_frozen_never_learn(mode):
    tr = TR.TransitionTracker(G.AdaptiveAgent(), mode=mode)            # no reward module needed
    greedy_to(tr.agent, 3)
    s = Session(tr, "s1")
    d = s.batch(ev("login.success", 1)).decision
    assert d["submit"] is (mode == "act-frozen") and d["epsilon"] == 0.0
    tr.record_result("s1", d["decision_id"], "applied")
    out = s.batch(ev("command.input", 2, "ls"))
    assert out.update is None and tr.agent.updates == 0
    assert out.decision["features"]["profile_family"] == ("ENGAGE" if mode == "act-frozen" else "BASELINE")
    assert s.batch(ev("session.closed", 3)).update is None


def test_a_reward_of_another_version_is_refused():
    bad = dataclasses.replace(FK.RewardBreakdown(0.0), version="cdp-adaptive-reward-v0")
    reward = types.SimpleNamespace(**{**vars(FK.REWARD), "compute_window_reward": lambda ev_, o, st: (bad, st)})
    tr = TR.TransitionTracker(G.AdaptiveAgent(), mode="act-learn", reward=reward)
    s = Session(tr, "s1")
    s.batch(ev("login.success", 1))
    with pytest.raises(TR.TrackerError):
        s.batch(ev("command.input", 2, "ls"))


def test_invalid_mode_and_status_are_refused():
    with pytest.raises(TR.TrackerError):
        TR.TransitionTracker(G.AdaptiveAgent(), mode="act")
    tr = make()
    with pytest.raises(TR.TrackerError):
        tr.record_result("s1", "s1#0", "maybe")


def test_update_record_carries_everything_the_contract_lists():
    tr = make()
    s, st = opened(tr)
    tr.record_result("s1", st.decision["decision_id"], "applied")
    u = s.batch(ev("command.input", 2, "ls")).update
    for k in ("state_id", "executed_action", "reward", "reward_components", "next_state_id", "terminal", "old_q",
              "new_q", "alpha", "visits", "reward_version", "decision_id"):
        assert k in u, k
