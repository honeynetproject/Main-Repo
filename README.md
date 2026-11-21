# Autonomous Cyber Deception Platform

Research-only, isolated-lab cyber deception platform. A Cowrie SSH honeypot writes JSONL telemetry; AI Core turns it
into sessions, classifies each session's intent (DistilBERT, with a deterministic rule fallback), encodes a
144-state observation and picks one of nine deception actions; a controller applies the verified ones to the live
Cowrie session; an independent Safety Guard contains sessions that hit explicit hard rules; a Streamlit dashboard and
STIX 2.1 / PDF reports show the result. Everything runs inside one Ubuntu VM. **Never expose it to a real network.**

- How to deploy, operate and verify it: [`docs/RUNBOOK.md`](docs/RUNBOOK.md)
- Architecture: [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md); decisions: [`docs/DECISIONS.md`](docs/DECISIONS.md)
- Master reference: `docs/Autonomous_Cyber_Deception_Full_Implementation_Playbook.docx`
- Latest audit and its remediation: `audit/CDP_Project_Audit_Report_2026-11-19.pdf`,
  [`docs/phases/AUDIT_REMEDIATION_REPORT.md`](docs/phases/AUDIT_REMEDIATION_REPORT.md)

## Components

| Component | Code | Runs as |
|---|---|---|
| Cowrie 3.1.5 + CDP extension `cdp-cowrie-ext-v2` | `cowrie/` | `cowrie` container |
| Ingestion, sessions, `full_session` (Phase 7) | `ai_core/normalizer`, `ai_core/sessions`, `ai_core/persistence` | `ai-core` |
| ClassifierRouter + rules (Phases 8-9) | `ai_core/classifier` | `ai-core` (model only in the `Dockerfile.ml` image) |
| Observation Builder, Q-learning, reward (Phases 11-12) | `ai_core/observations`, `ai_core/rl` | `ai-core` (builder), offline (training) |
| Offline RL training (Phase 13A, complete: NOT READY, D-209) | `ai_core/rl_training`, `scripts/phase13a` | offline |
| Live pipeline: checkpoint -> classify -> state -> frozen policy -> controller | `ai_core/orchestrator`, `ai_core/service.py` | `ai-core` |
| Read API (`/api/v1`), reports (STIX 2.1 + PDF) | `ai_core/api`, `ai_core/reports` | `ai-core` |
| RL controller service (Phase 13) | `controller/` | `controller` |
| Safety Guard (Phase 14) | `safety_guard/` | `safety-guard` |
| Firewall executor (Phase 14) | `deploy/firewall-executor/` | systemd service on the VM |
| Dashboard (Phase 16) | `dashboard/` | `dashboard` |

## Version matrix (verified 2026-11-19)

| Item | Version / pin |
|---|---|
| Ubuntu VM Python (tests) | 3.14 (`.venv`: stdlib + pytest 9.2.0; `.venv-ml`: + CPU torch 2.14.0, transformers 5.16.1) |
| Cowrie | 3.1.5, `cowrie/cowrie:3.1.5@sha256:797d45ca…e3fe` (D-060/D-129); Twisted 26.10.0 |
| Python images | `python:3.14-slim-bookworm@sha256:3fe1a0b6…c32b` |
| Model | `RESCUED_checkpoint.pth`, SHA-256 `d2087f59…9bb9ee1`, distilbert-base-uncased, 7 labels, threshold 0.5, 128 tokens |
| Streamlit (dashboard image) | 1.66.1 |
| Docker Engine / Compose | 29.9.2 (Compose v2) |
| State encoding / actions | `cdp-state-v1` (144 states), `cdp-actions-v1` (9 actions; 0, 1, 2, 8 bound in Cowrie) |
| Live policy | `deploy/policy/rb2_policy_table.json` (RB-2, SHA-256 `9c773d77…d889`) |

## Tests

```bash
./.venv-ml/bin/python -m pytest -q -rs          # full suite incl. real-model tests
.venv/bin/python -m pytest -q -rs               # no-torch run
```

The Phase 13A regression form (owner rule D-150: never read Phase 10 TEST data) adds
`PYTHONPATH=scripts/phase13a … -p data_boundary_plugin $(grep -v '^#' scripts/phase13a/regression_exclusions.txt)`;
CI (`.github/workflows/ci.yml`) runs exactly that, plus the Cowrie extension's trial suites against Cowrie 3.1.5.
