import os
import sqlite3
import tempfile
import unittest
from datetime import datetime, timezone

from app import create_app
from app.db import get_db
from app.services.emergency_events import record_test_mode_event
from app.services.location import save_last_known_location


class EmergencyEventsTestCase(unittest.TestCase):
    def setUp(self):
        project_root = os.path.dirname(os.path.dirname(__file__))
        self.temp_dir = tempfile.TemporaryDirectory(
            dir=os.path.join(project_root, "instance")
        )
        self.app = create_app(
            {
                "TESTING": True,
                "DATABASE": os.path.join(self.temp_dir.name, "emergency-events.db"),
                "SECRET_KEY": "emergency-events-test-secret",
            }
        )
        self.client = self.app.test_client()
        self.register_and_login(self.client, "Event Owner", "event-owner@example.com")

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

    def csrf_token(self, client=None):
        client = client or self.client
        response = client.get("/voice-sos")
        self.assertEqual(response.status_code, 200)
        with client.session_transaction() as session:
            return session["_csrf_token"]

    def post_event(self, client=None, trigger_reason="confirmation", **overrides):
        client = client or self.client
        payload = {
            "event_type": "test_mode_emergency",
            "trigger_reason": trigger_reason,
            "idempotency_key": "test-key-001",
        }
        payload.update(overrides)
        return client.post(
            "/api/v1/emergency-events",
            json=payload,
            headers={"X-CSRF-Token": self.csrf_token(client)},
        )

    def test_confirmation_event_persists_owner_and_test_mode_without_transcript(self):
        with self.client.session_transaction() as session:
            owner_id = session["user_id"]
        response = self.post_event(
            trigger_reason="confirmation",
            user_id=999999,
            test_mode=False,
            transcript="Help me",
        )

        self.assertEqual(response.status_code, 201)
        result = response.get_json()
        self.assertEqual(result["event_type"], "test_mode_emergency")
        self.assertEqual(result["trigger_reason"], "confirmation")
        self.assertTrue(result["test_mode"])
        self.assertFalse(result["idempotent"])
        self.assertEqual(
            result["location"],
            {
                "latitude": None,
                "longitude": None,
                "timestamp": None,
                "source": "unavailable",
            },
        )
        self.assertNotIn("transcript", result)

        with self.app.app_context():
            event = get_db().execute(
                "SELECT id, user_id, event_type, trigger_reason, test_mode, "
                "created_at, idempotency_key FROM emergency_events"
            ).fetchone()
            columns = {
                row["name"]
                for row in get_db().execute(
                    "PRAGMA table_info(emergency_events)"
                ).fetchall()
            }
        self.assertEqual(event["id"], result["event_id"])
        self.assertEqual(event["user_id"], owner_id)
        self.assertEqual(event["test_mode"], 1)
        self.assertEqual(event["idempotency_key"], "test-key-001")
        self.assertTrue(event["created_at"])
        self.assertNotIn("transcript", columns)

    def test_timeout_reason_is_persisted(self):
        response = self.post_event(trigger_reason="timeout")

        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.get_json()["trigger_reason"], "timeout")

    def test_manual_sos_event_uses_its_own_trigger_reason(self):
        with self.client.session_transaction() as session:
            owner_id = session["user_id"]
        response = self.post_event(trigger_reason="manual", user_id=999999)

        self.assertEqual(response.status_code, 201)
        result = response.get_json()
        self.assertEqual(result["event_type"], "test_mode_emergency")
        self.assertEqual(result["trigger_reason"], "manual")
        self.assertTrue(result["test_mode"])
        self.assertFalse(result["idempotent"])
        with self.app.app_context():
            event = get_db().execute(
                "SELECT user_id, event_type, trigger_reason, test_mode "
                "FROM emergency_events"
            ).fetchone()
        self.assertEqual(event["user_id"], owner_id)
        self.assertEqual(event["event_type"], "test_mode_emergency")
        self.assertEqual(event["trigger_reason"], "manual")
        self.assertEqual(event["test_mode"], 1)

    def test_manual_sos_duplicate_submission_is_idempotent(self):
        first_location = {
            "latitude": 51.5074,
            "longitude": -0.1278,
            "captured_at": datetime.now(timezone.utc).isoformat(),
        }
        later_location = {
            "latitude": 40.7128,
            "longitude": -74.006,
            "captured_at": datetime.now(timezone.utc).isoformat(),
        }
        first = self.post_event(
            trigger_reason="manual", location=first_location
        )
        duplicate = self.post_event(
            trigger_reason="manual", location=later_location
        )

        self.assertEqual(first.status_code, 201)
        self.assertEqual(duplicate.status_code, 200)
        self.assertEqual(
            first.get_json()["event_id"], duplicate.get_json()["event_id"]
        )
        self.assertTrue(duplicate.get_json()["idempotent"])
        self.assertEqual(duplicate.get_json()["trigger_reason"], "manual")
        self.assertEqual(
            duplicate.get_json()["location"],
            first.get_json()["location"],
        )
        self.assertEqual(duplicate.get_json()["location"]["source"], "fresh")
        with self.app.app_context():
            count = get_db().execute(
                "SELECT COUNT(*) FROM emergency_events "
                "WHERE trigger_reason = 'manual'"
            ).fetchone()[0]
        self.assertEqual(count, 1)

    def test_sos_event_attaches_fresh_browser_location(self):
        captured_at = datetime.now(timezone.utc).isoformat()
        response = self.post_event(
            trigger_reason="manual",
            idempotency_key="fresh-location-key",
            location={
                "latitude": 51.5074,
                "longitude": -0.1278,
                "captured_at": captured_at,
            },
        )

        self.assertEqual(response.status_code, 201)
        location = response.get_json()["location"]
        self.assertAlmostEqual(location["latitude"], 51.5074)
        self.assertAlmostEqual(location["longitude"], -0.1278)
        self.assertEqual(location["source"], "fresh")
        self.assertTrue(location["timestamp"].endswith("Z"))
        with self.app.app_context():
            saved_event = get_db().execute(
                """
                SELECT location_latitude, location_longitude,
                       location_timestamp, location_source
                FROM emergency_events WHERE idempotency_key = ?
                """,
                ("fresh-location-key",),
            ).fetchone()
        self.assertAlmostEqual(saved_event["location_latitude"], 51.5074)
        self.assertAlmostEqual(saved_event["location_longitude"], -0.1278)
        self.assertEqual(saved_event["location_source"], "fresh")

    def test_sos_event_uses_saved_location_when_fresh_location_is_missing(self):
        with self.client.session_transaction() as session:
            owner_id = session["user_id"]
        captured_at = "2026-11-30T12:00:00.000Z"
        with self.app.app_context():
            save_last_known_location(
                owner_id,
                40.7128,
                -74.006,
                25,
                captured_at,
            )

        response = self.post_event(
            trigger_reason="manual",
            idempotency_key="saved-location-key",
        )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(
            response.get_json()["location"],
            {
                "latitude": 40.7128,
                "longitude": -74.006,
                "timestamp": captured_at,
                "source": "saved",
            },
        )
        with self.app.app_context():
            saved_event = get_db().execute(
                """
                SELECT location_latitude, location_longitude,
                       location_timestamp, location_source
                FROM emergency_events WHERE idempotency_key = ?
                """,
                ("saved-location-key",),
            ).fetchone()
        self.assertEqual(saved_event["location_timestamp"], captured_at)
        self.assertEqual(saved_event["location_source"], "saved")

    def test_stale_or_invalid_fresh_location_uses_saved_location(self):
        with self.client.session_transaction() as session:
            owner_id = session["user_id"]
        saved_timestamp = "2026-11-30T12:00:00.000Z"
        with self.app.app_context():
            save_last_known_location(
                owner_id, 40.7128, -74.006, 25, saved_timestamp
            )

        candidates = (
            (
                "stale-location-key",
                {
                    "latitude": 51.5074,
                    "longitude": -0.1278,
                    "captured_at": "2020-01-01T00:00:00Z",
                },
            ),
            (
                "invalid-location-key",
                {
                    "latitude": 91,
                    "longitude": 200,
                    "captured_at": "2026-12-02T10:00:00Z",
                },
            ),
        )
        for idempotency_key, candidate in candidates:
            with self.subTest(idempotency_key=idempotency_key):
                response = self.post_event(
                    trigger_reason="manual",
                    idempotency_key=idempotency_key,
                    location=candidate,
                )
                self.assertEqual(response.status_code, 201)
                location = response.get_json()["location"]
                self.assertEqual(location["source"], "saved")
                self.assertEqual(location["timestamp"], saved_timestamp)
                self.assertEqual(location["latitude"], 40.7128)

    def test_manual_sos_endpoint_requires_authentication_and_valid_csrf(self):
        anonymous_response = self.app.test_client().post(
            "/api/v1/emergency-events",
            json={
                "event_type": "test_mode_emergency",
                "trigger_reason": "manual",
                "idempotency_key": "anonymous-manual-key",
            },
        )
        missing_csrf_response = self.client.post(
            "/api/v1/emergency-events",
            json={
                "event_type": "test_mode_emergency",
                "trigger_reason": "manual",
                "idempotency_key": "missing-csrf-manual-key",
            },
        )
        invalid_csrf_response = self.client.post(
            "/api/v1/emergency-events",
            json={
                "event_type": "test_mode_emergency",
                "trigger_reason": "manual",
                "idempotency_key": "invalid-csrf-manual-key",
            },
            headers={"X-CSRF-Token": "invalid-token"},
        )

        self.assertEqual(anonymous_response.status_code, 401)
        self.assertEqual(missing_csrf_response.status_code, 400)
        self.assertEqual(invalid_csrf_response.status_code, 400)
        with self.app.app_context():
            count = get_db().execute(
                "SELECT COUNT(*) FROM emergency_events"
            ).fetchone()[0]
        self.assertEqual(count, 0)

    def test_repeated_idempotency_key_returns_the_existing_event(self):
        first = self.post_event()
        second = self.post_event()

        self.assertEqual(first.status_code, 201)
        self.assertEqual(second.status_code, 200)
        self.assertEqual(
            first.get_json()["event_id"], second.get_json()["event_id"]
        )
        self.assertTrue(second.get_json()["idempotent"])
        with self.app.app_context():
            count = get_db().execute(
                "SELECT COUNT(*) FROM emergency_events"
            ).fetchone()[0]
        self.assertEqual(count, 1)

    def test_event_endpoint_requires_authentication_and_csrf(self):
        anonymous_response = self.app.test_client().post(
            "/api/v1/emergency-events",
            json={
                "event_type": "test_mode_emergency",
                "trigger_reason": "confirmation",
                "idempotency_key": "anonymous-key",
            },
        )
        csrf_response = self.client.post(
            "/api/v1/emergency-events",
            json={
                "event_type": "test_mode_emergency",
                "trigger_reason": "confirmation",
                "idempotency_key": "missing-csrf-key",
            },
        )

        self.assertEqual(anonymous_response.status_code, 401)
        self.assertEqual(csrf_response.status_code, 400)
        self.assertEqual(
            anonymous_response.get_json()["error"], "authentication_required"
        )
        self.assertEqual(
            csrf_response.get_json()["error"], "csrf_validation_failed"
        )

    def test_owner_is_taken_from_session_and_other_users_cannot_reuse_key(self):
        with self.client.session_transaction() as session:
            owner_id = session["user_id"]
        owner_response = self.post_event(user_id=999999)

        other_client = self.app.test_client()
        self.register_and_login(
            other_client, "Other User", "other-event-owner@example.com"
        )
        other_response = self.post_event(client=other_client, user_id=owner_id)

        self.assertEqual(owner_response.status_code, 201)
        self.assertEqual(other_response.status_code, 409)
        self.assertNotIn("event_id", other_response.get_json())
        with self.app.app_context():
            events = get_db().execute(
                "SELECT id, user_id FROM emergency_events"
            ).fetchall()
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["user_id"], owner_id)

    def test_unsupported_event_values_are_rejected(self):
        invalid_type = self.post_event(event_type="real_emergency")
        invalid_reason = self.post_event(
            idempotency_key="invalid-reason-key", trigger_reason="cancelled"
        )

        self.assertEqual(invalid_type.status_code, 400)
        self.assertEqual(invalid_reason.status_code, 400)
        with self.app.app_context():
            count = get_db().execute(
                "SELECT COUNT(*) FROM emergency_events"
            ).fetchone()[0]
        self.assertEqual(count, 0)

    def test_manual_trigger_migration_preserves_existing_events_and_deliveries(self):
        database_path = os.path.join(self.temp_dir.name, "legacy-events.db")
        connection = sqlite3.connect(database_path)
        connection.execute("PRAGMA foreign_keys = ON")
        connection.executescript(
            """
            CREATE TABLE users (
                id INTEGER PRIMARY KEY,
                full_name TEXT NOT NULL,
                email TEXT NOT NULL UNIQUE,
                password_hash TEXT NOT NULL,
                phone_number TEXT NOT NULL DEFAULT '',
                city TEXT NOT NULL DEFAULT '',
                profile_picture TEXT,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE emergency_contacts (
                id INTEGER PRIMARY KEY,
                user_id INTEGER NOT NULL,
                full_name TEXT NOT NULL,
                phone_number TEXT NOT NULL,
                relationship TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE
            );
            CREATE TABLE emergency_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                event_type TEXT NOT NULL
                    CHECK (event_type = 'test_mode_emergency'),
                trigger_reason TEXT NOT NULL
                    CHECK (trigger_reason IN ('confirmation', 'timeout')),
                test_mode INTEGER NOT NULL DEFAULT 1 CHECK (test_mode = 1),
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                idempotency_key TEXT NOT NULL UNIQUE
                    CHECK (length(idempotency_key) BETWEEN 1 AND 128),
                FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE
            );
            CREATE TABLE emergency_notification_deliveries (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                emergency_event_id INTEGER NOT NULL,
                contact_id INTEGER NOT NULL,
                notification_type TEXT NOT NULL CHECK (notification_type = 'sms'),
                delivery_status TEXT NOT NULL
                    CHECK (delivery_status = 'simulated'),
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE,
                FOREIGN KEY (emergency_event_id)
                    REFERENCES emergency_events (id) ON DELETE CASCADE,
                FOREIGN KEY (contact_id)
                    REFERENCES emergency_contacts (id) ON DELETE CASCADE,
                UNIQUE (emergency_event_id, contact_id)
            );
            INSERT INTO users (id, full_name, email, password_hash)
            VALUES (1, 'Legacy User', 'legacy@example.com', 'legacy-hash');
            INSERT INTO emergency_contacts
                (id, user_id, full_name, phone_number, relationship)
            VALUES (2, 1, 'Legacy Contact', '+14155550100', 'Friend');
            INSERT INTO emergency_events
                (id, user_id, event_type, trigger_reason, test_mode,
                 created_at, idempotency_key)
            VALUES
                (3, 1, 'test_mode_emergency', 'confirmation', 1,
                 '2026-01-02 03:04:05', 'legacy-event-key');
            INSERT INTO emergency_notification_deliveries
                (id, user_id, emergency_event_id, contact_id,
                 notification_type, delivery_status, created_at)
            VALUES
                (4, 1, 3, 2, 'sms', 'simulated', '2026-01-02 03:04:05');
            """
        )
        connection.commit()
        connection.close()

        migrated_app = create_app(
            {
                "TESTING": True,
                "DATABASE": database_path,
                "SECRET_KEY": "manual-sos-migration-test-secret",
            }
        )
        with migrated_app.app_context():
            db = get_db()
            old_event = db.execute(
                "SELECT id, user_id, trigger_reason, created_at, idempotency_key "
                ", location_latitude, location_longitude, location_timestamp, "
                "location_source FROM emergency_events WHERE id = 3"
            ).fetchone()
            old_user = db.execute(
                "SELECT id, full_name FROM users WHERE id = 1"
            ).fetchone()
            old_delivery = db.execute(
                "SELECT id, emergency_event_id, contact_id, delivery_status "
                "FROM emergency_notification_deliveries WHERE id = 4"
            ).fetchone()
            foreign_key_errors = db.execute(
                "PRAGMA foreign_key_check"
            ).fetchall()
            manual_event, created, _ = record_test_mode_event(
                1,
                "test_mode_emergency",
                "manual",
                "new-manual-event-key",
            )
            total_events = db.execute(
                "SELECT COUNT(*) FROM emergency_events"
            ).fetchone()[0]

        self.assertEqual(old_user["id"], 1)
        self.assertEqual(old_user["full_name"], "Legacy User")
        self.assertEqual(old_event["id"], 3)
        self.assertEqual(old_event["user_id"], 1)
        self.assertEqual(old_event["trigger_reason"], "confirmation")
        self.assertEqual(old_event["created_at"], "2026-01-02 03:04:05")
        self.assertEqual(old_event["idempotency_key"], "legacy-event-key")
        self.assertIsNone(old_event["location_latitude"])
        self.assertIsNone(old_event["location_longitude"])
        self.assertIsNone(old_event["location_timestamp"])
        self.assertEqual(old_event["location_source"], "unavailable")
        self.assertEqual(old_delivery["id"], 4)
        self.assertEqual(old_delivery["emergency_event_id"], 3)
        self.assertEqual(old_delivery["contact_id"], 2)
        self.assertEqual(old_delivery["delivery_status"], "simulated")
        self.assertEqual(foreign_key_errors, [])
        self.assertTrue(created)
        self.assertEqual(manual_event["trigger_reason"], "manual")
        self.assertEqual(total_events, 2)


if __name__ == "__main__":
    unittest.main()
