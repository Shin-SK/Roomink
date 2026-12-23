from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core import mail
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from core.models import (
    Cast,
    Course,
    Customer,
    OperatorNotification,
    OperatorNotificationReadReceipt,
    Order,
    Room,
    Store,
    UserProfile,
)
from core.services.operator_notifications import notify_public_booking_created


User = get_user_model()


class OperatorNotificationApiTest(TestCase):
    def setUp(self):
        self.store = Store.objects.create(name="通知店舗")
        self.other_store = Store.objects.create(name="他店舗")
        self.manager = User.objects.create_user("notification_manager", password="pass")
        self.staff = User.objects.create_user("notification_staff", password="pass")
        self.cast_user = User.objects.create_user("notification_cast", password="pass")
        UserProfile.objects.create(
            user=self.manager,
            store=self.store,
            role=UserProfile.Role.MANAGER,
        )
        UserProfile.objects.create(
            user=self.staff,
            store=self.store,
            role=UserProfile.Role.STAFF,
        )
        UserProfile.objects.create(
            user=self.cast_user,
            store=self.store,
            role=UserProfile.Role.CAST,
        )
        self.notification = OperatorNotification.objects.create(
            store=self.store,
            kind=OperatorNotification.Kind.PUBLIC_BOOKING,
            title="Web予約が入りました",
            message="10月1日 14:00〜15:00",
            target_path="/op/schedule?date=2030-10-01",
        )
        OperatorNotification.objects.create(
            store=self.other_store,
            kind=OperatorNotification.Kind.PUBLIC_BOOKING,
            title="別店舗の予約",
        )

    def client_for(self, user):
        client = APIClient()
        client.force_authenticate(user)
        return client

    def test_manager_only_sees_own_store_and_can_mark_read(self):
        client = self.client_for(self.manager)

        listed = client.get("/api/op/notifications/")
        marked = client.post(
            "/api/op/notifications/",
            {"notification_ids": [self.notification.id]},
            format="json",
        )
        listed_again = client.get("/api/op/notifications/")

        self.assertEqual(listed.status_code, 200, listed.data)
        self.assertEqual(listed.data["unread_count"], 1)
        self.assertEqual(
            [item["id"] for item in listed.data["notifications"]],
            [self.notification.id],
        )
        self.assertEqual(marked.status_code, 200, marked.data)
        self.assertEqual(marked.data["unread_count"], 0)
        self.assertTrue(
            OperatorNotificationReadReceipt.objects.filter(
                notification=self.notification,
                user=self.manager,
            ).exists()
        )
        self.assertTrue(listed_again.data["notifications"][0]["is_read"])

    def test_read_status_is_independent_for_each_operator(self):
        OperatorNotificationReadReceipt.objects.create(
            notification=self.notification,
            user=self.manager,
        )

        staff_response = self.client_for(self.staff).get("/api/op/notifications/")

        self.assertEqual(staff_response.status_code, 200, staff_response.data)
        self.assertEqual(staff_response.data["unread_count"], 1)
        self.assertFalse(staff_response.data["notifications"][0]["is_read"])

    def test_cast_cannot_read_operator_notifications(self):
        response = self.client_for(self.cast_user).get("/api/op/notifications/")

        self.assertEqual(response.status_code, 403, response.data)

    def test_public_booking_notification_includes_cast_usage_count_or_none(self):
        self.store.public_booking_notification_email = "booking@example.com"
        self.store.save(update_fields=["public_booking_notification_email"])
        cast = Cast.objects.create(store=self.store, name="しおん")
        free_queue = Cast.objects.create(store=self.store, name="フリー受付", is_booking_queue=True)
        room = Room.objects.create(store=self.store, name="101")
        course = Course.objects.create(store=self.store, name="スタンダード90分", duration=90, price=18000)
        customer = Customer.objects.create(store=self.store, phone="09011112222", display_name="タカハシ")
        start = timezone.now() + timedelta(days=1)

        first_booking = Order.objects.create(
            store=self.store,
            cast=cast,
            room=room,
            customer=customer,
            course=course,
            course_name=course.name,
            course_price=course.price,
            total_price=course.price,
            start=start,
            end=start + timedelta(minutes=90),
            status=Order.Status.REQUESTED,
        )
        first_note = notify_public_booking_created(first_booking)
        self.assertIn("しおん（利用なし）", first_note.message)
        self.assertIn("担当：しおん（利用なし）", mail.outbox[-1].body)

        Order.objects.create(
            store=self.store,
            cast=cast,
            room=room,
            customer=customer,
            course=course,
            course_name=course.name,
            course_price=course.price,
            total_price=course.price,
            start=start - timedelta(days=10),
            end=start - timedelta(days=10) + timedelta(minutes=90),
            status=Order.Status.DONE,
        )
        repeat_booking = Order.objects.create(
            store=self.store,
            cast=cast,
            room=room,
            customer=customer,
            course=course,
            course_name=course.name,
            course_price=course.price,
            total_price=course.price,
            start=start + timedelta(days=2),
            end=start + timedelta(days=2, minutes=90),
            status=Order.Status.REQUESTED,
        )
        repeat_note = notify_public_booking_created(repeat_booking)
        self.assertIn("しおん（利用 1回）", repeat_note.message)
        self.assertIn("担当：しおん（利用 1回）", mail.outbox[-1].body)

        from core.models import LegacyCustomerHistory
        from core.services.legacy_history_import import SOURCE
        LegacyCustomerHistory.objects.create(
            store=self.store, customer=customer, source=SOURCE, legacy_customer_id="1",
            entries=[{"therapist": cast.name, "source_order": "101", "memo": "非公開原文"}],
        )
        mixed = notify_public_booking_created(repeat_booking)
        for text in (mixed.message, mail.outbox[-1].body):
            self.assertIn("しおん（利用 1回｜旧システム記録 1件）", text)
            self.assertNotIn("非公開原文", text)

        free_booking = Order.objects.create(
            store=self.store,
            cast=free_queue,
            room=None,
            is_free_pending=True,
            customer=customer,
            course=course,
            course_name=course.name,
            course_price=course.price,
            total_price=course.price,
            start=start + timedelta(days=3),
            end=start + timedelta(days=3, minutes=90),
            status=Order.Status.CANCELLED,
        )
        free_note = notify_public_booking_created(free_booking)
        self.assertIn("フリー・担当未定", free_note.message)
