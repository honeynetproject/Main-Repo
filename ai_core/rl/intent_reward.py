"""Phase 12: the intent-aware reward function ``cdp-reward-v1`` (DECISIONS.md D-111 to D-128).

    R = w1*R_engagement + w2*R_command_activity + w3*R_intent + w4*R_alignment + w5*R_ioc
        - w6*C_risk - w7*C_overhead - P_action

Every term is computed separately and returned in a ``RewardBreakdown`` before the total.
``compute_reward(evidence, ledger, config)`` is a pure function of one transition's evidence, the
episode's ledger and the configuration. ``IntentAwareReward`` adapts it to the Phase 11
``RewardSource`` protocol and keeps one ledger per episode.

Status of the numbers: every weight, component value, cap, the alignment table and the provisional
profile sets (B and G risk-exposing, C and E resource-cost proxies) are provisional experimental
values (D-111 condition 1). They are not validated or optimal, and the profile sets are assumptions
drawn from the documented action meanings, not measurements (D-120, D-121).

Boundaries: IoC evidence is unavailable in every Phase 12 run (D-125); the safety trigger is a
scripted simulation input only, and nothing here implements a Safety Guard (D-124, D-033 stays
open). The reward never requests or vetoes containment (D-029). Offline and standard library only;
it never imports the classifier package (D-105, D-107). Evidence carries derived values only:
durations, counts, command types, labels, outcome and flags. Breakdowns and ledgers report counts
of command types, never their text.
"""
from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass, field, replace
from types import MappingProxyType
from typing import Dict, FrozenSet, Mapping, Optional, Sequence, Tuple

from ai_core.observations.encoder import decode
from ai_core.observations.features import LABELS, BehavioralRisk, SessionPhase
from ai_core.sessions.fullsession import build_full_session

from .actions import PROFILES, REGISTRY, SAFE_BASELINE
from .reward import RewardError, TransitionContext, checked_reward

REWARD_VERSION = "cdp-reward-v1"
COMMAND_TYPE_VERSION = "cdp-cmdtype-v1"
ALIGNMENT_VERSION = "cdp-align-v1"

OUTCOME_APPLIED = "applied"
OUTCOME_REJECTED = "rejected"
OUTCOME_FAILED = "failed"
OUTCOME_EXPIRED = "expired"
OUTCOMES = (OUTCOME_APPLIED, OUTCOME_REJECTED, OUTCOME_FAILED, OUTCOME_EXPIRED)
FAILED_OUTCOMES = (OUTCOME_REJECTED, OUTCOME_FAILED, OUTCOME_EXPIRED)       # D-122

END_SESSION_CLOSED = "session_closed"     # the decision taken on the closing snapshot (D-123)
END_MAX_STEPS = "max_steps"               # truncation: no next snapshot
END_SAFETY_GUARD = "safety_guard"         # scripted safety trigger (D-124)
ENDS = (END_SESSION_CLOSED, END_MAX_STEPS, END_SAFETY_GUARD)

IOC_UNAVAILABLE_STATUS = "unavailable"
IOC_AVAILABLE_STATUS = "available"
IOC_CONFIDENCE_LEVELS = ("high", "medium", "low")

RAW_TERMS = ("engagement", "novelty", "repeat", "command_activity", "intent", "alignment", "ioc", "risk",
             "overhead", "action_failure")
WEIGHTED_TERMS = ("engagement", "command_activity", "intent", "alignment", "ioc", "risk", "overhead",
                  "action_failure")
_EPS = 1e-9
_MICROS = 1_000_000

# Proposal values (Phase 12 specification section 3.3), provisional (D-117).
DEFAULT_INTENT_VALUES: Mapping[str, float] = MappingProxyType({
    "Execution": 5.0, "Persistence": 4.0, "Discovery": 3.0, "Defense Evasion": 2.0, "Other": 1.0,
    "Harmless": 0.0, "Impact": 0.0})

# cdp-align-v1 (D-119), provisional. SAFE_BASELINE is handled by its own rule (aligned iff RISKY).
DEFAULT_ALIGNMENT: Mapping[SessionPhase, FrozenSet[str]] = MappingProxyType({
    SessionPhase.RECON: frozenset({"PROFILE_A", "PROFILE_D", "PROFILE_E", "PROFILE_F"}),
    SessionPhase.EXPLOIT: frozenset({"PROFILE_B", "PROFILE_C", "PROFILE_G"}),
    SessionPhase.PERSIST: frozenset({"PROFILE_B", "PROFILE_D", "PROFILE_G"})})

PROVISIONAL_RISK_EXPOSING = frozenset({"PROFILE_B", "PROFILE_G"})     # D-120: an assumption, not measured
PROVISIONAL_HIGH_RESOURCE = frozenset({"PROFILE_C", "PROFILE_E"})     # D-121: proxies, not measurements


def _zero(x: float) -> float:
    """Normalise -0.0 to 0.0 so logs are stable."""
    return 0.0 if x == 0 else x


def _finite_number(v, what: str) -> float:
    if not isinstance(v, (int, float)) or isinstance(v, bool):
        raise RewardError(f"{what} must be an int or float (not bool)")
    try:
        f = float(v)
    except OverflowError:
        raise RewardError(f"{what} is too large") from None
    if not math.isfinite(f):
        raise RewardError(f"{what} must be finite")
    return f


