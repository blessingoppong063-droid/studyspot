import hmac
import os
import secrets

from flask import Flask, abort, render_template, request, session
from markupsafe import Markup

from . import db


def csrf_token():
    if "csrf" not in session:
        session["csrf"] = secrets.token_hex(16)
    return session["csrf"]


def create_app(config=None):
    app = Flask(__name__)
    app.config.update(
        APP_NAME=os.environ.get("APP_NAME", "StudySpot"),  # <- put your group name here
        SECRET_KEY=os.environ.get("SECRET_KEY", "dev-change-me"),
        DATABASE=os.path.join(app.instance_path, "studyspot.db"),
        OPEN_HOUR=6,    # rooms open at 06:00 ...
        CLOSE_HOUR=23,  # ... and close at 23:00
    )
    if config:
        app.config.update(config)
    os.makedirs(app.instance_path, exist_ok=True)

    db.init_app(app)
    with app.app_context():
        db.init_db()

    from .routes import bp, current_user, tidy, clock, dayname

    app.register_blueprint(bp)
    app.jinja_env.filters["clock"] = clock
    app.jinja_env.filters["dayname"] = dayname
    app.jinja_env.globals["csrf_input"] = lambda: Markup(
        '<input type="hidden" name="csrf_token" value="%s">' % csrf_token())

    @app.before_request
    def before():
        if request.endpoint == "static":
            return
        if request.method == "POST":
            sent = request.form.get("csrf_token", "")
            if not sent or not hmac.compare_digest(sent, session.get("csrf", "")):
                abort(400)
        tidy()  # expire no-shows, close finished sessions, send due reminders

    @app.context_processor
    def inject_globals():
        return {"user": current_user(), "app_name": app.config["APP_NAME"]}

    @app.errorhandler(400)
    def bad_request(_e):
        return render_template("error.html", code=400, title="That didn’t go through",
                               text="Your session expired or the form was incomplete. Go back and try again."), 400

    @app.errorhandler(404)
    def not_found(_e):
        return render_template("error.html", code=404, title="Nothing here",
                               text="That page or booking doesn’t exist."), 404

    return app
