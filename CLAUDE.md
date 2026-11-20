# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

This is a research-only, isolated-lab cyber deception platform. A Cowrie SSH honeypot writes JSONL telemetry. AI Core turns that telemetry into sessions and classifies each session's intent, using a trained DistilBERT model with a deterministic rule fallback. Later phases add an RL agent (tabular Q-learning, 144 states, 9 actions), a Controller with a Safety Guard, and a Streamlit dashboard. Everything runs inside one Ubuntu VM.

Work is delivered **phase by phase**. The governing documents, in order of authority:
- `docs/Autonomous_Cyber_Deception_Full_Implementation_Playbook.docx` — the master reference. It is a .docx; extract the text to read it.
- `docs/PROJECT_CONTEXT.md`, `docs/ARCHITECTURE.md`.
- `docs/DECISIONS.md` — the decision register (`D-0xx` IDs).
- `docs/phases/PHASEn_SPECIFICATION.md` with its matching `PHASEn_REPORT.md`.
- Contracts: `docs/MODEL_CONTRACT.md` (Phase 8), `docs/CLASSIFIER_ROUTER.md` and `docs/CLASSIFICATION_RULES.md` (Phase 9).

Each phase spec requires three things:
1. Audit first, and present a plan before modifying any files.
2. Keep strictly to the phase's scope.
3. Finish with a verification report ending in exactly one of READY / NOT READY / BLOCKED, backed by tests that were actually run.

If the playbook, a spec, `DECISIONS.md` and the code disagree, record the conflict and ask; don't silently pick one. Changing an approved decision needs a dated entry in `DECISIONS.md` (format in its §9). Implemented so far: Phase 7 (ingestion and sessions), Phase 8 (model contract and loader), Phase 9 (ClassifierRouter and fallback), Phase 10 (offline prefix-policy evaluation; checkpoint policy provisional, D-072), Phase 11 (Observation Builder, 144-state encoder, nine-action registry, tabular Q-learning, Q-table persistence, offline simulator; offline only, D-095–D-110, contract `docs/RL_OBSERVATION_QLEARNING.md`), Phase 12 (intent-aware reward `cdp-reward-v1` with seven logged components, used only in the offline simulator; provisional values, IoC inactive, scripted safety trigger; D-111–D-128, contract `docs/REWARD_FUNCTION.md`), Phase 13 (RL Controller library in `controller/`: validation, idempotency, allowlist, per-session active profile, audit records, `ExecutingControllerPort`, reward bridge; second pass adds the Cowrie extension `cowrie/extension/` (project image, D-129–D-134; `SAFE_BASELINE`, `PROFILE_A`, `PROFILE_G` bound through `controller/cowrie_http_adapter.py`; B–F unsupported; Cowrie session timeouts D-135; contracts `docs/CONTROLLER_ACTION_EXECUTION.md`, `docs/COWRIE_EXTENSION.md`). The owner-run VM/Kali lab tests passed on 2026-11-17 and the Phase 13 report's decision is READY; committed as `071a254`). Phase 13A (offline RL training, D-136–D-208) is complete with verdict **NOT READY** (AC-2b, AC-6, AC-7, AC-13; report `docs/phases/PHASE13A_REPORT.md`, contract `docs/RL_TRAINING.md`): the learned policy ties RB-2 on the sealed, now used, test set and 3 of 10 seeds expose egress in one RISKY state. The bundle `artifacts/rl/cdp-policy-20261120-341d1da74285/` is for assessment only (not approved for deployment, not wired live). Phase 13A commands: `scripts/phase13a/{m5_final,m6_learners,m6_test,m7_bundle,e2_replay,regression}.py` and `run_phase13a.py`; `m6_test.py run` refuses a second test pass.

