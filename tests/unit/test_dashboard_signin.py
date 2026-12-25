"""D-430 to D-434: the dashboard's sign-in, its route gate, the session filters, the Statistics and Techniques screens and
the three.js route, through the Flask app in mock mode [SIM].

Needs Flask (``dashboard/requirements.txt``): both project venvs skip this file; it runs in the dedicated test venv (D-356).
The passwords here are synthetic test values."""
import json
import re
import stat
from pathlib import Path

import pytest

pytest.importorskip("flask", reason="Flask is installed only in the dashboard image and the dedicated test venv (D-356)")

from dashboard import auth, filters  # noqa: E402
from dashboard.api_client import AiCoreClient  # noqa: E402
from dashboard.app import THREE_FILES, create_app  # noqa: E402
from tests import phase16_helpers as helpers  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
DEAD = "http://127.0.0.1:1"
FIXTURES = json.loads((ROOT / "dashboard/mock/fixtures.json").read_text("utf-8"))
NEW = "another-synthetic-passphrase-42"
PROTECTED = ["/", "/sessions", f"/sessions/{helpers.A}", "/statistics", "/techniques", "/agent", "/guide", "/admin",
             f"/reports/{helpers.RID}/download/pdf", "/platform-health", "/no-such-page"]


def text(resp) -> str:
    return resp.get_data(as_text=True)


def csrf(web, path="/login") -> str:
    return re.search(r'name="csrf" value="([^"]+)"', text(web.get(path))).group(1)


def fresh(tmp_path, password=helpers.TEST_PASSWORD, must_change=False):
    """An app with a known account in ``tmp_path``, not signed in."""
    store = auth.AccountStore(tmp_path, n=2 ** 10)
    store.setup()
    store.set_password(password, must_change=must_change)
    return create_app(AiCoreClient(DEAD, mock=True), store=store).test_client(), store


def sign_in(web, password=helpers.TEST_PASSWORD, **extra):
    return web.post("/login", data={"csrf": csrf(web), "username": "admin", "password": password, **extra})


# ---- the gate ------------------------------------------------------------------------------------------------------------
def test_every_page_live_block_and_download_needs_a_sign_in(tmp_path):
    web, _ = fresh(tmp_path)
    for path in PROTECTED:
        r = web.get(path)
        assert r.status_code == 302 and r.headers["Location"].startswith("/login"), path
    for path in ("/live", "/sessions/live", "/statistics/live", "/techniques/live", f"/sessions/{helpers.A}/live"):
        assert web.get(path).status_code == 401, path            # live.js reloads the page, which shows the sign-in
    for path in ("/healthz", "/tokens.css", "/static/dashboard.css", "/static/live.js", "/login"):
        assert web.get(path).status_code == 200, path            # public: no AI Core data in any of them
    assert "Mock data" not in text(web.get("/login")) and "10.77.10.20" not in text(web.get("/login"))


def test_a_wrong_password_or_user_name_is_refused_without_saying_which(tmp_path):
    web, _ = fresh(tmp_path)
    for user, pw in (("admin", "wrong-password-xx"), ("root", helpers.TEST_PASSWORD)):
        r = web.post("/login", data={"csrf": csrf(web), "username": user, "password": pw})
        assert r.status_code == 401 and "The user name or the password is wrong." in text(r)
    assert web.get("/").status_code == 302


def test_five_failures_lock_the_sign_in_for_a_minute_even_with_the_right_password(tmp_path):
    web, _ = fresh(tmp_path)
    for _ in range(5):
        assert sign_in(web, "wrong-password-xx").status_code == 401
    r = sign_in(web)
    assert r.status_code == 429 and "Too many failed attempts" in text(r) and web.get("/").status_code == 302


def test_every_form_needs_its_csrf_token(tmp_path):
    web, _ = fresh(tmp_path)
    assert web.post("/login", data={"username": "admin", "password": helpers.TEST_PASSWORD}).status_code == 400
    assert web.post("/login", data={"csrf": "forged", "username": "admin", "password": helpers.TEST_PASSWORD}).status_code == 400
    assert sign_in(web).status_code == 302
    assert web.post("/logout").status_code == 400 and web.get("/").status_code == 200
    r = web.post("/admin/password", data={"current": helpers.TEST_PASSWORD, "new": NEW, "confirm": NEW})
    assert r.status_code == 400 and "expired" in text(r)


def test_the_cookie_is_http_only_and_same_site_strict(tmp_path):
    web, _ = fresh(tmp_path)
    cookie = sign_in(web).headers["Set-Cookie"]
    assert "cdp_dashboard=" in cookie and "HttpOnly" in cookie and "SameSite=Strict" in cookie and "Expires=" in cookie


