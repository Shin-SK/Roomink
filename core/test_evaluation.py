from datetime import date, datetime, timedelta
from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from .models import (Cast, Course, Customer, EvaluationClose, EvaluationEntry, Order, PointLog,
                     ShiftAssignment, Store, UserProfile)


class EvaluationTest(TestCase):
    url = "/api/evaluations/"
    blocks = "/api/cast-unavailable-times/"

    def setUp(self):
        self.store = Store.objects.create(name="評価テスト")
        self.staff = self.login("staff")
        self.owner = self.login("cast")
        self.cast = Cast.objects.create(store=self.store, name="テスト",
                                        user=get_user_model().objects.get(username="cast"))
        self.scope = dict(store=self.store, cast=self.cast)
        self.day = date(2024, 2, 28)
        self.start = datetime(2024, 2, 28, 12, tzinfo=ZoneInfo("Asia/Tokyo"))

    def login(self, role):
        user = get_user_model().objects.create_user(role)
        UserProfile.objects.create(user=user, store=self.store, role=role)
        client = APIClient()
        client.force_authenticate(user)
        return client

    def row(self):
        return self.staff.get(self.url, {"month": "2024-02"}).data["rows"][0]

    def test_boundary_and_owner_scope(self):
        self.store.business_day_boundary_hour = 3
        self.store.save()
        start = datetime(2024, 3, 1, 4, tzinfo=ZoneInfo("Asia/Tokyo"))
        body = dict(cast=self.cast.pk, type="LATE", start_at=start.isoformat(),
                    end_at=(start + timedelta(minutes=30)).isoformat(), evaluation_hours=1)
        result = self.staff.post(self.blocks, body, format="json")
        self.assertEqual(result.status_code, 201, result.data)
        self.assertEqual(self.row()["total"], 0)
        self.assertEqual(self.staff.get(self.url, {"month": "2024-03"}).data["rows"][0]["total"], -5)
        self.assertEqual(self.staff.get("/api/cast/evaluations/").status_code, 403)
        self.assertEqual(self.staff.get(self.url, {"month":"2024-13"}).status_code, 400)

    def test_legacy_month_keeps_its_original_bonus_and_history(self):
        legacy = dict(id=self.cast.pk, name=self.cast.name, days=3, late=1, bonus=0,
                      added=0, deducted=-5, total=-5, history=[
                          dict(date="2024-02-28", reason="遅刻", points=-5, source="勤怠")])
        EvaluationClose.objects.create(store=self.store, month=self.day.replace(day=1), rows=[legacy])
        ShiftAssignment.objects.create(**self.scope, date=self.day, start_time="12:00",
                                       end_time="18:00", clocked_in_at=self.start)
        self.assertEqual(self.row(), legacy)
        self.assertEqual(self.owner.get("/api/cast/evaluations/?month=2024-02").data["rows"], [legacy])

    def test_close_reopen_snapshot(self):
        manager = self.login("manager")
        change = {"action": "close", "month": "2024-02"}
        body = dict(cast=self.cast.pk, date="2024-02-28", reason="急募出勤")
        pk = self.staff.post(self.url, body).data["id"]
        Cast.objects.create(store=self.store, name="別の人")
        self.assertEqual(self.staff.post(self.url, change).status_code, 403)
        self.assertEqual(manager.post(self.url, dict(change, month="2099-01")).status_code, 400)
        self.assertEqual(manager.post(self.url, change).status_code, 409)
        change["close_id"] = manager.get(self.url + "?month=2024-02").data["close_id"]
        saved = manager.post(self.url, change, format="json").data["close_id"]
        self.assertEqual(manager.post(self.url, change).status_code, 400)
        self.assertEqual(manager.post(self.url, {"void": pk}).status_code, 400)
        self.assertEqual(self.staff.post(self.url, dict(body, reason="無欠")).status_code, 400)
        ShiftAssignment.objects.create(**self.scope, date=self.day, start_time="12:00",
                                       end_time="18:00", clocked_in_at=self.start)
        url = "/api/cast/evaluations/?month=2024-02"
        mine = self.owner.get(url).data
        self.assertTrue(mine["closed"])
        self.assertEqual([r["total"] for r in mine["rows"]], [3])
        self.assertNotIn("entry", mine["rows"][0]["history"][0])
        reopen = dict(change, action="reopen", close_id=saved)
        self.assertEqual(self.staff.post(self.url, reopen, format="json").status_code, 403)
        self.assertEqual(manager.post(self.url, reopen, format="json").status_code, 200)
        self.assertEqual(self.owner.get(url).data["rows"][0]["total"], 4)
        self.assertEqual(manager.post(self.url, {"void": pk}).status_code, 200)
        self.assertEqual(manager.post(self.url, change).status_code, 409)
        change["close_id"] = manager.get(self.url + "?month=2024-02").data["close_id"]
        self.assertEqual(manager.post(self.url, change).status_code, 200)
        self.assertEqual(manager.post(self.url, reopen, format="json").status_code, 400)
        self.assertEqual(self.owner.get(url).data["rows"][0]["total"], 1)

    def test_monthly_preview_and_close_match_legacy_clients(self):
        manager = self.login("manager")
        for offset in (0, 1):
            ShiftAssignment.objects.create(**self.scope, date=self.day + timedelta(days=offset),
                start_time="12:00", end_time="17:00", clocked_in_at=self.start + timedelta(days=offset))
        with patch("core.evaluation.current_day", return_value=date(2024, 2, 29)):
            row = self.row()
            self.assertFalse(row["daily_bonus"])
            self.assertEqual((row["bonus"], row["total"]), (2, 0))
        self.assertEqual(self.row()["total"], 2)
        body = dict(cast=self.cast.pk, type="LATE", start_at=self.start.isoformat(),
                    end_at=(self.start + timedelta(hours=1)).isoformat(), evaluation_hours=0)
        self.assertEqual(self.staff.post(self.blocks, body, format="json").status_code, 201)
        row = self.row()
        self.assertEqual((row["late"], row["bonus"], row["total"]), (1, 0, 0))
        token = manager.get(self.url + "?month=2024-02").data["close_id"]
        self.assertEqual(manager.post(self.url, {"action": "close", "month": "2024-02", "close_id": token}).status_code, 200)
        with patch("core.evaluation.DAILY_ATTENDANCE_BONUS", True):
            self.assertEqual(self.row(), row)
            self.assertEqual(self.owner.get("/api/cast/evaluations/?month=2024-02").data["rows"], [row])

    def test_review_changes_on_adjustment_and_reopen(self):
        manager = self.login("manager")
        def current():
            return manager.get(self.url + "?month=2024-02").data["close_id"]
        body = dict(action="reviewed_close", month="2024-02", close_id=current())
        self.assertEqual(self.staff.post(self.url, dict(cast=self.cast.pk, date="2024-02-28", reason="急募出勤")).status_code, 201)
        self.assertEqual(manager.post(self.url, body).status_code, 409)
        self.assertFalse(EvaluationClose.objects.exists())
        body["close_id"] = current()
        self.assertEqual(manager.post(self.url, body).status_code, 200)
        self.assertEqual(manager.post(self.url, dict(body, action="reopen", close_id=current()), format="json").status_code, 200)
        self.assertEqual(manager.post(self.url, body).status_code, 409)

    @patch("core.evaluation.DAILY_ATTENDANCE_BONUS", True)
    def test_daily_attendance_late_early_leave_and_reversal(self):
        for offset, hour in [(0, 10), (0, 14), (1, 10), (-1, 10), (-2, 10)]:
            ShiftAssignment.objects.create(**self.scope, date=self.day + timedelta(days=offset),
                start_time=f"{hour}:00", end_time="17:00", is_absent=offset == -1,
                clocked_in_at=None if offset == -2 else self.start + timedelta(days=offset))
        with patch("core.evaluation.current_day", return_value=date(2024, 2, 29)):
            self.assertEqual((self.row()["total"], self.row()["bonus"]), (2, 2))
        self.assertEqual(self.row()["total"], 2)
        body = dict(cast=self.cast.pk, type="LATE", start_at=self.start.isoformat(),
                    end_at=(self.start + timedelta(hours=1)).isoformat())
        response = self.staff.post(self.blocks, body, format="json")
        self.assertEqual(response.status_code, 201, response.data)
        url = self.blocks + str(response.data["id"]) + "/"
        self.assertEqual(self.row()["total"], 2)
        for hours, total in [(1, -4), (0, 1), (None, 2)]:
            self.assertEqual(self.staff.patch(url, {"evaluation_hours": hours}, format="json").status_code, 200)
            self.assertEqual(self.row()["total"], total)
        self.staff.patch(url, {"evaluation_hours": 1, "type": "EARLY_LEAVE"}, format="json")
        self.assertEqual(self.row()["total"], -4)
        mine = self.owner.get("/api/cast/evaluations/?month=2024-02").data["rows"][0]
        self.assertTrue(mine["daily_bonus"])
        self.assertEqual([h["date"] for h in mine["history"] if h["points"] == 1], ["2024-02-29"])
        self.staff.delete(url)
        self.assertEqual(self.row()["total"], 2)

    def test_access_adjustments_and_void(self):
        other = Cast.objects.create(store=Store.objects.create(name="別店舗"), name="別人")
        body = dict(cast=self.cast.pk, date="2024-02-28", reason="急募出勤", points=999)
        self.assertEqual(self.owner.get(self.url).status_code, 403)
        self.assertEqual(self.owner.post(self.url, body).status_code, 403)
        self.assertEqual(self.staff.post(self.url, dict(body, cast=other.pk)).status_code, 404)
        result = self.staff.post(self.url, body)
        self.assertEqual(result.status_code, 201, result.data)
        self.assertEqual(self.staff.post(self.url, body).status_code, 400)
        self.assertEqual(self.row()["total"], 3)
        Cast.objects.create(store=self.store, name="他の人")
        mine = self.owner.get("/api/cast/evaluations/?month=2024-02&cast=999").data["rows"]
        self.assertEqual([r["id"] for r in mine], [self.cast.pk])
        self.assertNotIn("entry", mine[0]["history"][0])
        self.assertEqual(self.staff.post(self.url, {"void": result.data["id"]}).status_code, 200)
        self.assertTrue(EvaluationEntry.objects.get().voided_at)
        self.assertEqual(mine[0]["total"], 3)
        self.assertFalse(PointLog.objects.exists())
        self.assertEqual(self.row()["total"], 0)

    def test_absence_requires_confirmation_and_counts_once(self):
        shifts = [ShiftAssignment.objects.create(**self.scope, date=self.day,
                  start_time=start, end_time=end) for start, end in
                  [("10:00", "12:00"), ("14:00", "17:00")]]
        urls = [f"/api/shifts/{s.pk}/" for s in shifts]
        for url in urls:
            response = self.staff.patch(url, {"is_absent": True}, format="json")
            self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(self.row()["total"], 0)
        for url in urls:
            self.staff.patch(url, {"is_absent": True, "evaluate_absence": True}, format="json")
        self.assertEqual(self.row()["total"], -10)
        body = dict(cast=self.cast.pk, date="2024-02-28", reason="無欠")
        self.assertEqual(self.staff.post(self.url, body).status_code, 400)
        for url in urls:
            self.staff.patch(url, {"is_absent": False}, format="json")
        self.assertEqual(self.row()["total"], 0)
        self.assertEqual(self.staff.post(self.url, body).status_code, 201)
        self.staff.patch(urls[0], {"is_absent": True, "evaluate_absence": True}, format="json")
        self.assertEqual(self.row()["total"], -20)

    def test_completed_business_day_and_cancellation(self):
        start = datetime(2024, 3, 1, 1, tzinfo=ZoneInfo("Asia/Tokyo"))
        order = Order.objects.create(**self.scope, start=start, end=start + timedelta(hours=1),
            course=Course.objects.create(store=self.store, name="テスト", price=100, duration=60),
            customer=Customer.objects.create(store=self.store, phone="00000000000"),
            status="DONE", nomination_fee_name="本指名", extension_duration=30)
        self.assertEqual(self.row()["total"], 7)
        for label, total in [("姫予約", 7), ("指名", 4), ("フリー", 2), ("姫予約(初指名)", 7),
                             ("姫予約(本指名)", 7), ("姫予約(指名料込み)", 7), ("姫予約（本指名）", 7),
                             ("姫予約(その他)", 2)]:
            Order.objects.filter(pk=order.pk).update(nomination_fee_name=label)
            self.assertEqual(self.row()["total"], total)
        for course, cases in [
            ("スタンダードコース120分", [(0, 0), (29, 0), (30, 2), (45, 2), (60, 4)]),
            ("フラッグシップコース", [(14, 0), (15, 1), (30, 2), (45, 3)]),
            ("フラッグ70分", [(0, 0), (14, 0), (15, 1), (30, 2), (45, 3)]),
            ("フラッグ100分", [(15, 1), (60, 4), (90, 6)]),
            ("フラッグ100分限定", [(90, 2)]),
            ("スタンダード90分", [(30, 2), (60, 4)]),
            ("スタンダード120分", [(30, 2), (60, 4)]),
            ("スタンダード150分", [(30, 2), (60, 4)]),
            ("別コース", [(60, 2)]),
        ]:
            for minutes, points in cases:
                with self.subTest(course=course, minutes=minutes):
                    Order.objects.filter(pk=order.pk).update(course_name=course,
                        extension_duration=minutes, nomination_fee_name="姫予約(本指名)")
                    self.assertEqual(self.row()["total"], 5 + points)
        Order.objects.filter(pk=order.pk).update(status="CANCELLED")
        self.assertEqual(self.row()["total"], 0)
