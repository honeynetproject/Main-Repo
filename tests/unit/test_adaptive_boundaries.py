"""Phase 11 v2 guards (D-228 as amended by D-251, D-225): ai_core.adaptive is standard library only, imports only its
allowed ai_core packages, never loads the classifier, the controller, the 13A training package or the orchestrator,
and only the orchestrator may import both the classifier and ai_core.adaptive. The banned-word scan in
tests/integration/test_replay_e2e.py covers the package automatically."""
import ast
import importlib.util
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
PKG = ROOT / "ai_core/adaptive"
ALLOWED_AI_CORE = ("ai_core.adaptive", "ai_core.observations", "ai_core.rl.intent_reward", "ai_core.sessions",
                   "ai_core.persistence")
INIT_LINE = ('"""Adaptive RL agent (D-216, D-221, D-223, D-228): observation, reward, online tabular Q-learning. '
             'Standard library only."""\n')


def _imports(path):
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Import):
            yield from (a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            yield "ai_core.adaptive" if node.level else node.module


def test_init_is_exactly_the_agreed_line():
    assert (PKG / "__init__.py").read_text() == INIT_LINE


def test_package_imports_only_the_standard_library_and_its_allowed_ai_core_packages():
    for p in PKG.glob("*.py"):
        for mod in _imports(p):
            top = mod.split(".")[0]
            if top == "ai_core":
                assert mod.startswith(ALLOWED_AI_CORE), (p.name, mod)
            else:
                assert top in sys.stdlib_module_names or top == "__future__", (p.name, mod)


def test_importing_the_package_loads_no_classifier_controller_training_or_orchestrator():
    mods = " ".join(f"ai_core.adaptive.{p.stem}," for p in PKG.glob("*.py") if p.stem != "__init__")
    code = (f"import sys, {mods.rstrip(',')}; print(sorted(m for m in sys.modules if m.startswith(("
            "'ai_core.classifier', 'controller', 'ai_core.rl_training', 'ai_core.orchestrator', 'torch', "
            "'transformers', 'safety_guard'))))")
    out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "[]"


def test_only_the_orchestrator_imports_both_the_classifier_and_the_adaptive_package():
    cls = re.compile(r"^\s*(import|from)\s+(ai_core\.classifier|ai_core\s+import\s+classifier)", re.M)
    ada = re.compile(r"^\s*(import|from)\s+(ai_core\.adaptive|ai_core\s+import\s+adaptive)", re.M)
    for p in (ROOT / "ai_core").rglob("*.py"):
        rel = p.relative_to(ROOT / "ai_core").parts
        if rel[0] != "orchestrator":
            text = p.read_text()
            assert not (cls.search(text) and ada.search(text)), p


def test_package_source_has_no_forbidden_import_statement():
    for p in PKG.glob("*.py"):
        text = p.read_text()
        assert not re.search(r"^\s*(import|from)\s+(controller|ai_core\.rl_training|ai_core\.classifier)", text, re.M)


@pytest.mark.skipif(importlib.util.find_spec("ai_core.adaptive.reward") is None,
                    reason="ai_core/adaptive/reward.py (Phase 12 v2) is not on this branch yet")
def test_the_phase12_reward_module_fits_the_tracker_interface():
    from ai_core.adaptive import reward
    from ai_core.adaptive.agent import REWARD_VERSION
    state = reward.SessionRewardState.new(0)
    breakdown, state2 = reward.compute_window_reward([], reward.WindowOutcome(profile_changed=False, action_failed=False),
                                                     state)
    assert breakdown.version == REWARD_VERSION and isinstance(breakdown.total, float)
    assert type(state2).from_dict(state2.to_dict()) == state2
