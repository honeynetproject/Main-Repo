"""The live fallback ruleset ``cdp-rules-v2`` (hybrid classification plan, D-422). Standard library only.

``cdp-rules-v2`` is ``cdp-rules-v1`` (``ai_core.classifier.rules.RULES``) with exactly one rule changed:

* **R-PER-002 version 2.** v1 matched any ``.ssh`` substring, so reading the key store (``cat /root/.ssh/config``,
  ``ls -la ~/.ssh``) counted as Persistence. Guideline v1.1 section 5 says inspecting is not establishing persistence;
  only changing the key store is (PER-02 delete or write, PER-03 create or chmod). v2 matches those change forms only.
  Writing a key is still caught by R-PER-003 (``authorizedkeys``). Evidence:
  ``docs/phases/evidence/hybrid_rule_evidence_v2.json`` (training rows only, ``scripts/hybrid/rule_evidence_v2.py``).

R-PER-001 (``crontab``) is unchanged on purpose: the owner's D-078 makes a cron listing Persistence "suspicious", and
the prefix model learned the same convention.

The ruleset lives here and not in ``ai_core/classifier/`` because D-227 keeps that package byte-identical to the v2
base, and the pinned 13C simulator (``scripts/phase13c/sim.py``) builds its router from ``RuleEngine.default`` (v1);
both stay untouched. The live service chooses the ruleset with ``CLASSIFIER_RULESET`` (default v1, so nothing changes
until the owner opts in).
"""
from __future__ import annotations

from typing import Callable, Mapping

from ai_core.classifier.rules import RULES, Rule, RuleEngine

RULESET_V1, RULESET_V2 = "cdp-rules-v1", "cdp-rules-v2"
RULESETS = (RULESET_V1, RULESET_V2)

_SSH_PATHS = (".ssh", "/.ssh", "/root/.ssh", ".ssh/", "/.ssh/", "/root/.ssh/")
_SSH_CHANGES = ("rm -rf", "rm -fr", "rm -r", "mkdir", "mkdir -p", "chmod", "chmod -R go")

R_PER_002_V2 = Rule(
    "R-PER-002", 2, "Persistence", "sequence",
    tuple(f"{verb} {path}" for verb in _SSH_CHANGES for path in _SSH_PATHS),
    "Changes the SSH key store: deletes, creates or changes the permissions of an .ssh directory "
    "(reading or listing it is not persistence, guideline v1.1 section 5).",
    "T1098.004 Account Manipulation: SSH Authorized Keys")

RULES_V2 = tuple(R_PER_002_V2 if r.rule_id == R_PER_002_V2.rule_id else r for r in RULES)


class RuleEngineV2(RuleEngine):
    """``RuleEngine`` over ``RULES_V2``; its version names the v2 ruleset (same content hash method as v1)."""

    def __init__(self):
        super().__init__(RULES_V2)
        self.version = f"{RULESET_V2}@{self.version.split('@', 1)[1]}"


def rules_factory_for(env: Mapping[str, str]) -> Callable[[], RuleEngine]:
    """The router's ``rules_factory`` for ``CLASSIFIER_RULESET``; unset or unknown means v1 (a typo never stops AI Core;
    the caller logs an unknown value)."""
    return RuleEngineV2 if env.get("CLASSIFIER_RULESET") == RULESET_V2 else RuleEngine.default
