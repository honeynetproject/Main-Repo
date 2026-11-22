#!/usr/bin/env python3
"""Phase 14 lab checks (OT-10: L14-1 to L14-8; D-293). Standard library only.

Run on the Ubuntu VM from the repository root, one step at a time, as yourself. Each step first runs ``sudo -v`` in
the open (type your password there if asked), then calls ``sudo -n`` for what needs root, and tells you when to act on
Kali:

    .venv/bin/python scripts/phase14/lab_checks.py setup
    .venv/bin/python scripts/phase14/lab_checks.py l14-1
    .venv/bin/python scripts/phase14/lab_checks.py l14-2
    .venv/bin/python scripts/phase14/lab_checks.py l14-3
    .venv/bin/python scripts/phase14/lab_checks.py l14-4
    .venv/bin/python scripts/phase14/lab_checks.py l14-5
    .venv/bin/python scripts/phase14/lab_checks.py l14-6
    .venv/bin/python scripts/phase14/lab_checks.py l14-7-before
    .venv/bin/python scripts/phase14/lab_checks.py l14-7-after
    .venv/bin/python scripts/phase14/lab_checks.py l14-8
    .venv/bin/python scripts/phase14/lab_checks.py finish

No shell functions to paste (OT-10 run 2 lost them in a new terminal). The executor is reached with Python, never
``nc -U`` (Ubuntu's AppArmor profile for nc.openbsd refuses its socket, run 1). The guard's records are read directly
from ``data/app/state/safety_guard/guard.sqlite3`` (read-only), so no token is used or printed. Every step unblocks
Kali where the next check needs it unblocked, and records its result in ``docs/phases/evidence/phase14_lab.json``.

D-294 (OT-10 run 3): no captured command can wait on the terminal. Captured calls get ``/dev/null`` as stdin and use
``sudo -n``, so they fail at once with a reason instead of prompting unseen; long ones print a progress line first;
``reboot_check.sh`` is shown live as it runs. ``l14-8`` and ``finish`` unblock Kali, so they refuse to run while the
latest ``l14-7-before`` has no later passing ``l14-7-after`` (``--abandon-l14-7`` overrides, and is recorded).
"""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE = ROOT / "docs/phases/evidence/phase14_lab.json"
KALI = "10.77.10.20"
SERVICES = ("cowrie", "ai-core", "controller", "safety-guard", "dashboard")
TRIGGER = "ssh -p 2222 -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -W 198.51.100.1:80 <user>@10.77.10.10"
RECONNECT = "ssh -p 2222 -o ConnectTimeout=5 <user>@10.77.10.10"
BOUNDARY = 'for p in 2222 2224 8000 9000 9100 8501; do nc -z -w3 10.77.10.10 $p && echo "$p OPEN" || echo "$p closed"; done'
CLIENT = ("import socket,sys; s=socket.socket(socket.AF_UNIX); s.settimeout(10); "
          "s.connect('/run/cdp-firewall/executor.sock'); s.sendall(sys.argv[1].encode()+b'\\n'); "
          "print(s.recv(65536).decode().strip())")
SUDO = ["sudo", "-n"]          # captured calls never prompt: every step first runs an uncaptured ``sudo -v`` (D-294)
STREAM_TIMEOUT_S = 300          # reboot_check.sh bounds each check itself (20 s); this only stops a runaway
GATED = ("l14-8", "finish")     # both unblock Kali, which destroys the persisted block L14-7 checks after the reboot
IDS = {"setup": "setup", "l14-1": "L14-1", "l14-2": "L14-2", "l14-3": "L14-3", "l14-4": "L14-4", "l14-5": "L14-5",
       "l14-6": "L14-6", "l14-7-before": "L14-7-before", "l14-7-after": "L14-7", "l14-8": "L14-8", "finish": "finish"}


class SudoError(RuntimeError):
    """``sudo -v`` failed, or sudo still wants a password for non-interactive calls: the step does not start."""


