# Autonomous Cyber Deception Platform

A research-only adaptive SSH honeypot, built and tested in an isolated lab. A Cowrie honeypot records what each
attacker does. AI Core turns that telemetry into sessions, classifies the attacker's intent (DistilBERT, with a
deterministic rule fallback) and builds a state for a reinforcement-learning agent. The agent picks a deception
profile for that session, a controller validates the choice and applies it through a Cowrie extension, and Cowrie's
answers to that attacker change. An independent Safety Guard handles containment; the agent can't reach it.

**Isolated lab only.** Everything runs inside one Ubuntu VM, with a Kali VM as the attacker. Never expose it to a
real network.

## Status (2026-12-11)

The agent is deployed **frozen**: it decides, but it doesn't learn while running (D-382).

Claims are labelled by their evidence (D-226): **[IMPL]** implemented and unit-tested, **[SIM]** shown in the persona
simulator, **[LAB]** verified against the real Cowrie in the lab.

- **Result [LAB] (D-380).** The Monte-Carlo agent v2 (`cdp-adaptive-agent-v2`) was trained in the Phase 13C persona
  simulator. Its pinned table (`ec736076…`) was then run live, frozen, on 140 paired held-out personas per comparison.
  It was non-inferior to the expert rule `cdp-rule-v2` (+0.270, 90 % CI [+0.157, +0.378], margin 0.3) and better
  than Random (+2.198) and Static-A (+1.623). Verdict: ACCEPT.
- **Not claimed.**
  - Online learning. The `act-learn` mode stays in the code, unused. The 13C live training run (1,500 sessions) didn't
    measurably improve on its warm start (`docs/phases/PHASE13C_REPORT.md` §13.6).
  - Effect on real attackers. All attackers were project personas driven from the Kali VM.

| Phase | Content | Verdict |
|---|---|---|
| 0–7 | Lab, Docker, Cowrie, controlled sessions; ingestion and sessions | Done |
| 8 | DistilBERT model contract and CPU loader | READY |
| 9 | ClassifierRouter and rule fallback | READY |
| 10 | Prefix evaluation: how early in a session the classifier is usable | READY |
| 11 v2, v3 | Adaptive observation `cdp-adaptive-state-v1`; Monte-Carlo agent v2 | READY [SIM]; READY [LAB] (D-380) |
| 12 v2 | Outcome reward `cdp-adaptive-reward-v2`, frozen (D-319) | READY [SIM] |
| 13 v2 | Cowrie extension v3: eight deception profiles, no outbound network | READY [LAB] |
| 13C | Persona lab, simulator, live training campaign | READY [SIM] [LAB] |
| 14 | Safety Guard and firewall executor | READY [IMPL] [LAB] |
| 15 v2 | Live adaptive loop, modes `off` / `shadow` / `act-frozen` / `act-learn` | READY [IMPL] [LAB], mechanics only |
| 16 | Flask dashboard, read-only | READY [IMPL] [LAB] |
| 17 | STIX 2.1 and PDF incident reports | READY [IMPL] [LAB] |
| 18–20 | Vertical slice, comparative evaluation, handover | Specifications only, not implemented |
| 11–13 v1, 13A, 13B | The earlier design (offline 144-state agent, RB-2 table) | History; 13A NOT READY, 13B closed NOT READY |

Each phase has a specification and a report in [`docs/phases/`](docs/phases/). Every decision is in
[`docs/DECISIONS.md`](docs/DECISIONS.md) under its `D-xxx` number.

## Repository layout

| Path | Contents |
|---|---|
| `ai_core/` | AI Core: ingestion (`normalizer`, `sessions`, `persistence`), `classifier`, the agent (`adaptive`), the live loop (`orchestrator`, `service.py`), the read API (`api`), incident reports (`reports`). `observations`, `rl` and `rl_training` are the earlier design, kept as history |
| `controller/` | Controller service: validates deception actions and applies them to Cowrie |
| `cowrie/` | Project Cowrie image (3.1.5, pinned by digest) and the deception extension |
| `safety_guard/` | Independent Safety Guard |
| `dashboard/` | Flask dashboard over the AI Core read API |
| `deploy/` | Build script, firewall executor, egress drop, frozen policy and guard triggers |
| `phase0_contracts/` | JSON schemas for the data exchanged between components |
| `scripts/` | Evaluation, training, simulator and lab-check tools, one folder per phase |
| `tests/` | Unit and integration tests |
| `docs/` | Architecture, contracts, decisions, phase specifications and reports; `docs/phases/evidence/` holds the measured results |
| `artifacts/rl/` | Trained agent bundles: the agent v2 bundle and earlier ones |
| `data/` | Cowrie configuration and the Phase 10 ground-truth annotations. Runtime data is not tracked |
| `audit/` | External audit reports (2026-11-19) |

### Not in the repository

These are git-ignored. Ask the owner for them separately.