def _non_negative(v, what: str) -> float:
    f = _finite_number(v, what)
    if f < 0:
        raise RewardError(f"{what} must be >= 0")
    return f


def _count(v, what: str) -> int:
    if not isinstance(v, int) or isinstance(v, bool) or v < 0:
        raise RewardError(f"{what} must be an int >= 0")
    return v


# ---- Configuration (D-111, D-126, D-127) ----------------------------------------------------------

@dataclass(frozen=True)
class RewardConfig:
    """Weights and values of ``cdp-reward-v1``. Defaults are configuration C0 (D-127).

    The seven weights and the component values marked "proposal" come from the Phase 12
    specification; the others were proposed in the Phase 12 audit. All are provisional."""
    name: str = "C0"
    w_engagement: float = 1.0           # w1 (proposal)
    w_command_activity: float = 0.8     # w2 (proposal)
    w_intent: float = 1.2               # w3 (proposal)
    w_alignment: float = 0.5            # w4 (proposal)
    w_ioc: float = 1.0                  # w5 (proposal)
    w_risk: float = 2.0                 # w6 (proposal)
    w_overhead: float = 0.5             # w7 (proposal)
    engagement_reference_s: float = 300.0   # proposal
    engagement_max: float = 10.0            # proposal
    novelty_bonus: float = 2.0              # proposal
    novelty_cap: float = 20.0               # proposal
    repeat_penalty: float = 1.0             # magnitude, D-116
    repeat_floor: float = 10.0              # magnitude, D-116
    intent_values: Mapping[str, float] = field(default_factory=lambda: DEFAULT_INTENT_VALUES)
    aligned_value: float = 3.0              # proposal
    misaligned_value: float = 1.0           # magnitude (proposal: -1)
    alignment_budget: float = 15.0          # D-119
    alignment_table: Mapping[SessionPhase, FrozenSet[str]] = field(default_factory=lambda: DEFAULT_ALIGNMENT)
    ioc_value: float = 5.0                  # proposal
    ioc_max_matches: int = 4                # D-125
    risk_value: float = 2.0                 # proposal: 2 x indicator
    risk_exposing_profiles: FrozenSet[str] = PROVISIONAL_RISK_EXPOSING
    overhead_value: float = 1.0             # proposal: 1 x indicator
    high_resource_profiles: FrozenSet[str] = PROVISIONAL_HIGH_RESOURCE
    action_failure_penalty: float = 2.0     # D-122, fixed and unweighted
    initial_profile: str = "PROFILE_A"      # D-113

    def __post_init__(self):  # noqa: C901 - flat checklist
        if not isinstance(self.name, str) or not self.name:
            raise RewardError("config name must be a non-empty string")
        for f in ("w_engagement", "w_command_activity", "w_intent", "w_alignment", "w_ioc", "w_risk", "w_overhead",
                  "engagement_max", "novelty_bonus", "novelty_cap", "repeat_penalty", "repeat_floor", "aligned_value",
                  "misaligned_value", "alignment_budget", "ioc_value", "risk_value", "overhead_value",
                  "action_failure_penalty"):
            object.__setattr__(self, f, _non_negative(getattr(self, f), f))
        ref = _finite_number(self.engagement_reference_s, "engagement_reference_s")
        if ref <= 0:
            raise RewardError("engagement_reference_s must be > 0")
        object.__setattr__(self, "engagement_reference_s", ref)
        _count(self.ioc_max_matches, "ioc_max_matches")
        if not isinstance(self.intent_values, Mapping) or set(self.intent_values) != set(LABELS):
            raise RewardError("intent_values must give a value for exactly the seven labels")
        values = {label: _non_negative(self.intent_values[label], f"intent value of {label}") for label in LABELS}
        if values["Impact"] != 0.0 or values["Harmless"] != 0.0:
            raise RewardError("Impact and Harmless must be worth 0 (D-117, D-126)")
        object.__setattr__(self, "intent_values", MappingProxyType(values))
        if not isinstance(self.alignment_table, Mapping) or set(self.alignment_table) != set(SessionPhase):
            raise RewardError("alignment_table must have an entry for each of the three phases")
        table = {}
        for phase in SessionPhase:
            profiles = frozenset(self.alignment_table[phase])
            if not profiles <= set(PROFILES) - {SAFE_BASELINE}:
                raise RewardError("alignment_table may name only PROFILE_A..PROFILE_G (SAFE_BASELINE has its own rule)")
            table[phase] = profiles
        object.__setattr__(self, "alignment_table", MappingProxyType(table))
        for f in ("risk_exposing_profiles", "high_resource_profiles"):
            profiles = getattr(self, f)
            if not isinstance(profiles, (frozenset, set)) or not set(profiles) <= set(PROFILES):
                raise RewardError(f"{f} must be a set of known profiles")
            object.__setattr__(self, f, frozenset(profiles))
        if self.initial_profile not in PROFILES:
            raise RewardError("initial_profile must be a known profile")

    def weights(self) -> Tuple[float, ...]:
        return (self.w_engagement, self.w_command_activity, self.w_intent, self.w_alignment, self.w_ioc,
                self.w_risk, self.w_overhead)

    def intent_max(self) -> float:
        return sum(self.intent_values.values())

    def transition_bounds(self) -> Tuple[float, float]:
        """(lowest, highest) reward one transition can produce (D-126)."""
        hi = (self.w_engagement * self.engagement_max + self.w_command_activity * self.novelty_cap
              + self.w_intent * self.intent_max() + self.w_alignment * min(self.aligned_value, self.alignment_budget)
              + self.w_ioc * self.ioc_value * self.ioc_max_matches)
        lo = -(self.w_command_activity * min(self.repeat_penalty, self.repeat_floor)
               + self.w_alignment * self.misaligned_value + self.w_risk * self.risk_value
               + self.w_overhead * self.overhead_value + self.action_failure_penalty)
        return _zero(lo), hi

    def episode_positive_max(self, ioc_available: bool = True) -> float:
        """Highest total reward one episode can earn (all positive budgets spent, no penalties)."""
        ioc = self.w_ioc * self.ioc_value * self.ioc_max_matches if ioc_available else 0.0
        return (self.w_engagement * self.engagement_max + self.w_command_activity * self.novelty_cap
                + self.w_intent * self.intent_max() + self.w_alignment * self.alignment_budget + ioc)

    def episode_negative_min(self, decisions: int) -> float:
        """Lowest total reward an episode with ``decisions`` decisions can reach."""
        per_step = (self.w_alignment * self.misaligned_value + self.w_risk * self.risk_value
                    + self.w_overhead * self.overhead_value + self.action_failure_penalty)
        return _zero(-(self.w_command_activity * self.repeat_floor + _count(decisions, "decisions") * per_step))

    def to_dict(self) -> dict:
        return {"name": self.name, "reward_version": REWARD_VERSION,
                "weights": {"w1_engagement": self.w_engagement, "w2_command_activity": self.w_command_activity,
                            "w3_intent": self.w_intent, "w4_alignment": self.w_alignment, "w5_ioc": self.w_ioc,
                            "w6_risk": self.w_risk, "w7_overhead": self.w_overhead},
                "engagement": {"reference_s": self.engagement_reference_s, "max": self.engagement_max},
                "command_activity": {"command_type_version": COMMAND_TYPE_VERSION, "novelty_bonus": self.novelty_bonus,
                                     "novelty_cap": self.novelty_cap, "repeat_penalty": -self.repeat_penalty,
                                     "repeat_floor": -self.repeat_floor},
                "intent_values": dict(self.intent_values),
                "alignment": {"version": ALIGNMENT_VERSION, "aligned": self.aligned_value,
                              "misaligned": -self.misaligned_value, "positive_budget": self.alignment_budget,
                              "aligned_profiles": {p.value: sorted(self.alignment_table[p]) for p in SessionPhase},
                              "safe_baseline": "aligned iff the decision state's behavioural risk is RISKY"},
                "ioc": {"value": self.ioc_value, "max_matches": self.ioc_max_matches,
                        "requires": "verified and confidence 'high'"},
                "risk": {"value": self.risk_value, "provisional_risk_exposing_profiles": sorted(self.risk_exposing_profiles)},
                "overhead": {"value": self.overhead_value,
                             "provisional_high_resource_profiles": sorted(self.high_resource_profiles)},
                "action_failure_penalty": -self.action_failure_penalty, "initial_profile": self.initial_profile,
                "bounds": self.bounds_dict(), "status": "provisional experimental values (D-111 condition 1)"}

    def bounds_dict(self) -> dict:
        """Episode minimum = episode_min_constant - episode_min_per_decision * N decisions."""
        lo, hi = self.transition_bounds()
        constant = self.episode_negative_min(0)
        return {"transition_min": lo, "transition_max": hi, "episode_max": self.episode_positive_max(True),
                "episode_max_ioc_unavailable": self.episode_positive_max(False),
                "episode_min_constant": constant,
                "episode_min_per_decision": _zero(constant - self.episode_negative_min(1))}