def stream_lines(argv, cwd, timeout_s: int = STREAM_TIMEOUT_S, show=None):
    """Run ``argv`` showing each output line as it arrives, and keep the lines. Returns ``(exit code, lines)``.

    Stdin is /dev/null, so nothing it starts can read the terminal (D-294). After ``timeout_s`` it is sent SIGTERM
    (sudo passes that on to its command), then SIGKILL; the exit code is then None."""
    show = show or (lambda line: print("    " + line, flush=True))
    proc = subprocess.Popen(argv, cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True, bufsize=1)
    lines = []

    def pump():
        for raw in proc.stdout:
            lines.append(raw.rstrip("\n"))
            show(lines[-1])

    reader = threading.Thread(target=pump, daemon=True)
    reader.start()
    try:
        code = proc.wait(timeout=timeout_s)
    except subprocess.TimeoutExpired:
        for stop in (proc.terminate, proc.kill):
            try:
                stop()
                proc.wait(timeout=10)
                break
            except (OSError, subprocess.TimeoutExpired):
                continue
        code = None
    reader.join(timeout=5)
    if code is None:
        lines.append(f"(stopped: no exit within {timeout_s} s)")
        show(lines[-1])
    return code, lines


class Lab:
    """Every outside effect goes through ``run`` (captured), ``tty`` (uncaptured), ``stream`` (shown live and kept),
    ``ask`` and ``sleep``, so the steps can be tested with fakes."""

    def __init__(self, run=None, ask=None, sleep=time.sleep, root: Path = ROOT, tty=None, stream=None):
        self.run = run or (lambda argv: subprocess.run(argv, cwd=root, stdin=subprocess.DEVNULL, capture_output=True,
                                                       text=True))
        self.tty = tty or (lambda argv: subprocess.run(argv, cwd=root).returncode)
        self.stream = stream or (lambda argv: stream_lines(argv, root))
        self.ask = ask or (lambda prompt: input(prompt))
        self.sleep = sleep
        self.root = root

    # ---- helpers ------------------------------------------------------------------------------------------------
    def sudo_ready(self) -> None:
        """Ask for the sudo password in the open, then prove a captured ``sudo -n`` needs none (D-294)."""
        print("sudo -v (type your sudo password if asked) ...", flush=True)
        if self.tty(["sudo", "-v"]) != 0:
            raise SudoError("sudo -v failed (wrong password, or Ctrl+C)")
        probe = self.run(SUDO + ["true"])
        if probe.returncode != 0:
            raise SudoError("sudo -v worked, but a non-interactive sudo call still asks for a password: "
                            + (probe.stderr or "").strip()[-200:])

    def note(self, text: str) -> None:
        print(f"... {text}", flush=True)

    def prompt(self, text: str) -> str:
        answer = self.ask(text)
        self.tty(["sudo", "-v"])        # silent while cached; asks in the open if your time on Kali outlasted it
        return answer

    def executor(self, req: dict) -> dict:
        out = self.run(SUDO + ["python3", "-I", "-c", CLIENT, json.dumps(req)])
        try:
            return json.loads(out.stdout)
        except ValueError:
            return {"ok": False, "code": "executor_unreachable", "detail": (out.stderr or "").strip()[-200:]}

    def unblock_kali(self, tag: str) -> dict:
        return self.executor({"op": "unblock_source_ip", "ip": KALI, "request_id": f"phase14-{tag}"})

    def blocked(self) -> list:
        return self.executor({"op": "list_blocked"}).get("blocked") or []

    def guard_mode(self) -> str:
        m = re.search(r"^GUARD_MODE=(\S*)", (self.root / ".env").read_text(), re.M)
        return m.group(1) if m else ""

    def set_mode(self, mode: str) -> None:
        env = self.root / ".env"
        text = env.read_text()
        text = re.sub(r"^GUARD_MODE=.*$", f"GUARD_MODE={mode}", text, flags=re.M) if re.search(
            r"^GUARD_MODE=", text, re.M) else text.rstrip("\n") + f"\nGUARD_MODE={mode}\n"
        env.write_text(text)
        self.note(f"GUARD_MODE={mode}: recreating the safety-guard container (sudo docker compose up -d) ...")
        self.run(SUDO + ["docker", "compose", "--profile", "application", "up", "-d", "safety-guard"])
        print("waiting 20 s for the guard to start and catch up on the log ...")
        self.sleep(20)

    def records(self) -> list:
        db = self.root / "data/app/state/safety_guard/guard.sqlite3"
        if not db.is_file():
            return []
        c = sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)
        c.row_factory = sqlite3.Row
        try:
            return [dict(r) for r in c.execute("SELECT seq, session_id, source_ip, trigger_id, mode, block_status, "
                                               "disconnect_status, verified, created_at FROM containment_events "
                                               "ORDER BY seq")]
        finally:
            c.close()

    def mark(self) -> int:
        return max((r["seq"] for r in self.records()), default=0)

    def wait_record(self, mark: int, timeout_s: int = 45):
        """The first guard record after ``mark`` once it is final (no pending status), or None."""
        self.note(f"waiting up to {timeout_s} s for the guard's record ...")
        for _ in range(timeout_s):
            new = [r for r in self.records() if r["seq"] > mark]
            if new and "pending" not in (new[0]["block_status"], new[0]["disconnect_status"]):
                return new[0]
            self.sleep(1)
        return None

    def forwards(self) -> int:
        log = self.root / "data/cowrie/var/log/cowrie/cowrie.json"
        return log.read_text(errors="replace").count('"cowrie.direct-tcpip.request"') if log.is_file() else 0

    def counter(self) -> int:
        out = self.run(SUDO + ["iptables", "-L", "DOCKER-USER", "-v", "-n", "-x"]).stdout
        line = next((l for l in out.splitlines() if "cdp-firewall-executor" in l), "")
        return int(line.split()[0]) if line.split() and line.split()[0].isdigit() else -1

    def boot_id(self) -> str:
        return Path("/proc/sys/kernel/random/boot_id").read_text().strip()

    def trigger(self) -> None:
        self.prompt(f"\nOn Kali, run the trigger (log in, wait 15 s, Ctrl+C if still open):\n  {TRIGGER}\n"
                    "Press Enter here when done ... ")

    def yes(self, question: str) -> bool:
        return self.prompt(question + " [y/n] ").strip().lower().startswith("y")

    # ---- steps --------------------------------------------------------------------------------------------------
    def setup(self):
        self.note("sudo systemctl daemon-reload ...")
        self.run(SUDO + ["systemctl", "daemon-reload"])
        f = {"unblock": self.unblock_kali("setup") if KALI in self.blocked() else None}
        if self.guard_mode() != "detect":
            self.set_mode("detect")
        f["guard_mode"] = self.guard_mode()
        f["health"] = self.executor({"op": "health"})
        self.note("listing the containers (sudo docker compose ps) ...")
        ps = self.run(SUDO + ["docker", "compose", "--profile", "application", "ps", "--all", "--format", "json"]).stdout
        try:
            items = json.loads(ps) if ps.strip().startswith("[") else [json.loads(l) for l in ps.splitlines() if l.strip()]
        except ValueError:
            items = []
        f["services"] = {i.get("Service"): i.get("State") for i in items}
        reasons = [f"service not running: {s}" for s in SERVICES if f["services"].get(s) != "running"]
        h = f["health"]
        if not (h.get("ok") and h.get("rule_present")) or h.get("blocked") or h.get("missing"):
            reasons.append(f"executor not healthy and empty: {h}")
        if f["guard_mode"] != "detect":
            reasons.append("GUARD_MODE is not detect")
        return reasons, f

    def l14_1(self):
        expected = {"10.77.20.20": "protected_address", "192.168.23.1": "protected_address",
                    "8.8.8.8": "outside_attacker_networks", "not-an-ip": "invalid_ip"}
        f = {ip: self.executor({"op": "block_source_ip", "ip": ip, "request_id": "l14-1", "session_id": "l14"})
             for ip in expected}
        return [f"{ip}: {r}" for ip, r in f.items() if r.get("ok") or r.get("code") != expected[ip]], f

    def l14_2(self):
        if self.guard_mode() != "detect":
            self.set_mode("detect")
        mark, before = self.mark(), self.forwards()
        self.trigger()
        rec = self.wait_record(mark)
        f = {"forward_events_added": self.forwards() - before, "record": rec, "blocked": self.blocked()}
        reasons = []
        if f["forward_events_added"] < 1:
            reasons.append("Cowrie logged no cowrie.direct-tcpip.request")
        if not rec or (rec["trigger_id"], rec["mode"], rec["block_status"], rec["disconnect_status"]) != (
                "T-PF", "detect", "skipped", "skipped"):
            reasons.append(f"expected a T-PF detect record with skipped statuses, got {rec}")
        if f["blocked"]:
            reasons.append(f"something is blocked in detect mode: {f['blocked']}")
        return reasons, f

    def l14_3(self):
        self.set_mode("enforce")
        mark = self.mark()
        self.trigger()
        rec = self.wait_record(mark)
        timed_out = self.yes(f"\nOn Kali, run:\n  {RECONNECT}\nDid it time out (no password prompt)?")
        f = {"record": rec, "blocked": self.blocked(), "drop_counter": self.counter(), "kali_timed_out": timed_out}
        reasons = []
        if not rec or rec["mode"] != "enforce" or rec["block_status"] != "verified" or rec["disconnect_status"] not in (
                "verified", "not_live") or not rec["verified"]:
            reasons.append(f"expected a verified enforce record, got {rec}")
        if KALI not in f["blocked"]:
            reasons.append("Kali is not in cdp_blocked")
        if f["drop_counter"] <= 0:
            reasons.append("the executor's DROP rule counted no packet")
        if not timed_out:
            reasons.append("Kali could still connect")
        return reasons, f

    def l14_4(self):
        f = {"unblock": self.unblock_kali("l14-4")}
        self.note("stopping the firewall executor (sudo systemctl stop) ...")
        self.run(SUDO + ["systemctl", "stop", "cdp-firewall-executor.service"])
        mark = self.mark()
        try:
            self.trigger()
            rec = self.wait_record(mark)
        finally:
            self.note("starting the firewall executor again (sudo systemctl start) ...")
            self.run(SUDO + ["systemctl", "start", "cdp-firewall-executor.service"])
            self.sleep(2)
        f.update(record=rec, health_after=self.executor({"op": "health"}))
        reasons = []
        if not f["unblock"].get("ok"):
            reasons.append(f"could not unblock Kali first: {f['unblock']}")
        if not rec or rec["block_status"] != "failed" or rec["verified"]:
            reasons.append(f"expected block_status failed and verified 0, got {rec}")
        if not f["health_after"].get("ok"):
            reasons.append("the executor did not come back")
        return reasons, f

    def l14_5(self):
        f = {"unblock": self.unblock_kali("l14-5")}
        mark = self.mark()
        self.note("restarting the safety-guard container (sudo docker compose restart) ...")
        self.run(SUDO + ["docker", "compose", "--profile", "application", "restart", "safety-guard"])
        print("waiting 20 s for the guard to catch up ...")
        self.sleep(20)
        new = [r for r in self.records() if r["seq"] > mark]
        f.update(new_records=new, blocked=self.blocked())
        reasons = [f"a new {r['mode']} record after the restart: {r}" for r in new if r["mode"] != "historical"]
        if f["blocked"]:
            reasons.append(f"blocked after the restart: {f['blocked']}")
        return reasons, f

    def l14_6(self):
        f = {"unblock": self.unblock_kali("l14-6"), "blocked": self.blocked()}
        f["kali_reached_prompt"] = self.yes(f"\nOn Kali, run:\n  {RECONNECT}\nDid it reach the password prompt "
                                            "(press Ctrl+C there)?")
        reasons = [] if f["blocked"] == [] and f["kali_reached_prompt"] else [f"still blocked or no prompt: {f}"]
        return reasons, f

    def l14_7_before(self):
        if self.guard_mode() != "enforce":
            self.set_mode("enforce")
        mark = self.mark()
        self.trigger()
        f = {"record": self.wait_record(mark), "blocked": self.blocked(), "health": self.executor({"op": "health"}),
             "boot_id": self.boot_id()}
        reasons = [] if KALI in f["blocked"] and f["health"].get("persisted") else ["no persisted block of Kali"]
        if not reasons:
            print("\nNow save your work, then reboot (this also ends the desktop session):\n  sudo systemctl reboot -i\n"
                  "After the reboot run:  sudo -v   then   .venv/bin/python scripts/phase14/lab_checks.py l14-7-after\n"
                  "Do not run l14-8 or finish before l14-7-after passes: both unblock Kali.")
        return reasons, f

    def l14_7_after(self):
        before = next((r.get("facts", {}).get("boot_id") for r in reversed(load_evidence()["runs"])
                       if r["step"] == "l14-7-before"), None)
        self.note("running sudo deploy/reboot_check.sh; each check prints PASS or FAIL as it finishes "
                  "(at most 20 s each) ...")
        code, lines = self.stream(SUDO + ["deploy/reboot_check.sh"])
        f = {"rebooted": bool(before) and before != self.boot_id(), "reboot_check": lines, "reboot_check_exit": code,
             "blocked": self.blocked(), "health": self.executor({"op": "health"})}
        reasons = []
        if not f["rebooted"]:
            reasons.append("no reboot since l14-7-before (same boot id)")
        if "T13: PASS" not in [line.strip() for line in lines]:
            reasons.append("reboot_check.sh did not end with T13: PASS")
        if KALI not in f["blocked"] or f["health"].get("missing"):
            reasons.append(f"the block was not restored: {f['health']}")
        return reasons, f

    def l14_8(self):
        f = {"unblock": self.unblock_kali("l14-8")}
        print(f"\nOn Kali, run:\n  {BOUNDARY}")
        f["only_2222_open"] = self.yes("Was 2222 the only OPEN port (paste the output into the chat too)?")
        return ([] if f["only_2222_open"] else ["another port answered, or 2222 did not"]), f

    def finish(self):
        f = {"unblock": self.unblock_kali("finish")}
        if self.guard_mode() != "detect":
            self.set_mode("detect")
        f.update(guard_mode=self.guard_mode(), health=self.executor({"op": "health"}))
        ok = f["guard_mode"] == "detect" and f["health"].get("ok") and not f["health"].get("blocked")
        return ([] if ok else [f"not back to detect with nothing blocked: {f}"]), f


