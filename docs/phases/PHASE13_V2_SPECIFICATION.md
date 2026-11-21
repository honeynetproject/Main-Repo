# Phase 13 v2 Specification — Deception capability layer (Cowrie extension v3 and controller v2)

**Project:** Autonomous Cyber Deception Platform — RL-driven adaptive honeypot (D-211)
**Phase:** 13 v2 (re-specified 2026-11-21, D-213). The earlier Phase 13 specification, report and extension design stay unchanged as history; their extension mechanism and 77/77 lab result are this phase's foundation.
**Branch:** from `rl-adaptive-reconstruction` after the reconstruction commit.
**Status:** specification. Authorized under D-212 (Phases 5–15), so no further approval is needed to start. Owner-only steps are in `docs/OWNER_TASKS.md`.

---

## 1. Objective

Give the agent actions that genuinely change what an attacker experiences. Implement every profile of `cdp-actions-v2` (`docs/DECEPTION_ACTIONS.md`) as a per-session behaviour in a new Cowrie extension `cdp-cowrie-ext-v3`. Each profile must:
- produce an observable, logged effect (`cdp.deception.*`);
- keep the session plausible (monotone world);
- never open an outbound connection.

Bind the profiles in the controller, together with the permitted-action policy and the switch limit. Verify each action live, in the lab, before the agent may use it.

## 2. Starting point (verified 2026-11-21)

| Element | State |
|---|---|
| Extension v2 (`cowrie/extension/`) | Pinned `getCommand` wrapper; per-session registry keyed by `transportId`; control endpoint on 172.28.0.10:2224 with bearer token; guard-only disconnect. Profiles: A stock, SAFE_BASELINE (egress classes denied), G six static templates. B–F unsupported |
| Controller (`controller/`) | Validation, idempotency, read-back, durable store, reconciliation, contained-session refusal; bindings derived from the v1 registry (`profiles.py`); `CowrieHttpAdapter` trusts only v2 |
| Deployed | Cowrie runs **extension v1** (never rebuilt since 2026-11-17); the controller has never been deployed |
| Cowrie 3.1.5 internals (preliminary read of the 3.1.5 source, 2026-11-21) | Per-session `HoneyPotFilesystem` with a copy-on-write tree and `generated_files` read callbacks; `protocol.events.dispatch` (EventLog) binds session identity; `cowrie.commands.{ssh,scp,wget,curl,crontab,sudo,apt}` exist |

## 3. Preconditions

1. The reconstruction (D-211–D-232) is committed or accepted by the owner.
2. A local Cowrie 3.1.5 source copy is available for the stage-0 audit and the trial tests. A copy installed on 2026-11-19 exists in an earlier session's scratch area on tmpfs and may disappear. If it is gone, re-downloading `cowrie==3.1.5` needs the owner's approval (OI-R8, `OWNER_TASKS.md` OT-02).
3. The Phase 10 TEST-data rule: tests run only in the D-150 form.
4. D-227: the re-scoped regression entry point exists before the first `ai_core/` change. This phase changes `ai_core` only to add the v2 action registry, and that registry may be delivered with Phase 11 v2.

## 4. Scope

### 4.1 Stage 0 — mechanism audit and parameter freeze (Claude)
- For every module in `DECEPTION_ACTIONS.md` §3: locate the exact Cowrie 3.1.5 code path, record the source hash to pin, and confirm that no module needs a socket, subprocess or host write. Specifically check:
  - delays deferring `HoneyPotCommand.start`;
  - `generated_files` for decoys and read detection;
  - argument hooks for the emulated `ssh`/`scp`;
  - whether a safe filesystem-write hook exists for redirections (friction on `>> authorized_keys`).
- Freeze OI-R3: delay bounds and budget, decoy/lure/template file sets and contents (synthetic, reviewed for realism and harmlessness), friction targets, placeholder contents, the consistency digest window. Record them as a dated decision and in `DECEPTION_ACTIONS.md`.
- Output: `docs/phases/evidence/phase13v2_mechanism_audit.json` and a stage-0 note in the report.

### 4.2 Extension v3 (Claude)
- `cdpcontrol_core.py` → v3: registry entries hold the profile plus per-session module state (simulated files, delay budget, consistency digests, emitted-event keys).
  - The pure behaviour functions per module live in a new standard-library module `cdpdeception_core.py`, which the Phase 13C simulator imports.
- `cdpcontrol_hook.py` → v3:
  - the wrapper resolves every egress class to deny, offline or simulate according to the profile, and never to the stock egress class;
  - it adds the project command classes for templates, friction, package installs, simulated execution and delays;
  - it keeps the fail-closed rule: any error → network commands denied, everything else stock.
- `cdpcontrol.py` → v3:
  - filesystem overlays at apply time for D and E, monotone;
  - telemetry through `protocol.events.dispatch`;
  - `/health` v3 fields: modules, pins and content hashes.
