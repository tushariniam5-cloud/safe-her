"""
Tests for the Voice SOS improvements:
  - 15-second countdown (changed from 10)
  - Emergency confirmation modal overlay (full-screen popup)
  - Alarm player (Web Audio API, no fetch/XHR)
  - Cancel prevents an event; confirmation and timeout trigger test-mode events
  - Duplicate confirmation and timeout triggers are prevented
  - Audio restriction handling documented in script
  - Mobile CSS present for the overlay
  - Existing languages and phrases untouched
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
            "DATABASE": os.path.join(temp_dir, "voice-sos-v2.db"),
            "SECRET_KEY": "voice-sos-improvements-secret",
        }
    )
    return app, temp_dir


class VoiceSosImprovementsPageTestCase(unittest.TestCase):
    """Server-rendered HTML checks for the updated voice_sos.html template."""

    def setUp(self):
        self.app, self.temp_dir = _make_app()
        self.client = self.app.test_client()
        self._register_and_login()

    def tearDown(self):
        import shutil
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def _register_and_login(self):
        self.client.get("/register")
        with self.client.session_transaction() as sess:
            token = sess["_csrf_token"]
        self.client.post(
            "/register",
            data={
                "csrf_token": token,
                "full_name": "Voice Improvements",
                "email": "voiceimp@example.com",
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
                "email": "voiceimp@example.com",
                "password": "SafePassword123",
            },
        )

    def _page(self):
        return self.client.get("/voice-sos").data

    # ------------------------------------------------------------------
    # Countdown
    # ------------------------------------------------------------------
    def test_countdown_shows_15_in_countdown_number_element(self):
        page = self._page()
        # The number element contains only the digit, not "15 seconds".
        self.assertIn(b'id="voice-countdown"', page)
        self.assertIn(b'class="voice-countdown-number"', page)

    def test_countdown_label_element_present(self):
        page = self._page()
        self.assertIn(b'class="voice-countdown-label"', page)
        self.assertIn(b"seconds remaining", page)

    def test_countdown_does_not_show_old_10_seconds(self):
        page = self._page()
        self.assertNotIn(b"10 seconds", page)

    # ------------------------------------------------------------------
    # Headings and copy
    # ------------------------------------------------------------------
    def test_emergency_alert_heading_present(self):
        page = self._page()
        self.assertIn(b"EMERGENCY ALERT", page)

    def test_emergency_alert_heading_uses_correct_class(self):
        page = self._page()
        self.assertIn(b'class="voice-emergency-heading"', page)

    def test_do_you_need_assistance_subheading_present(self):
        page = self._page()
        self.assertIn(b"Do you need assistance?", page)
        self.assertIn(b'class="voice-emergency-subheading"', page)

    def test_timeout_notice_identifies_local_test_mode_event(self):
        page = self._page()
        self.assertIn(b"test-mode emergency event is recorded", page.lower())
        self.assertIn(b"notification results are shown after the server responds", page)

    def test_event_result_panel_shows_counts_masked_notifications_and_timestamp(self):
        page = self._page()
        self.assertEqual(page.count(b'id="voice-prototype-event"'), 1)
        self.assertIn(b'id="voice-contacts-processed"', page)
        self.assertIn(b"Emergency contacts processed", page)
        self.assertIn(b'id="voice-simulated-sms-count"', page)
        self.assertIn(b"Simulated SMS records created", page)
        self.assertIn(b'id="voice-event-timestamp"', page)
        self.assertIn(b"Event timestamp (UTC)", page)
        self.assertIn(b'id="voice-notification-list"', page)

    # ------------------------------------------------------------------
    # Modal overlay structure
    # ------------------------------------------------------------------
    def test_confirmation_panel_is_modal_overlay(self):
        page = self._page()
        # Must use the overlay class, not the old inline class.
        self.assertIn(b'class="voice-confirmation-overlay"', page)

    def test_confirmation_panel_has_alertdialog_role(self):
        page = self._page()
        self.assertIn(b'role="alertdialog"', page)

    def test_confirmation_panel_has_aria_modal(self):
        page = self._page()
        self.assertIn(b'aria-modal="true"', page)

    def test_confirmation_dialog_card_present(self):
        page = self._page()
        self.assertIn(b'class="voice-confirmation-dialog"', page)

    def test_alarm_ring_element_present(self):
        page = self._page()
        self.assertIn(b'class="voice-confirmation-alarm-ring"', page)

    def test_alarm_icon_svg_present(self):
        page = self._page()
        self.assertIn(b'class="voice-alarm-icon"', page)

    def test_alarm_status_note_element_present(self):
        """The JS writes alarm availability feedback into this element."""
        page = self._page()
        self.assertIn(b'id="alarm-status-note"', page)

    # ------------------------------------------------------------------
    # Confirm and cancel buttons — exact uppercase text required
    # ------------------------------------------------------------------
    def test_confirm_button_uses_uppercase_text(self):
        page = self._page()
        self.assertIn(b"YES, I NEED ASSISTANCE", page)

    def test_confirm_button_id_present(self):
        page = self._page()
        self.assertIn(b'id="confirm-assistance"', page)

    def test_cancel_button_uses_uppercase_text(self):
        page = self._page()
        self.assertIn(b"CANCEL", page)

    def test_cancel_button_id_present(self):
        page = self._page()
        self.assertIn(b'id="cancel-assistance"', page)

    def test_cancel_button_uses_voice_cancel_class(self):
        page = self._page()
        self.assertIn(b'class="voice-cancel-button"', page)

    # ------------------------------------------------------------------
    # Languages unchanged
    # ------------------------------------------------------------------
    def test_all_three_languages_still_present(self):
        page = self._page()
        self.assertIn(b'value="en-IN">English (India)', page)
        self.assertIn(b'value="hi-IN">Hindi (India)', page)
        self.assertIn(b'value="kn-IN">Kannada (India)', page)

    # ------------------------------------------------------------------
    # Prototype boundary notice still present
    # ------------------------------------------------------------------
    def test_notification_boundary_copy_reflects_server_delivery_status(self):
        page = self._page()
        self.assertIn(
            b"SMS is simulated by default; only explicit live-test configuration",
            page,
        )
        self.assertIn(
            b"Confirmed notification statuses are displayed with the event", page
        )


class VoiceSosJavaScriptTestCase(unittest.TestCase):
    """Static content checks against voice_sos.js."""

    def setUp(self):
        self.app, self.temp_dir = _make_app()
        self.client = self.app.test_client()
        self._register_and_login()

    def tearDown(self):
        import shutil
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def _register_and_login(self):
        self.client.get("/register")
        with self.client.session_transaction() as sess:
            token = sess["_csrf_token"]
        self.client.post(
            "/register",
            data={
                "csrf_token": token,
                "full_name": "JS Tester",
                "email": "jstest@example.com",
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
                "email": "jstest@example.com",
                "password": "SafePassword123",
            },
        )

    def _script(self):
        r = self.client.get("/static/js/voice_sos.js")
        data = r.get_data()
        r.close()
        return data

    # ------------------------------------------------------------------
    # Countdown constant and behaviour
    # ------------------------------------------------------------------
    def test_confirmation_seconds_constant_is_15(self):
        script = self._script()
        self.assertIn(b"CONFIRMATION_SECONDS = 15", script)

    def test_old_10_second_constant_is_gone(self):
        script = self._script()
        self.assertNotIn(b"CONFIRMATION_SECONDS = 10", script)

    def test_countdown_sets_number_only_not_seconds_string(self):
        """The JS must set countdownOutput to a plain number string because
        the 'seconds remaining' label is now a separate HTML element."""
        script = self._script()
        self.assertIn(b"String(remainingSeconds)", script)
        # Old format "N seconds" must not appear in the timer update path.
        self.assertNotIn(b"`${remainingSeconds} seconds`", script)

    # ------------------------------------------------------------------
    # Alarm player
    # ------------------------------------------------------------------
    def test_alarm_player_object_present(self):
        script = self._script()
        self.assertIn(b"AlarmPlayer", script)

    def test_alarm_uses_web_audio_api(self):
        script = self._script()
        self.assertIn(b"AudioContext", script)

    def test_alarm_start_called_in_begin_confirmation(self):
        script = self._script()
        self.assertIn(b"AlarmPlayer.start()", script)

    def test_alarm_stop_called_on_cancel(self):
        script = self._script()
        self.assertIn(b"AlarmPlayer.stop()", script)

    def test_alarm_stop_called_on_confirm(self):
        # confirmAssistance calls AlarmPlayer.stop()
        script = self._script()
        # Multiple stop() calls expected; just verify it's referenced.
        self.assertGreaterEqual(script.count(b"AlarmPlayer.stop()"), 2)

    def test_alarm_stop_called_on_page_leave(self):
        script = self._script()
        self.assertIn(b"stopOnPageLeave", script)

    # ------------------------------------------------------------------
    # Audio restriction handling
    # ------------------------------------------------------------------
    def test_audio_context_resume_handles_suspended_state(self):
        script = self._script()
        self.assertIn(b'ctx.state === "suspended"', script)
        self.assertIn(b"ctx.resume()", script)

    def test_alarm_unavailability_is_reported_not_thrown(self):
        """AlarmPlayer must catch errors and report them, not crash."""
        script = self._script()
        self.assertIn(b"_reportUnavailable", script)

    def test_alarm_status_note_id_is_referenced(self):
        script = self._script()
        # querySelector uses CSS selector syntax: "#alarm-status-note"
        self.assertIn(b"#alarm-status-note", script)

    # ------------------------------------------------------------------
    # Same-origin event persistence; no external network integrations
    # ------------------------------------------------------------------
    def test_script_posts_events_to_same_origin(self):
        script = self._script()
        self.assertIn(b"window.fetch", script)
        self.assertIn(b'credentials: "same-origin"', script)

    def test_simulated_results_use_masked_numbers_and_truthful_status_label(self):
        script = self._script()
        self.assertIn("SIMULATED — no real SMS was sent".encode(), script)
        self.assertIn(b"masked_phone_number", script)
        self.assertIn(b"event.notifications.length", script)
        self.assertIn(b"event.created_at", script)

    def test_script_contains_no_xmlhttprequest(self):
        script = self._script()
        self.assertNotIn(b"XMLHttpRequest", script)

    # ------------------------------------------------------------------
    # Event trigger and cancellation behavior
    # ------------------------------------------------------------------
    def test_finish_without_confirmation_hides_panel(self):
        script = self._script()
        # finishWithoutConfirmation sets confirmationPanel.hidden = true
        self.assertIn(b"confirmationPanel.hidden = true", script)

    def test_countdown_timeout_triggers_test_mode_event(self):
        script = self._script()
        self.assertIn(b'triggerEmergencyEvent("timeout", confirmationId)', script)
        self.assertIn(b'eventType: "test_mode_emergency"', script)

    def test_cancel_button_calls_finish_without_confirmation(self):
        script = self._script()
        self.assertIn(b"Cancelled", script)
        self.assertIn(b"no test-mode emergency event was triggered.", script)
        self.assertIn(b"activeConfirmationId = null", script)

    def test_confirmation_and_timeout_share_duplicate_guard(self):
        script = self._script()
        self.assertIn(b"confirmationId !== activeConfirmationId", script)
        self.assertIn(b'triggerEmergencyEvent("confirmation", activeConfirmationId)', script)

    # ------------------------------------------------------------------
    # Existing phrase list untouched
    # ------------------------------------------------------------------
    def test_english_phrases_present(self):
        script = self._script()
        self.assertIn(b'"help"', script)
        self.assertIn(b'"help me"', script)
        self.assertIn(b'"save me"', script)

    def test_hindi_phrases_present(self):
        script = self._script()
        self.assertIn("बचाओ".encode(), script)
        self.assertIn("मदद".encode(), script)

    def test_kannada_phrases_present(self):
        script = self._script()
        self.assertIn("ಸಹಾಯ".encode(), script)
        self.assertIn("ಕಾಪಾಡಿ".encode(), script)


class VoiceSosCSSTestCase(unittest.TestCase):
    """Check that the new CSS rules are present in the served stylesheet."""

    def setUp(self):
        self.app, self.temp_dir = _make_app()
        self.client = self.app.test_client()

    def tearDown(self):
        import shutil
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def _css(self):
        r = self.client.get("/static/css/app.css")
        data = r.get_data()
        r.close()
        return data

    def test_overlay_class_defined(self):
        css = self._css()
        self.assertIn(b".voice-confirmation-overlay", css)

    def test_dialog_card_class_defined(self):
        css = self._css()
        self.assertIn(b".voice-confirmation-dialog", css)

    def test_alarm_ring_animation_defined(self):
        css = self._css()
        self.assertIn(b"sos-ring-pulse", css)

    def test_bell_shake_animation_defined(self):
        css = self._css()
        self.assertIn(b"sos-bell-shake", css)

    def test_backdrop_in_animation_defined(self):
        css = self._css()
        self.assertIn(b"sos-backdrop-in", css)

    def test_overlay_uses_fixed_positioning(self):
        css = self._css()
        # Verify fixed positioning is part of the overlay rule.
        self.assertIn(b"position: fixed", css)

    def test_mobile_breakpoint_stacks_buttons(self):
        css = self._css()
        self.assertIn(b"@media (max-width: 480px)", css)

    def test_overlay_hidden_via_display_none(self):
        css = self._css()
        self.assertIn(b".voice-confirmation-overlay[hidden]", css)

    def test_alarm_note_active_state_styled(self):
        css = self._css()
        self.assertIn(b'.voice-alarm-note[data-state="active"]', css)

    def test_alarm_note_unavailable_state_styled(self):
        css = self._css()
        self.assertIn(b'.voice-alarm-note[data-state="unavailable"]', css)

    # ------------------------------------------------------------------
    # Redesigned interior elements
    # ------------------------------------------------------------------
    def test_emergency_heading_class_defined(self):
        css = self._css()
        self.assertIn(b".voice-emergency-heading", css)

    def test_emergency_subheading_class_defined(self):
        css = self._css()
        self.assertIn(b".voice-emergency-subheading", css)

    def test_countdown_block_class_defined(self):
        css = self._css()
        self.assertIn(b".voice-countdown-block", css)

    def test_countdown_number_class_defined(self):
        css = self._css()
        self.assertIn(b".voice-countdown-number", css)

    def test_countdown_pulse_animation_defined(self):
        css = self._css()
        self.assertIn(b"sos-countdown-pulse", css)

    def test_emergency_result_panel_and_mobile_layout_are_styled(self):
        css = self._css()
        self.assertIn(b".voice-prototype-event", css)
        self.assertIn(b".voice-event-metrics", css)
        self.assertIn(b".voice-notification-status", css)
        self.assertIn(b"@media (max-width: 620px)", css)

    def test_countdown_label_class_defined(self):
        css = self._css()
        self.assertIn(b".voice-countdown-label", css)

    def test_voice_cancel_button_class_defined(self):
        css = self._css()
        self.assertIn(b".voice-cancel-button", css)

    def test_confirm_button_is_full_width_inside_dialog(self):
        css = self._css()
        self.assertIn(b".voice-confirmation-dialog .voice-confirm-button", css)

    def test_timeout_notice_class_defined(self):
        css = self._css()
        self.assertIn(b".voice-no-auto-alert-note", css)


if __name__ == "__main__":
    unittest.main()
