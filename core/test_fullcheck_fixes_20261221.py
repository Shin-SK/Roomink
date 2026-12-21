import importlib.util
import os
from datetime import date, datetime, time, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

import config.settings as live_settings
from core.models import (
    Cast,
    Course,
    Customer,
    Extension,
    Order,
    Room,
    ShiftAssignment,
    Store,
    UserProfile,
)
from core.serializers import OrderUpdateSerializer


User = get_user_model()
TOKYO = ZoneInfo("Asia/Tokyo")
SETTINGS_PATH = Path(live_settings.__file__).resolve()


def load_isolated_settings(env_vars):
    """Evaluate config/settings.py in an isolated module without mutating live settings."""
    spec = importlib.util.spec_from_file_location("config_settings_isolated_test", SETTINGS_PATH)
    module = importlib.util.module_from_spec(spec)
    with patch.dict(os.environ, env_vars, clear=True), patch("dotenv.load_dotenv"):
        spec.loader.exec_module(module)
    return module


@override_settings(SMS_DUMMY_MODE=True)
class OrderUpdateStartOnlyRecalculationTest(TestCase):
    """Finding #5: PATCH /api/orders/{id}/ with start/start_time_extended only recalculates end."""

    def setUp(self):
        self.business_date = date(2030, 8, 9)
        self.store = Store.objects.create(name="開始時刻変更検証店", timezone="Asia/Tokyo")
        self.cast = Cast.objects.create(
            store=self.store,
            name="検証セラピスト",
            interval_minutes=15,
        )
        self.other_cast = Cast.objects.create(
            store=self.store,
            name="別セラピスト",
            interval_minutes=15,
        )
        self.room = Room.objects.create(store=self.store, name="101")
        self.customer = Customer.objects.create(
            store=self.store,
            phone="09011112222",
            display_name="検証顧客",
        )
        self.course_60 = Course.objects.create(
            store=self.store,
            name="60分コース",
            duration=60,
            price=10000,
        )
        self.extension_30 = Extension.objects.create(
            store=self.store,
            name="30分延長",
            duration=30,
            price=5000,
        )
        ShiftAssignment.objects.create(
            store=self.store,
            date=self.business_date,
            cast=self.cast,
            room=self.room,
            start_time=time(10, 0),
            end_time=time(23, 0),
        )
        ShiftAssignment.objects.create(
            store=self.store,
            date=self.business_date,
            cast=self.other_cast,
            room=self.room,
            start_time=time(10, 0),
            end_time=time(23, 0),
        )

        self.manager = User.objects.create_user("fix5_manager", password="River8Moon!")
        UserProfile.objects.create(
            user=self.manager,
            store=self.store,
            role=UserProfile.Role.MANAGER,
        )
        self.client = APIClient()
        self.client.force_authenticate(self.manager)

    def at(self, hour, minute=0, base_date=None):
        target_date = base_date or self.business_date
        return datetime(
            target_date.year,
            target_date.month,
            target_date.day,
            tzinfo=TOKYO,
        ) + timedelta(hours=hour, minutes=minute)

    def create_order(
        self,
        start_at,
        end_at=None,
        *,
        cast=None,
        course=None,
        extension=None,
        extension_duration=0,
        extension_price=0,
    ):
        selected_cast = cast or self.cast
        selected_course = course or self.course_60
        computed_end = end_at or (
            start_at + timedelta(minutes=selected_course.duration + extension_duration)
        )
        return Order.objects.create(
            store=self.store,
            cast=selected_cast,
            room=self.room,
            customer=self.customer,
            course=selected_course,
            course_name=selected_course.name,
            course_price=selected_course.price,
            extension=extension,
            extension_name=extension.name if extension else (f"{extension_duration}分延長" if extension_duration else ""),
            extension_duration=extension_duration,
            extension_price=extension_price,
            total_price=selected_course.price + extension_price,
            start=start_at,
            end=computed_end,
            status=Order.Status.CONFIRMED,
        )

    def test_patch_start_time_extended_only_recalculates_end_from_course_and_extension(self):
        order = self.create_order(
            self.at(12, 0),
            extension=self.extension_30,
            extension_duration=30,
            extension_price=5000,
        )

        # Move later beyond previous end (13:30 -> 15:00..16:30)
        moved_later = self.client.patch(
            f"/api/orders/{order.id}/",
            {
                "business_date": self.business_date.isoformat(),
                "start_time_extended": "15:00",
            },
            format="json",
        )
        self.assertEqual(moved_later.status_code, 200, moved_later.data)
        order.refresh_from_db()
        self.assertEqual(order.start.astimezone(TOKYO), self.at(15, 0))
        self.assertEqual(order.end.astimezone(TOKYO), self.at(16, 30))
        self.assertEqual(moved_later.data["start_time_extended"], "15:00")
        self.assertEqual(moved_later.data["end_time_extended"], "16:30")
        self.assertEqual(order.total_price, 15000)

        # Move slightly later inside previous window (15:00 -> 15:30..17:00, must not shrink to 60m)
        moved_slightly_later = self.client.patch(
            f"/api/orders/{order.id}/",
            {
                "business_date": self.business_date.isoformat(),
                "start_time_extended": "15:30",
            },
            format="json",
        )
        self.assertEqual(moved_slightly_later.status_code, 200, moved_slightly_later.data)
        order.refresh_from_db()
        self.assertEqual(order.start.astimezone(TOKYO), self.at(15, 30))
        self.assertEqual(order.end.astimezone(TOKYO), self.at(17, 0))

        # Move earlier (15:30 -> 11:00..12:30, must not stretch to 17:00)
        moved_earlier = self.client.patch(
            f"/api/orders/{order.id}/",
            {
                "business_date": self.business_date.isoformat(),
                "start_time_extended": "11:00",
            },
            format="json",
        )
        self.assertEqual(moved_earlier.status_code, 200, moved_earlier.data)
        order.refresh_from_db()
        self.assertEqual(order.start.astimezone(TOKYO), self.at(11, 0))
        self.assertEqual(order.end.astimezone(TOKYO), self.at(12, 30))

    def test_patch_iso_start_only_recalculates_end_from_course_and_extension(self):
        order = self.create_order(
            self.at(12, 0),
            extension=self.extension_30,
            extension_duration=30,
            extension_price=5000,
        )

        response = self.client.patch(
            f"/api/orders/{order.id}/",
            {"start": self.at(14, 15).isoformat()},
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.data)
        order.refresh_from_db()
        self.assertEqual(order.start.astimezone(TOKYO), self.at(14, 15))
        self.assertEqual(order.end.astimezone(TOKYO), self.at(15, 45))

    def test_patch_start_time_extended_only_handles_extended_business_hours(self):
        overnight_date = date(2030, 7, 31)
        ShiftAssignment.objects.create(
            store=self.store,
            date=overnight_date,
            cast=self.cast,
            room=self.room,
            start_time=time(18, 0),
            end_time=time(5, 0),
            end_day_offset=1,
        )
        order = self.create_order(
            self.at(20, 0, base_date=overnight_date),
            extension=self.extension_30,
            extension_duration=30,
            extension_price=5000,
        )

        # Move to 25:00 (next calendar day 01:00) without end_time_extended -> 26:30 (02:30)
        response = self.client.patch(
            f"/api/orders/{order.id}/",
            {
                "business_date": overnight_date.isoformat(),
                "start_time_extended": "25:00",
            },
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.data)
        order.refresh_from_db()
        self.assertEqual(order.start.astimezone(TOKYO), datetime(2030, 8, 1, 1, 0, tzinfo=TOKYO))
        self.assertEqual(order.end.astimezone(TOKYO), datetime(2030, 8, 1, 2, 30, tzinfo=TOKYO))
        self.assertEqual(response.data["business_date"], "2030-07-31")
        self.assertEqual(response.data["start_time_extended"], "25:00")
        self.assertEqual(response.data["end_time_extended"], "26:30")
        self.assertEqual(order.room, self.room)

        # Cross-midnight 23:30 -> 25:00
        cross_midnight = self.client.patch(
            f"/api/orders/{order.id}/",
            {
                "business_date": overnight_date.isoformat(),
                "start_time_extended": "23:30",
            },
            format="json",
        )
        self.assertEqual(cross_midnight.status_code, 200, cross_midnight.data)
        order.refresh_from_db()
        self.assertEqual(order.start.astimezone(TOKYO), datetime(2030, 7, 31, 23, 30, tzinfo=TOKYO))
        self.assertEqual(order.end.astimezone(TOKYO), datetime(2030, 8, 1, 1, 0, tzinfo=TOKYO))
        self.assertEqual(cross_midnight.data["end_time_extended"], "25:00")

    def test_patch_explicit_start_and_end_preserves_custom_duration_and_validates_order(self):
        order = self.create_order(self.at(12, 0))

        # Explicit extended start + end override (105m custom duration on 60m course)
        custom_ext = self.client.patch(
            f"/api/orders/{order.id}/",
            {
                "business_date": self.business_date.isoformat(),
                "start_time_extended": "13:00",
                "end_time_extended": "14:45",
            },
            format="json",
        )
        self.assertEqual(custom_ext.status_code, 200, custom_ext.data)
        order.refresh_from_db()
        self.assertEqual(order.start.astimezone(TOKYO), self.at(13, 0))
        self.assertEqual(order.end.astimezone(TOKYO), self.at(14, 45))

        # Unrelated PATCH without start/end keeps the custom end intact
        memo_only = self.client.patch(
            f"/api/orders/{order.id}/",
            {"memo": "時間据え置きメモ"},
            format="json",
        )
        self.assertEqual(memo_only.status_code, 200, memo_only.data)
        order.refresh_from_db()
        self.assertEqual(order.end.astimezone(TOKYO), self.at(14, 45))

        # Explicit ISO start + end override
        custom_iso = self.client.patch(
            f"/api/orders/{order.id}/",
            {
                "start": self.at(15, 0).isoformat(),
                "end": self.at(16, 15).isoformat(),
            },
            format="json",
        )
        self.assertEqual(custom_iso.status_code, 200, custom_iso.data)
        order.refresh_from_db()
        self.assertEqual(order.start.astimezone(TOKYO), self.at(15, 0))
        self.assertEqual(order.end.astimezone(TOKYO), self.at(16, 15))

        # end <= start is rejected without mutating DB
        for bad_payload in (
            {
                "business_date": self.business_date.isoformat(),
                "start_time_extended": "16:00",
                "end_time_extended": "16:00",
            },
            {
                "business_date": self.business_date.isoformat(),
                "start_time_extended": "16:00",
                "end_time_extended": "15:30",
            },
            {
                "start": self.at(16, 0).isoformat(),
                "end": self.at(16, 0).isoformat(),
            },
        ):
            with self.subTest(bad_payload=bad_payload):
                rejected = self.client.patch(
                    f"/api/orders/{order.id}/",
                    bad_payload,
                    format="json",
                )
                self.assertEqual(rejected.status_code, 400, rejected.data)
                order.refresh_from_db()
                self.assertEqual(order.start.astimezone(TOKYO), self.at(15, 0))
                self.assertEqual(order.end.astimezone(TOKYO), self.at(16, 15))

    def test_patch_start_only_enforces_15_min_interval_before_later_order_in_both_registration_orders(self):
        # Later order fixed at 15:00..16:00. Moving a 60m order (initially 13:30..14:45 so stale
        # end=14:45 would falsely appear 15m before 15:00!) to 13:46 must recalculate end=14:46
        # (14m gap -> 400), while 13:45 recalculates end=14:45 (15m gap -> 200).
        for register_anchor_first in (True, False):
            with self.subTest(register_anchor_first=register_anchor_first):
                Order.objects.all().delete()
                if register_anchor_first:
                    anchor = self.create_order(self.at(15, 0), self.at(16, 0))
                    moving = self.create_order(self.at(13, 30), self.at(14, 45))
                else:
                    moving = self.create_order(self.at(13, 30), self.at(14, 45))
                    anchor = self.create_order(self.at(15, 0), self.at(16, 0))

                rejected_14m = self.client.patch(
                    f"/api/orders/{moving.id}/",
                    {
                        "business_date": self.business_date.isoformat(),
                        "start_time_extended": "13:46",
                    },
                    format="json",
                )
                self.assertEqual(rejected_14m.status_code, 400, rejected_14m.data)
                self.assertIn("インターバル", str(rejected_14m.data))
                moving.refresh_from_db()
                self.assertEqual(moving.start.astimezone(TOKYO), self.at(13, 30))
                self.assertEqual(moving.end.astimezone(TOKYO), self.at(14, 45))

                accepted_15m = self.client.patch(
                    f"/api/orders/{moving.id}/",
                    {
                        "business_date": self.business_date.isoformat(),
                        "start_time_extended": "13:45",
                    },
                    format="json",
                )
                self.assertEqual(accepted_15m.status_code, 200, accepted_15m.data)
                moving.refresh_from_db()
                self.assertEqual(moving.start.astimezone(TOKYO), self.at(13, 45))
                self.assertEqual(moving.end.astimezone(TOKYO), self.at(14, 45))
                self.assertEqual(anchor.start.astimezone(TOKYO), self.at(15, 0))

    def test_patch_start_only_enforces_15_min_interval_after_earlier_order_in_both_registration_orders(self):
        # Earlier order fixed at 12:00..13:00 (interval until 13:15). Moving a 60m+30m=90m order
        # from 18:00..19:30 to 13:14 -> 400 (14m gap); to 13:15 -> 200 (15m gap, end=14:45).
        for register_anchor_first in (True, False):
            with self.subTest(register_anchor_first=register_anchor_first):
                Order.objects.all().delete()
                if register_anchor_first:
                    self.create_order(self.at(12, 0), self.at(13, 0))
                    moving = self.create_order(
                        self.at(18, 0),
                        extension=self.extension_30,
                        extension_duration=30,
                        extension_price=5000,
                    )
                else:
                    moving = self.create_order(
                        self.at(18, 0),
                        extension=self.extension_30,
                        extension_duration=30,
                        extension_price=5000,
                    )
                    self.create_order(self.at(12, 0), self.at(13, 0))

                rejected_14m = self.client.patch(
                    f"/api/orders/{moving.id}/",
                    {
                        "business_date": self.business_date.isoformat(),
                        "start_time_extended": "13:14",
                    },
                    format="json",
                )
                self.assertEqual(rejected_14m.status_code, 400, rejected_14m.data)
                self.assertIn("インターバル", str(rejected_14m.data))
                moving.refresh_from_db()
                self.assertEqual(moving.start.astimezone(TOKYO), self.at(18, 0))
                self.assertEqual(moving.end.astimezone(TOKYO), self.at(19, 30))

                accepted_15m = self.client.patch(
                    f"/api/orders/{moving.id}/",
                    {
                        "business_date": self.business_date.isoformat(),
                        "start_time_extended": "13:15",
                    },
                    format="json",
                )
                self.assertEqual(accepted_15m.status_code, 200, accepted_15m.data)
                moving.refresh_from_db()
                self.assertEqual(moving.start.astimezone(TOKYO), self.at(13, 15))
                self.assertEqual(moving.end.astimezone(TOKYO), self.at(14, 45))

    def test_patch_start_only_enforces_room_overlap_with_recalculated_end_in_both_registration_orders(self):
        # Other cast occupies Room 101 at 14:30..15:30. Moving self.cast's 60m order (initially
        # 12:00..13:00) to 13:45 recalculates end=14:45 -> overlaps Room 101 (400), whereas 13:30
        # recalculates end=14:30 -> touches boundary cleanly (200).
        for register_room_occupant_first in (True, False):
            with self.subTest(register_room_occupant_first=register_room_occupant_first):
                Order.objects.all().delete()
                if register_room_occupant_first:
                    self.create_order(self.at(14, 30), self.at(15, 30), cast=self.other_cast)
                    moving = self.create_order(self.at(12, 0), self.at(13, 0), cast=self.cast)
                else:
                    moving = self.create_order(self.at(12, 0), self.at(13, 0), cast=self.cast)
                    self.create_order(self.at(14, 30), self.at(15, 30), cast=self.other_cast)

                room_conflict = self.client.patch(
                    f"/api/orders/{moving.id}/",
                    {
                        "business_date": self.business_date.isoformat(),
                        "start_time_extended": "13:45",
                    },
                    format="json",
                )
                self.assertEqual(room_conflict.status_code, 400, room_conflict.data)
                self.assertIn("指定ルームは使用中です", str(room_conflict.data))
                moving.refresh_from_db()
                self.assertEqual(moving.start.astimezone(TOKYO), self.at(12, 0))
                self.assertEqual(moving.end.astimezone(TOKYO), self.at(13, 0))

                non_overlapping = self.client.patch(
                    f"/api/orders/{moving.id}/",
                    {
                        "business_date": self.business_date.isoformat(),
                        "start_time_extended": "13:30",
                    },
                    format="json",
                )
                self.assertEqual(non_overlapping.status_code, 200, non_overlapping.data)
                moving.refresh_from_db()
                self.assertEqual(moving.start.astimezone(TOKYO), self.at(13, 30))
                self.assertEqual(moving.end.astimezone(TOKYO), self.at(14, 30))

    def test_validate_handles_courseless_instance_defensively(self):
        fake_instance = SimpleNamespace(
            pk=999999,
            status=Order.Status.CONFIRMED,
            store=self.store,
            store_id=self.store.id,
            cast=self.cast,
            cast_id=self.cast.id,
            is_free_pending=False,
            start=self.at(12, 0),
            end=self.at(13, 15),
            discount=None,
            extension=None,
            extension_duration=0,
            extension_price=0,
            course=None,
            course_id=None,
            nomination_fee=None,
            payment_method=Order.PaymentMethod.UNSET,
            room_id=self.room.id,
        )
        serializer = OrderUpdateSerializer(instance=fake_instance)
        validated = serializer.validate({"start": self.at(14, 0)})
        self.assertEqual(validated["start"], self.at(14, 0))
        self.assertEqual(validated["end"], self.at(15, 15))


