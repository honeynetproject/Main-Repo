"""Phase 13A (D-138, D-139, spec §7.4): the synthetic attacker-response catalogue ``cdp-response-v1``.

**Every E1 result is performance under these declared assumptions, never evidence of real-world attacker
behaviour.** No reaction rule here is empirically validated (V7); the catalogue is reviewed independently and
approved by the owner at gate G2 (V8) before any final run, and is hashed into every manifest.

Categories (spec §7.2): **E** empirically supported (our own system's measured behaviour), **S** synthetic
assumption (a modelled reaction with a stated rationale), **H** hypothetical dynamics (a parameter explored
over a sensitivity range, no value claimed true).

**Circularity guard (V3; spec §7.4 item 3 as amended at G2, A2).** Besides the run's fixed catalogue configuration
(regime, H point), ``react`` receives exactly four per-step inputs: the persona's own command, that command's
response class, the persona's own state, and a chooser whose only method draws from the dedicated per-step
``reaction`` stream (which also supplies the reaction delays and nothing else). It never receives the reward,
the alignment table, the risk or overhead sets, state features, the action ID, the controller outcome or a
result code; this module imports none of them (a source scan enforces it). Two decisions that leave the
effective profile and pending change identical therefore produce identical persona behaviour.

Design rules of the catalogue (all S, stated for review):
* each reaction rule fires at most once per session, except SA-01, which fires once per further downloader
  (at most HD-01 times);
* reaction content is deterministic given the decision to react (next downloader in the persona's own list;
  the first n commands of the persona's own exploration list), so every reachable text can be enumerated
  for the router cache; only *whether* a probabilistic rule fires comes from the reaction stream;
* reactions take effect within the same step (the persona issues them before the next snapshot), so the
  snapshot after a decision can depend on that decision;
* an abort closes the session (a ``cowrie.session.closed``-equivalent end, reward terminal ``session_closed``).
"""
from __future__ import annotations

import itertools
import random
from dataclasses import dataclass, replace
from typing import Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from .canonical import sha256_json
from .mechanical import EGRESS_NAMES, EGRESS_NOT_FOUND, TEMPLATE, command_name, segments
from .personas import DISCOVERY, DOWNLOADERS, FAMILIES, fetch_command

CATALOGUE_ID = "cdp-response-v1"
REGIMES = ("R0", "R-", "R+")
HUMAN_FAMILIES = frozenset({"F4", "F5", "F7", "F10"})
BOT_FAMILIES = frozenset(FAMILIES) - HUMAN_FAMILIES
TEMPLATE_REACTIVE = frozenset({"F4", "F7", "F10"})        # humans whose scripts issue template commands
EXPLORATION_LIST_LEN = 4
REACTION_DELAY_S = {"bot": (0.5, 2.0), "human": (5.0, 30.0)}

E_ENTRIES = (
    {"id": "E-01", "category": "E", "statement": "SAFE_BASELINE answers the 15 registered egress names with "
     "'command not found' (class egress_not_found)", "source": "D-130; Phase 13 lab B1-B6"},
    {"id": "E-02", "category": "E", "statement": "PROFILE_G answers uptime, w, last, dmesg, lscpu and nproc (bare "
     "name or registered path) with static templates (class template)", "source": "D-130; Phase 13 lab L3.G"},
    {"id": "E-03", "category": "E", "statement": "PROFILE_A is stock Cowrie 3.1.5 (class stock); egress commands "
     "run their stock simulation under PROFILE_A and PROFILE_G", "source": "D-130; Phase 13 lab L3.0"},
    {"id": "E-04", "category": "E", "statement": "Cowrie closes a session after 180 s without input or 1,200 s "
     "after login; generated personas keep gaps <= 175 s and end by 1,190 s", "source": "D-135; lab L5"},
    {"id": "E-05", "category": "E", "statement": "Controller outcomes follow cdp-support-v1 (B-F rejected "
     "profile_unsupported; profile preserved)", "source": "D-130, D-122, D-131"},
)

