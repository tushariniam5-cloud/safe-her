import os
import tempfile
import unittest
import base64
import hashlib
import hmac
import importlib
import sqlite3
import threading
import urllib.error
import urllib.parse
from datetime import datetime, timezone
from unittest.mock import patch

from app import create_app
from app.db import get_db
from app.services.sms import (
    MockSmsProvider,
    SmsProviderError,
    SmsRateLimitUnavailable,
    SmsSubmissionUnknown,
    TwilioSmsProvider,
    build_twilio_callback_url,
    clear_sms_rate_limits,
    normalize_recipient,
)
from app.services.location import (
    clear_last_known_location,
    save_last_known_location,
)


class SmsIntegrationTestCase(unittest.TestCase):
    def setUp(self):
        project_root = os.path.dirname(os.path.dirname(__file__))
        self.temp_dir = tempfile.TemporaryDirectory(
            dir=os.path.join(project_root, "instance")
        )
        self.app = create_app(
            {
                "TESTING": True,
                "DATABASE": os.path.join(self.temp_dir.name, "sms.db"),
                "SECRET_KEY": "sms-test-secret",
                "SMS_PROVIDER": "mock",
                "SMS_LIVE_ENABLED": False,
                "SMS_TWILIO_AUTH_TOKEN": "test-auth-token",
                "SMS_STATUS_CALLBACK_URL":
                    "https://safeher.example/api/v1/sms/twilio/status",
            }
        )
        clear_sms_rate_limits()
        self.client = self.app.test_client()

    def tearDown(self):
        clear_sms_rate_limits()
        self.temp_dir.cleanup()

    def mark_contact_verified(self, db, user_id, full_name):
        db.execute(
            "UPDATE emergency_contacts SET sms_verified_at = CURRENT_TIMESTAMP "
            "WHERE user_id = ? AND full_name = ?",
            (user_id, full_name),
        )

    def test_requested_twilio_environment_names_map_to_existing_config(self):
        config_module = importlib.import_module("app.config")
        original_config = config_module.Config
        try:
            with patch.dict(
                os.environ,
                {
                    "TWILIO_ACCOUNT_SID": "AC_ENV_TEST",
                    "TWILIO_AUTH_TOKEN": "auth-env-test",
                    "TWILIO_PHONE_NUMBER": "+14155550000",
                },
            ):
                importlib.reload(config_module)
                self.assertEqual(
                    config_module.Config.SMS_TWILIO_ACCOUNT_SID,
                    "AC_ENV_TEST",
                )
                self.assertEqual(
                    config_module.Config.SMS_TWILIO_AUTH_TOKEN,
                    "auth-env-test",
                )
                self.assertEqual(
                    config_module.Config.SMS_TWILIO_FROM,
                    "+14155550000",
                )
        finally:
            config_module.Config = original_config

    def test_mock_provider_success_creates_simulated_status(self):
        with self.app.app_context():
            db = get_db()
            db.execute(
                "INSERT INTO users "
                "(full_name, email, password_hash, phone_number, city) "
                "VALUES (?, ?, ?, '', '')",
                ("SMS Owner", "sms-owner@example.com", "hash"),
            )
            user_id = db.execute(
                "SELECT id FROM users WHERE email = ?", ("sms-owner@example.com",)
            ).fetchone()["id"]
            db.execute(
                "INSERT INTO emergency_contacts "
                "(user_id, full_name, phone_number, relationship, sms_consent) "
                "VALUES (?, 'Mock Contact', '+14155550100', 'Friend', 1)",
                (user_id,),
            )
            db.commit()

            event, created, deliveries = __import__(
                "app.services.emergency_events", fromlist=["record_test_mode_event"]
            ).record_test_mode_event(
                user_id,
                "test_mode_emergency",
                "manual",
                "mock-sms-success",
            )
        self.assertTrue(created)
        self.assertEqual(deliveries[0]["delivery_status"], "simulated")
        self.assertEqual(deliveries[0]["provider_name"], "mock")
        self.assertNotIn("submitted", deliveries[0]["delivery_status"])

    def test_notification_message_includes_event_location_for_sms_provider(self):
        captured_at = datetime.now(timezone.utc).isoformat(
            timespec="milliseconds"
        ).replace("+00:00", "Z")
        with self.app.app_context():
            db = get_db()
            db.execute(
                "INSERT INTO users "
                "(full_name, email, password_hash, phone_number, city) "
                "VALUES (?, ?, ?, '', '')",
                ("Location SMS", "location-sms@example.com", "hash"),
            )
            user_id = db.execute(
                "SELECT id FROM users WHERE email = ?",
                ("location-sms@example.com",),
            ).fetchone()["id"]
            db.execute(
                "INSERT INTO emergency_contacts "
                "(user_id, full_name, phone_number, relationship, sms_consent) "
                "VALUES (?, 'Location Contact', '+14155550100', 'Friend', 1)",
                (user_id,),
            )
            db.commit()
            with patch.object(
                MockSmsProvider,
                "send",
                return_value={
                    "status": "simulated",
                    "provider_message_id": None,
                },
            ) as provider_send:
                __import__(
                    "app.services.emergency_events",
                    fromlist=["record_test_mode_event"],
                ).record_test_mode_event(
                    user_id,
                    "test_mode_emergency",
                    "manual",
                    "location-sms-message",
                    {
                        "latitude": 51.5074,
                        "longitude": -0.1278,
                        "captured_at": captured_at,
                    },
                )
                save_last_known_location(
                    user_id,
                    40.7128,
                    -74.006,
                    25,
                    "2026-11-30T12:00:00.000Z",
                )
                __import__(
                    "app.services.emergency_events",
                    fromlist=["record_test_mode_event"],
                ).record_test_mode_event(
                    user_id,
                    "test_mode_emergency",
                    "manual",
                    "location-sms-saved-message",
                )

        fresh_message = provider_send.call_args_list[0].args[1]
        saved_message = provider_send.call_args_list[1].args[1]
        self.assertIn("Current GPS location", fresh_message)
        self.assertIn("SAFEHER-AI EMERGENCY ALERT", fresh_message)
        self.assertIn("Location SMS", fresh_message)
        self.assertIn("contact or assist them immediately", fresh_message)
        self.assertIn(captured_at, fresh_message)
        self.assertIn("51.507400,-0.127800", fresh_message)
        self.assertIn(
            "https://maps.google.com/?q=51.507400,-0.127800",
            fresh_message,
        )
        self.assertIn("Saved last-known location (not live)", saved_message)
        self.assertIn("2026-11-30T12:00:00.000Z", saved_message)
        self.assertIn("40.712800,-74.006000", saved_message)
        self.assertIn("Location SMS", saved_message)

        with self.app.app_context(), patch.object(
            MockSmsProvider,
            "send",
            return_value={"status": "simulated", "provider_message_id": None},
        ) as unavailable_provider_send:
            clear_last_known_location(user_id)
            __import__(
                "app.services.emergency_events",
                fromlist=["record_test_mode_event"],
            ).record_test_mode_event(
                user_id,
                "test_mode_emergency",
                "manual",
                "location-sms-unavailable-message",
            )
        unavailable_message = unavailable_provider_send.call_args.args[1]
        self.assertIn("GPS location is unavailable", unavailable_message)
        self.assertIn("Location SMS", unavailable_message)

    def test_mock_mode_never_calls_twilio_provider(self):
        with self.app.app_context():
            db = get_db()
            db.execute(
                "INSERT INTO users "
                "(full_name, email, password_hash, phone_number, city) "
                "VALUES (?, ?, ?, '', '')",
                ("Mock Only", "mock-only@example.com", "hash"),
            )
            user_id = db.execute(
                "SELECT id FROM users WHERE email = ?", ("mock-only@example.com",)
            ).fetchone()["id"]
            db.execute(
                "INSERT INTO emergency_contacts "
                "(user_id, full_name, phone_number, relationship) "
                "VALUES (?, 'Mock Recipient', '+14155550100', 'Friend')",
                (user_id,),
            )
            db.commit()
            with patch.object(TwilioSmsProvider, "send") as twilio_send:
                service = __import__(
                    "app.services.emergency_events",
                    fromlist=["record_test_mode_event"],
                )
                _, _, deliveries = service.record_test_mode_event(
                    user_id,
                    "test_mode_emergency",
                    "manual",
                    "mock-never-twilio-key",
                )
                twilio_send.assert_not_called()
        self.assertEqual(deliveries[0]["delivery_status"], "simulated")
        self.assertEqual(deliveries[0]["provider_name"], "mock")

    def test_manual_and_voice_triggers_share_twilio_dispatch(self):
        self.configure_live_twilio()
        sent = []

        def capture_send(recipient, message, sender=None, delivery_id=None):
            sent.append((recipient, message, delivery_id))
            return {
                "status": "submitted",
                "provider_message_id": f"SM_SHARED_{len(sent)}",
            }

        with self.app.app_context():
            db = get_db()
            db.execute(
                "INSERT INTO users "
                "(full_name, email, password_hash, phone_number, city) "
                "VALUES (?, ?, ?, '', '')",
                ("Shared SOS", "shared-sos@example.com", "hash"),
            )
            user_id = db.execute(
                "SELECT id FROM users WHERE email = ?",
                ("shared-sos@example.com",),
            ).fetchone()["id"]
            db.execute(
                "INSERT INTO emergency_contacts "
                "(user_id, full_name, phone_number, relationship, sms_consent, "
                "sms_consent_at, sms_verified_at) "
                "VALUES (?, 'Shared Contact', '+14155550100', 'Friend', 1, "
                "CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)",
                (user_id,),
            )
            db.commit()
            with patch.object(TwilioSmsProvider, "send", side_effect=capture_send):
                service = __import__(
                    "app.services.emergency_events",
                    fromlist=["record_test_mode_event"],
                )
                manual, _, manual_deliveries = service.record_test_mode_event(
                    user_id,
                    "test_mode_emergency",
                    "manual",
                    "shared-manual-key",
                )
                voice, _, voice_deliveries = service.record_test_mode_event(
                    user_id,
                    "test_mode_emergency",
                    "confirmation",
                    "shared-voice-key",
                )

        self.assertEqual(manual["trigger_reason"], "manual")
        self.assertEqual(voice["trigger_reason"], "confirmation")
        self.assertEqual(len(sent), 2)
        self.assertEqual([item[0] for item in sent], ["+14155550100"] * 2)
        self.assertEqual(manual_deliveries[0]["delivery_status"], "submitted")
        self.assertEqual(voice_deliveries[0]["delivery_status"], "submitted")

    def test_invalid_recipient_is_rejected_without_provider_call(self):
        self.assertIsNone(normalize_recipient("not-a-phone"))
        self.assertIsNone(normalize_recipient("6502530000"))

    def test_invalid_saved_recipient_is_failed_without_provider_call(self):
        self.configure_live_twilio()
        with self.app.app_context():
            db = get_db()
            db.execute(
                "INSERT INTO users "
                "(full_name, email, password_hash, phone_number, city) "
                "VALUES (?, ?, ?, '', '')",
                ("Invalid Recipient", "invalid-recipient@example.com", "hash"),
            )
            user_id = db.execute(
                "SELECT id FROM users WHERE email = ?",
                ("invalid-recipient@example.com",),
            ).fetchone()["id"]
            db.execute(
                "INSERT INTO emergency_contacts "
                "(user_id, full_name, phone_number, relationship, sms_consent, "
                "sms_consent_at, sms_verified_at) "
                "VALUES (?, 'Invalid Contact', 'not-a-number', 'Friend', 1, "
                "CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)",
                (user_id,),
            )
            db.commit()
            with patch.object(TwilioSmsProvider, "send") as provider_send:
                service = __import__(
                    "app.services.emergency_events",
                    fromlist=["record_test_mode_event"],
                )
                _, _, deliveries = service.record_test_mode_event(
                    user_id,
                    "test_mode_emergency",
                    "manual",
                    "invalid-saved-recipient-key",
                )
            provider_send.assert_not_called()
        self.assertEqual(deliveries[0]["delivery_status"], "failed")
        self.assertEqual(deliveries[0]["error_message"], "invalid_recipient")

    def test_invalid_twilio_sender_is_rejected_without_provider_call(self):
        self.configure_live_twilio()
        self.app.config["SMS_TWILIO_FROM"] = "not-a-twilio-sender"
        with self.app.app_context():
            db = get_db()
            db.execute(
                "INSERT INTO users "
                "(full_name, email, password_hash, phone_number, city) "
                "VALUES (?, ?, ?, '', '')",
                ("Invalid Sender", "invalid-sender@example.com", "hash"),
            )
            user_id = db.execute(
                "SELECT id FROM users WHERE email = ?",
                ("invalid-sender@example.com",),
            ).fetchone()["id"]
            db.execute(
                "INSERT INTO emergency_contacts "
                "(user_id, full_name, phone_number, relationship, sms_consent, "
                "sms_consent_at, sms_verified_at) "
                "VALUES (?, 'Sender Test Contact', '+14155550100', 'Friend', 1, "
                "CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)",
                (user_id,),
            )
            db.commit()
            with patch.object(TwilioSmsProvider, "send") as provider_send:
                service = __import__(
                    "app.services.emergency_events",
                    fromlist=["record_test_mode_event"],
                )
                _, _, deliveries = service.record_test_mode_event(
                    user_id,
                    "test_mode_emergency",
                    "manual",
                    "invalid-sender-key",
                )
            provider_send.assert_not_called()
        self.assertEqual(deliveries[0]["delivery_status"], "failed")
        self.assertEqual(
            deliveries[0]["error_message"], "invalid_sender_number"
        )

    def test_non_https_callback_is_rejected_without_provider_call(self):
        self.configure_live_twilio()
        self.app.config["SMS_STATUS_CALLBACK_URL"] = (
            "http://safeher.example/api/v1/sms/twilio/status"
        )
        with self.app.app_context():
            db = get_db()
            db.execute(
                "INSERT INTO users "
                "(full_name, email, password_hash, phone_number, city) "
                "VALUES (?, ?, ?, '', '')",
                ("Insecure Callback", "insecure-callback@example.com", "hash"),
            )
            user_id = db.execute(
                "SELECT id FROM users WHERE email = ?",
                ("insecure-callback@example.com",),
            ).fetchone()["id"]
            db.execute(
                "INSERT INTO emergency_contacts "
                "(user_id, full_name, phone_number, relationship, sms_consent, "
                "sms_consent_at, sms_verified_at) "
                "VALUES (?, 'Callback Test Contact', '+14155550100', 'Friend', 1, "
                "CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)",
                (user_id,),
            )
            db.commit()
            with patch.object(TwilioSmsProvider, "send") as provider_send:
                service = __import__(
                    "app.services.emergency_events",
                    fromlist=["record_test_mode_event"],
                )
                _, _, deliveries = service.record_test_mode_event(
                    user_id,
                    "test_mode_emergency",
                    "manual",
                    "insecure-callback-key",
                )
            provider_send.assert_not_called()
        self.assertEqual(deliveries[0]["delivery_status"], "failed")
        self.assertEqual(
            deliveries[0]["error_message"], "https_callback_url_required"
        )

    def test_twilio_timeout_is_classified_as_unknown(self):
        provider = TwilioSmsProvider(
            "test-sid",
            "test-token",
            "+14155550000",
            "https://safeher.example/api/v1/sms/twilio/status",
        )
        with patch(
            "app.services.sms.urllib.request.urlopen",
            side_effect=TimeoutError("request timed out"),
        ):
            with self.assertRaises(SmsSubmissionUnknown):
                provider.send(
                    "+14155550100",
                    "test message",
                    delivery_id=42,
                )

    def test_twilio_timeout_response_is_classified_as_unknown(self):
        provider = TwilioSmsProvider(
            "test-sid",
            "test-token",
            "+14155550000",
        )
        timeout_response = urllib.error.HTTPError(
            "https://api.twilio.com",
            408,
            "Request Timeout",
            {},
            None,
        )
        with patch(
            "app.services.sms.urllib.request.urlopen",
            side_effect=timeout_response,
        ):
            with self.assertRaises(SmsSubmissionUnknown):
                provider.send("+14155550100", "test message")
        timeout_response.close()

    def test_twilio_request_correlates_callback_to_delivery(self):
        class FakeResponse:
            def __enter__(self):
                return self

            def __exit__(self, exception_type, exception, traceback):
                return False

            def read(self):
                return b'{"sid":"SM_SUBMITTED"}'

        provider = TwilioSmsProvider(
            "test-sid",
            "test-token",
            "+14155550000",
            "https://safeher.example/api/v1/sms/twilio/status",
        )
        with patch(
            "app.services.sms.urllib.request.urlopen",
            return_value=FakeResponse(),
        ) as urlopen:
            result = provider.send(
                "+14155550100",
                "test message",
                delivery_id=42,
            )

        request = urlopen.call_args.args[0]
        payload = urllib.parse.parse_qs(request.data.decode("ascii"))
        self.assertEqual(result["status"], "submitted")
        self.assertEqual(
            payload["StatusCallback"],
            [
                "https://safeher.example/api/v1/sms/twilio/status"
                "?delivery_id=42"
            ],
        )

    def test_duplicate_event_does_not_duplicate_or_resubmit(self):
        with self.app.app_context():
            db = get_db()
            db.execute(
                "INSERT INTO users "
                "(full_name, email, password_hash, phone_number, city) "
                "VALUES (?, ?, ?, '', '')",
                ("Duplicate SMS", "duplicate-sms@example.com", "hash"),
            )
            user_id = db.execute(
                "SELECT id FROM users WHERE email = ?",
                ("duplicate-sms@example.com",),
            ).fetchone()["id"]
            db.execute(
                "INSERT INTO emergency_contacts "
                "(user_id, full_name, phone_number, relationship) "
                "VALUES (?, 'Duplicate Contact', '+14155550101', 'Friend')",
                (user_id,),
            )
            db.commit()
            service = __import__(
                "app.services.emergency_events", fromlist=["record_test_mode_event"]
            )
            first, created, _ = service.record_test_mode_event(
                user_id,
                "test_mode_emergency",
                "confirmation",
                "duplicate-sms-key",
            )
            duplicate, duplicate_created, _ = service.record_test_mode_event(
                user_id,
                "test_mode_emergency",
                "confirmation",
                "duplicate-sms-key",
            )
            count = db.execute(
                "SELECT COUNT(*) FROM emergency_notification_deliveries"
            ).fetchone()[0]
        self.assertTrue(created)
        self.assertFalse(duplicate_created)
        self.assertEqual(first["id"], duplicate["id"])
        self.assertEqual(count, 1)

    def test_missing_twilio_credentials_are_recorded_as_failure(self):
        self.app.config.update(
            SMS_PROVIDER="twilio",
            SMS_LIVE_ENABLED=True,
            SMS_TWILIO_ACCOUNT_SID="",
            SMS_TWILIO_AUTH_TOKEN="",
            SMS_TWILIO_FROM="",
            SMS_TEST_RECIPIENT="+14155550100",
        )
        with self.app.app_context():
            db = get_db()
            db.execute(
                "INSERT INTO users "
                "(full_name, email, password_hash, phone_number, city) "
                "VALUES (?, ?, ?, '', '')",
                ("Missing Creds", "missing-creds@example.com", "hash"),
            )
            user_id = db.execute(
                "SELECT id FROM users WHERE email = ?",
                ("missing-creds@example.com",),
            ).fetchone()["id"]
            db.execute(
                "INSERT INTO emergency_contacts "
                "(user_id, full_name, phone_number, relationship, sms_consent) "
                "VALUES (?, 'Approved Contact', '+14155550100', 'Friend', 1)",
                (user_id,),
            )
            db.commit()
            service = __import__(
                "app.services.emergency_events", fromlist=["record_test_mode_event"]
            )
            _, _, deliveries = service.record_test_mode_event(
                user_id,
                "test_mode_emergency",
                "manual",
                "missing-credentials-key",
            )
        self.assertEqual(deliveries[0]["delivery_status"], "failed")
        self.assertEqual(deliveries[0]["error_message"], "missing_credentials")

    def test_consent_and_approved_recipient_are_enforced(self):
        self.app.config.update(
            SMS_PROVIDER="twilio",
            SMS_LIVE_ENABLED=True,
            SMS_TWILIO_ACCOUNT_SID="test-sid",
            SMS_TWILIO_AUTH_TOKEN="test-token",
            SMS_TWILIO_FROM="+14155550000",
            SMS_TEST_RECIPIENT="+14155550100",
        )
        with self.app.app_context():
            db = get_db()
            db.execute(
                "INSERT INTO users "
                "(full_name, email, password_hash, phone_number, city) "
                "VALUES (?, ?, ?, '', '')",
                ("Consent User", "consent@example.com", "hash"),
            )
            user_id = db.execute(
                "SELECT id FROM users WHERE email = ?",
                ("consent@example.com",),
            ).fetchone()["id"]
            db.execute(
                "INSERT INTO emergency_contacts "
                "(user_id, full_name, phone_number, relationship, sms_consent) "
                "VALUES (?, 'No Consent', '+14155550100', 'Friend', 0)",
                (user_id,),
            )
            db.commit()
            service = __import__(
                "app.services.emergency_events", fromlist=["record_test_mode_event"]
            )
            _, _, deliveries = service.record_test_mode_event(
                user_id,
                "test_mode_emergency",
                "manual",
                "consent-required-key",
            )
        self.assertEqual(deliveries[0]["delivery_status"], "failed")
        self.assertEqual(deliveries[0]["error_message"], "consent_required")

    def test_provider_error_is_recorded_as_failed(self):
        self.app.config.update(
            SMS_PROVIDER="twilio",
            SMS_LIVE_ENABLED=True,
            SMS_TWILIO_ACCOUNT_SID="test-sid",
            SMS_TWILIO_AUTH_TOKEN="test-token",
            SMS_TWILIO_FROM="+14155550000",
            SMS_TEST_RECIPIENT="+14155550100",
        )
        with self.app.app_context():
            db = get_db()
            db.execute(
                "INSERT INTO users "
                "(full_name, email, password_hash, phone_number, city) "
                "VALUES (?, ?, ?, '', '')",
                ("Provider Error", "provider-error@example.com", "hash"),
            )
            user_id = db.execute(
                "SELECT id FROM users WHERE email = ?",
                ("provider-error@example.com",),
            ).fetchone()["id"]
            db.execute(
                "INSERT INTO emergency_contacts "
                "(user_id, full_name, phone_number, relationship, sms_consent) "
                "VALUES (?, 'Provider Contact', '+14155550100', 'Friend', 1)",
                (user_id,),
            )
            self.mark_contact_verified(db, user_id, "Provider Contact")
            self.mark_contact_verified(db, user_id, "Provider Contact")
            db.commit()

            def provider_error(*args, **kwargs):
                raise SmsProviderError("SMS provider request failed.")

            with patch.object(TwilioSmsProvider, "send", provider_error):
                service = __import__(
                    "app.services.emergency_events",
                    fromlist=["record_test_mode_event"],
                )
                _, _, deliveries = service.record_test_mode_event(
                    user_id,
                    "test_mode_emergency",
                    "manual",
                    "provider-error-key",
                )
        self.assertEqual(deliveries[0]["delivery_status"], "failed")
        self.assertEqual(
            deliveries[0]["error_message"], "SMS provider request failed."
        )

    def test_unverified_consented_contact_is_rejected_without_provider_call(self):
        self.app.config.update(
            SMS_PROVIDER="twilio",
            SMS_LIVE_ENABLED=True,
            SMS_TWILIO_ACCOUNT_SID="test-sid",
            SMS_TWILIO_AUTH_TOKEN="test-token",
            SMS_TWILIO_FROM="+14155550000",
            SMS_TEST_RECIPIENT="+14155550100",
        )
        with self.app.app_context():
            db = get_db()
            db.execute(
                "INSERT INTO users "
                "(full_name, email, password_hash, phone_number, city) "
                "VALUES (?, ?, ?, '', '')",
                ("Unverified", "unverified@example.com", "hash"),
            )
            user_id = db.execute(
                "SELECT id FROM users WHERE email = ?",
                ("unverified@example.com",),
            ).fetchone()["id"]
            db.execute(
                "INSERT INTO emergency_contacts "
                "(user_id, full_name, phone_number, relationship, sms_consent) "
                "VALUES (?, 'Unverified Contact', '+14155550100', 'Friend', 1)",
                (user_id,),
            )
            db.commit()
            with patch.object(TwilioSmsProvider, "send") as provider_send:
                service = __import__(
                    "app.services.emergency_events",
                    fromlist=["record_test_mode_event"],
                )
                _, _, deliveries = service.record_test_mode_event(
                    user_id,
                    "test_mode_emergency",
                    "manual",
                    "unverified-contact-key",
                )
            provider_send.assert_not_called()
        self.assertEqual(deliveries[0]["delivery_status"], "failed")
        self.assertEqual(
            deliveries[0]["error_message"], "phone_verification_required"
        )

    def test_live_dispatch_sends_to_multiple_verified_allowlisted_contacts(self):
        app = create_app(
            {
                "TESTING": False,
                "DATABASE": os.path.join(self.temp_dir.name, "multi-live.db"),
                "SECRET_KEY": "multi-recipient-test-secret",
                "SMS_PROVIDER": "twilio",
                "SMS_LIVE_ENABLED": True,
                "SMS_TWILIO_ACCOUNT_SID": "test-sid",
                "SMS_TWILIO_AUTH_TOKEN": "test-token",
                "SMS_TWILIO_FROM": "+14155550000",
                "SMS_ALLOWED_RECIPIENTS": "+14155550100,+442070313000",
                "SMS_TEST_RECIPIENT": "",
                "SMS_STATUS_CALLBACK_URL": "https://safeher.example/callback",
            }
        )
        sent = []

        def capture_send(recipient, message, sender=None, delivery_id=None):
            sent.append((recipient, message, delivery_id))
            return {
                "status": "submitted",
                "provider_message_id": f"SM_{len(sent)}",
            }

        with app.app_context():
            db = get_db()
            db.execute(
                "INSERT INTO users "
                "(full_name, email, password_hash, phone_number, city) "
                "VALUES (?, ?, ?, '', '')",
                ("Avery Example", "multi-live@example.com", "hash"),
            )
            user_id = db.execute(
                "SELECT id FROM users WHERE email = ?",
                ("multi-live@example.com",),
            ).fetchone()["id"]
            for name, phone in (
                ("First Contact", "+14155550100"),
                ("Second Contact", "+442070313000"),
            ):
                db.execute(
                    "INSERT INTO emergency_contacts "
                    "(user_id, full_name, phone_number, relationship, "
                    "sms_consent, sms_consent_at, sms_verified_at) "
                    "VALUES (?, ?, ?, 'Friend', 1, CURRENT_TIMESTAMP, "
                    "CURRENT_TIMESTAMP)",
                    (user_id, name, phone),
                )
            db.commit()

            with patch.object(TwilioSmsProvider, "send", side_effect=capture_send):
                service = __import__(
                    "app.services.emergency_events",
                    fromlist=["record_test_mode_event"],
                )
                event, created, deliveries = service.record_test_mode_event(
                    user_id,
                    "test_mode_emergency",
                    "manual",
                    "multi-live-contact-key",
                    {
                        "latitude": 51.5074,
                        "longitude": -0.1278,
                        "captured_at": datetime.now(timezone.utc).isoformat(),
                    },
                )

        self.assertTrue(created)
        self.assertEqual(
            {item[0] for item in sent},
            {"+14155550100", "+442070313000"},
        )
        self.assertEqual(len(sent), 2)
        self.assertEqual(len({item[2] for item in sent}), 2)
        for _, message, _ in sent:
            self.assertIn("SAFEHER-AI EMERGENCY ALERT", message)
            self.assertIn("Avery Example", message)
            self.assertIn("contact or assist them immediately", message)
            self.assertIn("https://maps.google.com/?q=51.507400,-0.127800", message)
        self.assertEqual(
            [item["delivery_status"] for item in deliveries],
            ["submitted", "submitted"],
        )
        self.assertEqual(
            {item["masked_phone_number"] for item in deliveries},
            {"•••• 0100", "•••• 3000"},
        )

    def twilio_signature(self, form, delivery_id=None):
        callback_url = build_twilio_callback_url(
            self.app.config["SMS_STATUS_CALLBACK_URL"],
            delivery_id,
        )
        data = callback_url
        for name in sorted(form):
            data += name + form[name]
        digest = hmac.new(
            b"test-auth-token",
            data.encode("utf-8"),
            hashlib.sha1,
        ).digest()
        return base64.b64encode(digest).decode("ascii")

    def create_callback_delivery(self, status="submitted"):
        with self.app.app_context():
            db = get_db()
            db.execute(
                "DELETE FROM users WHERE email = 'callback@example.com'"
            )
            db.execute(
                "INSERT INTO users "
                "(full_name, email, password_hash, phone_number, city) "
                "VALUES (?, ?, ?, '', '')",
                ("Callback Owner", "callback@example.com", "hash"),
            )
            user_id = db.execute(
                "SELECT id FROM users WHERE email = ?",
                ("callback@example.com",),
            ).fetchone()["id"]
            db.execute(
                "INSERT INTO emergency_contacts "
                "(user_id, full_name, phone_number, relationship, sms_consent) "
                "VALUES (?, 'Callback Contact', '+14155550100', 'Friend', 1)",
                (user_id,),
            )
            contact_id = db.execute(
                "SELECT id FROM emergency_contacts WHERE user_id = ?",
                (user_id,),
            ).fetchone()["id"]
            db.execute(
                "INSERT INTO emergency_events "
                "(user_id, event_type, trigger_reason, test_mode, idempotency_key) "
                "VALUES (?, 'test_mode_emergency', 'manual', 1, 'callback-key')",
                (user_id,),
            )
            event_id = db.execute(
                "SELECT id FROM emergency_events WHERE idempotency_key = 'callback-key'"
            ).fetchone()["id"]
            db.execute(
                "INSERT INTO emergency_notification_deliveries "
                "(user_id, emergency_event_id, contact_id, notification_type, "
                "delivery_status, provider_name, provider_message_id) "
                "VALUES (?, ?, ?, 'sms', ?, 'twilio', 'SM_CALLBACK_TEST')",
                (user_id, event_id, contact_id, status),
            )
            db.commit()

    def test_valid_twilio_callback_updates_delivered_status(self):
        self.create_callback_delivery()
        form = {"MessageSid": "SM_CALLBACK_TEST", "MessageStatus": "delivered"}
        response = self.client.post(
            "/api/v1/sms/twilio/status",
            data=form,
            headers={"X-Twilio-Signature": self.twilio_signature(form)},
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.get_json()["updated"])
        with self.app.app_context():
            status = get_db().execute(
                "SELECT delivery_status FROM emergency_notification_deliveries"
            ).fetchone()["delivery_status"]
        self.assertEqual(status, "delivered")

    def test_invalid_twilio_callback_signature_is_rejected(self):
        self.create_callback_delivery()
        response = self.client.post(
            "/api/v1/sms/twilio/status",
            data={"MessageSid": "SM_CALLBACK_TEST", "MessageStatus": "delivered"},
            headers={"X-Twilio-Signature": "invalid-signature"},
        )
        self.assertEqual(response.status_code, 403)
        with self.app.app_context():
            status = get_db().execute(
                "SELECT delivery_status FROM emergency_notification_deliveries"
            ).fetchone()["delivery_status"]
        self.assertEqual(status, "submitted")

    def test_failed_and_undelivered_callbacks_set_failed(self):
        for index, provider_status in enumerate(("failed", "undelivered")):
            with self.subTest(provider_status=provider_status):
                self.create_callback_delivery()
                form = {
                    "MessageSid": "SM_CALLBACK_TEST",
                    "MessageStatus": provider_status,
                    "ErrorCode": "30003",
                }
                response = self.client.post(
                    "/api/v1/sms/twilio/status",
                    data=form,
                    headers={"X-Twilio-Signature": self.twilio_signature(form)},
                )
                self.assertEqual(response.status_code, 200)
                with self.app.app_context():
                    row = get_db().execute(
                        "SELECT delivery_status, error_message "
                        "FROM emergency_notification_deliveries"
                    ).fetchone()
                self.assertEqual(row["delivery_status"], "failed")
                self.assertIn("30003", row["error_message"])
                if index == 0:
                    with self.app.app_context():
                        get_db().execute(
                            "DELETE FROM emergency_notification_deliveries"
                        )
                        get_db().execute("DELETE FROM emergency_events")
                        get_db().execute("DELETE FROM emergency_contacts")
                        get_db().execute("DELETE FROM users")
                        get_db().commit()

    def test_unknown_provider_message_id_is_rejected(self):
        form = {"MessageSid": "SM_UNKNOWN", "MessageStatus": "delivered"}
        response = self.client.post(
            "/api/v1/sms/twilio/status",
            data=form,
            headers={"X-Twilio-Signature": self.twilio_signature(form)},
        )
        self.assertEqual(response.status_code, 404)

    def test_duplicate_callback_does_not_corrupt_status(self):
        self.create_callback_delivery()
        form = {"MessageSid": "SM_CALLBACK_TEST", "MessageStatus": "delivered"}
        headers = {"X-Twilio-Signature": self.twilio_signature(form)}
        first = self.client.post(
            "/api/v1/sms/twilio/status", data=form, headers=headers
        )
        duplicate = self.client.post(
            "/api/v1/sms/twilio/status", data=form, headers=headers
        )
        self.assertEqual(first.status_code, 200)
        self.assertEqual(duplicate.status_code, 200)
        self.assertFalse(duplicate.get_json()["updated"])

    def post_status_callback(self, status, error_code="", delivery_id=None):
        form = {
            "MessageSid": "SM_CALLBACK_TEST",
            "MessageStatus": status,
        }
        if error_code:
            form["ErrorCode"] = error_code
        path = "/api/v1/sms/twilio/status"
        if delivery_id is not None:
            path += f"?delivery_id={delivery_id}"
        return self.client.post(
            path,
            data=form,
            headers={
                "X-Twilio-Signature": self.twilio_signature(
                    form, delivery_id
                )
            },
        )

    def configure_live_twilio(self):
        self.app.config.update(
            SMS_PROVIDER="twilio",
            SMS_LIVE_ENABLED=True,
            SMS_TWILIO_ACCOUNT_SID="test-sid",
            SMS_TWILIO_AUTH_TOKEN="test-auth-token",
            SMS_TWILIO_FROM="+14155550000",
            SMS_TEST_RECIPIENT="+14155550100",
            SMS_STATUS_CALLBACK_URL=(
                "https://safeher.example/api/v1/sms/twilio/status"
            ),
        )

    def create_unknown_twilio_event(self, idempotency_key):
        self.configure_live_twilio()
        with self.app.app_context():
            db = get_db()
            db.execute(
                "INSERT INTO users "
                "(full_name, email, password_hash, phone_number, city) "
                "VALUES (?, ?, ?, '', '')",
                ("Unknown Submission", "unknown-submission@example.com", "hash"),
            )
            user_id = db.execute(
                "SELECT id FROM users WHERE email = ?",
                ("unknown-submission@example.com",),
            ).fetchone()["id"]
            db.execute(
                "INSERT INTO emergency_contacts "
                "(user_id, full_name, phone_number, relationship, sms_consent) "
                "VALUES (?, 'Unknown Contact', '+14155550100', 'Friend', 1)",
                (user_id,),
            )
            self.mark_contact_verified(db, user_id, "Unknown Contact")
            db.commit()
            service = __import__(
                "app.services.emergency_events",
                fromlist=["record_test_mode_event"],
            )
            with patch.object(
                TwilioSmsProvider,
                "send",
                side_effect=SmsSubmissionUnknown(
                    "SMS provider request outcome is unknown."
                ),
            ) as provider_send:
                event, created, deliveries = service.record_test_mode_event(
                    user_id,
                    "test_mode_emergency",
                    "manual",
                    idempotency_key,
                )
                duplicate, duplicate_created, duplicate_deliveries = (
                    service.record_test_mode_event(
                        user_id,
                        "test_mode_emergency",
                        "manual",
                        idempotency_key,
                    )
                )
            row = db.execute(
                """
                SELECT id, delivery_status, provider_name, provider_message_id,
                       user_id, emergency_event_id, contact_id
                FROM emergency_notification_deliveries
                WHERE emergency_event_id = ?
                """,
                (event["id"],),
            ).fetchone()
        return (
            event,
            created,
            deliveries,
            duplicate,
            duplicate_created,
            duplicate_deliveries,
            row,
            provider_send.call_count,
        )

    def test_unknown_timeout_is_not_retried_for_duplicate_event(self):
        (
            event,
            created,
            deliveries,
            duplicate,
            duplicate_created,
            duplicate_deliveries,
            row,
            send_count,
        ) = self.create_unknown_twilio_event("unknown-timeout-key")

        self.assertTrue(created)
        self.assertFalse(duplicate_created)
        self.assertEqual(event["id"], duplicate["id"])
        self.assertEqual(deliveries[0]["delivery_status"], "unknown")
        self.assertEqual(duplicate_deliveries[0]["delivery_status"], "unknown")
        self.assertEqual(row["delivery_status"], "unknown")
        self.assertEqual(row["provider_name"], "twilio")
        self.assertIsNone(row["provider_message_id"])
        self.assertEqual(send_count, 1)

    def test_confirmed_failed_callback_is_not_retried_for_same_event(self):
        (
            event,
            _,
            _,
            _,
            _,
            _,
            row,
            _,
        ) = self.create_unknown_twilio_event("failed-callback-no-retry-key")

        callback = self.post_status_callback(
            "undelivered",
            error_code="30003",
            delivery_id=row["id"],
        )
        self.assertTrue(callback.get_json()["updated"])

        with patch.object(TwilioSmsProvider, "send") as provider_send:
            with self.app.app_context():
                duplicate, created, deliveries = __import__(
                    "app.services.emergency_events",
                    fromlist=["record_test_mode_event"],
                ).record_test_mode_event(
                    row["user_id"],
                    "test_mode_emergency",
                    "manual",
                    "failed-callback-no-retry-key",
                )
            provider_send.assert_not_called()

        self.assertFalse(created)
        self.assertEqual(event["id"], duplicate["id"])
        self.assertEqual(deliveries[0]["delivery_status"], "failed")

    def test_signed_callback_reconciles_unknown_submission_once(self):
        (
            event,
            _,
            _,
            _,
            _,
            _,
            row,
            send_count,
        ) = self.create_unknown_twilio_event("unknown-callback-key")

        delivered = self.post_status_callback(
            "delivered",
            delivery_id=row["id"],
        )
        duplicate = self.post_status_callback(
            "delivered",
            delivery_id=row["id"],
        )

        self.assertEqual(delivered.status_code, 200)
        self.assertTrue(delivered.get_json()["updated"])
        self.assertEqual(duplicate.status_code, 200)
        self.assertFalse(duplicate.get_json()["updated"])
        with self.app.app_context():
            reconciled = get_db().execute(
                """
                SELECT delivery_status, provider_message_id
                FROM emergency_notification_deliveries
                WHERE id = ?
                """,
                (row["id"],),
            ).fetchone()
        self.assertEqual(reconciled["delivery_status"], "delivered")
        self.assertEqual(reconciled["provider_message_id"], "SM_CALLBACK_TEST")
        self.assertEqual(send_count, 1)

    def test_failed_callback_reconciles_unknown_submission(self):
        (
            _,
            _,
            _,
            _,
            _,
            _,
            row,
            _,
        ) = self.create_unknown_twilio_event("unknown-failure-callback-key")

        response = self.post_status_callback(
            "undelivered",
            error_code="30003",
            delivery_id=row["id"],
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.get_json()["updated"])
        with self.app.app_context():
            reconciled = get_db().execute(
                """
                SELECT delivery_status, provider_message_id, error_message
                FROM emergency_notification_deliveries
                WHERE id = ?
                """,
                (row["id"],),
            ).fetchone()
        self.assertEqual(reconciled["delivery_status"], "failed")
        self.assertEqual(reconciled["provider_message_id"], "SM_CALLBACK_TEST")
        self.assertEqual(reconciled["error_message"], "undelivered:30003")

    def test_late_timeout_result_cannot_overwrite_callback(self):
        (
            _,
            _,
            _,
            _,
            _,
            _,
            row,
            _,
        ) = self.create_unknown_twilio_event("unknown-callback-race-key")

        from app.repositories.emergency_event_notifications import (
            apply_authenticated_status_callback,
            update_delivery,
        )

        with self.app.app_context():
            db = get_db()
            db.execute(
                """
                UPDATE emergency_notification_deliveries
                SET delivery_status = 'pending'
                WHERE id = ?
                """,
                (row["id"],),
            )
            db.commit()
            updated = apply_authenticated_status_callback(
                db,
                "twilio",
                "SM_CALLBACK_TEST",
                "delivered",
                delivery_id=row["id"],
            )
            update_delivery(
                db,
                row["user_id"],
                row["emergency_event_id"],
                row["contact_id"],
                "unknown",
                "twilio",
                error_message="SMS provider request outcome is unknown.",
                expected_status="pending",
            )
            status = db.execute(
                "SELECT delivery_status FROM emergency_notification_deliveries "
                "WHERE id = ?",
                (row["id"],),
            ).fetchone()["delivery_status"]

        self.assertTrue(updated)
        self.assertEqual(status, "delivered")

    def test_valid_pending_submitted_delivered_transitions(self):
        self.create_callback_delivery(status="pending")

        submitted = self.post_status_callback("queued")
        delivered = self.post_status_callback("delivered")

        self.assertTrue(submitted.get_json()["updated"])
        self.assertTrue(delivered.get_json()["updated"])
        with self.app.app_context():
            status = get_db().execute(
                "SELECT delivery_status FROM emergency_notification_deliveries"
            ).fetchone()["delivery_status"]
        self.assertEqual(status, "delivered")

    def test_failed_notification_cannot_later_become_delivered(self):
        self.create_callback_delivery()

        failed = self.post_status_callback("failed", error_code="30003")
        delayed_delivery = self.post_status_callback("delivered")

        self.assertTrue(failed.get_json()["updated"])
        self.assertFalse(delayed_delivery.get_json()["updated"])
        with self.app.app_context():
            row = get_db().execute(
                "SELECT delivery_status, error_message "
                "FROM emergency_notification_deliveries"
            ).fetchone()
        self.assertEqual(row["delivery_status"], "failed")
        self.assertEqual(row["error_message"], "failed:30003")

    def test_delivered_notification_cannot_later_become_failed(self):
        self.create_callback_delivery()

        delivered = self.post_status_callback("delivered")
        delayed_failure = self.post_status_callback(
            "undelivered", error_code="30003"
        )

        self.assertTrue(delivered.get_json()["updated"])
        self.assertFalse(delayed_failure.get_json()["updated"])
        with self.app.app_context():
            status = get_db().execute(
                "SELECT delivery_status FROM emergency_notification_deliveries"
            ).fetchone()["delivery_status"]
        self.assertEqual(status, "delivered")

    def test_out_of_order_submitted_callback_does_not_regress_delivered(self):
        self.create_callback_delivery(status="pending")

        delivered = self.post_status_callback("delivered")
        delayed_submission = self.post_status_callback("queued")

        self.assertTrue(delivered.get_json()["updated"])
        self.assertFalse(delayed_submission.get_json()["updated"])
        with self.app.app_context():
            status = get_db().execute(
                "SELECT delivery_status FROM emergency_notification_deliveries"
            ).fetchone()["delivery_status"]
        self.assertEqual(status, "delivered")

    def test_stale_callback_cannot_overwrite_a_concurrent_terminal_status(self):
        from app.repositories.emergency_event_notifications import (
            apply_authenticated_status_callback,
        )

        class FakeCursor:
            def __init__(self, row=None, rowcount=-1):
                self.row = row
                self.rowcount = rowcount

            def fetchone(self):
                return self.row

        class ConcurrentUpdateDatabase:
            status = "submitted"

            def execute(self, statement, params):
                if statement.lstrip().startswith("SELECT"):
                    self.status = "failed"
                    return FakeCursor(
                        {
                            "id": 1,
                            "delivery_status": "submitted",
                            "provider_message_id": "SM_CALLBACK_TEST",
                            "error_message": None,
                        }
                    )

                if (
                    "AND delivery_status = ?" not in statement
                    or self.status == params[-1]
                ):
                    self.status = params[0]
                    return FakeCursor(rowcount=1)
                return FakeCursor(rowcount=0)

            def commit(self):
                pass

        db = ConcurrentUpdateDatabase()
        updated = apply_authenticated_status_callback(
            db, "twilio", "SM_CALLBACK_TEST", "delivered"
        )

        self.assertFalse(updated)
        self.assertEqual(db.status, "failed")

    def test_live_sms_disabled_does_not_call_provider(self):
        self.app.config.update(
            SMS_PROVIDER="twilio",
            SMS_LIVE_ENABLED=False,
            SMS_TWILIO_ACCOUNT_SID="test-sid",
            SMS_TWILIO_AUTH_TOKEN="test-token",
            SMS_TWILIO_FROM="+14155550000",
            SMS_TEST_RECIPIENT="+14155550100",
        )
        with self.app.app_context():
            db = get_db()
            db.execute(
                "INSERT INTO users "
                "(full_name, email, password_hash, phone_number, city) "
                "VALUES (?, ?, ?, '', '')",
                ("Disabled Live", "disabled-live@example.com", "hash"),
            )
            user_id = db.execute(
                "SELECT id FROM users WHERE email = ?",
                ("disabled-live@example.com",),
            ).fetchone()["id"]
            db.execute(
                "INSERT INTO emergency_contacts "
                "(user_id, full_name, phone_number, relationship, sms_consent) "
                "VALUES (?, 'Disabled Contact', '+14155550100', 'Friend', 1)",
                (user_id,),
            )
            db.commit()
            with patch.object(TwilioSmsProvider, "send") as provider_send:
                service = __import__(
                    "app.services.emergency_events",
                    fromlist=["record_test_mode_event"],
                )
                _, _, deliveries = service.record_test_mode_event(
                    user_id,
                    "test_mode_emergency",
                    "manual",
                    "live-disabled-key",
                )
            provider_send.assert_not_called()
        self.assertEqual(deliveries[0]["delivery_status"], "failed")
        self.assertEqual(deliveries[0]["error_message"], "live_sms_disabled")

    def test_allowlist_mismatch_is_blocked(self):
        self.app.config.update(
            SMS_PROVIDER="twilio",
            SMS_LIVE_ENABLED=True,
            SMS_TWILIO_ACCOUNT_SID="test-sid",
            SMS_TWILIO_AUTH_TOKEN="test-token",
            SMS_TWILIO_FROM="+14155550000",
            SMS_TEST_RECIPIENT="+14155550100",
        )
        with self.app.app_context():
            db = get_db()
            db.execute(
                "INSERT INTO users "
                "(full_name, email, password_hash, phone_number, city) "
                "VALUES (?, ?, ?, '', '')",
                ("Allowlist", "allowlist@example.com", "hash"),
            )
            user_id = db.execute(
                "SELECT id FROM users WHERE email = ?",
                ("allowlist@example.com",),
            ).fetchone()["id"]
            db.execute(
                "INSERT INTO emergency_contacts "
                "(user_id, full_name, phone_number, relationship, sms_consent) "
                "VALUES (?, 'Mismatch Contact', '+14155550199', 'Friend', 1)",
                (user_id,),
            )
            self.mark_contact_verified(db, user_id, "Mismatch Contact")
            db.commit()
            with patch.object(TwilioSmsProvider, "send") as provider_send:
                service = __import__(
                    "app.services.emergency_events",
                    fromlist=["record_test_mode_event"],
                )
                _, _, deliveries = service.record_test_mode_event(
                    user_id,
                    "test_mode_emergency",
                    "manual",
                    "allowlist-mismatch-key",
                )
            provider_send.assert_not_called()
        self.assertEqual(
            deliveries[0]["error_message"], "recipient_not_approved"
        )

    def test_submitted_status_without_callback_is_not_delivered(self):
        self.app.config.update(
            SMS_PROVIDER="twilio",
            SMS_LIVE_ENABLED=True,
            SMS_TWILIO_ACCOUNT_SID="test-sid",
            SMS_TWILIO_AUTH_TOKEN="test-token",
            SMS_TWILIO_FROM="+14155550000",
            SMS_TEST_RECIPIENT="+14155550100",
        )
        with self.app.app_context():
            db = get_db()
            db.execute(
                "INSERT INTO users "
                "(full_name, email, password_hash, phone_number, city) "
                "VALUES (?, ?, ?, '', '')",
                ("Submitted", "submitted@example.com", "hash"),
            )
            user_id = db.execute(
                "SELECT id FROM users WHERE email = ?",
                ("submitted@example.com",),
            ).fetchone()["id"]
            db.execute(
                "INSERT INTO emergency_contacts "
                "(user_id, full_name, phone_number, relationship, sms_consent) "
                "VALUES (?, 'Submitted Contact', '+14155550100', 'Friend', 1)",
                (user_id,),
            )
            self.mark_contact_verified(db, user_id, "Submitted Contact")
            db.commit()
            with patch.object(
                TwilioSmsProvider,
                "send",
                return_value={
                    "status": "submitted",
                    "provider_message_id": "SM_SUBMITTED",
                },
            ):
                service = __import__(
                    "app.services.emergency_events",
                    fromlist=["record_test_mode_event"],
                )
                _, _, deliveries = service.record_test_mode_event(
                    user_id,
                    "test_mode_emergency",
                    "manual",
                    "submitted-status-key",
                )
        self.assertEqual(deliveries[0]["delivery_status"], "submitted")
        self.assertNotEqual(deliveries[0]["delivery_status"], "delivered")

    def test_persistent_rate_limit_is_shared_across_threads(self):
        self.app.config.update(
            SMS_NOTIFICATION_RATE_LIMIT=2,
            SMS_NOTIFICATION_RATE_WINDOW_SECONDS=3600,
        )
        from app.services.sms import _rate_limit_available

        with self.app.app_context():
            db = get_db()
            db.execute(
                "INSERT INTO users "
                "(id, full_name, email, password_hash, phone_number, city) "
                "VALUES (987654, 'Rate User', 'rate-user@example.com', "
                "'hash', '', '')"
            )
            db.commit()

        results = []
        lock = threading.Lock()

        def attempt():
            with self.app.app_context():
                allowed = _rate_limit_available(987654)
            with lock:
                results.append(allowed)

        threads = [
            threading.Thread(target=attempt)
            for _ in range(5)
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        self.assertEqual(sum(results), 2)

    def test_sqlite_rate_limit_lock_returns_temporary_unavailable(self):
        from app.services.sms import _rate_limit_available

        class LockedDatabase:
            in_transaction = False

            def execute(self, statement, *args):
                if statement == "BEGIN IMMEDIATE":
                    raise sqlite3.OperationalError("database is locked")
                raise AssertionError("rate-limit SQL continued after lock failure")

            def rollback(self):
                self.rolled_back = True

        db = LockedDatabase()
        with patch("app.services.sms.get_db", return_value=db):
            with self.app.app_context():
                with self.assertRaises(SmsRateLimitUnavailable):
                    _rate_limit_available(123)
        self.assertTrue(db.rolled_back)

    def test_dispatch_records_rate_limit_contention_without_provider_send(self):
        self.app.config.update(
            SMS_PROVIDER="twilio",
            SMS_LIVE_ENABLED=True,
            SMS_TWILIO_ACCOUNT_SID="test-sid",
            SMS_TWILIO_AUTH_TOKEN="test-token",
            SMS_TWILIO_FROM="+14155550000",
            SMS_STATUS_CALLBACK_URL="https://safeher.example/callback",
            SMS_TEST_RECIPIENT="+14155550100",
        )
        with self.app.app_context():
            db = get_db()
            db.execute(
                "INSERT INTO users "
                "(full_name, email, password_hash, phone_number, city) "
                "VALUES (?, ?, ?, '', '')",
                ("Rate Contention", "rate-contention@example.com", "hash"),
            )
            user_id = db.execute(
                "SELECT id FROM users WHERE email = ?",
                ("rate-contention@example.com",),
            ).fetchone()["id"]
            db.execute(
                "INSERT INTO emergency_contacts "
                "(user_id, full_name, phone_number, relationship, sms_consent) "
                "VALUES (?, 'Rate Contact', '+14155550100', 'Friend', 1)",
                (user_id,),
            )
            self.mark_contact_verified(db, user_id, "Rate Contact")
            db.commit()
            with patch(
                "app.services.sms._rate_limit_available",
                side_effect=SmsRateLimitUnavailable(
                    "SMS rate limiting is temporarily unavailable."
                ),
            ), patch.object(TwilioSmsProvider, "send") as provider_send:
                service = __import__(
                    "app.services.emergency_events",
                    fromlist=["record_test_mode_event"],
                )
                _, _, deliveries = service.record_test_mode_event(
                    user_id,
                    "test_mode_emergency",
                    "manual",
                    "rate-contention-key",
                )
            provider_send.assert_not_called()
        self.assertEqual(deliveries[0]["delivery_status"], "failed")
        self.assertEqual(
            deliveries[0]["error_message"],
            "rate_limit_temporarily_unavailable",
        )


if __name__ == "__main__":
    unittest.main()
