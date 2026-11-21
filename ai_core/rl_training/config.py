"""Phase 13A (spec §6.2, D-144): the training configuration ``cdp-train-config-v1``.

A configuration is one JSON document. ``resolve_config`` validates it strictly (unknown keys are
errors), fills defaults, normalises numbers and adds derived fields; the result is the *resolved*
configuration. ``config_sha256`` is the SHA-256 of its canonical JSON **without** the ``output`` and
``logging`` sections, which only say where and how files are stored (directory, compression): the
same configuration run into two directories, compressed or not, has the same identity, run ID and
log content (AC-1). ``run_id`` is derived from that hash.

Defaults reproduce the approved baseline: alpha 0.1, gamma 0.9, constant epsilon 0.1 (D-028,
D-102), reward ``cdp-reward-v1`` configuration C0 (D-127), a zero-initialised table.

The validator knows the specification's full vocabulary. ``check_capabilities`` then refuses what
this milestone has not implemented yet, naming the milestone that adds it, so an unsupported value
is never silently ignored. ``docs/RL_TRAINING.md`` documents every field; the JSON Schema
``schemas/cdp-train-config-v1.schema.json`` describes the same document (a test checks agreement).
"""
from __future__ import annotations

import copy
import math
import re
from typing import Mapping

from ai_core.rl.actions import PROFILES, SAFE_BASELINE
from ai_core.rl.intent_reward import DEFAULT_CONFIG, REWARD_VERSION, RewardConfig

from .canonical import sha256_json
from .schedules import ALPHA_KINDS, EPSILON_KINDS
from .splits import SplitError, training_families

SCHEMA_ID = "cdp-train-config-v1"
DEFAULT_OUTPUT_ROOT = "reports/phase13a/runs"
ENVIRONMENTS = ("E0", "E1")
CATALOGUES = ("phase12-reference-v1", "cdp-personas-v1")
SUPPORT_MODELS = ("uniform-rates-v1", "cdp-support-v1")
CLASSIFICATION_MODES = ("scripted", "router-cache")
CACHE_VARIANTS = ("rules", "model")
CADENCES = ("every_snapshot", "d072_provisional")
STOPPING_RULES = ("fixed_episodes", "convergence")
SPLITS = ("train",)                      # training reads the training split only (spec §6.2)
REWARD_V2 = "cdp-reward-v2"              # 13B (D-210): named parameter sets of the unchanged cdp-reward-v1 formula
_EGRESS_EXPOSING = frozenset(PROFILES) - {SAFE_BASELINE}     # RW-1: every profile that leaves egress available


def _r2(ref: float, budget: float, w4: float, cap: float) -> RewardConfig:
    """RW-1 always on (Q4); RW-2 engagement reference; RW-3 alignment budget and weight (1e9 = uncapped); RW-4 cap."""
    al = "inf" if budget >= 1e9 else f"{budget:g}"
    return RewardConfig(name=f"R2-ref{ref:g}-al{al}-w{w4:g}-nc{cap:g}", risk_exposing_profiles=_EGRESS_EXPOSING,
                        engagement_reference_s=ref, alignment_budget=budget, w_alignment=w4, novelty_cap=cap)


REWARD_V2_CONFIGS: Mapping[str, RewardConfig] = {c.name: c for c in (
    _r2(ref, b, w, cap) for ref in (300.0, 1190.0) for b, w in ((15.0, 0.5), (30.0, 0.5), (1e9, 0.25))
    for cap in (20.0, 40.0))}
REWARD_CONFIGS: Mapping[str, RewardConfig] = {"C0": DEFAULT_CONFIG, **REWARD_V2_CONFIGS}   # 13A uses C0 (D-127)
SHIELDS = ("cdp-shield-v1",)              # 13B (D-210): RISKY -> SAFE_BASELINE, executed and deployed

