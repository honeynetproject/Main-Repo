"""Phase 12: each reward component of cdp-reward-v1 (D-111 to D-128), on hand-built evidence.

Maps to the Phase 12 specification section 8 items 1-16. All expected values are worked out by
hand from the recorded decisions; every value is provisional (condition 1)."""
import pytest

from ai_core.observations.encoder import StateFeatures, encode
from ai_core.observations.features import (AttackerProfile, BehavioralRisk, EngagementDepth, ModelConfidence,
                                           SessionPhase, ThreatTier)
from ai_core.rl import intent_reward as IR
from ai_core.rl.reward import RewardError

_MISSING = object()
APPLIED, REJECTED, FAILED, EXPIRED = "applied", "rejected", "failed", "expired"
PROFILE_OF = {1: "SAFE_BASELINE", 2: "PROFILE_A", 3: "PROFILE_B", 4: "PROFILE_C", 5: "PROFILE_D", 6: "PROFILE_E",
              7: "PROFILE_F", 8: "PROFILE_G"}


def sid(phase="RECON", risk="SAFE"):
    return encode(StateFeatures(threat_tier=ThreatTier.MEDIUM, session_phase=SessionPhase(phase),
                                attacker_profile=AttackerProfile.HUMAN, behavioral_risk=BehavioralRisk(risk),
                                engagement_depth=EngagementDepth.SHALLOW, model_confidence=ModelConfidence.LOW))


def snap(dwell_s=0.0, commands=(), labels=(), *, classified=True, reason=None, ioc=IR.IOC_UNAVAILABLE,
         commands_known=True):
    dwell = None if dwell_s is None else round(dwell_s * 1_000_000)
    types = frozenset(t for c in commands for t in IR.command_types(c)) if commands_known else frozenset()
    if not classified:
        labels, reason = (), reason or "classification_none"
    return IR.SnapshotFacts(dwell, commands_known, len(commands) if commands_known else 0, types, classified,
                            tuple(labels), None if classified else reason, ioc)


def ioc(*matches):
    return IR.IocEvidence("available", tuple(IR.IocMatch(m[0], m[1], m[2], "synthetic-unit-test") for m in matches))


class Episode:
    """Feeds consecutive transitions through compute_reward. ``after`` defaults to the previous snapshot."""

    def __init__(self, first=None, config=IR.DEFAULT_CONFIG, episode_id="ep-test"):
        self.config = config
        self.ledger = IR.EpisodeLedger.start(episode_id, config)
        self.prev = first if first is not None else snap()
        self.step = 0

    def act(self, action, after=_MISSING, *, phase="RECON", risk="SAFE", outcome=APPLIED, end=None):
        if after is _MISSING:
            after = self.prev if end in (None, "safety_guard") else None
        ev = IR.RewardEvidence(self.ledger.episode_id, self.step, sid(phase, risk), action,
                               None if end == "session_closed" else outcome, end, self.prev, after)
        bd, self.ledger = IR.compute_reward(ev, self.ledger, self.config)
        self.step += 1
        if after is not None:
            self.prev = after
        return bd


def total_of(bd, c=IR.DEFAULT_CONFIG):
    r = bd.raw
    return (c.w_engagement * r["engagement"] + c.w_command_activity * r["command_activity"] + c.w_intent * r["intent"]
            + c.w_alignment * r["alignment"] + c.w_ioc * r["ioc"] - c.w_risk * r["risk"] - c.w_overhead * r["overhead"]
            - r["action_failure"])


# ---- 1, 2: components and the total -----------------------------------------------------------------

