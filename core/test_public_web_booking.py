from datetime import date, datetime, time, timedelta
from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.core import mail
from django.core.cache import cache
from django.contrib.auth.hashers import check_password
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from core.models import (
    Area,
    Cast,
    Course,
    Customer,
    NominationFee,
    Option,
    OperatorNotification,
    Order,
    PublicBookingVerification,
    Room,
    ShiftAssignment,
    SmsLog,
    Store,
)


TOKYO = ZoneInfo("Asia/Tokyo")


@override_settings(
    FRONTEND_URL="https://roomink.example",
    RESERVATION_LINK_BASE_URL="https://r.roomink.example",
    SMS_DUMMY_MODE=True,
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    DEFAULT_FROM_EMAIL="Roomink <no-reply@roomink.example>",
)
class PublicWebBookingTest(TestCase):
    def setUp(self):
        cache.clear()
        self.client = APIClient()
        self.business_date = date(2030, 1, 15)
        self.store = Store.objects.create(name="公開予約店舗", timezone="Asia/Tokyo")
        self.other_store = Store.objects.create(name="他店舗", timezone="Asia/Tokyo")
        self.cast = Cast.objects.create(
            store=self.store,
            name="公開予約キャスト",
            interval_minutes=15,
        )
        self.area = Area.objects.create(store=self.store, name="新宿")
        self.room = Room.objects.create(
            store=self.store,
            name="101",
            address="東京都新宿区テスト1-2-3",
            area=self.area,
        )
        self.course = Course.objects.create(
            store=self.store,
            name="120分コース",
            duration=120,
            price=20000,
        )
        self.option = Option.objects.create(
            store=self.store,
            name="テストオプション",
            price=2000,
        )
        self.other_option = Option.objects.create(
            store=self.other_store,
            name="他店舗オプション",
            price=9999,
        )
        ShiftAssignment.objects.create(
            store=self.store,
            date=self.business_date,
            cast=self.cast,
            room=self.room,
            start_time=time(12, 0),
            end_time=time(15, 0),
        )

    def payload(self, **overrides):
        data = {
            "store": self.store.id,
            "display_name": "公開予約 太郎",
            "phone": "090-1234-5678",
            "cast": self.cast.id,
            "course": self.course.id,
            "date": self.business_date.isoformat(),
            "start": datetime(2030, 1, 15, 12, 30, tzinfo=TOKYO).isoformat(),
            "options": [self.option.id],
            "memo": "Web予約テスト",
            "payment_method": "CASH",
        }
        data.update(overrides)
        return data

    def request_code(self, **overrides):
        with patch(
            "core.services.public_booking.generate_public_booking_code",
            return_value="123456",
        ):
            return self.client.post(
                "/api/public/booking/request-verification/",
                self.payload(**overrides),
                format="json",
            )

    def test_interval_before_existing_booking_is_hidden_and_rejected_for_named_and_free(self):
        customer = Customer.objects.create(store=self.store, phone="08011112222", display_name="先約")
        Order.objects.create(store=self.store, cast=self.cast, room=self.room, customer=customer,
                             course=self.course, course_name=self.course.name, course_price=self.course.price,
                             start=datetime(2030, 1, 15, 14, 30, tzinfo=TOKYO),
                             end=datetime(2030, 1, 15, 15, 0, tzinfo=TOKYO), status=Order.Status.CONFIRMED)
        for choice in [self.cast.pk, "free"]:
            with self.subTest(choice=choice):
                slots = self.client.get("/api/public/booking/slots/", {
                    "store": self.store.pk, "cast": choice, "course": self.course.pk,
                    "date": self.business_date.isoformat(),
                })
                self.assertEqual(slots.status_code, 200, slots.data)
                starts = {slot["start"] for slot in slots.data["slots"]}
                self.assertIn("12:15", starts)
                self.assertNotIn("12:20", starts)
                self.assertNotIn("12:30", starts)
                response = self.request_code(cast=choice)
                self.assertEqual(response.status_code, 409, response.data)
        self.assertEqual(PublicBookingVerification.objects.count(), 0)
        self.assertEqual(SmsLog.objects.count(), 0)
        self.assertEqual(Customer.objects.count(), 1)
        self.assertEqual(Order.objects.count(), 1)

    def test_new_later_booking_during_sms_verification_rechecks_interval_without_side_effects(self):
        requested = self.request_code()
        self.assertEqual(requested.status_code, 201, requested.data)
        customer = Customer.objects.create(store=self.store, phone="08011112222", display_name="先約")
        Order.objects.create(store=self.store, cast=self.cast, room=self.room, customer=customer,
                             course=self.course, course_name=self.course.name, course_price=self.course.price,
                             start=datetime(2030, 1, 15, 14, 30, tzinfo=TOKYO),
                             end=datetime(2030, 1, 15, 15, 0, tzinfo=TOKYO), status=Order.Status.CONFIRMED)
        sms_count = SmsLog.objects.count()
        for _ in range(2):
            response = self.client.post("/api/public/booking/confirm/", {
                "verification_id": requested.data["verification_id"], "code": "123456",
            }, format="json")
            self.assertEqual(response.status_code, 409, response.data)
        self.assertEqual(Customer.objects.count(), 1)
        self.assertEqual(Order.objects.count(), 1)
        self.assertEqual(SmsLog.objects.count(), sms_count)
        self.assertEqual(OperatorNotification.objects.count(), 0)
        self.assertIsNone(PublicBookingVerification.objects.get().consumed_at)

    def test_public_booking_assigns_free_and_saves_named_fee(self):
        # Web fees remain distinct from each store's configurable fee names/prices.
        custom_fee = NominationFee.objects.create(
            store=self.store, name="店舗独自の写真指名", price=3000,
        )
        for choice, fee, expected_cast, clock_time in (
            ("free", 0, "フリー", 12),
            (self.cast.pk, 1000, self.cast.name, 13),
        ):
            with self.subTest(choice=choice):
                if choice != "free":
                    Order.objects.all().update(status=Order.Status.CANCELLED)
                response = self.request_code(
                    cast=choice, nomination_mode="automatic",
                    start=datetime(2030, 1, 15, clock_time, tzinfo=TOKYO).isoformat(),
                )
                self.assertEqual(response.status_code, 201, response.data)
                result = self.client.post(
                    "/api/public/booking/confirm/",
                    {"verification_id": response.data["verification_id"], "code": "123456"},
                    format="json",
                )
                self.assertEqual(result.status_code, 201, result.data)
                order = Order.objects.get(pk=result.data["id"])
                if choice == "free":
                    self.assertTrue(order.is_free_pending)
                    self.assertTrue(order.cast.is_booking_queue)
                    self.assertIsNone(order.room_id)
                else:
                    self.assertEqual(order.cast_id, self.cast.pk)
                self.assertEqual(order.nomination_fee_price, fee)
                expected_fee_name = "フリー" if choice == "free" else "Web指名料"
                self.assertEqual(order.nomination_fee_name, expected_fee_name)
                self.assertEqual(result.data["nomination_fee_name"], expected_fee_name)
                self.assertIsNone(order.nomination_fee_id)
                self.assertEqual(order.total_price, 22000 + fee)
                self.assertEqual(result.data["cast_name"], expected_cast)
        custom_fee.refresh_from_db()
        self.assertEqual((custom_fee.name, custom_fee.price), ("店舗独自の写真指名", 3000))

    def test_free_booking_skips_cast_blocked_for_verified_customer(self):
        customer = Customer.objects.create(
            store=self.store, phone="09012345678",
            flag=Customer.Flag.BAN, ban_type=Customer.BanType.CAST_NG,
        )
        customer.ng_casts.add(self.cast)
        fallback = Cast.objects.create(store=self.store, name="別の担当")
        ShiftAssignment.objects.create(
            store=self.store, date=self.business_date, cast=fallback,
            room=self.room, start_time=time(12), end_time=time(15),
        )
        response = self.request_code(cast="free")
        self.assertEqual(response.status_code, 201, response.data)
        result = self.client.post(
            "/api/public/booking/confirm/",
            {"verification_id": response.data["verification_id"], "code": "123456"},
            format="json",
        )
        self.assertEqual(result.status_code, 201, result.data)
        self.assertTrue(Order.objects.get(pk=result.data["id"]).is_free_pending)
        self.assertNotEqual(Order.objects.get(pk=result.data["id"]).cast_id, fallback.pk)

    def test_anonymous_can_load_options_and_course_length_aware_slots(self):
        Cast.objects.create(store=self.store, name="別日出勤キャスト")
        options = self.client.get(
            "/api/public/booking/options/",
            {"store": self.store.id, "date": self.business_date.isoformat()},
        )
        slots = self.client.get(
            "/api/public/booking/slots/",
            {
                "store": self.store.id,
                "cast": self.cast.id,
                "course": self.course.id,
                "date": self.business_date.isoformat(),
            },
        )

        self.assertEqual(options.status_code, 200, options.data)
        self.assertEqual(options.data["store"]["name"], self.store.name)
        self.assertEqual([item["id"] for item in options.data["casts"]], [self.cast.id])
        self.assertEqual(options.data["casts"][0]["id"], self.cast.id)
        self.assertEqual(options.data["casts"][0]["area_names"], ["新宿"])
        self.assertEqual(options.data["casts"][0]["shift_summaries"][0], {
            "area_name": "新宿",
            "start": "12:00",
            "end": "15:00",
        })
        self.assertEqual(slots.status_code, 200, slots.data)
        starts = [slot["start"] for slot in slots.data["slots"]]
        self.assertEqual(
            starts,
            [
                "12:00", "12:05", "12:10", "12:15", "12:20", "12:25",
                "12:30", "12:35", "12:40", "12:45", "12:50", "12:55",
                "13:00",
            ],
        )
        self.assertEqual(slots.data["slots"][0]["end"], "14:00")

    def test_sms_verification_request_creates_no_customer_or_order_and_hides_code(self):
        response = self.request_code()

        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data["masked_phone"], "***5678")
        self.assertEqual(Customer.objects.count(), 0)
        self.assertEqual(Order.objects.count(), 0)
        challenge = PublicBookingVerification.objects.get()
        self.assertNotIn("123456", challenge.code_hash)
        self.assertTrue(check_password("123456", challenge.code_hash))
        otp_log = SmsLog.objects.get(pk=challenge.sms_log_id)
        self.assertEqual(otp_log.status, SmsLog.Status.DUMMY)
        self.assertEqual(otp_log.store, self.store)
        self.assertNotIn("123456", otp_log.body)
        self.assertNotIn("09012345678", otp_log.body)

    def test_same_verification_request_is_idempotent_and_sends_one_sms(self):
        first = self.request_code()
        second = self.request_code()

        self.assertEqual(first.status_code, 201, first.data)
        self.assertEqual(second.status_code, 201, second.data)
        self.assertEqual(second.data["verification_id"], first.data["verification_id"])
        self.assertGreater(second.data["expires_in_seconds"], 0)
        self.assertLessEqual(second.data["expires_in_seconds"], 600)
        self.assertEqual(PublicBookingVerification.objects.count(), 1)
        self.assertEqual(SmsLog.objects.count(), 1)

    def test_correct_code_atomically_accepts_booking_without_confirming(self):
        requested = self.request_code()
        confirmed = self.client.post(
            "/api/public/booking/confirm/",
            {
                "verification_id": requested.data["verification_id"],
                "code": "123456",
            },
            format="json",
        )

        self.assertEqual(confirmed.status_code, 201, confirmed.data)
        self.assertEqual(confirmed.data["status"], Order.Status.REQUESTED)
        self.assertEqual(confirmed.data["room_address"], "")
        customer = Customer.objects.get()
        self.assertEqual(customer.phone, "09012345678")
        self.assertEqual(customer.display_name, "公開予約 太郎")
        order = Order.objects.get()
        self.assertEqual(order.customer, customer)
        self.assertEqual(order.room, self.room)
        self.assertEqual(order.status, Order.Status.REQUESTED)
        self.assertEqual(order.total_price, 22000)
        self.assertEqual(list(order.options.all()), [self.option])
        challenge = PublicBookingVerification.objects.get()
        self.assertIsNotNone(challenge.consumed_at)
        self.assertFalse(hasattr(order, "guest_access"))
        confirmation = SmsLog.objects.get(
            order=order,
            template_type=SmsLog.TemplateType.OTHER,
        )
        self.assertIn("未確定", confirmation.body)
        self.assertEqual(confirmation.segment_count, 1)
        notification = OperatorNotification.objects.get(order=order)
        self.assertEqual(notification.store, self.store)
        self.assertEqual(notification.kind, OperatorNotification.Kind.PUBLIC_BOOKING)
        self.assertEqual(
            notification.target_path,
            f"/op/orders/{order.id}",
        )

    def test_confirm_sends_store_email_when_notification_address_is_configured(self):
        self.store.public_booking_notification_email = "booking@example.com"
        self.store.save(update_fields=["public_booking_notification_email"])
        requested = self.request_code()

        response = self.client.post(
            "/api/public/booking/confirm/",
            {
                "verification_id": requested.data["verification_id"],
                "code": "123456",
            },
            format="json",
        )

        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["booking@example.com"])
        self.assertIn("Web予約の受付がきました", mail.outbox[0].subject)
        self.assertIn("公開予約 太郎様", mail.outbox[0].body)
        self.assertIn("2030年01月15日 12:30〜14:30", mail.outbox[0].body)

    def test_email_failure_does_not_undo_confirmed_booking_or_in_app_notification(self):
        self.store.public_booking_notification_email = "booking@example.com"
        self.store.save(update_fields=["public_booking_notification_email"])
        requested = self.request_code()

        with patch(
            "core.services.operator_notifications.send_mail",
            side_effect=RuntimeError("mail provider unavailable"),
        ):
            response = self.client.post(
                "/api/public/booking/confirm/",
                {
                    "verification_id": requested.data["verification_id"],
                    "code": "123456",
                },
                format="json",
            )

        self.assertEqual(response.status_code, 201, response.data)
        order = Order.objects.get()
        self.assertEqual(order.status, Order.Status.REQUESTED)
        self.assertTrue(OperatorNotification.objects.filter(order=order).exists())

    def test_wrong_code_changes_nothing_and_counts_attempt(self):
        requested = self.request_code()
        response = self.client.post(
            "/api/public/booking/confirm/",
            {
                "verification_id": requested.data["verification_id"],
                "code": "999999",
            },
            format="json",
        )

        self.assertEqual(response.status_code, 400, response.data)
        self.assertEqual(Customer.objects.count(), 0)
        self.assertEqual(Order.objects.count(), 0)
        challenge = PublicBookingVerification.objects.get()
        self.assertEqual(challenge.failed_attempts, 1)
        self.assertIsNone(challenge.consumed_at)

    def test_verification_is_single_use(self):
        requested = self.request_code()
        body = {
            "verification_id": requested.data["verification_id"],
            "code": "123456",
        }

        first = self.client.post("/api/public/booking/confirm/", body, format="json")
        replay = self.client.post("/api/public/booking/confirm/", body, format="json")

        self.assertEqual(first.status_code, 201, first.data)
        self.assertEqual(replay.status_code, 400, replay.data)
        self.assertEqual(Order.objects.count(), 1)

    def test_slot_is_rechecked_after_sms_and_conflict_creates_nothing(self):
        requested = self.request_code()
        other_customer = Customer.objects.create(
            store=self.store,
            phone="08011112222",
            display_name="先約",
        )
        Order.objects.create(
            store=self.store,
            cast=self.cast,
            room=self.room,
            customer=other_customer,
            course=self.course,
            course_name=self.course.name,
            course_price=self.course.price,
            total_price=self.course.price,
            start=datetime(2030, 1, 15, 12, 30, tzinfo=TOKYO),
            end=datetime(2030, 1, 15, 14, 30, tzinfo=TOKYO),
            status=Order.Status.CONFIRMED,
        )

        response = self.client.post(
            "/api/public/booking/confirm/",
            {
                "verification_id": requested.data["verification_id"],
                "code": "123456",
            },
            format="json",
        )

        self.assertEqual(response.status_code, 409, response.data)
        self.assertEqual(Customer.objects.count(), 1)
        self.assertEqual(Order.objects.count(), 1)
        challenge = PublicBookingVerification.objects.get()
        self.assertIsNone(challenge.consumed_at)

    def test_verified_existing_phone_reuses_customer_without_overwriting_name(self):
        existing = Customer.objects.create(
            store=self.store,
            phone="090-1234-5678",
            display_name="既存顧客名",
        )
        requested = self.request_code(display_name="入力された別名")
        response = self.client.post(
            "/api/public/booking/confirm/",
            {
                "verification_id": requested.data["verification_id"],
                "code": "123456",
            },
            format="json",
        )

        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(Customer.objects.count(), 1)
        existing.refresh_from_db()
        self.assertEqual(existing.display_name, "既存顧客名")
        self.assertEqual(Order.objects.get().customer, existing)

    def test_cross_store_option_is_rejected_before_sms(self):
        response = self.request_code(options=[self.other_option.id])

        self.assertEqual(response.status_code, 400, response.data)
        self.assertEqual(PublicBookingVerification.objects.count(), 0)
        self.assertEqual(SmsLog.objects.count(), 0)
        self.assertEqual(Customer.objects.count(), 0)
        self.assertEqual(Order.objects.count(), 0)

    @override_settings(SMS_DUMMY_MODE=False)
    def test_missing_sms_configuration_fails_closed_without_customer_or_order(self):
        with patch("core.services.notify.TWILIO_ACCOUNT_SID", ""), \
             patch("core.services.notify.TWILIO_AUTH_TOKEN", ""), \
             patch("core.services.notify.TWILIO_FROM_PHONE", ""), \
             patch(
                 "core.services.public_booking.generate_public_booking_code",
                 return_value="123456",
             ):
            response = self.client.post(
                "/api/public/booking/request-verification/",
                self.payload(),
                format="json",
            )

        self.assertEqual(response.status_code, 503, response.data)
        self.assertEqual(PublicBookingVerification.objects.count(), 0)
        self.assertEqual(Customer.objects.count(), 0)
        self.assertEqual(Order.objects.count(), 0)
        log = SmsLog.objects.get()
        self.assertEqual(log.status, SmsLog.Status.CONFIG_MISSING)
        self.assertNotEqual(log.status, SmsLog.Status.SENT)

    @override_settings(SMS_DUMMY_MODE=False)
    def test_configured_twilio_sender_requests_real_delivery_without_creating_booking(self):
        with patch("core.services.notify.TWILIO_ACCOUNT_SID", "AC_TEST"), \
             patch("core.services.notify.TWILIO_AUTH_TOKEN", "AUTH_TEST"), \
             patch("core.services.notify.TWILIO_FROM_PHONE", "+815000000000"), \
             patch("twilio.rest.Client") as client_class, \
             patch(
                 "core.services.public_booking.generate_public_booking_code",
                 return_value="123456",
             ):
            client_class.return_value.messages.create.return_value.sid = "SM_TEST"
            response = self.client.post(
                "/api/public/booking/request-verification/",
                self.payload(),
                format="json",
            )

        self.assertEqual(response.status_code, 201, response.data)
        client_class.assert_called_once()
        self.assertEqual(client_class.call_args.args, ("AC_TEST", "AUTH_TEST"))
        self.assertEqual(client_class.call_args.kwargs["http_client"].timeout, 10)
        client_class.return_value.messages.create.assert_called_once_with(
            body=(
                "【Roomink】Web予約の認証コードは 123456 です。\n"
                "10分以内に予約画面へ入力してください。"
            ),
            from_="+815000000000",
            to="+819012345678",
        )
        log = SmsLog.objects.get()
        self.assertEqual(log.status, SmsLog.Status.SENT)
        self.assertEqual(log.provider, SmsLog.Provider.TWILIO)
        self.assertEqual(log.provider_message_id, "SM_TEST")
        self.assertEqual(Customer.objects.count(), 0)
        self.assertEqual(Order.objects.count(), 0)
