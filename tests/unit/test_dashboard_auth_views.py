"""D-430 to D-434 without Flask (both project venvs): the account store and the throttle, the ATT&CK table against the
detection catalogue, the session filters, the statistics, and the deployment files. Passwords here are synthetic."""
import json
import re
import stat
from datetime import date, datetime, timezone
from pathlib import Path

import pytest

from dashboard import attack, auth, filters, stats

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = json.loads((ROOT / "dashboard/mock/fixtures.json").read_text("utf-8"))
CATALOGUE = json.loads((ROOT / "ai_core/detection/catalogue_v1.json").read_text("utf-8"))
PW = "synthetic-test-passphrase-d430"


# ---- account store -------------------------------------------------------------------------------------------------------
def test_the_store_creates_private_files_and_keeps_only_a_hash(tmp_path):
    s = auth.AccountStore(tmp_path, n=2 ** 10)
    assert s.problem() is None
    s.setup()
    first = re.search(r"One-time password: (\S+)", (tmp_path / auth.INITIAL_FILE).read_text()).group(1)
    acct = s.account()
    assert acct["must_change"] and acct["generation"] == 1 and acct["hash"].startswith("scrypt$1024$")
    assert first not in (tmp_path / auth.ACCOUNT_FILE).read_text() and len(first) >= 20
    assert all(stat.S_IMODE((tmp_path / f).stat().st_mode) == 0o600 for f in (auth.INITIAL_FILE, auth.ACCOUNT_FILE, auth.KEY_FILE))
    assert len(s.secret_key()) == 32
    assert s.verify("admin", first) and not s.verify("admin", first + "x") and not s.verify("root", first)
    s.setup()                                                     # a second start changes nothing
    assert s.account()["hash"] == acct["hash"]


def test_a_new_password_bumps_the_generation_and_removes_the_one_time_file(tmp_path):
    s = auth.AccountStore(tmp_path, n=2 ** 10)
    s.setup()
    assert s.set_password(PW) == 2
    assert not (tmp_path / auth.INITIAL_FILE).exists() and not s.account()["must_change"] and s.verify("admin", PW)
    s.note_login("10.77.20.1")
    assert s.account()["last_login_from"] == "10.77.20.1" and s.account()["last_login_at"]


def test_the_store_says_why_it_cannot_work(tmp_path):
    assert "not set" in auth.AccountStore(None).problem()
    assert "does not exist" in auth.AccountStore(tmp_path / "nope").problem()
    ro = tmp_path / "ro"
    ro.mkdir()
    ro.chmod(0o500)
    try:
        assert "cannot write" in auth.AccountStore(ro).problem()
    finally:
        ro.chmod(0o700)


def test_a_damaged_account_file_signs_nobody_in(tmp_path):
    s = auth.AccountStore(tmp_path, n=2 ** 10)
    s.setup()
    (tmp_path / auth.ACCOUNT_FILE).write_text("{not json")
    assert s.account() is None and not s.verify("admin", PW)
    assert not auth.check_password(PW, "scrypt$99999999999$8$1$AA==$AA==") and not auth.check_password(PW, "md5$x")


@pytest.mark.parametrize("new, confirm, ok", [(PW, PW, True), ("short", "short", False), (PW, PW + "!", False),
                                              ("password", "password", False), (" " + PW, " " + PW, False)])
def test_password_rules(new, confirm, ok):
    assert (auth.password_problem(new, confirm, "the-current-one-xyz") is None) == ok


def test_the_throttle_locks_a_source_and_everyone_after_too_many_failures():
    now = [1000.0]
    t = auth.Throttle(limit=3, window=60, lock_s=30, every_limit=5, clock=lambda: now[0])
    for _ in range(3):
        t.failure("10.0.0.1")
    assert 29 <= t.wait("10.0.0.1") <= 30 and t.wait("10.0.0.2") == 0
    t.failure("10.0.0.2")
    t.failure("10.0.0.3")                                       # five failures in all: everyone waits
    assert t.wait("10.0.0.9") > 0
    now[0] += 31
    assert t.wait("10.0.0.1") == 0 and t.wait("10.0.0.9") == 0
    t.failure("10.0.0.4")
    t.success("10.0.0.4")
    assert t.wait("10.0.0.4") == 0


@pytest.mark.parametrize("target, ok", [("/sessions?x=1", True), ("/", True), ("//evil", False), ("http://evil/", False),
                                        ("/\\evil", False), ("", False), (None, False), ("/a\nb", False)])