# What this milestone implements. Anything else in the vocabulary is refused by check_capabilities.
IMPLEMENTED = {
    "environment": {"E0": "M1", "E1": "M3"},
    "scenario_catalogue": {"phase12-reference-v1": "M1", "cdp-personas-v1": "M2"},
    "support_model": {"uniform-rates-v1": "M1", "cdp-support-v1": "M2"},
    "classification_mode": {"scripted": "M1", "router-cache": "M3"},
    "cadence": {"every_snapshot": "M1", "d072_provisional": "M3"},
    "stopping_rule": {"fixed_episodes": "M1", "convergence": "M4"},
}
PLANNED: dict = {}

_HEX64 = re.compile(r"^[0-9a-f]{64}$")


class TrainingConfigError(ValueError):
    """The configuration is invalid, or asks for something this version does not implement."""


def reward_config_sha256(name: str) -> str:
    return sha256_json(REWARD_CONFIGS[name].to_dict())


def default_config() -> dict:
    return {
        "schema": SCHEMA_ID,
        "compat_phase12": False,
        "environment": {"id": "E0", "scenario_catalogue": "phase12-reference-v1", "jitter": None,
                        "response_model": None, "apply_delay": 0, "families": None},
        "support_model": {"id": "uniform-rates-v1", "reject_rate": 0.0, "fail_rate": 0.0, "expire_rate": 0.0},
        "classification": {"mode": "scripted", "variant": None, "cadence": "every_snapshot", "cache_sha256": None,
                           "token_table_sha256": None},
        "reward": {"version": REWARD_VERSION, "config_name": "C0", "config_sha256": None},   # hash derived
        "split": "train",
        "learning": {"gamma": 0.9, "alpha": {"kind": "constant", "value": 0.1},
                     "epsilon": {"kind": "constant", "value": 0.1}, "initial_table": "zeros", "max_steps": 50},
        "budget": {"stopping_rule": {"kind": "fixed_episodes"}, "hard_cap_episodes": None,
                   "checkpoint_interval": None},
        "seeds": {"master_seed": None, "agent_seed": None},
        "metrics": {"window_episodes": 100},
        "logging": {"compress": False, "transitions": True},
        "output": {"root": DEFAULT_OUTPUT_ROOT},
        "inputs": {"router_cache": None, "token_table": None},        # file locations only (not identity)
    }


# ---- primitive checks -------------------------------------------------------------------------------

def _err(path: str, msg: str):
    raise TrainingConfigError(f"{path}: {msg}")


def _number(v, path: str) -> float:
    if not isinstance(v, (int, float)) or isinstance(v, bool):
        _err(path, "must be a number")
    f = float(v)
    if not math.isfinite(f):
        _err(path, "must be finite")
    return f


def _unit(v, path: str, *, open_low: bool = False) -> float:
    f = _number(v, path)
    if not (0.0 < f <= 1.0 if open_low else 0.0 <= f <= 1.0):
        _err(path, "must be in (0, 1]" if open_low else "must be in [0, 1]")
    return f


def _int(v, path: str, minimum: int) -> int:
    if not isinstance(v, int) or isinstance(v, bool):
        _err(path, "must be an int")
    if v < minimum:
        _err(path, f"must be >= {minimum}")
    return v


def _choice(v, path: str, options) -> str:
    if v not in options or not isinstance(v, str):
        _err(path, f"must be one of {list(options)}")
    return v


def _bool(v, path: str) -> bool:
    if not isinstance(v, bool):
        _err(path, "must be a bool")
    return v


def _section(doc, path: str, allowed) -> dict:
    if not isinstance(doc, dict):
        _err(path, "must be an object")
    unknown = set(doc) - set(allowed)
    if unknown:
        _err(path, f"unknown keys {sorted(unknown)}")
    return doc


def _merge(defaults: dict, given: Mapping, path: str) -> dict:
    _section(given, path, defaults)
    out = copy.deepcopy(defaults)
    for k, v in given.items():
        out[k] = copy.deepcopy(v)
    return out


# ---- schedules ---------------------------------------------------------------------------------------