**Audit remediation (2026-11-19, D-168–D-185, branch `audit-remediation-2026-11-19`; all phases paused by the owner).** It closed the findings of `audit/CDP_Project_Audit_Report_2026-11-19.pdf` (report: `docs/phases/AUDIT_REMEDIATION_REPORT.md`): ingestion fixes and schema v2 (oversize lines, long first lines, config clamping, inferred-timeout closure 1500 s, downloads, incremental `full_session`, DB 0600 + redaction), router deadline under concurrency, controller read-back uncertainty and durable store, SAFE_BASELINE class-based deny (`cdp-cowrie-ext-v2`), the live pipeline (`ai_core/orchestrator`, `ai_core/service.py`, modes off/shadow/act, D-072 checkpoint activated, frozen RB-2 policy masked to verified actions), the AI Core read API, the controller service, the Safety Guard (`safety_guard/`, own container) with the firewall executor (`deploy/firewall-executor/`) and the extension's guard-only disconnect route, STIX 2.1/PDF reports, the Streamlit dashboard, the torch-enabled `ai_core/Dockerfile.ml`, compose hardening, the Cowrie egress drop (`deploy/egress/`), CI, a non-TEST real-model regression fixture, README and `docs/RUNBOOK.md`. Nothing live was rebuilt or restarted: Docker and the firewall need the owner's sudo.

## Environments and commands

There are two git-ignored virtualenvs, both Python 3.14. Run everything from the repo root: `tests/conftest.py` adds the root to `sys.path`, and there is no pytest config file.

- `.venv`: standard library plus pytest. It mirrors the `ai-core` image, which has no torch, so torch and real-model tests skip here.
- `.venv-ml`: CPU torch 2.14.0, transformers 5.16.1, numpy, scikit-learn, pyarrow and jsonschema. Real-model and schema tests run here. The pinned runtime versions are in `ai_core/requirements-classifier.txt`.

```bash
./.venv-ml/bin/python -m pytest -q -rs          # full suite incl. real-artifact tests (~1 min)
.venv/bin/python -m pytest -q -rs               # no-torch run; torch/jsonschema tests skip with a reason
./.venv-ml/bin/python -m pytest -q tests/unit/test_router_unit.py::test_valid_harmless_is_a_normal_model_result_and_does_not_invoke_rules
./.venv-ml/bin/python -m pytest -q tests/integration/test_router_real.py -s   # -s shows printed evidence (parity, latency)
python3 -m compileall -q ai_core scripts tests  # no linter or type checker is configured
```

The real-artifact tests (`tests/integration/test_classifier_real.py`, `test_router_real.py`) **skip when `models/models/` is absent**. A skip is not a pass.

Ingestion CLI (Phase 7). Environment variables default to `data/cowrie/var/log/cowrie` and `data/app/db`:

```bash
COWRIE_LOG_DIR=data/cowrie/var/log/cowrie DATABASE_DIR=/tmp/db .venv/bin/python -m ai_core.ingest --replay   # or --follow
```

Evidence scripts regenerate the JSON in `docs/phases/evidence/`. They need the datasets under `models/data/` and must run with `.venv-ml`:
- `scripts/phase8/{build_reference,parity_report,benchmark}.py`
- `scripts/phase9/rule_evidence.py` — exits 1 if the rules in the code differ from the evidence.
- `scripts/phase9/router_benchmark.py`
- `scripts/phase10/run_eval.py {infer --split val|test, lab, latency, summarize}` — Phase 10 prefix evaluation (about 25 min per split). Per-prefix records go to the git-ignored `reports/phase10/`; aggregates go to `docs/phases/evidence/phase10_*.json`.
- `scripts/phase11/run_phase11.py {states, simulate, replay [--router auto|rules], bench, all}` — Phase 11 evidence; needs no dataset and runs in either venv (`replay --router auto` uses the real model only under `.venv-ml`). Logs and the evidence Q-table go to the git-ignored `reports/phase11/`; aggregates go to `docs/phases/evidence/phase11_*.json`.
- `scripts/phase12/run_phase12.py {components, experiment, determinism, all}` — Phase 12 reward evidence (D-127 configurations × 5 seeds, about 5 min for `all`); needs no dataset and runs in either venv. Logs go to the git-ignored `reports/phase12/`; aggregates go to `docs/phases/evidence/phase12_*.json`. `run_simulation` refuses the project reward unless `allow_project_reward=True`, and its default path must keep the Phase 11 log hash `fe6444a6…` (a test checks it).
- `scripts/phase13/run_phase13.py {audit, lifecycle, production, all}` — Phase 13 evidence (Cowrie 3.1.5 mechanism audit, controller lifecycle examples with an in-memory adapter double, the default `RLController()` configuration without an adapter); seconds, either venv, touches nothing live. Output `docs/phases/evidence/phase13_*.json`. `scripts/phase13/cowrie_lab_check.sh` (read-only, sudo) and `scripts/phase13/cowrie_lab_test.py` (`kali`, `vm-network`, `sessions`, `liveness`, `restart`, `import-kali`) are the owner-run lab tests; they write raw output to `reports/phase13/` and pass/fail to `docs/phases/evidence/phase13_cowrie_lab.json`. Template checks ignore only the set/reset-mode sequences Cowrie's shell writes (`ESC[4l`); B6 (`wget &`) is judged from exact JSONL events (rejection in S1, none in S2; not evidence of any download). The script's tests are `tests/unit/test_cowrie_lab_script.py`. The extension's `twisted.trial` tests run inside `docker compose build cowrie`; locally they need Twisted 26.10.0 (`python -m twisted.trial cdpcontrol_trial cdpcontrol_hook_trial` from `cowrie/extension/`).
- `scripts/prefix_gt/cli.py {prepare, validate-prep, guideline-evidence}` — prefix ground-truth annotation set in `data/annotations/phase10_prefix_ground_truth/` (60 val + 60 TEST, D-074–D-078). Raw commands go only to its git-ignored `private/`; `validate-prep` re-derives everything from the dataset (exit 1 on failure). Guideline v1.0 and the sampling report are approved (`gt.GUIDELINE_APPROVAL` pins their SHA-256; validate-prep fails if they change). Annotation is NOT authorized: no pass may start and `assemble` refuses until the owner separately says so (`gt.ANNOTATION_AUTHORIZED`).

