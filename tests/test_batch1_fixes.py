"""
Tests for Batch 1 foundation fixes:
  - SECRET_KEY configuration enforcement
  - Login rate limiting
  - Security response headers
"""
import os
import tempfile
import unittest


def _make_app(extra_config=None):
    """Helper: create a test app with an isolated database."""
    from app import create_app

    project_root = os.path.dirname(os.path.dirname(__file__))
    temp_dir = tempfile.mkdtemp(
        dir=os.path.join(project_root, "instance")
    )
    config = {
        "TESTING": True,
        "DATABASE": os.path.join(temp_dir, "test.db"),
        "SECRET_KEY": "batch1-test-secret",
    }
    if extra_config:
        config.update(extra_config)
    return create_app(config), temp_dir


# ---------------------------------------------------------------------------
# SECRET_KEY enforcement
# ---------------------------------------------------------------------------
class SecretKeyConfigTestCase(unittest.TestCase):
    def test_missing_secret_key_raises_at_startup(self):
        """create_app must raise RuntimeError when SECRET_KEY is absent and
        TESTING is False."""
        from app import create_app
        import tempfile

        project_root = os.path.dirname(os.path.dirname(__file__))
        temp_dir = tempfile.mkdtemp(
            dir=os.path.join(project_root, "instance")
        )
        try:
            with self.assertRaises(RuntimeError) as ctx:
                create_app(
                    {
                        "TESTING": False,
                        "DATABASE": os.path.join(temp_dir, "key-test.db"),
                        # SECRET_KEY intentionally omitted
                    }
                )
            self.assertIn("SECRET_KEY", str(ctx.exception))
        finally:
            import shutil
            shutil.rmtree(temp_dir, ignore_errors=True)

    def test_testing_mode_does_not_raise_without_secret_key(self):
        """TESTING=True must not raise even without SECRET_KEY (tests supply
        their own, but the fallback should be safe)."""
        from app import create_app
        import tempfile

        project_root = os.path.dirname(os.path.dirname(__file__))
        temp_dir = tempfile.mkdtemp(
            dir=os.path.join(project_root, "instance")
        )
        try:
            # Should not raise
            app = create_app(
                {
                    "TESTING": True,
                    "DATABASE": os.path.join(temp_dir, "testing-key.db"),
                    # SECRET_KEY intentionally omitted
                }
            )
            self.assertIsNotNone(app.config.get("SECRET_KEY"))
        finally:
            import shutil
            shutil.rmtree(temp_dir, ignore_errors=True)

    def test_explicit_secret_key_is_used_as_given(self):
        """An explicitly supplied SECRET_KEY must not be overwritten."""
        app, temp_dir = _make_app()
        try:
            self.assertEqual(app.config["SECRET_KEY"], "batch1-test-secret")
        finally:
            import shutil
            shutil.rmtree(temp_dir, ignore_errors=True)


# ---------------------------------------------------------------------------
# Security headers
# ---------------------------------------------------------------------------
class SecurityHeadersTestCase(unittest.TestCase):
    def setUp(self):
        self.app, self.temp_dir = _make_app()
        self.client = self.app.test_client()

    def tearDown(self):
        import shutil
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def _get_headers(self, path="/login"):
        return self.client.get(path).headers

    def test_x_frame_options_is_sameorigin(self):
        headers = self._get_headers()
        self.assertEqual(headers.get("X-Frame-Options"), "SAMEORIGIN")

    def test_x_content_type_options_is_nosniff(self):
        headers = self._get_headers()
        self.assertEqual(headers.get("X-Content-Type-Options"), "nosniff")

    def test_referrer_policy_is_strict(self):
        headers = self._get_headers()
        self.assertEqual(
            headers.get("Referrer-Policy"),
            "strict-origin-when-cross-origin",
        )

    def test_content_security_policy_is_present_and_restrictive(self):
        headers = self._get_headers()
        csp = headers.get("Content-Security-Policy", "")
        self.assertIn("default-src 'self'", csp)
        self.assertIn("object-src 'none'", csp)
        self.assertIn("frame-ancestors 'none'", csp)
        self.assertIn("form-action 'self'", csp)
        self.assertNotIn("unsafe-inline", csp)
        self.assertNotIn("unsafe-eval", csp)

    def test_security_headers_on_api_response(self):
        headers = self.client.get("/api/v1/health").headers
        self.assertIn("X-Frame-Options", headers)
        self.assertIn("Content-Security-Policy", headers)

    def test_security_headers_on_authenticated_pages(self):
        # Register and log in, then check headers on a protected page.
        self.client.get("/register")
        with self.client.session_transaction() as sess:
            token = sess["_csrf_token"]
        self.client.post(
            "/register",
            data={
                "csrf_token": token,
                "full_name": "Header Test",
                "email": "header@example.com",
                "password": "SafePassword123",
                "confirm_password": "SafePassword123",
            },
        )
        self.client.get("/login")
        with self.client.session_transaction() as sess:
            token = sess["_csrf_token"]
        self.client.post(
            "/login",
            data={
                "csrf_token": token,
                "email": "header@example.com",
                "password": "SafePassword123",
            },
        )
        headers = self.client.get("/dashboard").headers
        self.assertEqual(headers.get("X-Frame-Options"), "SAMEORIGIN")
        self.assertIn("default-src 'self'", headers.get("Content-Security-Policy", ""))


