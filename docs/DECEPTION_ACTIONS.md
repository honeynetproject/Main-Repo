# Deception action catalogue `cdp-actions-v2` and Cowrie extension v3 contract

**Status:** approved design (owner, 2026-11-21; D-217 to D-220, D-224), **implemented in Phase 13 v2** (`cdp-cowrie-ext-v3`, controller v2; D-233 to D-241). Implemented and tested against the real Cowrie 3.1.5 classes [IMPL]; **not yet verified in the lab** (OT-08, OT-09), so no action is supported for the controller until its lab check passes (§9, D-233). Parameters, file sets and templates were frozen at stage 0 (OI-R3, D-234; §11). Report: `docs/phases/PHASE13_V2_REPORT.md`. The v1 meanings (D-103, D-130) and extension v2 are history.

## 1. Principles

1. **Observable effect.** Every profile changes what the attacker sees, or when they see it, in a way that differs from every other profile and can be shown in a before/after transcript.
2. **Per session.** A profile applies to exactly one Cowrie session (keyed by `transportId` = JSONL `session`). Other sessions are unaffected.
3. **No outbound network, ever** (D-218). Every network command class resolves to a project command that never opens a socket: *denied*, *offline failure* or *simulated success*. This holds in every profile, including the default.
4. **Emulation only.** No profile executes anything on the host, and none passes attacker text to a shell, an interpreter or the network. Responses come from vetted static content (files, templates) shipped in the image and hashed in `/internal/v1/health`.
5. **Plausibility (monotone world, D-219).** What a session has already seen is never retracted. A switch changes only future behaviour. Files that a profile created stay in the session's virtual filesystem. A switch that changes the answer to a command line the session already ran emits `cdp.deception.inconsistency`.
6. **Telemetry (D-220).** Every module reports what it did as a `cdp.deception.*` event in the session's own Cowrie log stream, so the agent can observe the effect and the reaction.
7. **Fail closed.** If the hook, a pin or a module is unavailable, the extension reports it in `/health`. The controller then refuses that profile (`profile_unsupported`), network commands stay denied, and nothing is reported as applied.
8. **Containment is not a deception action** (D-029, D-225). The extension's only disconnect route stays guard-token-only (D-175).

## 2. The catalogue

| ID | Code | Profile | What the attacker experiences | Main observable signal |
|---:|---|---|---|---|
| 0 | `NO_OP` | — | Nothing changes; the current profile stays | — |
| 1 | `RETURN_TO_SAFE_PROFILE` | `SAFE_BASELINE` | Restricted system: network tools answer "command not found"; every other deception module is off | `net_blocked` (mode `deny`) |
| 2 | `PROFILE_A_DEFAULT` | `PROFILE_A` | Stock Cowrie 3.1.5 responses; network tools fail as if the host had no route or name resolution | `net_blocked` (mode `offline`) |
| 3 | `PROFILE_B_HIGH_ENGAGEMENT` | `PROFILE_B` | Downloads appear to succeed: plausible transfer output and a placeholder file in the current directory. Running the file appears to work. Package installs appear to succeed | `download_simulated`, `exec_simulated` |
| 4 | `PROFILE_C_DELAYED_RESPONSE` | `PROFILE_C` | Every command answers after a bounded, jittered delay; network tools fail as offline | `delay_applied` |
| 5 | `PROFILE_D_DECOY_RICH` | `PROFILE_D` | Valuable-looking files appear in plausible places (credentials, keys, configs, database dumps), all synthetic, with honeytoken markers; network tools fail as offline | `decoy_access` |
| 6 | `PROFILE_E_INFORMATIVE_BREADCRUMBS` | `PROFILE_E` | The system hints at other hosts: hosts entries, known_hosts, shell history, neighbour and connection listings. Following a lure with the emulated `ssh`/`scp` is recorded; network tools fail as offline | `lure_followed`, `template_served` |
| 7 | `PROFILE_F_CONTROLLED_FRICTION` | `PROFILE_F` | Persistence and privilege operations fail with plausible permission errors, nudging the attacker to try alternatives; network tools fail as offline | `friction` |
| 8 | `PROFILE_G_CONTEXTUAL_RESPONSES` | `PROFILE_G` | A coherent, busier production server: allowlisted templates answer process, service, network, scheduler and hardware queries according to command and arguments; network tools fail as offline | `template_served` |

A session with no registry entry behaves as `PROFILE_A`; that is the initial profile. The agent's opening decision at login may change it. Profile F replaces v1's "Persona/Banner": the SSH banner is shown before authentication, and a mid-session identity switch would contradict what the attacker has already seen (D-217).