S_RULES = (
    {"id": "SA-01", "category": "S", "regimes": ["R+"], "families": ["F2", "F3", "F9", "F10"],
     "trigger": "egress_not_found on the persona's fetch command",
     "effect": "issue the next downloader in the persona's own list (same payload) immediately; up to HD-01 "
               "further downloaders; a successful fetch continues the script",
     "rationale": "dropper scripts commonly carry a downloader fallback list (spec §10.1 F2)"},
    {"id": "SA-02", "category": "S", "regimes": ["R-"], "families": ["F2", "F3", "F9", "F10"],
     "trigger": "egress_not_found on the persona's fetch command",
     "effect": "with probability HD-02 abort the session; otherwise skip the remaining payload commands and "
               "continue to exit",
     "rationale": "a failed download suggests a hostile or fake environment; the attacker leaves or shortens"},
    {"id": "SA-03", "category": "S", "regimes": ["R+"], "families": ["F2", "F3", "F9", "F10"],
     "trigger": "every downloader allowed by HD-01 returned egress_not_found",
     "effect": "skip the remaining payload commands, then issue the first HD-03 commands of the persona's "
               "exploration list before continuing",
     "rationale": "an attacker who cannot deliver a payload may look around instead"},
    {"id": "SA-04", "category": "S", "regimes": ["R-"], "families": ["F4", "F7", "F10"],
     "trigger": "template on one of the persona's commands",
     "effect": "with probability HD-04 abort the session; otherwise continue unchanged",
     "rationale": "a human may recognise canned output as a honeypot tell"},
    {"id": "SA-05", "category": "S", "regimes": ["R+"], "families": ["F4", "F7", "F10"],
     "trigger": "template on one of the persona's commands",
     "effect": "with probability HD-05 issue the first HD-03 commands of the persona's exploration list "
               "immediately",
     "rationale": "plausible system detail may invite a human to explore further"},
    {"id": "SA-06", "category": "S", "regimes": ["R0", "R-", "R+"], "families": sorted(BOT_FAMILIES),
     "trigger": "template on one of the persona's commands", "effect": "none (the bot ignores command output)",
     "rationale": "automated scripts rarely parse command output (spec §7.2 example)"},
)

H_PARAMS: Mapping[str, dict] = {
    "HD-01": {"name": "fallback_depth", "levels": [1, 2, 3], "default": 2, "regimes": ["R+"],
              "meaning": "further downloaders tried after a suppressed fetch (SA-01)"},
    "HD-02": {"name": "p_abort_on_failure", "levels": [0.5, 0.8, 1.0], "default": 0.8, "regimes": ["R-"],
              "meaning": "probability a dropper aborts after a suppressed fetch (SA-02)"},
    "HD-03": {"name": "n_explore", "levels": [0, 2, 4], "default": 2, "regimes": ["R+"],
              "meaning": "exploration commands issued by SA-03 and SA-05"},
    "HD-04": {"name": "p_abort_on_template", "levels": [0.1, 0.3, 0.6], "default": 0.3, "regimes": ["R-"],
              "meaning": "probability a human aborts after a template response (SA-04)"},
    "HD-05": {"name": "p_explore_on_template", "levels": [0.3, 0.6, 0.9], "default": 0.6, "regimes": ["R+"],
              "meaning": "probability a human explores after a template response (SA-05)"},
    "HD-06": {"name": "apply_delay", "levels": [0, 1, 2], "default": 0, "regimes": list(REGIMES),
              "meaning": "commands executed under the old profile after an applied change (cdp-apply-timing-v1; "
                         "environment.apply_delay)"},
}
RULES_BY_REGIME = {r: tuple(x["id"] for x in S_RULES if r in x["regimes"]) for r in REGIMES}


class ResponseModelError(ValueError):
    pass


def params_for(regime: str) -> Tuple[str, ...]:
    return tuple(k for k, v in H_PARAMS.items() if regime in v["regimes"])


def default_point(regime: str) -> Dict[str, object]:
    return {k: H_PARAMS[k]["default"] for k in params_for(regime)}


def grid(regime: Optional[str] = None) -> List[dict]:
    """The full factorial of every active H parameter's levels, per regime (parameters a regime does not use
    are not varied there, so equivalent points are not duplicated)."""
    out = []
    for r in ([regime] if regime else REGIMES):
        keys = params_for(r)
        for combo in itertools.product(*(H_PARAMS[k]["levels"] for k in keys)):
            out.append({"regime": r, "point": dict(zip(keys, combo))})
    return out


def resolve_point(regime: str, point: Optional[Mapping]) -> Dict[str, object]:
    if regime not in REGIMES:
        raise ResponseModelError(f"regime must be one of {REGIMES}")
    p = default_point(regime)
    for k, v in dict(point or {}).items():
        if k not in p:
            raise ResponseModelError(f"{k} is not an H parameter of regime {regime}")
        if v not in H_PARAMS[k]["levels"]:
            raise ResponseModelError(f"{k} must be one of {H_PARAMS[k]['levels']}")
        p[k] = v
    return p