def test_sign_out_ends_the_session(tmp_path):
    web, _ = fresh(tmp_path)
    sign_in(web)
    r = web.post("/logout", data={"csrf": csrf(web, "/admin")})
    assert r.status_code == 302 and "/login" in r.headers["Location"]
    assert web.get("/").status_code == 302 and web.get("/live").status_code == 401
    assert "You are signed out." in text(web.get("/login?out=1"))


@pytest.mark.parametrize("target, lands", [("/statistics", "/statistics"), ("//evil.example/x", "/"),
                                           ("https://evil.example/", "/"), ("/\\evil.example", "/")])
def test_after_the_sign_in_the_browser_returns_only_to_a_path_of_this_site(tmp_path, target, lands):
    web, _ = fresh(tmp_path)
    r = sign_in(web, next=target)
    assert r.status_code == 302 and r.headers["Location"] == lands


def test_the_sign_in_page_remembers_where_the_browser_was_going(tmp_path):
    web, _ = fresh(tmp_path)
    loc = web.get("/sessions?status=active").headers["Location"]
    assert loc.startswith("/login?next=") and "sessions" in loc
    assert 'name="next" value="/sessions?status=active"' in text(web.get(loc))


# ---- first start, password change ------------------------------------------------------------------------------------
def test_the_first_start_writes_a_one_time_password_that_must_be_changed(tmp_path):
    create_app(AiCoreClient(DEAD, mock=True), state_dir=tmp_path)
    first_file = tmp_path / auth.INITIAL_FILE
    first = re.search(r"One-time password: (\S+)", first_file.read_text()).group(1)
    for f in (first_file, tmp_path / auth.ACCOUNT_FILE, tmp_path / auth.KEY_FILE):
        assert stat.S_IMODE(f.stat().st_mode) == 0o600, f
    assert first not in (tmp_path / auth.ACCOUNT_FILE).read_text()           # only the scrypt hash is stored
    web = create_app(AiCoreClient(DEAD, mock=True), state_dir=tmp_path).test_client()   # a restart keeps the account
    assert first_file.exists()
    r = sign_in(web, first)
    assert r.status_code == 302 and r.headers["Location"] == "/admin"
    assert web.get("/").headers["Location"] == "/admin" and web.get("/statistics").status_code == 302
    assert "first sign-in" in text(web.get("/admin"))
    r = web.post("/admin/password", data={"csrf": csrf(web, "/admin"), "current": first, "new": NEW, "confirm": NEW})
    assert r.status_code == 200 and "Password changed." in text(r)
    assert not first_file.exists() and web.get("/").status_code == 200
    assert sign_in(create_app(AiCoreClient(DEAD, mock=True), state_dir=tmp_path).test_client(), first).status_code == 401


@pytest.mark.parametrize("new, confirm, says", [("short-pw", "short-pw", "at least 12"), (NEW, NEW + "x", "not the same"),
                                                (helpers.TEST_PASSWORD, helpers.TEST_PASSWORD, "different from the current"),
                                                (" " + NEW, " " + NEW, "start or end with a space")])
def test_a_weak_or_mistyped_new_password_is_refused(tmp_path, new, confirm, says):
    web, _ = fresh(tmp_path)
    sign_in(web)
    r = web.post("/admin/password", data={"csrf": csrf(web, "/admin"), "current": helpers.TEST_PASSWORD, "new": new, "confirm": confirm})
    assert r.status_code == 400 and says in text(r)


def test_a_wrong_current_password_is_refused_and_counts_as_a_failure(tmp_path):
    web, _ = fresh(tmp_path)
    sign_in(web)
    r = web.post("/admin/password", data={"csrf": csrf(web, "/admin"), "current": "wrong-password-xx", "new": NEW, "confirm": NEW})
    assert r.status_code == 401 and "current password is wrong" in text(r)


def test_changing_the_password_signs_out_every_other_browser(tmp_path):
    web, store = fresh(tmp_path)
    other = create_app(AiCoreClient(DEAD, mock=True), store=store).test_client()
    sign_in(web)
    sign_in(other)
    assert other.get("/").status_code == 200
    web.post("/admin/password", data={"csrf": csrf(web, "/admin"), "current": helpers.TEST_PASSWORD, "new": NEW, "confirm": NEW})
    assert web.get("/").status_code == 200 and other.get("/").status_code == 302 and other.get("/live").status_code == 401


def test_without_a_writable_state_folder_the_dashboard_fails_closed(tmp_path):
    web = create_app(AiCoreClient(DEAD, mock=True), state_dir=tmp_path / "missing").test_client()
    assert web.get("/").status_code == 302 and web.get("/live").status_code == 401
    page = text(web.get("/login"))
    assert "Sign-in is not set up" in page and 'name="password"' not in page
    assert web.post("/login", data={"username": "admin", "password": "x"}).status_code == 503


