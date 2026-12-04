# Deployment and operations runbook

> **2026-11-22 (Phase 15 v2, D-275–D-288):** this runbook operates extension v3 (Phase 13 v2, D-244) and the live adaptive loop: the adaptive agent decides, with modes `off`/`shadow`/`act-frozen`/`act-learn` (section 5). The RB-2 policy and the D-174 gate are gone from the live path. The owner's step-by-step guides (tokens, egress, executor, Cowrie rebuild, lab verification, the mode sequence with its lab checks, persona campaigns) are in [`docs/OWNER_TASKS.md`](OWNER_TASKS.md); OT-11 is the mode sequence. Do not start the dashboard (Phase 16) for project work until the owner authorizes Phases 16–20 (D-212). Nothing of this has been verified in the lab yet ([IMPL] only).

Audit remediation, 2026-11-19 (D-168 to D-185). Every command runs on the Ubuntu VM from the repository root.
Steps marked **sudo** need the owner (Docker and the firewall need root). Nothing here changes the VM's own network
interfaces, its default route or its connection to the host.

## 1. Before anything: isolation (F-14, D-177)

```bash
sudo install -m 0755 deploy/egress/cdp-cowrie-egress.sh /usr/local/sbin/cdp-cowrie-egress
sudo install -m 0644 deploy/egress/cdp-cowrie-egress.service /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now cdp-cowrie-egress.service
sudo deploy/egress/cdp-cowrie-egress.sh verify      # PASS = Cowrie cannot open outbound connections
```

The rule drops NEW connections from Cowrie's static address 172.28.0.10 to anything outside 172.28.0.0/24.
Residual: name resolution through Docker's embedded resolver happens on the host, so DNS queries can still leave.

## 2. Secrets (`.env`, mode 0600)

