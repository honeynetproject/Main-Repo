#!/usr/bin/env bash
# Phase 13C: switch ai-core's agent mode for the live campaign (PHASE13C_ACCEPTANCE_PLAN §1, §7; D-325 to D-327).
# The owner runs it on the VM from the repository root (~/projects/Main-Repo): it needs sudo for Docker and for
# reading the egress counters. It never prints a token.
#
# Every command first captures the DOCKER-USER counters (read only) to reports/phase13c/egress/<UTC>-<label>.txt
# (plan §8 check 1), then changes only these .env keys: ORCHESTRATOR_MODE, ADAPTIVE_QTABLE, ADAPTIVE_QTABLE_SHA256,
# ADAPTIVE_POLICY, ADAPTIVE_CONFIG; recreates ai-core; and prints the agent's status. Each switch is appended to
# reports/phase13c/switch-log.jsonl.
#
#   lab_switch.sh egress <label>              capture the counters only
#   lab_switch.sh off | shadow                agent off (steps 1-3) or back to shadow
#   lab_switch.sh warmstart <qtable> <config> stop ai-core, keep the current live table aside, install the warm
#                                             start as the live table and the T2 configuration (plan §7.1-§7.2)
#   lab_switch.sh probe <n>                   stop ai-core (act-learn saves its table), pin a copy of the live table
#                                             as probes/probe-<n>.json, start act-frozen on it (plan §7.3)
#   lab_switch.sh frozen <pinned table>       act-frozen (agent policy) on a table already pinned under
#                                             data/app/state/adaptive, e.g. probes/probe-0.json (redo a probe)
#   lab_switch.sh learn                       act-learn on the live table with the T2 configuration
#   lab_switch.sh baseline <random|static-a|rule-v2> <pinned table>
#                                             act-frozen with ADAPTIVE_POLICY (final evaluation, plan §7.4)
#
# sudo-rs on this VM: an uncaptured `sudo -v` first, then `sudo -n` with stdin from /dev/null (D-294).
set -euo pipefail

die() { echo "lab_switch: $*" >&2; exit 1; }
[ -f compose.yaml ] && [ -f .env ] || die "run this from the repository root (compose.yaml and .env)"
ADIR=data/app/state/adaptive
T2_AGENT=2f2368680b09d62123abef786dd988e2609f632de6df0635a1bbf30d113e3251   # warm start's live agent (D-321, D-328)
CADIR=/app/state/adaptive
OUT=reports/phase13c
mkdir -p "$OUT/egress"
cmd=${1:-}; [ -n "$cmd" ] || die "usage: see the header of this file"
utc() { date -u +%Y%m%dT%H%M%SZ; }

sudo -v
capture() {
  local f="$OUT/egress/$(utc)-$1.txt"
  sudo -n iptables -L DOCKER-USER -v -n -x </dev/null >"$f"
  echo "egress counters: $f"
  EGRESS_FILE=$f
}

set_env() {   # set_env MODE [QTABLE] [SHA] [POLICY] [CONFIG]; empty means "remove the key"
  python3 -I - "$@" <<'PY'
import os, sys
mode, table, sha, policy, config = (sys.argv[1:] + ["", "", "", ""])[:5]
keys = {"ORCHESTRATOR_MODE": mode, "ADAPTIVE_QTABLE": table, "ADAPTIVE_QTABLE_SHA256": sha,
        "ADAPTIVE_POLICY": policy, "ADAPTIVE_CONFIG": config}
lines = [l for l in open(".env").read().splitlines() if l.split("=", 1)[0] not in keys]
lines += [f"{k}={v}" for k, v in keys.items() if v]
tmp = ".env.lab-switch.tmp"
fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
with os.fdopen(fd, "w") as fh:
    fh.write("\n".join(lines) + "\n")
os.replace(tmp, ".env")
print("env:", " ".join(f"{k}={v or '(unset)'}" for k, v in keys.items()))
PY
}

restart() {
  sudo -n docker compose --profile application up -d ai-core </dev/null
}

status() {   # status EXPECTED_MODE [PINNED_SHA] [AGENT_CONFIG_SHA]
  local i
  for i in $(seq 1 30); do
    if sudo -n docker compose --profile application exec -T ai-core python3 -c '
import json, os, urllib.request
r = urllib.request.Request("http://127.0.0.1:%s/api/v1/agent/status" % os.environ.get("API_PORT", "8000"),
                           headers={"Authorization": "Bearer " + os.environ["AI_CORE_API_TOKEN"]})
s = json.load(urllib.request.urlopen(r, timeout=3))
keep = ("mode", "policy", "learning", "qtable_path", "qtable_loaded_sha256", "config_sha256",
        "agent_config_sha256", "checkpoint_every", "epsilon", "updates", "states_reached", "controller_health_ok",
        "errors", "warnings")
print(json.dumps({k: s[k] for k in keep if k in s}, sort_keys=True))
' </dev/null >"$OUT/.status.json" 2>/dev/null; then
      cat "$OUT/.status.json"
      python3 -I - "$OUT/.status.json" "$@" <<'PY' || die "ai-core is not in the requested state: send the lines above and: sudo docker compose --profile application logs --no-color --tail 40 ai-core"
import json, sys
st = json.load(open(sys.argv[1]))
want_mode, want_sha, want_agent = (sys.argv[2:] + ["", ""])[:3]
bad = []
if st.get("mode") != want_mode:
    bad.append(f"mode {st.get('mode')!r}, requested {want_mode!r}")
if want_sha and st.get("qtable_loaded_sha256") != want_sha:
    bad.append("the loaded table is not the pinned one")
if want_agent and st.get("agent_config_sha256") != want_agent:
    bad.append("the agent configuration is not the T2 live configuration")
print("CHECK:", "OK" if not bad else "MISMATCH: " + "; ".join(bad))
sys.exit(1 if bad else 0)
PY
      return 0
    fi
    sleep 2
  done
  die "ai-core did not answer its status route within 60 s; send: sudo docker compose --profile application logs --no-color --tail 40 ai-core"
}

