#!/bin/sh
# Acceptance T13 (audit F-25, D-184): after a full Ubuntu reboot, services and state must come back on their own.
# Owner-run on the VM:  sudo deploy/reboot_check.sh   -> prints PASS/FAIL per check, exit 1 on any failure.
# D-294: every check reads /dev/null, never the terminal, and is bounded by `timeout` (REBOOT_CHECK_TIMEOUT seconds,
# default 20), so a stuck check is reported as FAIL and the rest still run. In OT-10 run 3 the first
# `docker compose exec -T` (which still attaches stdin) read the terminal from the background of sudo's pty, was stopped
# by SIGTTIN and never continued, so the script hung there with its output captured.
set -u
cd "$(dirname "$0")/.."
fail=0
limit="${REBOOT_CHECK_TIMEOUT:-20}"
check() {
    timeout -k 5 "$limit" sh -c "$2" </dev/null >/dev/null 2>&1
    rc=$?
    if [ $rc -eq 0 ]; then echo "PASS  $1"
    elif [ $rc -eq 124 ] || [ $rc -eq 137 ]; then echo "FAIL  $1 (no answer within ${limit} s)"; fail=1
    else echo "FAIL  $1"; fail=1; fi
}
check "docker running"                       "systemctl is-active --quiet docker"
check "cowrie container up"                  "docker compose ps --status running --services | grep -qx cowrie"
check "cowrie egress guard in place (F-14)"  "deploy/egress/cdp-cowrie-egress.sh status"
check "firewall executor healthy (Phase 14)" "printf '{\"op\":\"health\"}\\n' | python3 -c 'import socket,sys; s=socket.socket(socket.AF_UNIX); s.settimeout(5); s.connect(\"/run/cdp-firewall/executor.sock\"); s.sendall(sys.stdin.buffer.read()); r=s.recv(4096); sys.exit(0 if b\"\\\"ok\\\": true\" in r else 1)'"
# R-11 (D-291): every block the executor persisted is in the set again; a missing one is named and fails the check
check "firewall blocks restored (R-11)" "python3 deploy/firewall_blocks_check.py"
# Re-audit R-07 (D-191): every private API needs its token (read from the container's own environment), and the
# controller and the guard listen only on their app_plane addresses.
check "ai-core API healthy"                  "docker compose --profile application exec -T ai-core python -c 'import os, urllib.request as u; u.urlopen(u.Request(\"http://127.0.0.1:8000/api/v1/health\", headers={\"Authorization\": \"Bearer \" + os.environ[\"AI_CORE_API_TOKEN\"]}), timeout=3)'"
check "controller healthy"                   "docker compose --profile application exec -T controller python -c 'import os, urllib.request as u; u.urlopen(u.Request(\"http://172.29.0.20:9000/api/v1/health\", headers={\"Authorization\": \"Bearer \" + os.environ[\"CONTROLLER_API_TOKEN\"]}), timeout=3)'"
check "safety guard healthy"                 "docker compose --profile application exec -T safety-guard python -c 'import os, urllib.request as u; u.urlopen(u.Request(\"http://172.29.0.30:9100/api/v1/health\", headers={\"Authorization\": \"Bearer \" + os.environ[\"GUARD_API_TOKEN\"]}), timeout=3)'"
check "session database readable, cursor kept" "python3 -c 'import sqlite3; c=sqlite3.connect(\"file:data/app/db/platform.sqlite3?mode=ro\", uri=True, timeout=5); assert c.execute(\"select count(*) from follower_cursors\").fetchone()[0] >= 1'"
check "controller store survived"            "test -s data/app/state/controller/controller.sqlite3"
# R-11: the block summary (missing ones are named); bounded and kept off the terminal like the checks
timeout --foreground -k 5 "$limit" python3 deploy/firewall_blocks_check.py </dev/null 2>/dev/null || true
[ $fail -eq 0 ] && echo "T13: PASS" || echo "T13: FAIL"
exit $fail