def test_only_a_path_of_this_site_is_a_return_target(target, ok):
    assert (auth.safe_next(target) is not None) == ok


# ---- ATT&CK table ------------------------------------------------------------------------------------------------------
def test_the_rule_table_equals_the_detection_catalogue():
    want = {r["id"]: (r["technique"], r["tactic"], r["severity"]) for r in CATALOGUE["rules"]}
    assert attack.RULES == want, "update dashboard/attack.py RULES after a catalogue change"
    assert {t for _, t, _ in want.values()} <= set(attack.TACTIC_ORDER)


def test_the_matrix_counts_sessions_per_tactic_and_technique():
    m = attack.matrix(FIXTURES["detections"], FIXTURES["sessions"])
    assert [t["tactic"] for t in m["tactics"]] == sorted((t["tactic"] for t in m["tactics"]), key=attack.tactic_rank)
    items = FIXTURES["detections"]["items"]
    t1033 = next(r for t in m["tactics"] for r in t["techniques"] if r["technique"] == "T1033")
    assert t1033["sessions"] == sum(1 for i in items if "T1033" in i["techniques"]) and t1033["tactic"] == "Discovery"
    assert m["sessions_scanned"] == len(items) and m["top"] == max(r["sessions"] for t in m["tactics"] for r in t["techniques"])
    sky = attack.skyline(m)
    assert sky["tactics"] == [t["tactic"] for t in m["tactics"]] and len(sky["bars"]) == sum(len(t["techniques"]) for t in m["tactics"])
    assert attack.matrix(None)["tactics"] == [] and attack.skyline(attack.matrix(None))["bars"] == []


def test_session_groups_follow_the_attack_order_and_put_the_worst_first():
    rows = [{"tactic": "Discovery", "severity": "low", "first": 1}, {"tactic": "Execution", "severity": "high", "first": 4},
            {"tactic": "Discovery", "severity": "medium", "first": 6}]
    g = attack.session_groups(rows)
    assert [x["tactic"] for x in g] == ["Execution", "Discovery"] and [r["severity"] for r in g[1]["rows"]] == ["medium", "low"]


# ---- filters ---------------------------------------------------------------------------------------------------------------
def test_parse_keeps_good_values_and_explains_bad_ones():
    f = filters.parse({"type": "Discovery", "duration": "1to5m", "cmin": "9", "cmax": "3", "from": "2026-12-02",
                       "to": "2026-12-01", "technique": "t1059.004"})
    assert (f.type, f.duration, f.cmin, f.cmax, f.start, f.end, f.technique) == (
        "Discovery", "1to5m", 3, 9, date(2026, 12, 1), date(2026, 12, 2), "T1059.004")
    assert len(f.problems) == 2 and f.active
    bad = filters.parse({"type": "x", "duration": "y", "cmin": "-1", "from": "soon", "technique": "T1"})
    assert not bad.active and len(bad.problems) == 5
    assert not filters.parse({}).active


def test_apply_and_chips():
    s = [{"session_id": "a", "command_count": 5, "started_at": "2026-12-01T10:00:00Z", "ended_at": "2026-12-01T10:02:00Z"},
         {"session_id": "b", "command_count": 0, "started_at": "2026-12-02T10:00:00Z", "ended_at": "2026-12-02T10:00:20Z"}]
    model, rules, tech = {"a": ["Discovery"]}, {"b": ["Execution"]}, {"a": ["T1082"]}
    run = lambda **q: [x["session_id"] for x in filters.apply(s, filters.parse(q), model, rules, tech)]   # noqa: E731
    assert run(type="Discovery") == ["a"] and run(type="Execution") == ["b"] and run(type="unclassified") == []
    assert run(duration="1to5m") == ["a"] and run(duration="lt1m") == ["b"] and run(cmin="1") == ["a"]
    assert run(**{"from": "2026-12-02"}) == ["b"] and run(technique="T1082") == ["a"] and run(type="Impact") == []
    chips = filters.chips(filters.parse({"type": "Discovery", "cmin": "1"}))
    assert chips == [("Attack type: Discovery", {"cmin": "1"}), ("At least 1 command", {"type": "Discovery"})]