DEFAULT_CONFIG = RewardConfig()


# ---- Command types and cumulative command evidence (D-115, D-128) --------------------------------

def is_empty_command(command: str) -> bool:
    """Phase 7's rule (D-059): an input is empty when it is blank after stripping."""
    return command.strip() == ""


def _check_command_list(commands, what: str) -> Tuple[str, ...]:
    if not isinstance(commands, (list, tuple)):
        raise RewardError(f"{what} must be a list of command strings")
    for c in commands:
        if not isinstance(c, str):
            raise RewardError(f"{what} must contain only strings")
        if is_empty_command(c):
            raise RewardError(f"{what} must contain only non-empty commands (D-059)")
    return tuple(commands)


def command_type(segment: str) -> Optional[str]:
    """``cdp-cmdtype-v1`` of one ``;``-segment: the part of its first ``section0-v1`` token after the
    last ``/``. Returns None when cleaning leaves nothing."""
    if not isinstance(segment, str):
        raise RewardError("a command segment must be a string")
    text = build_full_session([segment])
    if not text:
        return None
    kind = text.split(" ", 1)[0].rsplit("/", 1)[-1]
    return kind or None


def command_types(command: str) -> Tuple[str, ...]:
    """Types of one command input, in order: split on ``;`` (pipelines and ``&&`` lists are not split)."""
    if not isinstance(command, str):
        raise RewardError("a command must be a string")
    out = []
    for segment in command.split(";"):
        if segment.strip():
            kind = command_type(segment)
            if kind:
                out.append(kind)
    return tuple(out)


