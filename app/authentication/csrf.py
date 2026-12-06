import hmac
import secrets

from flask import session


def generate_csrf_token():
    if "_csrf_token" not in session:
        session["_csrf_token"] = secrets.token_urlsafe(32)
    return session["_csrf_token"]


def validate_csrf_token(token):
    expected_token = session.get("_csrf_token")
    return bool(expected_token and token) and hmac.compare_digest(
        expected_token, token
    )
