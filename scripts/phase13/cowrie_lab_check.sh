#!/usr/bin/env bash
# Phase 13: read-only fact gathering on the Ubuntu VM (design v3 sections 3, 10 and 13; tests N4, N6).
#
#     sudo scripts/phase13/cowrie_lab_check.sh > reports/phase13/cowrie_lab_check.txt
#
# Every command only reads. Nothing is applied to Cowrie, nothing is written inside the container, and
# no firewall, routing or network setting is changed. The control token is read from .env and sent to
# the extension on stdin; it is never printed or passed as a command-line argument.
set -u
cd "$(dirname "$0")/../.." || exit 1
C="${COWRIE_CONTAINER:-cowrie}"
ENV_FILE="${ENV_FILE:-.env}"
envval() { [ -f "$ENV_FILE" ] && sed -n "s/^$1=//p" "$ENV_FILE" | tail -1; }
URL="$(envval CDP_CONTROL_URL)"; URL="${URL:-http://172.28.0.10:2224}"
TOKEN="$(envval CDP_CONTROL_TOKEN)"

echo "== date (UTC) =="; date -u +%Y-%m-%dT%H:%M:%SZ
echo "== docker engine =="; docker version --format 'server {{.Server.Version}} api {{.Server.APIVersion}}' 2>&1
echo "== container =="; docker ps -a --filter "name=^${C}$" --format '{{.Names}}\t{{.Image}}\t{{.Status}}'
echo "== image =="
docker inspect "$C" --format 'image_id={{.Image}} config_image={{.Config.Image}}' 2>/dev/null
IMG="$(docker inspect "$C" --format '{{.Config.Image}}' 2>/dev/null)"
[ -n "$IMG" ] && docker image inspect "$IMG" --format 'labels: version={{index .Config.Labels "org.opencontainers.image.version"}} revision={{index .Config.Labels "org.opencontainers.image.revision"}} base={{index .Config.Labels "org.opencontainers.image.base.digest"}}' 2>/dev/null
docker image inspect cowrie/cowrie:3.1.5 --format 'upstream base present: {{index .RepoDigests 0}}' 2>/dev/null || echo "upstream base tag not present locally"
echo "== mounts =="; docker inspect "$C" --format '{{range .Mounts}}{{.Source}} -> {{.Destination}} rw={{.RW}}{{"\n"}}{{end}}' 2>/dev/null
echo "== user / caps / privileged / published ports =="
docker inspect "$C" --format 'user={{.Config.User}} cap_add={{.HostConfig.CapAdd}} privileged={{.HostConfig.Privileged}} ports={{.NetworkSettings.Ports}}' 2>/dev/null
echo "== docker port (N4: expect only 2222) =="; docker port "$C" 2>&1
echo "== container networks and addresses (N6) =="
docker inspect "$C" --format '{{range $n, $v := .NetworkSettings.Networks}}{{$n}} ip={{$v.IPAddress}} gw={{$v.Gateway}}{{"\n"}}{{end}}' 2>/dev/null
echo "== all docker networks and subnets (N6: 172.28.0.0/24 must not overlap) =="
for n in $(docker network ls -q); do docker network inspect "$n" --format '{{.Name}} {{range .IPAM.Config}}{{.Subnet}} {{end}}'; done
echo "== host routes and addresses =="; ip -br addr; ip route
echo "== host listeners on 2224 (N4: expect none) =="; ss -ltnH 2>/dev/null | awk '$4 ~ /:2224$/' | grep . || echo "none"
echo "== NAT rules mentioning 2224 (N4: expect none) =="
iptables -t nat -S 2>/dev/null | grep -- '2224' || echo "none (iptables nat table)"
echo "== FORWARD chain policy (routed-access behaviour, N3) =="; iptables -S FORWARD 2>/dev/null | head -1 || echo "iptables not readable"
echo "== nftables rules mentioning the controller (expect none) =="
if command -v nft >/dev/null 2>&1; then n="$(nft list ruleset 2>/dev/null | grep -ci controller)"; echo "matches: ${n:-0}"; else echo "nft not installed"; fi
echo "== cowrie version and effective config (no secrets) =="
docker exec -i "$C" python3 - <<'PY' 2>&1 || echo "config dump not available"
import os
# Cowrie 3.1.5 binds cowrie.__version__ to the generated module cowrie._version; the string is inside it.
try:
    from cowrie._version import __version__ as version
except Exception as e:  # noqa: BLE001
    version = f"<unavailable: {type(e).__name__}>"
from cowrie.core.config import CowrieConfig as c
print("cowrie", version if isinstance(version, str) else f"<unexpected {type(version).__name__}>")
# idle_timeout: shell idle limit (bundled default 180). interactive_timeout: SSH connection-age limit, never
# reset by activity (code fallback 300 when unset; D-135 sets 1200).
for s, k in (("honeypot", "hostname"), ("honeypot", "txtcmds_path"), ("honeypot", "contents_path"),
             ("honeypot", "idle_timeout"), ("honeypot", "interactive_timeout"),
             ("honeypot", "authentication_timeout"), ("ssh", "version"), ("telnet", "enabled"),
             ("output_cdpcontrol", "enabled"), ("output_cdpcontrol", "listen_endpoints"),
             ("output_cdpcontrol", "templates_path")):
    print(f"{s}.{k} = {c.get(s, k, fallback='<unset>')}")
print("output_cdpcontrol.token set:", "yes" if os.environ.get("COWRIE_OUTPUT_CDPCONTROL_TOKEN") else "no")
PY
echo "== extension health via ${URL} (N1) =="
if [ -n "$TOKEN" ]; then
  printf 'Authorization: Bearer %s\n' "$TOKEN" | curl -sS -m 5 -H @- "${URL}/internal/v1/health"; echo
else
  echo "CDP_CONTROL_TOKEN not set in ${ENV_FILE}"
fi
echo "== health without token (expect 401) =="; curl -sS -m 5 -o /dev/null -w '%{http_code}\n' "${URL}/internal/v1/health"
echo "== cdpcontrol log lines =="; docker logs "$C" 2>&1 | grep -i cdpcontrol | tail -20
echo "== done =="