def cumulative_commands(previous: Sequence[str], new_inputs: Sequence[str]) -> Tuple[str, ...]:
    """Reconstruct a cumulative snapshot from the previous one and incremental inputs (D-128).

    Incremental Cowrie events that carry only newly observed commands are valid input here; empty
    inputs are skipped as Phase 7 does."""
    prev = _check_command_list(previous, "previous cumulative commands")
    if not isinstance(new_inputs, (list, tuple)) or not all(isinstance(c, str) for c in new_inputs):
        raise RewardError("new inputs must be a list of strings")
    return prev + tuple(c for c in new_inputs if not is_empty_command(c))


@dataclass(frozen=True)
class CommandDelta:
    added_count: int
    added_types: FrozenSet[str]


def command_delta(previous: Optional[Sequence[str]], current: Sequence[str]) -> CommandDelta:
    """Growth check between two cumulative snapshots (D-128).

    Every command of ``previous`` must still be in ``current``, by exact text and counted with
    multiplicity; order is not required (a late event can land before commands already seen).
    Only a snapshot that lost a command is invalid. Per-event deltas are never checked here: the
    caller passes cumulative lists (see ``cumulative_commands``)."""
    cur = Counter(_check_command_list(current, "current cumulative commands"))
    prev = Counter(() if previous is None else _check_command_list(previous, "previous cumulative commands"))
    if prev - cur:
        raise RewardError("a cumulative command snapshot lost commands of the previous snapshot (D-128)")
    added = cur - prev
    return CommandDelta(sum(added.values()), frozenset(t for c in added for t in command_types(c)))


# ---- Evidence --------------------------------------------------------------------------------------

@dataclass(frozen=True)
class IocMatch:
    match_id: str          # opaque identifier from a verified source; never a raw indicator in logs
    verified: bool
    confidence: str        # "high" | "medium" | "low"
    source: str            # e.g. "synthetic-unit-test"; Phase 12 ships no IoC source (D-125)

    def __post_init__(self):
        if not isinstance(self.match_id, str) or not self.match_id:
            raise RewardError("an IoC match needs a non-empty opaque match_id")
        if not isinstance(self.verified, bool):
            raise RewardError("IoC verified must be a bool")
        if self.confidence not in IOC_CONFIDENCE_LEVELS:
            raise RewardError(f"IoC confidence must be one of {IOC_CONFIDENCE_LEVELS}")
        if not isinstance(self.source, str) or not self.source:
            raise RewardError("an IoC match needs a source")


@dataclass(frozen=True)
class IocEvidence:
    status: str
    matches: Tuple[IocMatch, ...] = ()

    def __post_init__(self):
        if self.status not in (IOC_UNAVAILABLE_STATUS, IOC_AVAILABLE_STATUS):
            raise RewardError("IoC evidence status must be 'unavailable' or 'available'")
        if not isinstance(self.matches, tuple) or not all(isinstance(m, IocMatch) for m in self.matches):
            raise RewardError("IoC matches must be a tuple of IocMatch")
        if self.status == IOC_UNAVAILABLE_STATUS and self.matches:
            raise RewardError("unavailable IoC evidence carries no matches")


IOC_UNAVAILABLE = IocEvidence(IOC_UNAVAILABLE_STATUS)     # the default in every Phase 12 run (D-125)


@dataclass(frozen=True)
class SnapshotFacts:
    """Derived facts about one session snapshot. No session text."""
    dwell_us: Optional[int]
    commands_available: bool
    command_count: int
    command_types: FrozenSet[str]
    classification_available: bool
    labels: Tuple[str, ...]
    classification_reason: Optional[str]
    ioc: IocEvidence = IOC_UNAVAILABLE

    def __post_init__(self):
        if self.dwell_us is not None:
            _count(self.dwell_us, "dwell_us")
        if not isinstance(self.commands_available, bool) or not isinstance(self.classification_available, bool):
            raise RewardError("availability flags must be bools")
        _count(self.command_count, "command_count")
        if not isinstance(self.command_types, frozenset) or not all(isinstance(t, str) and t for t in self.command_types):
            raise RewardError("command_types must be a frozenset of non-empty strings")
        if not self.commands_available and (self.command_count or self.command_types):
            raise RewardError("a snapshot without commands has no command count or types")
        if not isinstance(self.labels, tuple) or len(set(self.labels)) != len(self.labels) \
                or not all(label in LABELS for label in self.labels):
            raise RewardError("labels must be distinct members of the seven labels")
        if not self.classification_available:
            if self.labels:
                raise RewardError("an unusable classification has no labels")
            if not isinstance(self.classification_reason, str) or not self.classification_reason:
                raise RewardError("an unusable classification needs its reason code")
        if not isinstance(self.ioc, IocEvidence):
            raise RewardError("ioc must be IocEvidence")


