import base64
import hashlib
import hmac
import json
import sqlite3
import time
import urllib.error
import urllib.parse
import urllib.request

import phonenumbers
from flask import current_app, has_app_context
from phonenumbers import NumberParseException, PhoneNumberFormat

from app.db import get_db
from app.repositories import (
    contacts,
    emergency_event_notifications,
    emergency_events,
    users,
)


class SmsProviderError(RuntimeError):
    pass


class SmsSubmissionUnknown(SmsProviderError):
    pass


class SmsRateLimitUnavailable(RuntimeError):
    pass


def build_twilio_callback_url(callback_url, delivery_id=None):
    if delivery_id is None:
        return callback_url

    parts = urllib.parse.urlsplit(callback_url)
    query = [
        (name, value)
        for name, value in urllib.parse.parse_qsl(
            parts.query, keep_blank_values=True
        )
        if name != "delivery_id"
    ]
    query.append(("delivery_id", str(delivery_id)))
    return urllib.parse.urlunsplit(
        (
            parts.scheme,
            parts.netloc,
            parts.path,
            urllib.parse.urlencode(query),
            parts.fragment,
        )
    )


class MockSmsProvider:
    name = "mock"

    def send(self, recipient, message, sender=None):
        return {
            "status": "simulated",
            "provider_message_id": None,
        }