def test_the_sidebar_names_the_user_and_offers_sign_out(tmp_path):
    web, _ = fresh(tmp_path)
    sign_in(web)
    html = text(web.get("/"))
    assert "Signed in as" in html and 'action="/logout"' in html and 'href="/admin"' in html


# ---- three.js (D-433) ---------------------------------------------------------------------------------------------------
def test_three_js_is_served_only_when_both_files_match_their_pins(tmp_path, monkeypatch):
    monkeypatch.delenv("DASHBOARD_THREE_DIR", raising=False)
    bad = tmp_path / "bad"
    bad.mkdir()
    for name in THREE_FILES:
        (bad / name).write_text("export const tampered = 1;\n")
    web = helpers.signed_in(AiCoreClient(DEAD, mock=True), three_dirs=[str(bad)])
    assert web.get("/vendor/three/three.module.js").status_code == 404
    assert "charts3d.js" not in text(web.get("/statistics")) and "The 3D view needs the three.js files" in text(web.get("/statistics"))
    assert web.get("/vendor/three/../app.py").status_code == 404 and web.get("/vendor/three/other.js").status_code == 404


def test_three_js_from_the_project_install_is_served_with_its_hash(monkeypatch):
    build = ROOT / "node_modules" / "three" / "build"
    if not (build / "three.module.js").exists():
        pytest.skip("node_modules/three is not installed in this checkout (see package.json)")
    monkeypatch.delenv("DASHBOARD_THREE_DIR", raising=False)
    web = helpers.signed_in(AiCoreClient(DEAD, mock=True), three_dirs=[str(build)])
    import hashlib
    for name, sha in THREE_FILES.items():
        r = web.get(f"/vendor/three/{name}")
        assert r.status_code == 200 and r.mimetype == "text/javascript" and hashlib.sha256(r.data).hexdigest() == sha
        assert "max-age" in r.headers["Cache-Control"]
    html = text(web.get("/statistics"))
    assert 'type="module" src="/static/charts3d.js"' in html and 'data-view-toggle="activity"' in html


# ---- Statistics and Techniques (D-432, D-434) ----------------------------------------------------------------------------
def chart_data(html: str, key: str) -> dict:
    raw = re.search(rf"data-chart3d=\"{key}\" data-chart3d-data='([^']*)'", html).group(1)
    return json.loads(raw.replace("&#34;", '"').replace("&quot;", '"').replace("&amp;", "&"))


def test_the_statistics_screen_counts_the_fetched_sessions():
    web = helpers.signed_in(AiCoreClient(DEAD, mock=True))
    html = text(web.get("/statistics"))
    n = len(FIXTURES["sessions"])
    assert f"<dt>Sessions in view</dt><dd>{n}</dd>" in html
    heat = chart_data(html, "activity")
    assert heat["kind"] == "heat" and len(heat["rows"]) == 7 and len(heat["cols"]) == 24 and heat["total"] == n
    for title in ("When sessions started", "Sessions per day", "What attackers were after", "Commands per session",
                  "Session length", "How sessions ended", "Most severe finding", "The numbers behind these charts"):
        assert title in html, title
    assert html.count('class="keynum-value"') <= 1 and "Mock data [SIM]" in html


def test_the_techniques_screen_groups_by_tactic_in_attack_order_and_links_to_the_sessions():
    web = helpers.signed_in(AiCoreClient(DEAD, mock=True))
    html = text(web.get("/techniques"))
    tactics = re.findall(r'<header class="tactic-head"><h2>([^<]+)</h2>', html)
    from dashboard import attack
    assert tactics and tactics == sorted(tactics, key=attack.tactic_rank)
    sky = chart_data(html, "skyline")
    assert sky["kind"] == "skyline" and sky["tactics"] == tactics and sky["bars"]
    assert 'href="/sessions?technique=T1033"' in html and "System Owner/User Discovery" in html
    assert FIXTURES["detections"]["version"] in html


def test_the_techniques_screen_says_when_ai_core_has_no_detections():
    c = AiCoreClient(DEAD, mock=True)
    orig = c._mock
    from dashboard.api_client import ApiError

    def no_route(path, params, raw):
        if path.endswith("/detections"):
            raise ApiError("404", 404)
        return orig(path, params, raw)
    c._mock = no_route
    web = helpers.signed_in(c)
    assert "needs the updated AI Core" in text(web.get("/techniques"))
    assert web.get("/statistics").status_code == 200 and "Needs the updated AI Core" in text(web.get("/statistics"))


# ---- session filters (D-431) ---------------------------------------------------------------------------------------------
def listed(html: str) -> list:
    return re.findall(r'<a class="row-link" href="/sessions/([^"]+)"', html)