# ---- statistics ----------------------------------------------------------------------------------------------------------
def test_statistics_add_up_over_the_fixtures():
    now = max(datetime.fromisoformat(x["last_activity_at"]) for x in FIXTURES["sessions"])
    out = stats.build(FIXTURES["sessions"], FIXTURES["predictions"], FIXTURES["detections"], now, 40)
    n = len(FIXTURES["sessions"])
    assert out["n"] == n and dict(out["figures"])["Sessions in view"] == f"{n} of 40"
    assert sum(c for _, c in out["commands_hist"]) == n and sum(c for _, c in out["duration_hist"]) == n
    assert sum(r["Sessions"] for r in out["outcomes"]) == n and sum(r["Sessions"] for r in out["severity"]) == n
    assert out["heat"]["total"] == sum(map(sum, out["heat"]["values"])) == n and len(out["per_day"]) == 14
    assert out["classified"] == len({p["session_id"] for p in FIXTURES["predictions"]})


def test_bins_and_medians():
    assert stats.median([]) is None and stats.median([3, 1, 2]) == 2 and stats.median([1, 2, 3, 4]) == 2.5
    assert stats._bin(0, stats.COMMAND_BINS, True) == "0" and stats._bin(14, stats.COMMAND_BINS, True) == "5-14"
    assert stats._bin(15, stats.COMMAND_BINS, True) == "15-29" and stats._bin(600, stats.COMMAND_BINS, True) == "60+"
    assert stats._bin(59.9, stats.DURATION_BINS, False) == "10-59 s" and stats._bin(60, stats.DURATION_BINS, False) == "1-5 min"
    h = stats.heat([{"started_at": "2026-12-07T23:30:00Z"}, {"started_at": "2026-11-30T00:00:00Z"}],
                   datetime(2026, 12, 7, 23, 59, tzinfo=timezone.utc))
    assert h["values"][6][23] == 1 and h["total"] == 1 and h["first"] == "2026-12-01"


# ---- deployment: the image carries three.js and the sign-in state is a volume -------------------------------------------
def test_the_dashboard_image_copies_the_pinned_three_js_files_and_compose_mounts_the_state():
    docker = (ROOT / "dashboard/Dockerfile").read_text("utf-8")
    assert "COPY node_modules/three/build/three.module.js node_modules/three/build/three.core.js /app/vendor/three/" in docker
    ignore = (ROOT / ".dockerignore").read_text("utf-8")
    assert "node_modules/\n!node_modules/three/build/three.module.js\n!node_modules/three/build/three.core.js" in ignore
    lock = json.loads((ROOT / "package-lock.json").read_text("utf-8"))
    assert lock["packages"]["node_modules/three"]["version"] == "0.187.0" == json.loads((ROOT / "package.json").read_text())["dependencies"]["three"]
    app = (ROOT / "dashboard/app.py").read_text("utf-8")
    pins = dict(re.findall(r'"(three\.(?:module|core)\.js)": "([0-9a-f]{64})"', app))
    assert set(pins) == {"three.module.js", "three.core.js"}
    build = ROOT / "node_modules/three/build"
    if (build / "three.module.js").exists():
        import hashlib
        assert {n: hashlib.sha256((build / n).read_bytes()).hexdigest() for n in pins} == pins
    compose = (ROOT / "compose.yaml").read_text("utf-8")
    service = compose[compose.index("\n  dashboard:"):compose.index("\nnetworks:")]
    assert "DASHBOARD_STATE_DIR: /app/state" in service and "- ./data/dashboard:/app/state" in service and "read_only: true" in service
    assert "/data/dashboard/" in (ROOT / ".gitignore").read_text("utf-8")


def test_the_web_app_uses_no_database_so_its_sign_in_has_no_sql():
    """The served app (``dashboard/*.py``) has no database; ``dashboard/tools/compare_session.py`` is an owner-run
    command-line check (OT-22) with parameterised queries, never imported by the app."""
    for p in sorted((ROOT / "dashboard").glob("*.py")):
        src = p.read_text("utf-8")
        assert not re.search(r"^\s*(?:import|from)\s+(?:sqlite3|sqlalchemy|psycopg|pymysql|mysql)\b", src, re.M), p
        assert "execute(" not in src and "dashboard.tools" not in src and "from dashboard import tools" not in src, p
    tool = (ROOT / "dashboard/tools/compare_session.py").read_text("utf-8")
    assert tool.count("execute(") == tool.count("(sid,))") == 4                  # every value is a bound parameter
    assert "execute(f" not in tool and ".format(" not in tool and not re.search(r'execute\([^)]*"\s*%', tool)