def load_evidence() -> dict:
    return json.loads(EVIDENCE.read_text()) if EVIDENCE.is_file() else {"format": "cdp-phase14-lab-v1", "checks": {},
                                                                         "runs": []}


def l14_7_pending(doc: dict) -> bool:
    """True while the latest ``l14-7-before`` has no later passing ``l14-7-after``: the reboot check is still due."""
    runs = doc.get("runs") or []
    last = max((i for i, r in enumerate(runs) if r.get("step") == "l14-7-before"), default=None)
    return last is not None and not any(r.get("step") == "l14-7-after" and r.get("pass") for r in runs[last + 1:])


def refusal(step: str) -> str:
    return (f"{step} refused: the latest l14-7-before has no passing l14-7-after after it. {step} unblocks Kali, which "
            "destroys the persisted block that L14-7 checks after the reboot. Nothing was run or recorded.\n"
            "Next: if you have not rebooted since l14-7-before, sudo systemctl reboot -i; then  sudo -v  and  "
            ".venv/bin/python scripts/phase14/lab_checks.py l14-7-after\n"
            f"Only to give up on L14-7 and put the lab back anyway, add --abandon-l14-7 to {step} (it is recorded).")


def record(step: str, reasons: list, facts: dict, commit: str) -> dict:
    doc = load_evidence()
    run = {"at": datetime.now(timezone.utc).isoformat(), "commit": commit, "step": step, "id": IDS[step],
           "pass": not reasons, "reasons": reasons, "facts": facts}
    doc["runs"].append(run)
    doc["checks"][IDS[step]] = {k: run[k] for k in ("at", "step", "pass", "reasons")}
    EVIDENCE.parent.mkdir(parents=True, exist_ok=True)
    EVIDENCE.write_text(json.dumps(doc, indent=2, sort_keys=True, default=str) + "\n")
    return run


def main(argv=None, lab: Lab = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("step", choices=list(IDS))
    ap.add_argument("--abandon-l14-7", action="store_true",
                    help="let l14-8 or finish run although L14-7 has not passed since the last l14-7-before")
    args = ap.parse_args(argv)
    pending = args.step in GATED and l14_7_pending(load_evidence())
    if pending and not args.abandon_l14_7:
        print(refusal(args.step))
        return 2
    lab = lab or Lab()
    try:
        lab.sudo_ready()
    except SudoError as e:
        print(f"{args.step} not started: {e}. Nothing was recorded.")
        return 2
    reasons, facts = getattr(lab, args.step.replace("-", "_"))()
    if pending:
        facts["l14_7_gate"] = "abandoned: L14-7 had not passed since the last l14-7-before"
    commit = lab.run(["git", "rev-parse", "--short=12", "HEAD"]).stdout.strip()
    run = record(args.step, reasons, facts, commit)
    for line in json.dumps(facts, indent=1, sort_keys=True, default=str).splitlines()[:50]:
        print(line)
    print(f"{run['id']} recorded in {EVIDENCE.relative_to(ROOT)}")
    print("PASS" if run["pass"] else "FAIL: " + "; ".join(reasons))
    return 0 if run["pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
