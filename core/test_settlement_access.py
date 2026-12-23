from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from . import test_sales_allocation
from .models import Store, StoreMembership, StoreMembershipEvent, UserProfile, CastDailyCheckout


class SettlementAccessTests(TestCase):
    def setUp(self):
        test_sales_allocation.SalesAllocationTest.setUp(self)
        self.user = get_user_model().objects.create_user("desk")
        self.profile = UserProfile.objects.create(user=self.user, store=self.store, role="staff")
        self.staff = APIClient()
        self.staff.force_authenticate(self.user)
        self.url = f"/api/staffs/{self.profile.pk}/"
        self.daily = f"/api/op/daily-settlement/?date={self.day}"

    def grant(self, *keys):
        return self.manager_client.patch(self.url, {"settlement_permissions": list(keys)}, format="json")

    def test_store_scoped_and_revocable(self):
        other = Store.objects.create(name="別店舗")
        StoreMembership.objects.create(user=self.user, store=other, role="staff")
        self.assertEqual(self.staff.get(self.daily).status_code, 403)
        self.assertEqual(self.grant("view", "confirm").status_code, 200)
        self.assertEqual(self.staff.get(self.daily).status_code, 200)
        self.assertEqual(self.staff.get(self.daily, HTTP_X_ROOMINK_STORE=str(other.pk)).status_code, 403)
        self.assertEqual(self.staff.get("/api/cast-checkouts/").status_code, 200)
        self.assertEqual(self.staff.get("/api/cast-adjustments/").status_code, 403)
        self.assertEqual(self.staff.post("/api/op/cast-accounting/", {}).status_code, 403)
        self.assertEqual(self.staff.patch(self.url, {"role": "manager"}).status_code, 403)
        self.assertEqual(self.grant("pay").status_code, 400)
        self.assertEqual(self.grant("view", "manager").status_code, 400)
        self.assertEqual(self.grant().status_code, 200)
        self.assertEqual(self.staff.get(self.daily).status_code, 403)
        self.assertEqual(StoreMembershipEvent.objects.filter(user=self.user).last().settlement_permissions, [])

    def test_collect_then_correct(self):
        import uuid
        self.store.deferred_settlement_from = self.day
        self.store.save(update_fields=["deferred_settlement_from"])
        url = "/api/op/cast-accounting/"
        data = {"cast": self.cast.pk, "date": str(self.day), "request_id": str(uuid.uuid4()),
                "version": 0, "collected_amount": 15000, "memo": "回収"}
        self.grant("view", "collect")
        self.assertEqual(self.staff.post(url, data, format="json").status_code, 200)
        data.update(version=1, request_id=str(uuid.uuid4()), collected_amount=14000)
        self.assertEqual(self.staff.post(url, data, format="json").status_code, 403)
        self.grant("view", "collect", "correct")
        self.assertEqual(self.staff.post(url, data, format="json").status_code, 200)

    def test_adjustment_store_and_date(self):
        url = "/api/cast-adjustments/"
        self.grant("view", "adjust")
        data = {"date": str(self.day), "cast": self.cast.pk, "amount": 500, "title": "調整"}
        self.assertEqual(self.staff.post(url, data, format="json").status_code, 403)
        with patch("core.settlement_access.today", return_value=self.day):
            self.assertEqual(self.staff.post(url, data, format="json").status_code, 201)
        self.grant("view", "adjust", "correct")
        other = Store.objects.create(name="別店舗")
        data["cast"] = self.cast.__class__.objects.create(store=other, name="他店").pk
        self.assertEqual(self.staff.post(url, data, format="json").status_code, 400)

    def test_confirm_only_current_business_date(self):
        item = CastDailyCheckout.objects.create(store=self.store, cast=self.cast, date=self.day)
        url = f"/api/cast-checkouts/{item.pk}/review/"
        self.grant("view")
        self.assertEqual(self.staff.post(url).status_code, 403)
        self.grant("view", "confirm")
        self.assertEqual(self.staff.post(url).status_code, 403)
        with patch("core.settlement_access.today", return_value=self.day):
            self.assertEqual(self.staff.post(url).status_code, 200)
        self.assertEqual(self.staff.post(f"/api/cast-checkouts/{item.pk}/office-payment/").status_code, 403)

    @patch("core.views.timezone.now")
    def test_forecast_not_booked_and_follows_changes(self, now):
        now.return_value = self.order.start
        def estimate(status, payment="CASH"):
            self.order.status = status
            self.order.payment_method = payment
            self.order.save()
            response = self.cast_client.get("/api/cast/checkout/", {"date": str(self.day)})
            self.assertEqual(response.status_code, 200, response.data)
            self.assertEqual(response.data["done_count"], int(status == "DONE"))
            forecasts = response.data["forecasts"]
            self.assertEqual(forecasts, self.manager_client.get(self.daily).data["forecasts"])
            return forecasts

        for status in ("REQUESTED", "CANCELLED"):
            self.assertEqual(estimate(status), [])
        for status in ("CONFIRMED", "IN_PROGRESS", "PENDING_FINALIZE", "DONE"):
            row, = estimate(status)
            self.assertEqual((row["deposit"], row["take_home"]), (15000, 9000))
        self.order.extension_price = 1000
        self.order.total_price += 1000
        self.assertEqual(estimate("CONFIRMED")[0]["deposit"], 15300)
        self.assertIsNone(estimate("CONFIRMED", "UNSET")[0]["deposit"])
        self.assertEqual(estimate("CONFIRMED", "PAYPAY")[0]["shortfall"], -9700)
        self.order.card_include_options = False
        split, = estimate("CONFIRMED", "CARD")
        self.assertEqual((split["cash"], split["take_home"], split["shortfall"]), (4000, 4000, -5700))
        self.assertEqual(estimate("CANCELLED"), [])
        self.assertFalse(CastDailyCheckout.objects.exists())
