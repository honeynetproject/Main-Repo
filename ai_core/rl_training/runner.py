"""Phase 13A (spec §6.3-6.8, D-144, D-146, D-147): the training runner.

``run_training(config)`` owns its own episode loop (``run_simulation`` cannot model per-action
outcomes, react to actions or save its generator state). Per decision:

    snapshot -> agent.select_action -> outcome model -> environment.advance -> RewardEvidence
             -> compute_reward (fresh EpisodeLedger per episode) -> agent.update -> transition record

* The Q-learning algorithm, encoder, registry and reward are the pinned Phase 11/12 code, unchanged.
  Alpha and epsilon schedules are applied through ``agent_adapter.set_params`` only: epsilon at
  episode boundaries, alpha immediately before an update.
* Episodes are numbered globally (0..N-1) across resumes. Checkpoints are written only at episode
  boundaries. Transition and episode logs are written per segment between checkpoints and renamed
  into place only at a checkpoint, so a crash never leaves a partial segment that a resume would read.
* Resume restores the latest checkpoint after verifying checksums, configuration hash, source
  hashes, encoding and registry, and the existing log segments; it then continues exactly
  (AC-1(b)): environment randomness is counter-based and the agent's generator state is restored.
* Compatibility mode (``compat_phase12``) runs the approved Phase 12 semantics in one segment and
  records the Phase 12 projection hash of its log (spec §6.8).

Offline only: nothing here is wired into ingestion, the controller or Cowrie, and the runner writes
only under its run directory. Results are simulated evidence under the configuration's declared
assumptions, never evidence of real-world deception effectiveness.
"""
from __future__ import annotations

import gzip
import hashlib
import os
import time
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Mapping, Optional

from ai_core.rl.actions import REGISTRY
from ai_core.rl.agent import LearningParams, QLearningAgent, QTable
from ai_core.rl.intent_reward import (END_SAFETY_GUARD, OUTCOME_EXPIRED, OUTCOME_FAILED, OUTCOME_REJECTED,
                                      REWARD_VERSION)
from ai_core.rl.store import table_sha256

from . import agent_adapter
from .canonical import canonical_line, fsync_dir, read_json, sha256_file, write_json
from .checkpoint import CheckpointError, checkpoint_name, load_checkpoint, write_checkpoint
from .config import (REWARD_CONFIGS, TrainingConfigError, check_capabilities, config_sha256,
                     final_bundle_eligibility, resolve_config, run_id_for)
from .classification import ClassificationSource, RouterCache, TokenTable
from .e1 import E1Environment
from .environments import PersonaEnvironment, Phase12ReferenceEnvironment
from .metrics import UNSUPPORTED_ACTIONS, RunMetrics, greedy_vector
from .outcomes import UniformRateOutcomes
from .personas import catalogue_sha256 as persona_catalogue_sha256
from .provenance import ROOT, contracts, environment_info, git_record, scenario_catalogue_sha256, source_sha256
from .risk_metrics import is_risky
from .stepping import CODE_SESSION_CLOSED, EpisodeRun, budget_state  # noqa: F401 - budget_state re-exported
from .support import SupportModel
from .schedules import alpha_for, alpha_is_constant, epsilon_at
from .verify import COMPAT_ANCHOR, phase12_projection

RUNNER_VERSION = "cdp-train-runner-v1"


class RunError(RuntimeError):
    """The run cannot start or resume as requested. Nothing is overwritten or repaired."""


@dataclass(frozen=True)
class RunResult:
    run_id: str
    run_dir: Path
    config_sha256: str
    status: str                       # "completed" or "interrupted"
    episodes_completed: int
    global_steps: int
    transition_log_sha256: str
    episode_log_sha256: str
    table_sha256: str
    metrics: dict
    compat: Optional[dict]


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def run_directory(resolved: Mapping, root: Path = ROOT) -> Path:
    out = Path(resolved["output"]["root"])
    base = (out if out.is_absolute() else root / out).resolve()
    repo, allowed = root.resolve(), (root / "reports" / "phase13a").resolve()
    inside_repo = base == repo or repo in base.parents
    if inside_repo and not (base == allowed or allowed in base.parents):
        raise TrainingConfigError("output.root inside the repository must be under reports/phase13a/")
    return base / run_id_for(resolved)