Docker. Cowrie runs; the `application` profile (ai-core, controller, safety-guard, dashboard) is built and started by the owner per `docs/RUNBOOK.md` (`sudo -E deploy/build.sh [--ml]` stamps `CDP_EXTENSION_COMMIT` and keeps the build log). Compose refuses to start without `COWRIE_BIND_IP`/`DASHBOARD_BIND_IP` (D-176).

```bash
sudo docker compose config -q
sudo docker compose build cowrie          # project image; runs the extension's trial tests in the build
sudo docker compose up -d cowrie
sudo docker compose --profile application build ai-core
```

## Architecture (data path through AI Core)

```
Cowrie JSONL ─► normalizer/follower.py LogFollower ─► normalizer/normalizer.py normalize_line
            ─► sessions/manager.py apply_event + recompute_sessions ─► SQLite (persistence/db.py)
            ─► sessions.full_session (sessions/fullsession.py, rule "section0-v1")
            ─► classifier/router.py ClassifierRouter.classify(session_id, full_session, ClassificationMetadata.from_session(row))
                   ├─ classifier/loader.py SessionClassifier (Phase 8 DistilBERT, loaded once, lazily imported)
                   └─ classifier/rules.py RuleEngine (fallback)  ─► classifier/result.py ClassificationResult (schema v1.1)
```

**Ingestion (Phase 7).**
- The follower processes only complete lines.
- One SQLite transaction per batch covers the event inserts, the session recompute, the dead-letter rows and the cursor advance, so a failure simply retries.
- A file generation is identified by a hash of its first line, which is what makes rotation safe.
- `event_uid` is `sha256("cdp-uid-v1"|log_file_id|offset|raw_line)`; `raw_fingerprint` is a separate content hash.
- Session aggregates are always **recomputed from stored rows**, ordered by `(timestamp_us, file_seq, byte_offset_start)`. That is why replay, late events and restarts all converge on the same snapshot.
- Sessions are keyed only by Cowrie's `session`. They close only on `cowrie.session.closed`; there is no inactivity timeout.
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

**Live wiring (audit remediation, D-173).** `python -m ai_core.service` (the ai-core image CMD) runs the follower; its `on_commit` hook calls `ai_core.orchestrator.LivePipeline` (checkpoint -> router -> builder -> `LivePolicy` -> `ControllerClient`) and `ai_core.reports.ReportService`, and `ai_core.api` serves `/api/v1` from read-only connections. `python -m ai_core.ingest` is still the Phase 7 ingestion-only command. The historical notes below describe the state before the remediation.

