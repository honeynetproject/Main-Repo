"""Phase 12: the reward source, input validation, determinism, bounds and Q-learning compatibility.

Maps to the Phase 12 specification section 8 items 2 and 17-20 (D-111, D-126, D-127)."""
import json
import math
import random

import pytest

from ai_core.observations.encoder import N_STATES, decode
from ai_core.observations.features import LABELS, BehavioralRisk
from ai_core.rl import LearningParams, QLearningAgent, RewardSource, load_qtable, save_qtable
from ai_core.rl import intent_reward as IR
from ai_core.rl.reward import RewardError, TransitionContext
from ai_core.rl.reward_scenarios import EXPERIMENT_SEEDS, EXPERIMENTS, TRAINING_EPISODES
from tests.unit.test_reward_components import ioc, sid, snap

ACTIONS = range(9)


def ctx_for(ev: IR.RewardEvidence, next_state=None):
    terminal = ev.end is not None
    return TransitionContext(ev.episode_id, ev.step, ev.state_id, ev.action_id,
                             None if terminal else (ev.state_id if next_state is None else next_state),
                             terminal, ev.end, evidence=ev)


# ---- the RewardSource adapter --------------------------------------------------------------------------

def test_project_reward_satisfies_the_phase11_interface():
    src = IR.IntentAwareReward()
    assert isinstance(src, RewardSource) and src.is_project_reward is True and src.name == "cdp-reward-v1"


def test_project_reward_needs_matching_evidence():
    src = IR.IntentAwareReward()
    with pytest.raises(RewardError, match="needs evidence"):
        src.reward(TransitionContext("ep", 0, 1, 2, 3, False, None))
    ev = IR.RewardEvidence("ep", 0, sid(), 2, "applied", None, snap(), snap())
    for bad in (TransitionContext("other", 0, ev.state_id, 2, 1, False, None, evidence=ev),
                TransitionContext("ep", 0, ev.state_id, 3, 1, False, None, evidence=ev),
                TransitionContext("ep", 0, ev.state_id, 2, None, True, "max_steps", evidence=ev),
                TransitionContext("ep", 0, ev.state_id, 2, None, False, None, evidence=ev),
                TransitionContext("ep", 0, ev.state_id, 2, 1, False, None, evidence="not evidence")):
        with pytest.raises(RewardError):
            src.reward(bad)
    assert src.last_breakdown is None


def test_one_ledger_per_episode_and_ended_episodes_are_refused():
    src = IR.IntentAwareReward()
    a0 = IR.RewardEvidence("a", 0, sid(), 2, "applied", None, snap(0), snap(150))
    b0 = IR.RewardEvidence("b", 0, sid(), 2, "applied", None, snap(0), snap(30))
    assert src.reward(ctx_for(a0)) == pytest.approx(5.0 + 1.5)
    assert src.reward(ctx_for(b0)) == pytest.approx(1.0 + 1.5)
    assert src.ledger("a").decisions == 1 and src.ledger("b").engagement_paid == pytest.approx(1.0)
    a1 = IR.RewardEvidence("a", 1, sid(), 0, "applied", "max_steps", snap(150), None)
    src.reward(ctx_for(a1))
    assert src.episode_ended("a") and src.ledger("a") is None
    with pytest.raises(RewardError, match="already ended"):
        src.reward(ctx_for(IR.RewardEvidence("a", 2, sid(), 0, "applied", None, snap(150), snap(150))))
    with pytest.raises(RewardError, match="consecutive"):
        src.reward(ctx_for(IR.RewardEvidence("b", 5, sid(), 0, "applied", None, snap(30), snap(30))))


def test_breakdown_is_json_and_never_carries_command_text():
    src = IR.IntentAwareReward()
    ev = IR.RewardEvidence("ep", 0, sid(), 5, "applied", None, snap(0, ["uname -a"]),
                           snap(10, ["uname -a", "/opt/secretbinaryname --x"], ["Discovery"]))
    src.reward(ctx_for(ev))
    text = json.dumps(src.last_breakdown.to_dict(), allow_nan=False)
    assert "secretbinaryname" not in text and "uname" not in text and '"new_command_types": 1' in text
    assert "secretbinaryname" not in json.dumps(src.ledger("ep").to_dict())