def snapshot_facts(build, *, commands: Optional[Sequence[str]] = None,
                   previous_commands: Optional[Sequence[str]] = None,
                   ioc: IocEvidence = IOC_UNAVAILABLE) -> SnapshotFacts:
    """Facts for one snapshot from its Phase 11 ``BuildResult`` and its cumulative command list.

    ``commands`` is the cumulative list of non-empty commands at this snapshot (None when not
    known); when ``previous_commands`` (the previous cumulative snapshot) is given, the D-128 growth
    check runs first and raises ``RewardError`` if a command was lost."""
    d = build.derivation
    if commands is None:
        available, count, types = False, 0, frozenset()
    else:
        if previous_commands is not None:
            command_delta(previous_commands, commands)
        cmds = _check_command_list(commands, "commands")
        available, count = True, len(cmds)
        types = frozenset(t for c in cmds for t in command_types(c))
    labels = tuple(d.active_labels) if d.classification_available else ()
    return SnapshotFacts(dwell_us=d.duration_us, commands_available=available, command_count=count,
                         command_types=types, classification_available=d.classification_available, labels=labels,
                         classification_reason=d.classification_reason, ioc=ioc)


@dataclass(frozen=True)
class RewardEvidence:
    """Evidence for one transition: the decision snapshot (``before``) and, when there is one, the
    snapshot observed after the action (``after``)."""
    episode_id: str
    step: int
    state_id: int
    action_id: int
    outcome: Optional[str]             # None only for the decision on a closed session
    end: Optional[str]                 # None, "session_closed", "max_steps" or "safety_guard"
    before: SnapshotFacts
    after: Optional[SnapshotFacts]

    def __post_init__(self):
        if not isinstance(self.episode_id, str) or not self.episode_id:
            raise RewardError("episode_id must be a non-empty string")
        _count(self.step, "step")
        try:
            decode(self.state_id)
            REGISTRY.get(self.action_id)
        except ValueError as e:
            raise RewardError(str(e)) from None
        if self.end is not None and self.end not in ENDS:
            raise RewardError(f"end must be None or one of {ENDS}")
        if self.end == END_SESSION_CLOSED:
            if self.outcome is not None:
                raise RewardError("a decision on a closed session has no outcome")
        elif self.outcome not in OUTCOMES:
            raise RewardError(f"outcome must be one of {OUTCOMES}")
        if self.action_id == 0 and self.outcome not in (None, OUTCOME_APPLIED):
            raise RewardError("No-op cannot fail or be rejected (D-122)")
        if not isinstance(self.before, SnapshotFacts):
            raise RewardError("before must be SnapshotFacts")
        needs_after = self.end in (None, END_SAFETY_GUARD)
        if needs_after and not isinstance(self.after, SnapshotFacts):
            raise RewardError("a transition with a next snapshot needs its facts")
        if not needs_after and self.after is not None:
            raise RewardError("a closed-session or truncated transition has no next snapshot")


# ---- Ledger and breakdown --------------------------------------------------------------------------

@dataclass(frozen=True)
class EpisodeLedger:
    """Per-episode memory (D-111). Held in memory only; never persisted or logged with type text."""
    episode_id: str
    profile: str
    decisions: int = 0
    ended: bool = False
    end: Optional[str] = None
    engagement_fraction: Optional[float] = None
    engagement_paid: float = 0.0
    types_baseline: bool = False
    seen_types: FrozenSet[str] = frozenset()
    command_count_seen: int = 0
    novelty_paid: float = 0.0
    repeat_paid: float = 0.0
    seen_labels: FrozenSet[str] = frozenset()
    seen_iocs: FrozenSet[str] = frozenset()
    ioc_paid_matches: int = 0
    alignment_paid: float = 0.0
    total: float = 0.0
    positive_total: float = 0.0

    @classmethod
    def start(cls, episode_id: str, config: RewardConfig = DEFAULT_CONFIG) -> "EpisodeLedger":
        if not isinstance(episode_id, str) or not episode_id:
            raise RewardError("episode_id must be a non-empty string")
        return cls(episode_id=episode_id, profile=config.initial_profile)

    def to_dict(self) -> dict:
        return {"episode_id": self.episode_id, "profile": self.profile, "decisions": self.decisions,
                "ended": self.ended, "end": self.end, "engagement_fraction": self.engagement_fraction,
                "engagement_paid": self.engagement_paid, "seen_command_types": len(self.seen_types),
                "novelty_paid": self.novelty_paid, "repeat_paid": -self.repeat_paid,
                "seen_labels": [label for label in LABELS if label in self.seen_labels],
                "seen_iocs": len(self.seen_iocs), "ioc_paid_matches": self.ioc_paid_matches,
                "alignment_paid": self.alignment_paid, "total": self.total}


