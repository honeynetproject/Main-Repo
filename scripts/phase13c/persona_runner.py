#!/usr/bin/env python3
"""Phase 13C live persona runner (PHASE13C_SPECIFICATION §4; OWNER_TASKS OT-12; D-313). Standard library only.

Drives real SSH sessions against the real Cowrie with personas from ``personas.py`` (copy both files together to
Kali). Each session is ``ssh -tt`` through a pty, as ``scripts/phase13/cowrie_lab_test.py`` does, but it never types
anything the persona did not choose: the end of an answer is found from the shell or password prompt (plus a short
quiet period), not from an extra ``echo <marker>`` command, which Cowrie would log as a command and the agent would
count.

    run --set {train,val,heldout} --sessions N --concurrency K --out DIR [--start I] [--plan FILE]
    map --out DIR                       # (re)join a finished run to Cowrie's log and the guard's records (VM only)

* **Pacing:** at most ``--rate`` new connections per minute from this source (default and hard maximum 20, below
  the guard's connection-flood trigger of 30 in 60 s); the command rate per session is the persona's own (far below
  the 600-per-minute command-flood trigger). The runner never uses port forwarding (the guard's T-PF trigger).
* **Mapping (spec §4):** the local source port is read from ``/proc`` (the ssh child's socket to the Cowrie port)
  and joined to ``cowrie.session.connect`` by ``src_ip``, ``src_port`` and time. Mapping must be 1:1.
* **Credentials** come from the git-ignored ``data/cowrie/etc/userdb.txt`` (or ``--userdb``) and are never printed
  or written: answers to prompts are recorded as ``<answer>``.
* **Output** (git-ignored ``reports/phase13c/``): ``summary.json`` (counts, mapping, pacing, ``guard_triggers``),
  ``sessions.jsonl`` (one record per session: persona, seed, port, times, mapping) and ``transcripts/<i>.json``.
* **Fidelity runs** (``--plan``, VM only): a plan from ``fidelity.py plan`` gives exact (family, seed, split) and a
  fixed schedule ``[k, PROFILE]``; after the persona's k-th line the runner applies PROFILE to the session through
  the extension's control endpoint (token from ``.env`` or ``--env-file``, never printed), as the OT-09 lab tool
  does. Run the agent in ``off`` or ``shadow`` mode for these runs. Plan items without a schedule (the stock plan of
  ``live.py plan stock``) apply nothing.
* **Log rotation:** Cowrie rotates ``cowrie.json`` daily (``cowrie.json.YYYY-MM-DD``); ``map`` and the session lookup
  also read the rotated files written since the run started, so a run across midnight still maps (D-325).
* **Ingestion lag** (``--lag-db``, VM only): every ``--lag-interval`` seconds the runner compares Cowrie's newest
  events with the platform database (read-only) and records the age of the oldest event not yet ingested
  (acceptance plan §8, check 5). ``summary.json`` keeps the samples' maximum.

Every result of this tool is [LAB] only when it ran against the real lab; the unit tests use fakes.
"""
from __future__ import annotations

import argparse
import hashlib
import http.client
import json
import os
import queue
import re
import select
import sqlite3
import sys
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import personas as P  # noqa: E402

RUNNER_VERSION = "cdp-persona-runner-v1"


def _root() -> Path:
    """The repository root on the VM; the current directory when the two files were copied alone (Kali)."""
    try:
        if (HERE.parents[1] / "cowrie").is_dir():
            return HERE.parents[1]
    except IndexError:
        pass
    return Path.cwd()


