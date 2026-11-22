"""Phase 13 v2: rehearse the T09-v2 lab probes in-process against a local Cowrie 3.1.5 (D-233). [IMPL], not [LAB].

Runs every probe of ``deception_lab_test.py`` through Cowrie's own interactive shell with the v3 hooks installed, then
scores the transcripts and events with the lab tool's own evaluators. Each probe is driven as ``SshSession.run``
drives it live: the command, then a marker line typed at once (under Profile C, while the command waits for its
delay), plus Profile C's timed echoes. The first version sent one line at a time and so never typed ahead, which is
why it passed while the lab found typed-ahead lines lost under Profile C (OT-09 run 1, D-242). It shows that the lab tool's expectations
match what extension v3 produces on the real Cowrie classes before the owner runs the lab. No SSH, no network, no
Docker: the shell runs in-process, every network call is trapped (and must not happen), and Profile C's delays run
on a deterministic clock (its wall-clock timings are therefore synthetic and are not evidence).

    <venv-cowrie>/bin/python -I scripts/phase13v2/lab_rehearsal.py [--out <file>]

The interpreter must have cowrie==3.1.5 installed (a scratch venv; see OT-02). Run it from a scratch directory.
"""
from __future__ import annotations

import argparse
import json
import os
import socket
import sys
import re
import tempfile
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "cowrie" / "extension"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import cdpcontrol_core as core  # noqa: E402
import cdpcontrol_hook as hook  # noqa: E402
import cdpdeception_core as dc  # noqa: E402
import deception_lab_test as lab  # noqa: E402

import cowrie.shell.command as C  # noqa: E402
import cowrie.shell.pipe as PIPE  # noqa: E402
import cowrie.shell.protocol as P  # noqa: E402
from cowrie.core.config import CowrieConfig  # noqa: E402
from cowrie.core.events import EventDispatcher, EventLog  # noqa: E402
from cowrie.test.fake_server import FakeAvatar, FakeServer  # noqa: E402
from cowrie.test.fake_transport import FakeTransport  # noqa: E402
from twisted.internet import task  # noqa: E402

import cdpdeception_cowrie as binding  # noqa: E402

TRAPPED = []
LOST = "<typed-ahead marker line never ran>"


def trap_network() -> None:
    def trap(name):
        def f(*a, **k):
            TRAPPED.append(name)
            raise OSError(f"rehearsal: network call {name} trapped")
        return f
    for name in ("socket", "create_connection", "getaddrinfo", "gethostbyname"):
        setattr(socket, name, trap(f"socket.{name}"))


