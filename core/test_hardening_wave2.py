"""Regression tests for Wave 2 hardening (DB field encryption, CSV safety, DailySettlement service)."""

from datetime import date, time
from io import StringIO

from cryptography.fernet import Fernet
from django.contrib.auth import get_user_model
from django.core.exceptions import ImproperlyConfigured
from django.core.management import call_command
from django.db import connection
from core.close_test_helpers import day_review
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from core.fields import ENC_PREFIX, decrypt_value, encrypt_value, is_encrypted_value
from core.models import (
    Cast,
    CastAdjustment,
    CastDailyCheckout,
    Course,
    Customer,
    DailySettlement,
    Order,
    Room,
    ShiftAssignment,
    ShiftRequest,
    SipReceptionDevice,
    Store,
    UserProfile,
)
from core.services.sales import get_sales_csv, get_sales_dashboard_csv

User = get_user_model()


class EncryptedTextFieldTests(TestCase):
    def setUp(self):
        self.key1 = Fernet.generate_key().decode("ascii")
        self.key2 = Fernet.generate_key().decode("ascii")
        self.store = Store.objects.create(name="暗号化テスト店舗")

    def test_store_and_sip_device_secrets_are_encrypted_at_rest(self):
        with override_settings(ROOMINK_FIELD_ENCRYPTION_KEY=self.key1):
            self.store.line_channel_secret = "line-secret-plain"
            self.store.line_channel_access_token = "line-token-plain"
            self.store.sip_password = "sip-pass-plain"
            self.store.save()

            device = SipReceptionDevice.objects.create(
                store=self.store,
                label="端末1",
                sip_username="sip_enc_test_01",
                provisioning_password="prov-pass-plain",
            )

            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT line_channel_secret, line_channel_access_token, sip_password "
                    "FROM core_store WHERE id = %s",
                    [self.store.id],
                )
                raw_store = cursor.fetchone()
                cursor.execute(
                    "SELECT provisioning_password FROM core_sipreceptiondevice WHERE id = %s",
                    [device.id],
                )
                raw_prov = cursor.fetchone()[0]

            for raw_val, plain in zip(
                raw_store,
                ("line-secret-plain", "line-token-plain", "sip-pass-plain"),
            ):
                self.assertTrue(is_encrypted_value(raw_val))
                self.assertNotIn(plain, raw_val)
            self.assertTrue(is_encrypted_value(raw_prov))
            self.assertNotIn("prov-pass-plain", raw_prov)

            reloaded_store = Store.objects.get(pk=self.store.pk)
            reloaded_device = SipReceptionDevice.objects.get(pk=device.pk)
            self.assertEqual(reloaded_store.line_channel_secret, "line-secret-plain")
            self.assertEqual(reloaded_store.line_channel_access_token, "line-token-plain")
            self.assertEqual(reloaded_store.sip_password, "sip-pass-plain")
            self.assertEqual(reloaded_device.provisioning_password, "prov-pass-plain")

    def test_plaintext_backward_compatibility_and_backfill_command(self):
        device = SipReceptionDevice.objects.create(
            store=self.store,
            label="旧平文端末",
            sip_username="sip_legacy_plain_01",
            provisioning_password="",
        )
        # Simulate legacy plaintext rows stored directly in DB
        with connection.cursor() as cursor:
            cursor.execute(
                "UPDATE core_store SET line_channel_secret = %s, sip_password = %s WHERE id = %s",
                ["legacy-line-secret", "legacy-sip-pass", self.store.id],
            )
            cursor.execute(
                "UPDATE core_sipreceptiondevice SET provisioning_password = %s WHERE id = %s",
                ["legacy-prov-pass", device.id],
            )

        with override_settings(ROOMINK_FIELD_ENCRYPTION_KEY=self.key1):
            # Backward-compatible read before backfill
            reloaded = Store.objects.get(pk=self.store.pk)
            self.assertEqual(reloaded.line_channel_secret, "legacy-line-secret")
            self.assertEqual(reloaded.sip_password, "legacy-sip-pass")
            self.assertEqual(
                SipReceptionDevice.objects.get(pk=device.pk).provisioning_password,
                "legacy-prov-pass",
            )

            # Dry-run does not modify DB
            dry_out = StringIO()
            call_command("encrypt_store_secrets", "--dry-run", stdout=dry_out)
            self.assertIn("Store=1", dry_out.getvalue())
            self.assertIn("SipReceptionDevice=1", dry_out.getvalue())

            # Actual backfill encrypts both
            out = StringIO()
            call_command("encrypt_store_secrets", stdout=out)
            self.assertIn("Store=1", out.getvalue())
            self.assertIn("SipReceptionDevice=1", out.getvalue())

            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT line_channel_secret, sip_password FROM core_store WHERE id = %s",
                    [self.store.id],
                )
                s_sec, s_sip = cursor.fetchone()
                cursor.execute(
                    "SELECT provisioning_password FROM core_sipreceptiondevice WHERE id = %s",
                    [device.id],
                )
                d_prov = cursor.fetchone()[0]
            self.assertTrue(s_sec.startswith(ENC_PREFIX))
            self.assertTrue(s_sip.startswith(ENC_PREFIX))
            self.assertTrue(d_prov.startswith(ENC_PREFIX))

            # Idempotent on second run
            out2 = StringIO()
            call_command("encrypt_store_secrets", stdout=out2)
            self.assertIn("Store=0", out2.getvalue())
            self.assertIn("SipReceptionDevice=0", out2.getvalue())

            # Values still decrypt cleanly
            self.assertEqual(Store.objects.get(pk=self.store.pk).line_channel_secret, "legacy-line-secret")
            self.assertEqual(SipReceptionDevice.objects.get(pk=device.pk).provisioning_password, "legacy-prov-pass")

    def test_multi_key_rotation_and_production_fail_closed(self):
        with override_settings(ROOMINK_FIELD_ENCRYPTION_KEY=self.key1):
            encrypted = encrypt_value("rotate-me")
        with override_settings(ROOMINK_FIELD_ENCRYPTION_KEY=f"{self.key2},{self.key1}"):
            self.assertEqual(decrypt_value(encrypted), "rotate-me")

        with override_settings(IS_PRODUCTION=True, ROOMINK_FIELD_ENCRYPTION_KEY=""):
            with self.assertRaises(ImproperlyConfigured):
                encrypt_value("must-not-save-plain-in-prod")