Generate each token with `python3 -c "import secrets; print(secrets.token_urlsafe(32))"`. Never reuse one token for
two roles: `CDP_CONTROL_TOKEN` (controller -> extension, profiles only), `CDP_GUARD_TOKEN` (Safety Guard ->
extension, disconnect only; must differ), and the **required** `AI_CORE_API_TOKEN`, `CONTROLLER_API_TOKEN`,
`GUARD_API_TOKEN` (re-audit R-07, D-191: without its token an API answers 503 to every request; ingestion, the
pipeline and the guard's detection keep running).

**Token bypass — do not use in the lab.** `AI_CORE_API_ALLOW_NO_TOKEN=1`, `CONTROLLER_API_ALLOW_NO_TOKEN=1` and
`GUARD_API_ALLOW_NO_TOKEN=1` switch off the fail-closed check for one service, so that API accepts unauthenticated
requests from anything that can reach it. The consequences: without the AI Core token anyone on `app_plane` or
`management_plane` can read every session, command, prediction and report; without the controller token anyone on
`app_plane` can submit deception actions; without the guard token anyone on `app_plane` can ask the guard to contain
a session and block an attacker-network address. The bypass is off by default, appears in neither `compose.yaml` nor
`.env.example`, and is meant only for isolated local tests; a deployment that sets it no longer meets R-07. The application
services use a second, internal network `app_plane` (172.29.0.0/24): confirm it is free (`ip -br addr`) before the
first `up`. Cowrie is on `control_plane` with only the controller and the guard, which bind their APIs to
172.29.0.20 and 172.29.0.30.
`COWRIE_BIND_IP` and `DASHBOARD_BIND_IP` must be set: compose refuses to start otherwise (F-16).

## 3. Firewall executor (Phase 14, D-034, D-175) **sudo**

```bash
sudo deploy/firewall-executor/install.sh            # prints FIREWALL_EXECUTOR_GID=<gid>; put it into .env
sudo python3 -I -c 'import socket; s=socket.socket(socket.AF_UNIX); s.connect("/run/cdp-firewall/executor.sock"); s.sendall(b"{\"op\":\"health\"}\n"); print(s.recv(4096).decode())'
# not nc -U: Ubuntu's AppArmor profile for nc.openbsd refuses the socket ("disconnected path"), even under sudo
```

It can only add/remove IPv4 sources of 10.77.10.0/24 in one ipset, and one DOCKER-USER rule drops their TCP
packets to Cowrie's SSH service (172.28.0.10:2222). The VM (10.77.10.10), its gateway, the management LAN, the
control plane and the VM-to-host NAT network are refused. Audit log: `/var/log/cdp-firewall/executor.jsonl`.

## 4. Build and start **sudo**

```bash
mkdir -p data/app/state/safety_guard   # as yourself, before the first up: Docker would create it as root (D-289)
sudo -E deploy/build.sh            # or --ml for the DistilBERT image (D-182); keeps reports/build/build-*.log
sudo docker compose up -d cowrie   # recreates Cowrie with extension v3 and the D-244 lab-verified modules
sudo docker compose --profile application up -d
```

The build runs the extension's 53 trial tests against the real Cowrie classes; a failure fails the build. If Cowrie
does not start with the read-only root filesystem, set `COWRIE_READ_ONLY=false` in `.env`, restart, and record why.
The controller binds a profile only while the extension reports all its modules lab-verified (D-233, D-244), and
only within the permitted-action policy, the switch limit and the delay budget (D-224, D-239).

The first start of the Phase 15 v2 ai-core migrates the platform database to schema 3 (three new tables, D-278) and
copies it first to `data/app/db/platform.sqlite3.bak-schema2-<UTC>`. Take OT-07's backup before it anyway.

## 5. The live adaptive loop: modes, tables and roll-out (Phase 15 v2)

**Modes** (`ORCHESTRATOR_MODE` in `.env`, then `sudo docker compose --profile application up -d ai-core`):

| Mode | Decides | Submits | Learns | Table |
|---|---|---|---|---|
| `off` | no | no | no | not opened |
| `shadow` (default) | greedy | no | no | `ADAPTIVE_QTABLE`, created empty if missing |
| `act-frozen` | greedy | yes | no | `ADAPTIVE_QTABLE`, which must match `ADAPTIVE_QTABLE_SHA256` |
| `act-learn` | ε-greedy | yes | yes | `ADAPTIVE_QTABLE`; saved after every batch that changed it; checkpoints at start, every `checkpoint_every` updates and at shutdown |

- `act` still works as an alias of `act-frozen` (logged as deprecated). `ADAPTIVE_POLICY=static-a|random|rule-v2` replaces the agent by an evaluation baseline, and only in `act-frozen` (D-215, D-276).
- `ADAPTIVE_CONFIG` names a `cdp-adaptive-config-v1` file (agent, reward and checkpoint values). Without it the provisional values apply. Its SHA-256 is recorded with every decision.
- **Fail safe:** an act mode without `CONTROLLER_URL`, act-frozen without the matching pin, an unreadable table or configuration, or a second writer all run as `shadow`, write nothing, and log an `adaptive_agent` error. The effective mode is in `GET /api/v1/agent/status` (`mode`), next to `requested_mode` in `/api/v1/status`.
- **Decisions** come at the first batch after a login and at every batch with a command (D-222). Classification still runs at 15 commands, re-runs while the model input is not truncated, and runs once at close, but only for labels. P(s) comes from the controller's `GET /api/v1/health`; while the controller is unreachable, P(s) is No-op only (D-287).
- **Submission** runs on a bounded queue (64) with one worker thread; ingestion never waits. A full queue records `failed / queue_full` (R-10, D-277). `applied` appears only after the controller's read-back.
- **Pinning a table for act-frozen:**
  ```bash
  echo "ADAPTIVE_QTABLE_SHA256=$(sha256sum data/app/state/adaptive/qtable.json | cut -d' ' -f1)" >> .env
  ```
  (use the path that `ADAPTIVE_QTABLE` names; `/app/state` in the container is `data/app/state` on the VM).
- **Table operations** (`python -m ai_core.adaptive.cli`, run inside ai-core): `status`, `checkpoints`, `rollback --to <checkpoint>` (only while ai-core is stopped; it refuses while ai-core holds the writer lock), `export` (a bundle) and `probe-table` (a hand-made lab table, never a learned one). For example:
  ```bash
  sudo docker compose --profile application exec -T ai-core python3 -m ai_core.adaptive.cli status
  ```
- **Read endpoints** (token required, read-only): `/api/v1/agent/status`, `/api/v1/agent/transitions`, `/api/v1/agent/learning` and `/api/v1/sessions/{id}/decisions`. Every response carries `X-Request-ID`. A submission's request ID is its decision ID in all three services' logs (D-280).
- Session reports (Phase 17 code, unchanged) do not list v2 decisions until Phase 17 is authorized (D-279).

**Roll-out order** (OT-11 has the exact commands and the lab checks):

1. `ORCHESTRATOR_MODE=shadow`, `GUARD_MODE=detect` (defaults). Run a Kali session; decisions are recorded at the
   opening and per command batch, and nothing is submitted (`lab_checks.py shadow --last-session`).
2. `act-frozen` with a pinned table: decisions are submitted, and results show `applied` only after the extension's
   read-back. The session's output changes as the profile specifies (`lab_checks.py act --last-session`).
3. `act-learn`: transitions with reward components, table saves, checkpoints, resume after a restart
   (`lab_checks.py learn --last-session`, `learn --resume-check`). OT-11 does this on a scratch table that is deleted
   afterwards. D-254's state gate (Phase 13C) precedes any learning run whose table is kept (D-286).
4. `GUARD_MODE=enforce`, restart safety-guard (Phase 14, OT-10); acceptance T10/T11 from Kali: a port-forward attempt
   (`ssh -p 2222 -W 198.51.100.1:80 …`; `ssh -N -L` opens no forwarding channel until something connects locally) must give `block_status=verified`, `disconnect_status=verified|not_live`;
   with the executor stopped, the same must give `block_status=failed`, `verified=0` (T11). Unblock with
   the `executor` helper of OT-10: `executor '{"op":"unblock_source_ip","ip":"10.77.10.20","request_id":"manual"}'`.
   The `ssh -N` session never runs a command: the extension finds it among Twisted's open connections (re-audit
   R-04, D-189). Also check that the containment is enforced only for live attacks: after a guard restart, hits from
   old log data are recorded with mode `historical` and nothing is blocked (R-05, D-190); and that the controller
   then answers `rejected / session_contained` for that session (R-06, D-187). The live loop ends that session's
   episode with a terminal transition and makes no further decision for it.