# ---------------------------------------------------------------------------
# Login rate limiting
# ---------------------------------------------------------------------------
class LoginRateLimitTestCase(unittest.TestCase):
    def setUp(self):
        self.app, self.temp_dir = _make_app()
        self.client = self.app.test_client()
        # Reset the rate limit store between tests.
        from app.authentication import rate_limit
        with rate_limit._lock:
            rate_limit._failed.clear()
        # Register a valid user to test against.
        self.client.get("/register")
        with self.client.session_transaction() as sess:
            token = sess["_csrf_token"]
        self.client.post(
            "/register",
            data={
                "csrf_token": token,
                "full_name": "Rate Test",
                "email": "rate@example.com",
                "password": "SafePassword123",
                "confirm_password": "SafePassword123",
            },
        )

    def tearDown(self):
        from app.authentication import rate_limit
        with rate_limit._lock:
            rate_limit._failed.clear()
        import shutil
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def _login(self, password="wrong"):
        self.client.get("/login")
        with self.client.session_transaction() as sess:
            token = sess["_csrf_token"]
        return self.client.post(
            "/login",
            data={
                "csrf_token": token,
                "email": "rate@example.com",
                "password": password,
            },
        )

    def test_first_failed_attempt_returns_401(self):
        response = self._login(password="wrong")
        self.assertEqual(response.status_code, 401)
        self.assertIn(b"Invalid email or password.", response.data)

    def test_lockout_after_max_failures(self):
        from app.authentication.rate_limit import MAX_ATTEMPTS
        for _ in range(MAX_ATTEMPTS):
            self._login(password="wrong")

        response = self._login(password="wrong")
        self.assertEqual(response.status_code, 429)
        self.assertIn(b"Too many failed login attempts", response.data)

    def test_successful_login_clears_failure_count(self):
        from app.authentication.rate_limit import MAX_ATTEMPTS
        # Fail MAX_ATTEMPTS - 1 times (one short of lockout).
        for _ in range(MAX_ATTEMPTS - 1):
            self._login(password="wrong")

        # Successful login clears the counter.
        success = self._login(password="SafePassword123")
        self.assertEqual(success.status_code, 302)

        # Can now fail again without immediate lockout.
        response = self._login(password="wrong")
        self.assertEqual(response.status_code, 401)

    def test_locked_out_ip_receives_rate_limit_message_not_invalid_credentials(self):
        from app.authentication.rate_limit import MAX_ATTEMPTS
        for _ in range(MAX_ATTEMPTS):
            self._login(password="wrong")

        # Even with the correct password, locked-out IP is blocked.
        response = self._login(password="SafePassword123")
        self.assertEqual(response.status_code, 429)
        self.assertNotIn(b"Invalid email or password.", response.data)

    def test_rate_limit_module_is_blocked_and_success_helpers(self):
        from app.authentication.rate_limit import (
            is_blocked,
            record_failure,
            record_success,
            MAX_ATTEMPTS,
        )
        ip = "192.0.2.1"
        for _ in range(MAX_ATTEMPTS):
            record_failure(ip)
        self.assertTrue(is_blocked(ip))
        record_success(ip)
        self.assertFalse(is_blocked(ip))


if __name__ == "__main__":
    unittest.main()
