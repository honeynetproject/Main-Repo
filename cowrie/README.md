# Project Cowrie image (Phase 13, D-129)

`cowrie/Dockerfile` builds `autonomous-deception/cowrie:3.1.5-cdp1` from the pinned Cowrie 3.1.5 digest and adds the
output plugin `cowrie.output.cdpcontrol` (`cowrie/extension/`, version `cdp-cowrie-ext-v1`):

- `cdpcontrol_core.py` — pure logic: pinned facts, per-session registry, resolution, request validation, limiter.
- `cdpcontrol_http.py` — the hardened control endpoint (Twisted only).
- `cdpcontrol.py` — the Cowrie plugin: hook installation after the pin checks, event tracking, sweep, listener.
- `cdpcontrol_trial.py` — `twisted.trial` tests that run during the image build.
- `templates/profile_g/` — the six static Profile G responses (`cdp-g-templates-v1`).

Contract: `docs/COWRIE_EXTENSION.md`. Controller side: `controller/cowrie_http_adapter.py`.

## Build and deploy (owner, on the Ubuntu VM)

1. Prerequisites of design v3 section 13: `CDP_CONTROL_TOKEN` (32+ characters) and `CDP_CONTROL_URL` in `.env`; the
   `control_plane` subnet `172.28.0.0/24` confirmed free (`docker network inspect`).
2. `sudo docker compose build cowrie` — the trial tests run inside the build; a failure fails the build.
3. `sudo docker compose down && sudo docker compose up -d cowrie` — one announced restart (the network gains `ipam`).
4. `sudo scripts/phase13/cowrie_lab_check.sh` — records the image ID, labels, mounts, ports and `/health`.
5. The lab tests of design v3 section 10 (N, L, B) with `scripts/phase13/cowrie_lab_test.py`.

The plugin refuses to install its hook when the running Cowrie's `getCommand` source hash or the computed egress
deny set differs from the pins, or when the templates are invalid; `/internal/v1/health` then reports
`hook_ok: false` and the controller rejects every profile action.
