"""CDP dashboard (playbook Phase 16, D-008, D-181, D-350, D-356): a Flask application.

    waitress-serve --listen=0.0.0.0:8501 --call dashboard.app:create_app          # the image's command
    DASHBOARD_MOCK=1 python -m flask --app dashboard.app:create_app run          # development against the [SIM] fixtures

Read-only: every value comes from the AI Core read API (``AI_CORE_API_URL``) or, with ``DASHBOARD_MOCK=1``, from recorded
fixtures [SIM]. Only GET routes exist, so no control can request an action, a block or a disconnect; nothing here runs a
model. The AI Core token stays in this process: the browser never sees it, and report downloads are streamed through
here. Bound to the management NIC only by compose (``DASHBOARD_BIND_IP``).
"""
from __future__ import annotations

import os
from datetime import datetime, timezone
from typing import Optional

from flask import Flask, Response, abort, redirect, render_template, request, url_for
from markupsafe import Markup

from dashboard import charts, format as fmt, pages, tokens
from dashboard.api_client import AiCoreClient, ApiError

CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; font-src 'self'; img-src 'self'; connect-src 'self'; "
       "base-uri 'none'; form-action 'self'; frame-ancestors 'none'")
DOWNLOADS = {"pdf": ("application/pdf", "pdf"), "stix": ("application/stix+json;version=2.1", "stix.json")}


def create_app(client: Optional[AiCoreClient] = None) -> Flask:
    app = Flask(__name__)
    x = pages.Ctx(client or AiCoreClient())
    refresh = min(5, max(2, int(os.environ.get("DASHBOARD_REFRESH_S", "3"))))   # spec 4.4: live sections refresh every 2-5 s
    evidence = "SIM" if x.client.mock else "LAB"
    env = app.jinja_env
    env.globals.update(evidence=evidence, mock=x.client.mock, refresh=refresh, sections=pages.SECTIONS, all_pages=pages.PAGES,
                       state_kind=fmt.state_kind, harmless_note=fmt.HARMLESS_NOTE, fallback_note=fmt.FALLBACK_NOTE,
                       chart=lambda series, title: Markup(charts.line_chart(series, evidence, title)),
                       bars=lambda rows, label, value: Markup(charts.bars(rows, label, value)))
    app.context_processor(lambda: {"rendered_at": datetime.now(timezone.utc).strftime("%H:%M:%S")})
    macros = env.get_template("_macros.html").module
    env.globals.update({n: getattr(macros, n) for n in ("table", "facts", "notice", "keynum", "metric", "icon", "picker")})

    def build(page: pages.Page, fragment: bool):
        error, ctx = None, {}
        try:
            ctx = page.handler(x, request.args)
        except ApiError as e:
            error = str(e)
        template = env.get_template(page.template)
        live = (macros.notice(f"AI Core API: {error}", "fail") if error
                else Markup("".join(template.blocks["live"](template.new_context(ctx)))))
        if fragment:
            resp = Response(live, mimetype="text/html")
            resp.headers["X-Rendered-At"] = datetime.now(timezone.utc).strftime("%H:%M:%S")
            return resp
        return render_template(page.template, page=page, live_html=live, **ctx)

    for page in pages.PAGES:
        app.add_url_rule(f"/{page.slug}", page.slug, lambda p=page: build(p, False))
        app.add_url_rule(f"/{page.slug}/live", page.slug + "-live", lambda p=page: build(p, True))

    @app.get("/")
    def index():
        return redirect(url_for(pages.PAGES[0].slug))

    @app.get("/healthz")
    def healthz():   # liveness only: it must not depend on AI Core being up
        return {"status": "ok"}

    @app.get("/tokens.css")
    def tokens_css():
        return Response(tokens.css(), mimetype="text/css")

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
        if not request.path.startswith("/static/"):
            resp.headers["Cache-Control"] = "no-store"
        return resp

    return app