**Not wired yet (before 2026-11-19).**
- `ai_core.ingest` doesn't call the router. Phase 10 evaluated when to classify, but the policy is provisional and not activated (D-072). Phase 11 (`ai_core/observations/`, `ai_core/rl/`) is offline too: nothing else in `ai_core` calls it, it reads the router result as its v1.1 dict (never importing the classifier), its controller port only records `requested`, and the Phase 12 reward (`ai_core/rl/intent_reward.py`) runs only inside the offline simulator. The Phase 13 controller (`controller/`) is a library too: nothing in `ai_core` imports it, it is not wired into ingestion, there is no REST service or image, and its only adapter verifies no profile.
- `dashboard/` and `deploy/` are empty placeholders; `controller/` holds the Phase 13 library only (no service image). `cowrie/` holds the project Cowrie image (Dockerfile, extension, image-level config); `data/cowrie/etc/cowrie.cfg` is owned by the container user and is edited only by the owner on the host; it sets `auth_class = UserDB`, `idle_timeout = 180` and `interactive_timeout = 1200` (D-135: in Cowrie 3.1.5 `interactive_timeout` is a hard limit on SSH connection age, so every session ends at most 20 minutes after login).
- There is no predictions table.

## Constraints enforced by tests (read before adding code)

`tests/integration/test_replay_e2e.py` holds two repo-wide guard tests:
- **Banned words.** No `ai_core/**/*.py` may contain `subprocess`, `socket`, `pty`, `docker`, `iptables`, `nft`, `ufw`, `os.system` or `os.popen` as words. This includes docstring bodies; only lines that start with `#` or `"""` are skipped.
- **Classifier isolation.** Only `ai_core/classifier/` may import torch or transformers, and **no other `ai_core` module may import `ai_core.classifier`** except `ai_core/orchestrator/` (the one deliberate exemption, D-173; it also is the only non-RL package allowed to import `ai_core.rl`/`ai_core.observations`, and it must never import `controller` or `ai_core.rl_training`). Any further exemption needs another dated decision.

Other constraints:
- **Controller package (Phase 13).** `controller/` is standard library only (`sys.stdlib_module_names`) and imports `ai_core.rl` and `ai_core.observations`, never the classifier; `ai_core` must never import it. Its source must contain none of the banned words above and no function named like `block|terminat|disconnect|kill|contain|firewall` (`tests/unit/test_controller_unit.py`). The extension may define exactly one such function, `_handle_guard_disconnect` (D-175, guard token only).
- **Safety Guard (Phase 14, D-175).** `safety_guard/` never imports the classifier, `ai_core.rl`, `ai_core.observations`, the orchestrator or `controller` (a test checks `sys.modules`); triggers come only from `deploy/safety/guard_triggers.json` (D-185; no defaults in code). The firewall executor (`deploy/firewall-executor/`) has fixed operations and refuses protected networks, including the VM-to-host NAT network. `tests/integration/test_controller_pipeline.py` pins the SHA-256 of every Phase 11/12 reward, agent, simulator and test file: changing one of them is a deliberate revision. The Cowrie extension (`cowrie/extension/`) obeys the same banned-word and forbidden-name scan, and its pins (`getCommand` source hash, 15-name egress deny set) must be updated with any Cowrie change; a mismatch disables the hook and the controller rejects every profile action.
- **The default `ai-core` image is standard-library only,** with a read-only root filesystem, all capabilities dropped, and the user set to the non-root 1000:1000 (D-061, D-063): the router runs on the fallback there. `ai_core/Dockerfile.ml` (D-182, `AI_CORE_DOCKERFILE`) is the torch-enabled variant with offline transformers, caches in `/tmp`, `MODEL_SHA256` and a 1.5 GiB limit.
- **Fixtures are sanitized.** `tests/fixtures/cowrie/phase5_6_sanitized.jsonl` has passwords redacted, and a test checks that. Don't add raw Cowrie logs or credentials to fixtures.
- **Cowrie is pinned by digest** in `cowrie/Dockerfile` (`FROM cowrie/cowrie:3.1.5@sha256:797d45ca…`, D-060/D-129); `compose.yaml` builds the project image from it. Upgrading means changing the digest, updating the extension pins, re-capturing the fixtures and re-running the tests.
