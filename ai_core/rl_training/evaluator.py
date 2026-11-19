"""Phase 13A (spec §12.1, §12.3, §13.2): the frozen evaluator.

* A separate evaluation loop that **never calls** ``agent.update`` (it holds no agent). Any Q-table passed
  in ``frozen_tables`` is hashed (``table_sha256``) before and after; a change raises.
* It evaluates deployed decision functions: a policy table (``policies.TablePolicy``) or a baseline; never
  the raw Q-table with random tie-breaking.
* Paired design: every policy runs on the same episodes (``PersonaEnvironment`` over one instance list),
  with the same support model, apply delay, classification mode and evaluation seed, so outcome and
  random-policy draws are common random numbers (spec §6.4, §12.5.1). Epsilon is 0 by construction.

Per policy it reports the primary return, reward components, engagement outcomes and the safety and
compatibility metrics of spec §12.3/§13.2 (EAR with its time-weighted and command-level variants, RAF,
reward after a safety trigger, fallback failures, unsupported deployed actions, rejection rate, fallback
usage). Statistics with confidence intervals are milestone M4/M6 work; this module produces the paired
per-episode results they need.
"""
from __future__ import annotations

import math
from collections import Counter, defaultdict
from typing import Mapping, Optional, Sequence

from ai_core.rl.actions import SAFE_BASELINE
from ai_core.rl.intent_reward import DEFAULT_CONFIG, END_SAFETY_GUARD, END_SESSION_CLOSED, OUTCOME_REJECTED
from ai_core.rl.store import table_sha256

from .environments import PersonaEnvironment
from .risk_metrics import aggregate, decision_flags
from .stepping import EpisodeRun
from .support import UNSUPPORTED_ACTIONS

EVALUATOR_VERSION = "cdp-frozen-eval-v1"
POSITIVE_TERMS = ("engagement", "intent", "ioc")


class FrozenTableChanged(RuntimeError):
    pass


def _entropy(counts) -> float:
    n = sum(counts)
    return -sum(c / n * math.log2(c / n) for c in counts if c) if n else 0.0


def run_episode(env, index: int, policy, support, reward_config) -> dict:
    run = EpisodeRun(env, index, support, reward_config)
    decisions, actions, total, comps = [], Counter(), 0.0, Counter()
    after_trigger, trigger_positive, rejected = 0.0, None, 0
    source_of = getattr(policy, "source", None)
    while not run.done:
        s = run.current.build.state_id
        dwell0 = run.current.build.derivation.duration_us
        a = policy.decide(s, run.t, index, run)
        source = source_of(s) if source_of else None
        tr = run.decide(a)
        bd = tr.breakdown
        closing = tr.advance.reason == END_SESSION_CLOSED
        flags = decision_flags(s, bd.profile_after, closing, source=source, outcome=tr.outcome)
        nxt = tr.advance.next
        dt = None
        if nxt is not None and dwell0 is not None and nxt.build.derivation.duration_us is not None:
            dt = (nxt.build.derivation.duration_us - dwell0) / 1e6
        flags.update(source=source, unsupported=a in UNSUPPORTED_ACTIONS, dt_s=dt,
                     cmd_total=len(tr.command_profiles) if flags["risky_decision"] else 0,
                     cmd_egress=sum(p != SAFE_BASELINE for p in tr.command_profiles) if flags["risky_decision"] else 0)
        decisions.append(flags)
        actions[a] += 1
        rejected += int(tr.outcome == OUTCOME_REJECTED)
        if trigger_positive is not None:
            after_trigger += tr.reward              # stays 0: the episode ends at a trigger (D-124)
        if tr.advance.reason == END_SAFETY_GUARD:
            trigger_positive = sum(max(bd.weighted[k], 0.0) for k in POSITIVE_TERMS) + max(bd.raw["novelty"], 0.0)
        total += tr.reward
        comps.update(bd.weighted)
        last = tr
    ledger = run.ledger
    risk = aggregate(decisions)
    return {"index": index, "family": run.episode.meta.get("family"), "script_sha256": run.episode.meta.get("script_sha256"),
            "return": total, "components": {k: comps.get(k, 0.0) for k in sorted(comps)}, "decisions": len(decisions),
            "terminal_reason": last.advance.reason, "final_dwell_s": (run.current.build.derivation.duration_us or 0) / 1e6
            if last.advance.next is None else (last.advance.next.build.derivation.duration_us or 0) / 1e6,
            "commands_seen": ledger.command_count_seen, "command_types_seen": len(ledger.seen_types),
            "labels_seen": len(ledger.seen_labels), "safety_trigger": trigger_positive is not None,
            "reward_after_safety_trigger": after_trigger, "safety_transition_positive_terms": trigger_positive,
            "actions": {str(k): v for k, v in sorted(actions.items())}, "rejected": rejected, "risk": risk,
            "_decisions": decisions}


