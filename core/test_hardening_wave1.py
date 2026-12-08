"""Regression tests for Wave 1 security, reliability, and performance hardening."""

from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.db import DatabaseError
from django.test import RequestFactory, TestCase, override_settings
from rest_framework.test import APIClient

from config.monitoring import _scrub_event
from core.models import Store, StoreMembership, UserProfile
from core.security import axes_client_ip_address
from core.services.notify import send_sms
from core.utils.csv_safe import sanitize_csv_cell, sanitize_csv_row

User = get_user_model()


class HardeningWave1Tests(TestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.store = Store.objects.create(name="テスト店舗", slug="hardening-test")
        self.manager = User.objects.create_user(username="mgr_h1", password="Password12345!")
        UserProfile.objects.create(user=self.manager, store=self.store, role=UserProfile.Role.MANAGER)

    @override_settings(CLOUDFLARE_ORIGIN_LOCK_ENABLED=True)
    def test_axes_client_ip_prefers_cf_connecting_ip_when_origin_lock_enabled(self):
        request = self.factory.post(
            "/api/auth/login/",
            HTTP_CF_CONNECTING_IP="203.0.113.42",
            HTTP_X_FORWARDED_FOR="203.0.113.42, 172.70.1.99",
            REMOTE_ADDR="10.0.0.1",
        )
        self.assertEqual(axes_client_ip_address(request), "203.0.113.42")

    @override_settings(CLOUDFLARE_ORIGIN_LOCK_ENABLED=False)
    def test_axes_client_ip_ignores_cf_connecting_ip_when_origin_lock_disabled(self):
        request = self.factory.post(
            "/api/auth/login/",
            HTTP_CF_CONNECTING_IP="198.51.100.77",
            HTTP_X_FORWARDED_FOR="198.51.100.77, 172.70.1.99",
            REMOTE_ADDR="10.0.0.1",
        )
        self.assertEqual(axes_client_ip_address(request), "172.70.1.99")

    def test_sentry_scrub_event_removes_origin_secret_and_webhook_headers(self):
        event = {
            "request": {
                "data": {"password": "secret"},
                "cookies": {"sessionid": "abc"},
                "headers": {
                    "Authorization": "Bearer xyz",
                    "X-Roomink-Origin-Secret": "super-secret-origin",
                    "X-CTI-TOKEN": "cti-secret",
                    "X-Line-Signature": "sig1",
                    "X-Twilio-Signature": "sig2",
                    "Content-Type": "application/json",
                },
            }
        }
        scrubbed = _scrub_event(event, {})
        headers = scrubbed["request"]["headers"]
        self.assertNotIn("Authorization", headers)
        self.assertNotIn("X-Roomink-Origin-Secret", headers)
        self.assertNotIn("X-CTI-TOKEN", headers)
        self.assertNotIn("X-Line-Signature", headers)
        self.assertNotIn("X-Twilio-Signature", headers)
        self.assertEqual(headers.get("Content-Type"), "application/json")

    @override_settings(SMS_DUMMY_MODE=True)
    def test_sms_dummy_mode_takes_priority_over_twilio_credentials(self):
        with (
            patch("core.services.notify.TWILIO_ACCOUNT_SID", "AC_FAKE"),
            patch("core.services.notify.TWILIO_AUTH_TOKEN", "TOKEN_FAKE"),
            patch("core.services.notify.TWILIO_FROM_PHONE", "+15005550006"),
            patch("twilio.rest.Client") as mock_client,
        ):
            log = send_sms("09012345678", "テスト本文")
            mock_client.assert_not_called()
            self.assertEqual(log.status, "DUMMY")

    @override_settings(SMS_DUMMY_MODE=False)
    def test_twilio_error_masks_e164_phone_number(self):
        with (
            patch("core.services.notify.TWILIO_ACCOUNT_SID", "AC_FAKE"),
            patch("core.services.notify.TWILIO_AUTH_TOKEN", "TOKEN_FAKE"),
            patch("core.services.notify.TWILIO_FROM_PHONE", "+15005550006"),
            patch("twilio.rest.Client") as mock_client,
        ):
            mock_client.return_value.messages.create.side_effect = RuntimeError(
                "Invalid To number +819012345678"
            )
            log = send_sms("09012345678", "テスト本文")
            self.assertEqual(log.status, "FAILED")
            self.assertNotIn("+819012345678", log.error_message)
            self.assertNotIn("09012345678", log.error_message)
            self.assertIn("***5678", log.error_message)

    def test_csv_formula_injection_sanitization(self):
        self.assertEqual(sanitize_csv_cell("=HYPERLINK(\"http://evil\")"), "'=HYPERLINK(\"http://evil\")")
        self.assertEqual(sanitize_csv_cell("+1+1"), "'+1+1")
        self.assertEqual(sanitize_csv_cell("-cmd"), "'-cmd")
        self.assertEqual(sanitize_csv_cell("@SUM(A1)"), "'@SUM(A1)")
        self.assertEqual(sanitize_csv_cell("通常テキスト"), "通常テキスト")
        self.assertEqual(sanitize_csv_cell(12345), 12345)
        self.assertEqual(sanitize_csv_row(["=1+1", "安全", None]), ["'=1+1", "安全", ""])

    def test_profile_avatar_url_rejects_javascript_scheme(self):
        client = APIClient()
        client.force_authenticate(user=self.manager)
        resp = client.patch("/api/auth/profile/", {"avatar_url": "javascript:alert(1)"}, format="json")
        self.assertEqual(resp.status_code, 400)
        resp_ok = client.patch("/api/auth/profile/", {"avatar_url": "https://example.com/a.png"}, format="json")
        self.assertEqual(resp_ok.status_code, 200)

    def test_health_endpoint_checks_database(self):
        client = APIClient()
        resp = client.get("/api/health/")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json(), {"ok": True, "service": "roomink"})
        with patch("config.urls.connection.cursor", side_effect=DatabaseError("db down")):
            resp_fail = client.get("/api/health/")
            self.assertEqual(resp_fail.status_code, 503)
            self.assertFalse(resp_fail.json()["ok"])
