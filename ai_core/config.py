"""Runtime configuration read from the environment variables already defined
for the ai-core service in compose.yaml (COWRIE_LOG_DIR, DATABASE_DIR).

Numeric settings are validated and clamped (audit F-13): a typo or an out-of-range value never
stops AI Core and never turns the follower into a busy loop; the default (or the nearest bound)
is used instead and the problem is recorded in ``config_warnings``, which ``ai_core.ingest``
logs at start-up (the same pattern as the ClassifierRouter's settings)."""
from __future__ import annotations

import math
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, List, Optional, Tuple

POLL_INTERVAL_DEFAULT_S = 1.0
POLL_INTERVAL_BOUNDS_S = (0.1, 60.0)
BATCH_LINES_DEFAULT = 500
BATCH_LINES_BOUNDS = (1, 100_000)
# D-056 / D-168: a session without a cowrie.session.closed event is closed as ``inferred_timeout``
# once the log has advanced this far past its last activity. Cowrie's interactive_timeout (1200 s,
# D-135) is a hard cap on SSH connection age, so 1200 s plus a 300 s margin can never close a live
# session. 0 disables the policy.
INFERRED_TIMEOUT_DEFAULT_S = 1500.0
INFERRED_TIMEOUT_BOUNDS_S = (0.0, 7 * 86400.0)


def _number(env, name: str, default, cast: Callable, bounds, warnings: List[str]):
    raw = env.get(name)
    if raw is None or str(raw).strip() == "":
        return default
    try:
        value = cast(str(raw).strip())
        if isinstance(value, float) and not math.isfinite(value):
            raise ValueError(name)
    except (TypeError, ValueError):
        warnings.append(f"{name}_invalid")
        return default
    lo, hi = bounds
    if value < lo or value > hi:
        warnings.append(f"{name}_clamped")
        return lo if value < lo else hi
    return value


@dataclass(frozen=True)
class Settings:
    cowrie_log_dir: Path
    cowrie_log_name: str
    database_path: Path
    poll_interval_s: float
    batch_lines: int
    inferred_timeout_s: Optional[float] = INFERRED_TIMEOUT_DEFAULT_S
    config_warnings: Tuple[str, ...] = field(default=())

    @classmethod
    def from_env(cls, env=None) -> "Settings":
        env = os.environ if env is None else env
        warnings: List[str] = []
        db_dir = Path(env.get("DATABASE_DIR", "data/app/db"))
        timeout = _number(env, "SESSION_INFERRED_TIMEOUT_S", INFERRED_TIMEOUT_DEFAULT_S, float,
                          INFERRED_TIMEOUT_BOUNDS_S, warnings)
        return cls(
            cowrie_log_dir=Path(env.get("COWRIE_LOG_DIR", "data/cowrie/var/log/cowrie")),
            cowrie_log_name=env.get("COWRIE_LOG_NAME", "cowrie.json"),
            database_path=db_dir / env.get("DATABASE_FILE", "platform.sqlite3"),
            poll_interval_s=float(_number(env, "FOLLOW_POLL_INTERVAL_S", POLL_INTERVAL_DEFAULT_S, float,
                                          POLL_INTERVAL_BOUNDS_S, warnings)),
            batch_lines=int(_number(env, "FOLLOW_BATCH_LINES", BATCH_LINES_DEFAULT, int, BATCH_LINES_BOUNDS,
                                    warnings)),
            inferred_timeout_s=None if timeout == 0 else float(timeout),
            config_warnings=tuple(warnings),
        )

    @property
    def log_path(self) -> Path:
        return self.cowrie_log_dir / self.cowrie_log_name