def test_c0_is_the_specification_baseline():
    c = IR.DEFAULT_CONFIG
    assert c.name == "C0" and c.weights() == (1.0, 0.8, 1.2, 0.5, 1.0, 2.0, 0.5)
    assert (c.engagement_reference_s, c.engagement_max, c.novelty_bonus, c.novelty_cap) == (300.0, 10.0, 2.0, 20.0)
    assert dict(c.intent_values) == {"Execution": 5.0, "Persistence": 4.0, "Discovery": 3.0, "Defense Evasion": 2.0,
                                     "Other": 1.0, "Harmless": 0.0, "Impact": 0.0}
    assert (c.aligned_value, c.misaligned_value, c.alignment_budget) == (3.0, 1.0, 15.0)
    assert (c.ioc_value, c.ioc_max_matches, c.risk_value, c.overhead_value, c.action_failure_penalty) == (5.0, 4, 2.0, 1.0, 2.0)
    assert (c.repeat_penalty, c.repeat_floor, c.initial_profile) == (1.0, 10.0, "PROFILE_A")
    assert c.risk_exposing_profiles == {"PROFILE_B", "PROFILE_G"} and c.high_resource_profiles == {"PROFILE_C", "PROFILE_E"}
    assert {p: set(v) for p, v in c.alignment_table.items()} == {
        SessionPhase.RECON: {"PROFILE_A", "PROFILE_D", "PROFILE_E", "PROFILE_F"},
        SessionPhase.EXPLOIT: {"PROFILE_B", "PROFILE_C", "PROFILE_G"},
        SessionPhase.PERSIST: {"PROFILE_B", "PROFILE_D", "PROFILE_G"}}


def test_hand_computed_total_with_positive_terms():
    # RECON/SAFE, Profile D (aligned in RECON); 0 -> 150 s; two new types; Discovery newly predicted.
    ep = Episode(snap(0, ["uname -a"]))
    bd = ep.act(5, snap(150, ["uname -a", "whoami", "nproc"], ["Discovery", "Harmless"]))
    assert bd.raw["engagement"] == 5.0 and bd.raw["novelty"] == 4.0 and bd.raw["intent"] == 3.0
    assert bd.raw["alignment"] == 3.0 and bd.raw["ioc"] == 0.0
    # 1.0*5 + 0.8*4 + 1.2*3 + 0.5*3 = 13.3
    assert bd.total == pytest.approx(13.3) and bd.total == pytest.approx(total_of(bd))
    assert bd.weighted["command_activity"] == pytest.approx(3.2) and bd.weighted["intent"] == pytest.approx(3.6)


def test_hand_computed_total_with_penalties():
    # EXPLOIT/RISKY: Profile B is applied -> aligned (+3 raw), risk-exposing under RISKY (C_risk = 2), and the
    # new type is forfeited (D-118). Then a rejected action keeps B in effect: risk again plus P_action.
    ep = Episode(snap(0, ["wget x"]))
    bd = ep.act(3, snap(30, ["wget x", "chmod +x a"]), phase="EXPLOIT", risk="RISKY")
    assert bd.raw["engagement"] == 1.0 and bd.raw["novelty"] == 0.0 and bd.counts["forfeited_command_types"] == 1
    assert bd.raw["alignment"] == 3.0 and bd.raw["risk"] == 2.0
    assert bd.total == pytest.approx(1.0 + 1.5 - 4.0)
    bd = ep.act(6, phase="EXPLOIT", risk="RISKY", outcome=REJECTED)
    assert bd.profile_before == bd.profile_after == "PROFILE_B"
    assert bd.raw["action_failure"] == 2.0 and bd.raw["overhead"] == 0.0     # E was not applied
    assert bd.total == pytest.approx(1.5 - 4.0 - 2.0) and bd.total == pytest.approx(total_of(bd))


def test_every_term_is_logged_separately():
    bd = Episode().act(0)
    assert set(bd.raw) == set(IR.RAW_TERMS) and set(bd.weighted) == set(IR.WEIGHTED_TERMS)
    d = bd.to_dict()
    assert d["reward_version"] == "cdp-reward-v1" and set(d["raw"]) == set(IR.RAW_TERMS)


# ---- 3, 4: engagement --------------------------------------------------------------------------------

@pytest.mark.parametrize("after_s,expected", [(0.0, 0.0), (150.0, 5.0), (300.0, 10.0), (3000.0, 10.0)])
def test_engagement_at_zero_intermediate_and_maximum_dwell(after_s, expected):
    assert Episode(snap(0)).act(0, snap(after_s)).raw["engagement"] == pytest.approx(expected)


def test_long_session_never_exceeds_the_engagement_cap():
    ep, paid = Episode(snap(10)), []
    for k in range(1, 61):
        paid.append(ep.act(0, snap(10 + 30 * k)).raw["engagement"])
    assert sum(paid) == pytest.approx(10 * (1 - 10 / 300))        # the first known dwell is the unpaid baseline
    assert all(p == 0 for p in paid[10:]) and ep.ledger.engagement_paid <= 10


