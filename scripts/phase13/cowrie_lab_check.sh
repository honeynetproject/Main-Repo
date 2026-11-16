#!/usr/bin/env bash
# Phase 13: read-only fact gathering for the isolated-lab Cowrie checks (specification section 5, "Cowrie VM tests").
#
# Run on the Ubuntu VM from the repository root, as the operator (the container runtime needs sudo here):
#     sudo scripts/phase13/cowrie_lab_check.sh > reports/phase13/cowrie_lab_check.txt
#
# Every command below only reads: no profile is applied, no file is written inside the container, no
# firewall or network setting is touched. It records the facts the Phase 13 report needs:
# the running image digest, the Cowrie version, the operator configuration actually in effect, which
# paths are mounted, and whether txtcmds/contents paths are reachable from the host (they are not in the
# pinned deployment). Nothing here is evidence that a profile changes Cowrie behaviour.
set -u
C="${COWRIE_CONTAINER:-cowrie}"
echo "== date (UTC) =="; date -u +%Y-%m-%dT%H:%M:%SZ
echo "== container =="; docker ps -a --filter "name=^${C}$" --format '{{.Names}}\t{{.Image}}\t{{.Status}}'
echo "== image digest =="; docker inspect "$C" --format '{{.Image}} {{index .Config.Image}}' 2>/dev/null
docker image inspect cowrie/cowrie:3.1.5 --format '{{index .RepoDigests 0}}' 2>/dev/null
echo "== mounts =="; docker inspect "$C" --format '{{range .Mounts}}{{.Source}} -> {{.Destination}} rw={{.RW}}{{"\n"}}{{end}}' 2>/dev/null
echo "== user / caps / ports =="; docker inspect "$C" --format 'user={{.Config.User}} caps_add={{.HostConfig.CapAdd}} privileged={{.HostConfig.Privileged}} ports={{.NetworkSettings.Ports}}' 2>/dev/null
echo "== cowrie version (from the running image) =="
docker exec "$C" python3 -c 'import cowrie._version as v; print(getattr(v, "__version__", None) or getattr(v, "version", None))' 2>/dev/null \
  || docker exec "$C" python3 -c 'from importlib.metadata import version; print(version("cowrie"))' 2>/dev/null \
  || echo "version lookup not available in this image"
echo "== effective config keys that matter to Phase 13 =="
docker exec "$C" python3 -c '
from cowrie.core.config import CowrieConfig as c
for s, k in (("honeypot","hostname"),("honeypot","txtcmds_path"),("honeypot","contents_path"),("shell","filesystem"),("ssh","version"),("telnet","enabled")):
    print(f"{s}.{k} = {c.get(s, k, fallback=\"<unset>\")}")' 2>/dev/null || echo "config dump not available"
echo "== txtcmds / honeyfs reachability from the host (expected: not mounted) =="
for d in data/cowrie/txtcmds data/cowrie/honeyfs; do [ -e "$d" ] && echo "present: $d" || echo "absent: $d"; done
echo "== host firewall touched by the controller? (expected: no rule mentions the controller) =="
command -v nft >/dev/null 2>&1 && nft list ruleset 2>/dev/null | grep -ci controller || echo "nft not available or no rules"
echo "== done =="
