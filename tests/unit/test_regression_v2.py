"""D-227 regression entry point (scripts/regression_v2.py): the D-150 form, the re-scoped byte-identity control and
the pass rule. The control is exercised on a throwaway git repository, never on the real tree's history."""
import hashlib
import importlib.util
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("regression_v2", ROOT / "scripts/regression_v2.py")
R = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(R)


def test_exclusions_are_the_fourteen_d150_entries():
    lines = [l.strip() for l in (ROOT / "scripts/phase13a/regression_exclusions.txt").read_text().splitlines()
             if l.strip() and not l.startswith("#")]
    assert R.exclusions() == lines and len(lines) == 14


def test_pytest_command_is_the_d150_form(tmp_path):
    cmd = R.pytest_command(Path("/v/bin/python"), tmp_path / "j.xml", tmp_path / "bt")
    assert cmd[:3] == ["/v/bin/python", "-m", "pytest"]
    joined = " ".join(cmd)
    assert "-p data_boundary_plugin" in joined and "-p no:cacheprovider" in joined
    assert f"--basetemp={tmp_path / 'bt'}" in cmd and f"--junitxml={tmp_path / 'j.xml'}" in cmd
    assert cmd[-14:] == R.exclusions()


def test_controlled_paths_are_the_d227_set():
    assert set(R.CONTROLLED) == {"ai_core/classifier", "ai_core/sessions/fullsession.py", "scripts/phase8",
                                 "scripts/phase10", "scripts/prefix_gt", "tests/fixtures/model", "tests/conftest.py"}
    assert R.BASE_COMMIT.startswith("3d2ec71") and len(R.BASE_COMMIT) == 40


def _git(root, *args):
    subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "repo"
    for rel in ("ai_core/classifier/x.py", "ai_core/sessions/fullsession.py", "tests/conftest.py",
                "tests/fixtures/model/m.jsonl", "ai_core/adaptive/a.py"):
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text("v1\n")
    (root / "models/models").mkdir(parents=True)
    (root / R.MODEL_REL).write_bytes(b"weights")
    (root / ".gitignore").write_text("models/\n")
    _git(root, "init", "-q")
    _git(root, "add", "-A")
    _git(root, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "base")
    base = subprocess.run(["git", "rev-parse", "HEAD"], cwd=root, capture_output=True, text=True).stdout.strip()
    return root, base, hashlib.sha256(b"weights").hexdigest()


def test_control_passes_on_an_identical_tree_and_ignores_uncontrolled_paths(repo):
    root, base, sha = repo
    (root / "ai_core/adaptive/a.py").write_text("changed\n")
    (root / "ai_core/adaptive/new.py").write_text("new\n")
    assert R.control(root, base, sha)["ok"] is True


@pytest.mark.parametrize("rel", ["ai_core/classifier/x.py", "ai_core/sessions/fullsession.py", "tests/conftest.py",
                                 "tests/fixtures/model/m.jsonl"])
def test_control_fails_on_a_changed_controlled_file(repo, rel):
    root, base, sha = repo
    (root / rel).write_text("changed\n")
    res = R.control(root, base, sha)
    assert res["ok"] is False and res["tracked_inputs_identical_to_base"] is False


def test_control_fails_on_a_new_untracked_controlled_file(repo):
    root, base, sha = repo
    (root / "scripts/phase8").mkdir(parents=True)
    (root / "scripts/phase8/extra.py").write_text("x\n")
    res = R.control(root, base, sha)
    assert res["ok"] is False and res["unexpected_untracked_inputs"] == ["scripts/phase8/extra.py"]


def test_control_fails_on_a_wrong_or_missing_model(repo):
    root, base, sha = repo
    assert R.control(root, base, "0" * 64)["model_sha256_ok"] is False
    (root / R.MODEL_REL).unlink()
    assert R.control(root, base, sha)["ok"] is False


def test_suite_ok_needs_zero_failures_errors_and_blocked_opens():
    good = {"exit": 0, "counts": {"passed": 5, "failure": 0, "error": 0, "skipped": 1}, "blocked_opens": 0}
    assert R.suite_ok(good)
    for bad in ({"exit": 1}, {"counts": {**good["counts"], "failure": 1}}, {"counts": {**good["counts"], "error": 1}},
                {"blocked_opens": 1}, {"blocked_opens": None}, {"counts": {**good["counts"], "passed": 0}}):
        assert not R.suite_ok({**good, **bad}), bad


def test_blocked_opens_reads_the_plugin_summary_line():
    assert R.blocked_opens("x\nCDP-DATA-BOUNDARY: blocked opens = 0\n") == 0
    assert R.blocked_opens("CDP-DATA-BOUNDARY: blocked opens = 3") == 3
    assert R.blocked_opens("no plugin line") is None
