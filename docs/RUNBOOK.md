# Deployment and operations runbook

> **2026-11-21 (reconstruction, D-211–D-232):** this runbook operates the code **as it is today**: extension v2, the frozen RB-2 policy (superseded by D-215) and modes `off`/`shadow`/`act`. The owner's step-by-step guides for the reconstructed platform, covering tokens, egress, executor, Cowrie v3 rebuild, lab verification, the mode sequence `shadow` → `act-frozen` → `act-learn` and persona campaigns, are in [`docs/OWNER_TASKS.md`](OWNER_TASKS.md). This runbook is revised when Phases 13 v2 and 15 v2 land. Do not start the dashboard (Phase 16) for project work until the owner authorizes Phases 16–20 (D-212).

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
printf '{"op":"health"}\n' | sudo nc -U /run/cdp-firewall/executor.sock
```

It can only add/remove IPv4 sources of 10.77.10.0/24 in one ipset, and one DOCKER-USER rule drops their TCP
packets to Cowrie's SSH service (172.28.0.10:2222). The VM (10.77.10.10), its gateway, the management LAN, the
control plane and the VM-to-host NAT network are refused. Audit log: `/var/log/cdp-firewall/executor.jsonl`.

## 4. Build and start **sudo**

```bash
sudo -E deploy/build.sh            # or --ml for the DistilBERT image (D-182); keeps reports/build/build-*.log
sudo docker compose up -d cowrie   # recreates Cowrie with the hardened settings and extension v2 (D-171, D-176)
sudo docker compose --profile application up -d
```

The build runs the extension's 27 trial tests against the real Cowrie class; a failure fails the build. If Cowrie
does not start with the read-only root filesystem, set `COWRIE_READ_ONLY=false` in `.env`, restart, and record why.
Until the Cowrie image is rebuilt, the controller refuses every profile action (it trusts only extension v2).

## 5. Roll-out order

1. `ORCHESTRATOR_MODE=shadow`, `GUARD_MODE=detect` (defaults). Run the Phase 13 lab sessions from Kali; check the
   dashboard (`http://<DASHBOARD_BIND_IP>:8501`): predictions after 15 commands, decisions, reports at close,
   would-be containments.
2. Re-run the owner lab tests (`scripts/phase13/cowrie_lab_test.py kali|sessions|liveness|restart`) and add the
   SAFE_BASELINE path-variant cases (`./wget`, `/usr/bin/../bin/wget`, `//usr/bin/wget` under SAFE_BASELINE must
   print "command not found").
3. `ORCHESTRATOR_MODE=act`, restart ai-core: decisions are submitted; results show `applied` only after the
   extension's read-back.
4. `GUARD_MODE=enforce`, restart safety-guard; acceptance T10/T11 from Kali: a port-forward attempt
   (`ssh -N -L 9999:198.51.100.1:80 …`) must give `block_status=verified`, `disconnect_status=verified|not_live`;
   with the executor stopped, the same must give `block_status=failed`, `verified=0` (T11). Unblock with
   `printf '{"op":"unblock_source_ip","ip":"10.77.10.20"}\n' | sudo nc -U /run/cdp-firewall/executor.sock`.
   The `ssh -N` session never runs a command: the extension finds it among Twisted's open connections (re-audit
   R-04, D-189). Also check that the containment is enforced only for live attacks: after a guard restart, hits from
   old log data are recorded with mode `historical` and nothing is blocked (R-05, D-190); and that the controller
   then answers `rejected / session_contained` for that session (R-06, D-187).

## 6. Verification

```bash
PYTHONPATH=scripts/phase13a ./.venv-ml/bin/python -m pytest -q -rs -p data_boundary_plugin -p no:cacheprovider $(grep -v '^#' scripts/phase13a/regression_exclusions.txt)   # D-150 form (owner rule)
sudo deploy/reboot_check.sh                                              # T13 after a full reboot
sudo docker compose exec cowrie /cowrie/cowrie-env/bin/python3 -c "import urllib.request,os; print(urllib.request.urlopen(urllib.request.Request('http://172.28.0.10:2224/internal/v1/health', headers={'Authorization':'Bearer '+os.environ['COWRIE_OUTPUT_CDPCONTROL_TOKEN']})).read()[:200])"
```

`/internal/v1/health` must report `extension_version: cdp-cowrie-ext-v2`, a real `extension_commit` and
`hook_ok: true`.

## 7. Data handling

- The raw Cowrie log is the evidence; the platform database (0600) keeps attacker-typed passwords inside raw events;
  every API, dashboard and report view redacts them (F-18). Do not copy the database off the VM.
- Reports: `reports/generated/<report_id>.stix.json|.pdf`, one per closed session, never regenerated.
- Retention: keep logs, databases and reports for the evaluation period; delete them with the VM snapshot at the end.
- Phase 10 TEST data rule (D-150) still applies to every test run.
