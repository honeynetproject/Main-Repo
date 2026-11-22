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
systemctl enable cdp-firewall-executor.service
systemctl restart cdp-firewall-executor.service    # a re-install takes effect at once (R-11, D-291)
echo "FIREWALL_EXECUTOR_GID=$(getent group cdp-firewall | cut -d: -f3)"
echo "verify: sudo python3 -I -c 'import socket; s=socket.socket(socket.AF_UNIX); s.connect(\"/run/cdp-firewall/executor.sock\"); s.sendall(b\"{\\\"op\\\":\\\"health\\\"}\\n\"); print(s.recv(4096).decode())'"
echo "(not nc -U: Ubuntu's AppArmor profile for nc.openbsd refuses this socket, even under sudo)"