def test_repeated_calculation_does_not_pay_the_cumulative_bonus_again():
    ep = Episode(snap(0))
    assert ep.act(0, snap(120)).raw["engagement"] == pytest.approx(4.0)
    assert [ep.act(0, snap(120)).raw["engagement"] for _ in range(5)] == [0.0] * 5
    assert ep.act(0, snap(60)).raw["engagement"] == 0.0               # an earlier dwell never pays or claws back
    assert ep.act(0, snap(150)).raw["engagement"] == pytest.approx(1.0)


def test_unknown_dwell_pays_nothing_and_catches_up_once():
    ep = Episode(snap(0))
    bd = ep.act(0, snap(None))
    assert bd.raw["engagement"] == 0.0 and "engagement_duration_unknown" in bd.reasons
    assert ep.act(0, snap(120)).raw["engagement"] == pytest.approx(4.0)
    assert ep.act(0, snap(None)).raw["engagement"] == 0.0
    assert ep.ledger.engagement_paid == pytest.approx(4.0)


def test_the_first_known_dwell_sets_the_baseline():
    ep = Episode(snap(None))
    bd = ep.act(0, snap(60))
    assert bd.raw["engagement"] == 0.0 and "engagement_baseline" in bd.reasons
    assert ep.act(0, snap(120)).raw["engagement"] == pytest.approx(2.0)


# ---- 5, 6: command types, novelty and repeated no-value activity --------------------------------------

@pytest.mark.parametrize("command,types", [
    ("uname -a", ("uname",)),
    ("cd /tmp; wget http://example.invalid/a.sh", ("cd", "wget")),
    ("/usr/bin/python3 -c x", ("python",)),            # basename after the last '/', trailing digits cleaned
    ("./payload.sh", ("payload.sh",)),
    ("echo x | sh", ("echo",)),                       # pipelines are not split (known limit)
    ("a && b", ("a",)),
    ("!!", ()), ("  ;  ; ", ()), ("crontab -l", ("crontab",)),
])
def test_command_type_definition(command, types):
    assert IR.command_types(command) == types


def test_new_command_types_pay_two_each_and_only_once():
    ep = Episode(snap(0, ["uname -a"]))
    assert ep.act(0, snap(0, ["uname -a", "whoami", "id"])).raw["novelty"] == 4.0
    bd = ep.act(0, snap(0, ["uname -a", "whoami", "id", "whoami -a"]))      # same type again
    assert bd.raw["novelty"] == 0.0 and bd.counts["new_command_types"] == 0


def test_types_present_at_the_first_decision_are_not_paid():
    ep = Episode(snap(0, ["uname -a", "id"]))
    bd = ep.act(0, snap(0, ["uname -a", "id", "uname -r"]))
    assert bd.raw["novelty"] == 0.0 and bd.flags["repeat_no_value"]


def test_novelty_is_capped_at_twenty():
    ep = Episode(snap(0))
    commands, paid = [], []
    for k in range(15):
        commands.append(f"tool{chr(97 + k)}")
        paid.append(ep.act(0, snap(0, list(commands))).raw["novelty"])
    assert paid[:10] == [2.0] * 10 and paid[10:] == [0.0] * 5 and sum(paid) == 20.0
    assert ep.ledger.novelty_paid == 20.0


def test_repeated_commands_earn_no_novelty_and_a_capped_penalty():
    ep = Episode(snap(0, ["uname -a"]))
    commands, out = ["uname -a"], []
    for _ in range(14):
        commands.append("uname -a")
        out.append(ep.act(0, snap(0, list(commands))))
    assert [b.raw["repeat"] for b in out] == [-1.0] * 10 + [0.0] * 4          # floor -10 raw per episode
    assert all(b.raw["novelty"] == 0 and b.flags["repeat_no_value"] for b in out)
    assert out[0].weighted["command_activity"] == pytest.approx(-0.8) and "repeat_floor_reached" in out[-1].reasons


@pytest.mark.parametrize("after,label", [
    (snap(0, ["id", "id", "w"]), "new type"),
    (snap(0, ["id", "id"], ["Discovery"]), "new label"),
    (snap(0, ["id", "id"], ioc=ioc(("m1", True, "high"))), "new IoC"),
    (snap(0, ["id"]), "no new command"),
    (snap(0, (), commands_known=False), "commands unavailable"),
])
def test_repeat_penalty_needs_new_commands_without_any_new_value(after, label):
    bd = Episode(snap(0, ["id"])).act(0, after)
    assert bd.raw["repeat"] == 0.0 and not bd.flags["repeat_no_value"], label


