from datetime import date, time, timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from core.models import Cast, Room, ShiftRequest, Store, UserProfile


User = get_user_model()


class ShiftRequestBulkCreateTest(TestCase):
    def setUp(self):
        self.store = Store.objects.create(name="複数日申請店舗", timezone="Asia/Tokyo")
        self.room = Room.objects.create(store=self.store, name="101")
        self.cast_user = User.objects.create_user("bulk_shift_cast", password="pass")
        UserProfile.objects.create(
            user=self.cast_user,
            store=self.store,
            role=UserProfile.Role.CAST,
        )
        self.cast = Cast.objects.create(
            store=self.store,
            user=self.cast_user,
            name="複数日申請キャスト",
        )
        self.client = APIClient()
        self.client.force_authenticate(self.cast_user)
        self.start_date = date(2026, 8, 12)

    def payload(self, **overrides):
        payload = {
            "dates": [
                self.start_date.isoformat(),
                (self.start_date + timedelta(days=2)).isoformat(),
                (self.start_date + timedelta(days=4)).isoformat(),
            ],
            "start_time": "18:00",
            "end_time": "05:00",
            "end_day_offset": 1,
            "memo": "同じ内容でまとめて申請",
        }
        payload.update(overrides)
        return payload

    def test_cast_can_create_multiple_shift_requests_with_common_details(self):
        response = self.client.post(
            "/api/cast/shift-requests/bulk-create/",
            self.payload(),
            format="json",
        )

        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data["created_count"], 3)
        self.assertEqual(len(response.data["created"]), 3)
        self.assertEqual(
            [item["date"] for item in response.data["created"]],
            [
                self.start_date.isoformat(),
                (self.start_date + timedelta(days=2)).isoformat(),
                (self.start_date + timedelta(days=4)).isoformat(),
            ],
        )
        self.assertTrue(
            all(item["end_time_extended"] == "29:00" for item in response.data["created"])
        )
        self.assertEqual(ShiftRequest.objects.filter(cast=self.cast).count(), 3)
        self.assertFalse(
            ShiftRequest.objects.filter(cast=self.cast).exclude(
                start_time=time(18, 0),
                end_time=time(5, 0),
                end_day_offset=1,
                desired_room=None,
                memo="同じ内容でまとめて申請",
            ).exists()
        )

    def test_duplicate_dates_are_rejected_without_creating_any_rows(self):
        duplicated = self.start_date.isoformat()
        response = self.client.post(
            "/api/cast/shift-requests/bulk-create/",
            self.payload(dates=[duplicated, duplicated]),
            format="json",
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(ShiftRequest.objects.count(), 0)

    def test_resubmission_updates_the_existing_pending_request_in_place(self):
        url = "/api/cast/shift-requests/bulk-create/"
        dates = [self.start_date.isoformat()]
        initial = self.client.post(url, self.payload(dates=dates), format="json")
        self.assertEqual(initial.status_code, 201, initial.data)
        request_id = initial.data["created"][0]["id"]

        changed = self.client.post(
            url, self.payload(dates=dates, replace_pending=True, start_time="20:00"), format="json"
        )
        self.assertEqual(changed.status_code, 200, changed.data)
        self.assertEqual(changed.data["updated_count"], 1)
        self.assertEqual(changed.data["updated"][0]["id"], request_id)
        self.assertEqual(ShiftRequest.objects.get(pk=request_id).start_time, time(20))
        self.assertEqual(ShiftRequest.objects.filter(cast=self.cast).count(), 1)

    def test_invalid_resubmission_rolls_back_updates_and_new_requests(self):
        url = "/api/cast/shift-requests/bulk-create/"
        dates = self.payload()["dates"]
        initial = self.client.post(url, self.payload(dates=dates[:1]), format="json")
        self.assertEqual(initial.status_code, 201, initial.data)
        request_id = initial.data["created"][0]["id"]
        response = self.client.post(url, {
            "replace_pending": True,
            "items": [
                {"date": dates[0], "start_time": "20:00", "end_time": "22:00"},
                {"date": dates[1], "start_time": "20:00", "end_time": "22:00"},
                {"date": dates[2], "start_time": "22:00", "end_time": "20:00"},
            ],
        }, format="json")

        self.assertEqual(response.status_code, 400, response.data)
        self.assertEqual(ShiftRequest.objects.get(pk=request_id).start_time, time(18))
        self.assertEqual(ShiftRequest.objects.filter(cast=self.cast).count(), 1)

    def test_conflict_on_one_date_rolls_back_all_dates(self):
        conflict_date = self.start_date + timedelta(days=2)
        ShiftRequest.objects.create(
            store=self.store,
            cast=self.cast,
            date=conflict_date,
            start_time=time(18, 0),
            end_time=time(5, 0),
            end_day_offset=1,
        )

        response = self.client.post(
            "/api/cast/shift-requests/bulk-create/",
            self.payload(),
            format="json",
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(ShiftRequest.objects.count(), 1)

    def test_room_selection_is_rejected_without_creating_rows(self):
        response = self.client.post(
            "/api/cast/shift-requests/bulk-create/",
            self.payload(desired_room=self.room.id),
            format="json",
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(ShiftRequest.objects.count(), 0)

    def test_more_than_31_dates_are_rejected(self):
        dates = [
            (self.start_date + timedelta(days=offset)).isoformat()
            for offset in range(32)
        ]

        response = self.client.post(
            "/api/cast/shift-requests/bulk-create/",
            self.payload(dates=dates),
            format="json",
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(ShiftRequest.objects.count(), 0)

    def test_non_cast_user_cannot_create_multiple_shift_requests(self):
        manager = User.objects.create_user("bulk_shift_manager", password="pass")
        UserProfile.objects.create(
            user=manager,
            store=self.store,
            role=UserProfile.Role.MANAGER,
        )
        client = APIClient()
        client.force_authenticate(manager)

        response = client.post(
            "/api/cast/shift-requests/bulk-create/",
            self.payload(),
            format="json",
        )

        self.assertEqual(response.status_code, 403)
        self.assertEqual(ShiftRequest.objects.count(), 0)

    def test_existing_single_date_endpoint_still_works(self):
        response = self.client.post(
            "/api/cast/shift-requests/",
            {
                "date": self.start_date.isoformat(),
                "start_time": "18:00",
                "end_time": "23:00",
                "end_day_offset": 0,
            },
            format="json",
        )

        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(ShiftRequest.objects.count(), 1)

    def test_single_date_room_selection_is_rejected(self):
        response = self.client.post(
            "/api/cast/shift-requests/",
            {
                "date": self.start_date.isoformat(),
                "start_time": "18:00",
                "end_time": "23:00",
                "desired_room": self.room.id,
            },
            format="json",
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(ShiftRequest.objects.count(), 0)

    def test_cast_can_submit_seven_days_with_individual_times(self):
        items = [
            {
                "date": (self.start_date + timedelta(days=offset)).isoformat(),
                "start_time": f"{12 + offset:02d}:00",
                "end_time": "23:00" if offset < 6 else "05:00",
                "end_day_offset": 1 if offset == 6 else 0,
            }
            for offset in range(7)
        ]

        response = self.client.post(
            "/api/cast/shift-requests/bulk-create/",
            {"items": items, "memo": "週次提出"},
            format="json",
        )

        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data["created_count"], 7)
        created = ShiftRequest.objects.order_by("date")
        self.assertEqual(created.count(), 7)
        self.assertEqual(created.first().start_time, time(12, 0))
        self.assertEqual(created.last().start_time, time(18, 0))
        self.assertEqual(created.last().end_time, time(5, 0))
        self.assertEqual(created.last().end_day_offset, 1)

    def test_items_duplicate_dates_are_rejected_atomically(self):
        duplicated = self.start_date.isoformat()
        response = self.client.post(
            "/api/cast/shift-requests/bulk-create/",
            {
                "items": [
                    {"date": duplicated, "start_time": "18:00", "end_time": "23:00"},
                    {"date": duplicated, "start_time": "19:00", "end_time": "00:00", "end_day_offset": 1},
                ]
            },
            format="json",
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(ShiftRequest.objects.count(), 0)