class _SegmentWriter:
    KINDS = ("transitions", "episodes")

    def __init__(self, logs_dir: Path, first_episode: int, compress: bool):
        self.logs_dir, self.first, self.suffix = logs_dir, first_episode, (".jsonl.gz" if compress else ".jsonl")
        self._open = {}
        for kind in self.KINDS:
            tmp = logs_dir / f".{kind}-e{first_episode:07d}.tmp"
            raw = open(tmp, "wb")
            fh = gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) if compress else raw
            self._open[kind] = [tmp, raw, fh, hashlib.sha256(), 0]

    def write(self, kind: str, line: bytes) -> None:
        entry = self._open[kind]
        entry[2].write(line)
        entry[3].update(line)
        entry[4] += 1

    def _close(self, entry) -> None:
        tmp, raw, fh = entry[0], entry[1], entry[2]
        if fh is not raw:
            fh.close()
        raw.flush()
        os.fsync(raw.fileno())
        raw.close()

    def finalize(self, last_episode: int) -> dict:
        out = {"first_episode": self.first, "last_episode": last_episode}
        for kind, entry in self._open.items():
            self._close(entry)
            name = f"{kind}-e{self.first:07d}-e{last_episode:07d}{self.suffix}"
            os.replace(entry[0], self.logs_dir / name)
            out[kind] = {"file": name, "file_sha256": sha256_file(self.logs_dir / name),
                         "lines_sha256": entry[3].hexdigest(), "lines": entry[4]}
        fsync_dir(self.logs_dir)
        self._open = {}
        return out

    def abort(self) -> None:
        for entry in self._open.values():
            try:
                if entry[2] is not entry[1]:
                    entry[2].close()
                entry[1].close()
            except OSError:
                pass
        self._open = {}


def iter_lines(path: Path):
    opener = gzip.open if path.name.endswith(".gz") else open
    with opener(path, "rb") as fh:
        yield from fh


def concatenated_sha256(logs_dir: Path, segments, kind: str) -> str:
    h = hashlib.sha256()
    for seg in segments:
        for line in iter_lines(logs_dir / seg[kind]["file"]):
            h.update(line)
    return h.hexdigest()


def build_classification(cfg: Mapping, root: Path = ROOT):
    c, paths = cfg["classification"], cfg["inputs"]
    if c["mode"] == "scripted" and c["cadence"] == "every_snapshot":
        return None
    cache = tokens = None
    if c["mode"] == "router-cache":
        cache = RouterCache(_input_path(paths["router_cache"], root), c["cache_sha256"])
        if cache.header.get("variant") != c["variant"]:
            raise TrainingConfigError("the router cache variant differs from classification.variant")
    if c["cadence"] == "d072_provisional":
        tokens = TokenTable(_input_path(paths["token_table"], root), c["token_table_sha256"])
    return ClassificationSource(c["mode"], c["cadence"], cache=cache, tokens=tokens)


def _input_path(p, root: Path) -> Path:
    q = Path(p)
    return q if q.is_absolute() else root / q


def build_environment(cfg: Mapping, run_id: str, classification=None):
    env, lrn, seed = cfg["environment"], cfg["learning"], cfg["seeds"]["master_seed"]
    if env["scenario_catalogue"] == "phase12-reference-v1":
        return Phase12ReferenceEnvironment(master_seed=seed, run_id=run_id, max_steps=lrn["max_steps"],
                                           jitter=env["jitter"], compat=cfg["compat_phase12"])
    if env["id"] == "E1":
        rm = env["response_model"]
        return E1Environment(master_seed=seed, run_id=run_id, max_steps=lrn["max_steps"], regime=rm["regime"],
                             point=rm["h_point"], apply_delay=env["apply_delay"], families=env["families"],
                             classification=classification)
    return PersonaEnvironment(master_seed=seed, run_id=run_id, max_steps=lrn["max_steps"],
                              apply_delay=env["apply_delay"], families=env["families"], classification=classification)


