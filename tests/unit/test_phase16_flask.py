"""Phase 16 (redesign D-400): the Flask dashboard's four screens and the guide, against the fake AI Core API (the real read
API over a seeded database) and in mock mode.

Needs Flask (``dashboard/requirements.txt``): both project venvs skip this file with a reason; it runs in the dedicated test
environment and in CI's dashboard job (D-356)."""
import hashlib
import json
import re
from pathlib import Path

import pytest

pytest.importorskip("flask", reason="Flask is installed only in the dashboard image and the dedicated test venv (D-356)")

from dashboard import pages  # noqa: E402
from dashboard.api_client import AiCoreClient  # noqa: E402
from dashboard.app import CSP, POST_ROUTES, THREE_FILES, create_app  # noqa: E402
from tests import phase16_helpers as helpers  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
TOKEN = "t0ken-" + "x9" * 12
DEAD = "http://127.0.0.1:1"
CHIP = re.compile(r'<span class="evidence"[^>]*>(LAB|SIM)</span>')
URLS = {"overview": "/", "sessions": "/sessions", "session": f"/sessions/{helpers.A}", "statistics": "/statistics",
        "techniques": "/techniques", "agent": "/agent", "guide": "/guide"}
LIVE = ["/live", "/sessions/live", f"/sessions/{helpers.A}/live", "/statistics/live", "/techniques/live", "/agent/live"]


@pytest.fixture(scope="module")
def lab(tmp_path_factory):
    ctx = helpers.seed(tmp_path_factory.mktemp("p16flask"))
    ctx.token = TOKEN
    with helpers.serve(ctx) as url:
        yield url


@pytest.fixture
def web(lab):
    return helpers.signed_in(AiCoreClient(lab, token=TOKEN, mock=False))


@pytest.fixture
def mock_web():
    return helpers.signed_in(AiCoreClient(DEAD, mock=True))


def text(resp) -> str:
    return resp.get_data(as_text=True)


# ---- every screen, live and in mock mode ---------------------------------------------------------------------------------
def test_the_screens_the_guide_and_the_admin_page_are_in_the_menu():
    assert [p.endpoint for p in pages.PAGES] == ["overview", "sessions", "session", "statistics", "techniques", "agent", "guide"]
    assert [e for e, _ in pages.NAV] == ["overview", "sessions", "statistics", "techniques", "agent", "guide", "admin"]


@pytest.mark.parametrize("name", URLS)
def test_every_screen_renders_with_its_label_and_at_most_one_key_number(web, name):
    r = web.get(URLS[name])
    html = text(r)
    assert r.status_code == 200 and "<h1>" in html and CHIP.findall(html) == ["LAB"] and "Mock data" not in html
    assert html.count('class="keynum-value"') <= 1                                # at most one accent number per view
    assert 'aria-current="page"' in html and "Read-only view" not in html          # the menu marks the screen; owner: no sidebar sentence
    if name != "guide":
        assert 2 <= int(re.search(r'data-interval="(\d+)"', html).group(1)) <= 5   # AC16-5: live blocks refresh every 2-5 s


@pytest.mark.parametrize("path", LIVE)
def test_every_live_fragment_answers_alone(web, path):
    f = web.get(path)
    assert f.status_code == 200 and "<html" not in text(f) and re.fullmatch(r"\d\d:\d\d:\d\d", f.headers["X-Rendered-At"])


@pytest.mark.parametrize("name", URLS)
def test_every_screen_renders_in_mock_mode_and_says_it_is_simulated(mock_web, name):
    html = text(mock_web.get(URLS[name]))
    assert CHIP.findall(html) == ["SIM"] and "Mock data [SIM]" in html and "[LAB]" not in html


def test_an_unreachable_api_is_a_visible_failure_not_an_empty_page():
    c = helpers.signed_in(AiCoreClient(DEAD, token="", mock=False))
    for name in ("overview", "sessions", "session", "agent"):
        html = text(c.get(URLS[name]))
        assert 'class="notice fail"' in html and "AI Core is not answering" in html and "URLError" not in html and "keynum-value" not in html, name
    assert c.get("/guide").status_code == 200 and c.get("/healthz").json == {"status": "ok"}
    assert text(c.get("/sessions/live")).count("notice fail") == 1


def test_an_unknown_session_and_an_unknown_path_say_so(web):
    assert "AI Core has no record of this." in text(web.get("/sessions/no-such-session"))
    assert "This is not a valid session ID." in text(web.get("/sessions/bad%20id"))
    r = web.get("/nope")
    assert r.status_code == 404 and "This page does not exist." in text(r)


