#!/bin/sh
# Install the CDP firewall executor (audit F-02, D-034). Run as root on the Ubuntu VM. Idempotent.
# Afterwards set FIREWALL_EXECUTOR_GID in .env to the printed group id so the safety-guard container can use the socket.
set -eu
HERE=$(cd "$(dirname "$0")" && pwd)
command -v ipset >/dev/null || apt-get install -y ipset
getent group cdp-firewall >/dev/null || groupadd --system cdp-firewall
install -d -m 0755 /usr/local/lib/cdp
install -m 0644 "$HERE/cdp_firewall_executor.py" /usr/local/lib/cdp/cdp_firewall_executor.py
install -m 0644 "$HERE/cdp-firewall-executor.service" /etc/systemd/system/cdp-firewall-executor.service
systemctl daemon-reload
systemctl enable --now cdp-firewall-executor.service
echo "FIREWALL_EXECUTOR_GID=$(getent group cdp-firewall | cut -d: -f3)"
echo "verify: printf '{\"op\":\"health\"}\\n' | sudo nc -U /run/cdp-firewall/executor.sock"
