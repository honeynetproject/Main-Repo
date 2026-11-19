"""Phase 13A M1: source boundaries of ai_core/rl_training (D-147, D-149, D-141; spec §6.1, §21).

Standard library plus the allowed project modules only; never the classifier or the controller; no
reference to Phase 10 TEST-derived or annotation material; and not wired into the running system
(no other ai_core module imports it).
"""
import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PKG = ROOT / "ai_core/rl_training"
ALLOWED_PROJECT = ("ai_core.rl", "ai_core.observations", "ai_core.sessions.fullsession", "ai_core.rl_training")
FORBIDDEN_TEXT = ("models/data", "data/annotations", "reports/phase10", "/private", "reference_samples",
                  "test_labels", "ssh_attacks", "prefix_out")


def imports(path: Path):
    """Absolute module names imported by a file; relative imports are resolved against its package."""
    package = path.relative_to(ROOT).with_suffix("").parts[:-1]
    tree = ast.parse(path.read_text())
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                yield a.name
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                base = package[:len(package) - node.level + 1]
                yield ".".join(base + ((node.module,) if node.module else ()))
            else:
                yield node.module


def test_package_imports_only_the_standard_library_and_allowed_project_modules():
    bad = []
    for p in sorted(PKG.rglob("*.py")):
        for mod in imports(p):
            top = mod.split(".")[0]
            if mod.startswith(ALLOWED_PROJECT) or mod in ALLOWED_PROJECT or top == "__future__":
                continue
            if top in sys.stdlib_module_names:
                continue
            bad.append(f"{p.name}: {mod}")
    assert bad == []


def test_package_never_imports_the_classifier_or_the_controller():
    for p in PKG.rglob("*.py"):
        for mod in imports(p):
            assert not mod.startswith(("ai_core.classifier", "controller")), (p, mod)


def test_package_names_no_phase10_test_or_annotation_material():
    for p in PKG.rglob("*"):
        if p.is_file() and p.suffix in (".py", ".json"):
            text = p.read_text()
            for word in FORBIDDEN_TEXT:
                assert word not in text, (p, word)


def test_nothing_else_in_ai_core_imports_the_training_package():
    for p in (ROOT / "ai_core").rglob("*.py"):
        if PKG in p.parents:
            continue
        for mod in imports(p):
            assert mod is None or not mod.startswith("ai_core.rl_training"), p


def test_pinned_phase11_and_12_sources_are_not_in_the_new_package():
    names = {p.name for p in PKG.glob("*.py")}
    assert not names & {"agent.py", "store.py", "simulator.py", "intent_reward.py", "actions.py"}