def _alpha(s, path: str) -> dict:
    if not isinstance(s, dict) or "kind" not in s:
        _err(path, "must be an object with a kind")
    kind = _choice(s["kind"], f"{path}.kind", ALPHA_KINDS)
    if kind == "constant":
        _section(s, path, {"kind", "value"})
        return {"kind": kind, "value": _unit(s.get("value"), f"{path}.value", open_low=True)}
    _section(s, path, {"kind", "omega"})
    return {"kind": kind, "omega": _unit(s.get("omega"), f"{path}.omega", open_low=True)}


def _epsilon(s, path: str) -> dict:
    if not isinstance(s, dict) or "kind" not in s:
        _err(path, "must be an object with a kind")
    kind = _choice(s["kind"], f"{path}.kind", EPSILON_KINDS)
    if kind == "constant":
        _section(s, path, {"kind", "value"})
        return {"kind": kind, "value": _unit(s.get("value"), f"{path}.value")}
    _section(s, path, {"kind", "start", "end", "decay_episodes"})
    start, end = _unit(s.get("start"), f"{path}.start"), _unit(s.get("end"), f"{path}.end")
    if start < end:
        _err(path, "a decay schedule needs start >= end")
    if kind == "exponential_decay" and end <= 0.0:
        _err(f"{path}.end", "must be > 0 for an exponential decay")
    return {"kind": kind, "start": start, "end": end,
            "decay_episodes": _int(s.get("decay_episodes"), f"{path}.decay_episodes", 1)}


CONVERGENCE_KEYS = {"kind", "wall_clock_cap_s", "W", "delta", "span_fraction", "budget_factor", "n_min", "k_min",
                    "coverage_target", "level", "reachable_states", "validation", "safety"}


def _convergence_rule(rule, path: str) -> dict:
    """``cdp-convergence-v1`` parameters (spec §11.3-11.5; values proposed, frozen at G3)."""
    _section(rule, path, CONVERGENCE_KEYS | {"stop_on_convergence"})
    missing = CONVERGENCE_KEYS - set(rule)
    if missing:
        _err(path, f"the convergence rule needs {sorted(missing)}")
    reach = rule["reachable_states"]
    if not isinstance(reach, list) or not reach or len(set(reach)) != len(reach) or any(
            not isinstance(x, int) or isinstance(x, bool) or not 0 <= x < 144 for x in reach):
        _err(f"{path}.reachable_states", "must be a non-empty list of distinct state IDs 0..143")
    val = rule["validation"]
    _section(val, f"{path}.validation", {"per_family", "eval_seed", "bootstrap", "nim"})
    nim = val.get("nim")
    if not isinstance(nim, dict) or set(nim) != {"kind", "value"} or nim["kind"] not in ("fraction_of_rb2", "absolute"):
        _err(f"{path}.validation.nim", "must be {kind: fraction_of_rb2|absolute, value}")
    saf = rule["safety"]
    _section(saf, f"{path}.safety", {"ear_margin", "raf_margin"})
    out = {"kind": "convergence", "wall_clock_cap_s": _int(rule["wall_clock_cap_s"], f"{path}.wall_clock_cap_s", 1),
           "W": _int(rule["W"], f"{path}.W", 3), "delta": _number(rule["delta"], f"{path}.delta"),
           "span_fraction": _unit(rule["span_fraction"], f"{path}.span_fraction"),
           "budget_factor": _number(rule["budget_factor"], f"{path}.budget_factor"),
           "n_min": _int(rule["n_min"], f"{path}.n_min", 1), "k_min": _int(rule["k_min"], f"{path}.k_min", 1),
           "coverage_target": _unit(rule["coverage_target"], f"{path}.coverage_target", open_low=True),
           "level": _unit(rule["level"], f"{path}.level", open_low=True), "reachable_states": sorted(reach),
           "validation": {"per_family": _int(val["per_family"], f"{path}.validation.per_family", 2),
                          "eval_seed": _int(val["eval_seed"], f"{path}.validation.eval_seed", 0),
                          "bootstrap": _int(val["bootstrap"], f"{path}.validation.bootstrap", 100),
                          "nim": {"kind": nim["kind"], "value": _number(nim["value"], f"{path}.validation.nim.value")}},
           "safety": {"ear_margin": _number(saf["ear_margin"], f"{path}.safety.ear_margin"),
                      "raf_margin": _number(saf["raf_margin"], f"{path}.safety.raf_margin")}}
    if "stop_on_convergence" in rule:            # D-205: final runs monitor to the budget; absent = stop (unchanged)
        if not isinstance(rule["stop_on_convergence"], bool):
            _err(f"{path}.stop_on_convergence", "must be true or false")
        out["stop_on_convergence"] = rule["stop_on_convergence"]
    if out["delta"] <= 0 or out["budget_factor"] < 1 or out["validation"]["nim"]["value"] < 0 or \
            out["safety"]["ear_margin"] < 0 or out["safety"]["raf_margin"] < 0:
        _err(path, "delta > 0, budget_factor >= 1, and NIM and the safety margins >= 0 are required")
    return out


