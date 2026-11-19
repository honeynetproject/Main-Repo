"""AI Core service (audit F-01/F-03, D-173, D-179): ``python -m ai_core.service``.

One process (D-006), one database writer (D-042): the Phase 7 follower ingests Cowrie's log; after every
committed batch the live pipeline (``ai_core.orchestrator``) and the report sweep (``ai_core.reports``) run in the
follower's thread on the same connection; the read API (``ai_core.api``) serves ``/api/v1`` from read-only
connections in its own threads. ``python -m ai_core.ingest`` remains the Phase 7 ingestion-only command.

Environment (validated; invalid values fall back to the default with a logged warning):

* ``ORCHESTRATOR_MODE`` off | shadow | act (default shadow: classify and decide, never submit);
* ``POLICY_PATH`` (default ``deploy/policy/rb2_policy_table.json``), ``CHECKPOINT_FIRST_COMMANDS`` (15);
* ``CONTROLLER_URL`` (e.g. ``http://controller:9000``) and ``CONTROLLER_API_TOKEN``: needed for ``act``;
* ``REPORTS_ENABLED`` (1), ``REPORT_DIR`` (``reports/generated``);
* ``API_HOST`` (0.0.0.0), ``API_PORT`` (8000), ``AI_CORE_API_TOKEN`` (bearer token, required: without it the API
  answers 503 to every request; ``AI_CORE_API_ALLOW_NO_TOKEN=1`` opts out explicitly, re-audit R-07);
* ``GUARD_DB_PATH``: the Safety Guard's store, mounted read-only, shown by the API and in reports;
* plus every Phase 7 setting of ``ai_core.config``.
"""
from __future__ import annotations

import argparse
import logging
import os
import signal
import sqlite3
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional, Tuple

from ai_core.api.server import ApiContext, serve_in_thread
from ai_core.config import Settings
from ai_core.normalizer.follower import LogFollower
from ai_core.orchestrator.checkpoint import DEFAULT_FIRST_COMMANDS, CheckpointPolicy
from ai_core.orchestrator.controller_client import ControllerClient
from ai_core.orchestrator.pipeline import MODE_ACT, MODE_OFF, MODES, LivePipeline, default_router_factory
from ai_core.orchestrator.policy import LivePolicy
from ai_core.persistence import connect, init_schema
from ai_core.reports.service import ReportService

log = logging.getLogger("ai_core.service")


@dataclass(frozen=True)
class ServiceSettings:
    mode: str = "shadow"
    policy_path: Optional[Path] = None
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
    warnings: Tuple[str, ...] = field(default=())

    @classmethod
    def from_env(cls, env=None) -> "ServiceSettings":
        env = os.environ if env is None else env
        w: List[str] = []
        mode = env.get("ORCHESTRATOR_MODE", "shadow").strip().lower()
        if mode not in MODES:
            w.append("ORCHESTRATOR_MODE_invalid")
            mode = "shadow"
        if mode == MODE_ACT and not env.get("CONTROLLER_URL"):
            w.append("ORCHESTRATOR_MODE_act_without_CONTROLLER_URL")
            mode = "shadow"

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
        return cls(mode=mode, policy_path=Path(env["POLICY_PATH"]) if env.get("POLICY_PATH") else None,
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
                   warnings=tuple(w))


def build(settings: Settings, svc: ServiceSettings, conn: sqlite3.Connection, *, router_factory=default_router_factory,
          controller=None):
    """Wire the components (no threads started). Returns (follower, pipeline, reports, api_context)."""
    if controller is None and svc.controller_url:
        controller = ControllerClient(svc.controller_url, token=svc.controller_token)
    api_ctx = ApiContext(settings.database_path, report_dir=svc.report_dir, guard_db_path=svc.guard_db_path,
                         token=svc.api_token, require_token=svc.api_token_required)
    pipeline = None
    if svc.mode != MODE_OFF:
        # re-audit R-06 (D-187): contained sessions get no deception decision
        pipeline = LivePipeline(conn, router_factory=router_factory, policy=LivePolicy.load(svc.policy_path),
                                checkpoint=CheckpointPolicy(svc.first_commands), controller=controller, mode=svc.mode,
                                containment_lookup=api_ctx.containment_of)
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
        st = {"service": "ai-core", "orchestrator_mode": svc.mode, "reports_enabled": svc.reports_enabled}
        if pipeline is not None:
            st["pipeline"] = pipeline.describe()
            health = pipeline.classifier_health()
            st["classifier_mode"] = health["mode"] if health else "not_started"
            st["classifier"] = health
        else:
            st["classifier_mode"] = "unavailable"
        if controller is not None:
            st["controller_status"] = "ok" if controller.health() else "unreachable"
        else:
            st["controller_status"] = "not_configured"
        return st
    api_ctx.status_provider = status
    follower = LogFollower(conn, settings.log_path, batch_lines=settings.batch_lines,
                           inferred_timeout_s=settings.inferred_timeout_s, on_commit=on_commit)
    return follower, pipeline, reports, api_ctx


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
    log.info("ai-core service started mode=%s reports=%s", svc.mode, svc.reports_enabled)
    if args.once:
        follower.replay()
        return 0
    if svc.api_token_required and not svc.api_token:
        log.error("AI_CORE_API_TOKEN is not set: the read API refuses every request (503) until it is configured")
    srv, _ = serve_in_thread(api_ctx, svc.api_host, svc.api_port)
    stop = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop.set())
    try:
        follower.run(stop, settings.poll_interval_s)
    finally:
        srv.shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
