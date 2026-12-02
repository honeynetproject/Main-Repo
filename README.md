# Autonomous Cyber Deception Platform

Research-only, isolated-lab cyber deception platform: an **RL-driven adaptive honeypot** (D-211). A tabular Q-learning
agent observes each attacker's behaviour in a Cowrie SSH honeypot, the deception currently applied to that session
and the attacker's reaction to it. It selects a deception action, and a controller validates the action and applies
it to that session through a Cowrie extension, so the honeypot's responses change. The attacker's next moves become
the agent's reward, and the agent learns online. An independent Safety Guard handles containment; the agent can't
touch it. Everything runs inside one Ubuntu VM. **Never expose it to a real network.**

> **Status (2026-11-21):** the project was reconstructed around this objective (D-211–D-232). The code still
> implements the previous design until the v2 phases land. Today that means a frozen RB-2 rule table decides live
> (never deployed), Cowrie supports three near-identical profiles, and Q-learning exists only offline (Phase 13A:
> NOT READY; 13B: closed NOT READY). Plan and status: [`docs/RECONSTRUCTION_PLAN.md`](docs/RECONSTRUCTION_PLAN.md).
> Owner-run steps: [`docs/OWNER_TASKS.md`](docs/OWNER_TASKS.md).

- Plan, phase map and dependencies: [`docs/RECONSTRUCTION_PLAN.md`](docs/RECONSTRUCTION_PLAN.md)
- Architecture: [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md); decisions: [`docs/DECISIONS.md`](docs/DECISIONS.md)
- Contracts: [`docs/RL_ADAPTIVE_AGENT.md`](docs/RL_ADAPTIVE_AGENT.md), [`docs/DECEPTION_ACTIONS.md`](docs/DECEPTION_ACTIONS.md)
- Master reference: `docs/Autonomous_Cyber_Deception_Full_Implementation_Playbook.docx` (v2.0)
- How to deploy and operate the current code: [`docs/RUNBOOK.md`](docs/RUNBOOK.md)
- Audits: `audit/` (external records); remediation: [`docs/phases/AUDIT_REMEDIATION_REPORT.md`](docs/phases/AUDIT_REMEDIATION_REPORT.md)

## Components

| Component | Code | Runs as | State |
|---|---|---|---|
| Cowrie 3.1.5 + CDP extension | `cowrie/` | `cowrie` container | v2 implemented (3 profiles); v3 (8 deception profiles, no egress) is Phase 13 v2 |
| Ingestion, sessions, `full_session` (Phase 7) | `ai_core/normalizer`, `ai_core/sessions`, `ai_core/persistence` | `ai-core` | Retained |
| ClassifierRouter + rules (Phases 8–9) | `ai_core/classifier` | `ai-core` (model only in the `Dockerfile.ml` image) | Retained; an input to the agent's observation |
| Adaptive agent: observation, reward, online Q-learning | `ai_core/adaptive` (planned) | `ai-core` | Phases 11 v2 and 12 v2 |
| Live loop (decision points → agent → controller) | `ai_core/orchestrator`, `ai_core/service.py` | `ai-core` | Today: frozen RB-2 (superseded); Phase 15 v2 |
| Personas, simulator, training | planned (Phase 13C) | lab and offline | Phase 13C |
| v1 observation, Q-learning, reward; 13A training | `ai_core/observations`, `ai_core/rl`, `ai_core/rl_training`, `scripts/phase13a` | offline | Historical, frozen |
| Read API (`/api/v1`) | `ai_core/api` | `ai-core` | Retained; agent endpoints in Phase 15 v2 |
| Controller service | `controller/` | `controller` | Retained; bindings v2 and permitted-action policy in Phase 13 v2 |
| Safety Guard, firewall executor (Phase 14) | `safety_guard/`, `deploy/firewall-executor/` | `safety-guard`, systemd | Retained; live verification pending |
| Reports, dashboard (Phases 17, 16) | `ai_core/reports`, `dashboard/` | `ai-core`, `dashboard` | Code frozen until the owner authorizes Phases 16–20 |

## Version matrix (verified 2026-11-19; target versions from the reconstruction in brackets)

| Item | Version / pin |
|---|---|
| Ubuntu VM Python (tests) | 3.14 (`.venv`: stdlib + pytest 9.2.0; `.venv-ml`: + CPU torch 2.14.0, transformers 5.16.1) |
| Cowrie | 3.1.5, `cowrie/cowrie:3.1.5@sha256:797d45ca…e3fe` (D-060/D-129); Twisted 26.10.0 |
| Python images | `python:3.14-slim-bookworm@sha256:3fe1a0b6…c32b` |
| Model | `RESCUED_checkpoint.pth`, SHA-256 `d2087f59…9bb9ee1`, distilbert-base-uncased, 7 labels, threshold 0.5, 128 tokens |
| Flask, waitress (dashboard image) | 3.1.3, 3.0.2 |
| Docker Engine / Compose | 29.9.2 (Compose v2) |
| State / actions | `cdp-state-v1`, `cdp-actions-v1` (current code) [→ `cdp-adaptive-state-v1`, `cdp-actions-v2`] |
| Live policy | RB-2 table `9c773d77…d889` (current code, superseded) [→ `cdp-adaptive-agent-v1`] |

## Tests

Every test run uses the D-150 form (owner rule: never read Phase 10 TEST data):

```bash
PYTHONPATH=scripts/phase13a ./.venv-ml/bin/python -m pytest -q -rs -p data_boundary_plugin -p no:cacheprovider $(grep -v '^#' scripts/phase13a/regression_exclusions.txt)
```

CI (`.github/workflows/ci.yml`) runs exactly that, plus the Cowrie extension's trial suites against Cowrie 3.1.5.
