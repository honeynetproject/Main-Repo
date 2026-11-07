"""Phase 9 rule-based fallback: determinism, boundaries, multi-label policy, bounded cost,
table validation, and agreement with the committed evidence and catalogue. Runs without torch."""
import json
import re
import time
from pathlib import Path

import pytest

from ai_core.classifier.result import RuleEvidence
from ai_core.classifier.rules import RULES, Rule, RuleEngine, RuleSetError, ruleset_version, validate_rules

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE = ROOT / "docs/phases/evidence/phase9_rule_evidence.json"
CATALOGUE = ROOT / "docs/CLASSIFICATION_RULES.md"
ENGINE = RuleEngine.default()


def ids(evidence):
    return [e.rule_id for e in evidence]


def labels(evidence):
    return sorted({e.label for e in evidence})


# ---- per-rule positive / negative / boundary cases ------------------------------------------------
def _embed(rule: Rule, pattern: str) -> str:
    return f"cd /tmp {pattern}{'x' if rule.kind == 'prefix' else ''} exit"


@pytest.mark.parametrize("rule", RULES, ids=lambda r: r.rule_id)
def test_each_rule_matches_each_of_its_patterns(rule):
    for p in rule.patterns:
        ev = [e for e in ENGINE.evaluate(_embed(rule, p)) if e.rule_id == rule.rule_id]
        assert ev == [RuleEvidence(rule.rule_id, rule.version, rule.label, p)]


@pytest.mark.parametrize("rule", [r for r in RULES if r.kind in ("token", "sequence")], ids=lambda r: r.rule_id)
def test_token_rules_do_not_match_inside_longer_tokens(rule):
    for p in rule.patterns:
        for text in (f"x{p}", f"{p}x", f"cd x{p}y exit"):
            assert rule.rule_id not in ids(ENGINE.evaluate(text)), text


def test_prefix_rule_matches_only_at_token_start():
    assert "R-EXE-003" in ids(ENGINE.evaluate("cd /tmp ./udp"))
    assert "R-EXE-003" in ids(ENGINE.evaluate("./udp"))
    assert "R-EXE-003" not in ids(ENGINE.evaluate("cd /tmp/./udp"))   # './' not at a token start
    assert "R-EXE-003" not in ids(ENGINE.evaluate("cd ."))


def test_substring_rules_match_inside_paths():
    assert ids(ENGINE.evaluate("cat /root/.ssh/authorizedkeys")) == ["R-PER-002", "R-PER-003"]
    assert ids(ENGINE.evaluate("cd /dev/shm")) == ["R-DEF-002"]
    assert ids(ENGINE.evaluate("cat /proc/cpuinfo")) == ["R-DIS-003"]


def test_negative_examples_give_no_evidence():
    for text in ("hello exit", "python -c printPHASE6EXECUTIONMARKER", "echo hi", "sudo su", "ls-la",
                 "wget http//x/y", "id pwd", "cd /tmp", "history -c", "#!/bin/bash"):
        assert ENGINE.evaluate(text) == (), text


# ---- Phase 6/7 captured sessions (real Phase 7 snapshots, see test_replay_e2e) ---------------
@pytest.mark.parametrize("text,expected", [
    ("id uname -a pwd ls -la cat /etc/os-release whoami exit", ["R-DIS-001", "R-DIS-006", "R-DIS-012"]),
    ("crontab -l systemctl list-unit-files --type exit", ["R-PER-001"]),
    ("python -c printPHASE6EXECUTIONMARKER", []),
    ("hello exit", []),
    ("whoami", ["R-DIS-006"]),
])
def test_captured_phase6_sessions(text, expected):
    assert ids(ENGINE.evaluate(text)) == expected


# ---- multi-label and conflict policy ---------------------------------------------------------------
def test_all_matching_rules_contribute_sorted_by_rule_id():
    ev = ENGINE.evaluate("chmod x ./x crontab -l uname -a cd /dev/shm chattr i")
    assert ids(ev) == sorted(ids(ev)) == ["R-DEF-001", "R-DEF-002", "R-DIS-001", "R-EXE-001", "R-EXE-003", "R-PER-001"]
    assert labels(ev) == ["Defense Evasion", "Discovery", "Execution", "Persistence"]


def test_one_evidence_item_per_rule_first_pattern_wins():
    ev = ENGINE.evaluate("netstat ifconfig")
    assert ev == (RuleEvidence("R-DIS-009", 1, "Discovery", "ifconfig"),)   # declared pattern order