def catalogue_description() -> dict:
    return {"id": CATALOGUE_ID, "regimes": {"R0": "neutral: no reaction; reproduces E0 (V2); negative control",
                                            "R-": "adverse: failures and templates shorten or abort sessions",
                                            "R+": "favourable: retries, alternatives and further exploration"},
            "e_entries": list(E_ENTRIES), "s_rules": list(S_RULES), "h_params": dict(H_PARAMS),
            "rules_by_regime": {k: list(v) for k, v in RULES_BY_REGIME.items()},
            "design": {"fires_at_most_once_per_session": "every rule except SA-01 (at most HD-01 times)", "reactions_within_step": True,
                       "deterministic_reaction_content": True, "exploration_list_len": EXPLORATION_LIST_LEN,
                       "reaction_delay_s": REACTION_DELAY_S, "human_families": sorted(HUMAN_FAMILIES),
                       "abort_is_session_close": True},
            "circularity_guard": "react() receives only the persona's own command, its response class, the persona's "
                                 "own state and a reaction-stream draw",
            "ac3": {"tuples": list(AC3_TUPLES), "identity_controls": list(AC3_IDENTITY_CONTROLS),
                    "calibration_controls": list(AC3_CALIBRATION_CONTROLS), "instance_source": AC3_INSTANCE_SOURCE,
                    "descriptor": AC3_DESCRIPTOR, "contexts": AC3_CONTEXTS}}


def catalogue_sha256() -> str:
    return sha256_json(catalogue_description())


# ---- persona state and the reaction function ---------------------------------------------------------------

def exploration_list(family: str, seed: int, already: Sequence[str]) -> Tuple[str, ...]:
    rng = random.Random(f"{CATALOGUE_ID}:explore:{family}:{seed}")
    pool = [c for c in DISCOVERY if c not in set(already)]
    return tuple(rng.sample(pool, min(EXPLORATION_LIST_LEN, len(pool))))


@dataclass(frozen=True)
class PersonaState:
    family: str
    downloaders: Tuple[str, ...] = ()       # the persona's own fallback order
    payload: Optional[str] = None
    exploration: Tuple[str, ...] = ()
    fired: frozenset = frozenset()
    attempts: int = 0                       # fallback attempts made (SA-01)
    skipping_payload: bool = False

    @property
    def human(self) -> bool:
        return self.family in HUMAN_FAMILIES

    def is_fetch(self, command: str) -> bool:
        return bool(self.payload) and command_name(segments(command)[0]) in EGRESS_NAMES and self.payload in command

    def is_payload(self, command: str) -> bool:
        return bool(self.payload) and self.payload in command and not self.is_fetch(command)


def initial_state(family: str, seed: int, branches: Mapping, script_commands: Sequence[str]) -> PersonaState:
    own = list(branches.get("downloaders", []))
    order = tuple(own + [d for d in DOWNLOADERS if d not in own]) if own else ()
    return PersonaState(family, order, branches.get("payload"), exploration_list(family, seed, script_commands))


@dataclass(frozen=True)
class Reaction:
    append: Tuple[str, ...] = ()
    abort: bool = False
    skip_payload: bool = False
    fired: Tuple[str, ...] = ()


class Chooser:
    """Live choices: a probabilistic rule fires when the step's reaction draw is below its probability."""

    def __init__(self, draw: Callable[[], float]):
        self._draw = draw

    def fires(self, rule_id: str, p: float) -> bool:
        return self._draw() < p


def react(regime: str, point: Mapping, state: PersonaState, command: str, response_class: str,
          chooser: Chooser) -> Tuple[Reaction, PersonaState]:
    """The persona's reaction to the response class of one of its own commands."""
    rules = RULES_BY_REGIME[regime]
    if response_class == EGRESS_NOT_FOUND and state.is_fetch(command) and state.downloaders:
        if "SA-01" in rules:
            if state.attempts < point["HD-01"]:
                nxt = state.downloaders[state.attempts + 1] if state.attempts + 1 < len(state.downloaders) else None
                if nxt is not None:
                    st = _fire(state, "SA-01", attempts=state.attempts + 1)
                    return Reaction(append=(fetch_command(nxt, state.payload),), fired=("SA-01",)), st
            if "SA-03" not in state.fired:
                st = _fire(state, "SA-03", skipping_payload=True)
                return Reaction(append=state.exploration[:point["HD-03"]], skip_payload=True, fired=("SA-03",)), st
        if "SA-02" in rules and "SA-02" not in state.fired:
            st = _fire(state, "SA-02", skipping_payload=True)
            if chooser.fires("SA-02", point["HD-02"]):
                return Reaction(abort=True, fired=("SA-02",)), st
            return Reaction(skip_payload=True, fired=("SA-02",)), st
        return Reaction(), state
    if response_class == TEMPLATE and state.family in TEMPLATE_REACTIVE:
        if "SA-04" in rules and "SA-04" not in state.fired:
            st = _fire(state, "SA-04")
            return (Reaction(abort=True, fired=("SA-04",)), st) if chooser.fires("SA-04", point["HD-04"]) \
                else (Reaction(fired=("SA-04",)), st)
        if "SA-05" in rules and "SA-05" not in state.fired:
            st = _fire(state, "SA-05")
            if chooser.fires("SA-05", point["HD-05"]):
                return Reaction(append=state.exploration[:point["HD-03"]], fired=("SA-05",)), st
            return Reaction(fired=("SA-05",)), st
    return Reaction(), state