log_switch() {
  python3 -I - "$cmd" "${EGRESS_FILE:-}" "$OUT/.status.json" "$@" <<'PY' >>"$OUT/switch-log.jsonl"
import json, sys, datetime
cmd, egress, status = sys.argv[1:4]
try:
    st = json.load(open(status))
except (OSError, ValueError):
    st = None
print(json.dumps({"at": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
                  "command": cmd, "args": sys.argv[4:], "egress": egress, "status": st}, sort_keys=True))
PY
}

case "$cmd" in
  egress)
    [ -n "${2:-}" ] || die "egress needs a label"
    capture "$2"; rm -f "$OUT/.status.json"; log_switch "$2" ;;
  off|shadow)
    capture "$cmd"; set_env "$cmd"; restart; status "$cmd"; log_switch ;;
  warmstart)
    tbl=${2:-}; cfg=${3:-}
    [ -f "$tbl" ] && [ -f "$cfg" ] || die "warmstart needs the warm-start qtable.json and the live-config.json"
    capture warmstart
    sudo -n docker compose --profile application stop ai-core </dev/null
    if [ -f "$ADIR/qtable.json" ]; then mv "$ADIR/qtable.json" "$ADIR/qtable.pre-t2-$(utc).json"; fi
    install -m 0600 "$tbl" "$ADIR/qtable.json"
    install -m 0600 "$cfg" "$ADIR/live-config.json"
    sha256sum "$ADIR/qtable.json" "$ADIR/live-config.json"
    rm -f "$OUT/.status.json"; log_switch "$(sha256sum "$ADIR/qtable.json" | cut -d' ' -f1)"
    echo "installed; ai-core is stopped until the next command (probe 0)" ;;
  probe)
    n=${2:-}; [[ "$n" =~ ^[0-9]+$ ]] || die "probe needs its number"
    [ -f "$ADIR/live-config.json" ] || die "no $ADIR/live-config.json: run warmstart first"
    capture "probe-$n"
    sudo -n docker compose --profile application stop ai-core </dev/null
    mkdir -p "$ADIR/probes"
    [ ! -e "$ADIR/probes/probe-$n.json" ] || die "$ADIR/probes/probe-$n.json exists already"
    install -m 0600 "$ADIR/qtable.json" "$ADIR/probes/probe-$n.json"
    sha=$(sha256sum "$ADIR/probes/probe-$n.json" | cut -d' ' -f1)
    set_env act-frozen "$CADIR/probes/probe-$n.json" "$sha" "" "$CADIR/live-config.json"
    restart; status act-frozen "$sha" "$T2_AGENT"; log_switch "$sha" ;;
  frozen)
    tbl=${2:-}
    [ -f "$ADIR/$tbl" ] || die "frozen needs a pinned table under $ADIR (for example probes/probe-0.json)"
    [ -f "$ADIR/live-config.json" ] || die "no $ADIR/live-config.json: run warmstart first"
    capture frozen
    sha=$(sha256sum "$ADIR/$tbl" | cut -d' ' -f1)
    set_env act-frozen "$CADIR/$tbl" "$sha" "" "$CADIR/live-config.json"
    restart; status act-frozen "$sha" "$T2_AGENT"; log_switch "$tbl" "$sha" ;;
  learn)
    [ -f "$ADIR/live-config.json" ] || die "no $ADIR/live-config.json: run warmstart first"
    capture learn; set_env act-learn "" "" "" "$CADIR/live-config.json"; restart; status act-learn "" "$T2_AGENT"
    log_switch ;;
  baseline)
    pol=${2:-}; tbl=${3:-}
    [[ "$pol" =~ ^(random|static-a|rule-v2)$ ]] || die "baseline needs random, static-a or rule-v2"
    [ -f "$ADIR/$tbl" ] || die "baseline needs a pinned table under $ADIR (for example probes/final.json)"
    capture "baseline-$pol"
    sha=$(sha256sum "$ADIR/$tbl" | cut -d' ' -f1)
    set_env act-frozen "$CADIR/$tbl" "$sha" "$pol" "$CADIR/live-config.json"
    restart; status act-frozen "$sha" "$T2_AGENT"; log_switch "$pol" "$sha" ;;
  *) die "unknown command '$cmd' (see the header of this file)" ;;
esac