def test_the_ten_phase_16_addresses_redirect_to_their_new_screen(web):
    expected = {"/platform-health": "/", "/ml-intent-results": "/", "/live-sessions": "/sessions", "/reports": "/sessions",
                "/containment": "/sessions?status=contained", "/rl-agent": "/agent", "/deception-effects": "/agent",
                "/experiment-metrics": "/agent", f"/session-detail?session={helpers.A}": f"/sessions/{helpers.A}",
                f"/rl-decisions?session={helpers.B}": f"/sessions/{helpers.B}", "/session-detail?session=<x>": "/sessions"}
    for old, new in expected.items():
        r = web.get(old)
        assert r.status_code == 302 and r.headers["Location"].endswith(new), (old, r.headers.get("Location"))


# ---- what the analyst must read -----------------------------------------------------------------------------------------
def test_the_overview_answers_what_is_happening(web):
    html = text(web.get("/"))
    assert "Sessions in the last 24 hours" in html and "Acting and learning" in html and "Rules only (the model is not available)" in html
    alerts = html[html.index('id="alerts-title"'):html.index("</section>", html.index('id="alerts-title"'))]
    assert "Blocking the source 10.77.10.20 failed" in alerts and "Block failed" in alerts         # D-437: the failed block is an alert
    assert 'class="notice fail"' not in html and f'href="/sessions/{helpers.C}"' in alerts
    assert "Sessions started per hour, last 24 hours [LAB]" in html and "What attackers were after" in html
    assert html.count('class="row-link"') == 8 and "All sessions (29)" in html


def test_the_session_screen_tells_the_story_in_order(web):
    html = text(web.get(f"/sessions/{helpers.A}"))
    assert "Session from 10.77.10.20" in html
    assert ("5 commands typed over 40 s. The fallback rules (model unavailable) label it Discovery, Execution; the technique "
            "rules found Discovery, Execution (both: Discovery, Execution). The deception changed 2 times, last to High "
            "engagement. Not contained.") in html                  # D-428: both sides of the hybrid classification
    story = re.findall(r'<li class="story-(\w+)[^"]*">.*?<span>(.*?)</span></li>', html, re.S)
    texts = [re.sub(r"<[^>]+>", "", t) for _, t in story]
    assert texts.index("uname -a") < texts.index("Deception switched to Decoy files") < texts.index("Decision 1: Decoy files, applied")
    assert "Decoy file opened: /root/.aws/credentials" in texts and texts[-1] == "Session closed"
    assert "Session timeline [LAB]" in html and 'class="dec-on"' in html and 'class="dec-off"' in html


def test_accepted_is_never_shown_as_applied_and_the_pending_result_is_pending(web):
    html = text(web.get(f"/sessions/{helpers.A}"))
    assert "Decision 4: Breadcrumbs, sent, not yet confirmed" in html and "Decision 2: High engagement, failed" in html
    assert html.count("Applied (read-back confirmed)") == 2 and html.count("Accepted, not yet confirmed applied") == 1   # technical table
    assert "pending (no final result yet)" in html and "switch_limit" in html


def test_identical_decisions_are_one_line_and_shadow_decisions_have_no_reward(web):
    html = text(web.get(f"/sessions/{helpers.B}"))
    assert "Decisions 1 to 2: Decoy files, not sent (the agent is only observing)" in html
    assert "observing only: 2 decisions, nothing sent" in html
    assert html.count("no reward: shadow") == 2 and "Not submitted: shadow mode records the choice and never sends it" in html


def test_the_technical_details_keep_state_permitted_set_actions_epsilon_and_latency(web):
    html = text(web.get(f"/sessions/{helpers.A}"))
    tech = html[html.index('<details class="tech">'):]
    for needle in ("PAYLOAD / AUTOMATED_LIKE / PROGRESSED / YES / LURE / RISKY", "5 PROFILE_D_DECOY_RICH", "explored", "greedy",
                   "Decided to applied", "Decided to effect event", "400 ms", helpers.A):
        assert needle in tech, needle


def test_a_failed_block_is_a_failure_even_when_the_disconnect_worked(web):
    html = text(web.get(f"/sessions/{helpers.C}"))
    assert 'chip fail' in html and "Block failed" in html and "Disconnect verified" in html and "The block and the disconnect are separate results." in html
    assert "Contained: block failed, disconnect verified." in html
    listed = text(web.get("/sessions?status=contained"))
    assert helpers.C in listed and helpers.E in listed and helpers.A not in listed