# ---- resolution ----------------------------------------------------------------------------------------

def resolve_config(doc: Mapping) -> dict:  # noqa: C901 - one block per section
    """Validate ``doc`` and return the resolved configuration (a new dict)."""
    d = default_config()
    _section(doc, "config", d)
    if doc.get("schema") != SCHEMA_ID:
        _err("schema", f"must be {SCHEMA_ID!r}")
    r = {"schema": SCHEMA_ID, "compat_phase12": _bool(doc.get("compat_phase12", False), "compat_phase12")}

    env = _merge(d["environment"], doc.get("environment", {}), "environment")
    catalogue = _choice(env["scenario_catalogue"], "environment.scenario_catalogue", CATALOGUES)
    if catalogue == "phase12-reference-v1":
        jitter = _number(0.2 if env["jitter"] is None else env["jitter"], "environment.jitter")
        if not 0.0 <= jitter < 1.0:
            _err("environment.jitter", "must be in [0, 1)")
        if env["families"] is not None:
            _err("environment.families", "applies only to the cdp-personas-v1 catalogue")
        families = None
    else:
        if env["jitter"] is not None:
            _err("environment.jitter", "persona timing is part of each generated script; jitter must be null")
        jitter = None
        if env["families"] is not None and (not isinstance(env["families"], list) or not env["families"]
                                            or len(set(env["families"])) != len(env["families"])):
            _err("environment.families", "must be null or a non-empty list of distinct family IDs")
        try:
            families = None if env["families"] is None else list(training_families(env["families"]))
        except SplitError as e:
            _err("environment.families", str(e))
    delay = _int(env["apply_delay"], "environment.apply_delay", 0)
    if catalogue == "phase12-reference-v1" and delay != 0:
        _err("environment.apply_delay", "must be 0 for the phase12-reference-v1 catalogue")
    env_id = _choice(env["id"], "environment.id", ENVIRONMENTS)
    r["environment"] = {"id": env_id, "scenario_catalogue": catalogue, "jitter": jitter,
                        "response_model": _response_model(env["response_model"], env_id, catalogue, delay),
                        "apply_delay": delay, "families": families}

    sup = _merge(d["support_model"], doc.get("support_model", {}), "support_model")
    r["support_model"] = {"id": _choice(sup["id"], "support_model.id", SUPPORT_MODELS),
                          "reject_rate": _unit(sup["reject_rate"], "support_model.reject_rate"),
                          "fail_rate": _unit(sup["fail_rate"], "support_model.fail_rate"),
                          "expire_rate": _unit(sup["expire_rate"], "support_model.expire_rate")}
    if r["support_model"]["id"] == "uniform-rates-v1":
        if r["support_model"]["reject_rate"] + r["support_model"]["fail_rate"] > 1.0:
            _err("support_model", "reject_rate + fail_rate must not exceed 1")
        if r["support_model"]["expire_rate"] != 0.0:
            _err("support_model.expire_rate", "applies only to cdp-support-v1")
    elif r["support_model"]["reject_rate"] != 0.0:
        _err("support_model.reject_rate", "cdp-support-v1 rejects exactly B-F (D-137); reject_rate must be 0")

    cls = _merge(d["classification"], doc.get("classification", {}), "classification")
    mode = _choice(cls["mode"], "classification.mode", CLASSIFICATION_MODES)
    r["classification"] = {"mode": mode, "variant": cls["variant"],
                           "cadence": _choice(cls["cadence"], "classification.cadence", CADENCES),
                           "cache_sha256": cls["cache_sha256"], "token_table_sha256": cls["token_table_sha256"]}
    if r["classification"]["cadence"] == "d072_provisional":
        if not isinstance(cls["token_table_sha256"], str) or not _HEX64.match(cls["token_table_sha256"]):
            _err("classification.token_table_sha256", "the d072_provisional cadence needs the token table's SHA-256 "
                 "(D-154)")
    elif cls["token_table_sha256"] is not None:
        _err("classification.token_table_sha256", "only for the d072_provisional cadence")
    if mode == "scripted":
        if cls["variant"] is not None or cls["cache_sha256"] is not None:
            _err("classification", "scripted mode has no cache variant or cache hash")
    else:
        _choice(cls["variant"], "classification.variant", CACHE_VARIANTS)
        if not isinstance(cls["cache_sha256"], str) or not _HEX64.match(cls["cache_sha256"]):
            _err("classification.cache_sha256", "must be a lowercase 64-hex SHA-256")

    rew = _merge(d["reward"], doc.get("reward", {}), "reward")
    if rew["version"] not in (REWARD_VERSION, REWARD_V2):
        _err("reward.version", f"must be {REWARD_VERSION!r} (D-111) or {REWARD_V2!r} (13B, D-210)")
    name = _choice(rew["config_name"], "reward.config_name", tuple(REWARD_CONFIGS))
    if (name in REWARD_V2_CONFIGS) != (rew["version"] == REWARD_V2):
        _err("reward.version", f"{REWARD_V2!r} goes with the R2-* parameter sets only, {REWARD_VERSION!r} with C0")
    expected = reward_config_sha256(name)
    if rew.get("config_sha256") not in (None, expected):
        _err("reward.config_sha256", f"does not match RewardConfig {name} ({expected})")
    r["reward"] = {"version": rew["version"], "config_name": name, "config_sha256": expected}

    r["split"] = _choice(doc.get("split", "train"), "split", SPLITS)

    lrn_doc = dict(doc.get("learning", {}))
    shield = lrn_doc.pop("shield", None)       # 13B (D-210): optional; absent keeps 13A's resolved configuration
    lrn = _merge(d["learning"], lrn_doc, "learning")
    if lrn["initial_table"] != "zeros":
        _err("learning.initial_table", "must be 'zeros' (D-102; no optimistic initialisation)")
    r["learning"] = {"gamma": _unit(lrn["gamma"], "learning.gamma"), "alpha": _alpha(lrn["alpha"], "learning.alpha"),
                     "epsilon": _epsilon(lrn["epsilon"], "learning.epsilon"), "initial_table": "zeros",
                     "max_steps": _int(lrn["max_steps"], "learning.max_steps", 1)}
    if shield is not None:
        r["learning"]["shield"] = _choice(shield, "learning.shield", SHIELDS)

    bud = _merge(d["budget"], doc.get("budget", {}), "budget")
    rule = bud["stopping_rule"]
    if not isinstance(rule, dict) or "kind" not in rule:
        _err("budget.stopping_rule", "must be an object with a kind")
    kind = _choice(rule["kind"], "budget.stopping_rule.kind", STOPPING_RULES)
    cap = _int(bud["hard_cap_episodes"], "budget.hard_cap_episodes", 1)
    interval = bud["checkpoint_interval"]
    if interval is not None:
        _int(interval, "budget.checkpoint_interval", 1)
        if interval > cap:
            _err("budget.checkpoint_interval", "must not exceed hard_cap_episodes")
    if kind == "fixed_episodes":
        if set(rule) != {"kind"}:
            _err("budget.stopping_rule", "fixed_episodes takes no parameters")
        resolved_rule = {"kind": kind}
    else:
        resolved_rule = _convergence_rule(rule, "budget.stopping_rule")
        if interval is None:
            _err("budget.checkpoint_interval", "the convergence rule is evaluated at checkpoints; set an interval")
    r["budget"] = {"stopping_rule": resolved_rule, "hard_cap_episodes": cap, "checkpoint_interval": interval}

    seeds = _merge(d["seeds"], doc.get("seeds", {}), "seeds")
    master = _int(seeds["master_seed"], "seeds.master_seed", 0)
    agent = master if seeds["agent_seed"] is None else _int(seeds["agent_seed"], "seeds.agent_seed", 0)
    r["seeds"] = {"master_seed": master, "agent_seed": agent}

    met = _merge(d["metrics"], doc.get("metrics", {}), "metrics")
    r["metrics"] = {"window_episodes": _int(met["window_episodes"], "metrics.window_episodes", 1)}

    log = _merge(d["logging"], doc.get("logging", {}), "logging")
    r["logging"] = {"compress": _bool(log["compress"], "logging.compress"),
                    "transitions": _bool(log["transitions"], "logging.transitions")}

    out = _merge(d["output"], doc.get("output", {}), "output")
    root = out["root"]
    if not isinstance(root, str) or not root or ".." in root.replace("\\", "/").split("/"):
        _err("output.root", "must be a non-empty path without '..'")
    r["output"] = {"root": root}

    inp = _merge(d["inputs"], doc.get("inputs", {}), "inputs")
    for k in ("router_cache", "token_table"):
        if inp[k] is not None and (not isinstance(inp[k], str) or not inp[k]):
            _err(f"inputs.{k}", "must be null or a path")
    if mode == "router-cache" and inp["router_cache"] is None:
        _err("inputs.router_cache", "router-cache mode needs the cache file's location")
    if r["classification"]["cadence"] == "d072_provisional" and inp["token_table"] is None:
        _err("inputs.token_table", "the d072_provisional cadence needs the token table's location")
    r["inputs"] = {"router_cache": inp["router_cache"], "token_table": inp["token_table"]}

    if r["compat_phase12"]:
        _check_compat(r)
    return r


