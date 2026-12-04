"""Phase 16: the Flask dashboard against the fake AI Core API (the real read API over a seeded database) and in mock mode.

Needs Flask (``dashboard/requirements.txt``): both project venvs skip this file with a reason; it runs in the dedicated test
environment and in CI's dashboard job (D-356)."""
import json
import re
from pathlib import Path

import pytest

pytest.importorskip("flask", reason="Flask is installed only in the dashboard image and the dedicated test venv (D-356)")

from dashboard import pages  # noqa: E402
from dashboard.api_client import AiCoreClient  # noqa: E402
from dashboard.app import CSP, create_app  # noqa: E402
from tests import phase16_helpers as helpers  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
TOKEN = "t0ken-" + "x9" * 12
DEAD = "http://127.0.0.1:1"


@pytest.fixture(scope="module")
def lab(tmp_path_factory):
    ctx = helpers.seed(tmp_path_factory.mktemp("p16flask"))
    ctx.token = TOKEN
    with helpers.serve(ctx) as url:
        yield url


@pytest.fixture
def web(lab):
    return create_app(AiCoreClient(lab, token=TOKEN, mock=False)).test_client()


@pytest.fixture
def mock_web():
    return create_app(AiCoreClient(DEAD, mock=True)).test_client()


def text(resp) -> str:
    return resp.get_data(as_text=True)


# ---- every page, live and in mock mode ---------------------------------------------------------------------------
@pytest.mark.parametrize("page", pages.PAGES, ids=lambda p: p.slug)
def test_every_page_and_its_live_fragment_render(web, page):
    r = web.get("/" + page.slug)
    html = text(r)
    assert r.status_code == 200 and f"<h1>{page.title}</h1>" in html and "[LAB]" in html and "Mock data" not in html
    assert html.count('class="keynum-value"') == 1                               # one accent number per view
    assert 2 <= int(re.search(r'data-interval="(\d+)"', html).group(1)) <= 5      # AC16-5: live blocks refresh every 2-5 s
    assert f'data-src="/{page.slug}/live"' in html
    f = web.get(f"/{page.slug}/live")
    assert f.status_code == 200 and "<html" not in text(f) and re.fullmatch(r"\d\d:\d\d:\d\d", f.headers["X-Rendered-At"])


@pytest.mark.parametrize("page", pages.PAGES, ids=lambda p: p.slug)
def test_every_page_renders_in_mock_mode_and_says_it_is_simulated(mock_web, page):
    html = text(mock_web.get("/" + page.slug))
    assert "[SIM]" in html and "Mock data [SIM]" in html and "[LAB]" not in html


def test_an_unreachable_api_is_a_visible_failure_not_an_empty_page():
    c = create_app(AiCoreClient(DEAD, token="", mock=False)).test_client()
    for page in pages.PAGES:
        html = text(c.get("/" + page.slug))
        assert 'class="notice fail"' in html and "AI Core API: AI Core unreachable" in html and "keynum-value" not in html, page.slug
    assert c.get("/healthz").json == {"status": "ok"}                              # liveness does not depend on AI Core
    assert text(c.get("/live-sessions/live")).count("notice fail") == 1


def test_the_index_redirects_and_an_unknown_path_is_a_404_page(web):
    assert web.get("/").headers["Location"].endswith("/platform-health")
    r = web.get("/nope")
    assert r.status_code == 404 and "This page does not exist." in text(r)


# ---- what the analyst must read -----------------------------------------------------------------------------------
def test_accepted_is_never_shown_as_applied_and_the_pending_result_is_pending(web):
    html = text(web.get(f"/session-detail?session={helpers.A}"))
    assert html.count("Applied (read-back confirmed)") == 2                         # the two decisions with a final applied result
    assert html.count("Accepted, not yet confirmed applied") == 1 and "pending (no final result yet)" in html
    assert html.count("Failed") >= 1 and "switch_limit" in html                    # the rejected switch, with its code
    assert "Reward components of closed transitions" in html and "+2.00" in html   # engagement of the first closed window