def test_harmless_and_the_rules_only_limits_are_explained(web):
    sim0 = "f00000000001"                                              # classified Discovery, Harmless by the model
    html = text(web.get(f"/sessions/{sim0}"))
    assert "Harmless is a label that often appears next to attack labels. It does not mean the session was benign." in html
    rules = text(web.get(f"/sessions/{helpers.A}"))
    assert "rules never give Impact, Other or Harmless and carry no probabilities" in rules
    guide = text(web.get("/guide"))
    assert "it does not mean benign" in guide and "A decision counts as" in guide and "a failed block is a failure" in guide


def test_the_agent_screen_explains_mode_policy_choices_and_effects(web):
    html = text(web.get("/agent"))
    assert "Acting and learning: decisions go to the honeypot and the agent updates its table" in html and "Policy: the trained agent." in html
    assert "It explores 20 % of the time." in html and "Rolling mean (20)" in html and "<polyline" in html
    assert "Effect of each deception" in html and "Decoy files" in html and "fake credential and data files to find" in html
    assert "Campaign and comparison results (Phase 13C, Phase 19)" in html
    tech = html[html.index('<details class="tech">'):]
    assert helpers.SHA["table"] in tech and helpers.SHA["payload"] in tech and "cdp-permitted-actions-v1, valid, sha256 dfa410c52593..." in tech
    assert "{&#39;" not in html


def test_capped_lists_are_disclosed(mock_web, monkeypatch):
    assert "older ones are not included" not in text(mock_web.get("/sessions"))
    monkeypatch.setitem(pages.LIMITS, "sessions", 5)
    assert "newest 5 sessions of 29" in text(mock_web.get("/sessions"))
    assert re.search(r'keynum-value">5\+<', text(mock_web.get("/")))                 # the 24-hour count says it is a floor
    monkeypatch.setitem(pages.LIMITS, "transitions", 4)
    assert "newest 4 closed transitions" in text(mock_web.get("/agent"))


# ---- security ------------------------------------------------------------------------------------------------------------
def test_attacker_controlled_text_is_escaped():
    c = AiCoreClient(DEAD, mock=True)
    real_session, real_events = c.session, c.events
    c.session = lambda sid: {**real_session(sid), "source_ip": '"><img src=x onerror=alert(1)>'}
    c.events = lambda sid, limit=500: [{**e, "raw_event": {**e["raw_event"], "input": "<script>alert(1)</script>"}}
                                       if e["source_event_type"] == "cowrie.command.input" else e for e in real_events(sid, limit)]
    html = text(helpers.signed_in(c).get(f"/sessions/{helpers.A}"))
    assert "<script>alert(1)</script>" not in html and "&lt;script&gt;alert(1)&lt;/script&gt;" in html and "<img src=x" not in html


def test_responses_carry_the_security_headers_and_no_inline_script_or_style(web):
    for path in ("/", "/live", "/nope", "/healthz", "/tokens.css", "/static/dashboard.css"):
        r = web.get(path)
        assert r.headers["Content-Security-Policy"] == CSP and r.headers["X-Content-Type-Options"] == "nosniff", path
        assert r.headers["Referrer-Policy"] == "no-referrer"
    assert web.get("/").headers["Cache-Control"] == "no-store"
    for url in list(URLS.values()) + ["/admin", "/sessions?type=Discovery&cmin=1"]:
        html = text(web.get(url))
        assert not re.search(r"<script(?![^>]*\bsrc=)", html) and not re.search(r"\sstyle=", html) and not re.search(r"\son[a-z]+=", html), url


def test_only_the_sign_in_routes_accept_a_post_and_none_reaches_ai_core(web, tmp_path):
    """D-430 amends D-359: GET only, except the dashboard's own sign-in, sign-out and password change."""
    app = create_app(AiCoreClient(DEAD, mock=True), state_dir=tmp_path)
    posting = {rule.rule for rule in app.url_map.iter_rules() if rule.methods - {"GET", "HEAD", "OPTIONS"}}
    assert posting == POST_ROUTES == {"/login", "/logout", "/admin/password"}
    assert all(rule.methods - {"GET", "HEAD", "OPTIONS"} == {"POST"} for rule in app.url_map.iter_rules() if rule.rule in posting)
    assert web.post("/").status_code == 405 and web.delete("/sessions").status_code == 405


