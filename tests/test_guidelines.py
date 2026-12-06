import os
import tempfile
import unittest

from app import create_app


class GuidelinesPageTestCase(unittest.TestCase):
    def setUp(self):
        project_root = os.path.dirname(os.path.dirname(__file__))
        self.temp_dir = tempfile.TemporaryDirectory(
            dir=os.path.join(project_root, "instance")
        )
        self.app = create_app(
            {
                "TESTING": True,
                "DATABASE": os.path.join(self.temp_dir.name, "guidelines.db"),
                "SECRET_KEY": "guidelines-test-secret",
            }
        )
        self.client = self.app.test_client()
        self._register_and_login()

    def tearDown(self):
        self.temp_dir.cleanup()

    def _register_and_login(self):
        self.client.get("/register")
        with self.client.session_transaction() as session:
            token = session["_csrf_token"]
        response = self.client.post(
            "/register",
            data={
                "csrf_token": token,
                "full_name": "Guidelines Reader",
                "email": "guidelines-reader@example.com",
                "password": "SafePassword123",
                "confirm_password": "SafePassword123",
            },
        )
        self.assertEqual(response.status_code, 302)

        self.client.get("/login")
        with self.client.session_transaction() as session:
            token = session["_csrf_token"]
        response = self.client.post(
            "/login",
            data={
                "csrf_token": token,
                "email": "guidelines-reader@example.com",
                "password": "SafePassword123",
            },
        )
        self.assertEqual(response.status_code, 302)

    def test_page_requires_authentication(self):
        response = self.app.test_client().get("/guidelines")

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/login")

    def test_page_covers_practical_safety_and_feature_limitations(self):
        response = self.client.get("/guidelines")
        page = response.data.decode("utf-8")

        self.assertEqual(response.status_code, 200)
        self.assertIn("Personal safety", page)
        self.assertIn("TRAVEL AND COMMUTING", page)
        self.assertIn("ONLINE SAFETY", page)
        self.assertIn("local emergency number", page)
        self.assertIn("trusted person", page)
        for feature in (
            "Manual SOS",
            "Voice SOS",
            "Location Assistance",
            "Fall Assistance",
        ):
            self.assertIn(feature, page)
        self.assertIn(
            "Lets users initiate an assistance request and create an emergency event.",
            page,
        )
        self.assertIn(
            "Captures the user's current location when available and supports saving the last-known location.",
            page,
        )
        self.assertIn(
            "Detects configured emergency phrases while voice monitoring is active and presents an assistance confirmation prompt.",
            page,
        )
        self.assertIn(
            "Monitors supported device motion while monitoring is active and presents a confirmation prompt when a possible fall is detected.",
            page,
        )
        self.assertIn(
            "Feature operation may depend on device permissions, browser support, and network availability.",
            page,
        )

    def test_page_is_linked_from_navigation_and_dashboard(self):
        page = self.client.get("/guidelines").data
        dashboard = self.client.get("/dashboard").data

        self.assertIn(b'href="/guidelines">Guidelines</a>', page)
        self.assertIn(b'href="/guidelines"', dashboard)
        self.assertIn(b"Read safety guidelines", dashboard)


if __name__ == "__main__":
    unittest.main()
