"""AI Core service (audit F-01/F-03, D-173, D-179; Phase 15 v2, D-275 to D-285): ``python -m ai_core.service``.

One process (D-006), one database writer (D-042): the Phase 7 follower ingests Cowrie's log; after every
committed batch the live adaptive loop (``ai_core.orchestrator``) and the report sweep (``ai_core.reports``) run in
the follower's thread on the same connection. The loop's controller worker is the only other thread that talks to
the controller; its results are written back on the follower's thread (also on its idle tick). The read API
(``ai_core.api``) serves ``/api/v1`` from read-only connections in its own threads. ``python -m ai_core.ingest``
remains the Phase 7 ingestion-only command.

Environment (validated; invalid values fall back to a safe default with a logged warning):

* ``ORCHESTRATOR_MODE`` off | shadow | act-frozen | act-learn (default shadow: decide, never submit or learn);
  ``act`` is a deprecated alias of ``act-frozen``; an act mode needs ``CONTROLLER_URL``;
* ``ADAPTIVE_POLICY`` agent | static-a | random | rule-v2 (default agent; the baselines need act-frozen);
* ``ADAPTIVE_QTABLE`` (default ``$STATE_DIR/adaptive/qtable.json``), ``ADAPTIVE_QTABLE_SHA256`` (the act-frozen pin)
  and ``ADAPTIVE_CONFIG`` (a ``cdp-adaptive-config-v1`` file; default: the code's provisional values). act-frozen
  without its pinned table, an unusable configuration or table, or a writer lock held elsewhere run as shadow;
* ``ADAPTIVE_AGENT`` v1 | v2 (default v1). v2 (D-342) runs the Monte-Carlo agent ``cdp-adaptive-agent-v2``: its
  table is a ``cdp-adaptive-qtable-v2`` file, ``ADAPTIVE_CONFIG`` is a ``cdp-adaptive-config-v2`` file, act-learn
  applies each finished episode once through the update journal, and start-up first reconciles the journal and
  restores the open sessions' snapshots; a journal conflict found at start runs as shadow;
* ``CHECKPOINT_FIRST_COMMANDS`` (15): the D-072 classification cadence, for labels only (D-222);
* ``DISPLAY_CLASSIFICATION`` (0): 1 also classifies sessions below that count, in the idle tick, for the dashboard
  and reports only; the agent never reads those results (D-424);
* ``CONTROLLER_URL`` (e.g. ``http://controller:9000``) and ``CONTROLLER_API_TOKEN``;
* ``REPORTS_ENABLED`` (1), ``REPORT_DIR`` (``reports/generated``);
* ``API_HOST`` (0.0.0.0), ``API_PORT`` (8000), ``AI_CORE_API_TOKEN`` (bearer token, required: without it the API
  answers 503 to every request; ``AI_CORE_API_ALLOW_NO_TOKEN=1`` opts out explicitly, re-audit R-07);
* ``GUARD_DB_PATH``: the Safety Guard's store, mounted read-only, shown by the API and in reports;
* plus every Phase 7 setting of ``ai_core.config`` (compose sets ``FOLLOW_POLL_INTERVAL_S`` to the 0.25 s target, D-222).
"""
from __future__ import annotations

import argparse
import logging
import os
import re
import signal
import sqlite3
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional, Tuple

from ai_core.adaptive import config as adaptive_config
from ai_core.adaptive import config_mc, store
from ai_core.adaptive.agent import AdaptiveAgent
from ai_core.adaptive.agent_mc import AdaptiveAgentMC
from ai_core.adaptive.journal_mc import TableState
from ai_core.adaptive.baselines import POLICIES, BaselinePolicy
from ai_core.api.server import ApiContext, serve_in_thread
from ai_core.config import Settings
from ai_core.normalizer.follower import LogFollower
from ai_core.orchestrator.checkpoint import DEFAULT_FIRST_COMMANDS, CheckpointPolicy
from ai_core.orchestrator.controller_client import ControllerClient
from ai_core.orchestrator.pipeline import (ACT_MODES, MODE_FROZEN, MODE_LEARN, MODE_OFF, MODE_SHADOW, MODES,
                                           LivePipeline, default_router_factory)