def test_the_api_token_never_reaches_the_browser(lab, web):
    seen = [web.get("/static/live.js"), web.get("/static/theme.js"), web.get("/static/dashboard.css"), web.get("/tokens.css")]
    seen += [web.get(u) for u in list(URLS.values()) + LIVE] + [web.get(f"/reports/{helpers.RID}/download/pdf")]
    for r in seen:
        assert TOKEN not in text(r) and TOKEN not in str(r.headers) and lab not in text(r), r.request.path
    wrong = helpers.signed_in(AiCoreClient(lab, token="wrong", mock=False))
    assert "AI Core answered with an error: AI Core answered 401" in text(wrong.get("/")) and TOKEN not in text(wrong.get("/"))


# ---- reports: PDF and STIX through the API only ---------------------------------------------------------------------------
def test_pdf_and_stix_downloads_are_streamed_from_the_api(web):
    pdf = web.get(f"/reports/{helpers.RID}/download/pdf")
    assert pdf.status_code == 200 and pdf.mimetype == "application/pdf" and pdf.data.startswith(b"%PDF")
    assert pdf.headers["Content-Disposition"] == f'attachment; filename="{helpers.RID}.pdf"'
    stix = web.get(f"/reports/{helpers.RID}/download/stix")
    assert stix.status_code == 200 and stix.mimetype == "application/stix+json" and json.loads(stix.data)["type"] == "bundle"
    assert stix.headers["Content-Disposition"] == f'attachment; filename="{helpers.RID}.stix.json"'
    page = text(web.get(f"/sessions/{helpers.A}"))
    assert f"/reports/{helpers.RID}/download/pdf" in page and f"/reports/{helpers.RID}/download/stix" in page and "btn primary" in page
    assert "No report yet." in text(web.get(f"/sessions/{helpers.B}"))


def test_a_report_generated_by_the_phase_17_service_downloads_intact(tmp_path):
    """The real PDF and STIX writers behind the real read API, streamed by the Flask route and offered on the session screen."""
    from ai_core.persistence import connect
    from ai_core.reports import pdf, stix
    from ai_core.reports.service import ReportService
    ctx = helpers.seed(tmp_path)
    conn = connect(ctx.database_path)
    made = ReportService(conn, ctx.report_dir).generate(helpers.B)
    conn.close()
    with helpers.serve(ctx) as url:
        web = helpers.signed_in(AiCoreClient(url, token="", mock=False))
        got_pdf = web.get(f"/reports/{made['report_id']}/download/pdf").data
        got_stix = web.get(f"/reports/{made['report_id']}/download/stix").data
        page = text(web.get(f"/sessions/{helpers.B}"))
    words = pdf.extract_text(got_pdf)
    assert got_pdf.startswith(b"%PDF") and "10.77.10.20" in words and helpers.B in words and "cdp-report-v5" in words
    assert stix.validate_bundle(json.loads(got_stix)) == []
    assert made["report_id"] in page and hashlib.sha256(got_pdf).hexdigest() != hashlib.sha256(got_stix).hexdigest()


def test_download_refuses_bad_ids_and_formats_and_reports_api_failures(web, lab):
    for path in ("/reports/../../etc/passwd/download/pdf", "/reports/not-a-uuid/download/pdf", f"/reports/{helpers.RID}/download/exe"):
        assert web.get(path).status_code == 404, path
    assert web.get("/reports/00000000-0000-4000-8000-000000000000/download/pdf").status_code == 404     # AI Core's own 404
    down = helpers.signed_in(AiCoreClient(DEAD, token="", mock=False))
    assert down.get(f"/reports/{helpers.RID}/download/pdf").status_code == 502


# ---- the theme system ----------------------------------------------------------------------------------------------------
def test_light_dark_and_system_are_wired_through_tokens_and_one_script(web):
    html = text(web.get("/"))
    assert '<html lang="en" data-theme="system">' in html
    assert html.index("theme.js") < html.index("tokens.css") < html.index("dashboard.css")        # applied before first paint
    assert re.findall(r'data-theme-choice="(\w+)"', html) == ["system", "light", "dark"]
    assert all(f'aria-label="{n} appearance"' in html for n in ("System", "Light", "Dark"))      # icon buttons keep a name
    css = text(web.get("/tokens.css"))
    assert ':root[data-theme="dark"]' in css and ':root[data-theme="light"]' in css and "prefers-color-scheme:dark" in css
    from dashboard import tokens
    assert all(v in css for v in list(tokens.LIGHT.values()) + list(tokens.DARK.values()))
    js = text(web.get("/static/theme.js"))
    assert '"cdp-theme"' in js and "localStorage" in js and "data-theme" in js and "prefers-color-scheme" not in js   # System is CSS's job
    assert "var(--" in text(web.get("/static/dashboard.css")) and web.get("/static/live.js").status_code == 200