def _response_model(rm, env_id: str, catalogue: str, delay: int):
    from . import response_model as RM
    if env_id != "E1":
        if rm is not None:
            _err("environment.response_model", "only the closed-loop environment E1 has a response model")
        return None
    if catalogue != "cdp-personas-v1":
        _err("environment.scenario_catalogue", "E1 runs the cdp-personas-v1 catalogue")
    if not isinstance(rm, dict):
        _err("environment.response_model", "E1 needs a response model object")
    _section(rm, "environment.response_model", {"version", "regime", "h_point", "catalogue_sha256"})
    if rm.get("version") != RM.CATALOGUE_ID:
        _err("environment.response_model.version", f"must be {RM.CATALOGUE_ID!r}")
    regime = _choice(rm.get("regime"), "environment.response_model.regime", RM.REGIMES)
    point = rm.get("h_point") or {}
    if not isinstance(point, dict) or "HD-06" in point:
        _err("environment.response_model.h_point", "an object of H parameters; d (HD-06) is environment.apply_delay")
    try:
        resolved = RM.resolve_point(regime, point)
    except RM.ResponseModelError as e:
        _err("environment.response_model.h_point", str(e))
    resolved.pop("HD-06", None)
    if delay not in RM.H_PARAMS["HD-06"]["levels"]:
        _err("environment.apply_delay", f"E1 delay must be one of {RM.H_PARAMS['HD-06']['levels']} (HD-06)")
    sha = RM.catalogue_sha256()
    if rm.get("catalogue_sha256") not in (None, sha):
        _err("environment.response_model.catalogue_sha256", f"does not match {RM.CATALOGUE_ID} ({sha})")
    return {"version": RM.CATALOGUE_ID, "regime": regime, "h_point": resolved, "catalogue_sha256": sha}


