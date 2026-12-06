import os
import tempfile
import unittest

from app import create_app


class VoiceSosTestCase(unittest.TestCase):
    def setUp(self):
        project_root = os.path.dirname(os.path.dirname(__file__))
        self.temp_dir = tempfile.TemporaryDirectory(
            dir=os.path.join(project_root, "instance")
        )
        self.app = create_app(
            {
                "TESTING": True,
                "DATABASE": os.path.join(self.temp_dir.name, "voice-sos.db"),
                "SECRET_KEY": "test-secret",
            }
        )
        self.client = self.app.test_client()
        self.register_and_login()

    def tearDown(self):
        self.temp_dir.cleanup()

    def csrf_token(self, client, path):
        client.get(path)
        with client.session_transaction() as session:
            return session["_csrf_token"]

    def register_and_login(self):
        token = self.csrf_token(self.client, "/register")
        response = self.client.post(
            "/register",
            data={
                "csrf_token": token,
                "full_name": "Voice Example",
                "email": "voice@example.com",
                "password": "SafePassword123",
                "confirm_password": "SafePassword123",
            },
        )
        self.assertEqual(response.status_code, 302)

        token = self.csrf_token(self.client, "/login")
        response = self.client.post(
            "/login",
            data={
                "csrf_token": token,
                "email": "voice@example.com",
                "password": "SafePassword123",
            },
        )
        self.assertEqual(response.status_code, 302)

    def test_voice_page_requires_authentication(self):
        response = self.app.test_client().get("/voice-sos")

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/login")

    def test_voice_page_offers_supported_languages_and_user_controls(self):
        response = self.client.get("/voice-sos")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b'<option value="en-IN">English (India)</option>', response.data)
        self.assertIn(b'<option value="hi-IN">Hindi (India)</option>', response.data)
        self.assertIn(b'<option value="kn-IN">Kannada (India)</option>', response.data)
        self.assertIn(b"Start Voice Detection", response.data)
        self.assertIn(b"Stop Voice Detection", response.data)
        # Overlay heading and question
        self.assertIn(b"EMERGENCY ALERT", response.data)
        self.assertIn(b"Do you need assistance?", response.data)
        # Countdown number element (JS fills it; initial value is 15)
        self.assertIn(b'id="voice-countdown"', response.data)
        self.assertIn(b"seconds remaining", response.data)
        self.assertIn(b"No speech recognized yet.", response.data)
        self.assertIn(b"Microphone access is requested only after", response.data)
        self.assertIn(b"does not record or upload audio", response.data)
        self.assertIn(b"test-mode emergency event is recorded", response.data)
        self.assertIn(b"notification results are shown after the server responds", response.data)
        self.assertIn(
            b'data-event-endpoint="/api/v1/emergency-events"', response.data
        )

    def test_dashboard_enables_confirmed_test_mode_manual_sos(self):
        response = self.client.get("/dashboard")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b'href="/voice-sos"', response.data)
        self.assertIn(b"Open Voice SOS", response.data)
        self.assertIn(b'id="manual-sos-button"', response.data)
        self.assertNotIn(b'id="manual-sos-button" disabled', response.data)
        self.assertIn(b'id="manual-sos-dialog"', response.data)
        self.assertIn(b'id="manual-sos-confirm"', response.data)
        self.assertIn(b"records a test-mode event", response.data)
        self.assertIn(b"does not contact emergency services", response.data)

    def test_manual_sos_uses_authenticated_event_endpoint_and_manual_source(self):
        response = self.client.get("/static/js/manual_sos.js")
        script = response.get_data()
        response.close()

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"window.fetch", script)
        self.assertIn(b'credentials: "same-origin"', script)
        self.assertIn(b'"X-CSRF-Token": csrfToken', script)
        self.assertIn(b'trigger_reason: "manual"', script)
        self.assertNotIn(b"user_id:", script)

    def test_voice_detection_records_events_to_same_origin_endpoint(self):
        response = self.client.get("/static/js/voice_sos.js")
        script = response.get_data()
        response.close()

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"SpeechRecognition", script)
        self.assertIn(b"language-not-supported", script)
        self.assertIn(b"findEmergencyPhrase", script)
        self.assertIn(b'triggerEmergencyEvent("timeout"', script)
        self.assertIn(b"window.fetch", script)
        self.assertIn(b'credentials: "same-origin"', script)
        self.assertNotIn(b"XMLHttpRequest", script)


if __name__ == "__main__":
    unittest.main()