def test_fonts_are_served_and_the_personal_use_restriction_is_documented(web):
    for name in ("SourceSerif4-Variable.ttf", "SaltBlackCombat-Regular.ttf"):
        assert web.get(f"/static/fonts/{name}").data[:4] in (b"\x00\x01\x00\x00", b"true", b"OTTO"), name
    css = text(web.get("/static/dashboard.css"))
    assert "/static/fonts/SourceSerif4-Variable.ttf" in css and "Cinzel" not in css
    licences = (ROOT / "dashboard/static/fonts/LICENSES.txt").read_text("utf-8")
    assert "personal use" in licences and "Salt Black Combat" in licences and "Source Serif 4" in licences and "owner" in licences


# ---- deployment files ----------------------------------------------------------------------------------------------------
def test_dockerfile_requirements_and_compose_describe_a_flask_service():
    docker = (ROOT / "dashboard/Dockerfile").read_text("utf-8")
    reqs = [ln.strip() for ln in (ROOT / "dashboard/requirements.txt").read_text("utf-8").splitlines() if ln.strip() and not ln.startswith("#")]
    assert all(re.fullmatch(r"[A-Za-z0-9_.-]+==\d+(\.\d+)*", r) for r in reqs) and {r.split("==")[0] for r in reqs} == {"flask", "waitress"}
    assert "streamlit" not in (docker + "".join(reqs)).lower() and "waitress-serve" in docker and "dashboard.app:create_app" in docker
    assert "HEALTHCHECK" in docker and "/healthz" in docker and "USER 1000:1000" in docker and "EXPOSE 8501" in docker
    compose = (ROOT / "compose.yaml").read_text("utf-8")
    service = compose[compose.index("\n  dashboard:"):compose.index("\nnetworks:")]
    assert "${DASHBOARD_BIND_IP:?" in service and ':8501:8501"' in service and "read_only: true" in service and "cap_drop" in service
    assert "streamlit" not in service.lower() and "management_plane" in service



# ---- D-437: the Alerts card -----------------------------------------------------------------------------------------------
def test_the_alerts_card_lists_failed_blocks_newest_first_and_live_problems_on_top():
    from datetime import datetime, timezone
    now = datetime(2026, 12, 25, 12, 0, tzinfo=timezone.utc)
    rows = [{"block_status": "failed", "source_ip": "10.77.10.20", "session_id": f"s{i}", "trigger_id": "T-PF",
             "disconnect_status": "verified", "created_at": f"2026-12-{10 + i:02d}T10:00:00Z",
             "detail_json": {"block": {"code": "executor_unreachable"}, "reason": "port forwarding attempted"}} for i in range(7)]
    rows.append({"block_status": "verified", "session_id": "ok", "created_at": "2026-12-24T10:00:00Z"})
    a = pages.alerts({"controller_status": "unreachable"}, rows, now)
    assert a["count"] == 8 and a["failed_blocks"] == 7 and a["older"] == 2 and len(a["items"]) == 6
    assert a["items"][0]["kind"] == "live" and [i["session_id"] for i in a["items"][1:]] == ["s6", "s5", "s4", "s3", "s2"]
    first = a["items"][1]
    assert first["text"] == "Blocking the source 10.77.10.20 failed: the firewall executor did not answer. Disconnect verified."
    assert first["why"] == "port forwarding attempted" and first["when"] == "Dec 16, 10:00 UTC" and not first["new"]
    assert pages.alerts({}, [], now) == {"items": [], "count": 0, "older": 0, "failed_blocks": 0}
    fresh = pages.alerts({}, [{**rows[0], "created_at": "2026-12-25T09:00:00Z"}], now)
    assert fresh["items"][0]["new"]


def test_the_overview_says_when_there_is_no_alert(tmp_path):
    c = AiCoreClient(DEAD, mock=True)
    c._fixtures = {**c._fixtures, "containments": [x for x in c._fixtures["containments"] if x["block_status"] != "failed"]}
    html = text(helpers.signed_in(c).get("/"))
    assert "No alerts." in html and 'class="badge badge-ok">None<' in html and "Block failed" not in html
