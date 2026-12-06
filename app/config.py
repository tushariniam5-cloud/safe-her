import os
from datetime import timedelta


class Config:
    SECRET_KEY = os.environ.get("SECRET_KEY")
    DATABASE = "safeher.db"
    MAX_CONTENT_LENGTH = 4 * 1024 * 1024
    SMS_PROVIDER = os.environ.get("SMS_PROVIDER", "mock").strip().lower()
    SMS_LIVE_ENABLED = os.environ.get(
        "SMS_LIVE_ENABLED", "false"
    ).lower() in {"1", "true", "yes"}
    SMS_TWILIO_ACCOUNT_SID = os.environ.get(
        "TWILIO_ACCOUNT_SID", os.environ.get("SMS_TWILIO_ACCOUNT_SID", "")
    )
    SMS_TWILIO_AUTH_TOKEN = os.environ.get(
        "TWILIO_AUTH_TOKEN", os.environ.get("SMS_TWILIO_AUTH_TOKEN", "")
    )
    SMS_TWILIO_FROM = os.environ.get(
        "TWILIO_PHONE_NUMBER", os.environ.get("SMS_TWILIO_FROM", "")
    )
    SMS_TEST_RECIPIENT = os.environ.get("SMS_TEST_RECIPIENT", "")
    SMS_ALLOWED_RECIPIENTS = os.environ.get("SMS_ALLOWED_RECIPIENTS", "")
    SMS_STATUS_CALLBACK_URL = os.environ.get(
        "SMS_STATUS_CALLBACK_URL", ""
    )
    SMS_NOTIFICATION_RATE_LIMIT = int(
        os.environ.get("SMS_NOTIFICATION_RATE_LIMIT", "10")
    )
    SMS_NOTIFICATION_RATE_WINDOW_SECONDS = int(
        os.environ.get("SMS_NOTIFICATION_RATE_WINDOW_SECONDS", "3600")
    )
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SECURE = os.environ.get(
        "SESSION_COOKIE_SECURE", "false"
    ).lower() in {"1", "true", "yes"}
    SESSION_COOKIE_SAMESITE = "Lax"
    PERMANENT_SESSION_LIFETIME = timedelta(minutes=30)