def _check_compat(r: dict) -> None:
    """Compatibility mode reproduces the approved Phase 12 run exactly (spec §6.8)."""
    problems = []
    if (r["environment"]["id"], r["environment"]["scenario_catalogue"]) != ("E0", "phase12-reference-v1"):
        problems.append("environment must be E0 with the phase12-reference-v1 catalogue")
    if r["environment"]["apply_delay"] != 0 or r["support_model"]["expire_rate"] != 0.0:
        problems.append("apply_delay and expire_rate must be 0")
    if r["support_model"]["id"] != "uniform-rates-v1":
        problems.append("support_model must be uniform-rates-v1 (Phase 12 semantics; B-F applied)")
    if (r["classification"]["mode"], r["classification"]["cadence"]) != ("scripted", "every_snapshot"):
        problems.append("classification must be scripted, every_snapshot")
    if r["learning"]["alpha"]["kind"] != "constant" or r["learning"]["epsilon"]["kind"] != "constant":
        problems.append("alpha and epsilon must be constant")
    if r["budget"]["stopping_rule"]["kind"] != "fixed_episodes" or r["budget"]["checkpoint_interval"] is not None:
        problems.append("compat runs are one segment: fixed_episodes and no checkpoint_interval")
    if r["seeds"]["agent_seed"] != r["seeds"]["master_seed"]:
        problems.append("the agent seed must equal the master seed (Phase 12 seeded both from one seed)")
    if problems:
        raise TrainingConfigError("compat_phase12: " + "; ".join(problems))