from ai_core.orchestrator.pipeline_mc import LivePipelineMC
from ai_core.persistence import connect, init_schema
from ai_core.reports.service import ReportService

log = logging.getLogger("ai_core.service")


@dataclass(frozen=True)
class ServiceSettings:
    mode: str = "shadow"
    policy: str = "agent"
    qtable_path: Path = Path("data/app/state/adaptive") / store.TABLE_FILE
    qtable_sha256: Optional[str] = None
    adaptive_config: Optional[Path] = None
    first_commands: int = DEFAULT_FIRST_COMMANDS
    controller_url: Optional[str] = None
    controller_token: Optional[str] = None
    reports_enabled: bool = True
    report_dir: Path = Path("reports/generated")
    api_host: str = "0.0.0.0"
    api_port: int = 8000
    api_token: Optional[str] = None
    api_token_required: bool = True          # re-audit R-07 (D-191): fail closed
    guard_db_path: Optional[Path] = None
    agent_version: str = "v1"
    display_classification: bool = False     # D-424
    warnings: Tuple[str, ...] = field(default=())

    @classmethod
    def from_env(cls, env=None) -> "ServiceSettings":
        env = os.environ if env is None else env
        w: List[str] = []
        mode = env.get("ORCHESTRATOR_MODE", "shadow").strip().lower()
        if mode == "act":
            w.append("ORCHESTRATOR_MODE_act_is_a_deprecated_alias_of_act-frozen")
            mode = MODE_FROZEN
        if mode not in MODES:
            w.append("ORCHESTRATOR_MODE_invalid")
            mode = MODE_SHADOW
        if mode in ACT_MODES and not env.get("CONTROLLER_URL"):
            w.append(f"ORCHESTRATOR_MODE_{mode}_without_CONTROLLER_URL")
            mode = MODE_SHADOW
        policy = (env.get("ADAPTIVE_POLICY") or "agent").strip().lower()
        if policy not in POLICIES:
            w.append("ADAPTIVE_POLICY_invalid")
            policy = "agent"
        if policy != "agent" and mode != MODE_FROZEN:
            w.append(f"ADAPTIVE_POLICY_{policy}_needs_act-frozen")
            policy = "agent"
        agent_version = (env.get("ADAPTIVE_AGENT") or "v1").strip().lower()
        if agent_version not in ("v1", "v2"):
            w.append("ADAPTIVE_AGENT_invalid")
            agent_version = "v1"
        pin = (env.get("ADAPTIVE_QTABLE_SHA256") or "").strip().lower() or None
        if pin is not None and not re.fullmatch(r"[0-9a-f]{64}", pin):
            w.append("ADAPTIVE_QTABLE_SHA256_invalid")
            pin = None

        def integer(name, default, lo, hi):
            raw = env.get(name)
            if raw in (None, ""):
                return default
            try:
                v = int(raw)
                if lo <= v <= hi:
                    return v
            except ValueError:
                pass
            w.append(f"{name}_invalid")
            return default
        return cls(mode=mode, policy=policy,
                   qtable_path=Path(env.get("ADAPTIVE_QTABLE") or store.adaptive_dir(env) / store.TABLE_FILE),
                   qtable_sha256=pin,
                   adaptive_config=Path(env["ADAPTIVE_CONFIG"]) if env.get("ADAPTIVE_CONFIG") else None,
                   first_commands=integer("CHECKPOINT_FIRST_COMMANDS", DEFAULT_FIRST_COMMANDS, 1, 1000),
                   controller_url=env.get("CONTROLLER_URL") or None,
                   controller_token=env.get("CONTROLLER_API_TOKEN") or None,
                   reports_enabled=env.get("REPORTS_ENABLED", "1").strip() not in ("0", "false", "no"),
                   report_dir=Path(env.get("REPORT_DIR", "reports/generated")),
                   api_host=env.get("API_HOST", "0.0.0.0"), api_port=integer("API_PORT", 8000, 1, 65535),
                   api_token=env.get("AI_CORE_API_TOKEN") or None,
                   api_token_required=env.get("AI_CORE_API_ALLOW_NO_TOKEN", "").strip().lower()
                   not in ("1", "true", "yes"),
                   guard_db_path=Path(env["GUARD_DB_PATH"]) if env.get("GUARD_DB_PATH") else None,
                   agent_version=agent_version,
                   display_classification=env.get("DISPLAY_CLASSIFICATION", "").strip().lower() in ("1", "true", "yes"),
                   warnings=tuple(w))


