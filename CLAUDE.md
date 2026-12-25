# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is — and the objective every change must serve

This is a research-only, isolated-lab cyber deception platform. Everything runs inside one Ubuntu VM with a Kali VM as the attacker.

**Authoritative objective (owner, 2026-11-21, D-211):** an **RL-driven adaptive honeypot**. A tabular Q-learning agent learns, from live interaction, which deception action to apply to each attacker's Cowrie session, and its decisions visibly change Cowrie's behaviour for that session. The loop is:

1. An attacker interacts with Cowrie.
2. AI Core ingests the telemetry and analyses commands, behaviour and session activity (DistilBERT plus a rule fallback for intent).
3. The agent receives an observation of the attacker's behaviour, the active deception and the attacker's reaction to it.
4. The agent selects a deception action.
5. The controller validates the action and applies it to that session through the Cowrie extension.
6. Cowrie's responses change.
7. The attacker's reaction is observed.
8. A reward is computed from that reaction, and the agent learns online.

RL is a functional live component. It is **not** an offline framework for comparing simulated policies against RB-2.

**Amendment (owner, 2026-12-11, D-382): the agent is deployed frozen.** The Monte-Carlo agent v2 (Phase 11 v3, D-330–D-349) was trained in the 13C simulator, and its pinned table (`ec736076…`) was confirmed live while frozen: **ACCEPT** (D-380), non-inferior to `cdp-rule-v2` and superior to Random and Static-A on 140 paired held-out personas. Live learning (Revision 3 stage 6) is not pursued. act-learn, the update journal and crash recovery stay in the code, unused. Turning act-learn on needs a new owner decision and stage 6 first. Never claim online learning: none has been shown. The Safety Guard stays independent: the agent never controls containment, firewall enforcement or security restrictions.

**Where the code is today (be exact about this).** On `phase15-v2-live-loop` the target loop is implemented [IMPL], and its mechanics are lab-verified [LAB] (OT-11, 2026-11-22: modes, applied profiles, learning updates, resume, controller down, boundary, latency). A scripted burst finishes before any deception applies (D-289). The adaptive agent decides at the opening batch and at every command batch (D-275); extension v3 implements all eight profiles (Phase 13 v2, lab-verified, D-244); the reward is `cdp-adaptive-reward-v2`, calibrated in the 13C simulator and frozen (Phase 12 v2, D-319). Learning success has not been shown anywhere: there is no simulator (13C) and no live learning run. The previous design (frozen RB-2 table, D-174 gate, extension v2, the offline 144-state agent and `cdp-reward-v1`) is **superseded** (D-215–D-223) and kept only as history per `docs/RECONSTRUCTION_PLAN.md`. Never describe the target as implemented, and never claim learning success or real-world effect without evidence. Label claims **[IMPL]** (implemented and unit-tested), **[SIM]** (simulator result) or **[LAB]** (verified against the real Cowrie in the lab) (D-226).

## Governing documents (in order of authority)

- `docs/Autonomous_Cyber_Deception_Full_Implementation_Playbook.docx` — the master reference (v2.0, reconstructed 2026-11-21). It is a .docx: extract the text to read it (`zipfile` plus XML; python-docx is not installed).
- `docs/RECONSTRUCTION_PLAN.md` — the 2026-11-21 redirection: what is kept, superseded and new; phase map v2; dependencies.
- `docs/PROJECT_CONTEXT.md`, `docs/ARCHITECTURE.md`.
- `docs/DECISIONS.md` — the decision register (`D-0xx`, `D-2xx`). D-211 to D-232 record the reconstruction.
- Contracts for the adaptive design: `docs/DECEPTION_ACTIONS.md` (action catalogue `cdp-actions-v2`, Cowrie extension v3 behaviours, telemetry) and `docs/RL_ADAPTIVE_AGENT.md` (observation `cdp-adaptive-state-v1`, decision points, reward `cdp-adaptive-reward-v2` (D-319), learner `cdp-adaptive-agent-v1`, live loop, modes).
- Phase specs `docs/phases/PHASEn[_V2]_SPECIFICATION.md` with matching reports. v2 specs replace the earlier specs of Phases 11, 12 and 13. The earlier specs and reports stay as history.
- Retained contracts: `docs/MODEL_CONTRACT.md` (Phase 8), `docs/CLASSIFIER_ROUTER.md` and `docs/CLASSIFICATION_RULES.md` (Phase 9), `docs/CONTROLLER_ACTION_EXECUTION.md`, `docs/COWRIE_EXTENSION.md`.
- Historical, superseded contracts (never edit their results): `docs/RL_OBSERVATION_QLEARNING.md`, `docs/REWARD_FUNCTION.md`, `docs/RL_TRAINING.md`, `docs/RL_RESPONSE_MODEL.md`.
- Owner-run work: `docs/OWNER_TASKS.md` gives step-by-step guides for every task that needs the owner (D-231).