- `models/`: the DistilBERT checkpoint `RESCUED_checkpoint.pth` (SHA-256 in [`docs/MODEL_CONTRACT.md`](docs/MODEL_CONTRACT.md)),
  the datasets and the training notebooks, about 3.5 GB. Compose mounts the folder read-only. Without it the
  classifier runs on the rule fallback and the real-model tests skip.
- `data/app/` (live database and agent state), `data/cowrie/var/` (raw Cowrie logs) and `reports/` (run outputs).
- `.env` (secrets). Start from [`.env.example`](.env.example).

The live-confirmed agent table can be rebuilt byte for byte from the repository. Checked on 2026-12-11, this writes a
`qtable.json` with SHA-256 `ec736076c59fee14…`:

```bash
python3 scripts/adaptive_v2/warmstart.py --bundle artifacts/rl/cdp-adaptive-bundle-v2-20261126-5c786a8782b9 --out <empty directory>
```

## Running the tests

You need Python 3.14. The tests use two virtual environments, both git-ignored, and the pins below match
[`.github/workflows/ci.yml`](.github/workflows/ci.yml):

- `.venv` mirrors the standard-library `ai-core` image: `pip install pytest==9.2.0`. Torch, real-model and schema
  tests skip here.
- `.venv-ml` adds CPU torch and the classifier stack: `torch==2.14.0` (from `https://download.pytorch.org/whl/cpu`),
  `transformers==5.16.1`, `tokenizers==0.23.2`, `safetensors==0.8.0`, `numpy==2.5.2`, `scikit-learn==1.9.0`,
  `pyarrow==26.0.1`, `jsonschema==4.25.1`, `PyYAML==6.0.3`, `pytest==9.2.0`.

Run from the repository root, always in this form. It excludes the tests that read Phase 10 TEST data and loads a
plugin that blocks such reads (D-150); a plain `pytest` run would break that rule.

```bash
PYTHONPATH=scripts/phase13a .venv/bin/python -m pytest -q -rs -p data_boundary_plugin -p no:cacheprovider $(grep -v '^#' scripts/phase13a/regression_exclusions.txt)
```

For the full run, use `.venv-ml/bin/python` in the same command. The Cowrie extension's own `twisted.trial` suites run
during `docker compose build cowrie`, and in CI.

Working from a source archive rather than a git clone? Make it a repository first. Two Phase 13A tests record the
current commit (`git rev-parse HEAD`) and fail without one:

```bash
git init -q && git add -A && git -c user.name=handover -c user.email=handover@localhost commit -qm "handover snapshot"
```

## Deploying in the lab

[`docs/RUNBOOK.md`](docs/RUNBOOK.md) is the full procedure: isolation checks, secrets, the firewall executor, the
build, the agent's modes and verification. [`docs/OWNER_TASKS.md`](docs/OWNER_TASKS.md) has step-by-step guides for
every task that needs root or the Kali VM. In short, with `.env` filled in (Compose refuses to start without
`COWRIE_BIND_IP` and `DASHBOARD_BIND_IP`):

```bash
mkdir -p data/app/state/safety_guard
sudo -E deploy/build.sh            # --ml builds the DistilBERT image
sudo docker compose up -d cowrie
sudo docker compose --profile application up -d
```

To look at the dashboard without the lab, run `DASHBOARD_MOCK=1 python -m flask --app dashboard.app:create_app run`.
It serves recorded [SIM] fixtures and needs `dashboard/requirements.txt` installed.

## Pinned versions

| Item | Pin |
|---|---|
| Python | 3.14; images `python:3.14-slim-bookworm@sha256:3fe1a0b6…c32b` |
| Cowrie | `cowrie/cowrie:3.1.5@sha256:797d45ca…e3fe` (D-060, D-129) |
| Classifier model | `RESCUED_checkpoint.pth`, distilbert-base-uncased, 7 labels, threshold 0.5, 128 tokens |
| Torch stack | `ai_core/requirements-classifier.txt` |
| Dashboard | Flask 3.1.3, waitress 3.0.2 (`dashboard/requirements.txt`) |
| Agent | `cdp-adaptive-agent-v2`, state `cdp-adaptive-state-v1`, actions `cdp-actions-v2`, reward `cdp-adaptive-reward-v2` |

## Further reading

- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) and [`docs/PROJECT_CONTEXT.md`](docs/PROJECT_CONTEXT.md): how the parts fit together.
- [`docs/RL_ADAPTIVE_AGENT.md`](docs/RL_ADAPTIVE_AGENT.md) and [`docs/DECEPTION_ACTIONS.md`](docs/DECEPTION_ACTIONS.md): the agent and the deception profiles.
- [`docs/phases/PHASE11_V3_REPORT.md`](docs/phases/PHASE11_V3_REPORT.md): agent v2, from training to the live confirmation.
- [`docs/RECONSTRUCTION_PLAN.md`](docs/RECONSTRUCTION_PLAN.md): why the project changed design on 2026-11-21.
- `docs/Autonomous_Cyber_Deception_Full_Implementation_Playbook.docx`: the master reference (v2.0).
- [`CLAUDE.md`](CLAUDE.md): working notes for the AI coding assistant used on this project, with the code-level constraints that the tests enforce.
