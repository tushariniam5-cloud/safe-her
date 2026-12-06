from io import BytesIO
import os
import sqlite3
import tempfile
import unittest

from PIL import Image
from werkzeug.datastructures import FileStorage

from app import create_app
from app.db import get_db
from app.services.profile import ProfileError, update_profile


class ProfileTestCase(unittest.TestCase):
    def setUp(self):
        project_root = os.path.dirname(os.path.dirname(__file__))
        self.temp_dir = tempfile.TemporaryDirectory(
            dir=os.path.join(project_root, "instance")
        )
        self.picture_folder = os.path.join(self.temp_dir.name, "pictures")
        self.app = create_app(
            {
                "TESTING": True,
                "DATABASE": os.path.join(self.temp_dir.name, "test.db"),
                "PROFILE_PICTURE_FOLDER": self.picture_folder,
                "SECRET_KEY": "test-secret",
            }
        )
        self.client = self.app.test_client()
        self.register_and_login()

    def tearDown(self):
        self.temp_dir.cleanup()

    def csrf_token(self, path):
        self.client.get(path)
        with self.client.session_transaction() as session:
            return session["_csrf_token"]

    def register_and_login(self):
        token = self.csrf_token("/register")
        response = self.client.post(
            "/register",
            data={
                "csrf_token": token,
                "full_name": "Taylor Example",
                "email": "taylor@example.com",
                "password": "SafePassword123",
                "confirm_password": "SafePassword123",
            },
        )
        self.assertEqual(response.status_code, 302)

        token = self.csrf_token("/login")
        response = self.client.post(
            "/login",
            data={
                "csrf_token": token,
                "email": "taylor@example.com",
                "password": "SafePassword123",
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/dashboard")

    def test_profile_and_dashboard_require_login(self):
        anonymous_client = self.app.test_client()

        for path in ("/profile", "/dashboard", "/profile/picture"):
            response = anonymous_client.get(path)
            self.assertEqual(response.status_code, 302)
            self.assertEqual(response.headers["Location"], "/login")

    def test_profile_displays_registered_name_and_email(self):
        response = self.client.get("/profile")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Taylor Example", response.data)
        self.assertIn(b"taylor@example.com", response.data)

    def test_dashboard_marks_unfinished_features_and_manual_sos_as_test_mode(self):
        response = self.client.get("/dashboard")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Manual SOS records a test-mode event", response.data)
        self.assertIn(b"SMS is simulated by default", response.data)
        self.assertIn(b"does not contact emergency services", response.data)
        self.assertIn(b"Cybersecurity assistance", response.data)
        self.assertIn(b'href="/cybersecurity"', response.data)
        self.assertIn(b"Coming soon", response.data)
        self.assertIn(b'href="/contacts"', response.data)
        self.assertIn(b"Manage contacts", response.data)

    def test_profile_update_saves_name_and_basic_details(self):
        token = self.csrf_token("/profile")

        response = self.client.post(
            "/profile",
            data={
                "csrf_token": token,
                "full_name": "Taylor Updated",
                "phone_number": "+1 (555) 123-4567",
                "city": "Wellington",
            },
        )

        self.assertEqual(response.status_code, 302)
        with self.app.app_context():
            user = get_db().execute(
                "SELECT full_name, email, phone_number, city FROM users"
            ).fetchone()
        self.assertEqual(user["full_name"], "Taylor Updated")
        self.assertEqual(user["email"], "taylor@example.com")
        self.assertEqual(user["phone_number"], "+1 (555) 123-4567")
        self.assertEqual(user["city"], "Wellington")

    def test_profile_picture_is_validated_and_only_served_to_owner(self):
        image_data = BytesIO()
        Image.new("RGB", (40, 30), color="purple").save(image_data, format="PNG")
        image_data.seek(0)
        token = self.csrf_token("/profile")

        response = self.client.post(
            "/profile",
            data={
                "csrf_token": token,
                "full_name": "Taylor Example",
                "phone_number": "",
                "city": "",
                "profile_picture": (image_data, "untrusted-name.png"),
            },
            content_type="multipart/form-data",
        )

        self.assertEqual(response.status_code, 302)
        with self.app.app_context():
            user = get_db().execute(
                "SELECT profile_picture FROM users"
            ).fetchone()
        filename = user["profile_picture"]
        self.assertRegex(filename, r"^[0-9a-f]{32}\.png$")
        self.assertTrue(os.path.isfile(os.path.join(self.picture_folder, filename)))

        image_response = self.client.get("/profile/picture")
        self.assertEqual(image_response.status_code, 200)
        self.assertEqual(image_response.mimetype, "image/png")
        self.assertEqual(
            image_response.headers["X-Content-Type-Options"], "nosniff"
        )
        image_response.close()

        anonymous_response = self.app.test_client().get("/profile/picture")
        self.assertEqual(anonymous_response.status_code, 302)

    def test_profile_picture_rejects_non_image_content(self):
        token = self.csrf_token("/profile")

        response = self.client.post(
            "/profile",
            data={
                "csrf_token": token,
                "full_name": "Taylor Example",
                "phone_number": "",
                "city": "",
                "profile_picture": (BytesIO(b"not an image"), "picture.png"),
            },
            content_type="multipart/form-data",
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn(b"Choose a valid JPEG, PNG, or WebP image.", response.data)
        with self.app.app_context():
            picture = get_db().execute(
                "SELECT profile_picture FROM users"
            ).fetchone()["profile_picture"]
        self.assertIsNone(picture)

    def test_profile_picture_accepts_supported_image_formats(self):
        for image_format, extension, mimetype in (
            ("JPEG", "jpg", "image/jpeg"),
            ("WEBP", "webp", "image/webp"),
        ):
            image_data = BytesIO()
            Image.new("RGB", (24, 24), color="teal").save(
                image_data, format=image_format
            )
            image_data.seek(0)
            token = self.csrf_token("/profile")

            response = self.client.post(
                "/profile",
                data={
                    "csrf_token": token,
                    "full_name": "Taylor Example",
                    "phone_number": "",
                    "city": "",
                    "profile_picture": (image_data, f"avatar.{extension}"),
                },
                content_type="multipart/form-data",
            )

            self.assertEqual(response.status_code, 302)
            image_response = self.client.get("/profile/picture")
            self.assertEqual(image_response.status_code, 200)
            self.assertEqual(image_response.mimetype, mimetype)
            image_response.close()

    def test_profile_picture_rejects_files_over_size_limit(self):
        with self.app.app_context():
            with self.assertRaisesRegex(
                ProfileError, "Profile pictures must be 3 MB or smaller."
            ):
                update_profile(
                    1,
                    "Taylor Example",
                    "",
                    "",
                    FileStorage(
                        stream=BytesIO(b"x" * (3 * 1024 * 1024 + 1)),
                        filename="large.png",
                    ),
                )

    def test_password_change_checks_current_password(self):
        token = self.csrf_token("/profile")
        response = self.client.post(
            "/profile/password",
            data={
                "csrf_token": token,
                "current_password": "incorrect",
                "new_password": "NewSafePassword456",
                "confirm_password": "NewSafePassword456",
            },
        )
        self.assertEqual(response.status_code, 302)

        token = self.csrf_token("/profile")
        response = self.client.post(
            "/profile/password",
            data={
                "csrf_token": token,
                "current_password": "SafePassword123",
                "new_password": "NewSafePassword456",
                "confirm_password": "NewSafePassword456",
            },
        )
        self.assertEqual(response.status_code, 302)

        token = self.csrf_token("/login")
        login_response = self.client.post(
            "/login",
            data={
                "csrf_token": token,
                "email": "taylor@example.com",
                "password": "NewSafePassword456",
            },
        )
        self.assertEqual(login_response.status_code, 302)


class ExistingDatabaseMigrationTestCase(unittest.TestCase):
    def test_existing_users_table_receives_profile_columns(self):
        project_root = os.path.dirname(os.path.dirname(__file__))
        with tempfile.TemporaryDirectory(
            dir=os.path.join(project_root, "instance")
        ) as temp_dir:
            database_path = os.path.join(temp_dir, "existing.db")
            db = sqlite3.connect(database_path)
            try:
                db.execute(
                    """
                    CREATE TABLE users (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        full_name TEXT NOT NULL,
                        email TEXT NOT NULL COLLATE NOCASE UNIQUE,
                        password_hash TEXT NOT NULL,
                        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                    )
                    """
                )
                db.execute(
                    "INSERT INTO users (full_name, email, password_hash) "
                    "VALUES (?, ?, ?)",
                    ("Existing User", "existing@example.com", "existing-hash"),
                )
                db.commit()
            finally:
                db.close()

            app = create_app(
                {
                    "TESTING": True,
                    "DATABASE": database_path,
                    "SECRET_KEY": "test-secret",
                }
            )
            with app.app_context():
                columns = {
                    row["name"]
                    for row in get_db().execute("PRAGMA table_info(users)")
                }
                existing_user = get_db().execute(
                    "SELECT full_name, phone_number, city FROM users WHERE id = 1"
                ).fetchone()

            self.assertTrue(
                {"phone_number", "city", "profile_picture"}.issubset(columns)
            )
            self.assertEqual(existing_user["full_name"], "Existing User")
            self.assertEqual(existing_user["phone_number"], "")
            self.assertEqual(existing_user["city"], "")


if __name__ == "__main__":
    unittest.main()