def test_decisions_show_state_permitted_set_actions_mode_epsilon_and_latency(web):
    html = text(web.get(f"/rl-decisions?session={helpers.A}"))
    for needle in ("PAYLOAD / AUTOMATED_LIKE / PROGRESSED / YES / LURE / RISKY", "5 PROFILE_D_DECOY_RICH", "3 PROFILE_B_HIGH_ENGAGEMENT",
                   "act-learn", "explored", "greedy", "Decided to applied", "Decided to effect event", "400 ms"):
        assert needle in html, needle
    assert "<td>0</td>" in html or "<td>0 " in html                                # the permitted set {0} of the forced decision


def test_shadow_decisions_have_no_reward(web):
    html = text(web.get(f"/rl-decisions?session={helpers.B}"))
    assert html.count("no reward: shadow") == 2 and "Not submitted" in html


def test_a_failed_block_is_a_failure_even_when_the_disconnect_worked(web):
    html = text(web.get("/containment"))
    failed_row = next(r for r in html.split("<tr>") if helpers.C in r)
    assert 'chip fail' in failed_row and "Block failed" in failed_row and "Disconnect verified" in failed_row
    assert "executor_unreachable" in failed_row and "<td>no</td>" in failed_row
    ok_row = next(r for r in html.split("<tr>") if helpers.E in r)
    assert "Block verified" in ok_row and "chip fail" not in ok_row


def test_harmless_and_the_rule_fallback_limits_are_explained(web):
    html = text(web.get("/ml-intent-results"))
    assert "does not mean benign" in html and "23-rule fallback" in html and "Rule fallback" in html and "DistilBERT" in html


def test_the_agent_page_shows_identity_counters_checkpoint_and_the_learning_curve(web):
    html = text(web.get("/rl-agent"))
    assert helpers.SHA["table"] in html and helpers.SHA["payload"] in html and helpers.SHA["config"] in html
    assert "cdp-adaptive-state-v1" in html and "act-learn" in html and "decisions_act-learn" in html
    assert "Rolling mean (20)" in html and "[LAB]" in html and "<polyline" in html and "episode 25" in html


def test_deception_effects_count_windows_and_events(web):
    html = text(web.get(f"/deception-effects?session={helpers.A}"))
    assert "Windows with engagement" in html and "PROFILE_D_DECOY_RICH" in html
    assert "decoy_access" in html and "download_simulated" in html and "inconsistency" in html


def test_sampled_events_are_fetched_once_per_ttl(lab):
    c = AiCoreClient(lab, token=TOKEN, mock=False)
    calls = []
    real = c.events
    c.events = lambda *a, **k: (calls.append(a), real(*a, **k))[1]
    web = create_app(c).test_client()
    web.get("/deception-effects")
    first = len(calls)
    web.get("/deception-effects/live")
    assert first >= pages.SAMPLE and len(calls) == first + 1                       # the selected session only; the sample is cached


def test_experiment_metrics_say_plainly_that_no_experiment_data_is_served(web):
    html = text(web.get("/experiment-metrics"))
    assert "No Phase 13C or Phase 19 result is available through the AI Core API" in html and "Nothing on this page is an experiment result" in html


def test_selection_keeps_to_known_ids_and_ignores_garbage(web):
    assert helpers.B in text(web.get(f"/session-detail?session={helpers.B}"))
    html = text(web.get("/session-detail?session=<script>alert(1)</script>"))
    assert "<script>alert" not in html and web.get("/live-sessions?status=bogus").status_code == 200


