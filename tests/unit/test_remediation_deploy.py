"""Audit remediation F-14 (D-177): the Cowrie egress guard script, against a fake iptables (no root needed)."""
import os
import stat
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "deploy/egress/cdp-cowrie-egress.sh"

FAKE_IPTABLES = """#!/bin/sh
# records every call; -C succeeds only once a rule was inserted
echo "$*" >> "$STATE/calls"
case "$*" in
  *" -C DOCKER-USER "*) [ -f "$STATE/present" ] ;;
  *" -I DOCKER-USER "*) touch "$STATE/present" ;;
  *" -D DOCKER-USER "*) rm -f "$STATE/present" ;;
  *" -S DOCKER-USER"*) [ -f "$STATE/present" ] && echo "-A DOCKER-USER -s 172.28.0.10/32 ! -d 172.28.0.0/24 -m comment --comment cdp-cowrie-egress -j DROP" ;;
  *) true ;;
esac
"""


def run(tmp_path, *args):
    fake = tmp_path / "iptables"
    fake.write_text(FAKE_IPTABLES)
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    env = dict(os.environ, IPTABLES=str(fake), STATE=str(tmp_path))
    return subprocess.run(["sh", str(SCRIPT), *args], env=env, capture_output=True, text=True)


def test_apply_is_idempotent_and_scoped_to_cowrie(tmp_path):
    assert run(tmp_path, "apply").stdout.strip() == "cdp-cowrie-egress: applied"
    assert run(tmp_path, "apply").stdout.strip() == "cdp-cowrie-egress: already in place"
    inserts = [c for c in (tmp_path / "calls").read_text().splitlines() if " -I DOCKER-USER " in c]
    assert len(inserts) == 1
    rule = inserts[0]
    for part in ("-s 172.28.0.10", "! -d 172.28.0.0/24", "--ctstate NEW", "-j DROP"):
        assert part in rule
    assert "ens33" not in rule and "OUTPUT" not in rule and "INPUT" not in rule      # never the VM's own traffic


def test_status_and_remove(tmp_path):
    assert run(tmp_path, "status").returncode == 1
    run(tmp_path, "apply")
    assert run(tmp_path, "status").returncode == 0
    assert run(tmp_path, "remove").stdout.strip() == "cdp-cowrie-egress: removed"
    assert run(tmp_path, "status").returncode == 1
    assert run(tmp_path, "bogus").returncode == 64
