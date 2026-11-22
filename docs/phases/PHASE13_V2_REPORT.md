# Phase 13 v2 Report — Deception capability layer (extension v3, controller v2)

**Date:** 2026-11-21 · **Branch:** `phase13-v2-deception-layer` (worktree `.claude/worktrees/phase13-v2-deception-layer`, from `3d2ec71`) · **Specification:** `docs/phases/PHASE13_V2_SPECIFICATION.md` · **Decisions:** D-233 to D-243 · **Authorization:** D-212 (Phases 5–15, no per-change approval) · **Commits:** `8d704c66` and `8711b5e` (2026-11-22). The section 11 fix (D-242, D-243) is not committed yet.

Labels (D-226): **[IMPL]** implemented and tested (repository suites, or trial suites against the real Cowrie 3.1.5 classes); **[LAB]** verified against the deployed Cowrie in the lab. **[LAB] results so far come from the `8d704c66` build only: the deployed extension's health (OT-08, section 9) and OT-09 run 1, which passed 79 of 80 checks and found a real Profile C defect (section 11). That build is superseded by the D-242 fix, so no profile is lab-verified yet.**

## 1. Summary

- [IMPL] Extension `cdp-cowrie-ext-v3` implements all eight profiles of `cdp-actions-v2` as per-session modules with observable effects and `cdp.deception.*` telemetry; no profile can reach the network (every egress command class resolves to deny, offline or simulate).
- [IMPL] The behaviour logic is a pure standard-library core (`cdpdeception_core.py`) the Phase 13C simulator can import. The content (decoys, breadcrumbs, templates, placeholders) is vetted and hash-checked.
- [IMPL] Controller v2 enforces the permitted-action policy, the switch limit and the delay budget. It binds only profiles whose modules are lab-verified.
- [IMPL] The lab tool and its rehearsal against the real Cowrie classes are ready for OT-09.

**Verdict: BLOCKED.**
- OT-08 completed for `8d704c66` [LAB, section 9].
- OT-09 run 1 [LAB, section 11]: everything passed except Profile C. Under Profile C, lines typed while a command waited for its delay were dropped.
- The defect is fixed and tested [IMPL, D-242], and the lab tool now catches it (D-243).
- Still needed: a rebuild (OT-08) and OT-09 run 2. AC13v2-5 needs them, and the instructions set BLOCKED until the lab checks pass.

## 2. Stage 0 — mechanism audit and parameter freeze [IMPL]

Evidence: `docs/phases/evidence/phase13v2_mechanism_audit.json` (tool `scripts/phase13v2/mechanism_audit.py`).

- **Cowrie source.** The local copy from 2026-11-19 still existed; I copied it to `~/.cache/cdp-cowrie-315` (no new download, OT-02 not needed). Wheel SHA-256 `e4c1c3ad…`. All 470 RECORD hashes match the installed files, and no file is outside the RECORD.
- **Pins (18 at stage 0, all matching; a 19th, `HoneyPotCommand.lineReceived`, was added by D-242, section 11).**
  - `getCommand`: `65b935ba…`, equal to the v2 pin.
  - `HoneyPotFilesystem`: `mkfile`, `mkdir`, `getfile`, `file_contents` (the `generated_files` path), `_ensure_private_fs`.
  - `EventLog.dispatch`.
  - `HoneyPotCommand`: `start`, `exit`, `exec_command`, `callLater`.
  - `PipeProtocol`: `_prepare_output_file`, `_setup_redirections`.
  - `HoneyPotShell.command_not_found_message`.
  - Classes `Command_ssh`, `Command_scp`, `Command_sh`, plus `Command_tee.start`.
  - Each module's pin set is in `cdpcontrol_core.MODULE_PINS`. The egress deny set computed from the live table equals the 15-name pin.
