import os
import sqlite3
import tempfile
import unittest

from app import create_app


class FallAssistancePageTestCase(unittest.TestCase):
    def setUp(self):
        project_root = os.path.dirname(os.path.dirname(__file__))
        self.temp_dir = tempfile.TemporaryDirectory(
            dir=os.path.join(project_root, "instance")
        )
        self.app = create_app(
            {
                "TESTING": True,
                "DATABASE": os.path.join(self.temp_dir.name, "fall-assistance.db"),
                "SECRET_KEY": "fall-assistance-test-secret",
            }
        )
        self.client = self.app.test_client()
        self._register_and_login()

    def tearDown(self):
        self.temp_dir.cleanup()

    def _register_and_login(self):
        self._create_account(self.client, "Fall Prototype", "fall-prototype@example.com")

    @staticmethod
    def _create_account(client, name, email):
        client.get("/register")
        with client.session_transaction() as session:
            token = session["_csrf_token"]
        response = client.post(
            "/register",
            data={
                "csrf_token": token,
                "full_name": name,
                "email": email,
                "password": "SafePassword123",
                "confirm_password": "SafePassword123",
            },
        )
        if response.status_code != 302:
            raise AssertionError("Test account registration failed.")
        client.get("/login")
        with client.session_transaction() as session:
            token = session["_csrf_token"]
        response = client.post(
            "/login",
            data={"csrf_token": token, "email": email, "password": "SafePassword123"},
        )
        if response.status_code != 302:
            raise AssertionError("Test account login failed.")

    def _confirm(self, client, trigger_type, confirmation_key):
        client.get("/fall-assistance")
        with client.session_transaction() as session:
            csrf_token = session["_csrf_token"]
        return client.post(
            "/fall-assistance/confirm",
            json={
                "trigger_type": trigger_type,
                "confirmation_key": confirmation_key,
            },
            headers={"X-CSRF-Token": csrf_token},
        )

    def test_page_requires_authentication(self):
        response = self.app.test_client().get("/fall-assistance")

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/login")

    def test_page_offers_motion_controls_and_discloses_prototype_boundaries(self):
        response = self.client.get("/fall-assistance")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.assertIn(b"Start motion monitoring", response.data)
        self.assertIn(b"Request assistance manually", response.data)
        self.assertIn(b"Confirmation countdown", response.data)
        self.assertIn(b"not a certified fall detector", response.data)
        self.assertIn(b"does not send SMS", response.data)
        self.assertNotIn(b"data-event-endpoint", response.data)

    def test_dashboard_links_to_fall_assistance_prototype(self):
        response = self.client.get("/dashboard")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b'href="/fall-assistance"', response.data)
        self.assertIn(b"Open fall assistance", response.data)

    def test_explicit_confirmation_is_persisted_once_as_local_only(self):
        first = self._confirm(self.client, "manual", "fall-confirmation-manual-1")
        repeated = self._confirm(self.client, "manual", "fall-confirmation-manual-1")

        self.assertEqual(first.status_code, 201)
        self.assertEqual(first.headers["Cache-Control"], "no-store")
        self.assertEqual(repeated.status_code, 200)
        self.assertTrue(first.json["created"])
        self.assertFalse(repeated.json["created"])
        self.assertEqual(first.json["id"], repeated.json["id"])
        self.assertEqual(first.json["confirmation_status"], "confirmed")
        self.assertEqual(first.json["delivery_status"], "local_only")
        self.assertEqual(first.json["trigger_type"], "manual")
        self.assertTrue(first.json["created_at_iso"].endswith("Z"))

        connection = sqlite3.connect(self.app.config["DATABASE"])
        try:
            count = connection.execute(
                "SELECT COUNT(*) FROM fall_assistance_history"
            ).fetchone()[0]
        finally:
            connection.close()
        self.assertEqual(count, 1)

    def test_history_is_newest_first_and_user_scoped(self):
        manual = self._confirm(self.client, "manual", "fall-history-manual")
        sensor = self._confirm(self.client, "sensor", "fall-history-sensor")
        self.assertEqual(manual.status_code, 201)
        self.assertEqual(sensor.status_code, 201)

        owner_page = self.client.get("/fall-assistance").data
        sensor_position = owner_page.index(b"Sensor confirmation")
        manual_position = owner_page.index(b"Manual confirmation")
        self.assertLess(sensor_position, manual_position)
        self.assertIn(sensor.json["created_at"].encode() + b" UTC", owner_page)
        self.assertIn(b"LOCAL ONLY", owner_page)
        self.assertIn(b"Confirmation: Confirmed", owner_page)
        self.assertIn(b"Delivery: Local Only", owner_page)

        another_client = self.app.test_client()
        self._create_account(
            another_client, "Another User", "another-fall-user@example.com"
        )
        other_page = another_client.get("/fall-assistance").data
        self.assertIn(b"No confirmed Fall Assistance requests yet.", other_page)
        self.assertNotIn(b"Sensor confirmation", other_page)
        self.assertNotIn(b"Manual confirmation", other_page)

    def test_confirmation_rejects_missing_csrf_and_invalid_trigger(self):
        missing_csrf = self.client.post(
            "/fall-assistance/confirm",
            json={
                "trigger_type": "manual",
                "confirmation_key": "fall-confirmation-no-csrf",
            },
        )
        invalid_trigger = self._confirm(
            self.client, "timeout", "fall-confirmation-invalid-trigger"
        )

        self.assertEqual(missing_csrf.status_code, 400)
        self.assertEqual(invalid_trigger.status_code, 400)
        page = self.client.get("/fall-assistance").data
        self.assertIn(b"No confirmed Fall Assistance requests yet.", page)

    def test_history_schema_migration_is_idempotent(self):
        create_app(
            {
                "TESTING": True,
                "DATABASE": self.app.config["DATABASE"],
                "SECRET_KEY": "fall-assistance-migration-test-secret",
            }
        )
        connection = sqlite3.connect(self.app.config["DATABASE"])
        try:
            columns = {
                row[1]
                for row in connection.execute(
                    "PRAGMA table_info(fall_assistance_history)"
                ).fetchall()
            }
            indexes = {
                row[1]
                for row in connection.execute(
                    "PRAGMA index_list(fall_assistance_history)"
                ).fetchall()
            }
        finally:
            connection.close()
        self.assertTrue(
            {
                "user_id",
                "created_at",
                "trigger_type",
                "confirmation_status",
                "delivery_status",
                "confirmation_key",
            }.issubset(columns)
        )
        self.assertIn("idx_fall_assistance_history_user_created", indexes)


if __name__ == "__main__":
    unittest.main()