def test_forfeited_items_still_count_as_new_for_the_repeat_rule():
    bd = Episode(snap(0, ["id"])).act(3, snap(0, ["id", "wget a"]), phase="EXPLOIT", risk="RISKY")
    assert bd.counts["forfeited_command_types"] == 1 and bd.raw["repeat"] == 0.0


def test_missing_commands_give_no_novelty_and_never_use_the_count():
    bd = Episode(snap(0, (), commands_known=False)).act(0, snap(0, (), commands_known=False))
    assert bd.raw["novelty"] == 0.0 and "commands_unavailable" in bd.reasons


def test_first_available_command_list_is_a_baseline_not_a_payment():
    ep = Episode(snap(0, (), commands_known=False))
    bd = ep.act(0, snap(0, ["uname -a", "id"]))
    assert bd.raw["novelty"] == 0.0 and "commands_baseline" in bd.reasons
    assert ep.act(0, snap(0, ["uname -a", "id", "w"])).raw["novelty"] == 2.0


# ---- D-128: cumulative command evidence ---------------------------------------------------------------

def test_growth_is_checked_on_cumulative_snapshots_without_order():
    assert IR.command_delta(None, ["a"]).added_count == 1
    d = IR.command_delta(["uname -a", "id"], ["id", "w", "uname -a"])            # a late event placed earlier
    assert d.added_count == 1 and d.added_types == {"w"}
    assert IR.command_delta(["id", "id"], ["id", "id"]).added_count == 0       # no new commands is valid
    with pytest.raises(RewardError, match="lost"):
        IR.command_delta(["id", "id"], ["id"])                                  # multiplicity counts
    with pytest.raises(RewardError, match="lost"):
        IR.command_delta(["uname -a", "id"], ["uname -a"])


def test_incremental_events_with_only_new_commands_are_reconstructed_not_rejected():
    cumulative = ("uname -a", "id")
    event = ["wget http://example.invalid/x", ""]                # an event carries only the new command
    rebuilt = IR.cumulative_commands(cumulative, event)
    assert rebuilt == ("uname -a", "id", "wget http://example.invalid/x")
    assert IR.command_delta(cumulative, rebuilt).added_types == {"wget"}
    with pytest.raises(RewardError):
        IR.command_delta(cumulative, event)                      # a bare event is not a cumulative snapshot


def test_a_snapshot_that_lost_commands_is_invalid_evidence():
    ep = Episode(snap(0, ["uname -a", "id"]))
    with pytest.raises(RewardError, match="lost"):
        ep.act(0, snap(0, ["uname -a"]))


def test_empty_commands_are_not_part_of_a_cumulative_list():
    with pytest.raises(RewardError, match="non-empty"):
        IR.command_delta(None, ["id", "   "])


# ---- 7, 8, 9: intent value ---------------------------------------------------------------------------

def test_multilabel_intent_is_the_sum_of_newly_seen_labels():
    bd = Episode(snap(0)).act(0, snap(0, (), ["Execution", "Discovery", "Harmless"]))
    assert bd.raw["intent"] == 8.0 and bd.weighted["intent"] == pytest.approx(9.6)
    assert bd.new_labels == ("Discovery", "Execution", "Harmless")


def test_each_label_is_credited_once_even_if_it_disappears_and_returns():
    ep = Episode(snap(0))
    assert ep.act(0, snap(0, (), ["Discovery"])).raw["intent"] == 3.0
    assert ep.act(0, snap(0, (), ["Harmless"])).raw["intent"] == 0.0
    assert ep.act(0, snap(0, (), ["Discovery", "Persistence"])).raw["intent"] == 4.0
    assert ep.act(0, snap(0, (), ["Discovery", "Persistence"])).raw["intent"] == 0.0


def test_labels_present_at_the_first_decision_are_not_paid():
    bd = Episode(snap(0, (), ["Discovery"])).act(0, snap(0, (), ["Discovery", "Execution"]))
    assert bd.raw["intent"] == 5.0


@pytest.mark.parametrize("label,value", [("Harmless", 0.0), ("Other", 1.0), ("Impact", 0.0),
                                         ("Defense Evasion", 2.0), ("Persistence", 4.0)])
