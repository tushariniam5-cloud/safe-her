import os
import tempfile
import unittest

from app import create_app
from app.services.cybersecurity import (
    CybersecurityInputError,
    MAX_MESSAGE_LENGTH,
    MAX_URL_LENGTH,
    analyze_message,
    analyze_url,
)


class CybersecurityAnalyzerTestCase(unittest.TestCase):
    def test_message_analyzer_explains_common_social_engineering_signs(self):
        result = analyze_message(
            "URGENT: This is your bank. Send your OTP and transfer gift card funds now."
        )

        self.assertEqual(result["risk_level"], "High")
        titles = {finding["title"] for finding in result["findings"]}
        self.assertIn("Request for a login secret", titles)
        self.assertIn("Urgent or pressuring language", titles)
        self.assertIn("Unusual payment request", titles)
        self.assertIn("Possible organization impersonation", titles)
        self.assertTrue(result["guidance"])
        self.assertIn("rule-based", result["disclaimer"])

    def test_message_analyzer_does_not_flag_negated_otp_safety_advice(self):
        result = analyze_message("Never share your OTP or password with anyone.")

        self.assertEqual(result["risk_level"], "Low")
        self.assertNotIn(
            "Request for a login secret",
            {finding["title"] for finding in result["findings"]},
        )

    def test_message_analyzer_flags_an_explicit_otp_theft_request(self):
        result = analyze_message(
            "Share your OTP immediately to avoid account suspension."
        )

        self.assertEqual(result["risk_level"], "High")
        self.assertIn(
            "Request for a login secret",
            {finding["title"] for finding in result["findings"]},
        )

    def test_protective_otp_sentence_does_not_hide_a_separate_otp_request(self):
        result = analyze_message(
            "Never share your OTP. Share your OTP immediately to avoid suspension."
        )

        self.assertIn(
            "Request for a login secret",
            {finding["title"] for finding in result["findings"]},
        )

    def test_message_analyzer_ignores_educational_otp_warnings(self):
        for message in (
            "Your bank will never ask for your OTP.",
            "Scammers may ask you to share your OTP to steal your account.",
        ):
            with self.subTest(message=message):
                result = analyze_message(message)
                self.assertEqual(result["risk_level"], "Low")
                self.assertNotIn(
                    "Request for a login secret",
                    {finding["title"] for finding in result["findings"]},
                )

    def test_ordinary_otp_mention_is_not_treated_as_a_request(self):
        result = analyze_message(
            "I received an OTP for my account sign-in a few minutes ago."
        )

        self.assertEqual(result["risk_level"], "Low")
        self.assertNotIn(
            "Request for a login secret",
            {finding["title"] for finding in result["findings"]},
        )

    def test_message_analyzer_checks_embedded_links_without_opening_them(self):
        result = analyze_message(
            "Your account needs verification: http://192.0.2.1/login"
        )

        self.assertEqual(result["risk_level"], "High")
        finding = next(
            item
            for item in result["findings"]
            if item["title"] == "Suspicious link pattern"
        )
        self.assertIn("IP address", finding["detail"])

    def test_payment_and_impersonation_signs_are_detected(self):
        result = analyze_message(
            "This is your bank. Transfer money to this account immediately."
        )

        titles = {finding["title"] for finding in result["findings"]}
        self.assertIn("Unusual payment request", titles)
        self.assertIn("Possible organization impersonation", titles)

    def test_url_analyzer_flags_ip_hosts_and_misleading_brand_domains(self):
        ip_result = analyze_url("http://192.0.2.1")
        brand_result = analyze_url(
            "https://paypal.com.security-check.example/login"
        )

        self.assertEqual(ip_result["risk_level"], "Medium")
        self.assertIn(
            "IP address used as the host",
            {finding["title"] for finding in ip_result["findings"]},
        )
        self.assertIn(
            "not automatically malicious",
            next(
                finding["detail"]
                for finding in ip_result["findings"]
                if finding["title"] == "IP address used as the host"
            ),
        )
        self.assertEqual(brand_result["risk_level"], "High")
        self.assertIn(
            "Brand name outside its apparent domain",
            {finding["title"] for finding in brand_result["findings"]},
        )

    def test_url_analyzer_marks_punycode_and_deceptive_keywords(self):
        result = analyze_url("https://xn--example-9d0b.com/verify-account")

        titles = {finding["title"] for finding in result["findings"]}
        self.assertIn("Internationalized or encoded domain", titles)
        self.assertIn("Account or verification wording", titles)

    def test_url_analyzer_reports_low_risk_without_guaranteeing_safety(self):
        result = analyze_url("https://example.org/about")

        self.assertEqual(result["risk_level"], "Low")
        self.assertEqual(result["findings"], [])
        self.assertIn("cannot guarantee safety", result["disclaimer"])

    def test_analyzers_reject_empty_and_oversized_input(self):
        with self.assertRaises(CybersecurityInputError):
            analyze_message("  ")
        with self.assertRaises(CybersecurityInputError):
            analyze_message("x" * (MAX_MESSAGE_LENGTH + 1))
        with self.assertRaises(CybersecurityInputError):
            analyze_url(" ")
        with self.assertRaises(CybersecurityInputError):
            analyze_url("x" * (MAX_URL_LENGTH + 1))