- **Network-capable code** is exactly the five egress commands plus `core/download.py`, `core/network.py` and the UDP address lookup in `shell/protocol.py` (no packet is sent, and it is not part of any profile). `ssh`, `scp`, `ping`, `apt`, `yum`, `python` and `perl` are pure emulation. SSH port forwarding is a log-only fake channel by default.
- **Safe write hook.** It exists (D-235): Cowrie treats `_prepare_output_file` returning None as a failed redirection.
- **`getCommand` gets no arguments,** so argument-dependent behaviour runs in the project classes at execution time.
- **OI-R3 frozen** by D-234 to D-238 and D-240 (`docs/DECEPTION_ACTIONS.md` §11):
  - delays: 500–2,000 ms, cap 3,000 ms, budget 90 s;
  - the decoy, breadcrumb, template and placeholder sets;
  - the friction targets;
  - the consistency window of 512.
- **Stock Cowrie contradicts itself** (`free` says 11.6 GB while `/proc/meminfo` says 4 GB; `df`, `dmesg` and `mount` are broken). Profile G therefore adds activity but never templates hardware facts that stock already answers.

## 3. What was built

### 3.1 Extension v3 (`cowrie/extension/`) [IMPL]

| Module | Behaviour (profiles) | Telemetry |
|---|---|---|
| M-NET-DENY | "command not found", exit 127 (SAFE_BASELINE) | `net_blocked` mode deny |
| M-NET-OFFLINE | per-tool resolver or route failure: wget exit 4, curl 6/7, nc/tftp/ftpget 1 (A, C–G, and sessions without an entry) | `net_blocked` mode offline |
| M-NET-SIMULATE | wget/curl/tftp/ftpget appear to succeed and create an inert placeholder in the session's virtual filesystem only; nc stays offline (B) | `download_simulated` |
| M-EXEC-SIMULATE | running a placeholder (path with an execute bit, `sh file`, or piped to sh) is a silent exit 0 (B) | `exec_simulated` |
| M-PKG-SIMULATE | apt/apt-get/yum/dnf/pip/pip3 install transcripts with allowlisted names (B) | `pkg_simulated` (new, D-236) |
| M-DELAY | every command waits 500–2,000 ms (cap 3 s); a 90 s session budget; sudo/busybox/sh dispatch is delayed once (C) | `delay_applied` |
| M-DECOY | 10 synthetic, marked files added once; reads and copies are logged (D) | `decoy_access` |
| M-BREADCRUMB | lure lines in `/etc/hosts`, `known_hosts`, `ssh_config`, history; templates for arp, ip, ifconfig, netstat, ss; ssh/scp to a lure asks for a password and refuses it (E) | `lure_followed`, `template_served` |
| M-FRICTION | "Operation not permitted" or lock errors on persistence and privilege operations, including shell redirections; sudo refuses three passwords (F) | `friction` |
| M-TEMPLATES-CTX | 33 allowlisted templates by command and normalised arguments, filled from stock Cowrie's own facts (G) | `template_served` |

- **Common rules:**
  - monotone overlays that never overwrite;
  - consistency events, once per (command class, profile pair);
  - telemetry through `protocol.events.dispatch`, so `session`, `src_ip` and `protocol` are authoritative;
  - caps of 200 events per type and 1,000 per session;
  - `/health` v3 with modules, pins and content hashes.
- **Fail closed:** a session-lookup or binder failure denies every egress class, and a binder returning an egress class is overruled. Without the `getCommand` hook, the plugin removes every egress class from Cowrie's command table.
- **The lab gate (D-233).** The extension applies *applicable* profiles (pins and content verified), so the lab tool can exercise them. It reports as `supported_profiles` only profiles whose modules are all in `lab_verified_modules`, which stays empty until OT-09 passes and a dated decision lists the verified modules.

### 3.2 Controller v2 (`controller/`, `deploy/policy/permitted_actions.json`) [IMPL]

- `controller/actions_v2.py`: the `cdp-actions-v2` registry copied exactly as specified; a test checks equality with the extension's catalogue.
- Bindings v2 are derived from that registry.
- `controller/policy.py`: no defaults in code; a missing or invalid file means No-op only.
- The new codes `not_permitted`, `switch_limit` and `delay_budget_exhausted`. Contained and closed sessions are still refused, and `applied` still follows read-back (D-239).
- `CowrieHttpAdapter` trusts only v3 and cross-checks the per-module health.
- `GET /api/v1/health` publishes the policy, the bindings and the masks per risk level.
- The service builds the v2 controller, and the controller image ships the policy. The v1 controller path (the frozen Phase 11/12 pipeline) is unchanged.