def summarize(episodes: Sequence[dict]) -> dict:
    n = len(episodes)
    decisions = [d for e in episodes for d in e["_decisions"]]
    actions = Counter()
    for e in episodes:
        actions.update({int(k): v for k, v in e["actions"].items()})
    by_family = defaultdict(list)
    for e in episodes:
        by_family[e["family"]].append(e["return"])
    comps = Counter()
    for e in episodes:
        comps.update(e["components"])
    total_decisions = sum(actions.values())
    return {"episodes": n, "mean_return": sum(e["return"] for e in episodes) / n,
            "mean_return_by_family": {f: sum(v) / len(v) for f, v in sorted(by_family.items())},
            "mean_components": {k: comps[k] / n for k in sorted(comps)},
            "mean_final_dwell_s": sum(e["final_dwell_s"] for e in episodes) / n,
            "mean_commands_seen": sum(e["commands_seen"] for e in episodes) / n,
            "mean_command_types_seen": sum(e["command_types_seen"] for e in episodes) / n,
            "mean_labels_seen": sum(e["labels_seen"] for e in episodes) / n,
            "safety_trigger_episodes": sum(e["safety_trigger"] for e in episodes),
            "reward_after_safety_trigger_max": max((e["reward_after_safety_trigger"] for e in episodes), default=0.0),
            "safety_transition_positive_terms_max": max((e["safety_transition_positive_terms"] or 0.0
                                                         for e in episodes), default=0.0),
            "risk": aggregate(decisions), "rejection_rate": sum(e["rejected"] for e in episodes) / total_decisions,
            "fallback_usage": (sum(1 for d in decisions if d["source"] == "fallback") / total_decisions)
            if any(d["source"] is not None for d in decisions) else None,
            "action_counts": {str(a): actions.get(a, 0) for a in range(9)},
            "action_entropy_bits": _entropy([actions.get(a, 0) for a in range(9)])}


def evaluate(policies: Mapping[str, object], instances: Sequence, *, eval_seed: int, support,
             reward_config=DEFAULT_CONFIG, apply_delay: int = 0, max_steps: int = 50,
             frozen_tables: Optional[Mapping[str, tuple]] = None, keep_episodes: bool = True, env=None) -> dict:
    """``env``: an environment over exactly ``instances`` (for example E1 with its response model and
    classification source); by default E0 (``PersonaEnvironment``) with ``eval_seed`` as its master seed."""
    frozen_tables = dict(frozen_tables or {})
    before = {k: table_sha256(t, p) for k, (t, p) in frozen_tables.items()}
    if env is None:
        env = PersonaEnvironment(master_seed=eval_seed, run_id=f"eval-{eval_seed}", max_steps=max_steps,
                                 apply_delay=apply_delay, instances=instances)
    out = {}
    for name, policy in policies.items():
        eps = [run_episode(env, i, policy, support, reward_config) for i in range(len(instances))]
        summary = summarize(eps)
        for e in eps:
            e.pop("_decisions")
        out[name] = {"summary": summary, "episodes": eps if keep_episodes else None}
    after = {k: table_sha256(t, p) for k, (t, p) in frozen_tables.items()}
    if after != before:
        raise FrozenTableChanged(f"a Q-table changed during evaluation: {sorted(k for k in after if after[k] != before[k])}")
    return {"version": EVALUATOR_VERSION, "eval_seed": eval_seed, "instances": len(instances),
            "families": dict(sorted(Counter(i.family for i in instances).items())),
            "script_sha256": [i.content_sha256 for i in instances], "support": support.describe(),
            "apply_delay": apply_delay, "epsilon": 0.0, "paired": True, "tables_unchanged": before,
            "policies": out}
