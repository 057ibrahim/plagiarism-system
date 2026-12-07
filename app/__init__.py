import os
import secrets

from flask import Flask, g, session, request, abort, redirect, url_for, render_template, flash

from . import db as dbm
from .worker import worker


def create_app(config=None):
    app = Flask(__name__, instance_relative_config=True)
    os.makedirs(app.instance_path, exist_ok=True)
    app.config.update(
        DATABASE=os.path.join(app.instance_path, "plagiarism.db"),
        UPLOAD_FOLDER=os.path.join(app.instance_path, "uploads"),
        MAX_CONTENT_LENGTH=60 * 1024 * 1024,      # hard cap; the per-file limit is a setting
        START_WORKER=True,
        SCAN_MODE=os.environ.get("PLAG_SCAN_MODE", "thread"),   # thread | inline
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
    )
    if config:
        app.config.update(config)

    key_file = os.path.join(app.instance_path, "secret.key")
    if not app.config.get("SECRET_KEY"):
        if not os.path.exists(key_file):
            with open(key_file, "w") as f:
                f.write(secrets.token_hex(32))
        with open(key_file) as f:
            app.config["SECRET_KEY"] = f.read().strip()

    os.makedirs(app.config["UPLOAD_FOLDER"], exist_ok=True)
    dbm.init_db(app.config["DATABASE"])
    app.teardown_appcontext(dbm.close_db)

    # ------------------------------------------------------------ hooks
    @app.before_request
    def load_user():
        g.user = None
        uid = session.get("uid")
        if uid:
            row = dbm.get_db().execute("SELECT * FROM users WHERE id=? AND active=1", (uid,)).fetchone()
            if row:
                g.user = row
            else:
                session.clear()
        if g.user is not None and g.user["must_change_password"] and request.endpoint not in (
                "main.account", "main.logout", "static"):
            flash("Please set a new password before continuing.", "warn")
            return redirect(url_for("main.account"))

    @app.before_request
    def keep_worker_alive():
        if app.config["START_WORKER"] and app.config["SCAN_MODE"] == "thread":
            worker.start(app)          # no-op while the thread is running

    @app.before_request
    def csrf_protect():
        if request.method == "POST":
            token = session.get("_csrf")
            sent = request.form.get("_csrf") or request.headers.get("X-CSRF-Token") or ""
            if not token or not secrets.compare_digest(token, sent):
                abort(400, "Your session expired. Reload the page and try again.")

    @app.context_processor
    def inject():
        if "_csrf" not in session:
            session["_csrf"] = secrets.token_hex(16)
        settings = dbm.get_settings(dbm.get_db())
        return {"csrf_token": session["_csrf"], "settings": settings}

    # ------------------------------------------------------------ filters
    @app.template_filter("level")
    def level(p):
        p = p or 0
        return "low" if p < 25 else "mid" if p < 50 else "high" if p < 75 else "crit"

    @app.template_filter("level_text")
    def level_text(p):
        return {"low": "Low", "mid": "Moderate", "high": "High", "crit": "Very high"}[level(p)]

    @app.template_filter("pct")
    def pct(p):
        p = float(p or 0)
        return f"{p:.0f}%" if abs(p - round(p)) < 0.05 else f"{p:.1f}%"

    @app.template_filter("dt")
    def dt(s):
        return (s or "")[:16]

    @app.template_filter("initials")
    def initials(name):
        parts = [p for p in (name or "?").replace(".", " ").split() if p]
        return (parts[0][0] + (parts[-1][0] if len(parts) > 1 else "")).upper()

    # ------------------------------------------------------------ blueprints
    from .routes_main import bp as main_bp
    from .routes_admin import bp as admin_bp
    from .routes_assign import bp as assign_bp
    from .routes_reports import bp as reports_bp
    from .routes_refs import bp as refs_bp
    app.register_blueprint(main_bp)
    app.register_blueprint(admin_bp)
    app.register_blueprint(assign_bp)
    app.register_blueprint(reports_bp)
    app.register_blueprint(refs_bp)

    @app.errorhandler(400)
    @app.errorhandler(403)
    @app.errorhandler(404)
    @app.errorhandler(413)
    def http_error(e):
        msgs = {413: "That file is too large.", 403: "You don't have access to this page.",
                404: "That page doesn't exist."}
        return render_template("error.html", code=e.code,
                               message=msgs.get(e.code) or getattr(e, "description", "")), e.code

    worker.configure(app)
    if app.config["START_WORKER"]:
        worker.start(app)
    return app