def test_reward_does_not_change_its_inputs():
    ledger = IR.EpisodeLedger.start("ep")
    ev = IR.RewardEvidence("ep", 0, sid(), 3, "applied", None, snap(0, ["id"]), snap(60, ["id", "w"], ["Execution"]))
    bd1, new1 = IR.compute_reward(ev, ledger)
    bd2, new2 = IR.compute_reward(ev, ledger)
    assert ledger == IR.EpisodeLedger.start("ep") and bd1 == bd2 and new1 == new2


# ---- 17: invalid, NaN and infinite inputs --------------------------------------------------------------

@pytest.mark.parametrize("dwell", [float("nan"), float("inf"), -1, True, 1.5])
def test_invalid_dwell_is_rejected(dwell):
    with pytest.raises(RewardError):
        IR.SnapshotFacts(dwell, True, 0, frozenset(), True, (), None)


@pytest.mark.parametrize("kwargs", [
    dict(command_count=-1), dict(command_count=True), dict(labels=("Benign",)), dict(labels=("Discovery", "Discovery")),
    dict(command_types=frozenset({""})), dict(classification_available=False, labels=(), classification_reason=None),
    dict(classification_available=False, labels=("Discovery",), classification_reason="classification_none"),
    dict(commands_available=False, command_count=1), dict(ioc="unavailable"),
])
def test_invalid_snapshot_facts_are_rejected(kwargs):
    base = dict(dwell_us=0, commands_available=True, command_count=0, command_types=frozenset(),
                classification_available=True, labels=(), classification_reason=None)
    with pytest.raises(RewardError):
        IR.SnapshotFacts(**{**base, **kwargs})


@pytest.mark.parametrize("kwargs", [
    dict(state_id=144), dict(state_id=-1), dict(state_id=True), dict(action_id=9), dict(action_id=1.0),
    dict(outcome="accepted"), dict(outcome="requested"), dict(outcome=None), dict(end="timeout"), dict(step=-1),
    dict(end="session_closed"),                                   # a closed-session decision has no outcome
    dict(end="max_steps"),                                        # truncation has no next snapshot
    dict(after=None), dict(before=None), dict(episode_id=""),
])
def test_invalid_evidence_is_rejected(kwargs):
    base = dict(episode_id="ep", step=0, state_id=sid(), action_id=2, outcome="applied", end=None, before=snap(),
                after=snap())
    with pytest.raises(RewardError):
        IR.RewardEvidence(**{**base, **kwargs})


@pytest.mark.parametrize("kwargs", [
    dict(w_engagement=float("nan")), dict(w_intent=float("inf")), dict(w_risk=-1.0), dict(w_alignment=True),
    dict(engagement_reference_s=0.0), dict(novelty_cap=-1.0), dict(ioc_max_matches=-1), dict(ioc_max_matches=1.5),
    dict(intent_values={**IR.DEFAULT_INTENT_VALUES, "Impact": 1.0}),
    dict(intent_values={**IR.DEFAULT_INTENT_VALUES, "Harmless": 0.5}),
    dict(intent_values={k: v for k, v in IR.DEFAULT_INTENT_VALUES.items() if k != "Other"}),
    dict(intent_values={**IR.DEFAULT_INTENT_VALUES, "Discovery": float("nan")}),
    dict(risk_exposing_profiles=frozenset({"PROFILE_Z"})), dict(initial_profile="PROFILE_Z"),
    dict(alignment_table={}), dict(name=""),
])
def test_invalid_configuration_is_rejected(kwargs):
    with pytest.raises(RewardError):
        IR.RewardConfig(**kwargs)


def test_ledger_and_evidence_must_belong_together():
    ev = IR.RewardEvidence("ep", 0, sid(), 2, "applied", None, snap(), snap())
    with pytest.raises(RewardError, match="another episode"):
        IR.compute_reward(ev, IR.EpisodeLedger.start("other"))
    with pytest.raises(RewardError):
        IR.compute_reward("evidence", IR.EpisodeLedger.start("ep"))


# ---- 18: determinism ----------------------------------------------------------------------------------