### 3.3 Tooling (`scripts/phase13v2/`) [IMPL]

- `deception_lab_test.py`: a single standard-library file with subcommands `vm-actions`, `isolation`, `egress <before> <after>`, `kali --out <file>` and `import-kali <file>`, exactly as in OT-09. Raw output goes to `reports/phase13v2/` (git-ignored); pass/fail goes to `docs/phases/evidence/phase13v2_lab.json`. Every probe targets documentation addresses.
- `lab_rehearsal.py`: runs every lab probe in-process through the real Cowrie 3.1.5 shell and scores it with the lab tool's own evaluators. **64 of 64 checks passed, with 0 network calls** (`docs/phases/evidence/phase13v2_rehearsal.json`). Since D-243 it types ahead like the live tool and has 65 checks; section 11 explains why the first version missed the Profile C defect. This shows that the lab tool's expectations match what v3 does on the real classes. It is not lab evidence.
- `content_manifest.py`: generates the binary and key-shaped content deterministically, and builds and checks the manifest.
- `mechanism_audit.py`: the stage-0 evidence.

## 4. Tests actually run

| Suite | Environment | Result |
|---|---|---|
| Trial: `cdpcontrol_hook_trial`, `cdpcontrol_trial`, `cdpdeception_trial` | local cowrie==3.1.5 copy (Twisted 26.10.0, Python 3.14), modules copied to `cowrie/output`, run from a scratch cwd | **PASSED (successes=53)** (2026-11-22, with the D-242 fix; the negative control with the `8d704c6` delay wrapper fails both new type-ahead tests) |
| Trial, inside the image build (OT-08, owner-run, `reports/build/build-20261121T230648Z.log`) | image Python 3.13 and Twisted, Cowrie 3.1.5 at the pinned digest, `CDP_REQUIRE_COWRIE=1`, commit `8d704c666d26` | **PASSED (successes=50)** [LAB] |
| Lab rehearsal (types ahead like the live tool since D-243) | same Cowrie copy, in-process | **PASS, 65/65 checks, 0 network calls trapped** (the negative control with the `8d704c6` delay wrapper fails PROFILE_C 6/9, on the same three checks a lab run would fail) |
| D-150 suite, `.venv` | `PYTHONPATH=scripts/phase13a`, `-p data_boundary_plugin -p no:cacheprovider`, the 14 exclusions | **1956 passed, 57 skipped, 2 deselected, 0 failed; blocked opens = 0** (rerun 2026-11-22 on the final tree with the section 11 fix) (skips: torch/numpy/jsonschema absent by design, 2 tests need the owner-only Phase 13 lab report, streamlit only in the dashboard image) |
| D-150 suite, `.venv-ml` | same form, `TMPDIR` and `--basetemp` under `~/.cache/cdp-p13v2-full-ml` (removed afterwards) | **2074 passed, 3 skipped, 2 deselected, 0 failed; blocked opens = 0** (rerun 2026-11-22 on the final tree with the section 11 fix) (skips: 2 need the owner-only Phase 13 lab report, streamlit only in the dashboard image) |
| `compileall` (ai_core controller safety_guard scripts tests cowrie/extension) | `.venv` | OK |
| Content check (`content_manifest.py check`) | python3 | OK, 5 sets |
| Pin check (`mechanism_audit.py --check`) | Cowrie copy | 19/19 (evidence regenerated with the D-242 pin) |
| D-227 re-scoped control | `git diff` of `ai_core/classifier/`, `ai_core/sessions/fullsession.py`, `scripts/phase8/`, `scripts/phase10/`, `scripts/prefix_gt/`, `tests/fixtures/model/`, `tests/conftest.py` against `35ed780` and `3d2ec71`, plus the model SHA-256 | empty diffs; `RESCUED_checkpoint.pth` = `d2087f59…` (pin) |

- **Trial environment.** The image build re-runs the trial suites under the image's own Python 3.13 and Twisted (OT-08) with `CDP_REQUIRE_COWRIE=1`, so a missing Cowrie or harness fails the build instead of skipping.
- **D-227 tooling.** Its entry point `scripts/regression_v2.py` does not exist and is not this phase's file, so I applied the control by hand. `scripts/phase13a/regression.py` was not run and not changed (D-227).
- **Models.** For the runs, the worktree's git-ignored `models/models` was a read-only symlink to the main checkout's model directory, removed afterwards.