def check_capabilities(r: dict) -> None:
    """Refuse configuration values that later milestones implement."""
    checks = (("environment", r["environment"]["id"]), ("scenario_catalogue", r["environment"]["scenario_catalogue"]),
              ("support_model", r["support_model"]["id"]), ("classification_mode", r["classification"]["mode"]),
              ("cadence", r["classification"]["cadence"]), ("stopping_rule", r["budget"]["stopping_rule"]["kind"]))
    for field, value in checks:
        if value not in IMPLEMENTED[field]:
            raise TrainingConfigError(f"{field} {value!r} is not implemented yet (planned for {PLANNED.get(value, '?')})")


IDENTITY_EXCLUDED = ("output", "logging", "inputs")   # storage only: file locations and compression (hashes stay)


def identity_view(r: Mapping) -> dict:
    """The part of the resolved configuration that identifies a run (everything but storage settings)."""
    return {k: v for k, v in r.items() if k not in IDENTITY_EXCLUDED}


def config_sha256(r: Mapping) -> str:
    return sha256_json(identity_view(r))


def run_id_for(r: Mapping) -> str:
    return "run-" + config_sha256(r)[:16]


def final_bundle_eligibility(r: Mapping) -> list:
    """Reasons this configuration can never produce the final bundle (empty list = no config-level reason).
    Tree cleanliness and approvals are checked separately (spec §6.6, §12.6)."""
    reasons = []
    if r["compat_phase12"]:
        reasons.append("compatibility run")
    if r["environment"]["id"] != "E1":
        reasons.append("final policies are trained in E1 (spec §11.6)")
    if r["support_model"]["id"] != "cdp-support-v1":
        reasons.append("support model is not cdp-support-v1 (D-137)")
    if r["environment"]["scenario_catalogue"] != "cdp-personas-v1":
        reasons.append("scenario catalogue is not cdp-personas-v1 (D-141)")
    if r["classification"]["mode"] != "router-cache":
        reasons.append("classification is not the router cache (D-148)")
    if r["budget"]["stopping_rule"]["kind"] != "convergence":
        reasons.append("fixed episode count: development only (spec §11.3)")
    return reasons