ROOT = _root()
SSH_HOST, SSH_PORT = "10.77.10.10", 2222
USERDB = ROOT / "data" / "cowrie" / "etc" / "userdb.txt"
COWRIE_LOG = ROOT / "data" / "cowrie" / "var" / "log" / "cowrie" / "cowrie.json"
GUARD_DB = ROOT / "data" / "app" / "state" / "safety_guard" / "guard.sqlite3"
MAX_RATE_PER_MIN = 20
QUIET_S = 0.2                    # no new bytes for this long after a prompt match = the answer is complete
COMMAND_TIMEOUT_S = 30.0         # Profile C: at most 3 s per command; a line has a few commands at most
SHELL_PROMPT = re.compile(rb"[#$] (?:\x1b\[[0-9;?]*[hl])*$")
PASSWORD_PROMPT = re.compile(rb"(?:password|Password)(?: for [^:\r\n]*)?: ?$")
ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
ACTION_FOR = {"SAFE_BASELINE": 1, "PROFILE_A": 2, "PROFILE_B": 3, "PROFILE_C": 4, "PROFILE_D": 5, "PROFILE_E": 6,
              "PROFILE_F": 7, "PROFILE_G": 8}


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def parse_iso(s: str) -> float:
    return datetime.strptime(s, "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=timezone.utc).timestamp()


# ---- pure helpers (unit-tested) --------------------------------------------------------------------------------

def credentials(userdb: Path) -> Tuple[str, str]:
    """First userdb entry with a usable password; ``*`` means any password. Never printed."""
    for line in Path(userdb).read_text().splitlines():
        parts = line.strip().split(":")
        if len(parts) >= 3 and parts[0] and not parts[0].startswith("#"):
            pw = parts[2]
            if pw == "*":
                return parts[0], "cdp-persona-" + uuid.uuid4().hex[:8]
            if pw and not pw.startswith("!") and not pw.startswith("/"):
                return parts[0], pw
    raise SystemExit(f"no usable test credential in {userdb}")


def prompt_kind(buf: bytes) -> Optional[str]:
    """``shell`` or ``password`` when ``buf`` ends in that prompt, else None."""
    tail = buf[-300:]
    if PASSWORD_PROMPT.search(tail):
        return "password"
    if SHELL_PROMPT.search(tail):
        return "shell"
    return None


def extract_output(raw: bytes, sent: str, kind: str) -> str:
    """The answer to one typed line: the stream after the echo of ``sent`` up to the prompt. A password prompt stays
    in the answer (the persona sees it); the shell prompt does not."""
    text = ANSI.sub("", raw.decode("utf-8", "replace")).replace("\r\n", "\n").replace("\r", "")
    lines = text.split("\n")
    if sent and lines and lines[0].rstrip().endswith(sent.strip()):
        lines = lines[1:]
    elif lines and not lines[0].strip():
        lines = lines[1:]
    if kind == "shell" and lines:
        lines = lines[:-1]
    return "\n".join(lines).strip("\n") if kind == "shell" else "\n".join(lines).lstrip("\n")


def local_port_of(pid: int, remote_port: int = SSH_PORT, proc: Path = Path("/proc")) -> Optional[int]:
    """The local TCP port of process ``pid``'s connection to ``remote_port`` (Linux /proc; IPv4)."""
    try:
        inodes = set()
        for fd in (proc / str(pid) / "fd").iterdir():
            try:
                target = os.readlink(fd)
            except OSError:
                continue
            m = re.fullmatch(r"socket:\[(\d+)\]", target)
            if m:
                inodes.add(m.group(1))
        for line in (proc / "net" / "tcp").read_text().splitlines()[1:]:
            f = line.split()
            if len(f) > 9 and f[9] in inodes and int(f[2].split(":")[1], 16) == remote_port:
                return int(f[1].split(":")[1], 16)
    except OSError:
        return None
    return None


class Pacer:
    """At most ``rate`` connection starts per rolling minute, and at least 60/rate seconds between two starts."""

    def __init__(self, rate: int, clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep):
        if not 1 <= rate <= MAX_RATE_PER_MIN:
            raise ValueError(f"rate must be 1..{MAX_RATE_PER_MIN} connections per minute")
        self.rate, self.gap, self.clock, self.sleep = rate, 60.0 / rate, clock, sleep
        self.starts: List[float] = []
        self.lock = threading.Lock()

    def wait(self) -> float:
        with self.lock:
            now = self.clock()
            last = self.starts[-1] if self.starts else None
            window = [s for s in self.starts if now - s < 60.0]
            delay = max(0.0, (last + self.gap - now) if last is not None else 0.0,
                        (window[0] + 60.0 - now) if len(window) >= self.rate else 0.0)
            if delay:
                self.sleep(delay)
            t = self.clock()
            self.starts.append(t)
            self.starts = [s for s in self.starts if t - s < 60.0]
            return t

    def max_per_minute(self) -> int:
        s, best, j = sorted(self.starts), 0, 0
        for i in range(len(s)):
            while s[i] - s[j] >= 60.0:
                j += 1
            best = max(best, i - j + 1)
        return best


# ---- the live ssh driver ----------------------------------------------------------------------------------------

class SshDriver:
    """One pty-driven OpenSSH session (password authentication). ``line``/``answer`` return (output, ms)."""

    def __init__(self, user: str, password: str, host: str = SSH_HOST, port: int = SSH_PORT, timeout: float = 25.0):
        import pty
        argv = ["ssh", "-tt", "-p", str(port), "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
                "-o", "PubkeyAuthentication=no", "-o", "PreferredAuthentications=password,keyboard-interactive",
                "-o", "LogLevel=ERROR", "-o", "ServerAliveInterval=30", "-o", "ClearAllForwardings=yes",
                f"{user}@{host}"]
        pid, fd = pty.fork()
        if pid == 0:
            os.execvp("ssh", argv)
        self.pid, self.fd, self.buf, self.port = pid, fd, b"", port
        self._expect_kind("password", timeout)
        self.local_port = local_port_of(pid, port)
        self._send(password + "\n")
        self._expect_kind("shell", timeout)

    def _send(self, text: str) -> None:
        os.write(self.fd, text.encode())

    def _read(self, timeout: float) -> bytes:
        r, _, _ = select.select([self.fd], [], [], timeout)
        if not r:
            return b""
        try:
            return os.read(self.fd, 65536)
        except OSError:
            return b""

    def _expect_kind(self, want: Optional[str], timeout: float) -> Tuple[bytes, Optional[str]]:
        """Read until the buffer ends in a prompt (``want`` or any) and stays quiet for QUIET_S."""
        deadline, quiet_since = time.monotonic() + timeout, None
        while time.monotonic() < deadline:
            chunk = self._read(0.05)
            if chunk:
                self.buf += chunk
                quiet_since = None
                continue
            if not self.alive():
                break
            kind = prompt_kind(self.buf)
            if kind is not None and (want is None or kind == want):
                quiet_since = quiet_since or time.monotonic()
                if time.monotonic() - quiet_since >= QUIET_S:
                    out, self.buf = self.buf, b""
                    return out, kind
        raise TimeoutError(f"no {want or 'prompt'} within {timeout:.0f} s")

    def line(self, text: str) -> Tuple[str, float, str]:
        started = time.monotonic()
        self._send(text + "\n")
        try:
            raw, kind = self._expect_kind(None, COMMAND_TIMEOUT_S)
        except TimeoutError:
            self._send("\x03")                                   # interrupt; the persona sees what came so far
            raw, kind = self.buf, "shell"
            self.buf = b""
        ms = (time.monotonic() - started - QUIET_S) * 1000.0
        return extract_output(raw, text, kind), max(0.0, ms), kind

    def answer(self, text: str) -> Tuple[str, float, str]:
        out, ms, kind = self.line(text)
        return out, ms, kind

    def close(self, timeout: float = 10.0) -> None:
        if self.alive():
            try:
                self._send("exit\n")
            except OSError:
                pass
            deadline = time.monotonic() + timeout
            while self.alive() and time.monotonic() < deadline:
                self._read(0.2)
        try:
            os.close(self.fd)
        except OSError:
            pass

    def alive(self) -> bool:
        try:
            pid, _ = os.waitpid(self.pid, os.WNOHANG)
            return pid == 0
        except ChildProcessError:
            return False


# ---- the extension's control endpoint (fidelity schedules only) -------------------------------------------------

def read_env(root: Path = ROOT, path: Optional[Path] = None) -> dict:
    env = {}
    path = Path(path) if path else root / ".env"
    if path.is_file():
        for line in path.read_text().splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, _, v = line.partition("=")
                env[k.strip()] = v.strip()
    for k in ("CDP_CONTROL_TOKEN", "CDP_CONTROL_URL"):
        if os.environ.get(k):
            env[k] = os.environ[k]
    return env


class ExtensionApplier:
    """Applies a profile to a live session, as ``scripts/phase13v2/deception_lab_test.py``'s ``Extension.apply``
    (copied with its protocol; bearer token never printed)."""

    def __init__(self, env: dict):
        url = env.get("CDP_CONTROL_URL") or "http://172.28.0.10:2224"
        m = re.match(r"^http://([^/:]+)(?::(\d+))?/?$", url)
        if not m or len(env.get("CDP_CONTROL_TOKEN") or "") < 32:
            raise SystemExit("CDP_CONTROL_URL/CDP_CONTROL_TOKEN missing or invalid (see OT-03)")
        self.host, self.port, self._token = m.group(1), int(m.group(2) or 80), env["CDP_CONTROL_TOKEN"]

    def _call(self, method: str, path: str, body=None):
        data = None if body is None else json.dumps(body).encode()
        headers = {"Authorization": "Bearer " + self._token, "Connection": "close"}
        if data is not None:
            headers.update({"Content-Type": "application/json", "Content-Length": str(len(data))})
        conn = http.client.HTTPConnection(self.host, self.port, timeout=10)
        try:
            conn.request(method, path, body=data, headers=headers)
            resp = conn.getresponse()
            raw = resp.read(1 << 20)
        finally:
            conn.close()
        return resp.status, (json.loads(raw.decode()) if raw.strip() else None)

    def apply(self, sid: str, profile: str) -> dict:
        _, current = self._call("GET", f"/internal/v1/sessions/{sid}/profile")
        previous = current.get("active_profile") if isinstance(current, dict) else None
        did = str(uuid.uuid4())
        status, body = self._call("POST", f"/internal/v1/sessions/{sid}/actions",
                                  {"decision_id": did, "action_id": ACTION_FOR[profile], "parameters": {},
                                   "profile": profile, "previous": previous})
        return {"status": status, "decision_id": did, "code": (body or {}).get("code")}


def session_for_port(log: Path, src_ip: str, port: int, after: float, timeout: float = 10.0) -> Optional[str]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        newest = rotated_logs(log, since=after - 60)[-1:]          # a rotation just after the session started
        for ev in reversed([e for p in newest for e in read_log(p, tail=4000)] + read_log(log, tail=4000)):
            if (ev.get("eventid") == "cowrie.session.connect" and ev.get("src_port") == port
                    and ev.get("src_ip") == src_ip and parse_iso(ev["timestamp"]) >= after - 5):
                return ev.get("session")
        time.sleep(0.3)
    return None


# ---- ingestion lag (acceptance plan §8, check 5) ----------------------------------------------------------------

def ingest_lag(log: Path, db: Path, now: Optional[float] = None, tail: int = 2000) -> Optional[float]:
    """Seconds since the oldest Cowrie event that the platform database has not ingested yet (0.0 when nothing is
    pending); None when either side is unreadable. The database is opened read-only."""
    try:
        conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=5)
        try:
            (newest_us,) = conn.execute("SELECT MAX(timestamp_us) FROM events").fetchone()
        finally:
            conn.close()
    except sqlite3.Error:
        return None
    pending = []
    for ev in read_log(log, tail=tail):
        try:
            t = parse_iso(ev["timestamp"])
        except (KeyError, TypeError, ValueError):
            continue
        if newest_us is None or int(round(t * 1_000_000)) > newest_us:
            pending.append(t)
    now = time.time() if now is None else now
    return round(max(0.0, now - min(pending)), 3) if pending else 0.0