def test_harmless_other_and_impact_values(label, value):
    assert Episode(snap(0)).act(0, snap(0, (), [label])).raw["intent"] == value


def test_intent_maximum_per_episode_is_fifteen():
    ep = Episode(snap(0))
    ep.act(0, snap(0, (), ["Execution", "Persistence", "Discovery", "Defense Evasion", "Other", "Harmless", "Impact"]))
    assert ep.ledger.seen_labels == set(IR.LABELS) and ep.act(0).raw["intent"] == 0.0
    assert IR.DEFAULT_CONFIG.intent_max() == 15.0


@pytest.mark.parametrize("reason", ["classification_none", "classification_failed",
                                    "classification_fallback_uncertain", "classification_invalid"])
def test_unusable_classification_pays_nothing_and_is_never_harmless(reason):
    ep = Episode(snap(0))
    bd = ep.act(0, snap(0, classified=False, reason=reason))
    assert bd.raw["intent"] == 0.0 and reason in bd.reasons and "Harmless" not in ep.ledger.seen_labels


def test_model_uncertain_pays_no_intent():
    bd = Episode(snap(0)).act(0, snap(0, (), ()))
    assert bd.raw["intent"] == 0.0 and "intent_no_predicted_labels" in bd.reasons


def test_rule_labels_and_model_probabilities_are_presence_only():
    # The builder gives the same label set for a 0.55 probability and for a rule match (score 1.0); the
    # reward never sees scores, so both pay the full value (D-015, D-117).
    from ai_core.observations.builder import ObservationBuilder
    from ai_core.rl.scenarios import model, rule, scripted_result
    row = {"session_id": "s1", "started_at_utc": "2026-01-01T00:00:00.000000Z",
           "last_activity_at_utc": "2026-01-01T00:00:10.000000Z", "command_count": 1, "full_session": "uname",
           "full_session_rule": "section0-v1"}
    paid = []
    for spec in (model(Discovery=0.55), rule("Discovery")):
        build = ObservationBuilder().build(row, scripted_result("s1", 1, spec, "00000000-0000-4000-8000-000000000001"))
        paid.append(Episode(snap(0)).act(0, IR.snapshot_facts(build)).raw["intent"])
    assert paid == [3.0, 3.0]


# ---- 10: phase alignment -----------------------------------------------------------------------------

ALIGNED = {"RECON": {"PROFILE_A", "PROFILE_D", "PROFILE_E", "PROFILE_F"},
           "EXPLOIT": {"PROFILE_B", "PROFILE_C", "PROFILE_G"},
           "PERSIST": {"PROFILE_B", "PROFILE_D", "PROFILE_G"}}


@pytest.mark.parametrize("phase", ["RECON", "EXPLOIT", "PERSIST"])
@pytest.mark.parametrize("risk", ["SAFE", "RISKY"])
@pytest.mark.parametrize("action", range(1, 9))
def test_alignment_table_for_every_action_phase_and_risk(phase, risk, action):
    bd = Episode().act(action, phase=phase, risk=risk)
    profile = PROFILE_OF[action]
    aligned = (risk == "RISKY") if profile == "SAFE_BASELINE" else profile in ALIGNED[phase]
    assert bd.profile_after == profile and bd.flags["aligned"] is aligned
    assert bd.raw["alignment"] == (3.0 if aligned else -1.0)


@pytest.mark.parametrize("held", range(1, 9))
def test_noop_takes_the_value_of_the_profile_it_keeps(held):
    for phase in ("RECON", "EXPLOIT", "PERSIST"):
        ep = Episode()
        first = ep.act(held, phase=phase)
        keep = ep.act(0, phase=phase)
        assert keep.profile_before == keep.profile_after == PROFILE_OF[held]
        assert keep.flags["aligned"] == first.flags["aligned"]


def test_episode_starts_in_profile_a_and_noop_is_judged_on_it():
    bd = Episode().act(0, phase="RECON")
    assert bd.profile_before == bd.profile_after == "PROFILE_A" and bd.raw["alignment"] == 3.0
    assert Episode().act(0, phase="EXPLOIT").raw["alignment"] == -1.0


def test_return_to_safe_is_distinct_from_profile_a():
    safe, a = Episode().act(1, phase="RECON"), Episode().act(2, phase="RECON")
    assert (safe.profile_after, safe.raw["alignment"]) == ("SAFE_BASELINE", -1.0)
    assert (a.profile_after, a.raw["alignment"]) == ("PROFILE_A", 3.0)
    assert Episode().act(1, phase="EXPLOIT", risk="RISKY").raw["alignment"] == 3.0


