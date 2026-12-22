"""D-422: the opt-in live fallback ruleset cdp-rules-v2 (ai_core/orchestrator/fallback_rules.py)."""
import json
from pathlib import Path

import pytest

from ai_core.classifier.rules import RULES, RuleEngine
from ai_core.orchestrator.fallback_rules import (R_PER_002_V2, RULES_V2, RULESET_V2, RuleEngineV2,
                                                 rules_factory_for)
from ai_core.sessions.fullsession import build_full_session

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE = ROOT / "docs/phases/evidence/hybrid_rule_evidence_v2.json"


def ids(engine, *commands):
    return {e.rule_id for e in engine.evaluate(build_full_session(list(commands)))}


def test_v2_differs_from_v1_only_in_r_per_002():
    v1 = {r.rule_id: r for r in RULES}
    v2 = {r.rule_id: r for r in RULES_V2}
    assert set(v1) == set(v2)
    assert [i for i in v1 if v1[i] != v2[i]] == ["R-PER-002"]
    assert (v1["R-PER-002"].version, v2["R-PER-002"].version) == (1, 2)


def test_version_names_the_v2_ruleset_and_differs_from_v1():
    v1, v2 = RuleEngine.default().version, RuleEngineV2().version
    assert v1.startswith("cdp-rules-v1@sha256:") and v2.startswith(f"{RULESET_V2}@sha256:") and v1[13:] != v2[13:]


@pytest.mark.parametrize("cmd", ["cat /root/.ssh/config", "ls -la ~/.ssh", "cd ~/.ssh", "ls /root/.ssh/"])
def test_reading_the_key_store_is_not_persistence_in_v2(cmd):
    assert "R-PER-002" in ids(RuleEngine.default(), cmd)          # the v1 false positive
    assert "R-PER-002" not in ids(RuleEngineV2(), cmd)


@pytest.mark.parametrize("cmd", ["rm -rf ~/.ssh", "rm -rf /root/.ssh/", "mkdir -p ~/.ssh", "mkdir .ssh",
                                 "chmod 700 ~/.ssh", "chmod -R go= ~/.ssh", "rm -rf .ssh && mkdir .ssh"])
def test_changing_the_key_store_is_still_persistence(cmd):
    assert "R-PER-002" in ids(RuleEngineV2(), cmd)


def test_writing_a_key_and_cron_listing_are_unchanged():
    key = "echo ssh-rsa AAA >> ~/.ssh/authorized_keys"
    assert "R-PER-003" in ids(RuleEngineV2(), key)
    assert "R-PER-001" in ids(RuleEngineV2(), "crontab -l")       # D-078: cron listing stays Persistence (suspicious)


def test_selection_defaults_to_v1():
    assert rules_factory_for({}) == RuleEngine.default
    assert rules_factory_for({"CLASSIFIER_RULESET": "cdp-rules-v1"}) == RuleEngine.default
    assert rules_factory_for({"CLASSIFIER_RULESET": "typo"}) == RuleEngine.default
    assert rules_factory_for({"CLASSIFIER_RULESET": "cdp-rules-v2"}) is RuleEngineV2


def test_code_matches_its_training_only_evidence():
    ev = json.loads(EVIDENCE.read_text())
    rule = ev["production_rule"]
    assert ev["ruleset"] == RuleEngineV2().version
    assert rule["patterns"] == list(R_PER_002_V2.patterns) and rule["version"] == R_PER_002_V2.version
    assert rule["passes_bar"] and rule["precision"] >= 0.95 and rule["support_distinct"] >= 50
    assert ev["source"]["only_training_rows"] is True and ev["source"]["val_or_test_rows"] == 0


def test_catalogue_documents_v2():
    doc = (ROOT / "docs/CLASSIFICATION_RULES.md").read_text()
    assert RuleEngineV2().version in doc and "| R-PER-002 | 2 |" in doc
