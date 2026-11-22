#!/usr/bin/env python3
"""CDP firewall executor (audit F-02, D-034, D-035): a restricted systemd service, standard library only.

Listens on a Unix socket (default ``/run/cdp-firewall/executor.sock``, mode 0660, group ``cdp-firewall``) and accepts
one JSON line per connection. Fixed operations only - there is no way to pass firewall text, a command or a port:

* ``health``                         -> backend status and the number of blocked addresses;
* ``block_source_ip`` {ip, request_id, session_id} -> add ``ip`` to the ``cdp_blocked`` set and VERIFY it;
* ``unblock_source_ip`` {ip, request_id}           -> remove it and verify;
* ``list_blocked``                   -> the addresses in the set.

Scope (D-035): one ipset (``cdp_blocked``, hash:ip, IPv4) and one rule in ``DOCKER-USER`` that drops TCP packets to
Cowrie's published SSH service (``-d 172.28.0.10 -p tcp --dport 2222``) from addresses in the set. Nothing else on
the host is touched: the VM's own interfaces, routes and its connection to the host are outside its reach.
Validation: IPv4 only, inside ``--attacker-net`` (default 10.77.10.0/24), never inside a ``--protected`` network,
at most ``--max-blocked`` addresses. Every request and result is appended (fsync) to the audit log.

Persistence (R-11, D-291): every verified block and unblock updates ``--state`` (default
``/var/lib/cdp-firewall/blocked.json``, written atomically). At start the executor re-applies each persisted block and
audits the result (``restore``). ``health`` reports ``persisted`` (blocks the executor should hold) and ``missing``
(persisted blocks that are not in the set now): a block that could not be restored is explicitly marked missing, and
``deploy/reboot_check.sh`` fails on it. An unreadable state file is moved aside to ``<state>.unreadable`` and audited.
"""
from __future__ import annotations

import argparse
import grp
import ipaddress
import json
import logging
import os
import socketserver
import subprocess
import threading
from datetime import datetime, timezone
from typing import List, Sequence

SET = "cdp_blocked"
TAG = "cdp-firewall-executor"
DEFAULT_PROTECTED = ("10.77.10.1/32", "10.77.10.10/32", "10.77.20.0/24", "172.28.0.0/24", "192.168.0.0/16",
                     "127.0.0.0/8", "0.0.0.0/32", "255.255.255.255/32")
log = logging.getLogger("cdp-firewall-executor")