## 6. Verification

```bash
python3 scripts/regression_v2.py                                         # D-150 form in both venvs + the D-227 control
sudo deploy/reboot_check.sh                                              # T13 after a full reboot
sudo docker compose exec cowrie /cowrie/cowrie-env/bin/python3 -c "import urllib.request,os; print(urllib.request.urlopen(urllib.request.Request('http://172.28.0.10:2224/internal/v1/health', headers={'Authorization':'Bearer '+os.environ['COWRIE_OUTPUT_CDPCONTROL_TOKEN']})).read()[:200])"
```

`/internal/v1/health` must report `extension_version: cdp-cowrie-ext-v3`, a real `extension_commit`,
`hook_ok: true` and all eight profiles in `supported_profiles` (D-244). The lab checks of the live loop are
`scripts/phase15v2/lab_checks.py health|shadow|act|learn|controller-down` (OT-11).

## 7. Data handling

- The raw Cowrie log is the evidence; the platform database (0600) keeps attacker-typed passwords inside raw events;
  every API, dashboard and report view redacts them (F-18). Do not copy the database off the VM.
- Reports: `reports/generated/<report_id>.stix.json|.pdf`, one per closed session (Phase 17, D-365 to D-372). `reports.status` is
  `pending` (waiting for the Safety Guard, at most 300 s after the close), `ready` (never rewritten) or `failed` (the
  exception category is in `error`; retried up to five times). `GET /api/v1/reports?status=pending|failed|all` lists them.
  The PDF embeds its fonts from `ai_core/reports/fonts/`; `scripts/phase17/lab_checks.py` checks a report against the database.
- Retention: keep logs, databases and reports for the evaluation period; delete them with the VM snapshot at the end.
- Phase 10 TEST data rule (D-150) still applies to every test run.