class LagWatch:
    """Samples ``ingest_lag`` every ``interval`` seconds in a daemon thread until ``stop``."""

    def __init__(self, log: Path, db: Path, interval: float = 5.0):
        self.log, self.db, self.interval = Path(log), Path(db), interval
        self.samples: List[Optional[float]] = []
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, daemon=True)

    def _loop(self) -> None:
        while not self._stop.is_set():
            self.samples.append(ingest_lag(self.log, self.db))
            self._stop.wait(self.interval)

    def start(self) -> "LagWatch":
        self._thread.start()
        return self

    def stop(self) -> dict:
        self._stop.set()
        self._thread.join(timeout=self.interval + 10)
        self.samples.append(ingest_lag(self.log, self.db))
        ok = [s for s in self.samples if s is not None]
        return {"interval_s": self.interval, "samples": len(self.samples), "unreadable": len(self.samples) - len(ok),
                "max_pending_age_s": max(ok) if ok else None, "db": str(self.db)}


# ---- one session ------------------------------------------------------------------------------------------------

def run_session(index: int, family: str, seed: int, split: str, driver_factory, *, schedule=None, applier=None,
                cowrie_log: Path = COWRIE_LOG, src_ip: str = SSH_HOST, sleep=time.sleep) -> dict:
    """Run one persona against one session. ``driver_factory()`` returns an object with ``line``, ``answer``,
    ``close`` and ``local_port`` (``SshDriver`` live; fakes in tests)."""
    rec = {"index": index, "family": family, "seed": seed, "split": split, "library": P.LIBRARY_VERSION,
           "runner": RUNNER_VERSION, "started_at": now_iso(), "lines": [], "ok": False, "error": None,
           "schedule": schedule}
    persona = P.Persona(family, seed, split)
    driver = None
    try:
        driver = driver_factory()
        rec["src_port"] = driver.local_port
        step = persona.start()
        k = 0
        while step.kind != "exit":
            if step.think_s:
                sleep(step.think_s)
            sent_at = now_iso()
            if step.kind == "answer":
                out, ms, kind = driver.answer(step.text)
            else:
                out, ms, kind = driver.line(step.text)
            rec["lines"].append({"k": k, "kind": step.kind, "text": "<answer>" if step.kind == "answer" else step.text,
                                 "sent_at": sent_at, "elapsed_ms": round(ms, 3), "prompt": kind, "output": out})
            k += 1
            if schedule is not None and k == schedule[0] and applier is not None:
                sid = session_for_port(cowrie_log, src_ip, rec.get("src_port"), parse_iso(rec["started_at"]))
                rec["schedule_result"] = applier.apply(sid, schedule[1]) if sid else {"status": None,
                                                                                         "code": "session_not_found"}
            step = persona.feed(out, ms)
        if step.think_s:
            sleep(step.think_s)
        rec["lines"].append({"k": k, "kind": "cmd", "text": "exit", "sent_at": now_iso()})
        rec["ok"] = True
    except Exception as e:  # noqa: BLE001 - one failed session never stops the run
        rec["error"] = f"{type(e).__name__}: {str(e)[:200]}"
    finally:
        if driver is not None:
            try:
                driver.close()
            except Exception:  # noqa: BLE001
                pass
    rec["ended_at"] = now_iso()
    rec["persona_trace"] = persona.trace
    return rec


