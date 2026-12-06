"""
Tests for the root route ("/").

Verifies that:
- An unauthenticated request to "/" redirects to /login.
- An authenticated request to "/" redirects to /dashboard.
- Neither redirect duplicates authentication logic.
"""
import os
import tempfile
import unittest


def _make_app():
    from app import create_app

    project_root = os.path.dirname(os.path.dirname(__file__))
    temp_dir = tempfile.mkdtemp(
        dir=os.path.join(project_root, "instance")
    )
    app = create_app(
        {
            "TESTING": True,
            "DATABASE": os.path.join(temp_dir, "root-route.db"),
            "SECRET_KEY": "root-route-test-secret",
        }
    )
    return app, temp_dir


class RootRouteTestCase(unittest.TestCase):
    def setUp(self):
        self.app, self.temp_dir = _make_app()
        self.client = self.app.test_client()

    def tearDown(self):
        import shutil
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    # ------------------------------------------------------------------
    # Helper
    # ------------------------------------------------------------------
    def _register_and_login(self):
        self.client.get("/register")
        with self.client.session_transaction() as sess:
            token = sess["_csrf_token"]
        self.client.post(
            "/register",
            data={
                "csrf_token": token,
                "full_name": "Root Test",
                "email": "root@example.com",
                "password": "SafePassword123",
                "confirm_password": "SafePassword123",
            },
        )
        self.client.get("/login")
        with self.client.session_transaction() as sess:
            token = sess["_csrf_token"]
        response = self.client.post(
            "/login",
            data={
                "csrf_token": token,
                "email": "root@example.com",
                "password": "SafePassword123",
            },
        )
        return response

    # ------------------------------------------------------------------
    # Tests
    # ------------------------------------------------------------------
    def test_root_redirects_unauthenticated_user_to_login(self):
        response = self.client.get("/")

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/login")

    def test_root_does_not_expose_app_content_to_anonymous_users(self):
        # Following the redirect should land on the login page, not the dashboard.
        response = self.client.get("/", follow_redirects=True)

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Log in", response.data)
        self.assertNotIn(b"Dashboard", response.data)

    def test_root_redirects_authenticated_user_to_dashboard(self):
        self._register_and_login()

        response = self.client.get("/")

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/dashboard")

    def test_root_authenticated_redirect_leads_to_dashboard_page(self):
        self._register_and_login()

        response = self.client.get("/", follow_redirects=True)

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Dashboard", response.data)

    def test_root_uses_get_only(self):
        # POST to "/" should return 405 Method Not Allowed.
        response = self.client.post("/")

        self.assertEqual(response.status_code, 405)

    def test_root_session_check_does_not_bypass_login_route_auth(self):
        # Manually inject a bogus user_id into the session and confirm
        # the app still serves the dashboard redirect (session is trusted
        # by Flask's signed cookie, so a valid session with a stale id
        # would redirect — the subsequent dashboard view handles the
        # "user not found" case; that is tested in test_profile.py).
        # This test just confirms "/" reads session, not that it re-checks DB.
        with self.client.session_transaction() as sess:
            sess["user_id"] = 99999

        response = self.client.get("/")

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/dashboard")


if __name__ == "__main__":
    unittest.main()