# ---- security ------------------------------------------------------------------------------------------------------
def test_attacker_controlled_text_is_escaped(mock_web):
    c = AiCoreClient(DEAD, mock=True)
    real = c.session
    c.session = lambda sid: {**real(sid), "commands": ["<script>alert(1)</script>"], "source_ip": '"><img src=x onerror=alert(1)>'}
    html = text(create_app(c).test_client().get(f"/session-detail?session={helpers.A}"))
    assert "<script>alert(1)</script>" not in html and "&lt;script&gt;alert(1)&lt;/script&gt;" in html and "<img src=x" not in html


def test_responses_carry_the_security_headers_and_no_inline_script_or_style(web):
    for path in ("/platform-health", "/platform-health/live", "/nope", "/healthz", "/tokens.css", "/static/dashboard.css"):
        r = web.get(path)
        assert r.headers["Content-Security-Policy"] == CSP and r.headers["X-Content-Type-Options"] == "nosniff", path
        assert r.headers["Referrer-Policy"] == "no-referrer"
    assert web.get("/platform-health").headers["Cache-Control"] == "no-store"
    for page in pages.PAGES:
        html = text(web.get("/" + page.slug))
        assert not re.search(r"<script(?![^>]*\bsrc=)", html) and not re.search(r"\sstyle=", html) and not re.search(r"\son[a-z]+=", html), page.slug


def test_only_get_routes_exist_and_a_post_is_refused(web):
    app = create_app(AiCoreClient(DEAD, mock=True))
    assert all(rule.methods <= {"GET", "HEAD", "OPTIONS"} for rule in app.url_map.iter_rules())
    assert web.post("/platform-health").status_code == 405 and web.delete("/containment").status_code == 405


def test_the_api_token_never_reaches_the_browser(lab, web):
    seen = [web.get("/static/live.js"), web.get("/static/theme.js"), web.get("/static/dashboard.css"), web.get("/tokens.css")]
    for page in pages.PAGES:
        seen += [web.get("/" + page.slug), web.get(f"/{page.slug}/live")]
    seen.append(web.get(f"/reports/{helpers.RID}/download/pdf"))
    for r in seen:
        assert TOKEN not in text(r) and TOKEN not in str(r.headers) and lab not in text(r), r.request.path
    wrong = create_app(AiCoreClient(lab, token="wrong", mock=False)).test_client()
    assert "answered 401" in text(wrong.get("/platform-health")) and TOKEN not in text(wrong.get("/platform-health"))


# ---- reports: PDF and STIX through the API only ---------------------------------------------------------------------
def test_pdf_and_stix_downloads_are_streamed_from_the_api(web):
    pdf = web.get(f"/reports/{helpers.RID}/download/pdf")
    assert pdf.status_code == 200 and pdf.mimetype == "application/pdf" and pdf.data.startswith(b"%PDF")
    assert pdf.headers["Content-Disposition"] == f'attachment; filename="{helpers.RID}.pdf"'
    stix = web.get(f"/reports/{helpers.RID}/download/stix")
    assert stix.status_code == 200 and stix.mimetype == "application/stix+json" and json.loads(stix.data)["type"] == "bundle"
    assert stix.headers["Content-Disposition"] == f'attachment; filename="{helpers.RID}.stix.json"'
    page = text(web.get("/reports"))
    assert f"/reports/{helpers.RID}/download/pdf" in page and f"/reports/{helpers.RID}/download/stix" in page and "btn primary" in page