# ---- joining to Cowrie and the guard ----------------------------------------------------------------------------

def read_log(path: Path, tail: Optional[int] = None) -> List[dict]:
    if not Path(path).is_file():
        return []
    lines = Path(path).read_text(errors="replace").splitlines()
    out = []
    for line in (lines[-tail:] if tail else lines):
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out


def rotated_logs(path: Path, since: Optional[float] = None) -> List[Path]:
    """Cowrie's rotated siblings of ``path`` (``cowrie.json.YYYY-MM-DD``), oldest first, modified at or after
    ``since`` (epoch seconds) when given. The live file itself is not included."""
    path = Path(path)
    out = []
    for p in sorted(path.parent.glob(path.name + ".*")):
        try:
            if p.is_file() and (since is None or p.stat().st_mtime >= since):
                out.append(p)
        except OSError:
            continue
    return out


def read_logs(path: Path, since: Optional[float] = None) -> List[dict]:
    """The live log and its rotated siblings modified since ``since``, oldest first (D-325: runs across midnight)."""
    out: List[dict] = []
    for p in rotated_logs(path, since):
        out.extend(read_log(p))
    out.extend(read_log(path))
    return out


def join(records: List[dict], events: List[dict], src_ip: str) -> dict:
    """Map each record to the Cowrie session whose connect has its source port, within [start-5 s, start+30 s]."""
    connects: Dict[int, List[dict]] = {}
    for ev in events:
        if ev.get("eventid") == "cowrie.session.connect" and ev.get("src_ip") == src_ip:
            connects.setdefault(ev.get("src_port"), []).append(ev)
    mapped, used = {}, set()
    for r in records:
        start = parse_iso(r["started_at"])
        hits = [e for e in connects.get(r.get("src_port"), [])
                if start - 5 <= parse_iso(e["timestamp"]) <= start + 30 and e["session"] not in used]
        if len(hits) == 1:
            mapped[r["index"]] = hits[0]["session"]
            used.add(hits[0]["session"])
    by_session: Dict[str, List[dict]] = {}
    for ev in events:
        if ev.get("session") in used:
            by_session.setdefault(ev["session"], []).append(ev)
    return {"mapped": mapped, "events": by_session}