@dataclass(frozen=True)
class RewardBreakdown:
    config_name: str
    episode_id: str
    step: int
    state_id: int
    action_id: int
    outcome: Optional[str]
    end: Optional[str]
    decision_phase: str
    attacker_risk: str
    profile_before: str
    profile_after: str
    raw: Mapping[str, float]
    weighted: Mapping[str, float]
    total: float
    flags: Mapping[str, bool]
    counts: Mapping[str, int]
    new_labels: Tuple[str, ...]
    reasons: Tuple[str, ...]

    def to_dict(self) -> dict:
        return {"reward_version": REWARD_VERSION, "config": self.config_name, "episode_id": self.episode_id,
                "step": self.step, "state_id": self.state_id, "action_id": self.action_id, "outcome": self.outcome,
                "end": self.end, "decision_phase": self.decision_phase, "attacker_risk": self.attacker_risk,
                "profile_before": self.profile_before, "profile_after": self.profile_after,
                "raw": {k: self.raw[k] for k in RAW_TERMS}, "weighted": {k: self.weighted[k] for k in WEIGHTED_TERMS},
                "total": self.total, "flags": dict(self.flags), "counts": dict(self.counts),
                "new_labels": list(self.new_labels), "reasons": list(self.reasons)}


# ---- The reward computation ------------------------------------------------------------------------

def _take_baseline(ledger: EpisodeLedger, facts: SnapshotFacts, config: RewardConfig, reasons: list) -> EpisodeLedger:
    """Evidence present at the first decision is seen and never paid (D-111)."""
    changes = {}
    if facts.dwell_us is not None:
        changes["engagement_fraction"] = min(facts.dwell_us / (config.engagement_reference_s * _MICROS), 1.0)
    if facts.commands_available:
        changes.update(types_baseline=True, seen_types=facts.command_types, command_count_seen=facts.command_count)
    if facts.classification_available and facts.labels:
        changes["seen_labels"] = frozenset(facts.labels)
    if facts.ioc.status == IOC_AVAILABLE_STATUS:
        changes["seen_iocs"] = frozenset(m.match_id for m in facts.ioc.matches if m.verified and m.confidence == "high")
    reasons.append("baseline_at_first_decision")
    return replace(ledger, **changes)