def open_agent(svc: ServiceSettings):
    """``(mode, config, agent, table_path, lock, errors)``. Fail safe (D-276): act-frozen without its pinned table, an
    unusable configuration or table, or a writer lock held elsewhere run as shadow (decide, never submit or learn)
    with ``table_path`` None, so nothing is written. A missing table is created empty (except in act-frozen), so every
    decision names the SHA-256 of the table it used."""
    errors, mode = [], svc.mode
    try:
        config = adaptive_config.load(svc.adaptive_config)
    except adaptive_config.ConfigError as e:
        errors.append(f"ADAPTIVE_CONFIG_unusable: {e}")
        config, mode = adaptive_config.AdaptiveConfig(), MODE_SHADOW
    path = svc.qtable_path
    try:
        lock = store.WriterLock(path.parent)
    except (store.StoreError, OSError) as e:
        return MODE_SHADOW, config, AdaptiveAgent(config.agent), None, None, errors + [f"adaptive_writer_lock: {e}"]
    if mode == MODE_FROZEN and svc.qtable_sha256 is None:
        return MODE_SHADOW, config, AdaptiveAgent(config.agent), None, lock, errors + [
            "act-frozen needs ADAPTIVE_QTABLE_SHA256 (the pinned table)"]
    if errors:                       # an unusable ADAPTIVE_CONFIG: shadow on defaults, and nothing is written
        return MODE_SHADOW, config, AdaptiveAgent(config.agent), None, lock, errors
    try:
        if path.is_file():
            agent = store.load(path, expected_config_sha256=config.agent.sha256() if mode == MODE_LEARN else None,
                               expected_file_sha256=svc.qtable_sha256 if mode == MODE_FROZEN else None)
        elif mode == MODE_FROZEN:
            raise store.StoreError(f"{path} does not exist")
        else:
            agent = AdaptiveAgent(config.agent)
            store.save(agent, path)
    except (store.StoreError, OSError) as e:
        return MODE_SHADOW, config, AdaptiveAgent(config.agent), None, lock, errors + [f"ADAPTIVE_QTABLE_unusable: {e}"]
    return mode, config, agent, path, lock, errors