def guard_triggers(db: Path, sessions) -> Optional[int]:
    """Containment records of the guard for these sessions (read-only); None when the database is not readable."""
    if not Path(db).is_file():
        return None
    try:
        conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        try:
            rows = conn.execute("SELECT session_id FROM containment_events").fetchall()
        finally:
            conn.close()
    except sqlite3.Error:
        return None
    wanted = set(sessions)
    return sum(1 for (sid,) in rows if sid in wanted)


def code_sha256() -> dict:
    return {name: hashlib.sha256((HERE / name).read_bytes()).hexdigest() for name in ("persona_runner.py", "personas.py")}


def summarize(out: Path, records: List[dict], pacer_max: Optional[int], *, cowrie_log: Path, guard_db: Path,
              src_ip: str, args: dict, extra: Optional[dict] = None) -> dict:
    starts = [parse_iso(r["started_at"]) for r in records if r.get("started_at")]
    events = read_logs(cowrie_log, since=min(starts) - 86400 if starts else None)
    j = join(records, events, src_ip) if events else {"mapped": {}, "events": {}}
    for r in records:
        r["cowrie_session"] = j["mapped"].get(r["index"])
    ok = sum(r["ok"] for r in records)
    mapped = len(j["mapped"])
    sessions = list(j["mapped"].values())
    summary = {"runner": RUNNER_VERSION, "library": P.LIBRARY_VERSION, "library_sha256": P.library_sha256(),
               "label": "[LAB]" if events else "[LAB] pending mapping (no Cowrie log here; run `map` on the VM)",
               "args": args, "sessions": len(records), "sessions_ok": ok, "mapped": mapped if events else None,
               "mapping_one_to_one": (mapped == len(records) and len(set(sessions)) == mapped) if events else None,
               "max_connections_per_minute": pacer_max, "rate_limit_per_minute": args.get("rate"),
               "guard_triggers": guard_triggers(guard_db, sessions) if events else None,
               "deception_events": sum(sum(1 for e in evs if str(e.get("eventid", "")).startswith("cdp.deception."))
                                       for evs in j["events"].values()),
               "families": {f: sum(1 for r in records if r["family"] == f) for f in P.FAMILIES},
               "errors": [{"index": r["index"], "error": r["error"]} for r in records if r["error"]][:50],
               "code_sha256": code_sha256(), "written_at": now_iso(), **(extra or {})}
    with open(out / "sessions.jsonl", "w") as fh:
        for r in records:
            fh.write(json.dumps({k: v for k, v in r.items() if k not in ("lines", "persona_trace")},
                                sort_keys=True) + "\n")
    (out / "summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n")
    return summary