def compute_reward(evidence: RewardEvidence, ledger: EpisodeLedger,  # noqa: C901 - one term per block
                   config: RewardConfig = DEFAULT_CONFIG) -> Tuple[RewardBreakdown, EpisodeLedger]:
    """One transition's reward breakdown and the updated ledger. Pure: inputs are not changed.

    Raises ``RewardError`` for invalid evidence, an ended episode, non-consecutive steps or a total
    outside the configured bounds (a defect; never clipped)."""
    if not isinstance(evidence, RewardEvidence):
        raise RewardError("evidence must be RewardEvidence")
    if not isinstance(ledger, EpisodeLedger):
        raise RewardError("ledger must be an EpisodeLedger")
    if not isinstance(config, RewardConfig):
        raise RewardError("config must be a RewardConfig")
    if ledger.episode_id != evidence.episode_id:
        raise RewardError("the ledger belongs to another episode")
    if ledger.ended:
        raise RewardError(f"episode {ledger.episode_id} has already ended; nothing is paid after termination")
    if evidence.step != ledger.decisions:
        raise RewardError("evidence steps must be consecutive from 0")

    features = decode(evidence.state_id)
    phase = features.session_phase
    risky_state = features.behavioral_risk is BehavioralRisk.RISKY
    reasons: list = []
    if ledger.decisions == 0:
        ledger = _take_baseline(ledger, evidence.before, config, reasons)

    spec = REGISTRY.get(evidence.action_id)
    profile_before = ledger.profile
    closed = evidence.end == END_SESSION_CLOSED
    applied = evidence.outcome == OUTCOME_APPLIED
    profile_after = spec.target_profile if (applied and spec.target_profile is not None) else profile_before
    raw = dict.fromkeys(RAW_TERMS, 0.0)
    counts = dict.fromkeys(("new_commands", "new_command_types", "new_labels", "new_iocs",
                            "forfeited_command_types", "forfeited_labels", "forfeited_iocs"), 0)
    flags = dict.fromkeys(("aligned", "risky_action", "high_resource", "action_failed", "risk_forfeit",
                           "repeat_no_value", "safety_trigger", "closed_session_decision"), False)
    new_labels: Tuple[str, ...] = ()
    changes: Dict[str, object] = {}

    if closed:
        # D-123: the decision on the closing snapshot cannot be applied to anything and pays 0.
        flags["closed_session_decision"] = True
        reasons.append("closed_session_decision")
    else:
        safety = evidence.end == END_SAFETY_GUARD
        flags["safety_trigger"] = safety
        risky_action = profile_after in config.risk_exposing_profiles and risky_state
        flags["risky_action"] = flags["risk_forfeit"] = risky_action

        # Alignment (D-113, D-119)
        aligned = risky_state if profile_after == SAFE_BASELINE else profile_after in config.alignment_table[phase]
        flags["aligned"] = aligned
        if aligned:
            remaining = max(0.0, config.alignment_budget - ledger.alignment_paid)
            raw["alignment"] = 0.0 if safety else min(config.aligned_value, remaining)
            if not safety and remaining < config.aligned_value:
                reasons.append("alignment_budget_spent")
            changes["alignment_paid"] = ledger.alignment_paid + raw["alignment"]
        else:
            raw["alignment"] = -config.misaligned_value

        # Risk (D-120), overhead (D-121), action outcome (D-122)
        raw["risk"] = config.risk_value if risky_action else 0.0
        flags["high_resource"] = profile_after in config.high_resource_profiles
        raw["overhead"] = config.overhead_value if flags["high_resource"] else 0.0
        flags["action_failed"] = evidence.outcome in FAILED_OUTCOMES
        raw["action_failure"] = config.action_failure_penalty if flags["action_failed"] else 0.0
        if flags["action_failed"]:
            reasons.append(f"action_{evidence.outcome}")

        a = evidence.after
        if a is None:
            reasons.append("no_next_snapshot")
        else:
            # Engagement (D-114)
            fraction = ledger.engagement_fraction
            if a.dwell_us is None:
                reasons.append("engagement_duration_unknown")
            else:
                f_after = min(a.dwell_us / (config.engagement_reference_s * _MICROS), 1.0)
                if fraction is None:
                    reasons.append("engagement_baseline")
                    changes["engagement_fraction"] = f_after
                else:
                    gain = max(0.0, f_after - fraction)
                    raw["engagement"] = max(0.0, min(config.engagement_max * gain,
                                                     config.engagement_max - ledger.engagement_paid))
                    if gain == 0.0 and fraction >= 1.0:
                        reasons.append("engagement_cap_reached")
                    changes["engagement_fraction"] = max(fraction, f_after)

            # Command activity: novelty (D-115) and repeated no-value activity (D-116)
            new_types: FrozenSet[str] = frozenset()
            commands_known = False
            if not a.commands_available:
                reasons.append("commands_unavailable")
            elif not ledger.types_baseline:
                reasons.append("commands_baseline")
                changes.update(types_baseline=True, seen_types=a.command_types, command_count_seen=a.command_count)
            else:
                if not ledger.seen_types <= a.command_types or a.command_count < ledger.command_count_seen:
                    raise RewardError("a cumulative command snapshot lost commands (D-126, D-128)")
                new_types = a.command_types - ledger.seen_types
                counts["new_commands"] = a.command_count - ledger.command_count_seen
                commands_known = True
                changes.update(seen_types=ledger.seen_types | new_types, command_count_seen=a.command_count)
            counts["new_command_types"] = len(new_types)
            novelty = min(len(new_types) * config.novelty_bonus, max(0.0, config.novelty_cap - ledger.novelty_paid))
            if new_types and novelty < len(new_types) * config.novelty_bonus:
                reasons.append("novelty_cap_reached")

            # Intent (D-117)
            if not a.classification_available:
                reasons.append(a.classification_reason)
            elif not a.labels:
                reasons.append("intent_no_predicted_labels")
            else:
                new_labels = tuple(label for label in LABELS if label in a.labels and label not in ledger.seen_labels)
                changes["seen_labels"] = ledger.seen_labels | frozenset(new_labels)
            counts["new_labels"] = len(new_labels)
            intent = sum(config.intent_values[label] for label in new_labels)

            # IoC (D-125)
            new_iocs: Tuple[str, ...] = ()
            if a.ioc.status == IOC_UNAVAILABLE_STATUS:
                reasons.append("ioc_unavailable")
            else:
                qualifying = sorted({m.match_id for m in a.ioc.matches if m.verified and m.confidence == "high"})
                if any(not (m.verified and m.confidence == "high") for m in a.ioc.matches):
                    reasons.append("ioc_unverified_or_not_high_ignored")
                new_iocs = tuple(i for i in qualifying if i not in ledger.seen_iocs)
                changes["seen_iocs"] = ledger.seen_iocs | frozenset(new_iocs)
            counts["new_iocs"] = len(new_iocs)
            payable = min(len(new_iocs), max(0, config.ioc_max_matches - ledger.ioc_paid_matches))
            if payable < len(new_iocs):
                reasons.append("ioc_cap_reached")

            # Risk forfeit (D-118): seen but not paid
            if risky_action and (new_types or new_labels or new_iocs):
                counts.update(forfeited_command_types=len(new_types), forfeited_labels=len(new_labels),
                              forfeited_iocs=len(new_iocs))
                novelty, intent, payable = 0.0, 0.0, 0
                reasons.append("risk_forfeit")

            # Safety trigger (D-123, D-124): every positive term is 0
            if safety:
                raw["engagement"], novelty, intent, payable = 0.0, 0.0, 0.0, 0
                reasons.append("safety_trigger_positive_terms_zeroed")

            raw["novelty"] = novelty
            raw["intent"] = intent
            raw["ioc"] = payable * config.ioc_value
            changes["ioc_paid_matches"] = ledger.ioc_paid_matches + payable
            changes["novelty_paid"] = ledger.novelty_paid + novelty
            changes["engagement_paid"] = ledger.engagement_paid + raw["engagement"]

            if commands_known and counts["new_commands"] >= 1 and not new_types and not new_labels and not new_iocs:
                flags["repeat_no_value"] = True
                penalty = min(config.repeat_penalty, max(0.0, config.repeat_floor - ledger.repeat_paid))
                raw["repeat"] = -penalty
                reasons.append("repeat_no_value" if penalty > 0 else "repeat_floor_reached")
                changes["repeat_paid"] = ledger.repeat_paid + penalty

        raw["command_activity"] = raw["novelty"] + raw["repeat"]

    raw = {k: _zero(v) for k, v in raw.items()}
    weighted = {"engagement": config.w_engagement * raw["engagement"],
                "command_activity": config.w_command_activity * raw["command_activity"],
                "intent": config.w_intent * raw["intent"],
                "alignment": config.w_alignment * raw["alignment"],
                "ioc": config.w_ioc * raw["ioc"],
                "risk": -config.w_risk * raw["risk"],
                "overhead": -config.w_overhead * raw["overhead"],
                "action_failure": -raw["action_failure"]}
    weighted = {k: _zero(v) for k, v in weighted.items()}
    total = _zero(sum(weighted[k] for k in WEIGHTED_TERMS))
    positive = (config.w_engagement * raw["engagement"] + config.w_command_activity * raw["novelty"]
                + config.w_intent * raw["intent"] + config.w_alignment * max(raw["alignment"], 0.0)
                + config.w_ioc * raw["ioc"])

    lo, hi = config.transition_bounds()
    if not (lo - _EPS <= total <= hi + _EPS):
        raise RewardError(f"reward {total} is outside the transition bounds [{lo}, {hi}] (defect)")
    episode_total = ledger.total + total
    positive_total = ledger.positive_total + positive
    if positive_total > config.episode_positive_max(True) + _EPS \
            or episode_total < config.episode_negative_min(ledger.decisions + 1) - _EPS:
        raise RewardError("episode reward is outside its bounds (defect)")
    checked_reward(total)

    new_ledger = replace(ledger, **changes, decisions=ledger.decisions + 1, profile=profile_after,
                         ended=evidence.end is not None, end=evidence.end, total=episode_total,
                         positive_total=positive_total)
    breakdown = RewardBreakdown(config_name=config.name, episode_id=evidence.episode_id, step=evidence.step,
                                state_id=evidence.state_id, action_id=evidence.action_id, outcome=evidence.outcome,
                                end=evidence.end, decision_phase=phase.value,
                                attacker_risk=features.behavioral_risk.value, profile_before=profile_before,
                                profile_after=profile_after, raw=MappingProxyType(raw),
                                weighted=MappingProxyType(weighted), total=total, flags=MappingProxyType(flags),
                                counts=MappingProxyType(counts), new_labels=new_labels, reasons=tuple(reasons))
    return breakdown, new_ledger