class Refused(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


class IpsetBackend:
    """Fixed argv, never a shell. ``run`` is injectable so tests can record the exact commands."""

    def __init__(self, cowrie_ip: str = "172.28.0.10", port: int = 2222, run=None):
        self.cowrie_ip = str(ipaddress.IPv4Address(cowrie_ip))
        self.port = int(port)
        self._run = run or (lambda argv: subprocess.run(argv, capture_output=True, text=True, timeout=10).returncode)

    def rule(self, action: str) -> List[str]:
        return ["iptables", "-w", action, "DOCKER-USER", *(["1"] if action == "-I" else []), "-d", self.cowrie_ip,
                "-p", "tcp", "--dport", str(self.port), "-m", "set", "--match-set", SET, "src",
                "-m", "comment", "--comment", TAG, "-j", "DROP"]

    def setup(self) -> None:
        self._run(["ipset", "create", SET, "hash:ip", "family", "inet", "-exist"])
        if self._run(self.rule("-C")) != 0:
            if self._run(self.rule("-I")) != 0:
                raise RuntimeError("cannot install the DOCKER-USER rule")

    def rule_present(self) -> bool:
        return self._run(self.rule("-C")) == 0

    def add(self, ip: str) -> None:
        self._run(["ipset", "add", SET, ip, "-exist"])

    def remove(self, ip: str) -> None:
        self._run(["ipset", "del", SET, ip, "-exist"])

    def contains(self, ip: str) -> bool:
        return self._run(["ipset", "test", SET, ip]) == 0

    def members(self) -> List[str]:
        out = subprocess.run(["ipset", "list", SET, "-output", "plain"], capture_output=True, text=True, timeout=10)
        lines, seen = out.stdout.splitlines(), False
        res = []
        for line in lines:
            if line.startswith("Members:"):
                seen = True
                continue
            if seen and line.strip():
                res.append(line.split()[0])
        return res


class FakeBackend:
    """In-memory backend for tests and dry runs; ``fail_add`` simulates a firewall that does not apply."""

    def __init__(self, fail_add: bool = False):
        self.blocked, self.fail_add, self.ready = set(), fail_add, False

    def setup(self):
        self.ready = True

    def rule_present(self):
        return self.ready

    def add(self, ip):
        if not self.fail_add:
            self.blocked.add(ip)

    def remove(self, ip):
        self.blocked.discard(ip)

    def contains(self, ip):
        return ip in self.blocked

    def members(self):
        return sorted(self.blocked)


class Executor:
    def __init__(self, backend, *, attacker_nets: Sequence[str] = ("10.77.10.0/24",),
                 protected: Sequence[str] = DEFAULT_PROTECTED, max_blocked: int = 1024, audit_path=None,
                 state_path=None):
        self.backend = backend
        self.state_path = state_path
        self.attacker = tuple(ipaddress.ip_network(n) for n in attacker_nets)
        self.protected = tuple(ipaddress.ip_network(n) for n in protected)
        self.max_blocked = int(max_blocked)
        self.audit_path = audit_path
        self._lock = threading.Lock()
        self.persisted = self._load_state()          # last: an unreadable file is audited

    def _load_state(self) -> set:
        if not self.state_path or not os.path.exists(self.state_path):
            return set()
        try:
            with open(self.state_path, encoding="utf-8") as f:
                doc = json.load(f)
            return {str(ipaddress.IPv4Address(ip)) for ip in doc["blocked"]}
        except (OSError, ValueError, KeyError, TypeError) as e:
            os.replace(self.state_path, str(self.state_path) + ".unreadable")
            self._audit({"request": {"op": "load_state"}, "reply": {"ok": False, "code": "state_unreadable",
                                                                    "detail": type(e).__name__}})
            return set()

    def _save_state(self) -> None:
        if not self.state_path:
            return
        tmp = str(self.state_path) + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"blocked": sorted(self.persisted)}, f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self.state_path)

    def restore(self) -> dict:
        """Re-apply every persisted block (start-up after a reboot or restart); each result is audited."""
        restored, missing = [], []
        with self._lock:
            for ip in sorted(self.persisted):
                try:
                    self.validate_ip(ip)
                    self.backend.add(ip)
                    ok = self.backend.contains(ip) and self.backend.rule_present()
                except Exception:  # noqa: BLE001 - a block that cannot be restored is reported missing
                    ok = False
                (restored if ok else missing).append(ip)
        reply = {"ok": not missing, "restored": restored, "missing": missing}
        self._audit({"request": {"op": "restore"}, "reply": reply})
        return reply

    def validate_ip(self, value) -> str:
        try:
            addr = ipaddress.ip_address(str(value))
        except ValueError:
            raise Refused("invalid_ip") from None
        if addr.version != 4:
            raise Refused("not_ipv4")
        if any(addr in n for n in self.protected):
            raise Refused("protected_address")
        if not any(addr in n for n in self.attacker):
            raise Refused("outside_attacker_networks")
        return str(addr)

    def _audit(self, record: dict) -> None:
        if not self.audit_path:
            return
        line = json.dumps(dict(record, at=datetime.now(timezone.utc).isoformat()), sort_keys=True) + "\n"
        with open(self.audit_path, "a", encoding="utf-8") as f:
            f.write(line)
            f.flush()
            os.fsync(f.fileno())

    def handle(self, req) -> dict:
        if not isinstance(req, dict):
            return {"ok": False, "code": "malformed_request"}
        op = req.get("op")
        with self._lock:
            try:
                if op == "health":
                    members = set(self.backend.members())
                    reply = {"ok": True, "rule_present": self.backend.rule_present(), "blocked": len(members),
                             "persisted": len(self.persisted), "missing": sorted(self.persisted - members)}
                elif op == "list_blocked":
                    reply = {"ok": True, "blocked": self.backend.members()}
                elif op in ("block_source_ip", "unblock_source_ip"):
                    ip = self.validate_ip(req.get("ip"))
                    if op == "block_source_ip":
                        already = self.backend.contains(ip)
                        if not already and len(self.backend.members()) >= self.max_blocked:
                            raise Refused("block_limit_reached")
                        self.backend.add(ip)
                        verified = self.backend.contains(ip) and self.backend.rule_present()
                        if verified:
                            self.persisted.add(ip)
                            self._save_state()
                        reply = {"ok": verified, "verified": verified, "ip": ip, "already_blocked": already,
                                 "code": "blocked" if verified else "block_not_verified"}
                    else:
                        self.backend.remove(ip)
                        verified = not self.backend.contains(ip)
                        if verified:
                            self.persisted.discard(ip)
                            self._save_state()
                        reply = {"ok": verified, "verified": verified, "ip": ip,
                                 "code": "unblocked" if verified else "unblock_not_verified"}
                else:
                    reply = {"ok": False, "code": "unknown_operation"}
            except Refused as r:
                reply = {"ok": False, "code": r.code}
            except Exception as e:  # noqa: BLE001 - reported to the caller as a failure, never a crash
                reply = {"ok": False, "code": "backend_error", "detail": type(e).__name__}
        self._audit({"request": {k: req.get(k) for k in ("op", "ip", "request_id", "session_id")}, "reply": reply})
        return reply


def make_server(executor: Executor, path: str, *, group: str = None, mode: int = 0o660):
    class Handler(socketserver.StreamRequestHandler):
        def handle(self):
            raw = self.rfile.readline(4096)
            try:
                req = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, ValueError):
                req = None
            self.wfile.write(json.dumps(executor.handle(req), sort_keys=True).encode() + b"\n")

    if os.path.exists(path):
        os.unlink(path)
    srv = socketserver.ThreadingUnixStreamServer(path, Handler)
    srv.daemon_threads = True
    if group:
        os.chown(path, -1, grp.getgrnam(group).gr_gid)
    os.chmod(path, mode)
    return srv


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--socket", default="/run/cdp-firewall/executor.sock")
    ap.add_argument("--group", default="cdp-firewall")
    ap.add_argument("--attacker-net", action="append", default=None)
    ap.add_argument("--protected", action="append", default=None)
    ap.add_argument("--cowrie-ip", default="172.28.0.10")
    ap.add_argument("--max-blocked", type=int, default=1024)
    ap.add_argument("--audit", default="/var/log/cdp-firewall/executor.jsonl")
    ap.add_argument("--state", default="/var/lib/cdp-firewall/blocked.json")
    ap.add_argument("--dry-run", action="store_true", help="in-memory backend; touches no firewall")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    backend = FakeBackend() if args.dry_run else IpsetBackend(args.cowrie_ip)
    backend.setup()
    ex = Executor(backend, attacker_nets=args.attacker_net or ["10.77.10.0/24"],
                  protected=args.protected or DEFAULT_PROTECTED, max_blocked=args.max_blocked, audit_path=args.audit,
                  state_path=None if args.dry_run else args.state)
    log.info("restore %s", ex.restore())
    srv = make_server(ex, args.socket, group=None if args.dry_run else args.group)
    log.info("listening on %s (dry_run=%s)", args.socket, args.dry_run)
    srv.serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
