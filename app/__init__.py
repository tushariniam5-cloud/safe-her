import logging
import os
import secrets

from flask import Flask

from app.config import Config
from app.db import close_db, init_db

_log = logging.getLogger(__name__)


def create_app(test_config=None):
    app = Flask(__name__, instance_relative_config=True)
    app.config.from_object(Config)

    if test_config is not None:
        app.config.update(test_config)

    if not app.config.get("SECRET_KEY"):
        if app.config.get("TESTING"):
            # Tests always supply their own SECRET_KEY; this branch should not
            # be reached, but is a safe fallback so tests never fail silently.
            app.config["SECRET_KEY"] = secrets.token_hex(32)
        else:
            # In development or production a missing SECRET_KEY means every
            # application restart invalidates all sessions.  Raise so the
            # problem is obvious rather than silently broken.
            raise RuntimeError(
                "SECRET_KEY is not set.  "
                "Set the SECRET_KEY environment variable before starting the "
                "application.  "
                "For local development, copy .env.example to .env, generate a "
                "key with:  python -c \"import secrets; print(secrets.token_hex(32))\""
                "  and add it to your .env file.  "
                "Never commit .env to version control."
            )

    os.makedirs(app.instance_path, exist_ok=True)
    if not os.path.isabs(app.config["DATABASE"]):
        app.config["DATABASE"] = os.path.join(
            app.instance_path, app.config["DATABASE"]
        )
    app.config.setdefault(
        "PROFILE_PICTURE_FOLDER",
        os.path.join(app.instance_path, "profile_pictures"),
    )

    from app.api.v1 import api_v1
    from app.web import web

    app.register_blueprint(api_v1, url_prefix="/api/v1")
    app.register_blueprint(web)
    app.teardown_appcontext(close_db)

    # ---------------------------------------------------------------------------
    # Security headers applied to every response.
    # ---------------------------------------------------------------------------
    @app.after_request
    def apply_security_headers(response):
        # Prevent this app from being embedded in a frame on another origin.
        response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")

        # Stop browsers from sniffing the content-type of responses.
        response.headers.setdefault("X-Content-Type-Options", "nosniff")

        # Restrict the Referer header to same-origin navigations only.
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")

        # Content Security Policy.
        # - default-src 'self': only load resources from this origin.
        # - img-src 'self' data: blob:: profile picture previews use blob: URLs
        #   created by URL.createObjectURL(); OpenStreetMap links open in a new
        #   tab (not an img tag), so external image URLs are not needed here.
        # - connect-src 'self': no outbound XHR/fetch to external origins.
        # - frame-ancestors 'none': belt-and-suspenders alongside X-Frame-Options.
        # - object-src 'none': disallow Flash and other plugins.
        # - base-uri 'self': prevent base-tag hijacking.
        # - form-action 'self': all form submissions go to this origin.
        # No unsafe-inline or unsafe-eval: all JS is in external .js files.
        csp = (
            "default-src 'self'; "
            "img-src 'self' data: blob:; "
            "connect-src 'self'; "
            "frame-ancestors 'none'; "
            "object-src 'none'; "
            "base-uri 'self'; "
            "form-action 'self';"
        )
        response.headers.setdefault("Content-Security-Policy", csp)

        return response

    with app.app_context():
        init_db()

    return app