def open_agent_mc(svc: ServiceSettings):
    """Agent v2: ``(mode, config, table, lock, errors)`` with the same fail-safe rules as ``open_agent``; a shadow
    fallback gets a table without a path, so nothing is written."""
    errors, mode = [], svc.mode
    try:
        config = config_mc.load(svc.adaptive_config)
    except adaptive_config.ConfigError as e:
        errors.append(f"ADAPTIVE_CONFIG_unusable: {e}")
        config, mode = config_mc.AdaptiveConfigMC(), MODE_SHADOW
    path = svc.qtable_path

    def shadow(lock, why):
        return MODE_SHADOW, config, TableState(AdaptiveAgentMC(config.agent), None), lock, errors + why
    try:
        lock = store.WriterLock(path.parent)
    except (store.StoreError, OSError) as e:
        return shadow(None, [f"adaptive_writer_lock: {e}"])
    if mode == MODE_FROZEN and svc.qtable_sha256 is None:
        return shadow(lock, ["act-frozen needs ADAPTIVE_QTABLE_SHA256 (the pinned table)"])
    if errors:
        return shadow(lock, [])
    try:
        if path.is_file():
            table = TableState.load(path, expected_config_sha256=config.agent.sha256() if mode == MODE_LEARN else None,
                                    expected_file_sha256=svc.qtable_sha256 if mode == MODE_FROZEN else None)
        elif mode == MODE_FROZEN:
            raise store.StoreError(f"{path} does not exist")
        else:
            table = TableState(AdaptiveAgentMC(config.agent), path)
            table.save()
    except (store.StoreError, OSError) as e:
        return shadow(lock, [f"ADAPTIVE_QTABLE_unusable: {e}"])
    return mode, config, table, lock, errors              # only act-learn ever writes the table


def _build_pipeline_mc(conn, svc: ServiceSettings, controller, router_factory, api_ctx):
    mode, config, table, lock, errors = open_agent_mc(svc)
    for e in errors:
        log.error("adaptive_agent v2 %s; running as %s", e, mode)
    baseline = svc.policy != "agent" and mode == MODE_FROZEN

    def make(m, t):
        return LivePipelineMC(conn, router_factory=router_factory, table=t, mode=m,
                              policy=BaselinePolicy(svc.policy, config.agent.seed) if baseline and m == MODE_FROZEN
                              else None, policy_name=svc.policy if baseline and m == MODE_FROZEN else "agent",
                              controller=controller, config=config, lock=lock,
                              checkpoint=CheckpointPolicy(svc.first_commands, display=svc.display_classification), containment_lookup=api_ctx.containment_of)
    pipeline = make(mode, table)
    recovered = pipeline.recover()
    if pipeline.halted is not None:
        log.error("adaptive_agent v2 %s at start; running as shadow until the owner rolls back", pipeline.halted)
        pipeline.abandon()
        pipeline = make(MODE_SHADOW, TableState(table.agent, None, table.applied, table.journal_seq))
        pipeline.recover()
    elif pipeline.mode == MODE_LEARN:
        pipeline.save_checkpoint("start")
    log.info("adaptive_agent v2 recovery %s", recovered)
    return pipeline