class CybersecurityPageTestCase(unittest.TestCase):
    def setUp(self):
        project_root = os.path.dirname(os.path.dirname(__file__))
        self.temp_dir = tempfile.TemporaryDirectory(
            dir=os.path.join(project_root, "instance")
        )
        self.app = create_app(
            {
                "TESTING": True,
                "DATABASE": os.path.join(self.temp_dir.name, "cybersecurity.db"),
                "SECRET_KEY": "cybersecurity-test-secret",
            }
        )
        self.client = self.app.test_client()
        self._register_and_login()

    def tearDown(self):
        self.temp_dir.cleanup()

    def _csrf_token(self, path="/cybersecurity"):
        self.client.get(path)
        with self.client.session_transaction() as session:
            return session["_csrf_token"]

    def _register_and_login(self):
        token = self._csrf_token("/register")
        response = self.client.post(
            "/register",
            data={
                "csrf_token": token,
                "full_name": "Cybersecurity User",
                "email": "cybersecurity-user@example.com",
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
                "email": "cybersecurity-user@example.com",
                "password": "SafePassword123",
            },
        )
        self.assertEqual(response.status_code, 302)

    def test_page_requires_login_and_displays_all_tool_sections(self):
        anonymous = self.app.test_client().get("/cybersecurity")
        self.assertEqual(anonymous.status_code, 302)
        self.assertEqual(anonymous.headers["Location"], "/login")

        response = self.client.get("/cybersecurity")
        page = response.data.decode("utf-8")

        self.assertEqual(response.status_code, 200)
        self.assertIn("Suspicious message analyzer", page)
        self.assertIn("URL safety analyzer", page)
        self.assertIn("Quick safety tips", page)
        self.assertIn("URLs are never opened or fetched", page)
        self.assertIn("not AI", page)
        self.assertEqual(response.headers["Cache-Control"], "no-store")

    def test_message_analysis_renders_explanations_and_guidance(self):
        response = self.client.post(
            "/cybersecurity",
            data={
                "csrf_token": self._csrf_token(),
                "analysis_type": "message",
                "message_text": "URGENT: Send your OTP now.",
            },
        )
        page = response.data.decode("utf-8")

        self.assertEqual(response.status_code, 200)
        self.assertIn("High risk", page)
        self.assertIn("Request for a login secret", page)
        self.assertIn("Do not click links, reply, pay, or share OTPs", page)
        self.assertIn("Send your OTP now.", page)

    def test_url_analysis_renders_text_only_results(self):
        submitted_url = "https://paypal.com.security-check.example/login"
        response = self.client.post(
            "/cybersecurity",
            data={
                "csrf_token": self._csrf_token(),
                "analysis_type": "url",
                "url_text": submitted_url,
            },
        )
        page = response.data.decode("utf-8")

        self.assertEqual(response.status_code, 200)
        self.assertIn("High risk", page)
        self.assertIn("Brand name outside its apparent domain", page)
        self.assertNotIn(f'href="{submitted_url}"', page)

    def test_post_requires_csrf_and_enforces_message_length(self):
        invalid_csrf = self.client.post(
            "/cybersecurity",
            data={
                "analysis_type": "message",
                "message_text": "Suspicious message",
            },
        )
        self.assertEqual(invalid_csrf.status_code, 400)

        oversized = "x" * (MAX_MESSAGE_LENGTH + 1)
        response = self.client.post(
            "/cybersecurity",
            data={
                "csrf_token": self._csrf_token(),
                "analysis_type": "message",
                "message_text": oversized,
            },
        )
        page = response.data.decode("utf-8")

        self.assertEqual(response.status_code, 400)
        self.assertIn("must be 5000 characters or fewer", page)
        self.assertNotIn(oversized, page)

    def test_dashboard_links_to_cybersecurity_assistance(self):
        response = self.client.get("/dashboard")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b'href="/cybersecurity"', response.data)
        self.assertIn(b"Cybersecurity assistance", response.data)


if __name__ == "__main__":
    unittest.main()
