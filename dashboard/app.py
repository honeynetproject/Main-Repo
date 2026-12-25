"""CDP dashboard (playbook Phase 16, D-008, D-181, D-350, D-356): a Flask application.

    waitress-serve --listen=0.0.0.0:8501 --call dashboard.app:create_app          # the image's command
    DASHBOARD_MOCK=1 DASHBOARD_STATE_DIR=/some/dir python -m flask --app dashboard.app:create_app run   # development [SIM]

Read-only towards AI Core: every value comes from the AI Core read API (``AI_CORE_API_URL``) or, with ``DASHBOARD_MOCK=1``,
from recorded fixtures [SIM]. The API client has GET calls only, so no control can request an action, a block or a
disconnect; nothing here runs a model. The AI Core token stays in this process: the browser never sees it, and report
downloads are streamed through here. Bound to the management NIC only by compose (``DASHBOARD_BIND_IP``).

Sign-in (D-430): every page, live block and download needs a signed-in administrator (``dashboard/auth.py``). The only
POST routes are the dashboard's own sign-in, sign-out and password change; none of them reaches AI Core. Without a
writable ``DASHBOARD_STATE_DIR`` the dashboard fails closed: it shows only the sign-in page, which says why.

three.js (D-433) is served from the project's npm install (``node_modules/three/build``, copied into the image as
``/app/vendor/three``), only the two pinned files and only when their SHA-256 matches.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Optional

from flask import Flask, Response, abort, redirect, render_template, request, session, url_for
from markupsafe import Markup

from dashboard import auth, charts, format as fmt, pages, tokens
from dashboard.api_client import AiCoreClient, ApiError

CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; font-src 'self'; img-src 'self'; connect-src 'self'; "
       "base-uri 'none'; form-action 'self'; frame-ancestors 'none'")
DOWNLOADS = {"pdf": ("application/pdf", "pdf"), "stix": ("application/stix+json;version=2.1", "stix.json")}
# three@0.187.0 (package-lock.json); the build files, unchanged from the npm tarball
THREE_FILES = {"three.module.js": "104f56145899722094556490d787aae0617cc2fc3382f31df02d724ea1aee341",
               "three.core.js": "613e370f76638fdef83926642bf256dc9615684922de1ce1f63a8583e5d78578"}
THREE_DIRS = ("/app/vendor/three", str(Path(__file__).resolve().parents[1] / "node_modules" / "three" / "build"))
PUBLIC = frozenset({"login", "healthz", "static", "tokens_css", "three"})
POST_ROUTES = frozenset({"/login", "/logout", "/admin/password"})          # D-430: the only routes that accept POST
ADMIN_PAGE = SimpleNamespace(endpoint="admin", title="Admin", nav="admin", live=False, refresh=None)
LOGIN_PAGE = SimpleNamespace(endpoint="login", title="Sign in", nav=None, live=False, refresh=None)


def load_three(dirs=None) -> dict:
    """The three.js files from the first folder that holds both with the pinned SHA-256, or {} (the pages then draw
    their flat charts only)."""
    extra = os.environ.get("DASHBOARD_THREE_DIR")
    for d in ([extra] if extra else []) + list(dirs or THREE_DIRS):
        try:
            files = {n: (Path(d) / n).read_bytes() for n in THREE_FILES}
        except OSError:
            continue
        if all(hashlib.sha256(files[n]).hexdigest() == h for n, h in THREE_FILES.items()):
            return files
    return {}


def create_app(client: Optional[AiCoreClient] = None, *, state_dir=None, store: Optional[auth.AccountStore] = None,
               three_dirs=None) -> Flask:
    app = Flask(__name__)
    x = pages.Ctx(client or AiCoreClient())
    store = store or auth.AccountStore(state_dir if state_dir is not None else os.environ.get("DASHBOARD_STATE_DIR"))
    store.setup()
    throttle = auth.Throttle()
    three_files = load_three(three_dirs)
    app.secret_key = store.secret_key() or secrets.token_bytes(32)      # no key: nobody can sign in anyway
    app.config.update(SESSION_COOKIE_NAME="cdp_dashboard", SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Strict",
                      SESSION_COOKIE_SECURE=os.environ.get("DASHBOARD_COOKIE_SECURE") == "1",
                      PERMANENT_SESSION_LIFETIME=timedelta(seconds=auth.SESSION_SECONDS))
    refresh = min(5, max(2, int(os.environ.get("DASHBOARD_REFRESH_S", "3"))))   # spec 4.4: live sections refresh every 2-5 s
    evidence = "SIM" if x.client.mock else "LAB"
    env = app.jinja_env
    env.globals.update(evidence=evidence, mock=x.client.mock, refresh=refresh, nav=pages.NAV, state_kind=fmt.state_kind,
                       three_ready=bool(three_files),
                       chart=lambda series, title: Markup(charts.line_chart(series, evidence, title)),
                       columns=lambda rows, title, every=6, width=330, from_end=False: Markup(charts.columns(rows, evidence, title, every, width, from_end)),
                       heatmap=lambda heat, title: Markup(charts.heatmap(heat, evidence, title)),
                       timeline=lambda t: Markup(charts.session_timeline(t["end"] - t["start"], t["commands"], t["decisions"],
                                                                         t["profiles"], t["contained_at"], evidence,
                                                                         t.get("start_clock", ""), t.get("observing", False))),
                       bars=lambda rows, label, value, top=None: Markup(charts.bars(rows, label, value, top)))

    def csrf_token() -> str:
        if "csrf" not in session:
            session["csrf"] = secrets.token_urlsafe(32)
        return session["csrf"]

    def csrf_ok() -> bool:
        sent, want = request.form.get("csrf", ""), session.get("csrf", "")
        return bool(want) and hmac.compare_digest(sent.encode("utf-8"), want.encode("utf-8"))

    def signed_in() -> Optional[dict]:
        acct = store.account()
        if acct is None or session.get("user") != auth.USERNAME or session.get("gen") != acct["generation"]:
            return None
        if not isinstance(session.get("at"), (int, float)) or time.time() - session["at"] > auth.SESSION_SECONDS:
            return None
        return acct

    app.context_processor(lambda: {"rendered_at": datetime.now(timezone.utc).strftime("%H:%M:%S"), "csrf_token": csrf_token,
                                   "signed_in_user": session.get("user") if signed_in() else None})
    macros = env.get_template("_macros.html").module
    env.globals.update({n: getattr(macros, n) for n in ("table", "facts", "notice", "keynum", "metric", "icon", "nav_icon",
                                                        "session_table", "story_icon", "view_toggle")})

    @app.before_request
    def gate():
        """Every endpoint but the public ones needs a signed-in administrator; a first sign-in must change the password."""
        if request.endpoint in PUBLIC:
            return None
        acct = signed_in()
        if acct is None:
            if (request.endpoint or "").endswith("-live"):
                return Response("Signed out. Reload the page to sign in again.\n", 401, mimetype="text/plain")
            here = request.path + (("?" + request.query_string.decode("latin-1")) if request.query_string else "")
            return redirect(url_for("login", next=here if request.path != "/" else None))
        if acct.get("must_change") and request.endpoint not in ("admin", "admin_password", "logout"):
            return redirect(url_for("admin"))
        return None

    def build(page: pages.Page, fragment: bool, **view_args):
        error, ctx = None, {}
        try:
            ctx = page.handler(x, request.args, **view_args)
        except ApiError as e:
            error = ("AI Core has no record of this." if e.status == 404 else
                     "AI Core is not answering, so there is nothing to show yet. The ai-core service is stopped or restarting; "
                     "this page retries every few seconds." if e.status is None else f"AI Core answered with an error: {e}")
        template = env.get_template(page.template)
        live = (macros.notice(error, "fail") if error
                else Markup("".join(template.blocks["live"](template.new_context({**ctx, "page": page})))))
        if fragment:
            resp = Response(live, mimetype="text/html")
            resp.headers["X-Rendered-At"] = datetime.now(timezone.utc).strftime("%H:%M:%S")
            return resp
        live_src = url_for(page.endpoint + "-live", **view_args) if page.live else None
        return render_template(page.template, page=page, live_html=live, live_src=live_src, **ctx)

    for page in pages.PAGES:
        app.add_url_rule(page.rule, page.endpoint, lambda p=page, **kw: build(p, False, **kw))
        if page.live:
            app.add_url_rule(page.rule.rstrip("/") + "/live", page.endpoint + "-live", lambda p=page, **kw: build(p, True, **kw))

    def moved(old: str):
        """The ten Phase 16 addresses redirect to the screen that now holds their content (bookmarks, owner guides)."""
        target, sid = pages.OLD[old], request.args.get("session", "")
        if target == "session":
            return redirect(url_for("session", sid=sid) if pages.SID_RE.match(sid) else url_for("sessions"))
        if old == "containment":
            return redirect(url_for("sessions", status="contained"))
        return redirect(url_for(target))

    for old in pages.OLD:
        app.add_url_rule(f"/{old}", f"old-{old}", lambda o=old: moved(o))

    # ---- sign-in, sign-out and the admin page (D-430) ---------------------------------------------------------------
    def login_page(message: Optional[str] = None, status: int = 200, kind: str = "fail"):
        return render_template("login.html", page=LOGIN_PAGE, live_html="", bare=True, problem=store.problem(),
                               message=message, message_kind=kind, next=auth.safe_next(request.values.get("next"))), status

    @app.route("/login", methods=["GET", "POST"])
    def login():
        if request.method == "GET":
            if signed_in():
                return redirect(auth.safe_next(request.args.get("next")) or url_for("overview"))
            return login_page("You are signed out." if request.args.get("out") else None, kind="info")
        if store.problem():
            return login_page(status=503)
        if not csrf_ok():
            return login_page("The form had expired. Please sign in again.", 400)
        who = request.remote_addr or "unknown"
        wait = throttle.wait(who)
        if wait:
            return login_page(f"Too many failed attempts. Try again in {wait} seconds.", 429)
        if not store.verify(request.form.get("username", ""), request.form.get("password", "")):
            throttle.failure(who)
            return login_page("The user name or the password is wrong.", 401)
        throttle.success(who)
        acct = store.account()
        session.clear()
        session.permanent = True
        session.update(user=auth.USERNAME, gen=acct["generation"], at=time.time(), csrf=secrets.token_urlsafe(32))
        store.note_login(who)
        if acct.get("must_change"):
            return redirect(url_for("admin"))
        return redirect(auth.safe_next(request.form.get("next")) or url_for("overview"))

    @app.post("/logout")
    def logout():
        if not csrf_ok():
            abort(400)
        session.clear()
        return redirect(url_for("login", out=1))

    def admin_page(message: Optional[str] = None, kind: str = "fail", status: int = 200):
        acct = store.account() or {}
        changed = fmt.clock(acct.get("changed_at")) + " UTC" if acct.get("changed_at") else "never (one-time password)"
        last = (fmt.clock(acct.get("last_login_at")) + " UTC" if acct.get("last_login_at") else "n/a") + \
            (f" from {acct['last_login_from']}" if acct.get("last_login_from") else "")
        info = [("User name", auth.USERNAME, True), ("Password last changed", changed, False), ("Last sign-in", last, False),
                ("Signed-in time", f"{auth.SESSION_SECONDS // 3600} hours, then sign in again", False)]
        return render_template("admin.html", page=ADMIN_PAGE, live_html="", info=info, must_change=bool(acct.get("must_change")),
                               message=message, message_kind=kind, min_length=auth.MIN_LENGTH), status

    @app.get("/admin")
    def admin():
        return admin_page()

    @app.post("/admin/password")
    def admin_password():
        if not csrf_ok():
            return admin_page("The form had expired. Please try again.", status=400)
        who = request.remote_addr or "unknown"
        wait = throttle.wait(who)
        if wait:
            return admin_page(f"Too many failed attempts. Try again in {wait} seconds.", status=429)
        current, new, confirm = (request.form.get(k, "") for k in ("current", "new", "confirm"))
        if not store.verify(auth.USERNAME, current):
            throttle.failure(who)
            return admin_page("The current password is wrong.", status=401)
        problem = auth.password_problem(new, confirm, current)
        if problem:
            return admin_page(problem, status=400)
        gen = store.set_password(new)
        throttle.success(who)
        session.update(gen=gen, at=time.time(), csrf=secrets.token_urlsafe(32))   # this browser stays signed in
        return admin_page("Password changed. Every other signed-in browser is signed out.", kind="info")

    # ---- public endpoints ------------------------------------------------------------------------------------------
    @app.get("/healthz")
    def healthz():   # liveness only: it must not depend on AI Core being up, and needs no sign-in (Docker health check)
        return {"status": "ok"}

    @app.get("/tokens.css")
    def tokens_css():
        return Response(tokens.css(), mimetype="text/css")

    @app.get("/vendor/three/<name>")
    def three(name):
        if name not in three_files:
            abort(404)
        return Response(three_files[name], mimetype="text/javascript", headers={"Cache-Control": "public, max-age=86400"})

    @app.get("/reports/<rid>/download/<kind>")
    def download(rid, kind):
        if not pages.RID_RE.match(rid) or kind not in DOWNLOADS:
            abort(404)
        try:
            data = x.client.report_file(rid, kind)
        except ApiError as e:
            return Response(f"AI Core API: {e}\n", 404 if e.status == 404 else 502, mimetype="text/plain")
        mime, ext = DOWNLOADS[kind]
        return Response(data, mimetype=mime, headers={"Content-Disposition": f'attachment; filename="{rid}.{ext}"'})

    @app.errorhandler(404)
    def not_found(_):
        return render_template("error.html", page=None, live_html="", message="This page does not exist."), 404

    @app.after_request
    def secure(resp):
        resp.headers["Content-Security-Policy"] = CSP
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["Referrer-Policy"] = "no-referrer"
        if not request.path.startswith(("/static/", "/vendor/")):
            resp.headers["Cache-Control"] = "no-store"
        return resp

    return app
