import os
import tempfile
import unittest

from werkzeug.security import check_password_hash

from app import create_app
from app.db import get_db


class AuthenticationTestCase(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(
            dir=os.path.join(os.path.dirname(os.path.dirname(__file__)), "instance")
        )
        self.app = create_app(
            {
                "TESTING": True,
                "DATABASE": os.path.join(self.temp_dir.name, "test.db"),
                "SECRET_KEY": "test-secret",
            }
        )
        self.client = self.app.test_client()

    def tearDown(self):
        self.temp_dir.cleanup()

    def csrf_token(self, path):
        self.client.get(path)
        with self.client.session_transaction() as session:
            return session["_csrf_token"]

    def register(self, email="sam@example.com", password="SafePassword123"):
        token = self.csrf_token("/register")
        return self.client.post(
            "/register",
            data={
                "csrf_token": token,
                "full_name": "Sam Example",
                "email": email,
                "password": password,
                "confirm_password": password,
            },
        )

    def login(self, email="sam@example.com", password="SafePassword123"):
        token = self.csrf_token("/login")
        return self.client.post(
            "/login",
            data={"csrf_token": token, "email": email, "password": password},
        )

    def test_successful_registration_stores_password_hash(self):
        response = self.register()

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/login")
        with self.app.app_context():
            user = get_db().execute(
                "SELECT email, password_hash FROM users WHERE email = ?",
                ("sam@example.com",),
            ).fetchone()
        self.assertIsNotNone(user)
        self.assertNotEqual(user["password_hash"], "SafePassword123")
        self.assertTrue(check_password_hash(user["password_hash"], "SafePassword123"))

    def test_duplicate_registration_is_rejected(self):
        self.assertEqual(self.register().status_code, 302)

        response = self.register()

        self.assertEqual(response.status_code, 400)
        self.assertIn(b"An account with that email already exists.", response.data)
        with self.app.app_context():
            user_count = get_db().execute(
                "SELECT COUNT(*) FROM users"
            ).fetchone()[0]
        self.assertEqual(user_count, 1)

    def test_successful_login_starts_session(self):
        self.assertEqual(self.register().status_code, 302)

        response = self.login(email="SAM@example.com")

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/dashboard")
        with self.client.session_transaction() as session:
            self.assertIn("user_id", session)
            self.assertTrue(session.permanent)

    def test_incorrect_password_does_not_start_session(self):
        self.assertEqual(self.register().status_code, 302)

        response = self.login(password="WrongPassword123")

        self.assertEqual(response.status_code, 401)
        self.assertIn(b"Invalid email or password.", response.data)
        self.assertNotIn(b"WrongPassword123", response.data)
        with self.client.session_transaction() as session:
            self.assertNotIn("user_id", session)

    def test_logout_clears_session(self):
        self.assertEqual(self.register().status_code, 302)
        self.assertEqual(self.login().status_code, 302)
        token = self.csrf_token("/login")

        response = self.client.post("/logout", data={"csrf_token": token})

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/login")
        with self.client.session_transaction() as session:
            self.assertNotIn("user_id", session)

    def test_registration_rejects_short_password(self):
        response = self.register(password="short")

        self.assertEqual(response.status_code, 400)
        self.assertIn(b"Password must be 8 to 128 characters long.", response.data)
        with self.app.app_context():
            user_count = get_db().execute(
                "SELECT COUNT(*) FROM users"
            ).fetchone()[0]
        self.assertEqual(user_count, 0)


if __name__ == "__main__":
    unittest.main()