def labels_of(sid: str) -> set:
    model = (FIXTURES["session"][sid].get("predictions") or [{}])[-1].get("predicted_labels") or []
    rules = FIXTURES["session"][sid]["detections"]["labels"]
    return set(model) | set(rules)


def test_the_attack_type_filter_matches_the_model_or_the_rules():
    web = helpers.signed_in(AiCoreClient(DEAD, mock=True))
    html = text(web.get("/sessions?type=Execution"))
    got = listed(html)
    want = [s["session_id"] for s in FIXTURES["sessions"] if "Execution" in labels_of(s["session_id"])]
    assert got == want and got and "Attack type: Execution" in html and "matching session" in html
    assert "the newest 1,000 classifications" in html


def test_filters_combine_and_each_tag_removes_only_its_filter():
    web = helpers.signed_in(AiCoreClient(DEAD, mock=True))
    html = text(web.get("/sessions?cmin=3&cmax=3&duration=lt1m"))
    want = [s["session_id"] for s in FIXTURES["sessions"] if s["command_count"] == 3 and filters.duration_of(s) < 60]
    assert listed(html) == want and want
    assert 'href="/sessions?cmax=3&amp;duration=lt1m"' in html or 'href="/sessions?duration=lt1m&amp;cmax=3"' in html
    assert "At least 3 commands" in html and "At most 3 commands" in html and "Duration: under 1 minute" in html


def test_the_date_and_technique_filters_and_an_empty_result():
    web = helpers.signed_in(AiCoreClient(DEAD, mock=True))
    day = FIXTURES["sessions"][0]["started_at"][:10]
    assert len(listed(text(web.get(f"/sessions?from={day}&to={day}")))) == sum(1 for s in FIXTURES["sessions"] if s["started_at"][:10] == day)
    assert "No session matches these filters." in text(web.get("/sessions?from=2001-01-01&to=2001-01-02"))
    got = listed(text(web.get("/sessions?technique=T1105")))
    assert got and all("T1105" in [d["technique"] for d in FIXTURES["session"][sid]["detections"]["detections"]] for sid in got)


def test_values_that_are_not_understood_are_ignored_with_a_note():
    web = helpers.signed_in(AiCoreClient(DEAD, mock=True))
    html = text(web.get("/sessions?cmin=abc&type=Nope&from=yesterday&technique=DROP"))
    assert "it is ignored" in html and len(listed(html)) == len(FIXTURES["sessions"][:200])


def test_the_live_block_and_the_status_tabs_keep_the_filters():
    web = helpers.signed_in(AiCoreClient(DEAD, mock=True))
    page = text(web.get("/sessions?type=Discovery&cmin=2"))
    live = text(web.get("/sessions/live?type=Discovery&cmin=2"))
    assert listed(page) == listed(live)
    assert re.search(r'href="/sessions\?status=closed&amp;[^"]*type=Discovery', page)
    assert '<form class="filter-bar"' in page and '<form class="filter-bar"' not in live   # typing is never redrawn


def test_attacker_controlled_text_stays_escaped_on_the_new_screens():
    c = AiCoreClient(DEAD, mock=True)
    det = json.loads(json.dumps(c._fixtures["detections"]))
    det["technique_examples"]["T1033"][0]["text"] = "<script>alert(1)</script> whoami"
    det["technique_names"]["T1033"] = "<img src=x onerror=alert(2)>"
    c._fixtures = {**c._fixtures, "detections": det}
    html = text(helpers.signed_in(c).get("/techniques"))
    assert "<script>alert(1)</script>" not in html and "<img src=x" not in html and "&lt;script&gt;" in html


INJECTIONS = ["admin' OR '1'='1", "admin'--", "' OR 1=1;--", '" OR ""="', "admin' /*", "admin\x00",
              "{{7*7}}", "admin; DROP TABLE users;--", "*)(uid=*))(|(uid=*"]


@pytest.mark.parametrize("payload", INJECTIONS)
def test_injection_style_input_signs_nobody_in(tmp_path, payload):
    """There is no SQL (or shell, LDAP or template evaluation) behind the sign-in: the user name is compared as a string
    and the password through its scrypt hash, so these are just wrong credentials."""
    web, store = fresh(tmp_path)
    for user, pw in ((payload, payload), ("admin", payload), (payload, helpers.TEST_PASSWORD)):
        r = web.post("/login", data={"csrf": csrf(web), "username": user, "password": pw})
        assert r.status_code == 401 and "49" not in text(r) and web.get("/").status_code == 302, (user, pw)
    assert store.verify("admin", helpers.TEST_PASSWORD)          # the account is untouched