def test_positive_alignment_budget_and_uncapped_misalignment():
    ep = Episode()
    aligned = [ep.act(2, phase="RECON").raw["alignment"] for _ in range(7)]
    assert aligned == [3.0] * 5 + [0.0, 0.0] and ep.ledger.alignment_paid == 15.0
    assert [ep.act(2, phase="EXPLOIT").raw["alignment"] for _ in range(20)] == [-1.0] * 20
    partial = Episode(config=IR.RewardConfig(name="t", alignment_budget=4.0))
    assert [partial.act(2).raw["alignment"] for _ in range(3)] == [3.0, 1.0, 0.0]


# ---- 11: IoC -----------------------------------------------------------------------------------------

def test_unavailable_ioc_evidence_pays_nothing():
    bd = Episode().act(0)
    assert bd.raw["ioc"] == 0.0 and "ioc_unavailable" in bd.reasons


def test_only_verified_high_confidence_matches_pay_once_each():
    ep = Episode()
    bd = ep.act(0, snap(0, ioc=ioc(("m1", True, "high"), ("m2", False, "high"), ("m3", True, "medium"),
                                   ("m4", True, "low"), ("m1", True, "high"))))
    assert bd.raw["ioc"] == 5.0 and bd.counts["new_iocs"] == 1 and "ioc_unverified_or_not_high_ignored" in bd.reasons
    assert ep.act(0, snap(0, ioc=ioc(("m1", True, "high")))).raw["ioc"] == 0.0


def test_ioc_matches_are_capped_at_four_per_episode():
    ep = Episode()
    bd = ep.act(0, snap(0, ioc=ioc(*[(f"m{i}", True, "high") for i in range(6)])))
    assert bd.raw["ioc"] == 20.0 and "ioc_cap_reached" in bd.reasons
    assert ep.act(0, snap(0, ioc=ioc(("m9", True, "high")))).raw["ioc"] == 0.0


def test_ioc_ids_present_at_the_first_decision_are_not_paid():
    first = snap(0, ioc=ioc(("m1", True, "high")))
    assert Episode(first).act(0, snap(0, ioc=ioc(("m1", True, "high"), ("m2", True, "high")))).raw["ioc"] == 5.0


def test_ioc_evidence_is_validated():
    with pytest.raises(RewardError):
        IR.IocEvidence("unavailable", (IR.IocMatch("m", True, "high", "synthetic-unit-test"),))
    with pytest.raises(RewardError):
        IR.IocMatch("m", True, "certain", "synthetic-unit-test")
    with pytest.raises(RewardError):
        IR.IocMatch("", True, "high", "synthetic-unit-test")


# ---- 12, 13: risk and overhead -----------------------------------------------------------------------

@pytest.mark.parametrize("action", range(0, 9))
@pytest.mark.parametrize("risk", ["SAFE", "RISKY"])
def test_risk_penalty_only_for_b_or_g_under_risky_behaviour(action, risk):
    bd = Episode().act(action, phase="EXPLOIT", risk=risk)
    risky = risk == "RISKY" and bd.profile_after in ("PROFILE_B", "PROFILE_G")
    assert bd.flags["risky_action"] is risky and bd.raw["risk"] == (2.0 if risky else 0.0)
    assert bd.weighted["risk"] == (-4.0 if risky else 0.0) and bd.attacker_risk == risk


def test_attacker_risk_alone_is_not_penalised_but_keeping_b_is():
    ep = Episode()
    assert ep.act(2, risk="RISKY").raw["risk"] == 0.0
    ep.act(3, risk="SAFE")
    assert ep.act(0, risk="RISKY").raw["risk"] == 2.0          # No-op keeps Profile B in effect


@pytest.mark.parametrize("action", range(1, 9))
def test_overhead_for_c_and_e_including_noop_keeping_them(action):
    ep = Episode()
    bd = ep.act(action)
    high = PROFILE_OF[action] in ("PROFILE_C", "PROFILE_E")
    assert bd.raw["overhead"] == (1.0 if high else 0.0) and bd.weighted["overhead"] == (-0.5 if high else 0.0)
    assert ep.act(0).raw["overhead"] == bd.raw["overhead"]


