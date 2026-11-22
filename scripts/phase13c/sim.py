#!/usr/bin/env python3
"""cdp-adaptive-sim-v1: the Phase 13C simulator (PHASE13C_SPECIFICATION §5; D-226; D-312). Every result is [SIM].

One episode is one simulated Cowrie session driven by one persona (``personas.py``). What is real code and what is a
declared model:

* **Deception responses: the extension's own code.** ``cowrie/extension/cdpdeception_core.py`` decides which module
  answers every command (``decide``) and produces every module's text (offline and simulated network, package
  installs, friction, templates, delays, consistency, telemetry caps, content). ``SimShell`` transcribes the glue of
  the Cowrie binding (``cdpdeception_cowrie.Binder.bind`` and its command classes) onto a small virtual filesystem,
  because that glue needs Twisted and Cowrie. The transcription is checked against the binding by tests.
* **Stock responses: recorded outputs.** ``stock_model.json`` (``cdp-sim-stock-v1``, built by ``build-stock``) holds
  stock outputs keyed by normalized command, each labelled with its source: ``lab:`` (sanitized lab transcripts),
  ``cowrie-static:`` (the static output files and command table of the pinned Cowrie 3.1.5, read as text) or
  ``declared:`` (a stand-in, flagged for replacement from the runner's own transcripts before the fidelity gate). A few
  stock commands that only move files around (cd, ls, cat, echo, chmod, ...) run on the virtual filesystem.
* **Agent side: the real code, unchanged.** Events are written as Cowrie JSON lines and normalized by Phase 7's
  ``normalize_line`` into ``events`` rows, so ``ai_core.adaptive`` (features, state, decision points, tracker, agent,
  reward) computes exactly what it computes live. Classification uses the Phase 9 router on its rule fallback at
  the live cadence (the ai-core image has no torch, so live classification is the rule fallback too).
* **Controller and timing: declared models** (``TIMING``): the permitted-action policy is loaded with
  ``controller.policy.load_policy`` from ``deploy/policy/permitted_actions.json``; the validation order, switch limit
  and delay budget follow ``controller/core.py`` (D-239); poll interval and latencies follow the OT-11 measurement
  L15-8 (branch ``phase15-v2-live-loop``, PHASE15_V2_REPORT): event to batch commit median 142 ms (max 267 ms), commit
  to decision 1.3-9.7 ms, decision to applied 17-128 ms. Command response times and the login delay are declared.

Not modelled (declared): concurrency between sessions (episodes are sequential), the Safety Guard (personas stay
below its triggers), container restarts, and Cowrie's 1,200 s session cap (personas end long before it).

    python3 scripts/phase13c/sim.py build-stock --reports ~/projects/Main-Repo/reports
    python3 scripts/phase13c/sim.py episode P1 3 --policy random [--split val] [--events]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import posixpath
import random
import re
import shlex
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
for _p in (str(ROOT), str(ROOT / "cowrie" / "extension"), str(HERE)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import cdpdeception_core as dc  # noqa: E402  (the extension's pure behaviour core)
import personas as P  # noqa: E402
from ai_core.adaptive.actions import ACTION_TO_PROFILE, PROFILE_TO_ACTION  # noqa: E402
from ai_core.adaptive.agent import AgentError, check_permitted  # noqa: E402
from ai_core.adaptive.state import decode  # noqa: E402
from ai_core.adaptive.tracker import TransitionTracker  # noqa: E402
from ai_core.normalizer.normalizer import normalize_line  # noqa: E402
from ai_core.normalizer.schemas import SourceRef  # noqa: E402
from ai_core.sessions.fullsession import build_full_session  # noqa: E402
from controller.policy import load_policy  # noqa: E402

SIM_VERSION = "cdp-adaptive-sim-v1"
STOCK_VERSION = "cdp-sim-stock-v1"
EXTENSION_VERSION = "cdp-cowrie-ext-v3"          # cdpcontrol_core.EXTENSION_VERSION (a test checks they agree)
STOCK_MODEL = HERE / "stock_model.json"
CONTENT_DIR = ROOT / "cowrie" / "extension" / "content"
POLICY_FILE = ROOT / "deploy" / "policy" / "permitted_actions.json"
EPOCH = datetime(2026, 11, 22, tzinfo=timezone.utc).timestamp()
TIMING = {                      # seconds; "measured" = OT-11 L15-8, "declared" = a stand-in until the lab measures it
    "poll_s": 0.25,                         # measured (FOLLOW_POLL_INTERVAL_S, D-284)
    "commit_after_tick_s": (0.005, 0.030),  # declared; with the poll gives event->commit 5-280 ms (measured 142/267)
    "decide_s": (0.0013, 0.0097),           # measured
    "apply_s": (0.017, 0.128),              # measured
    "result_after_apply_s": (0.001, 0.006),  # declared (the worker's return to the tracker)
    "response_s": (0.005, 0.040),           # declared base response time of a command
    "login_s": (0.2, 0.6),                  # declared, connect -> login.success
    "first_tick_phase_s": (0.0, 0.25),      # declared: where the poll grid falls relative to the session
}
LAB_USER = "*"                   # the lab login (data/cowrie/etc/userdb.txt wildcard; lab transcripts show "*")
CLASSIFY_FIRST_COMMANDS = 15     # D-072 cadence as in Phase 15 v2's CheckpointPolicy (rules: re-classify on growth)
ERROR_PREFIX = "-bash: "
AUTH_TRIES = 3                   # cdpdeception_cowrie.AUTH_TRIES
SSH_OPTIONS = "-1246AaCfgKkMNnqsTtVvXxYb:c:D:e:F:i:L:l:m:O:o:p:R:S:w:"    # cdpdeception_cowrie.SSH_OPTIONS
REMOTE_RE = re.compile(r"^(?:([A-Za-z0-9._-]{1,32})@)?([A-Za-z0-9._-]{1,253}|\[[0-9A-Fa-f:.]{2,45}\]):(.*)$")


def sha256_file(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def iso(t: float) -> str:
    return datetime.fromtimestamp(t, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


# ---- the stock model (cdp-sim-stock-v1) --------------------------------------------------------------------------

class StockModel:
    """Command resolution and recorded stock outputs of Cowrie 3.1.5 (see the module docstring)."""

    def __init__(self, doc: dict):
        if doc.get("version") != STOCK_VERSION:
            raise ValueError(f"stock model must be {STOCK_VERSION}")
        self.doc = doc
        self.commands: Dict[str, str] = doc["commands"]            # name or path -> module of the stock class
        self.outputs: Dict[str, dict] = doc["outputs"]             # normalized simple command -> {stdout, exit, source}
        self.files: Dict[str, dict] = doc["files"]                 # stock file path -> {data, source}
        self.dirs = frozenset(doc["dirs"])
        self.path_binaries = frozenset(doc["path_binaries"])       # names found through PATH as plain fs files
        self.sha256 = hashlib.sha256(json.dumps(doc, sort_keys=True).encode()).hexdigest()

    @classmethod
    def load(cls, path: Path = STOCK_MODEL) -> "StockModel":
        return cls(json.loads(Path(path).read_text()))

    def resolve(self, cmd: str, fs: "VFS", cwd: str) -> Optional[str]:
        """The module of the class stock Cowrie resolves for ``cmd`` (``HoneyPotBaseProtocol.getCommand``), or None."""
        if not cmd.strip():
            return None
        if cmd in self.commands:
            return self.commands[cmd]
        if cmd[0] in "./":
            path = fs.resolve(cmd, cwd)
            if path in self.commands:
                return self.commands[path]
            return "cowrie.shell.protocol" if fs.isfile(path) else None       # scriptcmd for a plain file
        return "cowrie.shell.protocol" if cmd in self.path_binaries else None

    def output(self, argv: Sequence[str]) -> Tuple[str, int, str]:
        key = " ".join(argv)
        hit = self.outputs.get(key)
        if hit is None:
            hit = self.outputs.get("@" + argv[0])                  # a per-command default (declared)
        if hit is None and argv[0] in self.outputs and self.outputs[argv[0]]["source"].startswith("cowrie-static"):
            hit = self.outputs[argv[0]]                            # a txtcmd prints the same text for any arguments
        if hit is None:
            return "", 0, "unrecorded"
        return hit["stdout"], hit.get("exit", 0), hit["source"]


# ---- a virtual filesystem ---------------------------------------------------------------------------------------

@dataclass
class VFile:
    data: bytes
    mode: int = 0o644
    reader: Optional[object] = None     # a callable returning the bytes (decoys: emits decoy_access; hosts: E append)


class VFS:
    def __init__(self, stock: StockModel):
        self.dirs = set(stock.dirs)
        self.files: Dict[str, VFile] = {p: VFile(f["data"].encode(), int(f.get("mode", "0644"), 8))
                                        for p, f in stock.files.items()}

    @staticmethod
    def resolve(path: str, cwd: str) -> str:
        path = str(path)
        if path == "~" or path.startswith("~/"):
            path = "/root" + path[1:]
        return posixpath.normpath(path if path.startswith("/") else posixpath.join(cwd, path)).replace("//", "/")

    def isdir(self, p: str) -> bool:
        return p in self.dirs

    def isfile(self, p: str) -> bool:
        return p in self.files

    def exists(self, p: str) -> bool:
        return p in self.dirs or p in self.files

    def listdir(self, d: str) -> List[str]:
        pre = d.rstrip("/") + "/"
        names = {x[len(pre):].split("/", 1)[0] for x in list(self.files) + list(self.dirs)
                 if x.startswith(pre) and x != d}
        return sorted(n for n in names if n)

    def read(self, p: str) -> Optional[bytes]:
        f = self.files.get(p)
        if f is None:
            return None
        return f.reader() if f.reader is not None else f.data

    def write(self, p: str, data: bytes, append: bool = False, mode: int = 0o644) -> bool:
        if posixpath.dirname(p) not in self.dirs:
            return False
        old = self.files.get(p)
        if old is not None and append:
            old.data += data
        else:
            self.files[p] = VFile(data, old.mode if old else mode)
        return True

    def mkdirs(self, p: str) -> None:
        parts = [x for x in p.split("/") if x]
        for i in range(1, len(parts) + 1):
            self.dirs.add("/" + "/".join(parts[:i]))

    def executable(self, p: str) -> bool:
        f = self.files.get(p)
        return f is not None and bool(f.mode & 0o111)


# ---- a line parser (enough for the persona vocabulary) --------------------------------------------------------

@dataclass
class Simple:
    argv: List[str]
    redirects: List[Tuple[str, str]] = field(default_factory=list)    # (">" or ">>", target); fd 2 redirects dropped


def parse_line(line: str) -> List[Tuple[str, List[Simple]]]:
    """[(separator before this pipeline, [simple commands])]; separators ``;``, ``&&``, ``||``; pipes ``|``."""
    lex = shlex.shlex(line, posix=True, punctuation_chars=";&|<>")
    lex.whitespace_split = True
    try:
        tokens = list(lex)
    except ValueError:
        tokens = line.split()
    out, sep, pipe, cur = [], ";", [], Simple([])
    i = 0
    while i < len(tokens):
        t = tokens[i]
        if t in (";", "&&", "||", "&"):
            pipe.append(cur)
            out.append((sep, pipe))
            sep, pipe, cur = (";" if t == "&" else t), [], Simple([])
        elif t == "|":
            pipe.append(cur)
            cur = Simple([])
        elif t in (">", ">>", ">&", "2>", "2>>", "<"):
            target = tokens[i + 1] if i + 1 < len(tokens) else ""
            fd2 = cur.argv and cur.argv[-1] == "2" and t in (">", ">>")
            if fd2:
                cur.argv.pop()
            elif t in (">", ">>"):
                cur.redirects.append((t, target))
            i += 1
        else:
            cur.argv.append(t)
        i += 1
    pipe.append(cur)
    out.append((sep, pipe))
    return [(s, [c for c in p if c.argv]) for s, p in out if any(c.argv for c in p)]


# ---- the simulated Cowrie session with extension v3 ---------------------------------------------------------------

@dataclass
class Result:
    stdout: str = ""
    stderr: str = ""
    exit: int = 0
    redirect: bool = True          # False when the redirection itself was refused (Profile F write hook)


class SimShell:
    """One Cowrie session with the extension: the registry entry (profile, switch counters), the module state
    (``dc.DeceptionState``), the virtual filesystem and the shell. ``emit`` writes events through ``log``."""

    def __init__(self, sid: str, src_ip: str, stock: StockModel, content, seed: int, log, *, user: str = LAB_USER):
        self.sid, self.src_ip, self.stock, self.content, self.log, self.user = sid, src_ip, stock, content, log, user
        self.entry: Optional[Tuple[str, Optional[str]]] = None     # (profile, decision_id) once applied
        self.command_count = 0
        self.changed_at: Optional[float] = None
        self.changed_at_count: Optional[int] = None
        self.previous_profile: Optional[str] = None
        self.state = dc.DeceptionState(seed=seed)
        self.fs = VFS(stock)
        self.cwd = "/root"
        self.now = 0.0
        self.history: List[str] = []
        self.dialog: Optional[dict] = None
        self.counters = {"unrecorded_stock": 0, "declared_stock": 0, "lab_stock": 0, "static_stock": 0}
        self._cmd_word = "cat"

    # -- registry --------------------------------------------------------------------------------------------
    @property
    def profile(self) -> str:
        return self.entry[0] if self.entry else dc.STOCK_PROFILE

    def info(self, now: float) -> dict:
        """The extension's ``/profile`` read-back (cdpcontrol_core.Registry.session_info)."""
        return {"active_profile": self.profile,
                "commands_since_change": None if self.changed_at_count is None
                else self.command_count - self.changed_at_count,
                "seconds_since_change": None if self.changed_at is None else max(0.0, now - self.changed_at),
                "delay_spent_ms": self.state.delay_spent_ms, "delay_budget_exhausted": self.state.delay_exhausted}

    def apply(self, profile: str, decision_id: str, action_id: int, now: float) -> bool:
        """Registry.apply plus Binder.on_applied: overlays at once (the session has a filesystem), profile_applied."""
        previous = self.profile
        self.entry = (profile, decision_id)
        if previous != profile:
            self.changed_at, self.changed_at_count, self.previous_profile = now, self.command_count, previous
        overlay = {"PROFILE_D": "D", "PROFILE_E": "E"}.get(profile)
        if overlay and overlay not in self.state.overlays_applied:
            self.state.overlay_pending.add(overlay)
        self.now = now
        for which in sorted(self.state.overlay_pending):
            self.apply_overlay(which)
        self.emit(dc.EV_PROFILE_APPLIED, None, previous_profile=previous, action_id=action_id)
        return previous != profile

    # -- telemetry ---------------------------------------------------------------------------------------------
    def cowrie(self, eventid: str, **fields) -> None:
        self.log(self.now, {"eventid": eventid, "session": self.sid, "src_ip": self.src_ip, **fields})

    def emit(self, eventid: str, dedupe=None, **fields) -> None:
        """Binder.emit: capped and de-duplicated by the core's TelemetryGate, fields by ``event_fields``."""
        if not self.state.gate.allow(eventid, dedupe):
            return
        f = dc.event_fields(eventid, profile=self.profile, decision_id=self.entry[1] if self.entry else None,
                            extension_version=EXTENSION_VERSION, **fields)
        self.cowrie(eventid, message=f"CDP deception {eventid} (profile {f['profile']})", **f)

    def observe(self, cmd: str, response_class: str) -> None:
        """Binder.observe_consistency."""
        if self.state.last_line_digest is None:
            return
        hit = self.state.tracker.observe(self.state.last_line_digest, dc.command_name(cmd) or "other", self.profile,
                                         response_class)
        if hit is not None:
            self.emit(dc.EV_INCONSISTENCY, None, command_class=hit[0], previous_profile=hit[1])

    # -- overlays (Binder._prepare, apply_overlay, _decoy_reader, _append_reader) -----------------------------------
    def _prepare(self) -> None:
        if not self.state.prepared:
            self.state.prepared = True
            for spec in self.content.breadcrumbs:
                if spec.append and self.fs.isfile(spec.path):
                    self.fs.files[spec.path].reader = self._append_reader(spec)
        for which in sorted(self.state.overlay_pending):
            self.apply_overlay(which)

    def _append_reader(self, spec):
        def read() -> bytes:
            data = self.fs.files[spec.path].data
            if "E" in self.state.overlays_applied:
                return data + spec.data
            self.state.watched_reads.add(spec.path)
            return data
        return read

    def _decoy_reader(self, spec):
        def read() -> bytes:
            op = dc.decoy_operation(self._cmd_word)
            self.emit(dc.EV_DECOY_ACCESS, (spec.file_id, op), decoy_id=spec.file_id, path=spec.path, operation=op)
            return spec.data
        return read

    def apply_overlay(self, which: str) -> None:
        specs = self.content.decoys if which == "D" else self.content.breadcrumbs
        for spec in specs:
            if spec.append:
                if self.fs.isfile(spec.path) and spec.path in self.state.watched_reads:
                    self.emit(dc.EV_INCONSISTENCY, None, command_class=posixpath.basename(spec.path),
                              previous_profile=self.previous_profile or dc.STOCK_PROFILE)
                continue
            if self.fs.exists(spec.path):
                continue
            self.fs.mkdirs(posixpath.dirname(spec.path))
            self.fs.files[spec.path] = VFile(spec.data, spec.mode, self._decoy_reader(spec) if which == "D" else None)
        self.state.overlays_applied.add(which)
        self.state.overlay_pending.discard(which)

    # -- the shell ----------------------------------------------------------------------------------------------
    def line(self, text: str, t: float, rng: random.Random) -> Tuple[str, float]:
        """Type one line at time ``t``: returns the terminal output and the response time in ms."""
        self.now = t
        self.cowrie("cowrie.command.input", input=text, message=f"CMD: {text}")
        self.command_count += 1
        self.state.last_line_digest = dc.line_digest(text)
        self.history.append(text)
        self._prepare()
        out: List[str] = []
        status = 0
        for sep, pipeline in parse_line(text):
            if (sep == "&&" and status != 0) or (sep == "||" and status == 0):
                continue
            data: Optional[bytes] = None
            for i, simple in enumerate(pipeline):
                res = self.run(simple, data)
                last = i == len(pipeline) - 1
                if res.stderr:
                    out.append(res.stderr)
                body = res.stdout
                target = next((r for r in simple.redirects), None) if res.redirect else None
                if target is not None and body:
                    path = self.fs.resolve(target[1], self.cwd)
                    if path != "/dev/null" and not self.fs.write(path, body.encode(), target[0] == ">>"):
                        out.append(f"{ERROR_PREFIX}{target[1]}: No such file or directory\n")
                    body = ""
                elif target is not None:
                    path = self.fs.resolve(target[1], self.cwd)
                    if path != "/dev/null" and not self.fs.exists(path):
                        self.fs.write(path, b"", False)
                if last:
                    out.append(body)
                else:
                    data = body.encode()
                status = res.exit
                if self.dialog is not None:
                    break
            if self.dialog is not None:
                break
        elapsed = (self.now - t) * 1000.0 + rng.uniform(*TIMING["response_s"]) * 1000.0
        if self.dialog is not None:
            out.append(self.dialog["prompt"])
        return "".join(out), elapsed

    def answer(self, text: str, t: float, rng: random.Random) -> Tuple[str, float]:
        """A reply to a pending password prompt (the binding's prompt flow; not a command input)."""
        self.now = t
        d = self.dialog
        if d is None:
            return "", rng.uniform(*TIMING["response_s"]) * 1000.0
        d["tries"] += 1
        out = "\n"
        if d["tries"] < d["max"]:
            out += d["retry"] + d["prompt"]
        else:
            out += d["final"]
            self.dialog = None
        return out, rng.uniform(*TIMING["response_s"]) * 1000.0

    def _not_found(self, cmd: str, args: Sequence[str]) -> Result:
        self.cowrie("cowrie.command.failed", input=" ".join([cmd, *args]), message=f"Command not found: {cmd}")
        if cmd[:1] in "./":
            path = self.fs.resolve(cmd, self.cwd)
            if self.fs.isdir(path):
                return Result(stderr=f"{ERROR_PREFIX}{cmd}: Is a directory\n", exit=126)
            if not self.fs.exists(path):
                return Result(stderr=f"{ERROR_PREFIX}{cmd}: No such file or directory\n", exit=127)
        return Result(stderr=f"{ERROR_PREFIX}{cmd}: command not found\n", exit=127)

    def _simulated_target(self, cmd: str) -> Optional[str]:
        if "/" not in cmd or not self.state.simulated:
            return None
        path = self.fs.resolve(cmd, self.cwd)
        return path if path in self.state.simulated and self.fs.executable(path) else None

    def run(self, simple: Simple, stdin: Optional[bytes]) -> Result:
        """Binder.bind plus the class that answers (transcribed; see the module docstring)."""
        cmd, args = simple.argv[0], simple.argv[1:]
        self._cmd_word = cmd
        module = self.stock.resolve(cmd, self.fs, self.cwd)
        sim_path = self._simulated_target(cmd)
        d = dc.decide(self.profile, cmd, module, simulated_exec=sim_path is not None,
                      has_breadcrumbs="E" in self.state.overlays_applied, has_decoys="D" in self.state.overlays_applied,
                      extra_g_commands=self.content.template_exact)
        if d.kind in ("deny", "net", "exec_sim", "stock"):
            self.observe(cmd, d.response_class)
        if d.kind == "deny":
            self.emit(dc.EV_NET_BLOCKED, (d.tool, self.state.last_line_digest), tool=d.tool, mode="deny", host=None)
            return self._not_found(cmd, args)
        if d.kind == "stock" and module is None:
            return self._not_found(cmd, args)
        refused = self._redirect_refusal(simple)                   # Profile F write hook (D-235)
        if refused is not None:
            return refused
        if d.delay:                                                # make_delayed (M-DELAY)
            step = self.state.take_delay()
            if step.delay_ms > 0:
                self.emit(dc.EV_DELAY_APPLIED, None, delay_ms=step.delay_ms, budget_left_ms=step.budget_left_ms,
                          budget_exhausted=step.exhausted)
                self.now += step.delay_ms / 1000.0
            else:
                self.emit(dc.EV_DELAY_APPLIED, ("exhausted",), delay_ms=0, budget_left_ms=0, budget_exhausted=True)
        if d.kind == "net":
            return self._net(d, args, stdin)
        if d.kind == "exec_sim":
            _kind, url = self.state.simulated.get(sim_path, (None, None))
            self.observe(cmd, "exec_sim")
            self.emit(dc.EV_EXEC_SIMULATED, path=sim_path, source_url=url)
            return Result()
        if d.kind == "pkg":
            return self._pkg(d, cmd, args, stdin)
        if d.kind == "template":
            return self._template(d, cmd, args, stdin)
        if d.kind == "friction":
            return self._friction(d, cmd, args, stdin)
        if d.kind == "sh_exec":
            return self._sh_exec(cmd, args, stdin)
        if d.kind == "observe":
            return self._observe_cmd(d, cmd, args, stdin)
        if d.response_class == "exec_stock" and module is not None:
            self.emit(dc.EV_INCONSISTENCY, ("exec_simulated_file", self.profile), command_class="exec_simulated_file",
                      previous_profile="PROFILE_B")
        return self.stock_run(cmd, args, stdin)

    def _redirect_refusal(self, simple: Simple) -> Optional[Result]:
        if self.profile != "PROFILE_F":
            return None
        for _op, target in simple.redirects:
            path = self.fs.resolve(target, self.cwd)
            op = dc.friction_path_class(path)
            if op is not None:
                self.emit(dc.EV_FRICTION, (op, "redirect"), operation_class=op, tool="redirect")
                return Result(stderr=dc.friction_target_message("redirect", path, ERROR_PREFIX), exit=1,
                              redirect=False)
        return None

    def _fallback(self, cmd: str, args, stdin) -> Result:
        """CdpMixin.cdp_fallback."""
        self.observe(cmd, "stock")
        if self.stock.resolve(cmd, self.fs, self.cwd) is None:
            return self._not_found(cmd, args)
        return self.stock_run(cmd, args, stdin)

    def _lure_check(self, host, tool: str) -> None:
        if not host or "E" not in self.state.overlays_applied:
            return
        lure = self.content.lure_for(host)
        if lure is not None:
            self.emit(dc.EV_LURE_FOLLOWED, (lure.lure_id, tool), lure_id=lure.lure_id,
                      host=dc.normalize_host(host) or lure.names[0], tool=tool)

    def _decoy_check(self, args, operation: str) -> None:
        if "D" not in self.state.overlays_applied:
            return
        for arg in args:
            decoy = self.content.decoy_at(self.fs.resolve(arg, self.cwd))
            if decoy is not None:
                self.emit(dc.EV_DECOY_ACCESS, (decoy.file_id, operation), decoy_id=decoy.file_id, path=decoy.path,
                          operation=operation)

    def _net(self, d: dc.Decision, args, stdin) -> Result:
        """NetCommand.start (offline or simulate); no connection anywhere."""
        now = datetime.fromtimestamp(self.now, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        if d.mode == "simulate":
            plan = dc.net_simulate_plan(d.tool, args)
            if plan is not None:
                res = self._simulate(plan, now)
                if res is not None:
                    return res
        res = dc.net_offline(d.tool, args, now)
        self._lure_check(res.host, d.tool)
        self.emit(dc.EV_NET_BLOCKED, tool=d.tool, mode="offline", host=res.host)
        return Result(res.stdout, res.stderr, res.exit_code)

    def _simulate(self, plan: dc.SimPlan, now: str) -> Optional[Result]:
        data = self.content.placeholders.get(plan.kind)
        if data is None:
            return None
        host = plan.url.host
        ip = host if dc.is_ip_literal(host) else dc.fake_resolve(host)
        self._lure_check(host, plan.tool)
        if plan.to_stdout:
            _, err = dc.net_simulate_output(plan, len(data), None, now, ip)
            code, body = 0, data.decode("utf-8", "replace")
            if plan.tool == "curl" and plan.kind in dc.BINARY_KINDS:
                err, code, body = (err or "") + dc.BINARY_STDOUT_WARNING, 23, ""
            self.emit(dc.EV_DOWNLOAD_SIMULATED, tool=plan.tool, url=plan.url.url, host=host, path=None, size=len(data))
            return Result(body, err or "", code)
        path = self.fs.resolve(plan.target, self.cwd)
        saved = plan.target
        if plan.tool == "wget" and "/" not in plan.target:
            base, n = path, 1
            while self.fs.exists(path) and n < 10:
                path, n = f"{base}.{n}", n + 1
            saved = posixpath.basename(path)
        if not self.fs.isdir(posixpath.dirname(path) or "/") or self.fs.isdir(path) or not self.fs.write(path, data):
            return self._write_error(plan.tool, plan.target)
        out, err = dc.net_simulate_output(plan, len(data), saved, now, ip)
        self.state.add_simulated(path, plan.kind, plan.url.url)
        self.emit(dc.EV_DOWNLOAD_SIMULATED, tool=plan.tool, url=plan.url.url, host=host, path=path, size=len(data))
        return Result(out or "", err or "", 0)

    @staticmethod
    def _write_error(tool: str, target: str) -> Result:
        if tool == "wget":
            return Result(stderr=f"{target}: No such file or directory\n", exit=3)
        if tool == "curl":
            return Result(stderr=f"Warning: Failed to open the file {target}: No such file or directory\n"
                                 "curl: (23) Failure writing output to destination\n", exit=23)
        return Result(stderr=f"{tool}: can't open '{target}': No such file or directory\n", exit=1)

    def _pkg(self, d, cmd, args, stdin) -> Result:
        names = dc.pkg_names(args)
        if names is None:
            return self._fallback(cmd, args, stdin)
        text = dc.pkg_transcript(d.tool, names)
        self.observe(cmd, f"pkg:{d.tool}")
        if d.tool.startswith("pip") and not names:
            return Result(stderr=text, exit=1)
        self.emit(dc.EV_PKG_SIMULATED, manager=d.tool, packages=names)
        return Result(text)

    def template_values(self, service: Optional[str]) -> dict:
        """Declared stand-ins for the stock facts the binding reads (clock, uptime, client, interface)."""
        t = datetime.fromtimestamp(self.now, tz=timezone.utc)
        v = {k: "" for k in dc.TEMPLATE_VALUES}
        v.update({"time": t.strftime("%H:%M:%S"), "uptime": "50 days,  3:25", "uptime_ago": "7 weeks 1 day",
                  "uptime_short": "7 weeks", "boot_start": "Oct02", "boot_long": "Fri 2026-10-02 12:34:38 UTC",
                  "user8": f"{self.user:8s}", "client_ip": self.src_ip, "client_port": "50000",
                  "client16": f"{self.src_ip:16s}", "client17": self.src_ip[:17].ljust(17),
                  "login_hm": t.strftime("%H:%M"), "last_login": t.strftime("%a %b %d %H:%M"),
                  "wtmp_begins": "Mon Sep 28 12:34:38 2026", "host_ip": "172.28.0.10", "host_net": "172.28.0",
                  "service": service or "", "hwaddr": "02:42:ac:1c:00:0a", "inet6": "fe80::42:acff:fe1c:a",
                  "rx_bytes": "1048576", "tx_bytes": "524288", "rx_packets": "4096", "tx_packets": "2048",
                  "lo_bytes": "8192", "lo_packets": "64", "last_prev1": "", "last_prev2": "", "last_prev3": ""})
        return v

    def _template(self, d, cmd, args, stdin) -> Result:
        sel = dc.select_template(d.mode, d.tool, args, exact=self.content.template_exact,
                                 services=self.content.services)
        if sel is None:
            return self._fallback(cmd, args, stdin)
        tid, service = sel
        text = dc.TEMPLATE_BUILTIN.get(tid, self.content.templates.get(tid))
        if text is None:
            return self._fallback(cmd, args, stdin)
        out = dc.render_template(text, self.template_values(service))
        self.observe(cmd, f"template_{d.mode.lower()}:{d.tool}")
        self.emit(dc.EV_TEMPLATE_SERVED, template_id=tid)
        return Result(out, "", dc.TEMPLATE_EXIT.get(tid, 0))

    def _friction(self, d, cmd, args, stdin) -> Result:
        tool = d.tool
        if d.observe_decoy and tool in ("cp", "mv"):
            pos = [a for a in args if not str(a).startswith("-")]
            self._decoy_check(pos[:-1], tool)
        if tool in ("cp", "mv", "touch", "chmod"):
            targets = dc.friction_targets(tool, args, lambda a: self.fs.resolve(a, self.cwd))
            if not targets:
                return self._fallback(cmd, args, stdin)
            self.observe(cmd, f"friction:{tool}")
            err = ""
            for arg, _path, op in targets:
                err += dc.friction_target_message(tool, arg)
                self.emit(dc.EV_FRICTION, (op, tool), operation_class=op, tool=tool)
            if tool in ("touch", "chmod"):
                protected = {t[0] for t in targets}
                rest = [a for a in args if a not in protected]
                if len([a for a in rest if not str(a).startswith("-")]) >= (1 if tool == "touch" else 2):
                    res = self.stock_run(cmd, rest, stdin)
                    return Result(res.stdout, err + res.stderr, res.exit)
            return Result(stderr=err, exit=1)
        f = dc.friction_command(tool, args, self.state.rng, lambda a: self.fs.resolve(a, self.cwd))
        if f is None:
            return self._fallback(cmd, args, stdin)
        self.observe(cmd, f"friction:{tool}")
        self.emit(dc.EV_FRICTION, (f.operation_class, tool), operation_class=f.operation_class, tool=tool)
        if f.interactive == "sudo":
            prompt = f"[sudo] password for {self.user}: "
            self.dialog = {"prompt": prompt, "tries": 0, "max": dc.SUDO_TRIES, "retry": "Sorry, try again.\n",
                           "final": f.stderr}
            return Result(exit=1)
        if f.interactive == "passwd":
            self.dialog = {"prompt": "New password: ", "tries": 0, "max": 2, "retry": "Retype new password: "[:0],
                           "final": f.stderr}
            return Result(exit=f.exit_code)
        return Result(stderr=f.stderr, exit=f.exit_code)

    def _sh_exec(self, cmd, args, stdin) -> Result:
        target = None
        if args and not str(args[0]).startswith("-"):
            path = self.fs.resolve(args[0], self.cwd)
            if path in self.state.simulated:
                target = (path, self.state.simulated[path][1])
        if target is None and stdin:
            kind = self.content.placeholder_kind_of(stdin)
            if kind is not None:
                target = (None, self.state.last_download_url.get(kind))
        if target is None:
            self.observe(cmd, "stock")
            return self.stock_run(cmd, args, stdin)
        self.observe(cmd, "exec_sim")
        self.emit(dc.EV_EXEC_SIMULATED, path=target[0], source_url=target[1])
        return Result()

    def _observe_cmd(self, d, cmd, args, stdin) -> Result:
        name = dc.command_name(cmd)
        if name == "ssh":
            return self._ssh(cmd, args, stdin)
        if name == "scp":
            _opts, pos = dc.split_options(args, "PiocFlSJ", ())
            remote = [m for m in (REMOTE_RE.match(p) for p in pos) if m]
            if remote:
                self._decoy_check([p for p in pos if not REMOTE_RE.match(p)], "scp")
            if not remote or "E" not in self.state.overlays_applied:
                self.observe(cmd, "stock")
                return self.stock_run(cmd, args, stdin)
            m = remote[-1]
            user, host = dc.printable(m.group(1) or self.user, 32), m.group(2).strip("[]")
            self._lure_check(host, "scp")
            self.observe(cmd, "lure_auth")
            shown = dc.normalize_host(host) or dc.printable(host, 253)
            self.dialog = {"prompt": f"{user}@{shown}'s password: ", "tries": 0, "max": AUTH_TRIES,
                           "retry": "Permission denied, please try again.\n",
                           "final": f"{user}@{shown}: Permission denied (publickey,password).\nlost connection\n"}
            return Result(exit=1)
        pos = [str(a) for a in args if not str(a).startswith("-")]
        if d.observe_lure and name == "ping" and pos:
            self._lure_check(pos[-1], "ping")
        if d.observe_decoy and name in ("cp", "mv") and len(pos) >= 2:
            self._decoy_check(pos[:-1], name)
        return self.stock_run(cmd, args, stdin)

    def _ssh(self, cmd, args, stdin) -> Result:
        import getopt
        try:
            optlist, rest = getopt.getopt(list(args), SSH_OPTIONS)
        except getopt.GetoptError:
            return self.stock_run(cmd, args, stdin)
        user, host = "root", rest[0] if rest else None
        for opt, val in optlist:
            if opt == "-l":
                user = val
        if host and "@" in host:
            user, host = host.split("@", 1)
        lure = self.content.lure_for(host) if host and "E" in self.state.overlays_applied else None
        if lure is None:
            self.observe(cmd, "stock")
            return self.stock_run(cmd, args, stdin)
        self._lure_check(host, "ssh")
        self.observe(cmd, "lure_auth")
        user, shown = dc.printable(user, 32), dc.normalize_host(host) or lure.names[0]
        self.dialog = {"prompt": f"{user}@{shown}'s password: ", "tries": 0, "max": AUTH_TRIES,
                       "retry": "Permission denied, please try again.\n",
                       "final": f"{user}@{shown}: Permission denied (publickey,password).\n"}
        return Result(exit=255)

    # -- stock commands -------------------------------------------------------------------------------------------
    def _read(self, arg: str) -> Tuple[Optional[bytes], str]:
        path = self.fs.resolve(arg, self.cwd)
        if self.fs.isdir(path):
            return None, "dir"
        data = self.fs.read(path)
        return data, ("ok" if data is not None else "missing")

    def stock_run(self, cmd: str, args: Sequence[str], stdin: Optional[bytes]) -> Result:
        name = dc.command_name(cmd) or cmd
        args = [str(a) for a in args]
        if cmd[:1] in "./" and self.stock.resolve(cmd, self.fs, self.cwd) == "cowrie.shell.protocol":
            return self._scriptcmd(cmd)
        native = getattr(self, f"_stock_{name.replace('-', '_')}", None)
        if native is not None:
            self.counters["static_stock"] += 1
            return native(args, stdin)
        out, code, source = self.stock.output([name, *args])
        kind = source.split(":", 1)[0]
        self.counters[{"lab": "lab_stock", "cowrie-static": "static_stock", "declared": "declared_stock"}.get(
            kind, "unrecorded_stock")] += 1
        return Result(out, "", code)

    def _scriptcmd(self, cmd: str) -> Result:
        path = self.fs.resolve(cmd, self.cwd)
        if not self.fs.executable(path):
            return Result(stderr=f"{ERROR_PREFIX}{cmd}: Permission denied\n", exit=126)
        data = self.fs.read(path) or b""
        if b"\x00" in data or data[:4] == b"\x7fELF":
            return Result(stderr=f"{ERROR_PREFIX}{cmd}: cannot execute binary file: Exec format error\n", exit=126)
        return Result()                     # a script: the placeholders are comments plus a no-op exit

    def _stock_cd(self, args, stdin) -> Result:
        target = self.fs.resolve(args[0] if args else "/root", self.cwd)
        if not self.fs.isdir(target):
            return Result(stderr=f"{ERROR_PREFIX}cd: {args[0]}: No such file or directory\n", exit=1)
        self.cwd = target
        return Result()

    def _stock_pwd(self, args, stdin) -> Result:
        return Result(self.cwd + "\n")

    def _stock_echo(self, args, stdin) -> Result:
        return Result(" ".join(a for a in args if a not in ("-e", "-n")) + ("" if "-n" in args else "\n"))

    def _stock_ls(self, args, stdin) -> Result:
        flags = "".join(a[1:] for a in args if a.startswith("-"))
        paths = [a for a in args if not a.startswith("-")] or ["."]
        out, err, code = [], "", 0
        for a in paths:
            p = self.fs.resolve(a, self.cwd)
            if not self.fs.exists(p):
                err += f"ls: cannot access '{a}': No such file or directory\n"
                code = 2
                continue
            names = [posixpath.basename(p)] if self.fs.isfile(p) else self.fs.listdir(p)
            if "a" not in flags:
                names = [n for n in names if not n.startswith(".")]
            elif self.fs.isdir(p):
                names = [".", ".."] + names
            if "l" in flags:
                for n in names:
                    full = p if self.fs.isfile(p) else posixpath.join(p, n)
                    isdir = n in (".", "..") or self.fs.isdir(full)
                    size = 4096 if isdir else len(self.fs.files[full].data) if full in self.fs.files else 0
                    out.append(f"{'d' if isdir else '-'}rw-r--r-- 1 root root {size:5d} 2026-07-01 22:55 {n}")
            else:
                out.append("  ".join(names)) if names else None
        return Result("".join(x + "\n" for x in out if x is not None), err, code)

    def _stock_cat(self, args, stdin) -> Result:
        files = [a for a in args if not a.startswith("-")]
        if not files:
            return Result((stdin or b"").decode("utf-8", "replace"))
        out, err, code = "", "", 0
        for a in files:
            data, why = self._read(a)
            if why == "dir":
                err += f"cat: {a}: Is a directory\n"
                code = 1
            elif data is None:
                err += f"cat: {a}: No such file or directory\n"
                code = 1
            else:
                out += data.decode("utf-8", "replace")
        return Result(out, err, code)

    def _lines(self, name, args, stdin, tail: bool) -> Result:
        n, files, i = 10, [], 0
        while i < len(args):
            a = args[i]
            if a == "-n" and i + 1 < len(args):
                n, i = int(args[i + 1]) if args[i + 1].lstrip("-").isdigit() else 10, i + 1
            elif re.fullmatch(r"-n?\d+", a):
                n = int(a.lstrip("-n"))
            elif not a.startswith("-"):
                files.append(a)
            i += 1
        if files:
            data, why = self._read(files[0])
            if data is None:
                return Result(stderr=f"{name}: cannot open '{files[0]}' for reading: No such file or directory\n",
                              exit=1)
        else:
            data = stdin or b""
        lines = data.decode("utf-8", "replace").splitlines(True)
        return Result("".join(lines[-n:] if tail else lines[:n]))

    def _stock_head(self, args, stdin) -> Result:
        return self._lines("head", args, stdin, False)

    def _stock_tail(self, args, stdin) -> Result:
        return self._lines("tail", args, stdin, True)

    def _stock_mkdir(self, args, stdin) -> Result:
        for a in (x for x in args if not x.startswith("-")):
            p = self.fs.resolve(a, self.cwd)
            if "-p" in args or posixpath.dirname(p) in self.fs.dirs:
                self.fs.mkdirs(p)
            else:
                return Result(stderr=f"mkdir: cannot create directory '{a}': No such file or directory\n", exit=1)
        return Result()

    def _stock_chmod(self, args, stdin) -> Result:
        pos = [a for a in args if not a.startswith("-") or re.fullmatch(r"[-+=][rwxXst]+", a)]
        if len(pos) < 2:
            return Result(stderr="chmod: missing operand\n", exit=1)
        mode, targets = pos[0], pos[1:]
        err, code = "", 0
        for a in targets:
            p = self.fs.resolve(a, self.cwd)
            f = self.fs.files.get(p)
            if f is None and not self.fs.isdir(p):
                err += f"chmod: cannot access '{a}': No such file or directory\n"
                code = 1
            elif f is not None:
                if "x" in mode and not mode.startswith("-"):
                    f.mode |= 0o111
                elif re.fullmatch(r"[0-7]{3,4}", mode):
                    f.mode = int(mode, 8)
        return Result(stderr=err, exit=code)

    def _stock_touch(self, args, stdin) -> Result:
        for a in (x for x in args if not x.startswith("-")):
            p = self.fs.resolve(a, self.cwd)
            if not self.fs.exists(p) and not self.fs.write(p, b""):
                return Result(stderr=f"touch: cannot touch '{a}': No such file or directory\n", exit=1)
        return Result()

    def _stock_rm(self, args, stdin) -> Result:
        force = any(a.startswith("-") and "f" in a for a in args)
        err, code = "", 0
        for a in (x for x in args if not x.startswith("-")):
            p = self.fs.resolve(a, self.cwd)
            if p in self.fs.files:
                del self.fs.files[p]
            elif p in self.fs.dirs and any(a.startswith("-") and ("r" in a or "R" in a) for a in args):
                self.fs.dirs = {d for d in self.fs.dirs if not (d == p or d.startswith(p + "/"))}
                self.fs.files = {k: v for k, v in self.fs.files.items() if not k.startswith(p + "/")}
            elif not force:
                err += f"rm: cannot remove '{a}': No such file or directory\n"
                code = 1
        return Result(stderr=err, exit=code)

    def _stock_crontab(self, args, stdin) -> Result:
        """cowrie/commands/crontab.py, read as text: -l/-r/-i print "no crontab for <user>", -e needs privilege, a
        file or ``-`` reads lines until EOF and prints nothing."""
        if "-e" in args:
            return Result("must be privileged to use -e\n")
        if any(a in args for a in ("-l", "-r", "-i")):
            out, code, _src = self.stock.output(["crontab", "-l"])
            return Result(out or f"no crontab for {self.user}\n", "", code)
        return Result()

    def _stock_history(self, args, stdin) -> Result:
        if "-c" in args:
            self.history.clear()
            return Result()
        return Result("".join(f" {i + 1:4d}  {h}\n" for i, h in enumerate(self.history)))

    def _stock_which(self, args, stdin) -> Result:
        out = ""
        for a in args:
            hit, _code, src = self.stock.output(["which", a])
            if src != "unrecorded":
                out += hit
            elif a in self.stock.commands:
                out += f"/usr/bin/{a}\n"
        return Result(out, "", 0 if out else 1)

    def _stock_grep(self, args, stdin) -> Result:
        pos = [a for a in args if not a.startswith("-")]
        if not pos:
            return Result(exit=2)
        pat, files = pos[0], pos[1:]
        data = b"".join((self._read(f)[0] or b"") for f in files) if files else (stdin or b"")
        lines = [ln for ln in data.decode("utf-8", "replace").splitlines(True) if pat in ln]
        return Result("".join(lines), "", 0 if lines else 1)

    def _stock_wc(self, args, stdin) -> Result:
        text = (stdin or b"").decode("utf-8", "replace")
        return Result(f"{text.count(chr(10))}\n" if "-l" in args else f"{text.count(chr(10))} {len(text.split())} "
                      f"{len(text)}\n")

    def _stock_base64(self, args, stdin) -> Result:
        import base64
        files = [a for a in args if not a.startswith("-")]
        data = (self._read(files[0])[0] or b"") if files else (stdin or b"")
        return Result(base64.b64encode(data).decode() + "\n")

    def _stock_sh(self, args, stdin) -> Result:
        files = [a for a in args if not a.startswith("-")]
        if files:
            data, _why = self._read(files[0])
            if data is None:
                return Result(stderr=f"sh: 0: cannot open {files[0]}: No such file\n", exit=2)
            if b"\x00" in data or data[:4] == b"\x7fELF":
                return Result(stderr=f"{files[0]}: {files[0]}: cannot execute binary file\n", exit=126)
        return Result()

    _stock_bash = _stock_sh


# ---- the controller model -------------------------------------------------------------------------------------

class SimController:
    """controller/core.py v2 validation (D-224, D-239) in its documented order, with every profile supported (the
    D-244 activation, confirmed by OT-11 L15-1). The policy file is loaded by the controller's own loader."""

    def __init__(self, policy_path: Path = POLICY_FILE):
        self.policy = load_policy(policy_path)
        self.supported = frozenset(dc.PROFILES)

    def health(self) -> dict:
        bound = sorted({0} | {PROFILE_TO_ACTION[p] for p in self.supported})
        pol = self.policy
        return {"mask": {lvl: sorted(set(bound) & pol.permitted_for(lvl)) for lvl in ("SAFE", "RISKY")},
                "mask_when_risk_unknown": sorted(set(bound) & pol.permitted_all_levels),
                "switch_limit": pol.switch_limit.to_dict() if pol.switch_limit else None,
                "delay_budget_ms": pol.delay_budget_ms}

    def validate(self, shell: SimShell, action_id: int, closed: bool, now: float) -> Tuple[str, str]:
        """(status, code) for a submitted (non-No-op) action. The session-status source offers no trusted risk
        level, so the policy's intersection applies (D-239)."""
        if closed:
            return "expired", "session_not_found"
        profile = ACTION_TO_PROFILE[action_id]
        if action_id not in self.policy.permitted_for(None):
            return "rejected", "not_permitted"
        if profile not in self.supported:
            return "rejected", "profile_unsupported"
        info = shell.info(now)
        changing = profile != info["active_profile"]
        if profile == "PROFILE_C" and (info["delay_budget_exhausted"] or
                                       info["delay_spent_ms"] >= int(self.policy.delay_budget_ms or 0)):
            return "rejected", "delay_budget_exhausted"
        if not changing and profile != "PROFILE_C":
            return "applied", "profile_applied"
        limit = self.policy.switch_limit
        if changing and limit is not None:
            c, s = info["commands_since_change"], info["seconds_since_change"]
            if (c is not None and c < limit.min_commands) or (s is not None and s < limit.min_seconds):
                return "rejected", "switch_limit"
        return "applied", "profile_applied"


# ---- policies for the tracker -----------------------------------------------------------------------------------

def rule_v2(features) -> Optional[str]:
    """``cdp-rule-v2`` (RL_ADAPTIVE_AGENT §7), the same rule as ``ai_core/adaptive/baselines.py`` on phase15-v2."""
    if features["risk"] == "RISKY" and features["stage"] == "POST":
        return "PROFILE_F"
    if features["stage"] == "PAYLOAD":
        return "PROFILE_B"
    if features["stage"] == "RECON":
        return "PROFILE_E" if features["tempo"] == "INTERACTIVE_LIKE" else "PROFILE_D"
    return None


class Policy:
    """A non-learning policy for the tracker in act-learn mode (so the reward is computed), or a frozen view of a
    learned table. ``name``: random | static-a | rule-v2 | static:<PROFILE> | greedy. The baselines follow
    ``ai_core/adaptive/baselines.py`` on branch phase15-v2-live-loop: a target outside P(s) becomes No-op."""

    def __init__(self, name: str, seed: int = 0, agent=None):
        if name not in ("random", "static-a", "rule-v2", "greedy") and not (
                name.startswith("static:") and name[7:] in dc.PROFILES):
            raise ValueError(f"unknown policy {name!r}")
        if name == "greedy" and agent is None:
            raise ValueError("greedy needs an agent")
        self.name, self.agent = name, agent
        self.rng = random.Random(f"{name}:{seed}")

    def select(self, state_id: int, permitted, *, explore: bool) -> dict:
        p = check_permitted(permitted)
        if self.name == "random":
            return {"action": self.rng.choice(p), "explored": False, "epsilon": 0.0}
        if self.name == "greedy":
            return self.agent.select(state_id, p, explore=False)
        target = ("PROFILE_A" if self.name == "static-a" else self.name[7:] if self.name.startswith("static:")
                  else rule_v2(decode(state_id)))
        action = PROFILE_TO_ACTION.get(target, 0)
        return {"action": action if action in p else 0, "explored": False, "epsilon": 0.0}

    def update(self, state_id, executed, reward, next_state, next_permitted, terminal) -> dict:
        if not isinstance(reward, (int, float)):
            raise AgentError("reward must be a number")
        return {"state_id": state_id, "executed_action": executed, "reward": float(reward),
                "next_state_id": next_state, "terminal": terminal, "learned": False}


# ---- the world and one episode ------------------------------------------------------------------------------------

class _RulesOnly:
    """An adapter whose artifacts are always missing: the router starts on its rule fallback, as in the ai-core image
    (no torch)."""
    @staticmethod
    def check_artifacts(cfg):
        from ai_core.classifier.errors import ModelArtifactError
        raise ModelArtifactError("simulator: rule fallback only")


@dataclass
class World:
    stock: StockModel
    content: object
    controller: SimController
    router: object

    @classmethod
    def load(cls, stock_path: Path = STOCK_MODEL) -> "World":
        import logging
        from ai_core.classifier.router import ClassifierRouter
        content = dc.load_content(CONTENT_DIR)
        log = logging.getLogger("ai_core.classifier")
        level = log.level
        log.setLevel(logging.ERROR)              # the expected "model unavailable" warning at start; restored below
        try:
            router = ClassifierRouter(adapter_class=_RulesOnly, model_config=object(), env={},
                                      id_factory=lambda: "00000000-0000-4000-8000-000000000000")
        finally:
            log.setLevel(level)
        return cls(StockModel.load(stock_path), content, SimController(), router)

    def identity(self) -> dict:
        return {"sim": SIM_VERSION, "stock_model_sha256": self.stock.sha256, "stock_version": STOCK_VERSION,
                "content_sha256": {k: self.content.set_sha256(k) for k in dc.CONTENT_SETS},
                "policy_sha256": self.controller.policy.sha256, "core_sha256":
                    sha256_file(ROOT / "cowrie/extension/cdpdeception_core.py"),
                "personas_sha256": P.library_sha256(), "timing": TIMING}


def classification(world: World, sid: str, commands: List[str], last: Optional[dict]) -> Optional[dict]:
    """The live cadence (Phase 15 v2 CheckpointPolicy on the rule fallback): from 15 commands on, re-classified
    whenever the command count grew."""
    from ai_core.classifier.result import ClassificationMetadata
    n = sum(1 for c in commands if c.strip())
    if n < CLASSIFY_FIRST_COMMANDS or (last is not None and last["_count"] >= n):
        return last
    text = build_full_session([c for c in commands if c.strip()])
    res = world.router.classify(sid, text, ClassificationMetadata(command_count_total=n,
                                                                  full_session_rule="section0-v1")).to_dict()
    res["_count"] = n
    return res


@dataclass
class EpisodeSpec:
    family: str
    seed: int
    split: str = "train"
    key: str = ""                          # stream key; defaults to "<split>|<family>|<seed>"
    src_ip: str = "10.77.10.10"

    def stream(self, name: str) -> random.Random:
        return random.Random(f"{SIM_VERSION}|{self.key or f'{self.split}|{self.family}|{self.seed}'}|{name}")


def run_episode(world: World, spec: EpisodeSpec, *, policy=None, mode: str = "act-learn", reward_config=None,
                schedule: Optional[Tuple[int, str]] = None, keep_events: bool = False) -> dict:
    """One persona session. ``policy`` is an ``AdaptiveAgent`` (learns in act-learn) or a ``Policy``; ``mode`` is the
    tracker mode, or ``none`` for no agent at all. ``schedule=(k, PROFILE)`` applies PROFILE directly after the
    persona's k-th line (the fidelity design: the live half applies through the extension at the same point)."""
    timing, ctl_rng = spec.stream("timing"), spec.stream("controller")
    sid = hashlib.sha256(f"{spec.key or spec.seed}|{spec.family}|{spec.split}|sid".encode()).hexdigest()[:12]
    rows: List[dict] = []
    offset = [0]

    def log(t: float, obj: dict) -> None:
        obj = {"eventid": obj.pop("eventid"), "timestamp": iso(t), **obj, "sensor": "cdp-sim"}
        raw = json.dumps(obj, separators=(",", ":"), ensure_ascii=False).encode()
        ev = normalize_line(raw, SourceRef(f"sim-{sid}", 0, offset[0], offset[0] + len(raw) + 1))
        offset[0] += len(raw) + 1
        rows.append({"event_uid": ev.event_uid, "source_event_type": ev.source_event_type,
                     "timestamp_us": ev.timestamp_us, "session_id": ev.session_id, "source_ip": ev.source_ip,
                     "command": ev.command, "is_command_input": int(ev.is_command_input),
                     "raw_event": json.dumps(ev.raw_event, ensure_ascii=False), "file_seq": ev.file_seq,
                     "byte_offset_start": ev.byte_offset_start, "byte_offset_end": ev.byte_offset_end})

    t0 = EPOCH + (int(hashlib.sha256(sid.encode()).hexdigest()[:8], 16) % 86400)
    seed = int(hashlib.sha256(f"{sid}|ext".encode()).hexdigest()[:16], 16)
    shell = SimShell(sid, spec.src_ip, world.stock, world.content, seed, log)
    persona = P.Persona(spec.family, spec.seed, spec.split)
    shell.now = t0
    shell.cowrie("cowrie.session.connect", src_port=40000 + int(sid[:4], 16) % 20000, dst_ip="10.77.10.10",
                 dst_port=2222, protocol="ssh", message="New connection")
    t = t0 + timing.uniform(*TIMING["login_s"])
    shell.now = t
    shell.cowrie("cowrie.login.success", username=LAB_USER, message="login attempt succeeded")
    tracker = None
    if mode != "none":
        tracker = TransitionTracker(policy, mode=mode, reward_config=reward_config)
    health = world.controller.health()
    phase = timing.uniform(*TIMING["first_tick_phase_s"])
    agenda: List[Tuple[float, int, str, dict]] = []     # (time, order, kind, payload)
    seq = [0]
    state = {"tick": t0 + phase, "consumed": 0, "closed": False, "cls": None}
    decisions, updates, results, lines = [], [], [], []

    def push(when: float, kind: str, payload: dict) -> None:
        seq[0] += 1
        agenda.append((when, seq[0], kind, payload))
        agenda.sort()

    def commit(at: float, upto_us: int) -> None:
        batch = [r for r in rows if r["timestamp_us"] <= upto_us]
        if len(batch) == state["consumed"]:
            return
        state["consumed"] = len(batch)
        if tracker is None:
            return
        cmds = [r["command"] for r in batch if r["source_event_type"] == "cowrie.command.input"]
        state["cls"] = classification(world, sid, cmds, state["cls"])
        step = tracker.step(sid, sorted(batch, key=lambda r: (r["timestamp_us"], r["byte_offset_start"])),
                            health=health, classification=state["cls"])
        if step.update:
            updates.append(step.update)
        d = step.decision
        if d is None:
            return
        d = {k: v for k, v in d.items() if k != "derivation"}
        d["committed_at"] = at
        decisions.append(d)
        if d["submit"]:
            decided = at + ctl_rng.uniform(*TIMING["decide_s"])
            push(decided + ctl_rng.uniform(*TIMING["apply_s"]), "apply", {"decision": d, "decided": decided})

    def advance(until: float) -> None:
        while True:
            nxt_tick = state["tick"]
            nxt_agenda = agenda[0][0] if agenda else float("inf")
            if min(nxt_tick, nxt_agenda) > until:
                return
            if nxt_agenda <= nxt_tick:
                when, _o, kind, pl = agenda.pop(0)
                if kind == "apply":
                    d = pl["decision"]
                    status, code = world.controller.validate(shell, d["selected_action"], state["closed"], when)
                    if status == "applied":
                        shell.apply(ACTION_TO_PROFILE[d["selected_action"]], d["decision_id"], d["selected_action"],
                                    when)
                    results.append({"decision_id": d["decision_id"], "status": status, "code": code,
                                    "apply_latency_ms": round((when - d["committed_at"]) * 1000, 3)})
                    push(when + ctl_rng.uniform(*TIMING["result_after_apply_s"]), "result",
                         {"decision_id": d["decision_id"], "status": status})
                elif kind == "result" and tracker is not None:
                    tracker.record_result(sid, pl["decision_id"], pl["status"])
            else:
                state["tick"] += TIMING["poll_s"]
                at = nxt_tick + ctl_rng.uniform(*TIMING["commit_after_tick_s"])
                commit(at, int(round(nxt_tick * 1_000_000)))

    step = persona.start()
    k = 0
    while True:
        t += step.think_s
        advance(t)
        if step.kind == "exit":
            shell.now = t
            shell.cowrie("cowrie.command.input", input="exit", message="CMD: exit")
            shell.command_count += 1
            lines.append({"k": k, "kind": "cmd", "text": "exit", "t": round(t - t0, 3), "_t": t})
            break
        if step.kind == "answer":
            out, ms = shell.answer(step.text, t, timing)
        else:
            out, ms = shell.line(step.text, t, timing)
        lines.append({"k": k, "kind": step.kind, "text": step.text if step.kind != "answer" else "<answer>",
                      "t": round(t - t0, 3), "_t": t, "elapsed_ms": round(ms, 3), "profile": shell.profile,
                      "output": out[:2000], "tags": sorted(P.observe(out, ms))})
        k += 1
        t += ms / 1000.0
        if schedule is not None and k == schedule[0]:
            shell.apply(schedule[1], f"schedule-{k}", PROFILE_TO_ACTION[schedule[1]], t)
        step = persona.feed(out, ms)
    shell.now = t + 0.01
    shell.cowrie("cowrie.session.closed", duration=round(shell.now - t0, 3), message="Connection lost")
    state["closed"] = True
    advance(t + 2.0)
    commit(t + 2.0, int(round((t + 2.0) * 1_000_000)))
    step_events(lines, rows, shell.now)
    ret = sum(u["reward"] for u in updates)
    out = {"sim": SIM_VERSION, "label": "[SIM]", "family": spec.family, "seed": spec.seed, "split": spec.split,
           "session": sid, "persona_params": persona.params, "lines": lines, "decisions": decisions,
           "updates": updates, "results": results, "return": ret, "n_commands": sum(1 for x in lines
                                                                                   if x["kind"] == "cmd"),
           "duration_s": round(t - t0, 3), "final_profile": shell.profile, "stock_counters": dict(shell.counters),
           "deception_state": shell.state.summary()}
    if keep_events:
        out["events"] = rows
    return out


def step_events(lines: List[dict], rows: List[dict], end: float) -> None:
    """Per persona step, the ``cdp.deception.*`` event types (``profile_applied`` excluded) with event time in
    [this step's send time, the next step's send time). The live half of the fidelity gate cuts Cowrie's log the same
    way, by the runner's send times."""
    times = [ln.pop("_t", None) for ln in lines]
    for i, ln in enumerate(lines):
        if times[i] is None:
            continue
        lo = int(round(times[i] * 1_000_000))
        hi = int(round((times[i + 1] if i + 1 < len(times) and times[i + 1] is not None else end + 1) * 1_000_000))
        ln["deception_events"] = sorted({r["source_event_type"] for r in rows
                                         if r["source_event_type"].startswith("cdp.deception.")
                                         and r["source_event_type"] != dc.EV_PROFILE_APPLIED
                                         and lo <= r["timestamp_us"] < hi})


# ---- build-stock: the stock model from the pinned Cowrie source and the lab transcripts ---------------------------

def cowrie_source_dir() -> Optional[Path]:
    base = Path.home() / ".cache" / "cdp-cowrie-315" / "venv-cowrie"
    hits = sorted(base.glob("lib/python*/site-packages/cowrie"))
    return hits[0] if hits else None


DECLARED_FILES = {      # stand-ins for files of Cowrie's default filesystem (replace from runner transcripts)
    "/etc/passwd": "root:x:0:0:root:/root:/bin/bash\ndaemon:x:1:1:daemon:/usr/sbin:/usr/sbin/nologin\n"
                   "bin:x:2:2:bin:/bin:/usr/sbin/nologin\nsys:x:3:3:sys:/dev:/usr/sbin/nologin\n"
                   "www-data:x:33:33:www-data:/var/www:/usr/sbin/nologin\nsshd:x:110:65534::/run/sshd:/usr/sbin/"
                   "nologin\nphil:x:1000:1000:Phil California,,,:/home/phil:/bin/bash\n",
    "/etc/os-release": 'PRETTY_NAME="Debian GNU/Linux 12 (bookworm)"\nNAME="Debian GNU/Linux"\nVERSION_ID="12"\n'
                       'VERSION="12 (bookworm)"\nID=debian\n',
    "/etc/crontab": "# /etc/crontab: system-wide crontab\nSHELL=/bin/sh\n",
    "/root/.bashrc": "# ~/.bashrc: executed by bash(1) for non-login shells.\n",
    "/root/.profile": "# ~/.profile: executed by Bourne-compatible login shells.\n",
    "/proc/cpuinfo": "processor\t: 0\nmodel name\t: Intel(R) Xeon(R) CPU E5-2680 v4 @ 2.40GHz\n"
                     "processor\t: 1\nmodel name\t: Intel(R) Xeon(R) CPU E5-2680 v4 @ 2.40GHz\n",
}
DECLARED_DIRS = ("/", "/root", "/tmp", "/var", "/var/tmp", "/var/log", "/var/backups", "/var/spool",
                 "/var/spool/cron", "/var/spool/cron/crontabs", "/dev", "/dev/shm", "/home", "/home/phil", "/etc",
                 "/etc/systemd", "/etc/systemd/system", "/etc/cron.d", "/etc/init.d", "/opt", "/proc", "/usr",
                 "/usr/bin", "/usr/sbin", "/usr/local", "/usr/local/bin", "/bin", "/sbin", "/run", "/lib", "/srv")
DECLARED_OUTPUTS = {    # normalized simple command -> stdout (stand-ins; replace from runner transcripts)
    "whoami": "*\n",          # the lab account is "*" (lab: id, crontab -l)
    "free -m": "               total        used        free      shared  buff/cache   available\n"
               "Mem:            3940         402        3141           0         396        3537\nSwap:"
               "              0           0           0\n",
    "netstat -an": "Active Internet connections (servers and established)\nProto Recv-Q Send-Q Local Address"
                   "           Foreign Address         State\ntcp        0      0 0.0.0.0:22              0.0.0.0:*"
                   "               LISTEN\n",
    "ifconfig": "eth0: flags=4163<UP,BROADCAST,RUNNING,MULTICAST>  mtu 1500\n        inet 172.28.0.10  netmask "
                "255.255.255.0  broadcast 172.28.0.255\n",
    "@ps": "", "@ssh": "", "@scp": "", "@ping": "", "@apt-get": "", "@uname": "",
}
NATIVE_STOCK = frozenset({"cd", "pwd", "echo", "ls", "cat", "head", "tail", "mkdir", "chmod", "touch", "rm",
                          "history", "grep", "wc", "base64", "sh", "bash"})     # SimShell._stock_* (crontab: table)
LAB_TRANSCRIPTS = ("phase13v2/deception_lab_vm-actions.json", "phase13/cowrie_lab_sessions.json")


def _strip_rc(key: str, text: str) -> Tuple[str, str, int]:
    text = P.clean(text)
    if key.endswith("; echo rc=$?"):
        lines = text.split("\n")
        m = re.fullmatch(r"rc=(\d+)", lines[-1].strip()) if lines else None
        return key[:-len("; echo rc=$?")], "\n".join(lines[:-1]), int(m.group(1)) if m else 0
    return key, text, 0


def build_stock(reports: Path, cowrie: Optional[Path]) -> dict:
    commands: Dict[str, str] = {}
    path_binaries: List[str] = []
    outputs: Dict[str, dict] = {}
    sources = {}
    if cowrie is not None:
        for py in sorted((cowrie / "commands").glob("*.py")):
            for m in re.finditer(r'^commands\[\s*"([^"]+)"\s*\]\s*=', py.read_text(), re.M):
                commands[m.group(1)] = f"cowrie.commands.{py.stem}"
        txt = cowrie / "data" / "txtcmds"
        for f in sorted(p for p in txt.rglob("*") if p.is_file()):
            rel = "/" + f.relative_to(txt).as_posix()
            commands.setdefault(rel, "cowrie.shell.protocol")
            path_binaries.append(posixpath.basename(rel))
            outputs.setdefault(posixpath.basename(rel), {"stdout": f.read_text("utf-8", "replace"), "exit": 0,
                                                         "source": f"cowrie-static:data/txtcmds{rel}"})
        record = next(iter(sorted(cowrie.parent.glob("cowrie-3.1.5.dist-info/RECORD"))), None)
        sources["cowrie_record_sha256"] = sha256_file(record) if record else None
    path_binaries.append("dmesg")            # lab: /usr/bin/dmesg is a plain fs file (Exec format error)
    files = {p: {"data": d, "mode": "0644", "source": "declared"} for p, d in DECLARED_FILES.items()}
    for key, text in DECLARED_OUTPUTS.items():
        outputs[key] = {"stdout": text, "exit": 0, "source": "declared"}
    for rel in LAB_TRANSCRIPTS:
        path = reports / rel
        if not path.is_file():
            continue
        sources[rel] = sha256_file(path)
        raw = json.loads(path.read_text()).get("raw", {})
        for section, body in raw.items():
            if not isinstance(body, dict):
                continue
            blocks = [body.get("before")] if isinstance(body.get("before"), dict) else []
            if section.startswith("baseline") or section == "tells":     # stock sessions (the G_* ran extension v2)
                blocks.append(body)
            for block in blocks:
                for key, text in block.items():
                    if not isinstance(text, str) or key.startswith("__"):
                        continue
                    cmd, out, code = _strip_rc(key, text)
                    argv = cmd.split()
                    if (not argv or argv[0] in dc.EGRESS_TOOLS or argv[0] in NATIVE_STOCK
                            or any(ch in cmd for ch in ";|>")):
                        continue                      # egress: the core answers; native: computed on the fs
                    outputs[cmd] = {"stdout": out + ("\n" if out else ""), "exit": code,
                                    "source": f"lab:{rel}#{section}"}
                if isinstance(block.get("cat /etc/hosts"), str):
                    files["/etc/hosts"] = {"data": P.clean(block["cat /etc/hosts"]) + "\n", "mode": "0644",
                                           "source": f"lab:{rel}#{section}"}
    if "which wget S1" in outputs:
        outputs["which wget"] = dict(outputs.pop("which wget S1"))
    outputs.pop("which wget S2", None)
    return {"version": STOCK_VERSION, "commands": dict(sorted(commands.items())),
            "path_binaries": sorted(set(path_binaries)), "outputs": dict(sorted(outputs.items())),
            "files": dict(sorted(files.items())), "dirs": sorted(DECLARED_DIRS), "sources": sources,
            "note": "Stock Cowrie 3.1.5 behaviour for the simulator. Sources: lab (sanitized OT-09/Phase 13 "
                    "transcripts), cowrie-static (the pinned source read as text), declared (stand-ins to replace "
                    "from the persona runner's transcripts before the fidelity gate)."}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build-stock")
    b.add_argument("--reports", type=Path, default=ROOT / "reports")
    b.add_argument("--cowrie", type=Path, default=None)
    b.add_argument("--out", type=Path, default=STOCK_MODEL)
    e = sub.add_parser("episode")
    e.add_argument("family", choices=P.FAMILIES)
    e.add_argument("seed", type=int)
    e.add_argument("--split", default="val", choices=P.SPLITS)
    e.add_argument("--policy", default="random")
    e.add_argument("--events", action="store_true")
    args = ap.parse_args(argv)
    if args.cmd == "build-stock":
        doc = build_stock(args.reports.expanduser(), args.cowrie or cowrie_source_dir())
        args.out.write_text(json.dumps(doc, indent=1, sort_keys=True) + "\n")
        print(json.dumps({k: len(v) if isinstance(v, (dict, list)) else v for k, v in doc.items()}, indent=1))
        return 0
    world = World.load()
    res = run_episode(world, EpisodeSpec(args.family, args.seed, args.split), policy=Policy(args.policy),
                      keep_events=args.events)
    print(json.dumps(res, indent=1, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