## 5. Existing tests adapted, and why

| Test | Change | Reason |
|---|---|---|
| `tests/unit/test_cowrie_extension_core.py` | The v2 resolution tests (`Registry.resolve`, `safe_resolve`, six templates, `SUPPORTED_PROFILES`) were replaced by `decide`-based and module-health tests. **"PROFILE_A and no entry are stock" became "answer egress offline".** Health keys updated. Every other v2 assertion is unchanged (deny set, pins, registry lifecycle T6–T10, request validation, token, limiter, T14) | D-217, D-218, D-233 |
| `tests/unit/test_cowrie_extension_hook.py` | `install` takes a binder; `verify_pins` returns per-pin results. The fail-closed tests are kept and extended (binder failure, an egress class returned), and the redirect hook and purge are new. **Sessions other than SAFE_BASELINE now get offline project classes, never stock egress classes** | D-218, D-233 |
| `tests/unit/test_cowrie_http_adapter.py` | A2: v2 is now refused like v1, and support comes from the lab-verified set cross-checked with module health. A7: an unverified profile is refused after the cached health read, with no apply request. A8–A10 are new | D-233 |
| `tests/unit/test_remediation_extension.py` (outside my listed files; it tests the extension) | Binder instead of templates; the version is v3; other sessions answer path variants offline. **The SAFE_BASELINE denial of every variant and the fail-closed profile-lookup rule are asserted as before** | D-218, D-233 |
| `tests/unit/test_controller_unit.py::test_no_action_can_invoke_containment_or_command_execution` | In `*_trial.py` only the word `socket` is allowed; production modules stay fully scanned and get stricter import and call scans | D-241 (conflict with spec §6) |
| `tests/controller_fakes.py` (shared helper) | `FakeExtensionServer` speaks v3: version, per-module health, the v3 read-back fields | D-233 |

**Not weakened:** egress denial, fail-closed behaviour, token separation and the guard-only disconnect are still asserted (the `cdpcontrol_trial` guard tests are unchanged; SAFE_BASELINE denial is in the hook, trial and remediation tests).

**Untouched:**
- the frozen Phase 13A tests: `test_rl_training_e1.py` and `test_rl_training_support.py` compare against the v2 constants `PROFILE_G_TEMPLATES` and `BOUND_PROFILES`, which stay in the code as documented historical values;
- the historical Phase 13 lab script and its test: the six v1 template files stay in the repository as history and are no longer copied into the image.

## 6. Acceptance criteria