- Content under `cowrie/extension/content/` (decoys, lures, templates, placeholders), hashed. No real credentials, real hostnames or routable lure addresses.
- `twisted.trial` suites updated and extended (§6). The image build keeps running them.

### 4.3 Controller v2 (Claude)
- Bindings v2 derived from the v2 registry in `ai_core/adaptive/actions.py`. Until Phase 11 v2 lands, a temporary copy lives in the controller, with an equality test.
- Permitted-action policy loader for `deploy/policy/permitted_actions.json` (no defaults in code; missing or invalid → No-op only), the switch limit, the delay budget, and the new rejection codes (`not_permitted`, `switch_limit`, `delay_budget_exhausted`).
- `CowrieHttpAdapter` trusts only v3. Supported profiles come from the per-module health.
- `GET /api/v1/health` publishes the policy version, the bound actions and the switch-limit parameters, which the agent uses to mask its choices.
- The controller stays standard library only, with no banned words and no forbidden function names.

### 4.4 Lab verification tooling (Claude writes it; the owner runs it)
`scripts/phase13v2/deception_lab_test.py` with these subcommands:
- `vm-actions`: applies each profile to a fresh session and runs that profile's scripted probe;
- `isolation`: two concurrent sessions, only one changed;
- `egress`: checks the egress-rule counters before and after, read from a file the owner captures;
- `kali`: a stdlib-only copy for Kali;
- `import-kali`.

Raw transcripts go to the git-ignored `reports/phase13v2/`; pass/fail goes to `docs/phases/evidence/phase13v2_lab.json`.

## 5. Out of scope

- The agent, the state and the reward (Phases 11/12 v2).
- Orchestrator wiring (Phase 15 v2).
- Containment changes (Phase 14).
- Any profile that opens a network connection or executes attacker input.
- Cowrie upgrades.
- Phases 16–20 code.

## 6. Tests

| Level | Tests |
|---|---|
| Repository (both venvs, D-150 form) | Per module: outputs, bounds, determinism with a seed, monotone filesystem, telemetry fields and caps. No network: the extension's source contains no `socket`/`urllib`/`http.client` import in v3 modules, plus a forbidden-call scan. The existing banned-word and forbidden-name scans. Policy-file validation, switch-limit and delay-budget rejections. Bindings derived from the v2 registry |
| Image build (trial) | Pins; every module against the real `HoneyPotBaseProtocol` and filesystem; no socket opened by any profile (instrumented `socket.socket` must never be called); events reach the output dispatcher with authoritative session identity; two-session isolation; v2 cases that remain valid (SAFE_BASELINE path variants, guard route) |
| Lab (owner, T09-v2) | Per profile: documented before/after change, matching events, other session unaffected, egress counters unchanged, C delays within bounds |

## 7. Acceptance criteria (READY requires all)

1. **AC13v2-1** Stage-0 audit evidence exists, and every Cowrie internal used is pinned. OI-R3 is frozen by a dated decision.
2. **AC13v2-2** All eight profiles are implemented, with repository and trial tests passing. No profile opens a socket (trial instrumentation).
3. **AC13v2-3** Telemetry: every module emits its `cdp.deception.*` events with authoritative session identity, verified in trial tests and in the lab JSONL.
4. **AC13v2-4** The controller enforces the permitted-action policy, the switch limit and the delay budget; contained and closed sessions are refused; `applied` is reported only after read-back.
5. **AC13v2-5** Lab T09-v2 passes for every profile, with transcripts and events, plus the isolation and egress checks. A profile that fails stays unsupported and is listed in the report.
6. **AC13v2-6** Both D-150 suites have 0 failures and 0 blocked opens; the re-scoped regression control (D-227) passes.
7. **AC13v2-7** `PHASE13_V2_REPORT.md` labels every result [IMPL] or [LAB] and ends in READY, NOT READY or BLOCKED.

## 8. Owner involvement (guides in `OWNER_TASKS.md`)

- OT-02 (if needed) approve the Cowrie wheel download.
- OT-08 rebuild the Cowrie image with v3 and restart Cowrie.
- OT-09 run the lab verification from the VM and Kali and send the outputs.
- OT-01 approve the commits and push.

## 9. Stages

0. Mechanism audit and parameter freeze (Claude).
1. Extension v3 core and hook with repository tests (Claude).
2. Plugin, content and trial tests (Claude; run locally if a Cowrie copy is available).
3. Controller v2 (Claude).
4. Lab tooling and its unit tests (Claude).
5. Owner OT-08 and OT-09.
6. Evidence, report and verdict (Claude).

## 10. Risks

- **Mid-session switches can be noticed.** Mitigated by the monotone world, measured by `inconsistency`, and penalized in the reward.
- **Template realism.** Content review happens at stage 0; the remaining tells are documented.
- **Cowrie internals change only with a digest change.** The pins disable modules fail-closed.
- **Delays interact with Cowrie's `idle_timeout` (180 s).** The per-command cap and the session budget keep delays far below it.
