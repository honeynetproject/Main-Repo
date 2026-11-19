#!/bin/sh
# Audit F-14 (D-177): stop the honeypot container from opening NEW outbound connections, without touching the
# VM's own networking (the NAT adapter, the default route and the VM <-> host connection stay as they are).
#
#   sudo deploy/egress/cdp-cowrie-egress.sh apply     # idempotent; also run at boot by cdp-cowrie-egress.service
#   sudo deploy/egress/cdp-cowrie-egress.sh status    # prints the rules and exits 0 when they are in place
#   sudo deploy/egress/cdp-cowrie-egress.sh verify    # proves from INSIDE the Cowrie container that egress fails
#   sudo deploy/egress/cdp-cowrie-egress.sh remove    # maintenance windows only (record it in the runbook log)
#
# Scope: packets FORWARDed from Cowrie's static control_plane address (172.28.0.10, compose.yaml) to anywhere
# outside the control_plane subnet, in conntrack state NEW. Replies to inbound SSH sessions are ESTABLISHED and
# unaffected; container-to-container traffic on control_plane is exempt. Docker evaluates DOCKER-USER before its
# own rules for every forwarded packet. Residual (documented in docs/RUNBOOK.md): name resolution through the
# Docker embedded resolver is performed by dockerd on the host, so DNS queries can still leave the VM.
set -eu
COWRIE_IP="${CDP_COWRIE_IP:-172.28.0.10}"
CONTROL_NET="${CDP_CONTROL_NET:-172.28.0.0/24}"
COWRIE_PY="${CDP_COWRIE_PY:-/cowrie/cowrie-env/bin/python3}"
TAG="cdp-cowrie-egress"
IPT="${IPTABLES:-iptables}"

rule() {  # $1 = -C | -I | -D
  if [ "$1" = "-I" ]; then
    "$IPT" -w -I DOCKER-USER 1 -s "$COWRIE_IP" ! -d "$CONTROL_NET" -m conntrack --ctstate NEW \
      -m comment --comment "$TAG" -j DROP
  else
    "$IPT" -w "$1" DOCKER-USER -s "$COWRIE_IP" ! -d "$CONTROL_NET" -m conntrack --ctstate NEW \
      -m comment --comment "$TAG" -j DROP
  fi
}

case "${1:-status}" in
  apply)
    "$IPT" -w -N DOCKER-USER 2>/dev/null || true           # Docker creates it; tolerate running before dockerd
    if rule -C 2>/dev/null; then echo "$TAG: already in place"; else rule -I; echo "$TAG: applied"; fi
    ;;
  remove)
    while rule -C 2>/dev/null; do rule -D; done
    echo "$TAG: removed"
    ;;
  status)
    "$IPT" -w -S DOCKER-USER | grep -- "$TAG" || { echo "$TAG: NOT in place"; exit 1; }
    ;;
  verify)
    rule -C 2>/dev/null || { echo "$TAG: rule missing"; exit 1; }
    # 192.0.2.1 (TEST-NET-1) never answers, so success would only be a timeout either way; use a public resolver
    # address on TCP 53, which answers when egress works.
    if docker exec cowrie "$COWRIE_PY" -c "import socket; socket.create_connection(('1.1.1.1', 53), 5).close()" \
        >/dev/null 2>&1; then
      echo "$TAG: FAIL - Cowrie opened an outbound connection"; exit 2
    fi
    echo "$TAG: PASS - outbound connection from Cowrie refused or dropped"
    ;;
  *) echo "usage: $0 apply|remove|status|verify" >&2; exit 64 ;;
esac