def build_outcomes(cfg: Mapping):
    sup, seed = cfg["support_model"], cfg["seeds"]["master_seed"]
    if sup["id"] == "uniform-rates-v1":
        return UniformRateOutcomes(sup["reject_rate"], sup["fail_rate"], master_seed=seed,
                                   sequential=cfg["compat_phase12"])
    return SupportModel(expire_rate=sup["expire_rate"], fail_rate=sup["fail_rate"], master_seed=seed)


def catalogue_hash(env) -> str:
    if isinstance(env, (PersonaEnvironment, E1Environment)):
        return persona_catalogue_sha256()
    return scenario_catalogue_sha256(env.scenarios)


class Runner:
    def __init__(self, config: Mapping, *, root: Path = ROOT, git_info: Optional[Mapping] = None,
                 runner_script: Optional[str] = None):
        self.cfg = resolve_config(config)
        check_capabilities(self.cfg)
        self.root = root
        self.config_sha256 = config_sha256(self.cfg)
        self.run_id = run_id_for(self.cfg)
        self.run_dir = run_directory(self.cfg, root)
        self.logs_dir, self.ckpt_dir = self.run_dir / "logs", self.run_dir / "checkpoints"
        self.compat = self.cfg["compat_phase12"]
        self.agent_contract = agent_adapter.check_agent_contract()
        self.source_sha256 = source_sha256(ROOT, (runner_script,) if runner_script else ())
        self.git = git_record(git_info)
        self.reward_config = REWARD_CONFIGS[self.cfg["reward"]["config_name"]]
        lrn = self.cfg["learning"]
        self.gamma, self.alpha_schedule, self.eps_schedule = lrn["gamma"], lrn["alpha"], lrn["epsilon"]
        self.classification = build_classification(self.cfg, root)
        self.env = build_environment(self.cfg, self.run_id, self.classification)
        self.outcomes = build_outcomes(self.cfg)
        rm = self.cfg["environment"]["response_model"]
        self.regime = rm["regime"] if rm else None
        self.rule = self.cfg["budget"]["stopping_rule"]
        self.monitor = self._build_monitor() if self.rule["kind"] == "convergence" else None
        self.log_transitions = self.cfg["logging"]["transitions"]
        self.shield = self.cfg["learning"].get("shield")       # 13B (D-210); None = 13A behaviour

    # ---- convergence rule (M4) -------------------------------------------------------------------------

    def _build_monitor(self):
        """Frozen validation on S_val of the training families, under the run's own environment, response model,
        classification source and support model, with a fixed evaluation seed (common random numbers)."""
        from . import convergence, evaluator, splits
        from .policies import TablePolicy, baselines
        if self.cfg["environment"]["scenario_catalogue"] != "cdp-personas-v1":
            raise TrainingConfigError("the convergence rule validates on S_val of cdp-personas-v1")
        v, env_cfg = self.rule["validation"], self.cfg["environment"]
        instances = splits.materialize("val", splits.training_families(env_cfg["families"]), v["per_family"])
        sup = self.cfg["support_model"]
        self.val_meta = {"instances": len(instances), "per_family": v["per_family"], "eval_seed": v["eval_seed"],
                         "script_sha256": [i.content_sha256 for i in instances]}

        def make_env():
            if env_cfg["id"] == "E1":
                rm = env_cfg["response_model"]
                return E1Environment(master_seed=v["eval_seed"], run_id="val", max_steps=self.cfg["learning"]["max_steps"],
                                     regime=rm["regime"], point=rm["h_point"], apply_delay=env_cfg["apply_delay"],
                                     instances=instances, classification=self.classification)
            return PersonaEnvironment(master_seed=v["eval_seed"], run_id="val",
                                      max_steps=self.cfg["learning"]["max_steps"], apply_delay=env_cfg["apply_delay"],
                                      instances=instances, classification=self.classification)

        def run_policies(pols):
            support = SupportModel(expire_rate=sup["expire_rate"], fail_rate=sup["fail_rate"],
                                   master_seed=v["eval_seed"])
            return evaluator.evaluate(pols, instances, eval_seed=v["eval_seed"], support=support,
                                      reward_config=self.reward_config, env=make_env())["policies"]
        base = run_policies({k: p for k, p in baselines(v["eval_seed"], include_oracle=False).items()
                             if k in ("RN-S", "RB-1", "RB-2")})
        base = {k: {"summary": x["summary"], "returns": [e["return"] for e in x["episodes"]]} for k, x in base.items()}
        self.val_baselines = {k: x["summary"] for k, x in base.items()}
        return convergence.ConvergenceMonitor(self.rule, lambda doc: run_policies({"RL": TablePolicy(doc)})["RL"],
                                              base, constant_alpha=alpha_is_constant(self.alpha_schedule))

    # ---- one episode --------------------------------------------------------------------------------

    def _run_episode(self, ep: int, agent: QLearningAgent, step0: int):
        eps = epsilon_at(self.eps_schedule, ep)
        if agent.params.epsilon != eps:
            agent_adapter.set_params(agent, LearningParams(alpha=agent.params.alpha, gamma=self.gamma, epsilon=eps))
        run = EpisodeRun(self.env, ep, self.outcomes, self.reward_config)
        episode = run.episode
        records, components, total = [], Counter(), 0.0
        last_dwell = run.current.build.derivation.duration_us
        profiles, counts = [run.ledger.profile], Counter()
        constant_alpha = alpha_is_constant(self.alpha_schedule)
        while not run.done:
            s = run.current.build.state_id
            selection = agent.select_action(s)
            a = selection.action_id
            if self.shield and is_risky(s):          # cdp-shield-v1 (13B, D-210): execute and update SAFE_BASELINE
                a = 1
            tr = run.decide(a)
            nxt, next_sid = tr.advance.next, tr.next_state_id
            if nxt is not None:
                last_dwell = nxt.build.derivation.duration_us
            if not constant_alpha:
                alpha = alpha_for(self.alpha_schedule, agent.table.visits(s, a))
                if alpha != agent.params.alpha:
                    agent_adapter.set_params(agent, LearningParams(alpha=alpha, gamma=self.gamma,
                                                                   epsilon=agent.params.epsilon))
            if next_sid is None:
                b_action = b_value = b_unsupported = None
            else:
                row = agent.table.row(next_sid)
                b_value = max(row)
                b_action = row.index(b_value)
                b_unsupported = b_action in UNSUPPORTED_ACTIONS
            used = agent.params
            upd = agent.update(s, a, tr.reward, next_sid, tr.terminal)
            spec, cur, bd = REGISTRY.get(a), tr.current, tr.breakdown
            record = {"episode_id": episode.episode_id, "scenario": episode.scenario.name, "step": tr.step,
                      "session_id": episode.session_id, "state_id": s,
                      "state_features": cur.build.features.to_dict(), "action_id": spec.action_id,
                      "action_code": spec.code, "action_description": spec.description,
                      "selection_mode": selection.mode, "reward": upd.reward,
                      "reward_source": self.cfg["reward"]["version"],
                      "next_state_id": next_sid,
                      "next_state_features": None if (nxt is None or tr.terminal) else nxt.build.features.to_dict(),
                      "previous_q": upd.previous_q, "target": upd.target, "updated_q": upd.updated_q,
                      "terminal": tr.terminal, "terminal_reason": tr.advance.reason,
                      "classification_available": cur.build.derivation.classification_available,
                      "classification_reason": cur.build.derivation.classification_reason,
                      "outcome": tr.outcome, "reward_components": bd.to_dict(),
                      # Phase 13A additions (spec §6.7)
                      "episode_index": ep, "global_step": step0 + tr.step, "outcome_code": tr.outcome_code,
                      "profile_before": bd.profile_before, "profile_after": bd.profile_after,
                      "budget_before": tr.budget_before, "bootstrap_action": b_action, "bootstrap_value": b_value,
                      "unsupported_bootstrap": b_unsupported, "apply_state": tr.timing_after,
                      "command_profiles": list(tr.command_profiles),
                      "response_classes": None if tr.response_classes is None else list(tr.response_classes),
                      "reaction_rule_ids": None if tr.fired_rules is None else list(tr.fired_rules),
                      "response_regime": self.regime, "alpha": used.alpha, "gamma": used.gamma,
                      "epsilon": used.epsilon}
            if self.shield:
                record["selected_action_id"] = selection.action_id
            records.append(record)
            components.update(bd.weighted)
            total += upd.reward
            profiles.append(bd.profile_after)
            counts["unsupported"] += int(a in UNSUPPORTED_ACTIONS)
            counts["rejected"] += int(tr.outcome == OUTCOME_REJECTED)
            counts["failed"] += int(tr.outcome == OUTCOME_FAILED)
            counts["expired"] += int(tr.outcome == OUTCOME_EXPIRED)
            last = tr
        summary = {"episode_index": ep, "episode_id": episode.episode_id, "scenario": episode.scenario.name,
                   "persona": episode.meta or None, "steps": episode.n_steps, "transitions": last.step + 1,
                   "total_reward": total, "terminal_reason": last.advance.reason, "final_dwell_us": last_dwell,
                   "weighted_components": {k: components.get(k, 0.0) for k in sorted(components)},
                   "truncated": episode.truncated, "safety_trigger": last.advance.reason == END_SAFETY_GUARD,
                   "profile_timeline": profiles, "unsupported_selections": counts["unsupported"],
                   "rejected_outcomes": counts["rejected"], "failed_outcomes": counts["failed"],
                   "expired_outcomes": counts["expired"], "epsilon": eps}
        return records, summary

    # ---- run ---------------------------------------------------------------------------------------------

    def _manifest(self) -> dict:
        return {"format": "cdp-train-manifest-v1", "runner": RUNNER_VERSION, "run_id": self.run_id,
                "config_sha256": self.config_sha256, "config": self.cfg, "status": "running", "git": self.git,
                "source_sha256": self.source_sha256, "environment": environment_info(),
                "agent_contract": self.agent_contract,
                "contracts": contracts(resolved=self.cfg, environment=self.env.describe(),
                                       support=self.outcomes.describe(),
                                       catalogue_sha256=catalogue_hash(self.env),
                                       classification=self.classification.describe() if self.classification else None),
                "seeds": self.cfg["seeds"], "episodes_completed": 0, "global_steps": 0, "checkpoints": [],
                "segments": [], "resumes": [], "transition_log_sha256": None, "episode_log_sha256": None,
                "final_table_sha256": None, "compat": None,
                "final_bundle_ineligible_reasons": final_bundle_eligibility(self.cfg) + self._git_reasons(),
                "started_at_utc": _now(), "updated_at_utc": None, "ended_at_utc": None}

    def _git_reasons(self) -> list:
        if self.git["commit"] is None:
            return ["git commit and clean flag not provided"]
        return [] if self.git["clean"] else ["working tree not clean at the run commit (spec §6.6)"]

    def _write_manifest(self, manifest: dict) -> None:
        manifest["updated_at_utc"] = _now()
        write_json(self.run_dir / "manifest.json", manifest)

    def run(self, *, resume_from=None, stop_after_episode: Optional[int] = None,
            episode_hook: Optional[Callable[[int], None]] = None) -> RunResult:
        cap, interval = self.cfg["budget"]["hard_cap_episodes"], self.cfg["budget"]["checkpoint_interval"]
        if stop_after_episode is not None:
            if interval is None or stop_after_episode % interval or not 0 < stop_after_episode < cap:
                raise RunError("stop_after_episode must be a checkpoint boundary strictly before the hard cap")
        if resume_from is None:
            agent, start, step, metrics, segments, prev, manifest = self._fresh()
        else:
            agent, start, step, metrics, segments, prev, manifest = self._resume(Path(resume_from))
        h12 = hashlib.sha256() if self.compat else None
        status, ep, seg = "interrupted", start, _SegmentWriter(self.logs_dir, start, self.cfg["logging"]["compress"])
        clock0, stop_reason = time.monotonic(), None
        try:
            while ep < cap:
                if episode_hook is not None:
                    episode_hook(ep)
                records, summary = self._run_episode(ep, agent, step)
                for rec in records:
                    if self.log_transitions:
                        seg.write("transitions", canonical_line(rec))
                    metrics.add_transition(rec)
                    if h12 is not None:
                        h12.update(canonical_line(phase12_projection(rec)))
                seg.write("episodes", canonical_line(summary))
                metrics.add_episode(summary)
                step += len(records)
                ep += 1
                if ep == cap or (interval is not None and ep % interval == 0):
                    segments.append(seg.finalize(ep - 1))
                    conv = None
                    if self.monitor is not None:
                        elapsed = self.elapsed_offset + (time.monotonic() - clock0)
                        conv = self.monitor.at_checkpoint(ep, agent.table, self._policy_doc(agent), elapsed)
                        if conv["converged"] and self.rule.get("stop_on_convergence", True):
                            stop_reason = "converged"
                        elif elapsed >= self.rule["wall_clock_cap_s"] and ep < cap:
                            stop_reason = "wall_clock_cap"
                    prev = self._checkpoint(ep, step, agent, metrics, segments, prev, manifest, conv=conv,
                                            elapsed=(self.elapsed_offset + time.monotonic() - clock0))
                    if stop_reason is not None:
                        status = "completed"
                        break
                    if ep < cap:
                        seg = _SegmentWriter(self.logs_dir, ep, self.cfg["logging"]["compress"])
                        if stop_after_episode is not None and ep >= stop_after_episode:
                            break
            else:
                status = "completed"
                if self.monitor is not None:
                    stop_reason = "hard_cap"
        except BaseException as e:
            seg.abort()
            manifest["status"] = f"failed: {type(e).__name__}"
            self._write_manifest(manifest)
            raise
        if status != "completed":
            seg.abort()
            for kind in _SegmentWriter.KINDS:                  # the empty next segment was never used
                (self.logs_dir / f".{kind}-e{ep:07d}.tmp").unlink(missing_ok=True)
        t_sha = concatenated_sha256(self.logs_dir, segments, "transitions")
        e_sha = concatenated_sha256(self.logs_dir, segments, "episodes")
        final_table = table_sha256(agent.table, agent.params)
        compat = None
        if self.compat:
            matches = self._is_anchor_config()
            compat = {"phase12_log_sha256": h12.hexdigest(), "table_sha256": final_table,
                      "anchor": COMPAT_ANCHOR if matches else None,
                      "matches_anchor": ((h12.hexdigest(), final_table) == (COMPAT_ANCHOR["log_sha256"],
                                                                            COMPAT_ANCHOR["table_sha256"]))
                      if matches else None}
        manifest.update(status=status, episodes_completed=ep, global_steps=step, segments=segments,
                        transition_log_sha256=t_sha, episode_log_sha256=e_sha, final_table_sha256=final_table,
                        compat=compat)
        if not self.log_transitions:
            manifest["transition_log"] = "disabled (logging.transitions = false; not replay-verifiable, AC-2a n/a)"
        if self.monitor is not None and status == "completed":
            from .convergence import describe, first_met
            hist = self.monitor.history
            manifest["convergence"] = {"rule": describe(self.rule), "stop_reason": stop_reason,
                                       "converged": stop_reason == "converged",
                                       "convergence_episode": ep if stop_reason == "converged" else None,
                                       "stable_not_converged": bool(hist) and hist[-1]["stable_not_converged"],
                                       "first_met": first_met(hist), "checkpoints": len(hist),
                                       "elapsed_s": hist[-1]["elapsed_s"] if hist else None,
                                       "validation": self.val_meta, "validation_baselines": self.val_baselines}
            (self.run_dir / "analysis").mkdir(exist_ok=True)
            write_json(self.run_dir / "analysis" / "convergence.json",
                       {"format": "cdp-13a-convergence-v1", "run_id": self.run_id, **manifest["convergence"],
                        "history": hist})
        if status == "completed":
            manifest["ended_at_utc"] = _now()
        self._write_manifest(manifest)
        if status == "completed":
            self._write_run_sums()
        return RunResult(self.run_id, self.run_dir, self.config_sha256, status, ep, step, t_sha, e_sha, final_table,
                         metrics.summary(), compat)

    def _is_anchor_config(self) -> bool:
        c = self.cfg
        return (c["seeds"]["master_seed"] == COMPAT_ANCHOR["seed"]
                and c["budget"]["hard_cap_episodes"] == COMPAT_ANCHOR["episodes"]
                and c["reward"]["config_name"] == COMPAT_ANCHOR["reward_config"]
                and c["environment"]["jitter"] == 0.2 and c["learning"]["max_steps"] == 50
                and c["support_model"]["reject_rate"] == 0.0 and c["support_model"]["fail_rate"] == 0.0
                and c["learning"]["alpha"] == {"kind": "constant", "value": 0.1}
                and c["learning"]["epsilon"] == {"kind": "constant", "value": 0.1} and c["learning"]["gamma"] == 0.9)

    def _fresh(self):
        if self.run_dir.exists():
            raise RunError(f"{self.run_dir} already exists; resume from its latest checkpoint or use another "
                           "output root (runs are never overwritten)")
        self.logs_dir.mkdir(parents=True)
        self.ckpt_dir.mkdir()
        write_json(self.run_dir / "config.json", {"run_id": self.run_id, "config_sha256": self.config_sha256,
                                                  "config": self.cfg})
        alpha0 = alpha_for(self.alpha_schedule, 0)
        params = LearningParams(alpha=alpha0, gamma=self.gamma, epsilon=epsilon_at(self.eps_schedule, 0))
        agent = QLearningAgent(params, seed=self.cfg["seeds"]["agent_seed"])
        agent_adapter.check_agent_contract(agent)
        manifest = self._manifest()
        self._write_manifest(manifest)
        self.elapsed_offset = 0.0
        return agent, 0, 0, RunMetrics.new(self.cfg["metrics"]["window_episodes"]), [], None, manifest

    def _resume(self, ckpt: Path):
        if self.compat:
            raise RunError("compatibility runs are one segment and cannot be resumed")
        ckpt = ckpt.resolve()
        if ckpt.parent != self.ckpt_dir.resolve():
            raise RunError("the checkpoint does not belong to this configuration's run directory")
        names = sorted(p.name for p in self.ckpt_dir.iterdir() if p.is_dir() and p.name.startswith("ckpt-e"))
        if not names or ckpt.name != names[-1]:
            raise RunError(f"resume only from the latest checkpoint ({names[-1] if names else 'none'})")
        try:
            manifest = read_json(self.run_dir / "manifest.json")
        except (OSError, ValueError) as e:
            raise RunError(f"unreadable manifest: {type(e).__name__}") from None
        if manifest.get("config_sha256") != self.config_sha256 or manifest.get("run_id") != self.run_id:
            raise RunError("the run directory's manifest belongs to another configuration")
        try:
            loaded = load_checkpoint(ckpt, config_sha256=self.config_sha256, source_sha256=self.source_sha256)
        except CheckpointError as e:
            raise RunError(f"checkpoint refused: {e}") from None
        st = loaded.state
        if st["episode_index"] >= self.cfg["budget"]["hard_cap_episodes"]:
            raise RunError("the run is already complete")
        for p in list(self.logs_dir.glob(".*.tmp")) + list(self.ckpt_dir.glob(".ckpt-*.tmp")):
            if p.is_dir():
                raise RunError(f"unexpected directory {p}")
            p.unlink()                                  # our own unfinished segment from the interrupted run
        listed = {seg[k]["file"]: seg[k]["file_sha256"] for seg in st["segments"] for k in _SegmentWriter.KINDS}
        present = {p.name for p in self.logs_dir.iterdir() if p.is_file()}
        if present != set(listed):
            raise RunError(f"log segments differ from the checkpoint's record: {sorted(present ^ set(listed))}")
        for name, sha in listed.items():
            if sha256_file(self.logs_dir / name) != sha:
                raise RunError(f"log segment {name} changed since the checkpoint")
        agent = QLearningAgent(LearningParams(**st["params"]), seed=self.cfg["seeds"]["agent_seed"],
                               table=QTable(loaded.stored.table.values_copy(), loaded.stored.table.visits_copy()))
        agent_adapter.check_agent_contract(agent)
        agent_adapter.set_rng_state(agent, st["agent_rng"])
        self.elapsed_offset = float(st.get("elapsed_s") or 0.0)
        if self.monitor is not None:
            self.monitor.load(st["convergence"])
        manifest["resumes"].append({"from_checkpoint": ckpt.name, "checkpoint_sha256": loaded.sha256,
                                    "at_utc": _now()})
        manifest["status"] = "running"
        self._write_manifest(manifest)
        return (agent, st["episode_index"], st["global_step"], RunMetrics.from_dict(st["metrics"]),
                list(st["segments"]), loaded.sha256, manifest)

    def _policy_doc(self, agent) -> dict:
        from .policy_table import derive
        return derive(agent.table, n_min=self.rule["n_min"], k_min=self.rule["k_min"], shield=self.shield)

    def _checkpoint(self, ep, step, agent, metrics, segments, prev, manifest, conv=None, elapsed=None) -> str:
        metrics.record_checkpoint(ep, greedy_vector(agent.table))
        state = {"run_id": self.run_id, "config_sha256": self.config_sha256, "episode_index": ep,
                 "global_step": step, "schedule": {"epsilon": self.eps_schedule, "alpha": self.alpha_schedule,
                                                   "epsilon_next_episode": epsilon_at(self.eps_schedule, ep)},
                 "params": agent.params.to_dict(), "agent_rng": agent_adapter.get_rng_state(agent),
                 "metrics": metrics.to_dict(), "segments": segments, "previous_checkpoint_sha256": prev,
                 "source_sha256": self.source_sha256}
        if self.monitor is not None:
            state["convergence"] = self.monitor.state()
            state["elapsed_s"] = elapsed
        summary = {"episode_index": ep, "training": metrics.summary(),
                   "validation": None if conv is None else {k: conv[k] for k in ("validation", "safety", "coverage",
                                                                                 "dq_max", "dims", "converged")},
                   "validation_status": "frozen validation (cdp-convergence-v1)" if conv is not None else
                   "no frozen validation for fixed-episode runs"}
        path, sha = write_checkpoint(self.ckpt_dir, episode_index=ep, table=agent.table, params=agent.params,
                                     state=state, metrics=summary)
        manifest["checkpoints"].append({"name": path.name, "episode_index": ep, "sha256": sha})
        manifest.update(episodes_completed=ep, global_steps=step, segments=segments)
        self._write_manifest(manifest)
        return sha

    def _write_run_sums(self) -> None:
        files = sorted(p for p in self.run_dir.rglob("*") if p.is_file() and p.name != "SHA256SUMS"
                       and not p.name.startswith("."))
        body = "".join(f"{sha256_file(p)}  {p.relative_to(self.run_dir).as_posix()}\n" for p in files)
        (self.run_dir / "SHA256SUMS").write_text(body, encoding="ascii")


