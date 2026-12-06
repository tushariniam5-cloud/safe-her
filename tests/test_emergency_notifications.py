import os
import tempfile
import threading
import unittest
from unittest.mock import patch

from app import create_app
from app.db import get_db


class EmergencyNotificationsTestCase(unittest.TestCase):
    def setUp(self):
        project_root = os.path.dirname(os.path.dirname(__file__))
        self.temp_dir = tempfile.TemporaryDirectory(
            dir=os.path.join(project_root, "instance")
        )
        self.app = create_app(
            {
                "TESTING": True,
                "DATABASE": os.path.join(
                    self.temp_dir.name, "emergency-notifications.db"
                ),
                "SECRET_KEY": "emergency-notifications-test-secret",
                "SMS_PROVIDER": "mock",
                "SMS_LIVE_ENABLED": False,
            }
        )
        self.client = self.app.test_client()
        self.register_and_login(
            self.client, "Notification Owner", "notification-owner@example.com"
        )

    def tearDown(self):
        self.temp_dir.cleanup()

    def register_and_login(self, client, full_name, email):
        client.get("/register")
        with client.session_transaction() as session:
            csrf_token = session["_csrf_token"]
        response = client.post(
            "/register",
            data={
                "csrf_token": csrf_token,
                "full_name": full_name,
                "email": email,
                "password": "SafePassword123",
                "confirm_password": "SafePassword123",
            },
        )
        self.assertEqual(response.status_code, 302)

        client.get("/login")
        with client.session_transaction() as session:
            csrf_token = session["_csrf_token"]
        response = client.post(
            "/login",
            data={
                "csrf_token": csrf_token,
                "email": email,
                "password": "SafePassword123",
            },
        )
        self.assertEqual(response.status_code, 302)

    def csrf_token(self, client, path):
        client.get(path)
        with client.session_transaction() as session:
            return session["_csrf_token"]

    def add_contact(self, client, full_name, phone_number, sms_consent=False):
        token = self.csrf_token(client, "/contacts")
        form_data = {
            "csrf_token": token,
            "full_name": full_name,
            "phone_number": phone_number,
            "relationship": "Friend",
        }
        if sms_consent:
            form_data["sms_consent"] = "on"
        response = client.post(
            "/contacts",
            data=form_data,
        )
        self.assertEqual(response.status_code, 302)

    def post_event(
        self,
        client=None,
        idempotency_key="notification-event-key",
        headers=None,
        trigger_reason="confirmation",
    ):
        client = client or self.client
        token = self.csrf_token(client, "/voice-sos")
        request_headers = {"X-CSRF-Token": token}
        if headers is not None:
            request_headers.update(headers)
        return client.post(
            "/api/v1/emergency-events",
            json={
                "event_type": "test_mode_emergency",
                "trigger_reason": trigger_reason,
                "idempotency_key": idempotency_key,
            },
            headers=request_headers,
        )

    def test_manual_event_uses_mock_service_for_consented_contact(self):
        self.add_contact(
            self.client,
            "Manual SOS Contact",
            "+1 (650) 253-1234",
            sms_consent=True,
        )

        response = self.post_event(
            trigger_reason="manual",
            idempotency_key="manual-consented-notification",
        )

        self.assertEqual(response.status_code, 201)
        delivery = response.get_json()["notifications"][0]
        self.assertEqual(delivery["contact_name"], "Manual SOS Contact")
        self.assertEqual(delivery["delivery_status"], "simulated")
        self.assertEqual(delivery["provider_name"], "mock")
        self.assertEqual(delivery["masked_phone_number"], "•••• 1234")
        self.assertNotIn("+16502531234", repr(response.get_json()))

    def test_event_creates_simulated_deliveries_for_multiple_contacts(self):
        self.add_contact(self.client, "Alex Contact", "+1 (650) 253-0000")
        self.add_contact(self.client, "Casey Contact", "+44 20 7031 3000")

        response = self.post_event()

        self.assertEqual(response.status_code, 201)
        deliveries = response.get_json()["notifications"]
        self.assertEqual(len(deliveries), 2)
        self.assertEqual(
            {delivery["contact_name"] for delivery in deliveries},
            {"Alex Contact", "Casey Contact"},
        )
        self.assertTrue(
            all(delivery["notification_type"] == "sms" for delivery in deliveries)
        )
        self.assertTrue(
            all(delivery["delivery_status"] == "simulated" for delivery in deliveries)
        )
        self.assertTrue(
            all(delivery["created_at"] for delivery in deliveries)
        )
        self.assertIn("•••• 0000", {d["masked_phone_number"] for d in deliveries})
        self.assertIn("•••• 3000", {d["masked_phone_number"] for d in deliveries})
        self.assertNotIn("+16502530000", repr(deliveries))
        self.assertNotIn("+442070313000", repr(deliveries))

        with self.app.app_context():
            rows = get_db().execute(
                """
                SELECT n.user_id, n.delivery_status, n.notification_type,
                       c.user_id AS contact_owner_id
                FROM emergency_notification_deliveries AS n
                JOIN emergency_contacts AS c ON c.id = n.contact_id
                ORDER BY n.id
                """
            ).fetchall()
        self.assertEqual(len(rows), 2)
        self.assertTrue(
            all(
                row["user_id"] == row["contact_owner_id"]
                and row["delivery_status"] == "simulated"
                and row["notification_type"] == "sms"
                for row in rows
            )
        )

    def test_event_without_contacts_returns_no_simulated_deliveries(self):
        response = self.post_event()

        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.get_json()["notifications"], [])
        with self.app.app_context():
            count = get_db().execute(
                "SELECT COUNT(*) FROM emergency_notification_deliveries"
            ).fetchone()[0]
        self.assertEqual(count, 0)

    def test_duplicate_event_submission_does_not_duplicate_deliveries(self):
        self.add_contact(self.client, "Alex Contact", "+1 (650) 253-0000")

        first = self.post_event()
        duplicate = self.post_event()

        self.assertEqual(first.status_code, 201)
        self.assertEqual(duplicate.status_code, 200)
        self.assertTrue(duplicate.get_json()["idempotent"])
        self.assertEqual(
            first.get_json()["event_id"], duplicate.get_json()["event_id"]
        )
        self.assertEqual(
            first.get_json()["notifications"],
            duplicate.get_json()["notifications"],
        )
        with self.app.app_context():
            counts = get_db().execute(
                """
                SELECT
                    (SELECT COUNT(*) FROM emergency_events) AS event_count,
                    (SELECT COUNT(*) FROM emergency_notification_deliveries)
                        AS delivery_count
                """
            ).fetchone()
        self.assertEqual(counts["event_count"], 1)
        self.assertEqual(counts["delivery_count"], 1)

    def test_same_key_retry_recovers_dispatch_failure_without_duplicate_event(self):
        from app.services.emergency_events import (
            dispatch_emergency_sms as real_dispatch,
            record_test_mode_event,
        )

        self.add_contact(self.client, "Retry Contact", "+1 415 555 0100")
        with self.client.session_transaction() as session:
            user_id = session["user_id"]

        dispatch_attempts = []

        def fail_first_dispatch(*args):
            dispatch_attempts.append(args)
            if len(dispatch_attempts) == 1:
                raise RuntimeError("dispatch interrupted before contact processing")
            return real_dispatch(*args)

        with patch(
            "app.services.emergency_events.dispatch_emergency_sms",
            side_effect=fail_first_dispatch,
        ) as dispatch, patch(
            "app.services.sms.MockSmsProvider.send",
            return_value={"status": "simulated", "provider_message_id": None},
        ) as provider_send:
            with self.app.app_context():
                with self.assertRaises(RuntimeError):
                    record_test_mode_event(
                        user_id,
                        "test_mode_emergency",
                        "confirmation",
                        "dispatch-recovery-key",
                    )

            with self.app.app_context():
                retried_event, created, retry_deliveries = record_test_mode_event(
                    user_id,
                    "test_mode_emergency",
                    "confirmation",
                    "dispatch-recovery-key",
                )
                duplicate_event, duplicate_created, duplicate_deliveries = (
                    record_test_mode_event(
                        user_id,
                        "test_mode_emergency",
                        "confirmation",
                        "dispatch-recovery-key",
                    )
                )
                counts = get_db().execute(
                    "SELECT (SELECT COUNT(*) FROM emergency_events) AS events, "
                    "(SELECT COUNT(*) FROM emergency_notification_deliveries) "
                    "AS deliveries"
                ).fetchone()

        self.assertFalse(created)
        self.assertFalse(duplicate_created)
        self.assertEqual(retried_event["id"], duplicate_event["id"])
        self.assertEqual(retry_deliveries, duplicate_deliveries)
        self.assertEqual(retry_deliveries[0]["delivery_status"], "simulated")
        self.assertEqual(dispatch.call_count, 3)
        provider_send.assert_called_once()
        self.assertEqual(counts["events"], 1)
        self.assertEqual(counts["deliveries"], 1)

    def test_same_key_retry_recovers_confirmed_failure_without_resending_success(self):
        from app.services.emergency_events import record_test_mode_event
        from app.services.sms import SmsProviderError, TwilioSmsProvider

        self.app.config.update(
            SMS_PROVIDER="twilio",
            SMS_LIVE_ENABLED=True,
            SMS_TWILIO_ACCOUNT_SID="test-account",
            SMS_TWILIO_AUTH_TOKEN="test-auth-token",
            SMS_TWILIO_FROM="+14155550000",
            SMS_TEST_RECIPIENT="+14155550100",
            SMS_STATUS_CALLBACK_URL="https://safeher.example/callback",
        )
        self.add_contact(
            self.client, "Alpha Contact", "+1 415 555 0100", sms_consent=True
        )
        self.add_contact(
            self.client, "Beta Contact", "+1 415 555 0100", sms_consent=True
        )
        with self.client.session_transaction() as session:
            user_id = session["user_id"]

        outcomes = [
            {"status": "submitted", "provider_message_id": "SM_ALPHA"},
            SmsProviderError("provider definitively rejected this attempt"),
            {"status": "submitted", "provider_message_id": "SM_BETA"},
        ]

        def mocked_send(*args, **kwargs):
            outcome = outcomes.pop(0)
            if isinstance(outcome, Exception):
                raise outcome
            return outcome

        with patch.object(TwilioSmsProvider, "send", side_effect=mocked_send) as send:
            with self.app.app_context():
                first_event, created, first_deliveries = record_test_mode_event(
                    user_id,
                    "test_mode_emergency",
                    "confirmation",
                    "failed-delivery-retry-key",
                )
                retried_event, retry_created, retry_deliveries = record_test_mode_event(
                    user_id,
                    "test_mode_emergency",
                    "confirmation",
                    "failed-delivery-retry-key",
                )
                duplicate_event, duplicate_created, duplicate_deliveries = (
                    record_test_mode_event(
                        user_id,
                        "test_mode_emergency",
                        "confirmation",
                        "failed-delivery-retry-key",
                    )
                )
                event_count = get_db().execute(
                    "SELECT COUNT(*) FROM emergency_events"
                ).fetchone()[0]
                delivery_count = get_db().execute(
                    "SELECT COUNT(*) FROM emergency_notification_deliveries"
                ).fetchone()[0]

        self.assertTrue(created)
        self.assertFalse(retry_created)
        self.assertFalse(duplicate_created)
        self.assertEqual(first_event["id"], retried_event["id"])
        self.assertEqual(retried_event["id"], duplicate_event["id"])
        self.assertEqual(
            [item["delivery_status"] for item in first_deliveries],
            ["submitted", "failed"],
        )
        self.assertEqual(
            [item["delivery_status"] for item in retry_deliveries],
            ["submitted", "submitted"],
        )
        self.assertEqual(retry_deliveries, duplicate_deliveries)
        self.assertEqual(send.call_count, 3)
        self.assertEqual(event_count, 1)
        self.assertEqual(delivery_count, 2)

    def test_concurrent_same_key_requests_claim_each_contact_once(self):
        from app.services.emergency_events import record_test_mode_event
        from app.services.sms import MockSmsProvider

        self.add_contact(self.client, "Concurrent Contact", "+1 415 555 0100")
        with self.client.session_transaction() as session:
            user_id = session["user_id"]

        send_started = threading.Event()
        allow_send_to_finish = threading.Event()
        send_calls = []
        results = []
        errors = []

        def blocked_mock_send(recipient, message, sender=None):
            send_calls.append(recipient)
            send_started.set()
            if not allow_send_to_finish.wait(timeout=5):
                raise RuntimeError("mock provider test timed out")
            return {"status": "simulated", "provider_message_id": None}

        def submit_same_event():
            try:
                with self.app.app_context():
                    results.append(
                        record_test_mode_event(
                            user_id,
                            "test_mode_emergency",
                            "confirmation",
                            "concurrent-dispatch-key",
                        )
                    )
            except Exception as error:
                errors.append(error)

        first_request = threading.Thread(target=submit_same_event)
        second_request = threading.Thread(target=submit_same_event)
        with patch.object(MockSmsProvider, "send", side_effect=blocked_mock_send):
            first_request.start()
            try:
                self.assertTrue(send_started.wait(timeout=5))
                second_request.start()
                second_request.join(timeout=5)
            finally:
                allow_send_to_finish.set()
                first_request.join(timeout=5)
                if second_request.ident is not None:
                    second_request.join(timeout=5)

        self.assertFalse(first_request.is_alive())
        self.assertFalse(second_request.is_alive())
        self.assertEqual(errors, [])
        self.assertEqual(len(results), 2)
        self.assertEqual(send_calls, ["+14155550100"])
        self.assertEqual(results[0][0]["id"], results[1][0]["id"])
        with self.app.app_context():
            counts = get_db().execute(
                "SELECT (SELECT COUNT(*) FROM emergency_events) AS events, "
                "(SELECT COUNT(*) FROM emergency_notification_deliveries) "
                "AS deliveries"
            ).fetchone()
            status = get_db().execute(
                "SELECT delivery_status FROM emergency_notification_deliveries"
            ).fetchone()["delivery_status"]
        self.assertEqual(counts["events"], 1)
        self.assertEqual(counts["deliveries"], 1)
        self.assertEqual(status, "simulated")

    def test_only_authenticated_users_contacts_receive_simulated_records(self):
        self.add_contact(self.client, "Owner Contact", "+1 (650) 253-0000")
        other_client = self.app.test_client()
        self.register_and_login(
            other_client, "Other User", "other-notification-owner@example.com"
        )
        self.add_contact(other_client, "Other Contact", "+44 20 7031 3000")
        with self.client.session_transaction() as session:
            owner_id = session["user_id"]
        with other_client.session_transaction() as session:
            other_user_id = session["user_id"]

        response = self.post_event()

        self.assertEqual(response.status_code, 201)
        deliveries = response.get_json()["notifications"]
        self.assertEqual(
            [delivery["contact_name"] for delivery in deliveries],
            ["Owner Contact"],
        )
        with self.app.app_context():
            rows = get_db().execute(
                """
                SELECT n.user_id, c.user_id AS contact_owner_id
                FROM emergency_notification_deliveries AS n
                JOIN emergency_contacts AS c ON c.id = n.contact_id
                """
            ).fetchall()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["user_id"], owner_id)
        self.assertEqual(rows[0]["contact_owner_id"], owner_id)
        self.assertNotEqual(rows[0]["contact_owner_id"], other_user_id)

    def test_unauthenticated_and_invalid_csrf_requests_create_no_records(self):
        anonymous = self.app.test_client().post(
            "/api/v1/emergency-events",
            json={
                "event_type": "test_mode_emergency",
                "trigger_reason": "confirmation",
                "idempotency_key": "anonymous-notification-key",
            },
        )
        invalid_csrf = self.post_event(
            headers={"X-CSRF-Token": "invalid-csrf-token"}
        )

        self.assertEqual(anonymous.status_code, 401)
        self.assertEqual(invalid_csrf.status_code, 400)
        with self.app.app_context():
            counts = get_db().execute(
                """
                SELECT
                    (SELECT COUNT(*) FROM emergency_events) AS event_count,
                    (SELECT COUNT(*) FROM emergency_notification_deliveries)
                        AS delivery_count
                """
            ).fetchone()
        self.assertEqual(counts["event_count"], 0)
        self.assertEqual(counts["delivery_count"], 0)


if __name__ == "__main__":
    unittest.main()