def run(args, driver_factory=None, *, sleep=time.sleep, clock=time.monotonic) -> dict:
    out = Path(args.out)
    if out.exists() and any(out.iterdir()):
        raise SystemExit(f"{out} is not empty")
    (out / "transcripts").mkdir(parents=True, exist_ok=True)
    extra: dict = {}
    if args.plan:
        raw = Path(args.plan).read_bytes()
        plan = json.loads(raw)
        items = [(it["family"], it["seed"], it["split"], tuple(it["schedule"]) if it.get("schedule") else None)
                 for it in plan["items"]][args.start:args.start + args.sessions]
        extra["plan_sha256"] = hashlib.sha256(raw).hexdigest()
    else:
        items = [(f, s, args.set, None) for f, s, _j in P.instances(args.set, args.sessions, args.start)]
    env_file = getattr(args, "env_file", None)
    needs_applier = any(it[3] is not None for it in items)
    applier = ExtensionApplier(read_env(Path(env_file).parent if env_file else ROOT, env_file)) if needs_applier \
        else None
    lag_db = getattr(args, "lag_db", None)
    watch = LagWatch(Path(args.cowrie_log), Path(lag_db), getattr(args, "lag_interval", 5.0)).start() if lag_db else None
    if driver_factory is None:
        user, password = credentials(Path(args.userdb))
        driver_factory = lambda: SshDriver(user, password, args.host, args.port)  # noqa: E731
    pacer = Pacer(args.rate, clock=clock, sleep=sleep)
    work: "queue.Queue" = queue.Queue()
    for i, it in enumerate(items):
        work.put((args.start + i, it))
    records: List[dict] = []
    lock = threading.Lock()

    def worker():
        while True:
            try:
                idx, (fam, seed, split, sched) = work.get_nowait()
            except queue.Empty:
                return
            pacer.wait()
            rec = run_session(idx, fam, seed, split, driver_factory, schedule=sched, applier=applier,
                              cowrie_log=Path(args.cowrie_log), src_ip=args.src_ip, sleep=sleep)
            (out / "transcripts" / f"{idx:06d}.json").write_text(json.dumps(rec, indent=1) + "\n")
            with lock:
                records.append(rec)

    threads = [threading.Thread(target=worker, daemon=True) for _ in range(max(1, args.concurrency))]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    records.sort(key=lambda r: r["index"])
    if watch is not None:
        extra["ingest_lag"] = watch.stop()
    summary = summarize(out, records, pacer.max_per_minute(), cowrie_log=Path(args.cowrie_log),
                        guard_db=Path(args.guard_db), src_ip=args.src_ip,
                        args={k: (str(v) if isinstance(v, Path) else v) for k, v in vars(args).items()
                              if k not in ("func",)}, extra=extra)
    return summary


