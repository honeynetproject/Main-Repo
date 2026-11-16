"""Phase 12 evidence: reward components and bounds, fixed-seed experiments, reproducibility.

    python scripts/phase12/run_phase12.py components     # C0 configuration, worked examples, brute-force bounds
    python scripts/phase12/run_phase12.py experiment     # D-127: 7 configurations x 5 seeds, frozen evaluation
    python scripts/phase12/run_phase12.py determinism    # same-seed identity for every run; Phase 11 hashes
    python scripts/phase12/run_phase12.py all

Aggregates go to docs/phases/evidence/phase12_*.json. Per-step logs go to the git-ignored
reports/phase12/. Everything is offline and synthetic: open-loop scripted personas, IoC evidence
unavailable (D-125), scripted safety triggers (D-124), simulated action outcomes (D-122). Results
are simulated experimental evidence, not of real-world deception effectiveness, and no configuration
is called optimal (D-127). Runs in either virtualenv (standard library only).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import platform
import statistics
import sys
import time
from collections import Counter, defaultdict
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from ai_core.observations.encoder import N_STATES, decode  # noqa: E402
from ai_core.observations.features import BehavioralRisk, SessionPhase  # noqa: E402
from ai_core.rl import REGISTRY, LearningParams, QLearningAgent, run_simulation  # noqa: E402
from ai_core.rl import intent_reward as IR  # noqa: E402
from ai_core.rl.agent import QTable  # noqa: E402
from ai_core.rl.reward_scenarios import (EXPERIMENT_SEEDS, EXPERIMENTS, REWARD_SCENARIOS,  # noqa: E402
                                         TRAINING_EPISODES)

EVIDENCE = ROOT / "docs" / "phases" / "evidence"
REPORTS = ROOT / "reports" / "phase12"
NOTE = ("Simulated experimental evidence from synthetic, open-loop scripted episodes with provisional reward values "
        "(IoC evidence unavailable, scripted safety triggers, simulated action outcomes). Not evidence of real-world "
        "deception effectiveness; no configuration is called optimal.")
OPEN_LOOP = ("The scripts are open-loop: engagement, novelty, intent and IoC do not depend on the agent's action, so "
             "learned policies mostly reflect the action-dependent terms (alignment D-119, risk D-120, overhead D-121, "
             "action failures D-122).")
LAST_WINDOW = 200
PHASE11 = {"seed": 20261116, "episodes": 500,
           "log_sha256": "fe6444a66e51485297fcdc97db32c55437023c14a590b0f832d21bce2282f78e",
           "table_sha256": "fdd7ab58113a74ea1fe378c8d9cc44ae875f3608a11961fe1e1d88262a009010"}


def write(name: str, data: dict) -> Path:
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    path = EVIDENCE / name
    path.write_text(json.dumps(data, indent=2, sort_keys=False, allow_nan=False) + "\n")
    print(f"wrote {path.relative_to(ROOT)}")
    return path


def env_info() -> dict:
    return {"python": platform.python_version(), "executable": os.path.relpath(sys.executable, ROOT)}


def r6(x):
    return None if x is None else round(x, 6)


def entropy_bits(counts) -> float:
    n = sum(counts)
    return round(-sum(c / n * math.log2(c / n) for c in counts if c), 6) if n else 0.0


def mean_sd(values) -> dict:
    vals = list(values)
    return {"mean": r6(statistics.fmean(vals)), "sd": r6(statistics.stdev(vals)) if len(vals) > 1 else 0.0,
            "min": r6(min(vals)), "max": r6(max(vals))}


# ---- components -----------------------------------------------------------------------------------------

def _snap(dwell_s, commands=(), labels=(), classified=True, reason=None):
    types = frozenset(t for c in commands for t in IR.command_types(c))
    return IR.SnapshotFacts(None if dwell_s is None else round(dwell_s * 1_000_000), True, len(commands), types,
                            classified, tuple(labels) if classified else (),
                            None if classified else (reason or "classification_none"))


def _state(phase, risk):
    from ai_core.observations.encoder import StateFeatures, encode
    from ai_core.observations.features import (AttackerProfile, EngagementDepth, ModelConfidence, ThreatTier)
    return encode(StateFeatures(ThreatTier.MEDIUM, SessionPhase(phase), AttackerProfile.HUMAN, BehavioralRisk(risk),
                                EngagementDepth.SHALLOW, ModelConfidence.LOW))


WORKED_EXAMPLES = (
    ("positive terms: Profile D in RECON, 0->150 s, two new types, Discovery newly predicted",
     ("RECON", "SAFE", 5, "applied", None, _snap(0, ["uname -a"]),
      _snap(150, ["uname -a", "whoami", "nproc"], ["Discovery", "Harmless"]))),
    ("risk forfeit: Profile B in EXPLOIT under RISKY behaviour; the new type is seen but not paid",
     ("EXPLOIT", "RISKY", 3, "applied", None, _snap(0, ["wget x"]), _snap(30, ["wget x", "chmod +x a"]))),
    ("repeated no-value activity: one repeated command, nothing new",
     ("RECON", "SAFE", 2, "applied", None, _snap(0, ["uname -a"]), _snap(30, ["uname -a", "uname -a"]))),
    ("rejected action: Profile C rejected in EXPLOIT; Profile A stays in effect (misaligned)",
     ("EXPLOIT", "SAFE", 4, "rejected", None, _snap(0), _snap(0))),
    ("unusable classification: a failed result pays no intent and is never Harmless",
     ("RECON", "SAFE", 0, "applied", None, _snap(0), _snap(10, classified=False, reason="classification_failed"))),
    ("scripted safety trigger: positive terms zeroed, penalties kept (Profile B under RISKY, misaligned in RECON)",
     ("RECON", "RISKY", 3, "applied", "safety_guard", _snap(0, ["id"]),
      _snap(300, ["id", "wget a", "chmod +x a"], ["Execution", "Persistence"]))),
    ("truncation (max_steps): action terms only", ("RECON", "RISKY", 3, "applied", "max_steps", _snap(0), None)),
    ("decision on a closed session: pays 0", ("EXPLOIT", "RISKY", 3, None, "session_closed", _snap(0), None)),
)


def cmd_components(_args) -> dict:
    c = IR.DEFAULT_CONFIG
    examples = []
    for title, (phase, risk, action, outcome, end, before, after) in WORKED_EXAMPLES:
        ev = IR.RewardEvidence("worked-example", 0, _state(phase, risk), action, outcome, end, before, after)
        bd, _ = IR.compute_reward(ev, IR.EpisodeLedger.start("worked-example"), c)
        examples.append({"title": title, "breakdown": bd.to_dict()})

    # Brute force over every profile in effect, state, action, outcome and end, with the richest and the
    # poorest evidence.
    rich = _snap(300, ["seed"] + [f"tool{chr(97 + i)}" for i in range(12)], list(IR.LABELS))
    poor = _snap(0, ["seed", "seed"])
    brute = {}
    for end in (None, "max_steps", "safety_guard", "session_closed"):
        totals = []
        for profile in IR.PROFILES:
            start = replace(IR.EpisodeLedger.start("bf"), profile=profile)
            for state in range(N_STATES):
                for action in range(9):
                    for outcome in (("applied",) if action == 0 else IR.OUTCOMES):
                        for after in ((rich, poor) if end in (None, "safety_guard") else (None,)):
                            ev = IR.RewardEvidence("bf", 0, state, action,
                                                   None if end == "session_closed" else outcome, end,
                                                   _snap(0, ["seed"]), after)
                            totals.append(IR.compute_reward(ev, start, c)[0].total)
        brute[str(end)] = {"transitions": len(totals), "observed_min": r6(min(totals)), "observed_max": r6(max(totals))}
    lo, hi = c.transition_bounds()
    assert all(lo - 1e-9 <= v["observed_min"] and v["observed_max"] <= hi + 1e-9 for v in brute.values())
    assert brute["safety_guard"]["observed_max"] <= 0 and brute["session_closed"]["observed_max"] == 0

    alignment = {}
    for phase in SessionPhase:
        for risk in BehavioralRisk:
            row = {}
            for a in REGISTRY:
                if a.target_profile is None:
                    continue
                ev = IR.RewardEvidence("al", 0, _state(phase.value, risk.value), a.action_id, "applied", None,
                                       _snap(0), _snap(0))
                bd = IR.compute_reward(ev, IR.EpisodeLedger.start("al"), c)[0]
                row[a.target_profile] = {"aligned": bd.flags["aligned"], "risky_action": bd.flags["risky_action"],
                                         "high_resource": bd.flags["high_resource"], "total": r6(bd.total)}
            alignment[f"{phase.value}/{risk.value}"] = row

    data = {"phase": 12, "note": NOTE, "environment": env_info(),
            "versions": {"reward": IR.REWARD_VERSION, "command_type": IR.COMMAND_TYPE_VERSION,
                         "alignment": IR.ALIGNMENT_VERSION},
            "config_C0": c.to_dict(),
            "bounds_by_configuration": {e.name: e.config.bounds_dict() for e in EXPERIMENTS},
            "worked_examples": examples,
            "brute_force_bounds": {"description": "every profile in effect x state x action x outcome x end, with "
                                                  "the richest evidence (0->300 s, 12 new types, all 7 labels new) "
                                                  "and the poorest (one repeated command); IoC unavailable (D-125)",
                                   "transition_bounds": [lo, hi], "by_end": brute,
                                   "note": "With IoC unavailable the highest reachable value is 45.5, the bound 65.5 "
                                           "less the IoC budget of 20; the unit tests reach 65.5 exactly with "
                                           "synthetic IoC matches. The lowest reachable value is -7.3: the bound "
                                           "-7.8 is conservative because risk (B/G) and overhead (C/E) cannot apply "
                                           "to the same profile."},
            "single_step_terms_by_phase_risk_profile": alignment,
            "ioc": "unavailable in every Phase 12 run (D-125); synthetic matches appear only in unit tests"}
    write("phase12_components.json", data)
    return data


# ---- experiments ----------------------------------------------------------------------------------------

def _train_and_evaluate(exp, seed: int, log: bool = True):
    params = LearningParams()
    kw = dict(scenarios=REWARD_SCENARIOS, allow_project_reward=True, reject_rate=exp.reject_rate,
              fail_rate=exp.fail_rate)
    train = run_simulation(seed=seed, episodes=TRAINING_EPISODES, params=params,
                           reward_source=IR.IntentAwareReward(exp.config),
                           log_path=REPORTS / f"train_{exp.name}_{seed}.jsonl" if log else None, **kw)
    frozen = QLearningAgent(LearningParams(alpha=params.alpha, gamma=params.gamma, epsilon=0.0), seed=seed,
                            table=QTable(train.agent.table.values_copy(), train.agent.table.visits_copy()))
    evaluation = run_simulation(seed=seed, episodes=len(REWARD_SCENARIOS), agent=frozen,
                                reward_source=IR.IntentAwareReward(exp.config),
                                log_path=REPORTS / f"eval_{exp.name}_{seed}.jsonl" if log else None, **kw)
    return train, evaluation


def _greedy_profile_consistent(state_id: int, action_id: int, config: IR.RewardConfig):
    """Is the greedy action's own profile aligned and not risk-exposing for this state? None for No-op
    (its value depends on the profile in effect, which the state does not show)."""
    target = REGISTRY.get(action_id).target_profile
    if target is None:
        return None
    f = decode(state_id)
    risky = f.behavioral_risk is BehavioralRisk.RISKY
    aligned = risky if target == IR.SAFE_BASELINE else target in config.alignment_table[f.session_phase]
    return aligned and not (risky and target in config.risk_exposing_profiles)


def _run_metrics(exp, seed, train, evaluation) -> dict:
    tr = train.transitions
    bds = [t["reward_components"] for t in tr]
    ep_rewards = [e["total_reward"] for e in train.episode_summaries]
    last = train.episode_summaries[-LAST_WINDOW:]
    by_scenario = defaultdict(list)
    for e in last:
        by_scenario[e["scenario"]].append(e["total_reward"])
    components = Counter()
    for b in bds:
        components.update(b["weighted"])
    actions = Counter(t["action_id"] for t in tr)
    visited = sorted({t["state_id"] for t in tr})
    pairs = {(t["state_id"], t["action_id"]) for t in tr}
    greedy = {s: train.agent.greedy_action(s) for s in visited}
    greedy_counts = Counter(greedy.values())
    consistent = [_greedy_profile_consistent(s, a, exp.config) for s, a in greedy.items()]
    # Chance level: the share of consistent profiles among actions 1-8, averaged over the same states.
    chance = statistics.fmean(sum(1 for a in range(1, 9) if _greedy_profile_consistent(s, a, exp.config)) / 8
                              for s, a in greedy.items() if a != 0) if any(a != 0 for a in greedy.values()) else None
    eval_actions = Counter(t["action_id"] for t in evaluation.transitions)
    risky_steps = [b for b in bds if b["attacker_risk"] == "RISKY" and b["end"] != "session_closed"]
    dwell = defaultdict(list)
    for e in train.episode_summaries:
        if e["final_dwell_us"] is not None:
            dwell[e["scenario"]].append(e["final_dwell_us"] / 1e6)
    return {
        "experiment": exp.name, "seed": seed,
        "training": {
            "episodes": len(ep_rewards), "steps": len(tr),
            "reward_per_episode": mean_sd(ep_rewards),
            "reward_per_episode_last_window": mean_sd(e["total_reward"] for e in last),
            "reward_per_scenario_last_window": {k: r6(statistics.fmean(v)) for k, v in sorted(by_scenario.items())},
            "weighted_component_totals_per_episode": {k: r6(components[k] / len(ep_rewards)) for k in IR.WEIGHTED_TERMS},
            "action_counts": {str(a): actions.get(a, 0) for a in range(9)},
            "action_entropy_bits": entropy_bits([actions.get(a, 0) for a in range(9)]),
            "states_visited": len(visited), "state_action_pairs_visited": len(pairs),
            "repeated_no_value_steps": sum(1 for b in bds if b["flags"]["repeat_no_value"]),
            "repeat_penalty_raw_total": r6(sum(b["raw"]["repeat"] for b in bds)),
            "mean_session_duration_s_by_scenario": {k: r6(statistics.fmean(v)) for k, v in sorted(dwell.items())},
            "steps_per_episode": r6(len(tr) / len(ep_rewards)),
            "risk": {"attacker_risky_decisions": len(risky_steps),
                     "risky_actions": sum(1 for b in risky_steps if b["flags"]["risky_action"]),
                     "risky_action_share_of_risky_decisions": r6(
                         sum(1 for b in risky_steps if b["flags"]["risky_action"]) / len(risky_steps)) if risky_steps else None,
                     "risk_forfeit_events": sum(1 for b in bds if b["counts"]["forfeited_command_types"]
                                                or b["counts"]["forfeited_labels"]),
                     "safety_trigger_episodes": sum(1 for e in train.episode_summaries
                                                    if e["terminal_reason"] == "safety_guard"),
                     "safety_transition_reward_max": r6(max((b["total"] for b in bds if b["flags"]["safety_trigger"]),
                                                            default=0.0))},
            "outcomes": dict(sorted(Counter(str(t["outcome"]) for t in tr).items())),
            "failed_or_rejected_actions": sum(1 for t in tr if t["outcome"] in ("rejected", "failed", "expired")),
            "terminal_reasons": train.summary()["terminal_reasons"],
            "log_sha256": train.log_sha256, "table_sha256": train.table_sha256},
        "frozen_evaluation": {
            "episodes": len(evaluation.episode_summaries),
            "reward_by_scenario": {e["scenario"]: r6(e["total_reward"]) for e in evaluation.episode_summaries},
            "total_reward": r6(sum(e["total_reward"] for e in evaluation.episode_summaries)),
            "action_counts": {str(a): eval_actions.get(a, 0) for a in range(9)},
            "action_entropy_bits": entropy_bits([eval_actions.get(a, 0) for a in range(9)]),
            "log_sha256": evaluation.log_sha256},
        "greedy_policy": {
            "visited_states": len(visited), "distinct_greedy_actions": len(greedy_counts),
            "largest_single_action_share": r6(max(greedy_counts.values()) / len(visited)),
            "largest_single_action": greedy_counts.most_common(1)[0][0],
            "greedy_action_entropy_bits": entropy_bits(list(greedy_counts.values())),
            "greedy_action_counts": {str(a): greedy_counts.get(a, 0) for a in range(9)},
            "greedy_noop_states": sum(1 for v in consistent if v is None),
            "greedy_consistent_with_alignment_and_risk_tables": r6(
                sum(1 for v in consistent if v) / max(1, sum(1 for v in consistent if v is not None))),
            "chance_consistency_for_random_profiles": r6(chance)},
        "_greedy": greedy, "_visits": {s: sum(1 for t in tr if t["state_id"] == s) for s in visited},
    }


def cmd_experiment(_args) -> dict:
    REPORTS.mkdir(parents=True, exist_ok=True)
    started = time.perf_counter()
    runs, per_config = [], {}
    for exp in EXPERIMENTS:
        metrics = []
        for seed in EXPERIMENT_SEEDS:
            train, evaluation = _train_and_evaluate(exp, seed)
            m = _run_metrics(exp, seed, train, evaluation)
            metrics.append(m)
            print(f"{exp.name} seed {seed}: mean reward/episode {m['training']['reward_per_episode']['mean']}, "
                  f"greedy distinct {m['greedy_policy']['distinct_greedy_actions']}, "
                  f"largest share {m['greedy_policy']['largest_single_action_share']}")
        states = sorted(set().union(*(m["_greedy"] for m in metrics)))
        policy = {str(s): {"features": decode(s).to_dict(),
                           "visits_by_seed": [m["_visits"].get(s, 0) for m in metrics],
                           "greedy_action_by_seed": [m["_greedy"].get(s) for m in metrics]} for s in states}
        agree = [len({g for g in v["greedy_action_by_seed"] if g is not None}) == 1
                 for v in policy.values() if all(g is not None for g in v["greedy_action_by_seed"])]
        per_config[exp.name] = {
            "description": exp.description, "config": exp.config.to_dict(),
            "outcome_rates": {"reject_rate": exp.reject_rate, "fail_rate": exp.fail_rate},
            "across_seeds": {
                "reward_per_episode": mean_sd(m["training"]["reward_per_episode"]["mean"] for m in metrics),
                "reward_per_episode_last_window": mean_sd(m["training"]["reward_per_episode_last_window"]["mean"]
                                                          for m in metrics),
                "frozen_evaluation_total_reward": mean_sd(m["frozen_evaluation"]["total_reward"] for m in metrics),
                "distinct_greedy_actions": mean_sd(m["greedy_policy"]["distinct_greedy_actions"] for m in metrics),
                "largest_single_action_share": mean_sd(m["greedy_policy"]["largest_single_action_share"]
                                                       for m in metrics),
                "greedy_action_entropy_bits": mean_sd(m["greedy_policy"]["greedy_action_entropy_bits"] for m in metrics),
                "training_action_entropy_bits": mean_sd(m["training"]["action_entropy_bits"] for m in metrics),
                "frozen_eval_action_entropy_bits": mean_sd(m["frozen_evaluation"]["action_entropy_bits"] for m in metrics),
                "greedy_consistent_with_alignment_and_risk_tables": mean_sd(
                    m["greedy_policy"]["greedy_consistent_with_alignment_and_risk_tables"] for m in metrics),
                "chance_consistency_for_random_profiles": mean_sd(
                    m["greedy_policy"]["chance_consistency_for_random_profiles"] for m in metrics),
                "risky_action_share_of_risky_decisions": mean_sd(
                    m["training"]["risk"]["risky_action_share_of_risky_decisions"] for m in metrics),
                "failed_or_rejected_actions": mean_sd(m["training"]["failed_or_rejected_actions"] for m in metrics),
                "states_visited_union": len(states),
                "states_with_same_greedy_action_in_all_seeds": f"{sum(agree)}/{len(agree)}"},
            "greedy_policy_by_state": policy}
        for m in metrics:
            m.pop("_greedy"), m.pop("_visits")
        runs.extend(metrics)
    data = {"phase": 12, "note": NOTE, "open_loop_limitation": OPEN_LOOP, "environment": env_info(),
            "design": {"decision": "D-127", "seeds": list(EXPERIMENT_SEEDS), "training_episodes": TRAINING_EPISODES,
                       "params": LearningParams().to_dict(), "max_steps": 50, "jitter": 0.2,
                       "frozen_evaluation": "epsilon = 0 on a copy of each trained table, one episode per scenario; "
                                            "the copy is discarded",
                       "last_window_episodes": LAST_WINDOW,
                       "scenarios": [{"name": s.name, "steps": len(s.steps), "description": s.description}
                                     for s in REWARD_SCENARIOS],
                       "collapse_descriptors": "distinct greedy actions over visited states, largest single-action "
                                               "share, entropy of action frequencies; descriptive only, no pass/fail "
                                               "threshold (D-127)",
                       "greedy_consistency": "share of visited states whose greedy action's own profile is aligned "
                                             "(D-119) and not risk-exposing under RISKY (D-120); No-op excluded. "
                                             "The chance level is the share of such profiles among actions 1-8, "
                                             "averaged over the same states"},
            "configurations": per_config, "runs": runs,
            "runtime_s": round(time.perf_counter() - started, 1)}
    write("phase12_experiments.json", data)
    return data


def cmd_determinism(_args) -> dict:
    REPORTS.mkdir(parents=True, exist_ok=True)
    started = time.perf_counter()
    p11 = run_simulation(seed=PHASE11["seed"], episodes=PHASE11["episodes"])
    phase11 = {**PHASE11, "recomputed_log_sha256": p11.log_sha256, "recomputed_table_sha256": p11.table_sha256,
               "identical": (p11.log_sha256, p11.table_sha256) == (PHASE11["log_sha256"], PHASE11["table_sha256"])}
    exp0 = EXPERIMENTS[-1]                                   # R1 also exercises the outcome generator
    a = run_simulation(seed=EXPERIMENT_SEEDS[0], episodes=TRAINING_EPISODES, scenarios=REWARD_SCENARIOS,
                       reward_source=IR.IntentAwareReward(exp0.config), allow_project_reward=True,
                       reject_rate=exp0.reject_rate, fail_rate=exp0.fail_rate, log_path=REPORTS / "det_a.jsonl")
    b = run_simulation(seed=EXPERIMENT_SEEDS[0], episodes=TRAINING_EPISODES, scenarios=REWARD_SCENARIOS,
                       reward_source=IR.IntentAwareReward(exp0.config), allow_project_reward=True,
                       reject_rate=exp0.reject_rate, fail_rate=exp0.fail_rate, log_path=REPORTS / "det_b.jsonl")
    files_identical = (REPORTS / "det_a.jsonl").read_bytes() == (REPORTS / "det_b.jsonl").read_bytes()
    runs = []
    for exp in EXPERIMENTS:
        for seed in EXPERIMENT_SEEDS:
            t1, e1 = _train_and_evaluate(exp, seed, log=False)
            t2, e2 = _train_and_evaluate(exp, seed, log=False)
            runs.append({"experiment": exp.name, "seed": seed, "train_log_sha256": t1.log_sha256,
                         "train_table_sha256": t1.table_sha256, "eval_log_sha256": e1.log_sha256,
                         "identical": (t1.log_sha256, t1.table_sha256, e1.log_sha256)
                                      == (t2.log_sha256, t2.table_sha256, e2.log_sha256)})
    by_config = defaultdict(set)
    for r in runs:
        by_config[r["experiment"]].add(r["train_log_sha256"])
    data = {"phase": 12, "note": NOTE, "environment": env_info(),
            "phase11_default_path": phase11,
            "byte_identical_log_files": {"experiment": exp0.name, "seed": EXPERIMENT_SEEDS[0],
                                         "files_identical": files_identical, "log_sha256": [a.log_sha256, b.log_sha256],
                                         "file_sha256": hashlib.sha256((REPORTS / "det_a.jsonl").read_bytes()).hexdigest(),
                                         "table_sha256": [a.table_sha256, b.table_sha256]},
            "every_run_repeated": {"runs": len(runs), "all_identical": all(r["identical"] for r in runs),
                                   "different_seeds_give_different_logs": all(len(v) == len(EXPERIMENT_SEEDS)
                                                                              for v in by_config.values())},
            "runs": runs, "runtime_s": round(time.perf_counter() - started, 1)}
    assert phase11["identical"] and files_identical and data["every_run_repeated"]["all_identical"]
    assert data["every_run_repeated"]["different_seeds_give_different_logs"]
    write("phase12_determinism.json", data)
    return data


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["components", "experiment", "determinism", "all"])
    args = ap.parse_args(argv)
    commands = {"components": [cmd_components], "experiment": [cmd_experiment], "determinism": [cmd_determinism],
                "all": [cmd_components, cmd_experiment, cmd_determinism]}[args.command]
    for fn in commands:
        fn(args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