## Authorization and process (D-212)

- **Phases 5–15:** may be modified, rewritten, replaced, reorganized or deleted when the objective needs it: code, specs, reports, tests, configuration and outdated decisions. Superseded work is documented, never silently erased.
- **Phase 16** (dashboard): authorized by the owner on 2026-12-02 (D-350), implemented in Flask (D-356), READY [LAB] (D-361, D-363); it may be changed like Phases 5–15. **Phase 17** (STIX 2.1 and PDF reports): authorized by the owner on 2026-12-04 (D-365), implemented on `phase17-reports` [IMPL]; READY [IMPL] [LAB] (D-376, D-377): the live checks of OT-29 passed on 2026-12-04 and the owner's look at the normal session's own report (OT-29b) is clean; OT-27 to OT-29b are done (`docs/phases/PHASE17_REPORT.md`); `ai_core/reports/` may be changed like Phases 5–15. **Phases 18–20** (vertical slice, comparative evaluation, handover): **Markdown specs only.** Do not implement them, edit their source or execute their tasks until the owner explicitly authorizes it.
- **Historical integrity:** never edit Phase 13A/13B evidence, pre-registrations (the 13A one is pinned by SHA-256 in its G3 approval record), reports or acceptance outcomes. 13A is NOT READY (D-209). 13B was closed NOT READY at its headroom gate (D-214).
- **Every owner task** (sudo, Docker, firewall, Kali, human sessions, approvals, downloads, credentials) gets a guide covering: why, what, where, exact commands, expected output, how to verify, and what to send back. Finish all independent work first.
- Each phase still requires:
  1. Audit first, and present a plan before modifying files.
  2. Keep strictly to the phase's scope.
  3. Finish with a report ending in exactly one of READY / NOT READY / BLOCKED, backed by tests that were actually run.
- If the playbook, a spec, `DECISIONS.md` and the code disagree, record the conflict and ask. Changing an approved decision needs a dated entry in `DECISIONS.md` (format in its §9).
- **Owner data rule (absolute):** never access, load, copy or use Phase 10 TEST data, including tests that read it (D-150 exclusions plus the data-boundary hook).
- Commit or push only when the owner asks. The VM has no GitHub credentials; the owner pushes.

## Phase map v2 (D-213)