def cmd_map(args) -> dict:
    out = Path(args.out)
    records = [json.loads((out / "transcripts" / p.name).read_text()) for p in sorted((out / "transcripts").glob("*.json"))]
    old = json.loads((out / "summary.json").read_text()) if (out / "summary.json").is_file() else {}
    kept = {k: old[k] for k in ("plan_sha256", "ingest_lag") if k in old}
    return summarize(out, records, old.get("max_connections_per_minute"), cowrie_log=Path(args.cowrie_log),
                     guard_db=Path(args.guard_db), src_ip=args.src_ip, args=old.get("args", {}), extra=kept)


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("run", "map"):
        s = sub.add_parser(name)
        s.add_argument("--out", required=True, type=Path)
        s.add_argument("--cowrie-log", default=str(COWRIE_LOG))
        s.add_argument("--guard-db", default=str(GUARD_DB))
        s.add_argument("--src-ip", default=SSH_HOST, help="this machine's lab address as Cowrie sees it "
                                                          "(10.77.10.10 on the VM, 10.77.10.20 on Kali)")
        if name == "run":
            s.add_argument("--set", required=True, choices=("train", "val", "heldout"))
            s.add_argument("--sessions", required=True, type=int)
            s.add_argument("--concurrency", required=True, type=int)
            s.add_argument("--start", type=int, default=0)
            s.add_argument("--rate", type=int, default=MAX_RATE_PER_MIN)
            s.add_argument("--plan", default=None, help="a fidelity plan (VM only; applies its schedules)")
            s.add_argument("--host", default=SSH_HOST)
            s.add_argument("--port", type=int, default=SSH_PORT)
            s.add_argument("--userdb", default=str(USERDB))
            s.add_argument("--env-file", default=None, help="the .env holding CDP_CONTROL_TOKEN/URL for --plan "
                                                            "schedules (default: the repository's .env)")
            s.add_argument("--lag-db", default=None, help="the platform database, read-only, for the ingestion-lag "
                                                          "samples (VM only)")
            s.add_argument("--lag-interval", type=float, default=5.0)
    return ap


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    if args.cmd == "run" and not 1 <= args.concurrency <= 16:
        raise SystemExit("--concurrency must be 1..16")
    summary = run(args) if args.cmd == "run" else cmd_map(args)
    n = summary["sessions"]
    mapped = summary["mapped"]
    print(f"sessions ok {summary['sessions_ok']}/{n}, mapped {'?' if mapped is None else mapped}/{n}, "
          f"guard_triggers {summary['guard_triggers']}")
    return 0 if summary["sessions_ok"] == n else 1


if __name__ == "__main__":
    sys.exit(main())
