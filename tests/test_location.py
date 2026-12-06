from datetime import datetime, timedelta, timezone
import os
import tempfile
import unittest

from app import create_app
from app.db import get_db
from app.repositories import locations
from app.services.location import (
    get_saved_location_status,
    resolve_sos_location,
    save_last_known_location,
)


class LocationAssistantTestCase(unittest.TestCase):
    def setUp(self):
        project_root = os.path.dirname(os.path.dirname(__file__))
        self.temp_dir = tempfile.TemporaryDirectory(
            dir=os.path.join(project_root, "instance")
        )
        self.app = create_app(
            {
                "TESTING": True,
                "DATABASE": os.path.join(self.temp_dir.name, "locations.db"),
                "SECRET_KEY": "test-secret",
            }
        )
        self.client = self.app.test_client()
        self.register_and_login(self.client, "Location Owner", "owner@example.com")

    def tearDown(self):
        self.temp_dir.cleanup()

    def csrf_token(self, client, path="/location"):
        client.get(path)
        with client.session_transaction() as session:
            return session["_csrf_token"]

    def register_and_login(self, client, name, email):
        token = self.csrf_token(client, "/register")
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
        self.assertEqual(response.status_code, 302)

        token = self.csrf_token(client, "/login")
        response = client.post(
            "/login",
            data={
                "csrf_token": token,
                "email": email,
                "password": "SafePassword123",
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/dashboard")

    def location_form(self, client=None, **values):
        client = client or self.client
        data = {
            "latitude": "51.5074",
            "longitude": "-0.1278",
            "accuracy_m": "24.5",
            "captured_at": datetime.now(timezone.utc)
            .isoformat(timespec="milliseconds")
            .replace("+00:00", "Z"),
        }
        data.update(values)
        data["csrf_token"] = self.csrf_token(client)
        return client.post("/location/save", data=data)

    def test_location_page_requires_login(self):
        anonymous_client = self.app.test_client()

        response = anonymous_client.get("/location")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/login")

        for path in ("/location/save", "/location/clear", "/location/landmark"):
            response = anonymous_client.post(path)
            self.assertEqual(response.status_code, 302)
            self.assertEqual(response.headers["Location"], "/login")

    def test_saving_and_retrieving_last_known_location(self):
        response = self.location_form()

        self.assertEqual(response.status_code, 302)
        page = self.client.get("/location")
        self.assertIn(b"Last-known location", page.data)
        self.assertIn(b"Last-known \xc2\xb7 not live", page.data)
        self.assertIn(b"51.507400", page.data)
        self.assertIn(b"-0.127800", page.data)
        self.assertIn(b"24.5 metres", page.data)
        self.assertIn(b"Open saved coordinates in OpenStreetMap", page.data)

        with self.app.app_context():
            saved = get_db().execute(
                "SELECT latitude, longitude, accuracy_m, captured_at FROM user_locations"
            ).fetchone()
        self.assertAlmostEqual(saved["latitude"], 51.5074)
        self.assertAlmostEqual(saved["longitude"], -0.1278)
        self.assertAlmostEqual(saved["accuracy_m"], 24.5)
        self.assertTrue(saved["captured_at"].endswith("Z"))

    def test_recent_saved_location_status_endpoint_returns_timestamp_only(self):
        captured_at = (
            datetime.now(timezone.utc)
            .isoformat(timespec="milliseconds")
            .replace("+00:00", "Z")
        )
        self.location_form(captured_at=captured_at)
        with self.client.session_transaction() as session:
            user_id = session["user_id"]

        with self.app.app_context():
            status = get_saved_location_status(user_id)
        self.assertEqual(status, {"timestamp": captured_at, "fresh": True})

        page_token = self.csrf_token(self.client, "/dashboard")
        response = self.client.get(
            "/api/v1/location/status",
            headers={"X-CSRF-Token": page_token},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.get_json(),
            {"timestamp": captured_at, "fresh": True},
        )
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.assertNotIn("latitude", response.get_json())
        self.assertNotIn("longitude", response.get_json())

        for path in ("/dashboard", "/voice-sos"):
            with self.subTest(path=path):
                page = self.client.get(path)
                self.assertIn(
                    b'data-saved-location-status-endpoint="/api/v1/location/status"',
                    page.data,
                )
                self.assertNotIn(b"51.507400", page.data)
                self.assertNotIn(b"-0.127800", page.data)

    def test_stale_saved_location_status_includes_timestamp_and_is_not_fresh(self):
        self.location_form(captured_at="2020-01-01T00:00:00.000Z")
        with self.client.session_transaction() as session:
            user_id = session["user_id"]

        with self.app.app_context():
            status = get_saved_location_status(user_id)

        self.assertEqual(
            status,
            {"timestamp": "2020-01-01T00:00:00.000Z", "fresh": False},
        )
        token = self.csrf_token(self.client, "/dashboard")
        response = self.client.get(
            "/api/v1/location/status",
            headers={"X-CSRF-Token": token},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.get_json(),
            {"timestamp": "2020-01-01T00:00:00.000Z", "fresh": False},
        )

    def test_missing_and_unavailable_saved_location_statuses(self):
        token = self.csrf_token(self.client, "/dashboard")
        response = self.client.get(
            "/api/v1/location/status",
            headers={"X-CSRF-Token": token},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json(), {"timestamp": None, "fresh": False})

        with self.client.session_transaction() as session:
            owner_id = session["user_id"]
        with self.app.app_context():
            get_db().execute(
                "INSERT INTO user_locations (user_id, landmark) VALUES (?, ?)",
                (owner_id, "Saved landmark only"),
            )
            get_db().commit()

        response = self.client.get(
            "/api/v1/location/status",
            headers={"X-CSRF-Token": token},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json(), {"timestamp": None, "fresh": False})

    def test_saved_location_status_endpoint_requires_authentication_and_csrf(self):
        anonymous = self.app.test_client()
        self.assertEqual(
            anonymous.get("/api/v1/location/status").status_code,
            401,
        )
        self.assertEqual(self.client.get("/api/v1/location/status").status_code, 400)

    def test_saved_location_status_endpoint_uses_the_authenticated_owner(self):
        self.location_form()
        owner_token = self.csrf_token(self.client, "/dashboard")
        owner_response = self.client.get(
            "/api/v1/location/status",
            headers={"X-CSRF-Token": owner_token},
        )
        self.assertTrue(owner_response.get_json()["fresh"])

        other_client = self.app.test_client()
        self.register_and_login(
            other_client, "Other Owner", "other-owner@example.com"
        )
        other_token = self.csrf_token(other_client, "/dashboard")
        other_response = other_client.get(
            "/api/v1/location/status",
            headers={"X-CSRF-Token": other_token},
        )
        self.assertEqual(
            other_response.get_json(),
            {"timestamp": None, "fresh": False},
        )

    def test_updating_and_clearing_location_preserves_manual_landmark(self):
        self.location_form()
        token = self.csrf_token(self.client)
        self.client.post(
            "/location/landmark",
            data={"csrf_token": token, "landmark": "College Main Gate"},
        )

        response = self.location_form(
            latitude="40.7128",
            longitude="-74.0060",
            accuracy_m="12",
        )
        self.assertEqual(response.status_code, 302)
        with self.app.app_context():
            saved = get_db().execute(
                "SELECT latitude, longitude, landmark FROM user_locations"
            ).fetchone()
        self.assertAlmostEqual(saved["latitude"], 40.7128)
        self.assertAlmostEqual(saved["longitude"], -74.0060)
        self.assertEqual(saved["landmark"], "College Main Gate")

        token = self.csrf_token(self.client)
        response = self.client.post(
            "/location/clear", data={"csrf_token": token}
        )
        self.assertEqual(response.status_code, 302)
        page = self.client.get("/location")
        self.assertIn(b"No last-known coordinates saved.", page.data)
        self.assertIn(b"College Main Gate", page.data)
        self.assertIn(b"Your landmark was kept.", page.data)
        with self.app.app_context():
            saved = get_db().execute(
                "SELECT latitude, longitude, accuracy_m, captured_at, landmark "
                "FROM user_locations"
            ).fetchone()
        self.assertIsNone(saved["latitude"])
        self.assertIsNone(saved["longitude"])
        self.assertIsNone(saved["accuracy_m"])
        self.assertIsNone(saved["captured_at"])
        self.assertEqual(saved["landmark"], "College Main Gate")

    def test_saving_and_editing_manual_landmark(self):
        empty_page = self.client.get("/location").data
        self.assertIn(b'id="landmark-form"', empty_page)
        self.assertIn(b'id="save-landmark-button" class="primary-button" type="submit">\n                            Save Landmark', empty_page)
        self.assertIn(b'id="landmark-display" class="landmark-display" hidden', empty_page)
        self.assertIn(b'id="edit-landmark-button"', empty_page)

        for landmark in ("College Main Gate", "Bus Stand"):
            token = self.csrf_token(self.client)
            response = self.client.post(
                "/location/landmark",
                data={"csrf_token": token, "landmark": landmark},
            )
            self.assertEqual(response.status_code, 302)
            page = self.client.get("/location")
            self.assertIn(landmark.encode(), page.data)
            self.assertIn(b"User-entered \xc2\xb7 Not GPS verified", page.data)
            self.assertIn(b'id="edit-landmark-button"', page.data)
            self.assertIn(b'>Edit Landmark</button>', page.data)
            self.assertIn(
                f'data-saved-value="{landmark}"'.encode(), page.data
            )
            self.assertIn(b'id="landmark-form"', page.data)
            self.assertIn(b'hidden>\n                <input type="hidden" name="csrf_token"', page.data)
            self.assertIn(b"Save Changes", page.data)
            with self.app.app_context():
                count = get_db().execute(
                    "SELECT COUNT(*) FROM user_locations"
                ).fetchone()[0]
            self.assertEqual(count, 1)

        token = self.csrf_token(self.client)
        response = self.client.post(
            "/location/landmark", data={"csrf_token": token, "landmark": ""}
        )
        self.assertEqual(response.status_code, 302)
        page = self.client.get("/location")
        self.assertIn(
            b'id="landmark-display" class="landmark-display" hidden', page.data
        )
        self.assertIn(b"<strong></strong>", page.data)
        self.assertIn(b"Save Landmark", page.data)
        self.assertIn(b"hidden>Edit Landmark</button>", page.data)
        with self.app.app_context():
            saved = get_db().execute(
                "SELECT user_id FROM user_locations"
            ).fetchone()
        self.assertIsNone(saved)

    def test_other_user_cannot_view_or_clear_saved_location(self):
        self.location_form()
        owner_id = None
        with self.app.app_context():
            owner_id = get_db().execute(
                "SELECT user_id FROM user_locations"
            ).fetchone()["user_id"]

        other_client = self.app.test_client()
        self.register_and_login(
            other_client, "Another User", "another@example.com"
        )
        page = other_client.get("/location")
        self.assertNotIn(b"51.507400", page.data)
        self.assertIn(b"No last-known coordinates saved.", page.data)

        token = self.csrf_token(other_client)
        response = other_client.post(
            "/location/clear", data={"csrf_token": token}
        )
        self.assertEqual(response.status_code, 302)
        with self.app.app_context():
            saved = get_db().execute(
                "SELECT latitude FROM user_locations WHERE user_id = ?",
                (owner_id,),
            ).fetchone()
        self.assertAlmostEqual(saved["latitude"], 51.5074)

        other_client.post(
            "/location/landmark",
            data={
                "csrf_token": self.csrf_token(other_client),
                "landmark": "Other user's note",
            },
        )
        with self.app.app_context():
            rows = get_db().execute(
                "SELECT user_id, landmark FROM user_locations ORDER BY user_id"
            ).fetchall()
        self.assertEqual(len(rows), 2)
        self.assertNotEqual(rows[0]["user_id"], rows[1]["user_id"])
        self.assertEqual(rows[0]["landmark"], "")
        self.assertEqual(rows[1]["landmark"], "Other user's note")

    def test_invalid_location_values_are_rejected(self):
        response = self.location_form(latitude="91")
        self.assertEqual(response.status_code, 400)
        self.assertIn(b"Latitude must be between -90 and 90.", response.data)

        response = self.location_form(captured_at="not-a-timestamp")
        self.assertEqual(response.status_code, 400)
        self.assertIn(b"The location timestamp is invalid.", response.data)

        response = self.client.post(
            "/location/landmark",
            data={"csrf_token": "invalid-token", "landmark": "Not saved"},
        )
        self.assertEqual(response.status_code, 400)
        with self.app.app_context():
            saved = get_db().execute(
                "SELECT user_id FROM user_locations"
            ).fetchone()
        self.assertIsNone(saved)

    def test_future_location_timestamps_are_rejected_by_service_and_repository(self):
        future_timestamp = (
            datetime.now(timezone.utc) + timedelta(seconds=30)
        ).isoformat(timespec="milliseconds").replace("+00:00", "Z")
        response = self.location_form(captured_at=future_timestamp)
        self.assertEqual(response.status_code, 400)
        self.assertIn(b"cannot be in the future", response.data)

        with self.client.session_transaction() as session:
            owner_id = session["user_id"]
        with self.app.app_context():
            with self.assertRaisesRegex(ValueError, "cannot be in the future"):
                locations.save_location(
                    owner_id,
                    51.5074,
                    -0.1278,
                    24.5,
                    future_timestamp,
                )

    def test_saved_fallback_requires_valid_non_future_timestamp(self):
        with self.client.session_transaction() as session:
            owner_id = session["user_id"]
        saved_timestamp = (
            datetime.now(timezone.utc) - timedelta(minutes=10)
        ).isoformat(timespec="milliseconds").replace("+00:00", "Z")
        with self.app.app_context():
            save_last_known_location(
                owner_id, 51.5074, -0.1278, 24.5, saved_timestamp
            )
            saved_resolution = resolve_sos_location(owner_id)

        self.assertEqual(saved_resolution["source"], "saved")
        self.assertEqual(saved_resolution["timestamp"], saved_timestamp)

        invalid_timestamps = (
            "not-a-timestamp",
            (
                datetime.now(timezone.utc) + timedelta(seconds=30)
            ).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
        )
        for timestamp in invalid_timestamps:
            with self.subTest(timestamp=timestamp):
                with self.app.app_context():
                    get_db().execute(
                        """
                        UPDATE user_locations
                        SET captured_at = ?
                        WHERE user_id = ?
                        """,
                        (timestamp, owner_id),
                    )
                    get_db().commit()
                    status = get_saved_location_status(owner_id)
                    resolution = resolve_sos_location(owner_id)

                self.assertEqual(status, {"timestamp": None, "fresh": False})
                self.assertEqual(resolution["source"], "unavailable")

    def test_schema_upgrade_preserves_existing_profile_and_contacts(self):
        with self.app.app_context():
            db = get_db()
            db.execute(
                """
                UPDATE users
                SET full_name = ?, phone_number = ?, city = ?, profile_picture = ?
                WHERE email = ?
                """,
                (
                    "Existing Profile",
                    "+14155550123",
                    "Existing City",
                    "existing-picture.png",
                    "owner@example.com",
                ),
            )
            db.execute(
                """
                INSERT INTO emergency_contacts
                    (user_id, full_name, phone_number, relationship)
                SELECT id, ?, ?, ? FROM users WHERE email = ?
                """,
                (
                    "Trusted Friend",
                    "+14155550124",
                    "Friend",
                    "owner@example.com",
                ),
            )
            db.execute("DROP TABLE user_locations")
            db.commit()

        upgraded_app = create_app(self.app.config)
        with upgraded_app.app_context():
            db = get_db()
            profile = db.execute(
                """
                SELECT full_name, phone_number, city, profile_picture
                FROM users WHERE email = ?
                """,
                ("owner@example.com",),
            ).fetchone()
            contact = db.execute(
                """
                SELECT full_name, phone_number, relationship
                FROM emergency_contacts
                """
            ).fetchone()
            location_table = db.execute(
                """
                SELECT name FROM sqlite_master
                WHERE type = 'table' AND name = 'user_locations'
                """
            ).fetchone()

        self.assertEqual(profile["full_name"], "Existing Profile")
        self.assertEqual(profile["phone_number"], "+14155550123")
        self.assertEqual(profile["city"], "Existing City")
        self.assertEqual(profile["profile_picture"], "existing-picture.png")
        self.assertEqual(contact["full_name"], "Trusted Friend")
        self.assertEqual(contact["phone_number"], "+14155550124")
        self.assertEqual(contact["relationship"], "Friend")
        self.assertIsNotNone(location_table)


if __name__ == "__main__":
    unittest.main()
