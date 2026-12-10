"""Phase 17: the owner's lab helpers scripts/phase17/lab_checks.py and validate_stix.py (D-370). [IMPL]

Run against synthetic worlds only: the real report service writes real files, the helpers read them back."""
import importlib.util
import json
import re
import shutil
from pathlib import Path

import pytest

from ai_core.reports.service import report_id_for
from tests.phase17_helpers import H, at, copy_world, make_event, mini_world, seed_world, service

ROOT = Path(__file__).resolve().parents[2]


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / f"scripts/phase17/{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


LC, VS = load("lab_checks"), load("validate_stix")
poppler = pytest.mark.skipif(not all(shutil.which(t) for t in ("pdfinfo", "pdffonts", "pdftotext")), reason="poppler tools absent")


@pytest.fixture(scope="module")
def base(tmp_path_factory):
    return seed_world(tmp_path_factory.mktemp("w17"))


@pytest.fixture
def world(base, tmp_path):
    conn, lookup = copy_world(base, tmp_path / "w")
    service(conn, tmp_path / "w" / "reports", lookup).sweep(limit=1000)
    conn.close()
    return tmp_path / "w"


def check(w, sid):
    return LC.run_checks(w / "platform.sqlite3", w / "reports", w / "guard.sqlite3", sid)


@poppler
@pytest.mark.parametrize("sid", [H.A, H.C, H.E])
def test_every_check_passes_for_a_normal_and_a_contained_session(world, sid):
    results, rows = check(world, sid)
    assert {k: v[0] for k, v in results.items()} == {k: True for k in LC.CHECKS}, results
    assert rows and all(r[3] for r in rows), rows
    assert LC.main(["--db", str(world / "platform.sqlite3"), "--guard-db", str(world / "guard.sqlite3"),
                    "--reports", str(world / "reports"), "check", "--session", sid, "--label", "normal"]) == 0


@poppler
def test_a_tampered_report_fails_the_hash_check_and_a_leaked_password_fails_the_privacy_check(tmp_path):
    ev = [make_event("p0", "cowrie.session.connect", "2026-12-02T09:00:00.000000Z"),
          make_event("p0", "cowrie.login.success", "2026-12-02T09:00:01.000000Z", username="root", password="hunter2login"),
          make_event("p0", "cowrie.command.input", "2026-12-02T09:00:02.000000Z", input="id"),
          make_event("p0", "cowrie.session.closed", "2026-12-02T09:00:30.000000Z", duration=30)]
    conn = mini_world(tmp_path, ev)
    service(conn, tmp_path / "r", now=lambda: "2026-12-03T00:00:00.000000Z").sweep()
    conn.close()
    run = lambda: LC.run_checks(tmp_path / "platform.sqlite3", tmp_path / "r", tmp_path / "none.sqlite3", "p0")   # noqa: E731
    results, _ = run()
    assert all(v[0] for v in results.values()) and "1 attacker-typed login passwords checked; 0 found" in results["L17-7"][1]
    stix_file = tmp_path / "r" / f"{report_id_for('p0')}.stix.json"
    stix_file.write_text(stix_file.read_text() + "hunter2login")                  # also breaks the JSON: reported, not raised
    results, _ = run()
    assert not results["L17-1"][0] and not results["L17-2"][0] and not results["L17-7"][0]


def test_a_missing_report_is_reported_not_raised(world):
    results, rows = check(world, "does-not-exist")
    assert results == {"L17-1": (False, "no report row or no session")} and rows == []


def test_evidence_records_pass_or_fail_only_and_finish_needs_both_runs_and_the_owner_confirmations(tmp_path, monkeypatch):
    monkeypatch.setattr(LC, "EVIDENCE", tmp_path / "phase17_lab.json")
    ok = {k: (True, "x") for k in LC.CHECKS}
    LC.update_evidence("normal", "sid1", ok)
    LC.update_evidence("contained", "sid2", dict(ok, **{"L17-5": (False, "y")}))
    data = json.loads((tmp_path / "phase17_lab.json").read_text())
    assert data["runs"]["normal"]["checks"] == {k: "pass" for k in LC.CHECKS} and data["runs"]["contained"]["checks"]["L17-5"] == "fail"
    assert "password" not in json.dumps(data).lower()
    assert LC.finish(data)[0] is False
    LC.update_evidence("contained", "sid2", ok)
    assert LC.finish(json.loads((tmp_path / "phase17_lab.json").read_text()))[0] is False        # confirmations missing
    LC.main(["confirm", "--dashboard-stopped", "--pdf-screen", "--pdf-print-preview"])
    assert LC.finish(json.loads((tmp_path / "phase17_lab.json").read_text()))[0] is True


def test_list_shows_closed_sessions_with_their_report_status(world, capsys):
    LC.main(["--db", str(world / "platform.sqlite3"), "list"])
    out = capsys.readouterr().out
    assert "report: ready" in out and out.count("closed ") <= 20


def test_validate_stix_runs_the_project_check_and_says_when_the_official_one_is_missing(world, tmp_path, capsys):
    out = tmp_path / "res.json"
    code = VS.main(["--dir", str(world / "reports"), "--out", str(out)])
    res = json.loads(out.read_text())
    assert code == 0 and res and all(v["project_check"] == "pass" for v in res.values())
    try:
        import stix2validator  # noqa: F401
    except ImportError:
        assert all(v["official"] == "not installed" for v in res.values())
        assert VS.main(["--dir", str(world / "reports"), "--require-official"]) == 2
    empty = tmp_path / "empty"
    empty.mkdir()
    assert VS.main(["--dir", str(empty), "--require-official"]) == 1                # no bundle is a failure, not a pass
    assert "nothing was validated" in capsys.readouterr().out and VS.main(["--dir", str(tmp_path / "missing")]) == 1
    bad = next(iter((world / "reports").glob("*.stix.json")))
    data = json.loads(bad.read_text())
    data["objects"].append({"type": "indicator", "spec_version": "2.1", "id": "indicator--" + data["id"].split("--")[1],
                            "created": "2026-12-01T00:00:00.000Z", "modified": "2026-12-01T00:00:00.000Z"})
    bad.write_text(json.dumps(data))
    assert VS.main(["--dir", str(world / "reports")]) == 1


def test_the_scripts_have_no_emoji_and_the_owner_guides_name_scripts_that_exist():
    emoji = lambda s: any(0x1F000 <= ord(c) <= 0x1FAFF or 0x2600 <= ord(c) <= 0x27BF or 0x2B00 <= ord(c) <= 0x2BFF for c in s)   # noqa: E731
    for p in (ROOT / "scripts/phase17").glob("*.py"):
        assert not emoji(p.read_text()), p
    guide = (ROOT / "docs/OWNER_TASKS.md").read_text()
    section = guide[guide.index("## OT-27"):]
    named = set(re.findall(r"scripts/phase17/[\w.]+", section))
    assert named >= {"scripts/phase17/lab_checks.py", "scripts/phase17/validate_stix.py"}
    assert all((ROOT / n).is_file() for n in named), named
    assert not emoji(section)
