"""Phase 13A M1: the D-150 regression scope tooling. The exclusion file names exactly the D-150 set, and the
data-boundary plugin refuses opens of prohibited material (checked on a synthetic directory only)."""
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
EXCLUSIONS = ROOT / "scripts/phase13a/regression_exclusions.txt"
PLUGIN_DIR = ROOT / "scripts/phase13a"


def file_entries():
    return [l.strip() for l in EXCLUSIONS.read_text().splitlines() if l.strip() and not l.startswith("#")]


def test_exclusion_file_matches_the_d150_entry():
    row = [l for l in (ROOT / "docs/DECISIONS.md").read_text().splitlines() if l.startswith("| D-150 ")]
    assert len(row) == 1
    listed = row[0].split("**Excluded tests stay unchanged:**")[0]
    named = set(re.findall(r"`(test_[a-z0-9_]+\.py(?:::test_[a-z0-9_]+)?)`", listed))
    from_file = {e.split("=", 1)[1].split("/")[-1] for e in file_entries()}
    assert len(named) == 14 and named == from_file


def test_every_exclusion_is_well_formed_and_points_at_an_existing_test():
    for e in file_entries():
        opt, target = e.split("=", 1)
        assert opt in ("--ignore", "--deselect")
        path = target.split("::")[0]
        assert path.startswith("tests/") and (ROOT / path).is_file(), e
        if opt == "--deselect":
            assert f"def {target.split('::')[1]}(" in (ROOT / path).read_text(), e


def test_plugin_blocks_prohibited_opens_and_fails_the_run(tmp_path):
    repo = tmp_path / "repo"
    for rel in ("models/data/x.bin", "data/annotations/g.md", "some/private/k.json", "tests/fixtures/model/"
                "reference_samples.jsonl", "ok/allowed.txt"):
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / rel).write_text("x\n")
    test = tmp_path / "t" / "test_probe.py"
    test.parent.mkdir()
    test.write_text(
        "import os, pytest\nR = os.environ['CDP_DATA_BOUNDARY_ROOT']\n"
        "@pytest.mark.parametrize('rel', ['models/data/x.bin', 'data/annotations/g.md', 'some/private/k.json',\n"
        "                                 'tests/fixtures/model/reference_samples.jsonl'])\n"
        "def test_blocked(rel):\n    with pytest.raises(PermissionError):\n        open(os.path.join(R, rel)).read()\n"
        "def test_allowed():\n    assert open(os.path.join(R, 'ok/allowed.txt')).read() == 'x\\n'\n"
        "def test_metadata_allowed():\n    assert os.path.isfile(os.path.join(R, 'models/data/x.bin'))\n")
    env = {"CDP_DATA_BOUNDARY_ROOT": str(repo), "PYTHONPATH": str(PLUGIN_DIR), "PATH": "/usr/bin:/bin"}
    proc = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "data_boundary_plugin", "-p",
                           "no:cacheprovider", str(test)], cwd=test.parent, env=env, capture_output=True, text=True)
    assert "6 passed" in proc.stdout, proc.stdout
    assert "CDP-DATA-BOUNDARY: blocked opens = 4" in proc.stdout
    assert proc.returncode == 1                       # any blocked open fails the run, even if every test passed