| Phase | Status | Content |
|---|---|---|
| 0–6 | Done | Lab, Docker, Cowrie, controlled sessions |
| 7–10 | Done, retained | Ingestion and sessions; model contract; ClassifierRouter and fallback; prefix evaluation. The classifier is an *input* to the observation and never gates decisions (D-222) |
| 11 v2 | READY: state gate met in the 13C simulator [SIM], `cdp-adaptive-state-v1` frozen unchanged (D-318) | Adaptive observation (`cdp-adaptive-state-v1`), decision points, online masked tabular Q-learner, delayed-reward transition tracker, Q-table persistence and rollback (`ai_core/adaptive/`, D-228, D-250–D-255; branch `phase11-v2-adaptive-agent`). The v1 144-state work is history |
| 12 v2 | READY: calibrated in the 13C simulator [SIM] and frozen as `cdp-adaptive-reward-v2`, novelty 0.8 (D-319, owner) | Outcome-based reward `cdp-adaptive-reward-v2` from live telemetry windows, components logged per transition, bounds by construction, analysis helpers (`ai_core/adaptive/reward.py`, `reward_analysis.py`, D-265–D-268, D-319; branch `phase12-v2-outcome-reward`, v2 on `phase13c-persona-lab`). `cdp-reward-v1` is history |
| 13 v2 | To implement | Deception capability layer: Cowrie extension `cdp-cowrie-ext-v3` implementing all eight profiles with observable effects and `cdp.deception.*` telemetry; no outbound network in any profile; controller bindings v2, permitted-action policy and switch limit. Ext v1/v2 and the 77/77 lab result are the foundation and historical evidence |
| 13A | Historical | Offline RL training, NOT READY (D-209) |
| 13B | Closed | NOT READY at gate GH (D-214) |
| 13C | Simulator side done [SIM]; acceptance plan approved (D-321); BLOCKED on the live runs (session 6) | Persona lab `cdp-personas-v2`, live runner, simulator `cdp-adaptive-sim-v1` (extension core for every deception answer), fidelity tooling, T0 (state and reward frozen, D-318/D-319), T1 pre-training and one held-out evaluation, candidate bundle (`scripts/phase13c/`, D-310–D-320; branch `phase13c-persona-lab`). The acceptance plan `PHASE13C_ACCEPTANCE_PLAN.md` awaits OT-14 |
| 14 | READY [IMPL] [LAB] (D-296): R-09, R-11, R-13 fixed (D-290–D-292); L14-1–L14-8 pass (OT-10 run 3 plus the L14-7 redo, D-294); the controller's `session_contained` refusal accepted on tests (D-295); A-02 resolved (OT-06) | Independent Safety Guard and firewall executor; prerequisite for live act-learn runs. Lab steps run through `scripts/phase14/lab_checks.py`; never use `nc -U` on the executor socket (AppArmor) |
| 15 v2 | READY [IMPL] [LAB] (OT-11, D-289); mechanics only, no learning claim | Live adaptive loop in the orchestrator (modes off/shadow/act-frozen/act-learn; RB-2 path removed), bounded worker queue, schema 3, agent read endpoints, request IDs, eviction, OpenAPI parity, action-request 2.0 (D-275–D-288; branch `phase15-v2-live-loop`) |
| 16 | READY [IMPL] [LAB] (D-361, D-363) for the ten-page version; redesigned 2026-12-11 into four screens (D-400 to D-402) [IMPL], verdict BLOCKED until the owner's look (OT-33); additions D-430 to D-435 [IMPL] on `dashboard-enhancements`, not deployed (OT-37): server-side sign-in (the only POST routes are `/login`, `/logout`, `/admin/password`; `DASHBOARD_STATE_DIR` needed, also in mock mode), session filters, Statistics and Techniques screens, three.js 3D from `node_modules` (never copied under `dashboard/`: the colour-literal guard) | Flask dashboard (D-356): Overview, Sessions, Session, Agent and How to read this over the AI Core read API, plain words for every code, Light/Dark/System themes, live refresh, PDF and STIX downloads through the API; mock mode `DASHBOARD_MOCK=1`; `docs/phases/PHASE16_REPORT.md` |
| 17 | READY [IMPL] [LAB] for `cdp-report-v2`; `cdp-report-v3` (story first, D-403) [IMPL], verdict BLOCKED until OT-33; (OT-29 live checks and OT-29b, D-376, D-377; D-365 to D-377; branch `phase17-reports`, not merged); the live run was in `shadow`, so no deception profile appears in a live report | Per-session STIX 2.1 (observed-data only, no indicator) and a PDF incident report (own standard-library TrueType writer, Salt Black Combat headings, Source Serif 4 text, tokens in `ai_core/reports/tokens.py`), lifecycle `pending/ready/failed` (schema 4), R-09 ordering with the idle-tick sweep, labelled `[LAB]`/`[SIM]`/`[IMPL]`; owner tasks OT-27 to OT-29b, `scripts/phase17/` |
| 18–20 | Specs only | Vertical slice, pre-registered comparative evaluation, handover. Not authorized for implementation |