def _random_episode(rng: random.Random, config: IR.RewardConfig, episode_id: str, length: int):
    """A valid random episode: cumulative commands only grow, dwell may be unknown, labels and IoCs vary."""
    vocab = [f"cmd{chr(97 + i)}" for i in range(14)] + ["uname -a", "id", "wget x", "chmod +x y"]
    commands, dwell = list(rng.sample(vocab, rng.randint(0, 3))), rng.randint(0, 30)

    def facts():
        labels = tuple(sorted(rng.sample(LABELS, rng.randint(0, 3))))
        usable = rng.random() > 0.2
        iocs = IR.IOC_UNAVAILABLE if rng.random() < 0.5 else ioc(
            *[(f"m{rng.randint(0, 7)}", rng.random() > 0.3, rng.choice(IR.IOC_CONFIDENCE_LEVELS))
              for _ in range(rng.randint(0, 4))])
        known = None if rng.random() < 0.1 else dwell * 1_000_000
        return IR.SnapshotFacts(known, True, len(commands), frozenset(t for c in commands for t in IR.command_types(c)),
                                usable, labels if usable else (), None if usable else "classification_failed", iocs)

    ledger, before, out = IR.EpisodeLedger.start(episode_id, config), facts(), []
    for step in range(length):
        last = step == length - 1
        end = rng.choice(("session_closed", "max_steps", "safety_guard")) if last else None
        action = rng.randrange(9)
        outcome = None if end == "session_closed" else ("applied" if action == 0 else
                                                      rng.choice(("applied",) * 6 + IR.FAILED_OUTCOMES))
        after = None
        if end in (None, "safety_guard"):
            commands.extend(rng.choice(vocab) for _ in range(rng.randint(0, 3)))
            dwell += rng.randint(0, 120)
            after = facts()
        state = rng.randrange(N_STATES)
        bd, ledger = IR.compute_reward(IR.RewardEvidence(episode_id, step, state, action, outcome, end, before, after),
                                       ledger, config)
        out.append(bd)
        before = after if after is not None else before
    return out, ledger


def test_identical_inputs_give_identical_results():
    a = _random_episode(random.Random(7), IR.DEFAULT_CONFIG, "ep", 40)
    b = _random_episode(random.Random(7), IR.DEFAULT_CONFIG, "ep", 40)
    assert a == b and [x.to_dict() for x in a[0]] == [x.to_dict() for x in b[0]]
    assert a != _random_episode(random.Random(8), IR.DEFAULT_CONFIG, "ep", 40)


# ---- 19: bounds ---------------------------------------------------------------------------------------

def test_c0_bounds_are_the_recorded_values():
    c = IR.DEFAULT_CONFIG
    assert c.transition_bounds() == pytest.approx((-7.8, 65.5))
    assert c.episode_positive_max(True) == pytest.approx(71.5) and c.episode_positive_max(False) == pytest.approx(51.5)
    assert c.episode_negative_min(0) == pytest.approx(-8.0) and c.episode_negative_min(10) == pytest.approx(-78.0)


def _rich_after():
    return snap(300, ["seed"] + [f"tool{chr(97 + i)}" for i in range(12)], list(LABELS),
                ioc=ioc(*[(f"m{i}", True, "high") for i in range(6)]))


def _repeat_after():
    return snap(0, ["seed", "seed"])


@pytest.mark.parametrize("end", [None, "max_steps", "safety_guard", "session_closed"])
def test_brute_force_bounds_over_every_state_action_and_outcome(end):
    c = IR.DEFAULT_CONFIG
    lo, hi = c.transition_bounds()
    seen = []
    for state in range(N_STATES):
        for action in ACTIONS:
            for outcome in (("applied",) if action == 0 else IR.OUTCOMES):
                for after in ((_rich_after(), _repeat_after()) if end in (None, "safety_guard") else (None,)):
                    ev = IR.RewardEvidence("ep", 0, state, action, None if end == "session_closed" else outcome, end,
                                           snap(0, ["seed"]), after)
                    bd, _ = IR.compute_reward(ev, IR.EpisodeLedger.start("ep"), c)
                    assert lo <= bd.total <= hi and math.isfinite(bd.total)
                    seen.append(bd.total)
    if end is None:
        assert max(seen) == pytest.approx(hi)                     # the upper bound is reached exactly
    if end in ("safety_guard", "session_closed"):
        assert max(seen) <= 0.0                                   # P12-06: nothing positive at a safety trigger


