#!/usr/bin/env python3
"""Watch an attacker's sessions live, read only: Cowrie's commands and ``cdp.deception.*`` events next to the
adaptive agent's decisions and the controller's results. For the owner's live check and OT-13 human sessions.

    python3 scripts/phase13c/watch_live.py [--src-ip 10.77.10.20] [--root ~/projects/Main-Repo]

It reads new lines of the Cowrie log (following the daily rotation) and opens the platform database read-only,
polling once a second. It writes nothing and needs no sudo. Ctrl-C stops it.
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import time
from pathlib import Path
from typing import List, Optional

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from ai_core.adaptive.actions import ACTIONS  # noqa: E402
from ai_core.adaptive.state import decode  # noqa: E402

NAMES = {a.action_id: a.code for a in ACTIONS}
SHOWN = ("cowrie.session.connect", "cowrie.login.success", "cowrie.login.failed", "cowrie.command.input",
         "cowrie.session.closed")


def hhmmss(iso: Optional[str]) -> str:
    return (iso or "")[11:23] or "?"


def format_event(e: dict) -> Optional[str]:
    eid = e.get("eventid", "")
    sid = e.get("session", "?")
    t = hhmmss(e.get("timestamp"))
    if eid == "cowrie.session.connect":
        return f"{t} [{sid}] CONNECT from {e.get('src_ip')}"
    if eid == "cowrie.login.success":
        return f"{t} [{sid}] LOGIN ok as {e.get('username')}"
    if eid == "cowrie.login.failed":
        return f"{t} [{sid}] LOGIN failed"
    if eid == "cowrie.command.input":
        return f"{t} [{sid}] $ {e.get('input')}"
    if eid == "cowrie.session.closed":
        return f"{t} [{sid}] CLOSED"
    if eid.startswith("cdp.deception."):
        keep = {k: v for k, v in e.items() if k in ("profile", "previous_profile", "path", "operation", "command",
                                                     "mode", "delay_ms", "decoy_id", "template", "reason")}
        return f"{t} [{sid}]   COWRIE {eid[len('cdp.deception.'):]} {json.dumps(keep, sort_keys=True)}"
    return None


def format_decision(d: dict) -> str:
    feats = decode(d["state_id"])
    q = json.loads(d["q_values_json"] or "[]")
    permitted = json.loads(d["permitted_json"] or "[]")
    act = d["selected_action"]
    how = "explored" if d["explored"] else "greedy"
    qtxt = f" Q(chosen)={q[act]:.2f} Q(No-op)={q[0]:.2f}" if len(q) > act else ""
    state = " ".join(f"{k}={v}" for k, v in feats.items())
    return (f"{hhmmss(d['decided_at'])} [{d['session_id']}]   AGENT step {d['step_id'].rsplit('#', 1)[1]} "
            f"({d['kind']}, {d['mode']}, policy {d['policy']}) state {d['state_id']}: {state}\n"
            f"{'':14}  -> {NAMES.get(act, act)} ({how}; {len(permitted)} permitted){qtxt}")


def format_result(r: dict) -> str:
    try:
        body = json.loads(r["result_json"] or "{}")
    except ValueError:
        body = {}
    change = ""
    if body.get("previous_profile") or body.get("active_profile"):
        change = f" {body.get('previous_profile')} -> {body.get('active_profile')}"
    return f"{hhmmss(r['recorded_at'])} [{r['session_id']}]   CONTROLLER {r['status']}/{r['result_code']}{change}"


class Watcher:
    def __init__(self, log: Path, db: Path, src_ip: str, *, from_start: bool = False):
        self.log, self.db, self.src_ip = Path(log), Path(db), src_ip
        self.sessions: set = set()
        self.seen_decisions: set = set()
        self.seen_results: set = set()
        self._fh = None
        self._ino = None
        self._open(seek_end=not from_start)

    def _open(self, seek_end: bool) -> None:
        if self._fh:
            self._fh.close()
        self._fh = open(self.log, "r", encoding="utf-8", errors="replace")
        self._ino = self.log.stat().st_ino
        if seek_end:
            self._fh.seek(0, 2)

    def _rotated(self) -> bool:
        try:
            st = self.log.stat()
        except FileNotFoundError:
            return False
        return st.st_ino != self._ino or st.st_size < self._fh.tell()

    def poll_log(self) -> List[str]:
        out = []
        while True:
            line = self._fh.readline()
            if not line:
                if self._rotated():
                    self._open(seek_end=False)
                    continue
                break
            if not line.endswith("\n"):
                self._fh.seek(self._fh.tell() - len(line))
                break
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if e.get("eventid") == "cowrie.session.connect" and e.get("src_ip") == self.src_ip:
                self.sessions.add(e.get("session"))
            if e.get("session") in self.sessions and (e.get("eventid") in SHOWN
                                                      or str(e.get("eventid", "")).startswith("cdp.deception.")):
                text = format_event(e)
                if text:
                    out.append(text)
        return out

    def poll_db(self) -> List[str]:
        if not self.sessions or not self.db.is_file():
            return []
        out = []
        conn = sqlite3.connect(f"file:{self.db}?mode=ro", uri=True, timeout=2)
        conn.row_factory = sqlite3.Row
        try:
            marks = ",".join("?" * len(self.sessions))
            ids = tuple(self.sessions)
            for d in conn.execute(f"SELECT * FROM adaptive_decisions WHERE session_id IN ({marks}) "
                                  "ORDER BY decided_at", ids):
                if d["decision_id"] not in self.seen_decisions:
                    self.seen_decisions.add(d["decision_id"])
                    out.append(format_decision(dict(d)))
            for r in conn.execute(f"SELECT * FROM action_results WHERE session_id IN ({marks}) ORDER BY recorded_at",
                                  ids):
                if r["decision_id"] not in self.seen_results:
                    self.seen_results.add(r["decision_id"])
                    out.append(format_result(dict(r)))
        except sqlite3.Error as e:
            out.append(f"(database busy: {e}; retrying)")
        finally:
            conn.close()
        return out

    def poll(self) -> List[str]:
        return self.poll_log() + self.poll_db()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--src-ip", default="10.77.10.20", help="the attacker's address (default: Kali)")
    ap.add_argument("--root", type=Path, default=Path.home() / "projects" / "Main-Repo",
                    help="the checkout whose data/ holds the lab's records")
    ap.add_argument("--interval", type=float, default=1.0)
    args = ap.parse_args(argv)
    root = args.root.expanduser()
    w = Watcher(root / "data/cowrie/var/log/cowrie/cowrie.json", root / "data/app/db/platform.sqlite3", args.src_ip)
    print(f"watching sessions from {args.src_ip} (Ctrl-C stops)", flush=True)
    try:
        while True:
            for line in w.poll():
                print(line, flush=True)
            time.sleep(args.interval)
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(main())