Implementation order: 13 v2 ∥ 11 v2 ∥ 12 v2 → 15 v2 → 13C → owner live steps (rebuild Cowrie, Phase 14 verification, shadow → act-frozen → act-learn) → Phase 16 (done) → Phase 17 (READY, not merged) → Phases 18–20 when authorized.

Implemented history (still in the code until replaced):
- Phase 11 v1: `ai_core/observations/`, `ai_core/rl/`, D-095–D-110.
- Phase 12 v1: `ai_core/rl/intent_reward.py`, D-111–D-128.
- Phase 13: `controller/`, `cowrie/extension/` v2, D-129–D-135, D-171; lab READY `071a254`.
- Phase 13A: `ai_core/rl_training/`, `scripts/phase13a/`, bundle `artifacts/rl/cdp-policy-20261120-341d1da74285/` (assessment only).
- Phase 13B M1: `scripts/phase13b/`, opt-in additions in `ai_core/rl_training`.
- Audit remediation (D-168–D-192): live slice, read API, controller service, Safety Guard, firewall executor, egress drop, reports, dashboard, CI; report `docs/phases/AUDIT_REMEDIATION_REPORT.md`.

Nothing of the remediation has been deployed: only Cowrie (extension v1) runs on the VM.

## Environments and commands

There are two git-ignored virtualenvs, both Python 3.14. Run everything from the repo root: `tests/conftest.py` adds the root to `sys.path`, and there is no pytest config file.

- `.venv`: standard library plus pytest. It mirrors the `ai-core` image, which has no torch, so torch and real-model tests skip here.
- `.venv-ml`: CPU torch 2.14.0, transformers 5.16.1, numpy, scikit-learn, pyarrow and jsonschema. Real-model and schema tests run here. The pinned runtime versions are in `ai_core/requirements-classifier.txt`.

Test runs **must use the D-150 form**: TEST-reading tests excluded, data-boundary plugin loaded. A plain `pytest` run reads Phase 10 TEST-derived files and breaks the owner rule.

```bash
PYTHONPATH=scripts/phase13a ./.venv-ml/bin/python -m pytest -q -rs -p data_boundary_plugin -p no:cacheprovider $(grep -v '^#' scripts/phase13a/regression_exclusions.txt)
PYTHONPATH=scripts/phase13a .venv/bin/python -m pytest -q -rs -p data_boundary_plugin -p no:cacheprovider $(grep -v '^#' scripts/phase13a/regression_exclusions.txt)
python3 -m compileall -q ai_core controller safety_guard scripts tests   # no linter or type checker is configured
```

`/tmp` is a quota-limited tmpfs. For full `.venv-ml` runs set `TMPDIR` and `--basetemp` under `~/.cache/<dir>`, then remove that directory.

Ingestion CLI (Phase 7). Environment variables default to `data/cowrie/var/log/cowrie` and `data/app/db`:

```bash
COWRIE_LOG_DIR=data/cowrie/var/log/cowrie DATABASE_DIR=/tmp/db .venv/bin/python -m ai_core.ingest --replay   # or --follow
```