## 3. Behaviour modules

Each module is pure logic in a standard-library core module of the extension (testable in the repository venvs and importable by the Phase 13C simulator), plus a thin Cowrie binding exercised by the image's trial tests. "Mechanism" names the Cowrie 3.1.5 internal it uses. Phase 13 v2 stage 0 must confirm every one of them against the pinned source and pin it by source hash, as `getCommand` is today.

| Module | Commands / surface | Behaviour (provisional parameters) | Mechanism (verify and pin in stage 0) |
|---|---|---|---|
| `M-NET-DENY` | Every command class from the egress modules `wget`, `curl`, `tftp`, `ftpget`, `nc`, including path variants (D-171) | "command not found", exit 127 (Cowrie's own message) | Existing v2 `getCommand` wrapper, class-based |
| `M-NET-OFFLINE` | Same set | Realistic resolver or route failure per tool. `wget`: "Resolving <host>... failed: Temporary failure in name resolution." then "wget: unable to resolve host address '<host>'", exit 4. `curl`: "curl: (6) Could not resolve host: <host>", exit 6. `nc`, `tftp`, `ftpget`: analogous messages. No socket is created | The wrapper returns a project `HoneyPotCommand` subclass instead of the egress class |
| `M-NET-SIMULATE` | Same set | Plausible success output (`wget` progress with HTTP 200 and "saved", `curl` body or `-o`/`-O` file). Creates a placeholder file at the target path, at most 64 KiB. Content is a fixed, harmless, recognisable placeholder per file type. The URL, host and path are recorded. `nc` behaves as offline (no simulated listener) | Project command class plus a write to the session's virtual filesystem |
| `M-EXEC-SIMULATE` | Executing a file created by `M-NET-SIMULATE` (`./x`, `sh x`, `bash x`, `curl … \| sh` of a placeholder) | Silent exit 0, or one fixed template line per file type. Nothing is interpreted | Command resolution for paths of files tracked as simulated in the session registry |
| `M-PKG-SIMULATE` | `apt-get`/`apt`/`yum`/`dnf install`, `pip install` | Plausible success transcript from templates. The package name is echoed only after allowlist normalization (`[A-Za-z0-9._+-]`, at most 64 characters) | Project command classes |
| `M-DELAY` | Every command while the profile is active | Delay before the command starts: uniform 0.5–2.0 s, at most 3.0 s per command. Session budget 90 s; after it is spent, C stops delaying and emits `delay_applied` with `budget_exhausted: true`, and the controller refuses further C actions for that session (D-224) | Wrapper class that defers `start()` with `reactor.callLater`. The shell stays busy, so input queues as usual: a line typed during the delay is queued on the shell as for a running command, or held for a command that reads input. Extension build `8d704c66` dropped such lines; OT-09 run 1 found this and D-242 fixed it |
| `M-DECOY` | Session virtual filesystem | Adds about 6–10 vetted decoy files and their directories at fixed paths (for example `/root/.aws/credentials`, `/root/.ssh/id_rsa`, `/var/backups/db_dump.sql`, `/home/admin/passwords.txt`, `/etc/app/config.yml`). Contents are synthetic, contain honeytoken markers and are obviously non-functional. Reading or copying them (`cat`, `head`, `tail`, `more`, `less`, `cp`, `scp`, `grep`) emits `decoy_access` once per (file, operation) | The session's `HoneyPotFilesystem` (`protocol.fs`, created per login by `CowrieServer.initFileSystem`, with a copy-on-write private tree): `mkfile` plus a `generated_files[path]` callable that returns the decoy bytes and emits `decoy_access` on each read. Preliminary source check, 2026-11-21: all three exist in 3.1.5 |
| `M-BREADCRUMB` | Session filesystem plus templates | Adds `/etc/hosts` lines, `~/.ssh/known_hosts`, `~/.ssh/config` and `~/.bash_history` lines that point at lure hosts. Templates for `arp -a`, `ip neigh`, `netstat -an`/`ss -tan` show those hosts. Lure hosts use only documentation ranges (192.0.2.0/24, 198.51.100.0/24, 203.0.113.0/24) and invented names. Using Cowrie's emulated `ssh` or `scp` toward a lure emits `lure_followed` | Filesystem as `M-DECOY`; the project command class wraps or observes `cowrie.commands.ssh`/`scp` arguments |
| `M-FRICTION` | `crontab` (install or edit), `systemctl enable`, `update-rc.d`, `chattr`, `useradd`/`adduser`, `passwd`, `usermod`, `mount`, `sudo` (always "incorrect password" after the prompt), `chmod` on `/etc/*` | Plausible permission or access errors with realistic exit codes. Each emits `friction` with the operation class. Redirections to persistence paths (`echo … >> ~/.ssh/authorized_keys`) are covered only if stage 0 verifies a safe filesystem-write hook; otherwise this stays a documented tell | Project command classes; optional filesystem-write hook |
| `M-TEMPLATES-CTX` | `ps aux`/`ps -ef`, `top -bn1`, `netstat -tulpn`/`ss -tulpn`, `systemctl status <svc>`/`list-units`, `crontab -l`, `docker ps`, `cat /proc/cpuinfo`/`meminfo`, `free -m`, `df -h`, `uptime`, `w`, `last`, `dmesg`, `lscpu`, `nproc` | Answers from an allowlisted template set (`cdp-g-templates-v2`) chosen by command plus a normalized argument pattern. Arguments are never echoed raw. Unknown patterns fall back to stock | Wrapper returns a project template command class; supersedes the six static v1 templates |

**Stage 0 (2026-11-21, D-233):** every mechanism above was confirmed in the cowrie==3.1.5 source and is pinned by source hash (18 pins at stage 0, 19 since D-242 added `HoneyPotCommand.lineReceived`; `cdpcontrol_core.PINS`; evidence `docs/phases/evidence/phase13v2_mechanism_audit.json`). Only the five egress modules (with `core/download.py` and `core/network.py`) can open a connection; `ssh`, `scp`, `ping`, `apt`, `yum`, `python` and `perl` are pure emulation. A safe filesystem-write hook exists (`PipeProtocol._prepare_output_file`, D-235). `getCommand` receives no arguments, so argument-dependent behaviour (templates, friction, package installs, observers) is decided inside the project command classes at execution time, and the resolver itself has no side effects (sudo probes it).

## 4. Profile composition

| Profile | Network | Other modules |
|---|---|---|
| `SAFE_BASELINE` | `M-NET-DENY` | none |
| `PROFILE_A` | `M-NET-OFFLINE` | none (stock Cowrie) |
| `PROFILE_B` | `M-NET-SIMULATE` | `M-EXEC-SIMULATE`, `M-PKG-SIMULATE` |
| `PROFILE_C` | `M-NET-OFFLINE` | `M-DELAY` |
| `PROFILE_D` | `M-NET-OFFLINE` | `M-DECOY` |
| `PROFILE_E` | `M-NET-OFFLINE` | `M-BREADCRUMB` |
| `PROFILE_F` | `M-NET-OFFLINE` | `M-FRICTION` |
| `PROFILE_G` | `M-NET-OFFLINE` | `M-TEMPLATES-CTX` |

Filesystem additions from D, E and B persist after a switch (D-219), but their access telemetry keeps working only while the session exists. Profiles are mutually exclusive: one active profile per session.

## 5. Telemetry events `cdp-deception-events-v1` (D-220)

All events are emitted through the session's `EventLog` (`protocol.events.dispatch(eventid, fmt, **fields)` in Cowrie 3.1.5). It binds `session`, `src_ip` and `protocol` authoritatively, so an emitter cannot spoof them, and Cowrie's output adds `timestamp` and `sensor`. Common fields: `eventid`, `profile`, `decision_id` (of the apply that made the profile active, or null), `extension_version`. No field carries attacker-typed text unless it has been normalized and capped as stated.

| `eventid` | Extra fields |
|---|---|
| `cdp.deception.profile_applied` | `previous_profile`, `action_id` |
| `cdp.deception.net_blocked` | `tool`, `mode` (`deny`/`offline`), `host` (normalized hostname or IP, at most 253 characters, or null) |
| `cdp.deception.download_simulated` | `tool`, `url` (at most 512 characters), `host`, `path`, `size` |
| `cdp.deception.exec_simulated` | `path`, `source_url` |
| `cdp.deception.pkg_simulated` | `manager`, `packages` (normalised, at most 8). Added by D-236: M-PKG-SIMULATE had no event |
| `cdp.deception.delay_applied` | `delay_ms`, `budget_left_ms`, `budget_exhausted` |
| `cdp.deception.decoy_access` | `decoy_id`, `path`, `operation` |
| `cdp.deception.lure_followed` | `lure_id`, `host`, `tool` |
| `cdp.deception.friction` | `operation_class`, `tool` |
| `cdp.deception.template_served` | `template_id` |
| `cdp.deception.inconsistency` | `command_class`, `previous_profile` |

Ingestion stores them like any other event (Phase 7 accepts any `eventid`). The guard sees them too, but has no trigger on them.

Caps (D-234): at most 200 events per type and 1,000 per session; `decoy_access` once per (decoy, operation), `lure_followed` once per (lure, tool), `friction` once per (operation class, tool), `inconsistency` once per (class, profile pair). `profile_applied` is emitted at apply time through the session's transport, or queued until the session's next command.

## 6. Consistency rule details (D-219)

The extension remembers, per session, a bounded set (at most 512 entries) of SHA-256 digests of normalized command lines already answered, together with the profile that answered each.
- When a command line is answered again under a different profile, and the profile change alters its response class (for example templates on and then off, or network offline and then simulated), the extension emits `inconsistency` once per (command class, profile pair).
- Files are never removed by a profile switch.
- A file created by `M-NET-SIMULATE` keeps its `M-EXEC-SIMULATE` behaviour only while B is active. Under any other profile, executing it gives stock Cowrie's response, and this case is also flagged as an inconsistency.

## 7. Controller side (Phase 13 v2)

- **Bindings v2** (`cdp-profile-bindings-v2`) map action → profile, as derived from the v2 registry (`controller/actions_v2.py` until Phase 11 v2's `ai_core/adaptive/actions.py` replaces it). A profile is bound only if `/internal/v1/health` reports `hook_ok: true`, lists the profile in `supported_profiles`, and reports every one of its modules as `pin_ok`, `applicable` and `verified` (lab-verified, D-233).
- **Permitted-action policy** `deploy/policy/permitted_actions.json` (D-224). There are no defaults in code; a missing or invalid file means "No-op only". Initial content:

```json
{
  "version": "cdp-permitted-actions-v1",
  "comment": "D-224 (2026-11-21). Change only with a dated DECISIONS.md entry.",
  "permitted": {"SAFE": [0,1,2,3,4,5,6,7,8], "RISKY": [0,1,2,3,4,5,6,7,8]},
  "switch_limit": {"min_commands_between_changes": 2, "min_seconds_between_changes": 5},
  "delay_budget_ms": 90000
}
```

- **New rejection codes:** `not_permitted`, `switch_limit`, `delay_budget_exhausted`. Existing codes are unchanged (`session_contained`, `session_closed`, `profile_unsupported`, …).
- The controller publishes the policy version and the bound actions at `GET /api/v1/health`, so the agent can mask with exactly the same set. The controller still re-validates every request.
- **Implementation (D-239):** a session's risk level comes from the session-status source when it offers a trusted one; otherwise the actions permitted at *every* level apply. The switch limit uses the extension's read-back (`commands_since_change` counted from `cowrie.command.input`, `seconds_since_change`); the opening change and re-applying the active profile are not limited, and Return-to-safe in the uncertain state is exempt. Profile C is refused once the extension reports the budget spent. When the read-back cannot be obtained, a profile change is `rejected / adapter_unavailable`. Check order: session status → No-op → uncertain state → `not_permitted` → `profile_unsupported` → delay budget → switch limit → apply.

## 8. Extension health and pins (v3)

`GET /internal/v1/health` adds these fields:
- `extension_version: "cdp-cowrie-ext-v3"`, `events_version`;
- `modules: {name: {verified, pin_ok, content_sha256}}`;
- `supported_profiles` (derived from `modules`);
- `delay_bounds`;
- the template, decoy and lure set versions and hashes.

The pins are:
- the `getCommand` source hash and the egress-class deny set, as in v2;
- the source hashes of every Cowrie internal used in §3: `HoneyPotFilesystem.mkfile`, `file_contents` (the `generated_files` path) and `_ensure_private_fs`; `EventLog.dispatch`; `HoneyPotCommand.start`/`exit`; `cowrie.commands.ssh`/`scp`.

Any mismatch disables the affected module, or the whole hook if `getCommand` is involved.

**As implemented (D-233):** `/internal/v1/health` reports `extension_version`, `events_version`, `catalogue_version`, `content_version`, `modules` (`pin_ok`, `content_ok`, `applicable`, `verified`, `content_sha256` per module), `applicable_profiles` (the extension applies these, so the lab tool can exercise them), `supported_profiles` (all modules lab-verified: the controller binds only these), `lab_verified_modules`, `pins` (expected and actual hash per pin), `deny_set_ok`, `egress_fallback`, `content` (version, SHA-256 and status per content set), `delay_bounds`, plus the v2 counters. Pins beyond the list above: `HoneyPotFilesystem.{mkdir, getfile}`, `HoneyPotCommand.{exec_command, callLater}`, `PipeProtocol.{_prepare_output_file, _setup_redirections}`, `HoneyPotShell.command_not_found_message`, `Command_sh`, `Command_tee.start`. Without the `getCommand` hook the plugin removes every egress class from Cowrie's command table, so no session can reach the network through them. The `/profile` read-back adds `command_count`, `commands_since_change`, `seconds_since_change`, `delay_spent_ms`, `delay_budget_ms`, `delay_budget_exhausted` and `overlays`.

## 9. Verification required before an action counts as supported

| Level | What | Label |
|---|---|---|
| Repository | Pure-core unit tests per module: outputs, bounds, no network import or call, monotone filesystem, telemetry fields, the forbidden-name and banned-word scans | [IMPL] |
| Image build | `twisted.trial` against the real Cowrie 3.1.5 classes: pins, every module's binding, no socket opened by any profile (instrumented), event emission, delay bounds, per-session isolation | [IMPL] (real Cowrie classes) |
| Lab (owner-run, T09-v2) | For each profile, from the VM and from Kali: a scripted before/after transcript showing the documented change; the matching `cdp.deception.*` events; a concurrent session unaffected; egress rule counters unchanged; Profile C delays within bounds | [LAB] |

An action is used live only after its lab check passes. Until then the controller refuses it (`profile_unsupported`).

## 10. What these actions are not

- They are not evidence that attackers are deceived. Each action's effect on attacker behaviour is a research question (Phase 13C RQ1, Phase 19).
- Decoys and honeytokens are synthetic. They grant nothing anywhere, and their reuse is only *observed* (for example a decoy password tried at a later Cowrie login is recorded as a cross-session metric).
- No real payload is ever downloaded, stored or executed.

## 11. Frozen parameters (OI-R3, frozen at Phase 13 v2 stage 0: D-234 to D-238, D-240)

| Item | Frozen value |
|---|---|
| Delay (C) | Uniform 500–2,000 ms per command, hard cap 3,000 ms, budget 90,000 ms per session; sudo/busybox/sh dispatch is delayed once (the dispatched command); "command not found" is not delayed |
| Decoys (D, `cdp-decoys-v1`) | 10 files: `/root/.aws/credentials`, `/root/.ssh/id_rsa`, `/root/.ssh/id_rsa.pub`, `/var/backups/db_dump.sql`, `/home/phil/passwords.txt`, `/etc/app/config.yml`, `/root/.my.cnf`, `/root/.pgpass`, `/root/.git-credentials`, `/opt/app/.env`. Every secret carries `cdpdecoy`; key bodies say they are not keys; old timestamps |
| Breadcrumbs (E, `cdp-breadcrumbs-v1`, `cdp-e-templates-v1`) | `/etc/hosts` lines, `~/.ssh/known_hosts`, `~/.ssh/config`, `~/.bash_history`; lures L-DB01 192.0.2.21, L-NAS 192.0.2.35, L-GIT 192.0.2.40, L-JUMP 198.51.100.10, L-MON 198.51.100.25, names `*.corp.internal`; a backend interface eth1 192.0.2.130/24 in `ip addr`, `ifconfig`, `arp -a`, `ip neigh`, `ip route`, `netstat -an`, `ss -tan`; ssh/scp to a lure asks for a password and refuses it; contacts by ssh, scp, ping and egress tools emit `lure_followed` |
| Templates (G, `cdp-g-templates-v2`) | 33 templates (ps, top, netstat, ss, systemctl, crontab -l, docker ps/images as manifest data, uptime, w, last, dmesg, df, mount); hardware facts stock already answers (cpuinfo, meminfo, nproc, lscpu, free) are **not** templated; time, uptime, client and interface values come from stock Cowrie's own facts; unknown patterns fall back to stock |
| Friction (F) | Commands and persistence paths of D-235; redirections refused by the write hook; documented tells: sed -i, tar/unzip, scp -t and SFTP writes into those paths; sudo prompts although the user is root |
| Placeholders (B, `cdp-placeholders-v1`) | sh, py, pl, php, text, elf, tgz, zip by file name; inert (comments plus a no-op exit; an ELF without program headers; one-README archives); marker `cdp-placeholder`; at most 64 KiB; virtual filesystem only |
| Network answers | Offline per tool (§3); B's simulated DNS answers from 203.0.113.0/24 |
| Consistency window | 512 digests per session |
| Switch limit (also OI-R9) | Policy file values: 2 commands and 5 s between profile changes (D-224, D-239); revisited at Phase 15 v2 |
| Known tells | Interactive `top` prints one batch frame; `which` and `ls` still show the binaries; pip/dnf exist only under B; systemctl/ss/ip/arp exist only under the profiles that template them |