def test_a_report_generated_by_the_phase_17_service_downloads_intact(tmp_path):
    """The real PDF and STIX writers (Phase 17 code, untouched) behind the real read API, streamed by the Flask route."""
    from ai_core.persistence import connect
    from ai_core.reports import pdf, stix
    from ai_core.reports.service import ReportService
    ctx = helpers.seed(tmp_path)
    conn = connect(ctx.database_path)
    made = ReportService(conn, ctx.report_dir).generate(helpers.B)
    conn.close()
    with helpers.serve(ctx) as url:
        web = create_app(AiCoreClient(url, token="", mock=False)).test_client()
        got_pdf = web.get(f"/reports/{made['report_id']}/download/pdf").data
        got_stix = web.get(f"/reports/{made['report_id']}/download/stix").data
        listed = text(web.get(f"/reports?report={made['report_id']}"))
    assert got_pdf.startswith(b"%PDF") and "10.77.10.20" in pdf.extract_text(got_pdf) and helpers.B in pdf.extract_text(got_pdf)
    assert stix.validate_bundle(json.loads(got_stix)) == []
    import hashlib
    assert hashlib.sha256(got_pdf).hexdigest() in listed and hashlib.sha256(got_stix).hexdigest() in listed   # the hashes the page shows


def test_download_refuses_bad_ids_and_formats_and_reports_api_failures(web, lab):
    for path in ("/reports/../../etc/passwd/download/pdf", "/reports/not-a-uuid/download/pdf", f"/reports/{helpers.RID}/download/exe"):
        assert web.get(path).status_code == 404, path
    assert web.get("/reports/00000000-0000-4000-8000-000000000000/download/pdf").status_code == 404     # AI Core's own 404
    down = create_app(AiCoreClient(DEAD, token="", mock=False)).test_client()
    assert down.get(f"/reports/{helpers.RID}/download/pdf").status_code == 502


# ---- the theme system ----------------------------------------------------------------------------------------------
def test_light_dark_and_system_are_wired_through_tokens_and_one_script(web):
    html = text(web.get("/platform-health"))
    assert '<html lang="en" data-theme="system">' in html
    assert html.index("theme.js") < html.index("tokens.css") < html.index("dashboard.css")        # applied before first paint
    assert [m for m in re.findall(r'data-theme-choice="(\w+)"', html)] == ["system", "light", "dark"]
    css = text(web.get("/tokens.css"))
    assert ':root[data-theme="dark"]' in css and ':root[data-theme="light"]' in css and "prefers-color-scheme:dark" in css
    from dashboard import tokens
    assert all(v in css for v in list(tokens.LIGHT.values()) + list(tokens.DARK.values()))
    js = text(web.get("/static/theme.js"))
    assert '"cdp-theme"' in js and "localStorage" in js and "data-theme" in js and "prefers-color-scheme" not in js   # System is CSS's job
    assert "var(--" in text(web.get("/static/dashboard.css")) and web.get("/static/live.js").status_code == 200


def test_fonts_are_served_and_the_personal_use_restriction_is_documented(web):
    for name in ("Cinzel-Variable.ttf", "SaltBlackCombat-Regular.ttf"):
        assert web.get(f"/static/fonts/{name}").data[:4] in (b"\x00\x01\x00\x00", b"true", b"OTTO"), name
    licences = (ROOT / "dashboard/static/fonts/LICENSES.txt").read_text("utf-8")
    assert "personal use" in licences and "Salt Black Combat" in licences and "owner" in licences


# ---- deployment files ----------------------------------------------------------------------------------------------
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


def test_capped_lists_are_disclosed_and_the_policy_is_readable(mock_web, monkeypatch):
    html = text(mock_web.get("/rl-agent"))
    assert "cdp-permitted-actions-v1, valid, sha256 dfa410c52593..." in html and "{&#39;" not in html and "&#34;permitted" not in html
    for key, path, needle in (("sessions", "/live-sessions", "newest 5 sessions of 29"), ("reports", "/reports", "newest 1 reports"),
                              ("predictions", "/ml-intent-results", "newest 3 classifications"),
                              ("transitions", "/deception-effects", "newest 4 closed transitions"),
                              ("recent_transitions", "/rl-decisions", "newest 2 closed transitions")):
        assert "older ones are not included" not in text(mock_web.get(path)), path
        monkeypatch.setitem(pages.LIMITS, key, int(re.search(r"newest (\d+)", needle).group(1)))
        assert needle in text(mock_web.get(path)), (path, needle)