class Wave2CsvAndDailySettlementTests(TestCase):
    def setUp(self):
        self.store = Store.objects.create(name="CSV・日締めテスト店舗")
        self.manager = User.objects.create_user(username="wave2_mgr", password="Password123!")
        UserProfile.objects.create(
            user=self.manager,
            store=self.store,
            role=UserProfile.Role.MANAGER,
        )
        self.cast = Cast.objects.create(store=self.store, name="=CMD('calc')")
        self.room = Room.objects.create(store=self.store, name="+ROOM1")
        self.course = Course.objects.create(store=self.store, name="=COURSE", duration=60, price=10000)
        self.customer = Customer.objects.create(
            store=self.store,
            display_name="@evil_customer",
            phone="09012345678",
        )
        self.target_date = date(2026, 12, 9)
        self.client = APIClient()
        self.client.force_authenticate(user=self.manager)

    def test_all_csv_exports_sanitize_formula_injection(self):
        CastDailyCheckout.objects.create(
            store=self.store,
            cast=self.cast,
            date=self.target_date,
            manager_memo="=HYPERLINK(\"http://evil\")",
            cast_memo="+1+1",
        )
        CastAdjustment.objects.create(
            store=self.store,
            cast=self.cast,
            date=self.target_date,
            title="-evil-title",
            amount=1000,
            memo="@SUM(A1)",
        )
        ShiftRequest.objects.create(
            store=self.store,
            cast=self.cast,
            date=self.target_date,
            start_time=time(12, 0),
            end_time=time(18, 0),
            admin_memo="=1+1",
        )
        ShiftAssignment.objects.create(
            store=self.store,
            cast=self.cast,
            room=self.room,
            date=self.target_date,
            start_time=time(12, 0),
            end_time=time(18, 0),
        )
        Order.objects.create(
            store=self.store,
            cast=self.cast,
            room=self.room,
            course=self.course,
            customer=self.customer,
            start="2026-12-09T13:00:00+09:00",
            end="2026-12-09T14:00:00+09:00",
            status=Order.Status.DONE,
            course_name="=COURSE",
            course_price=10000,
            total_price=10000,
        )

        # 1. cast_checkouts CSV
        r1 = self.client.get("/api/cast-checkouts/export_csv/")
        self.assertEqual(r1.status_code, 200)
        body1 = r1.content.decode("utf-8")
        self.assertIn("'=CMD('calc')", body1)
        self.assertIn("'=HYPERLINK", body1)
        self.assertIn("'+1+1", body1)

        # 2. cast_adjustments CSV
        r2 = self.client.get("/api/cast-adjustments/export_csv/")
        self.assertEqual(r2.status_code, 200)
        body2 = r2.content.decode("utf-8")
        self.assertIn("'-evil-title", body2)
        self.assertIn("'@SUM(A1)", body2)

        # 3. shift_requests CSV
        r3 = self.client.get("/api/op/shift-requests/export_csv/")
        self.assertEqual(r3.status_code, 200)
        body3 = r3.content.decode("utf-8")
        self.assertIn("'=1+1", body3)

        # 4. daily-settlement GET -> LOCK -> EXPORT CSV (verifies extracted service)
        r_get = self.client.get(f"/api/op/daily-settlement/?date={self.target_date.isoformat()}")
        self.assertEqual(r_get.status_code, 200)
        self.assertEqual(r_get.data["settlement_status"], "OPEN")
        self.assertEqual(len(r_get.data["rows"]), 1)

        r_lock = self.client.post(
            "/api/op/daily-settlement/lock/",
            day_review(self.client, self.target_date.isoformat()),
            format="json",
        )
        self.assertEqual(r_lock.status_code, 200)
        self.assertTrue(
            DailySettlement.objects.filter(
                store=self.store,
                date=self.target_date,
                status=DailySettlement.Status.LOCKED,
            ).exists()
        )

        r4 = self.client.get(f"/api/op/daily-settlement/export/?date={self.target_date.isoformat()}")
        self.assertEqual(r4.status_code, 200)
        self.assertIn("'=CMD('calc')", r4.content.decode("utf-8"))

        # 5. sales CSV & sales dashboard CSV
        sales_csv = get_sales_csv(self.store, self.target_date, self.target_date)
        self.assertIn("'@evil_customer", sales_csv)
        self.assertIn("'=COURSE", sales_csv)
        self.assertIn("'+ROOM1", sales_csv)

        dash_csv = get_sales_dashboard_csv(self.store, self.target_date, self.target_date)
        self.assertIn("'=CMD('calc')", dash_csv)
        self.assertIn("'+ROOM1", dash_csv)