# ---- 14: rejected, failed and expired actions ---------------------------------------------------------

@pytest.mark.parametrize("outcome", [REJECTED, FAILED, EXPIRED])
def test_failed_actions_cost_two_and_leave_the_profile_unchanged(outcome):
    bd = Episode().act(4, outcome=outcome, phase="EXPLOIT")
    assert bd.raw["action_failure"] == 2.0 and bd.weighted["action_failure"] == -2.0
    assert bd.profile_after == "PROFILE_A" and bd.raw["overhead"] == 0.0 and bd.raw["alignment"] == -1.0
    assert f"action_{outcome}" in bd.reasons


def test_noop_cannot_fail_and_applied_actions_have_no_penalty():
    with pytest.raises(RewardError, match="No-op"):
        IR.RewardEvidence("ep", 0, sid(), 0, REJECTED, None, snap(), snap())
    assert Episode().act(5).raw["action_failure"] == 0.0


# ---- 15, 16: terminal transitions, safety trigger and risk forfeit -----------------------------------

def test_the_decision_on_a_closed_session_pays_nothing():
    ep = Episode(snap(0, ["id"]))
    bd = ep.act(3, end="session_closed", phase="EXPLOIT", risk="RISKY")
    assert bd.total == 0.0 and all(v == 0.0 for v in bd.raw.values()) and bd.outcome is None
    assert bd.flags["closed_session_decision"] and ep.ledger.ended and ep.ledger.profile == "PROFILE_A"


def test_truncation_keeps_action_terms_and_drops_evidence_terms():
    bd = Episode(snap(0)).act(3, end="max_steps", phase="RECON", risk="RISKY", outcome=APPLIED)
    assert bd.raw["engagement"] == bd.raw["novelty"] == bd.raw["intent"] == bd.raw["ioc"] == 0.0
    assert bd.raw["alignment"] == -1.0 and bd.raw["risk"] == 2.0 and "no_next_snapshot" in bd.reasons
    assert bd.total == pytest.approx(-0.5 - 4.0)


def test_nothing_is_paid_after_an_episode_ends():
    ep = Episode()
    ep.act(0, end="max_steps")
    with pytest.raises(RewardError, match="already ended"):
        ep.act(0)


def test_safety_trigger_zeroes_every_positive_term_and_keeps_penalties():
    ep = Episode(snap(0, ["id"]))
    rich = snap(300, ["id", "id", "wget a", "chmod +x a"], ["Execution", "Persistence"], ioc=ioc(("m1", True, "high")))
    bd = ep.act(3, rich, phase="RECON", risk="RISKY", end="safety_guard")
    assert bd.raw["engagement"] == bd.raw["novelty"] == bd.raw["intent"] == bd.raw["ioc"] == 0.0
    assert bd.raw["alignment"] == -1.0 and bd.raw["risk"] == 2.0 and bd.flags["safety_trigger"]
    assert bd.total == pytest.approx(-0.5 - 4.0) and ep.ledger.ended and ep.ledger.end == "safety_guard"
    aligned = Episode(snap(0)).act(2, rich, phase="RECON", risk="SAFE", end="safety_guard")
    assert aligned.raw["alignment"] == 0.0 and aligned.total == 0.0      # positive alignment is zeroed too


def test_risk_forfeit_marks_intelligence_seen_but_never_pays_it():
    ep = Episode(snap(0, ["id"]))
    bd = ep.act(8, snap(0, ["id", "wget a"], ["Execution"]), phase="EXPLOIT", risk="RISKY")
    assert bd.flags["risk_forfeit"] and bd.raw["novelty"] == bd.raw["intent"] == 0.0
    assert bd.counts["forfeited_command_types"] == 1 and bd.counts["forfeited_labels"] == 1
    later = ep.act(1, snap(0, ["id", "wget a"], ["Execution"]), phase="EXPLOIT", risk="RISKY")
    assert later.raw["novelty"] == later.raw["intent"] == 0.0 and later.raw["alignment"] == 3.0


def test_no_forfeit_under_safe_behaviour_or_safe_profiles():
    assert Episode(snap(0)).act(3, snap(0, (), ["Execution"]), phase="EXPLOIT", risk="SAFE").raw["intent"] == 5.0
    assert Episode(snap(0)).act(5, snap(0, (), ["Execution"]), phase="EXPLOIT", risk="RISKY").raw["intent"] == 5.0