# ---- RewardSource adapter --------------------------------------------------------------------------

class IntentAwareReward:
    """The Phase 12 project reward as a Phase 11 ``RewardSource`` (D-111).

    Needs ``ctx.evidence`` (a ``RewardEvidence``) and keeps one ledger per ``episode_id``. After a
    call, ``last_breakdown`` holds that transition's breakdown. A request for an episode that has
    already ended raises ``RewardError``."""
    name = REWARD_VERSION
    is_project_reward = True

    def __init__(self, config: RewardConfig = DEFAULT_CONFIG):
        if not isinstance(config, RewardConfig):
            raise RewardError("config must be a RewardConfig")
        self.config = config
        self._ledgers: Dict[str, EpisodeLedger] = {}
        self._ended: set = set()
        self.last_breakdown: Optional[RewardBreakdown] = None

    def ledger(self, episode_id: str) -> Optional[EpisodeLedger]:
        return self._ledgers.get(episode_id)

    def episode_ended(self, episode_id: str) -> bool:
        return episode_id in self._ended

    def reward(self, ctx: TransitionContext) -> float:
        self.last_breakdown = None
        if not isinstance(ctx, TransitionContext):
            raise RewardError("reward() takes a TransitionContext")
        ev = ctx.evidence
        if ev is None:
            raise RewardError("the project reward needs evidence for every transition (D-111)")
        if not isinstance(ev, RewardEvidence):
            raise RewardError("ctx.evidence must be RewardEvidence")
        if (ctx.episode_id, ctx.step, ctx.state_id, ctx.action_id) != (ev.episode_id, ev.step, ev.state_id, ev.action_id):
            raise RewardError("the evidence does not belong to this transition")
        if ctx.terminal != (ev.end is not None) or (ctx.terminal_reason if ctx.terminal else None) != ev.end:
            raise RewardError("the evidence and the transition disagree about the episode end")
        if (ctx.next_state_id is None) != ctx.terminal:
            raise RewardError("a terminal transition has no next state, and a non-terminal one needs it")
        if ev.episode_id in self._ended:
            raise RewardError(f"episode {ev.episode_id} has already ended; nothing is paid after termination")
        ledger = self._ledgers.get(ev.episode_id) or EpisodeLedger.start(ev.episode_id, self.config)
        breakdown, new_ledger = compute_reward(ev, ledger, self.config)
        if new_ledger.ended:
            self._ended.add(ev.episode_id)
            self._ledgers.pop(ev.episode_id, None)
        else:
            self._ledgers[ev.episode_id] = new_ledger
        self.last_breakdown = breakdown
        return checked_reward(breakdown.total)