class DynoEnvironmentHostAndOriginSeparationTest(TestCase):
    """Finding #7: DYNO on DJANGO_ENV=staging must not auto-append production hosts/origins."""

    PRODUCTION_HOSTS = (
        "roomink-0315e6e58623.herokuapp.com",
        "api.roomink.net",
    )
    PRODUCTION_ORIGINS = (
        "https://roomink-0315e6e58623.herokuapp.com",
        "https://roomink.netlify.app",
        "https://app.roomink.net",
    )

    def test_dyno_with_staging_env_excludes_production_hosts_and_origins(self):
        staging_configured = load_isolated_settings({
            "DYNO": "web.1",
            "DJANGO_ENV": "staging",
            "DJANGO_SECRET_KEY": "staging-test-secret-key",
            "SMS_DUMMY_MODE": "1",
            "FRONTEND_URL": "https://staging.roomink.net",
            "RESERVATION_LINK_BASE_URL": "https://staging.roomink.net",
            "DJANGO_ALLOWED_HOSTS": "roomink-staging-api-df7e61fcf13f.herokuapp.com,api-staging.roomink.net",
            "DJANGO_CORS_ALLOWED_ORIGINS": "https://roomink-staging-verify.netlify.app,https://staging.roomink.net",
            "DJANGO_CSRF_TRUSTED_ORIGINS": "https://roomink-staging-verify.netlify.app,https://staging.roomink.net",
        })
        self.assertTrue(staging_configured.IS_PRODUCTION)
        self.assertFalse(staging_configured.DEBUG)
        self.assertEqual(
            staging_configured.ALLOWED_HOSTS,
            ["roomink-staging-api-df7e61fcf13f.herokuapp.com", "api-staging.roomink.net"],
        )
        self.assertEqual(
            staging_configured.CSRF_TRUSTED_ORIGINS,
            ["https://roomink-staging-verify.netlify.app", "https://staging.roomink.net"],
        )
        self.assertEqual(
            staging_configured.CORS_ALLOWED_ORIGINS,
            ["https://roomink-staging-verify.netlify.app", "https://staging.roomink.net"],
        )
        for prod_host in self.PRODUCTION_HOSTS:
            self.assertNotIn(prod_host, staging_configured.ALLOWED_HOSTS)
        for prod_origin in self.PRODUCTION_ORIGINS:
            self.assertNotIn(prod_origin, staging_configured.CSRF_TRUSTED_ORIGINS)
            self.assertNotIn(prod_origin, staging_configured.CORS_ALLOWED_ORIGINS)

    def test_dyno_with_staging_defaults_uses_only_staging_host_and_origin(self):
        staging_defaults = load_isolated_settings({
            "DYNO": "web.1",
            "DJANGO_ENV": "staging",
            "DJANGO_SECRET_KEY": "staging-test-secret-key",
            "SMS_DUMMY_MODE": "1",
            "FRONTEND_URL": "https://staging.roomink.net",
            "RESERVATION_LINK_BASE_URL": "https://staging.roomink.net",
        })
        self.assertIn("api-staging.roomink.net", staging_defaults.ALLOWED_HOSTS)
        self.assertIn("https://staging.roomink.net", staging_defaults.CSRF_TRUSTED_ORIGINS)
        self.assertIn("https://staging.roomink.net", staging_defaults.CORS_ALLOWED_ORIGINS)
        for prod_host in self.PRODUCTION_HOSTS:
            self.assertNotIn(prod_host, staging_defaults.ALLOWED_HOSTS)
        for prod_origin in self.PRODUCTION_ORIGINS:
            self.assertNotIn(prod_origin, staging_defaults.CSRF_TRUSTED_ORIGINS)
            self.assertNotIn(prod_origin, staging_defaults.CORS_ALLOWED_ORIGINS)

    def test_dyno_production_with_unset_or_production_django_env_keeps_only_production_hosts_and_origins(self):
        # Verified against `heroku config -a roomink`: production `roomink` currently leaves
        # DJANGO_ENV, DJANGO_ALLOWED_HOSTS, DJANGO_CORS_ALLOWED_ORIGINS, and
        # DJANGO_CSRF_TRUSTED_ORIGINS unset while Heroku provides DYNO.
        for extra_env in ({}, {"DJANGO_ENV": "production"}):
            with self.subTest(extra_env=extra_env):
                prod_settings = load_isolated_settings({
                    "DYNO": "web.1",
                    "DJANGO_SECRET_KEY": "prod-test-secret-key",
                    **extra_env,
                })
                self.assertTrue(prod_settings.IS_PRODUCTION)
                self.assertFalse(prod_settings.DEBUG)
                self.assertEqual(prod_settings.ALLOWED_HOSTS, list(self.PRODUCTION_HOSTS))
                self.assertEqual(prod_settings.CSRF_TRUSTED_ORIGINS, list(self.PRODUCTION_ORIGINS))
                self.assertEqual(prod_settings.CORS_ALLOWED_ORIGINS, list(self.PRODUCTION_ORIGINS))
                for dev_host in ("localhost", "127.0.0.1", "0.0.0.0", ".ngrok-free.dev", ".ngrok-free.app"):
                    self.assertNotIn(dev_host, prod_settings.ALLOWED_HOSTS)
                for dev_origin in ("http://localhost:5173", "http://127.0.0.1:5173"):
                    self.assertNotIn(dev_origin, prod_settings.CSRF_TRUSTED_ORIGINS)
                    self.assertNotIn(dev_origin, prod_settings.CORS_ALLOWED_ORIGINS)

        local_dev_settings = load_isolated_settings({})
        self.assertFalse(local_dev_settings.IS_PRODUCTION)
        self.assertIn("localhost", local_dev_settings.ALLOWED_HOSTS)
        self.assertIn("http://localhost:5173", local_dev_settings.CORS_ALLOWED_ORIGINS)
        self.assertIn("http://localhost:5173", local_dev_settings.CSRF_TRUSTED_ORIGINS)

    def test_staging_settings_reject_production_host_and_origin_in_middleware(self):
        staging = load_isolated_settings({
            "DYNO": "web.1",
            "DJANGO_ENV": "staging",
            "DJANGO_SECRET_KEY": "staging-test-secret-key",
            "SMS_DUMMY_MODE": "1",
            "FRONTEND_URL": "https://staging.roomink.net",
            "RESERVATION_LINK_BASE_URL": "https://staging.roomink.net",
            "DJANGO_ALLOWED_HOSTS": "roomink-staging-api-df7e61fcf13f.herokuapp.com,api-staging.roomink.net",
            "DJANGO_CORS_ALLOWED_ORIGINS": "https://roomink-staging-verify.netlify.app,https://staging.roomink.net",
            "DJANGO_CSRF_TRUSTED_ORIGINS": "https://roomink-staging-verify.netlify.app,https://staging.roomink.net",
        })
        with override_settings(
            ALLOWED_HOSTS=staging.ALLOWED_HOSTS,
            CSRF_TRUSTED_ORIGINS=staging.CSRF_TRUSTED_ORIGINS,
            CORS_ALLOWED_ORIGINS=staging.CORS_ALLOWED_ORIGINS,
            CLOUDFLARE_ORIGIN_LOCK_ENABLED=False,
            SECURE_SSL_REDIRECT=False,
        ):
            client = APIClient(enforce_csrf_checks=True)
            self.assertEqual(
                client.get("/api/health/", HTTP_HOST="api.roomink.net", secure=True).status_code,
                400,
            )
            self.assertEqual(
                client.get(
                    "/api/health/",
                    HTTP_HOST="roomink-0315e6e58623.herokuapp.com",
                    secure=True,
                ).status_code,
                400,
            )
            self.assertEqual(
                client.get("/api/health/", HTTP_HOST="api-staging.roomink.net", secure=True).status_code,
                200,
            )

            csrf_res = client.get(
                "/api/auth/csrf/",
                HTTP_HOST="api-staging.roomink.net",
                secure=True,
            )
            self.assertEqual(csrf_res.status_code, 200)
            token = csrf_res.cookies["csrftoken"].value

            prod_origin_post = client.post(
                "/api/auth/login/",
                {"username": "nobody", "password": "wrong"},
                format="json",
                HTTP_HOST="api-staging.roomink.net",
                HTTP_ORIGIN="https://app.roomink.net",
                HTTP_X_CSRFTOKEN=token,
                secure=True,
            )
            self.assertEqual(prod_origin_post.status_code, 403)

            staging_origin_post = client.post(
                "/api/auth/login/",
                {"username": "nobody", "password": "wrong"},
                format="json",
                HTTP_HOST="api-staging.roomink.net",
                HTTP_ORIGIN="https://staging.roomink.net",
                HTTP_X_CSRFTOKEN=token,
                secure=True,
            )
            self.assertEqual(staging_origin_post.status_code, 401)
