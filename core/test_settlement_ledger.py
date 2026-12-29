from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

from core.close_test_helpers import day_review
from django.test import TestCase
from . import test_sales_allocation
from .models import CastAdjustment, CastAccountingConfirmation
from .settlement_ledger import split_cash


class LedgerTests(TestCase):
    url = "/api/op/settlement-ledger/"

    def setUp(self):
        test_sales_allocation.SalesAllocationTest.setUp(self)
        self.store.deferred_settlement_from = self.day
        self.store.save()
        clock = patch("core.settlement_ledger.today", return_value=self.day)
        self.clock = clock.start()
        self.addCleanup(clock.stop)
        self.post("enable", version=0)

    def state(self, day=None):
        return self.manager_client.get(f"/api/op/daily-settlement/?date={day or self.day}").data["ledger"]

    def row(self, day=None):
        return self.state(day)["people"][0]

    def post(self, kind, amount=0, status=200, **extra):
        if "version" not in extra:
            extra["version"] = self.row(extra.get("date"))["version"]
        data = dict(request_id=str(uuid4()), kind=kind, amount=amount, cast=self.cast.pk,
                    date=str(self.day), reason="照合")
        data.update(extra)
        result = self.manager_client.post(self.url, data, format="json")
        self.assertEqual(result.status_code, status, result.data)
        return data

    def test_opening_payment_retry_correct(self):
        prior = self.day - timedelta(days=1)
        old = CastAdjustment.objects.create(store=self.store, cast=self.cast, date=prior, amount=23000)
        CastAccountingConfirmation.objects.create(store=self.store, cast=self.cast, date=prior, unpaid_amount=23000)
        row = self.row()
        self.assertEqual((row["legacy"], row["accounting"]["balance"]), (-23000, -23000))
        self.post("close", 0, 409)
        self.post("opening", -23000)
        self.assertEqual(self.row()["balance"], -23000)
        self.post("payment", 23001, 400)
        data = self.post("payment", 10000)
        self.post("payment", 10000, 409, version=data["version"])
        self.post(**data)
        self.post("payment", 8000, 409, request_id=data["request_id"])
        self.assertEqual(self.row()["balance"], -13000)
        self.post("correct", 9000, target=self.row()["history"][0]["id"])
        self.assertEqual(self.row()["balance"], -14000)
        self.post("close", 23000)
        self.assertEqual(self.row()["balance"], 0)
        self.assertEqual(CastAdjustment.objects.get(pk=old.pk).status, "OPEN")

    def test_correction_after_lock_and_accounting(self):
        lock = "/api/op/daily-settlement/lock/"
        def finish():
            return self.manager_client.post(lock, day_review(self.manager_client, str(self.day)), format="json").status_code
        self.assertEqual(finish(), 409)
        self.post("close", 10000, 400, reason="")
        self.post("close", 10000)
        self.assertEqual(self.row()["balance"], 1000)
        self.assertEqual(finish(), 200)
        CastAccountingConfirmation.objects.create(store=self.store, cast=self.cast, date=self.day,
                                                  collected_amount=12000, unpaid_amount=1000)
        self.assertEqual((self.row()["difference"], self.row()["balance"]), (-2000, 1000))
        for amount in (8000, 7000):
            self.post("correct", amount, target=self.row()["closed"])
            self.assertEqual(self.row()["balance"], amount - 9000)

    def test_pending_day_and_recalculation(self):
        self.order.status = "IN_PROGRESS"
        self.order.save()
        self.post("close", 0, 409)
        self.order.status = "DONE"
        self.order.save()
        self.post("close", 8000)
        self.fixed.amount = 4000
        self.fixed.save()
        self.assertTrue(self.row()["stale"])
        tomorrow = self.day + timedelta(days=1)
        self.assertEqual(self.row(tomorrow)["missing"], str(self.day))
        self.post("correct", 9000, target=self.row()["closed"])
        self.assertFalse(self.row()["stale"])

    def test_invalid_cross_store_and_stop(self):
        self.assertEqual(self.cast_client.post(self.url, {}, format="json").status_code, 403)
        for value in (True, -1, 24001, 1.2, "0"):
            self.post("close", value, 400)
        self.post("close", 0, 409, cast=self.cast.pk + 100)
        self.post("close", 0)
        version = self.row()["version"]
        self.post("pause", version=self.state()["revision"])
        self.assertFalse(self.state()["enabled"])
        self.post("payment", 1, 409, version=version)
        self.post("enable", version=self.state()["revision"])
        self.assertEqual(self.row()["balance"], -9000)
        self.post("payment", 1, 409, version=version)

    def test_card_shortfalls_and_month_boundary(self):
        from copy import copy
        self.cast.course_back_rate = 50
        self.cast.save()
        self.fixed.delete()
        self.order.options_price = 0
        self.order.course_price = self.order.total_price = 30000
        self.order.payment_method = "CARD"
        self.order.save()
        lock = "/api/op/daily-settlement/lock/"
        self.post("close", 0)
        self.assertEqual(self.row()["balance"], -15000)
        self.assertEqual(self.manager_client.post(lock, day_review(self.manager_client, str(self.day)), format="json").status_code, 200)
        for offset, price, cash, take, after in (
            (30, 16000, False, 0, -23000), (31, 64000, True, 55000, 0)
        ):
            order = copy(self.order)
            order.pk = None
            order.start += timedelta(days=offset)
            order.end += timedelta(days=offset)
            order.course_price = price
            order.total_price = 60000 if cash else price
            if cash:
                order.payment_method = "CASH"
            order.save()
            day = self.day + timedelta(days=offset)
            self.clock.return_value = day
            if cash:
                self.assertEqual(self.row(day)["deposit"], 5000)
            self.post("close", take, date=str(day))
            self.assertEqual(self.row(day)["balance"], after)
            self.assertEqual(self.manager_client.post(lock, day_review(self.manager_client, str(day)), format="json").status_code, 200)

    def test_revoke_before_write_and_legacy_readonly(self):
        from django.contrib.auth import get_user_model
        from .models import UserProfile
        from rest_framework.test import APIClient
        user = get_user_model().objects.create_user("desk")
        self.profile = UserProfile.objects.create(user=user, store=self.store, role="staff")
        self.url_profile = f"/api/staffs/{self.profile.pk}/"
        staff = APIClient()
        staff.force_authenticate(user)
        data = dict(date=str(self.day), cast=self.cast.pk, version=self.row()["version"],
                    request_id=str(uuid4()), kind="close", amount=0)
        for keys, expected in [(["view"], 403), (["view", "confirm"], 200), ([], 403)]:
            self.assertEqual(self.manager_client.patch(self.url_profile, {"settlement_permissions": keys},
                                                      format="json").status_code, 200)
            self.assertEqual(staff.post(self.url, data, format="json").status_code, expected)
        self.assertEqual(self.manager_client.post("/api/cast-adjustments/", dict(
            cast=self.cast.pk, date=str(self.day), amount=10, title="旧台帳"), format="json").status_code, 400)


    def start_rounding(self):
        self.assertFalse(self.state()["rounding"])
        self.post("round_on", version=0, gate=self.state()["revision"])
        self.order.course_price = 30000
        self.order.total_price = 30300
        self.order.save()
        self.fixed.amount = 0
        self.fixed.save()
        self.cast.course_back_rate = 85
        self.cast.option_back_rate = 0
        self.cast.save()

    def test_deposit_cap_and_exact_yen(self):
        for cash in (0, 1, 999, 1000, 1001, 30300, 60000):
            for pay in (-1, 0, 1, 201, 1000, 25500, 32000, 60001):
                for balance in (-23000, 0, 300):
                    result = split_cash(balance, cash, pay, True)
                    raw = max(0, min(cash, cash - pay + balance))
                    expected = min(cash, ((raw + 999) // 1000) * 1000)
                    self.assertEqual(result["deposit"], expected)
                    self.assertEqual(result["take_home"], cash - expected)
                    self.assertEqual(result["rounding_amount"], expected - raw)
                    self.assertEqual(result["shortfall"], min(balance + cash - pay, 0))

    def test_separate_month_and_refund_retry(self):
        self.start_rounding()
        row = self.row()
        self.assertEqual((row["pay"], row["deposit"], row["take_home"], row["suggested"]),
                         (25500, 5000, 25300, 200))
        self.post("close", 25300, 400)
        self.post("close", 25300, 400, extra=201)
        self.post("close", 25300, extra=200)
        self.assertEqual(self.row()["balance"], 0)
        self.post("refund", 200, 400, month="2026-10")
        next_day = self.day + timedelta(days=30)
        self.clock.return_value = next_day
        args = dict(date=str(next_day), month="2026-10")
        self.post("refund", 200, 400, **args)
        result = self.manager_client.post("/api/op/daily-settlement/lock/", day_review(self.manager_client, str(self.day)), format="json")
        self.assertEqual(result.status_code, 200)
        self.post("round_off", date=str(next_day), version=self.state(next_day)["policy_version"],
                  gate=self.state()["revision"])
        self.assertTrue(self.state()["rounding"])
        self.assertFalse(self.state(next_day)["rounding"])
        self.post("refund", 201, 400, **args)
        data = self.post("refund", 100, **args)
        self.post(**data)
        entry = self.row(next_day)["history"][0]
        self.post("correct", 200, target=entry["id"], date=str(next_day))
        self.post("refund", 1, 400, **args)
        self.post("correct", 25500, 400, target=self.row()["closed"], extra=0)
        self.assertEqual(self.row(next_day)["refunds"][0]["amount"], 0)
        self.assertEqual(self.row(next_day)["balance"], 0)

    def test_real_shortfall_and_rounding_correction(self):
        self.start_rounding()
        self.post("close", 25000, extra=200)
        self.assertEqual(self.row()["balance"], -300)
        self.post("correct", 25400, extra=100, target=self.row()["closed"])
        self.assertEqual(self.row()["balance"], 0)
        self.assertEqual(self.row()["refunds"][0]["amount"], 100)
        self.post("correct", 25500, extra=0, target=self.row()["closed"])
        self.assertEqual(self.row()["balance"], 0)
        self.assertEqual(self.row()["refunds"], [])
        from django.db.models.deletion import ProtectedError
        with self.assertRaises(ProtectedError):
            self.cast.delete()


    def test_rounding_switch_scope_and_stale_form(self):
        from .models import Store
        from .settlement_ledger import rounding_policy
        before = self.row()["version"]
        gate = self.state()["revision"]
        self.post("round_on", version=0, gate=gate)
        self.assertIsNone(rounding_policy(Store.objects.create(name="他店"), self.day))
        self.assertIsNone(rounding_policy(self.store, self.day - timedelta(days=1)))
        self.post("close", 9000, 409, version=before)
        self.post("close", 9000, extra=0)
        self.post("round_off", status=409, version=self.state()["policy_version"], gate=gate)
        self.assertTrue(self.state()["rounding"])


    def test_cash_identity(self):
        self.assertEqual(split_cash(-23000, 60000, 32000),
                         dict(take_home=55000, deposit=5000, shortfall=0))
        for balance in range(-50, 51):
            for cash in range(31):
                for pay in range(-5, 31):
                    result = split_cash(balance, cash, pay)
                    store = max(0, min(cash, cash - pay + balance))
                    self.assertEqual(result["deposit"], store)
                    self.assertEqual(result["take_home"], cash - store)