def test_fuzzed_episodes_stay_within_bounds_for_every_configuration():
    rng = random.Random(20261116)
    for exp in EXPERIMENTS:
        c = exp.config
        lo, hi = c.transition_bounds()
        for i in range(150):
            bds, ledger = _random_episode(rng, c, f"ep{i}", rng.randint(1, 60))
            assert all(lo - 1e-9 <= b.total <= hi + 1e-9 and math.isfinite(b.total) for b in bds)
            assert c.episode_negative_min(len(bds)) - 1e-9 <= ledger.total <= c.episode_positive_max(True) + 1e-9
            assert ledger.engagement_paid <= c.engagement_max + 1e-9 and ledger.novelty_paid <= c.novelty_cap
            assert ledger.repeat_paid <= c.repeat_floor and ledger.alignment_paid <= c.alignment_budget
            assert ledger.ioc_paid_matches <= c.ioc_max_matches


def test_intelligence_under_a_risk_exposing_profile_is_never_paid():
    rng = random.Random(3)
    for _ in range(300):
        bds, _ = _random_episode(rng, IR.DEFAULT_CONFIG, "ep", rng.randint(1, 30))
        for b in bds:
            if b.flags["risky_action"]:
                assert b.raw["novelty"] == b.raw["intent"] == b.raw["ioc"] == 0.0 and b.raw["risk"] == 2.0
                assert b.total <= b.weighted["engagement"] + 1.5 - 4.0 + 1e-9


# ---- 20: compatibility with the Phase 11 Q-learning agent ----------------------------------------------

def test_project_rewards_drive_the_phase11_update_for_every_state_and_action(tmp_path):
    agent = QLearningAgent(LearningParams(), seed=1)
    src = IR.IntentAwareReward()
    for state in range(N_STATES):
        for action in ACTIONS:
            ev = IR.RewardEvidence(f"ep-{state}-{action}", 0, state, action, "applied", None, snap(0, ["id"]),
                                   snap(120, ["id", "w"], ["Discovery"]))
            r = src.reward(ctx_for(ev, next_state=(state + 1) % N_STATES))
            upd = agent.update(state, action, r, (state + 1) % N_STATES, False)
            assert math.isfinite(upd.updated_q) and upd.reward == r
    assert all(math.isfinite(v) for row in agent.table.values_copy() for v in row)
    save_qtable(tmp_path / "q.json", agent.table, agent.params)
    assert load_qtable(tmp_path / "q.json").table == agent.table


def test_the_risk_state_used_by_the_reward_is_the_agents_state():
    for state in (0, 4, 143):
        ev = IR.RewardEvidence("ep", 0, state, 3, "applied", None, snap(), snap())
        bd, _ = IR.compute_reward(ev, IR.EpisodeLedger.start("ep"))
        f = decode(state)
        assert bd.attacker_risk == f.behavioral_risk.value and bd.decision_phase == f.session_phase.value
        assert bd.flags["risky_action"] is (f.behavioral_risk is BehavioralRisk.RISKY)


# ---- D-127 experiment configurations ------------------------------------------------------------------

def test_experiment_configurations_are_the_recorded_ones():
    by = {e.name: e for e in EXPERIMENTS}
    assert list(by) == ["C0", "C1", "C2", "C3", "C4", "C5", "R1"]
    assert by["C0"].config == IR.DEFAULT_CONFIG
    assert by["C1"].config.weights() == (1.0, 1.6, 2.4, 0.5, 1.0, 2.0, 0.5)
    assert by["C2"].config.weights() == (1.0, 0.8, 1.2, 0.5, 1.0, 4.0, 1.0)
    assert by["C3"].config.weights() == (1.0, 0.8, 1.2, 0.0, 1.0, 2.0, 0.5)
    assert by["C4"].config.weights() == (1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0)
    assert by["C5"].config.weights() == (1.0,) * 7
    assert by["R1"].config.weights() == IR.DEFAULT_CONFIG.weights() and (by["R1"].reject_rate, by["R1"].fail_rate) == (0.05, 0.05)
    assert all((e.reject_rate, e.fail_rate) == (0.0, 0.0) for e in EXPERIMENTS if e.name != "R1")
    assert EXPERIMENT_SEEDS == (20261116, 20261117, 20261118, 20261119, 20261120) and TRAINING_EPISODES == 1000
