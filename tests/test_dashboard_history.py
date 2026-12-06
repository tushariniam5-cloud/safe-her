import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

from app import create_app
from app.db import get_db


class DashboardHistoryTestCase(unittest.TestCase):
    def setUp(self):
        project_root = os.path.dirname(os.path.dirname(__file__))
        self.temp_dir = tempfile.TemporaryDirectory(
            dir=os.path.join(project_root, "instance")
        )
        self.app = create_app(
            {
                "TESTING": True,
                "DATABASE": os.path.join(self.temp_dir.name, "history.db"),
                "SECRET_KEY": "dashboard-history-test-secret",
            }
        )
        self.client = self.app.test_client()
        self._register_and_login()

    def tearDown(self):
        self.temp_dir.cleanup()

    def _csrf_token(self, path):
        self.client.get(path)
        with self.client.session_transaction() as session:
            return session["_csrf_token"]

    def _register_and_login(self):
        token = self._csrf_token("/register")
        response = self.client.post(
            "/register",
            data={
                "csrf_token": token,
                "full_name": "History Owner",
                "email": "history-owner@example.com",
                "password": "SafePassword123",
                "confirm_password": "SafePassword123",
            },
        )
        self.assertEqual(response.status_code, 302)

        token = self._csrf_token("/login")
        response = self.client.post(
            "/login",
            data={
                "csrf_token": token,
                "email": "history-owner@example.com",
                "password": "SafePassword123",
            },
        )
        self.assertEqual(response.status_code, 302)

    def _create_event(
        self,
        db,
        user_id,
        key,
        location_source="unavailable",
        location_timestamp=None,
    ):
        db.execute(
            """
            INSERT INTO emergency_events
                (user_id, event_type, trigger_reason, test_mode,
                 idempotency_key, location_source, location_timestamp)
            VALUES (?, 'test_mode_emergency', 'manual', 1, ?, ?, ?)
            """,
            (user_id, key, location_source, location_timestamp),
        )
        return db.execute(
            "SELECT id FROM emergency_events WHERE idempotency_key = ?",
            (key,),
        ).fetchone()["id"]

    def _add_notification(
        self, db, user_id, event_id, index, status, phone_number
    ):
        db.execute(
            """
            INSERT INTO emergency_contacts
                (user_id, full_name, phone_number, relationship)
            VALUES (?, ?, ?, 'Friend')
            """,
            (user_id, f"Contact {index}", phone_number),
        )
        contact_id = db.execute(
            """
            SELECT id FROM emergency_contacts
            WHERE user_id = ? AND full_name = ?
            """,
            (user_id, f"Contact {index}"),
        ).fetchone()["id"]
        provider_name = "mock" if status == "simulated" else "twilio"
        db.execute(
            """
            INSERT INTO emergency_notification_deliveries
                (user_id, emergency_event_id, contact_id, notification_type,
                 delivery_status, provider_name, recipient_phone)
            VALUES (?, ?, ?, 'sms', ?, ?, ?)
            """,
            (
                user_id,
                event_id,
                contact_id,
                status,
                provider_name,
                phone_number,
            ),
        )

    def test_dashboard_history_requires_login(self):
        response = self.app.test_client().get("/dashboard")

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/login")

    def test_empty_history_has_helpful_message(self):
        response = self.client.get("/dashboard")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Emergency notification history", response.data)
        self.assertIn(b"No emergency events yet", response.data)

    def test_dashboard_exposes_manual_sos_countdown_and_history_targets(self):
        response = self.client.get("/dashboard")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b'id="manual-sos-countdown-remaining">15</strong>', response.data)
        self.assertIn(b'id="manual-sos-cancel"', response.data)
        self.assertIn(b'id="emergency-history-list"', response.data)
        self.assertIn(b'id="emergency-history-empty"', response.data)
        self.assertIn(b"notification attempts begin", response.data)

    def test_history_displays_statuses_masked_numbers_and_only_owner_data(self):
        statuses = (
            "simulated",
            "pending",
            "in_flight",
            "submitted",
            "delivered",
            "failed",
            "unknown",
        )
        with self.client.session_transaction() as session:
            owner_id = session["user_id"]
        location_timestamp = (
            datetime.now(timezone.utc) - timedelta(minutes=2)
        ).isoformat(timespec="milliseconds").replace("+00:00", "Z")
        with self.app.app_context():
            db = get_db()
            owner_event_id = self._create_event(
                db,
                owner_id,
                "history-owner-event",
                "saved",
                location_timestamp,
            )
            for index, status in enumerate(statuses, start=1):
                self._add_notification(
                    db,
                    owner_id,
                    owner_event_id,
                    index,
                    status,
                    f"+141555500{index:02d}",
                )

            db.execute(
                """
                INSERT INTO users
                    (full_name, email, password_hash, phone_number, city)
                VALUES ('Other Owner', 'other-history@example.com', 'hash', '', '')
                """
            )
            other_owner_id = db.execute(
                "SELECT id FROM users WHERE email = 'other-history@example.com'"
            ).fetchone()["id"]
            other_event_id = self._create_event(
                db, other_owner_id, "history-other-event"
            )
            self._add_notification(
                db,
                other_owner_id,
                other_event_id,
                99,
                "submitted",
                "+19995550999",
            )
            db.execute(
                """
                UPDATE emergency_notification_deliveries
                SET provider_name = 'private-other-provider'
                WHERE emergency_event_id = ?
                """,
                (other_event_id,),
            )
            db.commit()

        response = self.client.get("/dashboard")
        page = response.data.decode("utf-8")

        self.assertEqual(response.status_code, 200)
        for status in statuses:
            if status != "in_flight":
                self.assertIn(status.upper(), page)
        self.assertIn(
            "IN FLIGHT — a notification attempt is still being processed", page
        )
        self.assertIn("no real SMS was sent", page)
        self.assertIn("provider accepted; delivery is not confirmed", page)
        self.assertIn("Saved last-known location (not live)", page)
        self.assertIn(f"Captured at {location_timestamp}", page)
        self.assertIn("•••• 0001", page)
        self.assertNotIn("+14155550001", page)
        self.assertNotIn("private-other-provider", page)
        self.assertNotIn("+19995550999", page)

    def test_history_does_not_display_invalid_or_future_location_timestamps(self):
        with self.client.session_transaction() as session:
            owner_id = session["user_id"]
        future_timestamp = (
            datetime.now(timezone.utc) + timedelta(minutes=1)
        ).isoformat(timespec="milliseconds").replace("+00:00", "Z")
        with self.app.app_context():
            db = get_db()
            self._create_event(
                db,
                owner_id,
                "history-future-location",
                "saved",
                future_timestamp,
            )
            self._create_event(
                db,
                owner_id,
                "history-invalid-location",
                "saved",
                "not-a-timestamp",
            )
            db.commit()

        page = self.client.get("/dashboard").data.decode("utf-8")

        self.assertIn("Saved last-known location (not live)", page)
        self.assertEqual(page.count("Capture time unavailable"), 2)
        self.assertNotIn("not-a-timestamp", page)
        self.assertNotIn(future_timestamp, page)


if __name__ == "__main__":
    unittest.main()
