"""Explicit containment configuration (D-033 as decided by D-185). There are no defaults in code: the guard
evaluates nothing until a configuration file is loaded, and every value is validated."""
from __future__ import annotations

import ipaddress
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Tuple

CONFIG_VERSION = "cdp-guard-triggers-v1"


class GuardConfigError(ValueError):
    pass


def _nets(values, what) -> Tuple[ipaddress.IPv4Network, ...]:
    out = []
    for v in values or ():
        try:
            n = ipaddress.ip_network(v, strict=False)
        except ValueError:
            raise GuardConfigError(f"{what}: invalid network {v!r}") from None
        if n.version != 4:
            raise GuardConfigError(f"{what}: IPv4 only")
        out.append(n)
    return tuple(out)


def _int(d, key, lo, hi) -> int:
    v = d.get(key)
    if not (isinstance(v, int) and not isinstance(v, bool) and lo <= v <= hi):
        raise GuardConfigError(f"{key} must be an int in [{lo}, {hi}]")
    return v


@dataclass(frozen=True)
class GuardConfig:
    port_forward_enabled: bool
    connection_flood_count: int
    connection_flood_window_s: int
    command_flood_per_minute: int
    blocklist: Tuple[ipaddress.IPv4Network, ...]
    attacker_networks: Tuple[ipaddress.IPv4Network, ...]
    protected: Tuple[ipaddress.IPv4Network, ...]
    verify_timeout_s: float

    @classmethod
    def from_dict(cls, d: dict) -> "GuardConfig":
        if not isinstance(d, dict) or d.get("version") != CONFIG_VERSION:
            raise GuardConfigError(f"not a {CONFIG_VERSION} document")
        t = d.get("triggers") or {}
        pf, cf, cmd = t.get("port_forward") or {}, t.get("connection_flood") or {}, t.get("command_flood") or {}
        if not isinstance(pf.get("enabled"), bool):
            raise GuardConfigError("triggers.port_forward.enabled must be true or false")
        cfg = cls(port_forward_enabled=pf["enabled"], connection_flood_count=_int(cf, "count", 2, 100000),
                  connection_flood_window_s=_int(cf, "window_s", 1, 86400),
                  command_flood_per_minute=_int(cmd, "per_minute", 10, 1000000),
                  blocklist=_nets(t.get("blocklist", []), "blocklist"),
                  attacker_networks=_nets(d.get("attacker_networks"), "attacker_networks"),
                  protected=_nets(d.get("protected"), "protected"),
                  verify_timeout_s=float(_int(d, "verify_timeout_s", 1, 60)))
        if not cfg.attacker_networks:
            raise GuardConfigError("attacker_networks must name at least one network")
        return cfg

    @classmethod
    def load(cls, path) -> "GuardConfig":
        try:
            return cls.from_dict(json.loads(Path(path).read_text(encoding="utf-8")))
        except (OSError, ValueError) as e:
            if isinstance(e, GuardConfigError):
                raise
            raise GuardConfigError(f"cannot load {path}: {type(e).__name__}") from None

    def blockable(self, ip: str) -> Tuple[bool, str]:
        """(True, '') when this source may be blocked; else (False, reason). The executor re-checks."""
        try:
            addr = ipaddress.ip_address(ip)
        except ValueError:
            return False, "invalid_ip"
        if addr.version != 4:
            return False, "not_ipv4"
        if any(addr in n for n in self.protected):
            return False, "protected_address"
        if not any(addr in n for n in self.attacker_networks):
            return False, "outside_attacker_networks"
        return True, ""