def build(settings: Settings, svc: ServiceSettings, conn: sqlite3.Connection, *, router_factory=default_router_factory,
          controller=None):
    """Wire the components (only the controller worker thread starts). Returns (follower, pipeline, reports, api)."""
    if controller is None and svc.controller_url:
        controller = ControllerClient(svc.controller_url, token=svc.controller_token)
    api_ctx = ApiContext(settings.database_path, report_dir=svc.report_dir, guard_db_path=svc.guard_db_path,
                         token=svc.api_token, require_token=svc.api_token_required)
    pipeline = None
    if svc.mode != MODE_OFF and svc.agent_version == "v2":
        pipeline = _build_pipeline_mc(conn, svc, controller, router_factory, api_ctx)
    elif svc.mode != MODE_OFF:
        mode, config, agent, table, lock, errors = open_agent(svc)
        for e in errors:
            log.error("adaptive_agent %s; running as %s", e, mode)
        baseline = svc.policy != "agent" and mode == MODE_FROZEN
        # re-audit R-06 (D-187): contained sessions get no deception decision
        pipeline = LivePipeline(conn, router_factory=router_factory, agent=agent, mode=mode,
                                policy=BaselinePolicy(svc.policy, config.agent.seed) if baseline else None,
                                policy_name=svc.policy if baseline else "agent", controller=controller, config=config,
                                table_path=table, lock=lock, checkpoint=CheckpointPolicy(svc.first_commands, display=svc.display_classification),
                                containment_lookup=api_ctx.containment_of)
        if pipeline.mode == MODE_LEARN:
            pipeline.save_checkpoint("start")
    reports = None
    if svc.reports_enabled:
        reports = ReportService(conn, svc.report_dir, require_finalized=pipeline is not None,
                                containment_lookup=api_ctx.containment_of)
    hooks = [h.process for h in (pipeline, reports) if h is not None]

    def on_commit(session_ids):
        for hook in hooks:
            try:
                hook(session_ids)
            except Exception as exc:  # noqa: BLE001 - one consumer never blocks the next or ingestion
                log.error("post_commit_hook_failed category=%s", type(exc).__name__)

    def status():
        st = {"service": "ai-core", "orchestrator_mode": pipeline.mode if pipeline else MODE_OFF,
              "requested_mode": svc.mode, "reports_enabled": svc.reports_enabled}
        if pipeline is not None:
            st["pipeline"] = pipeline.describe()
            st["agent"] = pipeline.status
            health = pipeline.classifier_health()
            st["classifier_mode"] = health["mode"] if health else "not_started"
            st["classifier"] = health
        else:
            st["classifier_mode"] = "unavailable"
        if pipeline is not None and pipeline.worker is not None:
            st["controller_status"] = "ok" if pipeline.health() else "unreachable"   # the worker's cached copy
        elif controller is not None:
            st["controller_status"] = "ok" if controller.health() else "unreachable"
        else:
            st["controller_status"] = "not_configured"
        return st
    api_ctx.status_provider = status
    follower = LogFollower(conn, settings.log_path, batch_lines=settings.batch_lines,
                           inferred_timeout_s=settings.inferred_timeout_s, on_commit=on_commit)
    return follower, pipeline, reports, api_ctx


def make_tick(pipeline, reports, every_s: float = 5.0, now=time.monotonic):
    """The follower's idle tick (Phase 17, D-369): the controller results, and, every ``every_s`` seconds while a closed
    session has no finished report, the finalization and report sweeps. Without it a session held for the Safety Guard
    (R-09: the grace period after its close) would wait for the next Cowrie event, which may never come."""
    last = [None]

    def tick() -> None:
        if pipeline is not None:
            pipeline.tick()
        if reports is None or (last[0] is not None and now() - last[0] < every_s):
            return
        last[0] = now()
        if reports.has_unfinished():
            if pipeline is not None:
                pipeline.sweep_closed()
            reports.sweep()
    return tick


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="AI Core service: ingestion, live pipeline, reports and read API")
    ap.add_argument("--once", action="store_true", help="ingest what is complete, run the hooks, exit (no API)")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    settings, svc = Settings.from_env(), ServiceSettings.from_env()
    for w in settings.config_warnings + svc.warnings:
        log.warning("config %s; default used", w)
    settings.database_path.parent.mkdir(parents=True, exist_ok=True)
    conn = connect(settings.database_path)
    init_schema(conn)
    follower, pipeline, reports, api_ctx = build(settings, svc, conn)
    if pipeline is not None:
        _ = pipeline.router                                  # load the model once at start-up (Phase 9)
        pipeline.sweep_closed()
    if reports is not None:
        reports.sweep()
    log.info("ai-core service started mode=%s requested=%s policy=%s reports=%s",
             pipeline.mode if pipeline else MODE_OFF, svc.mode, svc.policy, svc.reports_enabled)
    if args.once:
        follower.replay()
        if pipeline is not None:
            pipeline.close()
        return 0
    if svc.api_token_required and not svc.api_token:
        log.error("AI_CORE_API_TOKEN is not set: the read API refuses every request (503) until it is configured")
    srv, _ = serve_in_thread(api_ctx, svc.api_host, svc.api_port)
    stop = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop.set())
    try:
        follower.run(stop, settings.poll_interval_s, on_tick=make_tick(pipeline, reports))
    finally:
        srv.shutdown()
        if pipeline is not None:
            pipeline.close()                                 # last results, final save and checkpoint (act-learn)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
