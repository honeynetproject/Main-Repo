# Project Cowrie image (Phase 13 v2, D-129, D-233)

`cowrie/Dockerfile` builds `autonomous-deception/cowrie:3.1.5-cdp1` from the pinned Cowrie 3.1.5 digest and adds the
output plugin `cowrie.output.cdpcontrol` (`cowrie/extension/`, version `cdp-cowrie-ext-v3`):

- `cdpdeception_core.py`: the pure behaviour core of the eight deception profiles (standard library only; the Phase
  13C simulator imports it): decisions, response texts, delay budget, consistency, telemetry caps, content loader.
- `cdpcontrol_core.py`: pinned facts (`PINS`), module health, the per-session registry, request validation, limiter.
- `cdpcontrol_hook.py`: pin verification, the fail-closed `getCommand` wrapper and the friction redirect hook.
- `cdpdeception_cowrie.py`: the Cowrie binding (project command classes, overlays, telemetry through the session's
  EventLog).
- `cdpcontrol_http.py`: the hardened control endpoint (Twisted only).
- `cdpcontrol.py`: the Cowrie plugin (start, pins, hooks, health, event tracking, sweep, listener).
- `cdpcontrol_trial.py`, `cdpcontrol_hook_trial.py`, `cdpdeception_trial.py`: `twisted.trial` suites run in the build.
- `content/`: the vetted, hashed content (decoys, breadcrumbs, templates, placeholders); `manifest.json` is built and
  checked by `scripts/phase13v2/content_manifest.py`.

Contracts: `docs/DECEPTION_ACTIONS.md` and `docs/COWRIE_EXTENSION.md`. Controller side: `controller/cowrie_http_adapter.py`.

## Build and deploy (owner, on the Ubuntu VM)

The steps are `docs/OWNER_TASKS.md` OT-08 (rebuild with v3 and restart Cowrie) and OT-09 (lab verification of every
deception action with `scripts/phase13v2/deception_lab_test.py`).

The plugin installs its `getCommand` hook only when the running Cowrie's pinned sources and the computed egress deny
set match; otherwise it removes the egress commands from the command table (no session can reach the network) and
`/internal/v1/health` reports `hook_ok: false`, so the controller rejects every profile action. A module whose own pins
or content fail is reported as not applicable, and its profiles cannot be applied. `supported_profiles` (the
controller's bindings) lists only profiles whose modules are all in `lab_verified_modules`.
