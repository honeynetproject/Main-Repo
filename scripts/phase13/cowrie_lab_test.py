#!/usr/bin/env python3
"""Phase 13 owner-run lab tests for the Cowrie extension (design v3 section 10: N1-N6, L1-L7, B1-B14).

Runs against the real deployment; nothing here is simulated. Subcommands:

  On Kali (standard library only; copy this one file over):
    python3 cowrie_lab_test.py kali [--out phase13_kali_network.json]                      # N2, N3

  On the Ubuntu VM, from the repository root, after `docker compose up -d cowrie` with the project image:
    .venv/bin/python scripts/phase13/cowrie_lab_test.py vm-network                         # N1 (and N5 on re-run)
    .venv/bin/python scripts/phase13/cowrie_lab_test.py sessions                           # L1, L3, L4, B1-B14, JSONL
    .venv/bin/python scripts/phase13/cowrie_lab_test.py liveness [--minutes 15]            # L5
    .venv/bin/python scripts/phase13/cowrie_lab_test.py restart                            # L6 (interactive step)
    .venv/bin/python scripts/phase13/cowrie_lab_test.py import-kali phase13_kali_network.json

`scripts/phase13/cowrie_lab_check.sh` (sudo) records N4/N6 facts. The token and URL come from the
environment or `.env` (CDP_CONTROL_TOKEN, CDP_CONTROL_URL); SSH test credentials come from the
git-ignored data/cowrie/etc/userdb.txt. Neither is printed. Raw session output goes to the
git-ignored reports/phase13/; docs/phases/evidence/phase13_cowrie_lab.json receives pass/fail
summaries only, and only from real runs.

The test commands never make the honeypot contact anything: the five egress commands are invoked
without arguments (they print usage), and the in-container reach test targets only the extension's
own address, which Cowrie 3.1.5 refuses as a non-global address anyway (cowrie/core/network.py).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import select
import socket
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
REPORTS = ROOT / "reports" / "phase13"
EVIDENCE = ROOT / "docs" / "phases" / "evidence" / "phase13_cowrie_lab.json"
COWRIE_LOG = ROOT / "data" / "cowrie" / "var" / "log" / "cowrie" / "cowrie.json"
USERDB = ROOT / "data" / "cowrie" / "etc" / "userdb.txt"
TEMPLATES = ROOT / "cowrie" / "extension" / "templates" / "profile_g"
SSH_HOST, SSH_PORT = "10.77.10.10", 2222
EXTENSION_ADDR = "172.28.0.10"

# no-argument output signature of each egress command (stock Cowrie 3.1.5)
EGRESS_SIGNATURE = {"wget": "Usage: wget", "dget": "Usage: wget", "curl": "curl: try 'curl --help'",
                    "nc": "usage: nc", "netcat": "usage: nc", "tftp": "usage: tftp", "ftpget": "Usage: ftpget"}
EGRESS_PATHS = {"wget": "/usr/bin/wget", "dget": "/usr/bin/dget", "curl": "/usr/bin/curl", "tftp": "/usr/bin/tftp",
                "ftpget": "/usr/bin/ftpget", "nc": ["/bin/nc", "/usr/bin/nc"], "netcat": "/bin/netcat"}
G_COMMANDS = ["uptime", "w", "last", "dmesg", "lscpu", "nproc"]
STATIC_V = ["uname -a", "id", "nproc", "lscpu", "dmesg"]


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ---- Kali (standard library only) -------------------------------------------------------------------

def tcp_probe(host: str, port: int, timeout: float = 3.0) -> str:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        s.connect((host, port))
        return "open"
    except ConnectionRefusedError:
        return "refused"
    except socket.timeout:
        return "timeout"
    except OSError as e:
        return f"error:{e.errno}"
    finally:
        s.close()


def cmd_kali(args) -> int:
    results = {"test": "N2/N3", "run_at": now_iso(), "host": socket.gethostname(), "probes": []}
    for host, port, expect in ((SSH_HOST, 2222, {"open"}), (SSH_HOST, 2224, {"refused", "timeout"}),
                               (EXTENSION_ADDR, 2224, {"timeout", "error:101", "error:113", "refused"})):
        r = tcp_probe(host, port)
        ok = r in expect
        results["probes"].append({"target": f"{host}:{port}", "result": r, "expected": sorted(expect), "pass": ok})
    results["routed_probe_note"] = ("N3 routed variant: add a temporary route on Kali (ip route add 172.28.0.0/24 via "
                                    "10.77.10.10), re-run this subcommand with --label routed, then remove the route")
    results["label"] = args.label
    results["pass"] = all(p["pass"] for p in results["probes"])
    Path(args.out).write_text(json.dumps(results, indent=2) + "\n")
    print(json.dumps(results, indent=2))
    return 0 if results["pass"] else 1


# ---- VM helpers -----------------------------------------------------------------------------------------

def read_env() -> dict:
    env = {}
    path = ROOT / ".env"
    if path.is_file():
        for line in path.read_text().splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, _, v = line.partition("=")
                env[k.strip()] = v.strip()
    for k in ("CDP_CONTROL_TOKEN", "CDP_CONTROL_URL"):
        if os.environ.get(k):
            env[k] = os.environ[k]
    return env


def credentials():
    """First userdb entry with a literal password; '*' means any password. Never printed."""
    for line in USERDB.read_text().splitlines():
        parts = line.strip().split(":")
        if len(parts) >= 3 and parts[0] and not parts[0].startswith("#"):
            pw = parts[2]
            if pw == "*":
                return parts[0], "cdp-lab-" + uuid.uuid4().hex[:8]
            if pw and not pw.startswith("!") and not pw.startswith("/"):
                return parts[0], pw
    raise SystemExit("no usable test credential in data/cowrie/etc/userdb.txt")


class SshSession:
    """A pty-driven OpenSSH client session against Cowrie (password auth)."""
    PROMPT = re.compile(rb"[#$] $")

    def __init__(self, user: str, password: str, *, command: str | None = None, timeout: float = 25.0):
        import pty
        argv = ["ssh", "-tt", "-p", str(SSH_PORT), "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
                "-o", "PubkeyAuthentication=no", "-o", "PreferredAuthentications=password,keyboard-interactive",
                "-o", "LogLevel=ERROR", "-o", "ServerAliveInterval=30", f"{user}@{SSH_HOST}"]
        if command is not None:
            argv.append(command)
        pid, fd = pty.fork()
        if pid == 0:
            os.execvp("ssh", argv)
        self.pid, self.fd, self.buf = pid, fd, b""
        self.expect(re.compile(rb"assword:"), timeout)
        self.send(password + "\n")
        if command is None:
            self.expect(self.PROMPT, timeout)

    def send(self, text: str) -> None:
        os.write(self.fd, text.encode())

    def read_some(self, timeout: float) -> bytes:
        r, _, _ = select.select([self.fd], [], [], timeout)
        if not r:
            return b""
        try:
            return os.read(self.fd, 65536)
        except OSError:
            return b""

    def expect(self, pattern, timeout: float) -> bytes:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if pattern.search(self.buf):
                out, self.buf = self.buf, b""
                return out
            chunk = self.read_some(min(0.5, max(0.01, deadline - time.monotonic())))
            if chunk == b"" and not self.alive():
                break
            self.buf += chunk
        if pattern.search(self.buf):
            out, self.buf = self.buf, b""
            return out
        raise TimeoutError(f"pattern {pattern.pattern!r} not seen; tail={self.buf[-200:]!r}")

    def run(self, command: str, timeout: float = 25.0) -> str:
        marker = f"__CDP_{uuid.uuid4().hex[:10]}__"
        self.send(command + "\n")
        self.send(f"echo {marker}\n")
        raw = self.expect(re.compile(re.escape(marker.encode()) + rb"\r?\n.*?[#$] $", re.S), timeout)
        text = raw.decode("utf-8", "replace").replace("\r\n", "\n").replace("\r", "")
        lines = text.split("\n")
        start = next((i for i, ln in enumerate(lines) if ln.rstrip().endswith(command.strip())), -1)
        end = next(i for i, ln in enumerate(lines) if ln.rstrip().endswith(f"echo {marker}"))
        return "\n".join(lines[start + 1:end]).strip("\n")

    def read_until_exit(self, timeout: float) -> str:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline and self.alive():
            self.buf += self.read_some(0.5)
        self.buf += self.read_some(0.2)
        return self.buf.decode("utf-8", "replace").replace("\r\n", "\n")

    def alive(self) -> bool:
        try:
            pid, _ = os.waitpid(self.pid, os.WNOHANG)
            return pid == 0
        except ChildProcessError:
            return False

    def close(self) -> None:
        if self.alive():
            try:
                self.send("exit\n")
            except OSError:
                pass
            deadline = time.monotonic() + 5
            while self.alive() and time.monotonic() < deadline:
                self.read_some(0.2)
        try:
            os.close(self.fd)
        except OSError:
            pass


def find_session_id(marker: str, timeout: float = 10.0) -> str:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if COWRIE_LOG.is_file():
            for line in reversed(COWRIE_LOG.read_text(errors="replace").splitlines()[-2000:]):
                if marker in line:
                    try:
                        ev = json.loads(line)
                    except ValueError:
                        continue
                    if ev.get("eventid") == "cowrie.command.input" and marker in str(ev.get("input")):
                        return ev["session"]
        time.sleep(0.5)
    raise TimeoutError(f"session marker {marker} not found in {COWRIE_LOG}")


def open_session(user, password) -> tuple:
    s = SshSession(user, password)
    marker = f"CDP-ID-{uuid.uuid4().hex[:12]}"
    s.run(f"echo {marker}")
    return s, find_session_id(marker)


def log_events(sid: str) -> list:
    out = []
    if COWRIE_LOG.is_file():
        for line in COWRIE_LOG.read_text(errors="replace").splitlines():
            if sid in line:
                try:
                    ev = json.loads(line)
                except ValueError:
                    continue
                if ev.get("session") == sid:
                    out.append(ev)
    return out


def make_controller(env, sessions):
    sys.path.insert(0, str(ROOT))
    import controller as C
    from controller.cowrie_http_adapter import CowrieHttpAdapter
    adapter = CowrieHttpAdapter(env.get("CDP_CONTROL_URL") or f"http://{EXTENSION_ADDR}:2224", env.get("CDP_CONTROL_TOKEN"),
                                timeout_s=5.0)
    status = C.StaticSessionStatus({sid: "active" for sid in sessions})
    ctrl = C.RLController(adapter, session_status=status, audit=C.MemoryAuditSink())
    return C, adapter, status, ctrl


def submit(ctrl, sid: str, action_id: int):
    from ai_core.rl.controller_port import ActionRequest
    did = str(uuid.uuid4())
    req = ActionRequest(decision_id=did, idempotency_key="cdp-lab-" + did, session_id=sid, state_id=0, action_id=action_id,
                        requested_at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
                        reason_codes=("phase13_lab",))
    return ctrl.submit(req)


def norm_lines(text: str) -> list:
    return [ln.rstrip() for ln in text.replace("\r", "").split("\n")]


# Set/reset-mode sequences (CSI ... h / l) change no text. Cowrie's shell writes ESC[4l (insert mode off) before
# each command's output and ESC[4h before its prompt, so SshSession.run output starts with ESC[4l. Every other
# control sequence or character (cursor movement, erase, colour, backspace, ...) can change what the terminal
# shows, so it is kept and still makes a template comparison fail.
MODE_SEQUENCE_RE = re.compile(r"\x1b\[[0-9;?]*[hl]")


def screen_lines(text: str) -> list:
    """Output as compared with a PROFILE_G template: norm_lines after removing set/reset-mode sequences."""
    return norm_lines(MODE_SEQUENCE_RE.sub("", text))


def matches_template(output: str, template: str) -> bool:
    """The PROFILE_G rule of L3.G and L5.1: the output is exactly the template, line for line (norm_lines),
    once set/reset-mode sequences are removed. Nothing else is relaxed."""
    return screen_lines(output) == norm_lines(template.rstrip("\n"))


def mask(text: str) -> str:
    return re.sub(r"\d", "#", text)


B6_COMMAND = "wget &"


def b6_event_evidence(s1_events: list, s2_events: list, command: str = B6_COMMAND) -> dict:
    """B6 from Cowrie's JSONL events (one session's events per list), matching `input` exactly.

    Stock Cowrie dispatches a backgrounded `wget &` without printing the usage line, so the terminal signature
    used for the other B checks cannot tell "suppressed" from "ran" here. Cowrie's own dispatcher records it:
    cowrie.command.failed for the input when no command was found (SAFE_BASELINE hides wget in S1), none when
    the command was found (stock S2). This says nothing about whether any network activity succeeded.
    """
    def seen(events, eventid):
        return any(e.get("eventid") == eventid and e.get("input") == command for e in events)

    obs = {"s1_input": seen(s1_events, "cowrie.command.input"), "s1_failed": seen(s1_events, "cowrie.command.failed"),
           "s2_input": seen(s2_events, "cowrie.command.input"), "s2_failed": seen(s2_events, "cowrie.command.failed")}
    return {**obs, "pass": obs["s1_input"] and obs["s1_failed"] and obs["s2_input"] and not obs["s2_failed"]}


class Checks:
    def __init__(self, name):
        self.name, self.items = name, []

    def add(self, cid: str, desc: str, ok: bool, **detail):
        self.items.append({"id": cid, "check": desc, "pass": bool(ok), **detail})
        print(f"[{'PASS' if ok else 'FAIL'}] {cid} {desc}")
        return ok

    def summary(self) -> dict:
        return {"passed": sum(i["pass"] for i in self.items), "failed": sum(not i["pass"] for i in self.items),
                "checks": [{k: v for k, v in i.items() if k != "raw"} for i in self.items]}


def save(section: str, checks: Checks, raw: dict, extra: dict | None = None) -> int:
    REPORTS.mkdir(parents=True, exist_ok=True)
    (REPORTS / f"cowrie_lab_{section}.json").write_text(json.dumps({"run_at": now_iso(), "raw": raw,
                                                                    "items": checks.items}, indent=2) + "\n")
    evidence = json.loads(EVIDENCE.read_text()) if EVIDENCE.is_file() else {
        "note": "Owner-run lab results against the real deployment (scripts/phase13/cowrie_lab_test.py). Pass/fail only; "
                "raw outputs stay in the git-ignored reports/phase13/."}
    entry = {"run_at": now_iso(), **checks.summary(), **(extra or {})}
    evidence[section] = entry
    EVIDENCE.parent.mkdir(parents=True, exist_ok=True)
    EVIDENCE.write_text(json.dumps(evidence, indent=2) + "\n")
    print(f"{section}: {entry['passed']} passed, {entry['failed']} failed -> {EVIDENCE.relative_to(ROOT)}")
    return 0 if entry["failed"] == 0 else 1


# ---- VM subcommands --------------------------------------------------------------------------------------

def cmd_vm_network(args) -> int:
    import http.client
    env = read_env()
    chk = Checks("network")
    C, adapter, _, _ = make_controller(env, [])
    h = adapter.health(force=True)
    chk.add("N1", "controller reaches the extension at CDP_CONTROL_URL with the token", h is not None)
    if h:
        chk.add("N1b", "hook installed and verified (hook_ok)", h.get("hook_ok") is True, hook_ok=h.get("hook_ok"))
        chk.add("N1c", "bound profiles reported", sorted(h.get("supported_profiles", [])) ==
                ["PROFILE_A", "PROFILE_G", "SAFE_BASELINE"])
        local = {p.stem: __import__("hashlib").sha256(p.read_bytes()).hexdigest() for p in TEMPLATES.glob("*.txt")}
        chk.add("L1", "template hashes in the image equal the repository templates", h.get("template_hashes") == local)
    url = env.get("CDP_CONTROL_URL") or f"http://{EXTENSION_ADDR}:2224"
    host = url.split("//", 1)[1].split(":")[0]
    conn = http.client.HTTPConnection(host, 2224, timeout=5)
    try:
        conn.request("GET", "/internal/v1/health")
        code = conn.getresponse().status
    except OSError as e:
        code = f"error:{e}"
    finally:
        conn.close()
    chk.add("N1d", "request without the token is refused with 401", code == 401, status=code)
    prev_file = REPORTS / "last_instance.json"
    extra = {}
    if h:
        extra = {k: h.get(k) for k in ("instance_id", "extension_version", "extension_commit", "cowrie_version",
                                       "base_image_digest", "started_at", "pinned_getcommand_sha256")}
        if prev_file.is_file():
            prev = json.loads(prev_file.read_text())
            changed = prev.get("instance_id") != h.get("instance_id")
            chk.add("N5", "after recreation the same base URL answers with a new instance_id", changed,
                    previous=prev.get("instance_id"), current=h.get("instance_id"))
        REPORTS.mkdir(parents=True, exist_ok=True)
        prev_file.write_text(json.dumps({"instance_id": h.get("instance_id"), "at": now_iso()}) + "\n")
    return save("network_vm", chk, {"health": h, "unauthenticated_status": code}, extra)


def cmd_sessions(args) -> int:
    env = read_env()
    user, password = credentials()
    chk, raw, b6_terminal = Checks("sessions"), {}, None
    s1, sid1 = open_session(user, password)
    s2, sid2 = open_session(user, password)
    raw["sessions"] = {"S1": sid1, "S2": sid2}
    C, adapter, status, ctrl = make_controller(env, [sid1, sid2])
    templates = {p.stem: p.read_text() for p in TEMPLATES.glob("*.txt")}
    sent = {sid1: 1, sid2: 1}

    def run(sess, sid, command):
        sent[sid] += 2                                   # the command and its end marker
        return sess.run(command)

    try:
        # baseline
        base1 = {c: run(s1, sid1, c) for c in STATIC_V + G_COMMANDS}
        base2 = {c: run(s2, sid2, c) for c in G_COMMANDS}
        egress_stock = {c: run(s2, sid2, c) for c in EGRESS_SIGNATURE}
        chk.add("L3.0", "stock egress commands print their own usage in S2",
                all(EGRESS_SIGNATURE[c] in egress_stock[c] for c in EGRESS_SIGNATURE))
        raw["baseline_S1"], raw["baseline_S2"], raw["egress_stock_S2"] = base1, base2, egress_stock

        # PROFILE_G on S1 only
        r = submit(ctrl, sid1, 8)
        chk.add("L3.G0", "controller applies PROFILE_G to S1 (read-back verified)", r.status == "applied",
                result_code=r.result_code)
        g1 = {c: run(s1, sid1, c) for c in G_COMMANDS}
        g2 = {c: run(s2, sid2, c) for c in G_COMMANDS}
        for c in G_COMMANDS:
            chk.add(f"L3.G.{c}", f"S1 '{c}' prints exactly its template", matches_template(g1[c], templates[c]))
        chk.add("L3.G.args", "S1 'uptime --help' prints the uptime template (arguments ignored)",
                matches_template(run(s1, sid1, "uptime --help"), templates["uptime"]))
        chk.add("L3.G.S2", "S2 keeps stock output for all six while S1 is on PROFILE_G",
                all(not matches_template(g2[c], templates[c]) for c in G_COMMANDS))
        raw["G_S1"], raw["G_S2"] = g1, g2

        # SAFE_BASELINE on S1 only, and the bypass matrix
        r = submit(ctrl, sid1, 1)
        chk.add("L3.S0", "controller applies SAFE_BASELINE to S1", r.status == "applied", result_code=r.result_code)
        run(s1, sid1, "echo wget > /tmp/cdp_dl.sh")
        run(s1, sid1, "chmod +x /tmp/cdp_dl.sh")
        run(s2, sid2, "echo wget > /tmp/cdp_dl.sh")
        run(s2, sid2, "chmod +x /tmp/cdp_dl.sh")
        matrix = []
        for name in EGRESS_SIGNATURE:                                             # B1: bare names and paths
            matrix.append(("B1", name, name))
            paths = EGRESS_PATHS[name] if isinstance(EGRESS_PATHS[name], list) else [EGRESS_PATHS[name]]
            matrix += [("B1", p, name) for p in paths]
        matrix += [("B2", "true; wget", "wget"), ("B3", "true && nc", "nc"), ("B4", "false || curl", "curl"),
                   ("B5", "echo x | nc", "nc"), ("B6", B6_COMMAND, "wget"), ("B7", 'echo "R=$(wget)"', "wget"),
                   ("B7", 'echo "R=`curl`"', "curl"), ("B8", 'bash -c "tftp"', "tftp"), ("B9", 'sh -c "ftpget"', "ftpget"),
                   ("B10", "/tmp/cdp_dl.sh", "wget"), ("B10", "sh /tmp/cdp_dl.sh", "wget"),
                   ("B11", 'bash -c "exec nc"', "nc"), ("B12", "busybox wget", "wget"), ("B12", "/bin/busybox nc", "nc"),
                   ("B13", "sudo wget", "wget"), ("B13", "sudo /usr/bin/curl", "curl")]
        raw["bypass"] = []
        for cid, command, target in matrix:
            out1, out2 = run(s1, sid1, command), run(s2, sid2, command)
            if cid == "B6":                       # sent to both sessions; judged from the JSONL log below
                b6_terminal = {"S1": out1, "S2": out2}
            else:
                sig = EGRESS_SIGNATURE[target]
                ok = sig not in out1 and sig in out2
                chk.add(cid, f"'{command}': suppressed in S1 (SAFE_BASELINE), runs in S2 (stock)", ok)
            raw["bypass"].append({"id": cid, "command": command, "S1": out1, "S2": out2})
        for command in ("nohup wget", "env wget"):                                # B14: not a bypass
            out1, out2 = run(s1, sid1, command), run(s2, sid2, command)
            ok = "Usage: wget" not in out1 and "Usage: wget" not in out2 and mask(out1) == mask(out2)
            chk.add("B14", f"'{command}' never runs its argument (identical in S1 and S2)", ok)
            raw["bypass"].append({"id": "B14", "command": command, "S1": out1, "S2": out2})
        tell1, tell2 = run(s1, sid1, "which wget"), run(s2, sid2, "which wget")
        raw["tells"] = {"which wget S1": tell1, "which wget S2": tell2}
        stock_again = {c: run(s1, sid1, c) for c in G_COMMANDS}
        chk.add("L3.S.G", "SAFE_BASELINE cleared the Profile G templates in S1",
                all(not matches_template(stock_again[c], templates[c]) for c in G_COMMANDS))

        # L4: in-container reach from the stock session S2
        before = adapter.health(force=True) or {}
        out_w = run(s2, sid2, f"wget -O - http://{EXTENSION_ADDR}:2224/internal/v1/health")
        out_n = run(s2, sid2, f"echo GARBAGE | nc {EXTENSION_ADDR} 2224")
        after = adapter.health(force=True) or {}
        prof2 = submit(ctrl, sid2, 2)                          # PROFILE_A on S2: the controller still works
        reached = after.get("unauthorized_total", 0) > before.get("unauthorized_total", 0)
        chk.add("L4", "Cowrie commands inside the honeypot cannot change the registry; the controller keeps working",
                prof2.status == "applied" and (not reached or "401" in out_w),
                reached_endpoint=reached, wget_output=out_w[-200:], nc_output=out_n[-200:])
        raw["L4"] = {"wget": out_w, "nc": out_n, "unauthorized_before": before.get("unauthorized_total"),
                     "unauthorized_after": after.get("unauthorized_total")}

        # PROFILE_A on S1: back to stock
        r = submit(ctrl, sid1, 2)
        chk.add("L3.A0", "controller applies PROFILE_A to S1", r.status == "applied")
        a1 = {c: run(s1, sid1, c) for c in STATIC_V}
        chk.add("L3.A", "S1 static outputs equal its own baseline after PROFILE_A",
                all(norm_lines(a1[c]) == norm_lines(base1[c]) for c in STATIC_V))
        chk.add("L3.A.egress", "egress commands run again in S1 after PROFILE_A",
                EGRESS_SIGNATURE["wget"] in run(s1, sid1, "wget"))

        # exec session: G applied while the remote command sleeps
        marker = f"CDP-ID-{uuid.uuid4().hex[:12]}"
        ex = SshSession(user, password, command=f"echo {marker}; sleep 6; uptime")
        sid3 = find_session_id(marker)
        status.set(sid3, "active")
        r3 = submit(ctrl, sid3, 8)
        out3 = ex.read_until_exit(20)
        chk.add("L3.exec", "an exec session (ssh host 'cmd') gets PROFILE_G after an apply mid-command",
                r3.status == "applied" and templates["uptime"].strip() in out3)
        raw["exec"] = {"session": sid3, "output": out3}

        # close S1: the extension forgets it, S2 is untouched
        s1.close()
        time.sleep(2)
        gone = submit(ctrl, sid1, 8)
        chk.add("L3.close", "after S1 closes the extension reports session_not_found; the controller expires the request",
                gone.status == "expired" and gone.result_code == "session_not_found")
        still = submit(ctrl, sid2, 8)
        chk.add("L3.S2live", "S2 still accepts a profile after S1 closed", still.status == "applied")
    finally:
        for s in (s1, s2):
            try:
                s.close()
            except Exception:  # noqa: BLE001
                pass

    # JSONL audit trail
    time.sleep(2)
    ev1, ev2 = log_events(sid1), log_events(sid2)
    b6 = b6_event_evidence(ev1, ev2)
    obs = {k: b6[k] for k in ("s1_input", "s1_failed", "s2_input", "s2_failed")}
    chk.add("B6", f"'{B6_COMMAND}' is rejected by SAFE_BASELINE in S1 and is not rejected by stock Cowrie in S2 "
            "(JSONL event evidence)", b6["pass"], **obs)
    raw["B6_evidence"] = {"command": B6_COMMAND, "observations": obs, "pass": b6["pass"], "terminal": b6_terminal,
                          "basis": "exact cowrie.command.input / cowrie.command.failed events; not evidence of any "
                                   "download or network connection"}
    inputs1 = sum(e.get("eventid") == "cowrie.command.input" for e in ev1)
    inputs2 = sum(e.get("eventid") == "cowrie.command.input" for e in ev2)
    failed1 = [e.get("input", "") for e in ev1 if e.get("eventid") == "cowrie.command.failed"]
    failed2 = [e.get("input", "") for e in ev2 if e.get("eventid") == "cowrie.command.failed"]
    chk.add("L7.jsonl.input", "every command line typed is in the JSONL log for both sessions",
            inputs1 >= sent[sid1] - 2 and inputs2 >= sent[sid2] - 2, s1_inputs=inputs1, s2_inputs=inputs2)
    chk.add("L7.jsonl.failed", "cowrie.command.failed appears for suppressed commands in S1 and never for egress in S2",
            len(failed1) > 0 and not any(re.match(r"(wget|curl|nc|netcat|tftp|ftpget|dget)\b", f.split("/")[-1]) for f in failed2),
            s1_failed=len(failed1), s2_failed=len(failed2))
    chk.add("L7.jsonl.closed", "S1 has a cowrie.session.closed event", any(e.get("eventid") == "cowrie.session.closed" for e in ev1))
    raw["controller_audit"] = ctrl.audit.records
    return save("sessions", chk, raw, {"sessions": {"S1": sid1, "S2": sid2}})


# ---- L5.1 activity-loop diagnostics ---------------------------------------------------------------------
# These only describe a minute; the pass rule is matches_template, every minute.

CONTROL_RE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b[0-~]|[\x00-\x08\x0b-\x1f\x7f]")


def control_sequences(text: str) -> list:
    """Terminal control sequences and control characters in `text`, first-seen order (JSON shows them escaped)."""
    return list(dict.fromkeys(CONTROL_RE.findall(text)))


def first_difference(expected: list, actual: list) -> dict | None:
    """First differing line (1-based) of two norm_lines lists; None means both have the same lines."""
    for i in range(max(len(expected), len(actual))):
        e = expected[i] if i < len(expected) else None
        a = actual[i] if i < len(actual) else None
        if e != a:
            return {"line": i + 1, "expected": e, "actual": a}
    return None


def liveness_activity(session, expected: str, minutes: int, *, command: str = "uptime", interval_s: float = 60.0,
                      sleep=None, clock=None, stamp=None, log=print) -> dict:
    """L5.1: run `command` once a minute and compare its output with the PROFILE_G template, minute by minute.

    The acceptance rule: every minute's output must be exactly the template (matches_template, which removes only
    set/reset-mode sequences such as ESC[4l). A mismatch is recorded and the loop goes on, as before. An exception
    (TimeoutError included) or an exited ssh process stops the loop at that minute and fails L5.1; before these
    diagnostics that aborted the whole run unrecorded. Each minute records when it ran, the output, whether the
    ssh process was alive afterwards and any error; a failed minute also records the expected text, the first
    differing line (as compared), every control sequence in the raw output and whether removing all of them would
    have matched (a hint only, never a pass). Raw text goes only to the git-ignored report (Checks keeps it under
    "raw").
    """
    sleep, clock, stamp = sleep or time.sleep, clock or time.monotonic, stamp or now_iso
    want = norm_lines(expected.rstrip("\n"))
    records, aborted, t0 = [], None, clock()
    for m in range(1, minutes + 1):
        sleep(interval_s)
        rec = {"minute": m, "at": stamp(), "elapsed_s": round(clock() - t0, 1), "command": command}
        actual, error = None, None
        if not session.alive():
            error = {"kind": "ssh_exited", "type": None, "message": "the ssh process had exited before the command was sent"}
        else:
            try:
                actual = session.run(command)
            except TimeoutError as e:
                error = {"kind": "timeout", "type": type(e).__name__, "message": str(e)}
            except Exception as e:  # noqa: BLE001 - recorded for the report; the loop stops at this minute
                error = {"kind": "exception", "type": type(e).__name__, "message": str(e)}
        ok = error is None and matches_template(actual, expected)
        rec.update({"pass": ok, "ssh_alive": session.alive(), "actual": actual, "error": error})
        if not ok:
            rec["expected"] = expected.rstrip("\n")
            if actual is not None:
                rec["first_difference"] = first_difference(want, screen_lines(actual))
                rec["control_sequences"] = control_sequences(actual)
                rec["equal_ignoring_control_sequences"] = norm_lines(CONTROL_RE.sub("", actual)) == want
        records.append(rec)
        head = f"[L5.1] minute {m}/{minutes} +{rec['elapsed_s']:.0f}s"
        if ok:
            log(f"{head}: template matched, ssh alive={rec['ssh_alive']}")
        else:
            why = error["kind"] if error else "output differs from the template"
            log(f"{head}: FAIL ({why}), ssh alive={rec['ssh_alive']}")
            log(f"    expected: {rec['expected']!r}"[:400])
            if actual is not None:
                log(f"    actual:   {actual!r}"[:400])
                log(f"    first difference: {rec['first_difference']}"[:400])
                log(f"    control sequences: {rec['control_sequences']!r}; equal without them: "
                    f"{rec['equal_ignoring_control_sequences']}")
            if error:
                log(f"    {error['type'] or error['kind']}: {error['message']}"[:400])
        if error:
            aborted = {"minute": m, "kind": error["kind"]}
            break
    failed = [r["minute"] for r in records if not r["pass"]]
    return {"pass": len(records) == minutes and not failed, "first_failed_minute": failed[0] if failed else None,
            "failed_minutes": failed, "aborted": aborted, "minutes_run": len(records),
            "expected": expected.rstrip("\n"), "minutes": records}


def cmd_liveness(args) -> int:
    env = read_env()
    user, password = credentials()
    chk = Checks("liveness")
    s, sid = open_session(user, password)
    C, adapter, status, ctrl = make_controller(env, [sid])
    template = (TEMPLATES / "uptime.txt").read_text()
    r = submit(ctrl, sid, 8)
    chk.add("L5.0", "PROFILE_G applied", r.status == "applied")
    minutes = int(args.minutes)
    act = liveness_activity(s, template, minutes)
    chk.add("L5.1", f"PROFILE_G stays in effect through {minutes} minutes of activity (beyond 2 x idle_timeout)",
            act["pass"], first_failed_minute=act["first_failed_minute"], failed_minutes=act["failed_minutes"],
            minutes_run=act["minutes_run"], aborted=act["aborted"], raw=act)
    if act["aborted"]:
        # Previously this path raised out of the loop and L5.2/L5.3 were never reached; they still never pass on it.
        why = f"not evaluated: the activity phase stopped at minute {act['aborted']['minute']} ({act['aborted']['kind']})"
        chk.add("L5.2", "an idle session is closed by Cowrie's idle timeout", False, not_evaluated=why)
        chk.add("L5.3", "after the idle close the extension no longer holds the session", False, not_evaluated=why)
        s.close()
        return save("liveness", chk, {"session": sid, "tail": ""})
    out = s.read_until_exit(args.idle_wait)
    chk.add("L5.2", "an idle session is closed by Cowrie's idle timeout", not s.alive())
    time.sleep(3)
    gone = submit(ctrl, sid, 1)
    chk.add("L5.3", "after the idle close the extension no longer holds the session",
            gone.result_code == "session_not_found")
    s.close()
    return save("liveness", chk, {"session": sid, "tail": out[-300:]})


def cmd_restart(args) -> int:
    env = read_env()
    user, password = credentials()
    chk = Checks("restart")
    s, sid = open_session(user, password)
    C, adapter, status, ctrl = make_controller(env, [sid])
    r = submit(ctrl, sid, 8)
    i1 = adapter.instance_id()
    chk.add("L6.0", "PROFILE_G applied before the restart", r.status == "applied", instance_before=i1)
    input("Now run on this VM:  sudo docker compose up -d --force-recreate cowrie\n"
          "wait until it is up, then press Enter here... ")
    time.sleep(3)
    h = adapter.health(force=True)
    i2 = h.get("instance_id") if h else None
    chk.add("L6.1", "the extension answers at the same base URL with a new instance_id", bool(h) and i2 != i1,
            instance_after=i2)
    gone = submit(ctrl, sid, 8)
    chk.add("L6.2", "the pre-restart session is expired as session_not_found, never applied",
            gone.status == "expired" and gone.result_code == "session_not_found")
    chk.add("L6.3", "the controller recorded the instance change and reset its state",
            any(rec.get("record") == "adapter_instance_changed" for rec in ctrl.audit.records)
            and ctrl.profile_state(sid).source == "reset_after_adapter_restart")
    chk.add("L6.4", "the pre-restart session has a cowrie.session.closed event (graceful stop)",
            any(e.get("eventid") == "cowrie.session.closed" for e in log_events(sid)))
    s.close()
    s2, sid2 = open_session(user, password)
    status.set(sid2, "active")
    fresh = submit(ctrl, sid2, 1)
    chk.add("L6.5", "a new session after the restart is applied normally", fresh.status == "applied")
    s2.close()
    return save("restart", chk, {"session": sid, "instances": [i1, i2], "audit": ctrl.audit.records})


def cmd_import_kali(args) -> int:
    data = json.loads(Path(args.file).read_text())
    chk = Checks("network_kali")
    for p in data.get("probes", []):
        chk.add("N2" if p["target"].startswith(SSH_HOST) else "N3", f"Kali -> {p['target']}: {p['result']}", p["pass"])
    return save(f"network_kali_{data.get('label') or 'direct'}", chk, data)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    k = sub.add_parser("kali")
    k.add_argument("--out", default="phase13_kali_network.json")
    k.add_argument("--label", default="direct")
    sub.add_parser("vm-network")
    sub.add_parser("sessions")
    lv = sub.add_parser("liveness")
    lv.add_argument("--minutes", type=int, default=15)
    lv.add_argument("--idle-wait", type=float, default=240.0)
    sub.add_parser("restart")
    ik = sub.add_parser("import-kali")
    ik.add_argument("file")
    args = ap.parse_args(argv)
    return {"kali": cmd_kali, "vm-network": cmd_vm_network, "sessions": cmd_sessions, "liveness": cmd_liveness,
            "restart": cmd_restart, "import-kali": cmd_import_kali}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