class Session:
    def __init__(self, sid, registry):
        self.sid, self.events = sid, []
        sink = self

        class Sink:
            def write(self, ev):
                sink.events.append(ev)
                eid = ev.get("eventid")
                if eid == "cowrie.session.connect":
                    registry.session_connected(sid)
                elif eid == "cowrie.command.input":
                    registry.command_input(sid, ev.get("input", ""))
        self.log = EventLog(EventDispatcher([Sink()], logmsg=lambda *a, **k: None), session=sid, protocol="ssh",
                            src_ip="198.51.100.77")
        self.proto = P.HoneyPotInteractiveProtocol(FakeAvatar(FakeServer()))
        self.tr = FakeTransport("", "31337")
        pt = self.tr.transport.session.conn.transport
        pt.transportId, pt.events, self.tr.events = sid, self.log, self.log
        self.log.dispatch("cowrie.session.connect", "New connection")
        self.proto.makeConnection(self.tr)

    def drain(self, clock) -> None:
        for _ in range(600):                         # until every delayed call (delays, stock apt's pauses) has run
            if clock is None or not clock.getDelayedCalls():
                break
            clock.advance(1)

    def single(self, line, clock=None) -> str:
        """One line on its own (Profile C's timed echoes): its whole output, prompt included."""
        mark = len(self.tr.value())
        self.proto.lineReceived(line.encode())
        self.drain(clock)
        return self.tr.value()[mark:].decode("utf-8", "replace")

    def run(self, line, clock=None) -> str:
        """One probe as the live tool runs it: the command, then ``echo <marker>`` typed at once. Returns the output
        before the marker's output (the fake transport echoes no keystrokes, so there is no echo to drop), or
        LOST when the marker line never ran."""
        marker = f"__CDP_{uuid.uuid4().hex[:10]}__"
        mark = len(self.tr.value())
        self.proto.lineReceived(line.encode())
        self.proto.lineReceived(f"echo {marker}".encode())
        self.drain(clock)
        text = re.sub(r"\x1b\[[0-9;?]*[hl]", "", self.tr.value()[mark:].decode("utf-8", "replace"))
        lines = text.replace("\r\n", "\n").replace("\r", "").split("\n")
        end = next((i for i, ln in enumerate(lines) if ln.rstrip().endswith(marker)), None)
        if end is None:
            return LOST
        return "\n".join(lines[:end]).strip("\n")

    def lines(self, *lines) -> str:
        mark = len(self.tr.value())
        for line in lines:
            self.proto.lineReceived(line.encode())
        return self.tr.value()[mark:].decode("utf-8", "replace")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", help="write the per-profile results with transcripts here (JSON, scratch only)")
    ap.add_argument("--evidence", help="write pass/fail only (no transcripts) here, e.g. "
                                       "docs/phases/evidence/phase13v2_rehearsal.json")
    args = ap.parse_args(argv)
    for option, value in (("internet_facing_ip", "10.20.30.40"), ("internet_facing_ipv6", ""),
                          ("download_path", tempfile.mkdtemp(prefix="cdp-rehearsal-"))):
        CowrieConfig.set("honeypot", option, value)
    trap_network()
    clock = task.Clock()
    C.reactor = clock
    registry = core.Registry(instance_id="rehearsal", clock=lambda: 0.0, seed_fn=lambda sid: 11)
    registry.set_applicable(core.PROFILES)
    content = dc.load_content(ROOT / "cowrie" / "extension" / "content")
    binder = binding.Binder(registry, content)
    errors = []
    hook.install(P.HoneyPotBaseProtocol, registry, binder, lambda k, s: errors.append(k))
    hook.install_redirect_hook(PIPE.PipeProtocol, binder, lambda k, s: errors.append(k))
    results = {}
    for i, profile in enumerate(lab.PROFILES):
        s = Session(f"rehearse{i:04d}", registry)
        before = {cmd: s.run(cmd, clock) for cmd in lab.PROBES[profile]}
        if profile == "PROFILE_C":
            for k in range(lab.TIMED_PROBES):
                s.single(f"echo cdp-t{k}", clock)
        did = "12345678-1234-4123-8123-%012d" % i
        res = registry.apply(s.sid, profile, did)
        binder.on_applied(s.sid, res, {"action_id": lab.ACTION_FOR[profile], "decision_id": did})
        applied = {"status": 200 if res.ok else 422, "decision_id": did, "active_profile": registry.profile_of(s.sid)}
        after = {cmd: s.run(cmd, clock) for cmd in lab.PROBES[profile]}
        if profile == "PROFILE_C":
            for k in range(lab.TIMED_PROBES):
                s.single(f"echo cdp-u{k}", clock)
        timings = {"before": [0.01, 0.01, 0.01], "after": [0.9, 1.2, 0.7]} if profile == "PROFILE_C" else {}
        if profile == "PROFILE_E":
            after["__ssh_lure__"] = s.lines("ssh admin@db-prod-01", "x", "x", "x")
        chk = lab.evaluate_profile(profile, s.sid, before, after, applied, s.events, timings)
        results[profile] = dict(chk.summary(), transcripts={"before": before, "after": after})
    ok = all(r["pass"] for r in results.values()) and not TRAPPED and not errors and binder.errors == 0
    summary = {"label": "[IMPL] in-process rehearsal against the cowrie==3.1.5 classes; not lab evidence",
               "profiles": {p: {"pass": r["pass"], "passed": r["passed"], "total": r["passed"] + r["failed"]}
                            for p, r in results.items()},
               "network_calls_trapped": TRAPPED, "hook_errors": errors, "binder_errors": binder.errors, "pass": ok}
    if args.out:
        Path(args.out).write_text(json.dumps({"summary": summary, "checks": results}, indent=2) + "\n")
    if args.evidence:
        from datetime import datetime, timezone
        Path(args.evidence).write_text(json.dumps({
            "schema": "cdp-phase13v2-rehearsal-v1",
            "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "tool": "scripts/phase13v2/lab_rehearsal.py", "cowrie_version": "3.1.5",
            "content_sets": {k: v["sha256"] for k, v in content.health().items()}, "summary": summary,
            "checks": {p: [{"id": c["id"], "check": c["check"], "pass": c["pass"]} for c in r["checks"]]
                       for p, r in results.items()}}, indent=2, sort_keys=True) + "\n")
    for p, r in summary["profiles"].items():
        print(f"{p}: {'PASS' if r['pass'] else 'FAIL'} {r['passed']} / {r['total']}")
    print(f"{'PASS' if ok else 'FAIL'} rehearsal (network calls trapped: {len(TRAPPED)})")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