class TwilioSmsProvider:
    name = "twilio"

    def __init__(self, account_sid, auth_token, sender, status_callback_url=""):
        self.account_sid = account_sid
        self.auth_token = auth_token
        self.sender = sender
        self.status_callback_url = status_callback_url

    def send(self, recipient, message, sender=None, delivery_id=None):
        url = (
            "https://api.twilio.com/2010-04-01/Accounts/"
            f"{urllib.parse.quote(self.account_sid, safe='')}/Messages.json"
        )
        payload_values = {
            "To": recipient,
            "From": sender or self.sender,
            "Body": message,
        }
        if self.status_callback_url:
            payload_values["StatusCallback"] = build_twilio_callback_url(
                self.status_callback_url, delivery_id
            )
            payload_values["StatusCallbackMethod"] = "POST"
        payload = urllib.parse.urlencode(payload_values).encode("ascii")
        credentials = (
            f"{self.account_sid}:{self.auth_token}".encode("utf-8")
        )
        authorization = base64.b64encode(credentials).decode("ascii")
        request = urllib.request.Request(
            url,
            data=payload,
            method="POST",
            headers={
                "Authorization": f"Basic {authorization}",
                "Content-Type": "application/x-www-form-urlencoded",
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                response_text = response.read().decode("utf-8")
        except urllib.error.HTTPError as error:
            if 400 <= error.code < 500 and error.code != 408:
                raise SmsProviderError(
                    "SMS provider rejected the request."
                ) from error
            raise SmsSubmissionUnknown(
                "SMS provider request outcome is unknown."
            ) from error
        except Exception as error:
            raise SmsSubmissionUnknown(
                "SMS provider request outcome is unknown."
            ) from error

        try:
            response_body = json.loads(response_text)
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise SmsSubmissionUnknown(
                "SMS provider response did not confirm the outcome."
            ) from error

        provider_message_id = (
            response_body.get("sid")
            if isinstance(response_body, dict)
            else None
        )
        if not provider_message_id:
            raise SmsSubmissionUnknown(
                "SMS provider response did not confirm the outcome."
            )
        return {
            "status": "submitted",
            "provider_message_id": provider_message_id,
        }


def normalize_recipient(phone_number):
    if not isinstance(phone_number, str) or not phone_number.startswith("+"):
        return None
    try:
        parsed = phonenumbers.parse(phone_number, None)
    except NumberParseException:
        return None
    if (
        parsed.extension
        or not phonenumbers.is_possible_number(parsed)
        or not phonenumbers.is_valid_number(parsed)
    ):
        return None
    return phonenumbers.format_number(parsed, PhoneNumberFormat.E164)


def validate_twilio_callback_signature(
    callback_url,
    auth_token,
    signature,
    form,
):
    if not callback_url or not auth_token or not signature:
        return False

    data = callback_url
    for name in sorted(form.keys()):
        values = form.getlist(name) if hasattr(form, "getlist") else [form[name]]
        for value in values:
            data += str(name) + str(value)

    digest = hmac.new(
        auth_token.encode("utf-8"),
        data.encode("utf-8"),
        hashlib.sha1,
    ).digest()
    expected = base64.b64encode(digest).decode("ascii")
    return hmac.compare_digest(expected, signature)


def map_twilio_callback_status(message_status):
    status = (
        message_status.strip().lower()
        if isinstance(message_status, str)
        else ""
    )
    if status == "delivered":
        return "delivered", None
    if status in {"failed", "undelivered", "canceled"}:
        return "failed", status
    return "submitted", None


def get_sms_provider(include_status_callback=True):
    provider_name = str(current_app.config.get("SMS_PROVIDER", "mock")).lower()
    if provider_name == "mock":
        return MockSmsProvider()

    if provider_name == "twilio":
        account_sid = current_app.config.get("SMS_TWILIO_ACCOUNT_SID", "")
        auth_token = current_app.config.get("SMS_TWILIO_AUTH_TOKEN", "")
        sender = normalize_recipient(
            str(current_app.config.get("SMS_TWILIO_FROM", "")).strip()
        )
        status_callback_url = current_app.config.get(
            "SMS_STATUS_CALLBACK_URL", ""
        )
        if not account_sid or not auth_token or sender is None:
            return None
        return TwilioSmsProvider(
            account_sid,
            auth_token,
            sender,
            status_callback_url=(
                status_callback_url if include_status_callback else ""
            ),
        )

    return None


def is_sms_recipient_approved(recipient):
    if current_app.testing:
        approved_test_recipient = normalize_recipient(
            str(current_app.config.get("SMS_TEST_RECIPIENT", "")).strip()
        )
        return bool(
            approved_test_recipient
            and recipient == approved_test_recipient
        )

    configured_recipients = str(
        current_app.config.get("SMS_ALLOWED_RECIPIENTS", "")
    ).split(",")
    allowed_recipients = {
        normalized
        for value in configured_recipients
        if (normalized := normalize_recipient(value.strip())) is not None
    }
    if not allowed_recipients:
        legacy_test_recipient = normalize_recipient(
            str(current_app.config.get("SMS_TEST_RECIPIENT", "")).strip()
        )
        if legacy_test_recipient:
            allowed_recipients.add(legacy_test_recipient)
    return bool(allowed_recipients and recipient in allowed_recipients)


def _is_secure_callback_url(value):
    parts = urllib.parse.urlsplit(str(value or "").strip())
    return parts.scheme.lower() == "https" and bool(parts.netloc)


def _rate_limit_available(user_id):
    limit = max(
        1,
        int(current_app.config.get("SMS_NOTIFICATION_RATE_LIMIT", 10)),
    )
    window = max(
        1,
        int(
            current_app.config.get(
                "SMS_NOTIFICATION_RATE_WINDOW_SECONDS", 3600
            )
        ),
    )
    db = get_db()
    now = int(time.time())
    cutoff = now - window
    try:
        if db.in_transaction:
            db.commit()
        db.execute("BEGIN IMMEDIATE")
        db.execute(
            "DELETE FROM sms_notification_rate_attempts "
            "WHERE user_id = ? AND attempted_at < ?",
            (user_id, cutoff),
        )
        count = db.execute(
            "SELECT COUNT(*) FROM sms_notification_rate_attempts "
            "WHERE user_id = ?",
            (user_id,),
        ).fetchone()[0]
        if count >= limit:
            db.commit()
            return False
        db.execute(
            "INSERT INTO sms_notification_rate_attempts "
            "(user_id, attempted_at) VALUES (?, ?)",
            (user_id, now),
        )
        db.commit()
        return True
    except sqlite3.OperationalError as error:
        db.rollback()
        error_code = getattr(error, "sqlite_errorcode", None)
        busy_codes = {
            sqlite3.SQLITE_BUSY,
            sqlite3.SQLITE_LOCKED,
        }
        is_busy = (
            error_code is not None
            and (error_code & 0xFF) in busy_codes
        ) or any(
            marker in str(error).lower() for marker in ("locked", "busy")
        )
        if is_busy:
            raise SmsRateLimitUnavailable(
                "SMS rate limiting is temporarily unavailable."
            ) from error
        raise
    except Exception:
        db.rollback()
        raise


def clear_sms_rate_limits():
    if not has_app_context():
        return
    db = get_db()
    db.execute("DELETE FROM sms_notification_rate_attempts")
    db.commit()


def dispatch_emergency_sms(user_id, event_id):
    db = get_db()
    event = emergency_events.get_event(db, user_id, event_id)
    if event is None:
        raise RuntimeError("Emergency event was not available for notification.")
    message = _build_event_notification_message(event)
    provider_name = str(
        current_app.config.get("SMS_PROVIDER", "mock")
    ).lower()
    provider = get_sms_provider()

    live_enabled = bool(current_app.config.get("SMS_LIVE_ENABLED", False))
    twilio_account_sid = str(
        current_app.config.get("SMS_TWILIO_ACCOUNT_SID", "")
    ).strip()
    twilio_auth_token = str(
        current_app.config.get("SMS_TWILIO_AUTH_TOKEN", "")
    ).strip()
    twilio_sender = normalize_recipient(
        str(current_app.config.get("SMS_TWILIO_FROM", "")).strip()
    )
    status_callback_url = current_app.config.get("SMS_STATUS_CALLBACK_URL", "")
    for contact in contacts.list_contacts(user_id):
        delivery_id, claimed = (
            emergency_event_notifications.claim_delivery_for_processing(
                db, user_id, event_id, contact, provider_name
            )
        )
        if not claimed:
            continue

        recipient = normalize_recipient(contact["phone_number"])

        if recipient is None:
            emergency_event_notifications.update_delivery(
                db,
                user_id,
                event_id,
                contact["id"],
                "failed",
                provider_name,
                recipient_phone=None,
                error_message="invalid_recipient",
            )
            continue

        if provider_name == "mock":
            result = MockSmsProvider().send(
                recipient,
                message,
            )
            emergency_event_notifications.update_delivery(
                db,
                user_id,
                event_id,
                contact["id"],
                "simulated",
                "mock",
                recipient_phone=recipient,
            )
            continue

        if not live_enabled:
            emergency_event_notifications.update_delivery(
                db,
                user_id,
                event_id,
                contact["id"],
                "failed",
                provider_name,
                recipient_phone=recipient,
                error_message="live_sms_disabled",
            )
            continue
        if not twilio_account_sid or not twilio_auth_token:
            emergency_event_notifications.update_delivery(
                db,
                user_id,
                event_id,
                contact["id"],
                "failed",
                provider_name,
                recipient_phone=recipient,
                error_message="missing_credentials",
            )
            continue
        if twilio_sender is None:
            emergency_event_notifications.update_delivery(
                db,
                user_id,
                event_id,
                contact["id"],
                "failed",
                provider_name,
                recipient_phone=recipient,
                error_message="invalid_sender_number",
            )
            continue
        if not _is_secure_callback_url(status_callback_url):
            emergency_event_notifications.update_delivery(
                db,
                user_id,
                event_id,
                contact["id"],
                "failed",
                provider_name,
                recipient_phone=recipient,
                error_message="https_callback_url_required",
            )
            continue
        if provider is None:
            emergency_event_notifications.update_delivery(
                db,
                user_id,
                event_id,
                contact["id"],
                "failed",
                provider_name,
                recipient_phone=recipient,
                error_message="missing_credentials",
            )
            continue
        if not contact["sms_consent"]:
            emergency_event_notifications.update_delivery(
                db,
                user_id,
                event_id,
                contact["id"],
                "failed",
                provider_name,
                recipient_phone=recipient,
                error_message="consent_required",
            )
            continue
        if not is_sms_recipient_approved(recipient):
            emergency_event_notifications.update_delivery(
                db,
                user_id,
                event_id,
                contact["id"],
                "failed",
                provider_name,
                recipient_phone=recipient,
                error_message="recipient_not_approved",
            )
            continue
        try:
            rate_limit_available = _rate_limit_available(user_id)
        except SmsRateLimitUnavailable:
            emergency_event_notifications.update_delivery(
                db,
                user_id,
                event_id,
                contact["id"],
                "failed",
                provider_name,
                recipient_phone=recipient,
                error_message="rate_limit_temporarily_unavailable",
            )
            continue
        if not rate_limit_available:
            emergency_event_notifications.update_delivery(
                db,
                user_id,
                event_id,
                contact["id"],
                "failed",
                provider_name,
                recipient_phone=recipient,
                error_message="rate_limited",
            )
            continue

        try:
            result = provider.send(
                recipient,
                message,
                delivery_id=delivery_id,
            )
        except SmsSubmissionUnknown as error:
            emergency_event_notifications.update_delivery(
                db,
                user_id,
                event_id,
                contact["id"],
                "unknown",
                provider_name,
                recipient_phone=recipient,
                error_message=str(error),
                expected_status="in_flight",
            )
            continue
        except SmsProviderError as error:
            emergency_event_notifications.update_delivery(
                db,
                user_id,
                event_id,
                contact["id"],
                "failed",
                provider_name,
                recipient_phone=recipient,
                error_message=str(error),
                expected_status="in_flight",
            )
            continue

        emergency_event_notifications.update_delivery(
            db,
            user_id,
            event_id,
            contact["id"],
            result["status"],
            provider_name,
            provider_message_id=result.get("provider_message_id"),
            recipient_phone=recipient,
            expected_status="in_flight",
        )

    db.commit()


def _build_event_notification_message(event):
    user = users.get_user_by_id(event["user_id"])
    full_name = user["full_name"].strip() if user else ""
    subject = f"{full_name} may need assistance" if full_name else "The user may need assistance"
    message = (
        f"SAFEHER-AI EMERGENCY ALERT: {subject}. "
        "Please contact or assist them immediately."
    )
    source = event["location_source"]
    latitude = event["location_latitude"]
    longitude = event["location_longitude"]
    timestamp = event["location_timestamp"]
    if (
        source not in {"fresh", "saved"}
        or latitude is None
        or longitude is None
        or not timestamp
    ):
        return f"{message} GPS location is unavailable."

    if source == "fresh":
        location_label = "Current GPS location"
    else:
        location_label = "Saved last-known location (not live)"
    map_url = (
        "https://maps.google.com/?q="
        f"{latitude:.6f},{longitude:.6f}"
    )
    return f"{message} {location_label} captured at {timestamp}: {map_url}"