| AC | Status | Evidence |
|---|---|---|
| AC13v2-1 stage-0 evidence; every internal pinned; OI-R3 frozen | **Met** [IMPL] | mechanism audit JSON; `PINS` 19/19 (18 at stage 0, plus D-242); D-234 to D-238, D-240 |
| AC13v2-2 all eight profiles; repository and trial tests pass; no socket from any profile | **Met** [IMPL] | trial 53/53 (`NoSocketTests` plus a positive control that shows the trap catches stock egress); repository suites (section 4) |
| AC13v2-3 telemetry with authoritative identity, in trial tests **and in the lab JSONL** | **Met on the `8d704c66` build** [IMPL; LAB run 1: every profile's `identity` check and `ISO.events` passed]; to be repeated in run 2 on the fixed build | `assert_identity` in every module test; the lab tool checks the JSONL |
| AC13v2-4 controller enforces the policy, switch limit and delay budget; contained/closed refused; applied only after read-back | **Met** [IMPL] | `test_phase13v2_controller.py`, adapter tests, existing controller tests |
| AC13v2-5 lab T09-v2 per profile, plus isolation and egress | **Not met.** Run 1 had one FAIL, `PROFILE_C.output`: a real defect, D-242. Run 2 is pending, after the rebuild | `docs/phases/evidence/phase13v2_lab_run1.json` (section 11) |
| AC13v2-6 both D-150 suites 0 failures and 0 blocked opens; the D-227 control passes | **Met** [IMPL] (D-227 applied by hand: its entry point does not exist yet) | section 4 |
| AC13v2-7 this report labels results and ends in a verdict | **Met** | this document |

## 7. Decisions, conflicts and points for the owner

- **Decisions D-233 to D-241** are in `docs/DECISIONS.md`, taken under D-212 and reviewable.
- **Conflict recorded (D-241):** spec §6 requires instrumenting `socket.socket` in the trial suites, but the repository scan banned that word in every extension file. I resolved it narrowly (see section 5).
- **Under-specified, resolved fail-closed (D-239):**
  - The controller has no trusted source of a session's risk level, so it applies the actions permitted at every level (today all nine).
  - AI Core's status route carries no command count, so the switch limit uses the extension's count of `cowrie.command.input` events, the same events Phase 7 counts.
  - Phase 15 v2 may add a risk source.
- **Lab gate (D-233).** After OT-09 passes, a dated decision must list the lab-verified modules in `cowrie/config/cowrie.cfg`, followed by another rebuild (OT-08), before the controller binds any profile.
- **New event (D-236):** `cdp.deception.pkg_simulated`. The Phase 11 v2 and 12 v2 sessions may want to count it as engagement.
- **Behaviour change after OT-08 (D-218):** every session, including those without a profile, answers network commands as offline.
- **Files outside my listed set, changed because the phase needs them:**
  - `cowrie/Dockerfile`, `cowrie/config/cowrie.cfg` and `cowrie/README.md` (to ship v3);
  - `tests/controller_fakes.py` and `tests/unit/test_remediation_extension.py` (section 5);
  - the OT-08 and OT-09 sections of `docs/OWNER_TASKS.md`.
  - Nothing under `ai_core/`, `dashboard/`, 13A/13B or existing evidence changed.
- **Known tells, all documented:**
  - Profile F does not refuse `sed -i`, tar/unzip extraction, `scp -t` or SFTP writes into persistence paths, and sudo prompts although the user is root;
  - interactive `top` prints one frame;
  - pip, dnf, systemctl, ss, ip and arp exist only under the profiles that answer them;
  - "command not found" is not delayed under C;
  - an exec session under C can hit Cowrie's own 60 s exec timeout;
  - B's simulated DNS answers come from 203.0.113.0/24;
  - the SSH private-key decoy has a PEM header, which secret scanners may flag (its body says it is not a key).

## 8. First OT-08 attempt (2026-11-21) and follow-up fixes

- **OT-01** was completed for the reconstruction: `rl-adaptive-reconstruction` is pushed at `3d2ec71e4410…`.
- **The OT-08 build was extension v2, not v3. OT-08 is not complete.** The owner built from the main checkout at `3d2ec71`, but the Phase 13 v2 work was still uncommitted in its worktree. The evidence:
  - the build's trial line read `PASSED (successes=29)`, which is exactly the number of trial tests at `3d2ec71` (v3 runs 50);
  - the plugin logged `started instance … (hook_ok=True)`, the v2 format (v3 logs `hook_ok=…, applicable=…`);
  - the health responses were 1,221 bytes, far smaller than v3's health with pins, modules and content;
  - no v3 health line was returned.
- **The lab script was delivered** with this phase (spec §4.4) and is unchanged in scope. It was missing from the owner's checkout only because nothing was committed. It is now ready for commit, together with these follow-up fixes:
  - **`deception_lab_test.py`:** Profile C's timing helper now tolerates the `ESC[4l` mode sequence that Cowrie writes before a command's output on a real terminal. Without that fix, `vm-actions` would have timed out for Profile C on the real honeypot. A unit test now uses the real byte sequence.
  - **`cdpdeception_core.py`:** `wget -q`, and `curl -s` without `-S`, are now silent on their offline failure (exit codes unchanged), as the real tools are.
  - **OT-08 guide:** the "clean tree" step now tolerates untracked files such as the audit records (`git status --short --untracked-files=no`). The guide also verifies which commit is being built (`git log -1`, and `grep -c cdpdeception cowrie/Dockerfile` must print 6), states that `successes=29` means v2, and asks for the health command's two lines rather than the container log.

## 9. OT-08 on `8d704c66` (2026-11-22): complete, and the OT-09 review

- **OT-08 is complete [LAB].** The owner fast-forwarded the main checkout from `3d2ec71` to `8d704c6` (107 files). The tree was clean apart from untracked files, `grep -c cdpdeception cowrie/Dockerfile` printed 6, and `deploy/build.sh` recorded `commit=8d704c666d26`. The results:
  - **build:** the trial step ran `PASSED (successes=50)`, the v3 count, with no FAILED line in `reports/build/build-20261121T230648Z.log`;
  - **container:** `cowrie` is `Up (healthy)` and publishes only `10.77.10.10:2222`;
  - **health:**
    - `extension_version` is `cdp-cowrie-ext-v3` and `extension_commit` is `8d704c666d26`;
    - `hook_ok` and `deny_set_ok` are both `True`;
    - all eight profiles are listed in `applicable_profiles`, `supported_profiles` is `[]` and `egress_fallback` is `None`;
    - `pins ok: True | content ok: True`.
  - **meaning:** this proves only that the extension is installed, pinned and serving verified content in the deployed Cowrie. No deception effect is claimed until OT-09. `supported_profiles: []` is the D-233 gate working as designed.
  - **`sudo -E`:** on this VM `sudo` ignores `-E`. That is harmless, because `build.sh` takes the commit from git and compose reads `.env`. The OT-08 guide now says so.
- **The OT-09 commands were checked against the deployment before handover, read-only:**
  - **control endpoint:** reachable from the VM host (`172.28.0.1` on the Cowrie bridge); an unauthenticated health request answers 401;
  - **files:** `.env` holds `CDP_CONTROL_URL=http://172.28.0.10:2224` and a `CDP_CONTROL_TOKEN` key (the value was not read); `userdb.txt` and `cowrie.json` are readable by the owner's user; `reports/phase13v2/` is writable by the owner and git-ignored;
  - **no SSH server on the VM:** nothing listens on port 22, so copying the script needs Kali's SSH server. The guide now starts and stops it around the copy.
- **Defect found and fixed in `deception_lab_test.py` [IMPL]:** the egress parser matched `172.28.0.10` anywhere in a DOCKER-USER rule.
  - **Why it mattered:** the firewall executor's inbound rule (`-d 172.28.0.10 -p tcp --dport 2222 … -j DROP`, OT-05) names Cowrie as the destination. It would therefore have counted as Cowrie's egress rule, and the egress check could have passed with the D-177 rule missing.
  - **The fix:** the parser now reads the source column only.
  - **New test:** `test_egress_counts_only_rules_whose_source_is_cowrie` covers a whole-chain capture, inbound drops that must not count as egress, a chain with only the executor rule (must fail), and the `/32` and neighbour-address spellings.
- **OT-09 guide revised:**
  - the run starts from a fast-forward to the fix commit, and checks the egress rule with `cdp-cowrie-egress.sh status`;
  - the egress capture is the whole DOCKER-USER chain;
  - a one-profile smoke run comes before the full run;
  - the guide gives the exact expected counts per run: vm-actions 64 (SAFE_BASELINE 7, A 6, B 10, C 8, D 7, E 9, F 8, G 9), isolation 4, kali 9, import-kali 10, egress 2;
  - it gives a one-line check of the evidence file.
- **Tests after the fix:** see section 4. The image is unchanged: the lab tool is not part of it, so OT-08 stays valid.

## 10. Next steps (owner)

Superseded by section 12.

## 11. OT-09 run 1 (2026-11-22): results, the Profile C defect and its fix

**Run 1 [LAB]** took place on 2026-11-21 between 23:26 and 23:32 UTC, on the `8d704c666d26` build. It used the lab tool of `8d704c6`, because it started before `8711b5e` existed: the merge said `Already up to date.` and `git log` showed `8d704c6`. The results, kept verbatim in `docs/phases/evidence/phase13v2_lab_run1.json`:

| Section | Result |
|---|---|
| vm-actions | 63/64. SAFE_BASELINE, A, B, D, E, F and G passed. PROFILE_C was 7/8 with one FAIL, `PROFILE_C.output`. Its bounds, count and observed-timing checks passed: delays of 0.75–1.87 s, answers in 1.16–1.92 s after the apply against 0.02–0.04 s before |
| isolation | 4/4 |
| kali | 10/10. The SSH port is open from Kali; the control port is refused on the VM address and unreachable (`error:101`) directly; all six egress tools answer offline; the Kali session is in the JSONL with offline `net_blocked` events and no transfer |
| egress | 2/2, with 0 outbound packets. Both captures held the D-177 rule (5 packets / 300 bytes from before the run, most likely OT-04's own `verify` probe) and the firewall executor's inbound rule (0 packets) |

- **Egress, re-checked.** Run 1's parser was the old one, which also counted the executor's rule. Changes in counters can only be zero or positive, and the total change was 0, so the D-177 rule's own change was 0 as well. Re-evaluating the same two captures with the corrected parser of `8711b5e` gives PASS, with 0 packets counted on the D-177 rule alone.
- **The Profile C defect [LAB evidence, IMPL fix] (D-242).** In session `8d9c3607c786`, the lab tool typed a marker line straight after each probe, as a fast typist or a paste would. Cowrie echoed the marker lines at once, but after the apply **none of them was logged as `cowrie.command.input`, and none ran**: the JSONL shows 6 commands and 6 delays where 9 were expected.
  - **Cause:** `make_delayed` held lines typed during a delay and replayed them only while the command was still running. A command that finishes inside `start()`, like `echo` and most others, dropped them.
  - **Impact:** pasted multi-line input would lose every line after the first, an obvious tell for a human attacker.
  - **Contract:** DECEPTION_ACTIONS §M-DELAY already said "input queues as usual", so the implementation violated the contract.
  - **Fix:** a command that doesn't read typed input passes each line to `HoneyPotCommand.lineReceived`, which queues it on the shell as stock Cowrie does. A command that reads typed input gets the held lines, and any it leaves unread go to the next reader.
  - **New pin:** `HoneyPotCommand.lineReceived` (19th pin, `3fc199a9…`), required by M-DELAY.
  - **Tests:** three new trial tests. The two type-ahead tests fail on the old wrapper and pass on the fix, and the whole trial suite is 53/53.
- **Why the old checks missed it (D-243).**
  - **Lab driver:** it stopped at the echo of the typed marker, so a lost line looked like empty output, which is the FAIL we saw.
  - **Rehearsal:** it sent one line at a time and never typed ahead, so it passed (64/64).
  - **Trial test:** the existing type-ahead test used `sleep 0`, which stays on the command stack until its timer fires.
- **What changed in the tool (D-243):**
  - `SshSession.run` ends only at the marker's own output line, so a lost line times out instead of returning empty output.
  - `parse_run_output` drops the marker echo wherever it lands.
  - `PROFILE_C.count` now needs 9 delays.
  - The new `PROFILE_C.typeahead` check needs every typed-ahead marker to run after the apply, which brings vm-actions to 65 checks.
  - A stalled profile records a `<profile>.driver` FAIL instead of aborting the run.
  - Isolation now records `extension_commit`.
  - The rehearsal types ahead like the live tool. On the old wrapper it fails PROFILE_C 6/9, on exactly the three checks a lab run would fail; on the fix it passes 65/65.
- **Kali credential entry.** At the user prompt, two lines of `userdb.txt` were pasted instead of a user name, and the second line was taken as the password. The login still succeeded, because the file accepts any user name, and neither line is a secret: one is a deny rule, the other a wildcard. The script stores no credential, and the OT-09 guide now says to type only the user name and the password.
- **Not affected by the defect:** the other seven profiles, isolation, the Kali path and egress passed on the `8d704c66` build. Run 2 repeats them anyway, so the lab-verified decision cites a single build.

## 12. Next steps (owner)

1. OT-01: approve the commit of the section 11 fix.
2. OT-08 again: fast-forward and rebuild Cowrie. Expected: `successes=53`, `extension_commit` = the new commit, `supported_profiles: []`.
3. OT-09 run 2: set run 1's outputs aside, then run every step. Expected: vm-actions 65/65 (PROFILE_C 9/9), isolation 4/4, kali 9/9, import-kali 10/10, egress 2/2.
4. Claude analyses run 2, records the lab-verified modules in a dated decision (`cowrie/config/cowrie.cfg`), and updates this report and its verdict. One more OT-08 rebuild then follows before the controller binds any profile.

**Verdict: BLOCKED**