def test_no_rule_ever_supports_harmless():
    assert all(r.label != "Harmless" for r in RULES)


def test_evaluation_is_deterministic_and_independent_of_declaration_order():
    text = "crontab uname chmod /dev/shm ls"
    a = ENGINE.evaluate(text)
    b = RuleEngine(tuple(reversed(RULES))).evaluate(text)
    assert a == b == ENGINE.evaluate(text)
    assert RuleEngine(tuple(reversed(RULES))).version == ENGINE.version == ruleset_version(RULES)


def test_rules_only_see_text():
    with pytest.raises(TypeError):
        ENGINE.evaluate(None)


# ---- bounded cost ----------------------------------------------------------------------------------
@pytest.mark.parametrize("text", [
    "a " * 131_071 + "a",                                      # 262,143 chars of short tokens
    ("crontabx " * 29_127)[:262_144].strip(),                  # near-misses for every token pattern
    "x" * 262_144,                                             # one huge token
    (" ".join(["/proc/cpuinf", "./", "/dev/sh", "authorizedkey"]) + " ") * 6_000,
])
def test_evaluation_cost_is_bounded_on_adversarial_long_input(text):
    t0 = time.perf_counter()
    ENGINE.evaluate(text)
    assert time.perf_counter() - t0 < 0.5


def test_matching_uses_no_regular_expressions_or_side_effects():
    src = (ROOT / "ai_core/classifier/rules.py").read_text()
    body = src.split("class RuleEngine", 1)[1]
    assert "re." not in body and "open(" not in src and "eval(" not in src and "exec(" not in src
    imports = set(re.findall(r"^(?:from|import)\s+([\w.]+)", src, re.M))
    assert imports <= {"__future__", "hashlib", "json", "re", "dataclasses", "typing",
                       "ai_core.sessions.fullsession", ".contract", ".result"}, imports


# ---- table validation (a malformed table must not claim readiness) -------------------------
def _rule(**kw):
    base = dict(rule_id="R-TST-001", version=1, label="Discovery", kind="token", patterns=("uname",),
                description="d", technique="t")
    base.update(kw)
    return Rule(**base)


@pytest.mark.parametrize("bad", [
    [_rule(rule_id="R-1")],
    [_rule(), _rule()],                                       # duplicate id
    [_rule(label="Harmless")],
    [_rule(label="Recon")],
    [_rule(kind="regex")],
    [_rule(patterns=())],
    [_rule(patterns=["uname"])],                              # list, not tuple
    [_rule(patterns=("python3",))],                           # trailing digit: cleaner strips it, can never match
    [_rule(patterns=("rm;",))],
    [_rule(patterns=("a=b",))],
    [_rule(patterns=("two words",))],                         # token with a space
    [_rule(kind="sequence", patterns=("history",))],          # sequence needs >= 2 tokens
    [_rule(kind="substring", patterns=("/var log",))],
    [_rule(kind="substring", patterns=("x" * 65,))],
    [_rule(version=0)],
    [_rule(version=True)],
    [_rule(description="")],
    [],
    ["not a rule"],
])
def test_malformed_rule_tables_are_rejected(bad):
    with pytest.raises(RuleSetError):
        RuleEngine(bad)


def test_default_table_validates():
    assert len(validate_rules(RULES)) == len(RULES) == 23


# ---- agreement with the committed evidence and the human-readable catalogue -------------------------
def test_every_rule_is_backed_by_committed_evidence():
    ev = json.loads(EVIDENCE.read_text())
    assert ev["production_matches_selected"] is True
    assert ev["production_ruleset_version"] == ENGINE.version
    assert sorted(ev["selected_rule_ids"]) == sorted(r.rule_id for r in RULES)
    bar = ev["selection_bar"]
    by_id = {c["rule_id"]: c for c in ev["candidates"]}
    for r in RULES:
        c = by_id[r.rule_id]
        assert c["selected"] and c["patterns"] == list(r.patterns) and c["label"] == r.label and c["version"] == r.version
        assert c["non_test"]["precision"] >= bar["min_precision"] and c["non_test"]["support"] >= bar["min_support"]


def test_catalogue_documents_every_rule_and_version():
    doc = CATALOGUE.read_text()
    assert ENGINE.version in doc
    for r in RULES:
        assert re.search(rf"\|\s*{re.escape(r.rule_id)}\s*\|\s*{r.version}\s*\|", doc), r.rule_id