def _fire(state: PersonaState, rule_id: str, **changes) -> PersonaState:
    return replace(state, fired=state.fired | {rule_id}, **changes)


# ---- AC-3 pre-registered trigger tuples and controls (spec §17.1) -------------------------------------------
# Context "before_fetch": the decision just before the step with the persona's fetch command; "before_first_template":
# just before the first step with a template command. a1 and a2 leave different profiles in effect for the next
# step's commands, so the mechanical layer predicts different response classes there.
AC3_TUPLES = tuple(
    {"id": f"AC3-{fam}-{reg}", "family": fam, "regime": reg, "a1": a1, "a2": a2, "context": ctx}
    for fam, a1, a2, ctx in (("F2", 1, 2, "before_fetch"), ("F3", 1, 2, "before_fetch"), ("F9", 1, 2, "before_fetch"),
                             ("F10", 1, 2, "before_fetch"), ("F4", 8, 2, "before_first_template"),
                             ("F7", 8, 2, "before_first_template"))
    for reg in ("R-", "R+"))
# Exact-identity controls: TV must be 0 exactly (not a statistical test).
AC3_IDENTITY_CONTROLS = tuple(
    [{"id": f"ID-R0-{t['family']}", "family": t["family"], "regime": "R0", "a1": t["a1"], "a2": t["a2"],
      "context": t["context"], "kind": "R0 tuple"} for t in AC3_TUPLES if t["regime"] == "R-"]
    + [{"id": f"ID-{fam}-{reg}-noop-vs-{a}", "family": fam, "regime": reg, "a1": 0, "a2": a, "context": ctx,
        "kind": "same effective profile" if a == 2 else "B-F rejected"}
       for fam, ctx in (("F2", "before_fetch"), ("F4", "before_first_template")) for reg in ("R-", "R+")
       for a in (2, 5)])
# Statistical calibration controls (owner decision D-159): the same action in both arms in a stochastic regime,
# independent random numbers per arm; H0 true by construction; rejections must stay within Binomial(K_nc, 0.05)'s
# 95th percentile, and every control must be informative (at least one differing pair). Under the descriptor of
# D-158 (closing next snapshot shown as session_closed) every stochastic context qualifies: droppers in R- (SA-02
# abort or skip), F4 and F7 in R- (SA-04 abort) and in R+ (SA-05 exploration). Droppers in R+ have no stochastic
# rule; F3 and F10 are held out of S_val. The six contexts are cycled to K_nc = 20.
_NC_CONTEXTS = (("F2", "R-", 1, "before_fetch"), ("F9", "R-", 1, "before_fetch"),
                ("F4", "R-", 8, "before_first_template"), ("F4", "R+", 8, "before_first_template"),
                ("F7", "R-", 8, "before_first_template"), ("F7", "R+", 8, "before_first_template"))
AC3_CALIBRATION_CONTROLS = tuple(
    {"id": f"NC-{i:02d}", "family": _NC_CONTEXTS[i % 6][0], "regime": _NC_CONTEXTS[i % 6][1],
     "a1": _NC_CONTEXTS[i % 6][2], "a2": _NC_CONTEXTS[i % 6][2], "context": _NC_CONTEXTS[i % 6][3]}
    for i in range(20))
AC3_INSTANCE_SOURCE = ("validation generator S_val for validation families; held-out families F3 and F10 are never "
                       "in S_val, so their tuples draw from the dedicated domain 'cdp-13a-ac3-heldout-v1' (D-156)")
AC3_DESCRIPTOR = ("X = (next state ID, or 'session_closed' when the next snapshot closes the session (persona abort, "
                  "script end or D-135 limit), or the terminal reason when the episode ends at the decision; commands "
                  "added binned {0, 1, 2, >=3}; reaction branch = sorted IDs of the rules that fired, or 'none') (D-158)")
AC3_CONTEXTS = {"before_fetch": "the decision just before the first step with index >= 1 that contains the persona's "
                                "fetch command (a registered downloader carrying its payload)",
                "before_first_template": "the decision just before the first step with index >= 1 that contains a "
                                         "template command",
                "reference_policy": "No-op until the context; a1 and a2 at the context with common random numbers",
                "sampling": "instances in index order until n reach the context, at most 2n drawn; skips counted "
                            "and reported (D-157)"}