def run_training(config: Mapping, *, resume_from=None, stop_after_episode: Optional[int] = None,
                 git_info: Optional[Mapping] = None, runner_script: Optional[str] = None, root: Path = ROOT,
                 episode_hook: Optional[Callable[[int], None]] = None) -> RunResult:
    return Runner(config, root=root, git_info=git_info, runner_script=runner_script).run(
        resume_from=resume_from, stop_after_episode=stop_after_episode, episode_hook=episode_hook)


def resume_latest(config: Mapping, **kw) -> RunResult:
    """Resume from the run directory's latest checkpoint."""
    runner = Runner(config, root=kw.pop("root", ROOT), git_info=kw.pop("git_info", None),
                    runner_script=kw.pop("runner_script", None))
    names = sorted(p.name for p in runner.ckpt_dir.iterdir() if p.is_dir() and p.name.startswith("ckpt-e")) \
        if runner.ckpt_dir.is_dir() else []
    if not names:
        raise RunError("no checkpoint to resume from")
    return runner.run(resume_from=runner.ckpt_dir / names[-1], **kw)


__all__ = ["RunError", "RunResult", "Runner", "budget_state", "checkpoint_name", "concatenated_sha256",
           "iter_lines", "run_directory", "run_training", "resume_latest", "read_json"]