Evidence scripts (historical phases; they regenerate `docs/phases/evidence/*.json`):
- `scripts/phase8`, `scripts/phase9/rule_evidence.py` (exits 1 if the code's rules differ from the evidence).
- `scripts/phase10/run_eval.py`.
- `scripts/phase11/run_phase11.py`, `scripts/phase12/run_phase12.py`: Phase 11/12 v1; the Phase 11 log hash `fe6444a6…` is pinned by a test.
- `scripts/phase13/run_phase13.py` and the owner-run lab scripts `scripts/phase13/cowrie_lab_check.sh` and `cowrie_lab_test.py`.
- `scripts/phase13a/*` (frozen; `m6_test.py run` refuses a second test pass) and `scripts/phase13b/headroom.py`.
- `scripts/prefix_gt/cli.py`: annotation is NOT authorized.

The extension's `twisted.trial` tests run inside `docker compose build cowrie`. Running them locally needs the `cowrie==3.1.5` wheel (it includes Twisted) in a scratch venv; installing it is a download the owner must approve.

Docker: Cowrie runs; the `application` profile (ai-core, controller, safety-guard, dashboard) is built and started only by the owner (`sudo -E deploy/build.sh [--ml]`, see `docs/RUNBOOK.md` and `docs/OWNER_TASKS.md`). Compose refuses to start without `COWRIE_BIND_IP`/`DASHBOARD_BIND_IP` (D-176). Never touch `ens33`, the NAT adapter or the default route (owner rule).

## Architecture

Target loop (D-215–D-224; contracts `docs/RL_ADAPTIVE_AGENT.md`, `docs/DECEPTION_ACTIONS.md`):

```
Kali ─SSH─► Cowrie 3.1.5 + ext v3 ──JSONL (incl. cdp.deception.* events)──► ai-core
ai-core: LogFollower ─► normalize ─► sessions (SQLite) ─► [classifier/rules: intent features]
        ─► adaptive state (behaviour + active profile + last reaction) ─► Q-learner (ε-greedy over permitted actions)
        ─► controller (validate, permitted-action policy, switch limit, apply, read back) ─► extension: session profile
        ─► next decision point: reward from the telemetry window ─► Q update (act-learn) ─► checkpoint
safety-guard (independent follower, D-175) ─► guard-only disconnect + firewall executor; the agent can't reach it
```

Current data path through AI Core (retained):

```
Cowrie JSONL ─► normalizer/follower.py LogFollower ─► normalizer/normalizer.py normalize_line
            ─► sessions/manager.py apply_event + recompute_sessions ─► SQLite (persistence/db.py)
            ─► sessions.full_session (sessions/fullsession.py, rule "section0-v1")
            ─► classifier/router.py ClassifierRouter.classify(session_id, full_session, ClassificationMetadata.from_session(row))
                   ├─ classifier/loader.py SessionClassifier (Phase 8 DistilBERT, loaded once, lazily imported)
                   └─ classifier/rules.py RuleEngine (fallback)  ─► classifier/result.py ClassificationResult (schema v1.1)
```

**Ingestion (Phase 7).**
- The follower processes only complete lines; it polls every `FOLLOW_POLL_INTERVAL_S` (default 1.0 s), which bounds how quickly an action can take effect.
- One SQLite transaction per batch covers the event inserts, the session recompute, the dead-letter rows and the cursor advance, so a failure simply retries.
- A file generation is identified by a hash of its first line, which is what makes rotation safe.
- `event_uid` is `sha256("cdp-uid-v1"|log_file_id|offset|raw_line)`; `raw_fingerprint` is a separate content hash.
- Any `eventid` is stored, so `cdp.deception.*` events need no normalizer change.
- Session aggregates are always **recomputed from stored rows**, ordered by `(timestamp_us, file_seq, byte_offset_start)`. That is why replay, late events and restarts all converge on the same snapshot.
- Sessions are keyed only by Cowrie's `session`. They close on `cowrie.session.closed`, or by the inferred-timeout rule (D-168, 1500 s).
- The raw Cowrie log is the evidence source and is never modified. SQLite has exactly one writer.

**`full_session`** reproduces the training notebook's preprocessing exactly: Base64 decode, split on `;` and whitespace, keep only `[a-zA-Z0-9/=-.]`, drop everything after `=`, strip trailing digits, join with single spaces. It was verified against the dataset. Don't change it without re-running the parity checks, because the model contract depends on it.

**Model contract (Phase 8).**
- Multi-label sigmoid output, global threshold 0.5, `max_length=128` keeping the head of the text.
- Output label order is **alphabetical** (`LABELS` in `classifier/contract.py`), which differs from the D-010 listing. Always key scores by label name, never by position.
- The deployed checkpoint is `models/models/RESCUED_checkpoint.pth`, pinned with `MODEL_SHA256`. `models/` is git-ignored and must never be modified or deleted. Tests inject faults through a temporary `MODEL_DIR` of symlinks.

**ClassifierRouter (Phase 9).**
- It never raises.
- Invalid input returns `failed`/`invalid_input`. Input must be exactly `section0-v1` text, i.e. a fixed point of `clean_full_session`.
- A valid model output gives `ok`, or `uncertain` when no label reaches 0.5.
- Any genuine model failure (start-up load failure, tokenizer or forward error, timeout, busy, invalid output) goes to the rules, giving `degraded`, or `uncertain` when no rule matches.
- There are no retries and no reload method; recovery means restarting AI Core.
- Semantics that downstream code must preserve:
  - `Harmless` is an ordinary label and often co-occurs with attack labels. It doesn't mean "benign".
  - The fallback never emits `Harmless`.
  - `rule_score` values (1/0) are not probabilities.
  - A failed result carries no labels or scores.
- The result schema is `phase0_contracts/schemas/classification-result.schema.json` v1.1. The dataclass in `result.py` enforces the same invariants.
- Changing a rule means bumping its version, re-running `scripts/phase9/rule_evidence.py`, and updating `docs/CLASSIFICATION_RULES.md`. Tests check that the code, the evidence JSON and the catalogue agree.

**Prefix behaviour (Phase 10).**
- The model reads only the first 128 tokens, which is about the first 15 commands for most sessions. Re-classifying after that cannot change the result, and later commands are never seen.
- Short prefixes are usually labelled `Harmless`, which later disappears.
- Full-session labels are never ground truth for prefixes. The library enforces this (`GroundTruthError`).
- Consequence for the adaptive agent: early decisions rely on rule-based behaviour features; model labels refine the state once a usable classification exists.

**Live wiring (Phase 15 v2, D-275–D-277).** `python -m ai_core.service` (the ai-core image CMD) runs the follower. Its `on_commit` hook calls `ai_core.orchestrator.LivePipeline` v2 (D-072 classification for labels → `ai_core.adaptive` `TransitionTracker` → `ControllerWorker`, a bounded queue whose one thread does all controller I/O) and `ai_core.reports.ReportService` (Phase 17 code, not to be modified now; it reads `rl_decisions`, so reports list no v2 decisions, D-279). The follower's `on_tick` writes the controller's results back (single writer). `ai_core.api` serves `/api/v1` from read-only connections. Modes and table settings: `ORCHESTRATOR_MODE`, `ADAPTIVE_POLICY`, `ADAPTIVE_QTABLE`, `ADAPTIVE_QTABLE_SHA256`, `ADAPTIVE_CONFIG` (D-276); an act mode that cannot start runs as shadow. Tests that call `ai_core.service.build` must set `STATE_DIR` to a temp directory, or they write the repository's `data/app/state`. `python -m ai_core.ingest` is the Phase 7 ingestion-only command. `cowrie/` holds the project Cowrie image. `data/cowrie/etc/cowrie.cfg` is owned by the container user and edited only by the owner; it sets `auth_class = UserDB`, `idle_timeout = 180` and `interactive_timeout = 1200` (D-135: every SSH session ends at most 20 minutes after login).

## Constraints enforced by tests (read before adding code)

`tests/integration/test_replay_e2e.py` holds two repo-wide guard tests:
- **Banned words.** No `ai_core/**/*.py` may contain `subprocess`, `socket`, `pty`, `docker`, `iptables`, `nft`, `ufw`, `os.system` or `os.popen` as words. This includes docstring bodies; only lines that start with `#` or `"""` are skipped.
- **Classifier isolation.** Only `ai_core/classifier/` may import torch or transformers, and **no other `ai_core` module may import `ai_core.classifier`** except `ai_core/orchestrator/` (D-173). The orchestrator is also the only non-RL package allowed to import `ai_core.rl`/`ai_core.observations`, and it must never import `controller` or `ai_core.rl_training`. `ai_core/adaptive/` follows D-228 as amended by D-251: standard library plus `ai_core.{observations, rl.intent_reward, sessions, persistence}` only, never the classifier, `controller`, `ai_core.rl_training` or the orchestrator (`tests/unit/test_adaptive_boundaries.py`); it is exempt from the Phase 11 wiring guard. Any other exemption needs another dated decision.

Other constraints:
- **Controller package.** `controller/` imports only the standard library, `ai_core.rl`, `ai_core.observations` and, of `ai_core.adaptive`, only `actions` (the canonical `cdp-actions-v2` registry; `controller/actions_v2.py` is gone) and `state` (D-283, `test_phase13v2_scans.py`). It never imports the classifier; `ai_core` must never import it. Its source must contain none of the banned words above and no function named like `block|terminat|disconnect|kill|contain|firewall` (`tests/unit/test_controller_unit.py`). The extension may define exactly one such function, `_handle_guard_disconnect` (D-175, guard token only).
- **Safety Guard (D-175).** `safety_guard/` never imports the classifier, `ai_core.rl`, `ai_core.observations`, the orchestrator or `controller` (a test checks `sys.modules`, including `ai_core.adaptive` since D-251). Triggers come only from `deploy/safety/guard_triggers.json` (D-185; no defaults in code). The firewall executor (`deploy/firewall-executor/`) has fixed operations and refuses protected networks, including the VM-to-host NAT network.
- **No outbound network from any deception profile** (D-218): enforced in the extension and tested. The DOCKER-USER egress drop (D-177) is defence in depth, not the primary control.
- **Pins.** `tests/integration/test_controller_pipeline.py` pins the SHA-256 of the Phase 11/12 v1 files: they are frozen history; new work goes in new modules. `tests/unit/test_phase13b_preserves_13a.py` pins 13A behaviour. The Cowrie extension obeys the banned-word and forbidden-name scan, and its pins (`getCommand` source hash, 15-name egress deny set, and the v3 pins for every Cowrie internal it touches) must be updated with any Cowrie change; a mismatch disables the hook and the controller rejects every profile action.
- **D-150 byte-identity control.** `scripts/phase13a/regression.py` (historical 13A tool, unchanged) compares broad controlled paths against `1150b35`. D-227 re-scopes the control for new work to the paths the excluded tests read; apply that re-scope at the first code change, before touching `ai_core/`.
- **The default `ai-core` image is standard-library only,** with a read-only root filesystem, all capabilities dropped, and the user set to the non-root 1000:1000 (D-061, D-063): the router runs on the fallback there. `ai_core/Dockerfile.ml` (D-182, `AI_CORE_DOCKERFILE`) is the torch-enabled variant.
- **Fixtures are sanitized.** `tests/fixtures/cowrie/phase5_6_sanitized.jsonl` has passwords redacted, and a test checks that. Don't add raw Cowrie logs or credentials to fixtures. Decoy files (Phase 13 v2) contain only synthetic, clearly fake values.
- **Cowrie is pinned by digest** in `cowrie/Dockerfile` (`FROM cowrie/cowrie:3.1.5@sha256:797d45ca…`, D-060/D-129); `compose.yaml` builds the project image from it. Upgrading means changing the digest, updating the extension pins, re-capturing the fixtures and re-running the tests.
- **Decision rows read by tests:** `| D-085 `, `| D-089 ` and `| D-150 ` rows of `DECISIONS.md` are hash-checked or parsed. Never edit them, and never start a new row with those prefixes.
