from unittest.mock import patch
from datetime import datetime
from zoneinfo import ZoneInfo

from core.close_test_helpers import day_review
from django.contrib.auth import get_user_model
from rest_framework.test import APIClient

from core.models import Cast, CastExpenseTemplateHistory, Store, UserProfile
from core.test_sales_allocation import SalesAllocationTest


class ExpenseHistoryRestoreTest(SalesAllocationTest):
    def url(self, suffix=""):
        return f"/api/cast-expense-templates/{self.fixed.pk}/{suffix}"

    def update(self, **values):
        return self.manager_client.patch(self.url(), values, format="json")

    def restore(self, history, **extra):
        self.fixed.refresh_from_db()
        return self.manager_client.post(self.url("restore/"), {
            "history_id": history.pk, "expected_updated_at": self.fixed.updated_at.isoformat(),
            **extra,
        }, format="json")

    def test_restore_legacy_setting_keeps_history_and_changes_open_calculation(self):
        changed = self.update(amount=7000, name="新しい雑費", memo="新メモ")
        self.assertEqual(changed.status_code, 200, changed.data)
        before = CastExpenseTemplateHistory.objects.get(template=self.fixed, action="BASELINE")
        self.assertEqual(before.amount, 5000)
        restored = self.restore(before)
        self.assertEqual(restored.status_code, 200, restored.data)
        self.assertEqual((restored.data["amount"], restored.data["name"], restored.data["memo"]), (5000, "固定雑費", ""))
        self.assertEqual(list(self.fixed.history.order_by("pk").values_list("action", flat=True)), ["BASELINE", "UPDATE", "RESTORE"])
        row = self.manager_client.get("/api/op/daily-settlement/?date=2026-10-02").data["rows"][0]
        self.assertEqual((row["fixed_expense_total"], row["compensation"], row["total_sales"]), (5000, 9000, 24000))
        # Restoring the same state does not create another audit entry.
        self.assertEqual(self.restore(before).status_code, 200)
        self.assertEqual(self.fixed.history.count(), 3)

    def test_restore_zero_and_inactive_state(self):
        self.assertEqual(self.update(amount=0, is_active=False).status_code, 200)
        old = self.fixed.history.get(action="DEACTIVATE")
        self.assertEqual(self.update(amount=3000, is_active=True).status_code, 200)
        r = self.restore(old)
        self.assertEqual((r.status_code, r.data["amount"], r.data["is_active"]), (200, 0, False))

    def test_stale_restore_and_update_do_not_overwrite(self):
        self.update(amount=7000)
        old = self.fixed.history.get(action="BASELINE")
        self.fixed.refresh_from_db()
        stale = self.fixed.updated_at.isoformat()
        self.update(amount=8000)
        count = self.fixed.history.count()
        self.assertEqual(self.restore(old, expected_updated_at=stale).status_code, 409)
        self.assertEqual(self.update(amount=9000, expected_updated_at=stale).status_code, 409)
        self.fixed.refresh_from_db()
        self.assertEqual(self.fixed.amount, 8000)
        self.assertEqual(self.fixed.history.count(), count)

    def test_wrong_history_missing_revision_and_invalid_inputs_are_rejected(self):
        self.update(amount=7000)
        other = CastExpenseTemplateHistory.objects.create(cast=self.cast, name="別項目", amount=99, action="CREATE", is_active=True)
        self.assertEqual(self.restore(other).status_code, 404)
        self.assertEqual(self.manager_client.post(self.url("restore/"), {"history_id": other.pk}, format="json").status_code, 400)
        self.assertEqual(self.update(amount=-1).status_code, 400)

    def test_role_and_store_boundaries(self):
        self.update(amount=7000)
        before = self.fixed.history.get(action="BASELINE")
        self.fixed.refresh_from_db()
        body = {"history_id": before.pk, "expected_updated_at": self.fixed.updated_at.isoformat()}
        for role in ("staff", "manager"):
            store = self.store if role == "staff" else Store.objects.create(name="別店舗")
            user = get_user_model().objects.create_user(f"expense-{role}")
            UserProfile.objects.create(user=user, store=store, role=role)
            client = APIClient(); client.force_authenticate(user)
            self.assertEqual(client.post(self.url("restore/"), body, format="json").status_code, 403 if role == "staff" else 404)
            self.assertEqual(client.patch(self.url(), {"amount": 1}, format="json").status_code, 403 if role == "staff" else 404)
        self.assertEqual(self.cast_client.post(self.url("restore/"), body, format="json").status_code, 403)
        self.assertIn(APIClient().post(self.url("restore/"), body, format="json").status_code, (401, 403))

    def test_cannot_move_template_to_another_cast_or_create_in_another_store(self):
        cast = Cast.objects.create(store=self.store, name="別キャスト")
        self.assertEqual(self.update(cast=cast.pk).status_code, 400)
        other = Cast.objects.create(store=Store.objects.create(name="他店"), name="他店キャスト")
        r = self.manager_client.post("/api/cast-expense-templates/", {"cast": other.pk, "name": "雑費", "amount": 1}, format="json")
        self.assertEqual(r.status_code, 400)

    def test_audit_failure_rolls_back_restore(self):
        self.update(amount=7000)
        before = self.fixed.history.get(action="BASELINE")
        with patch("core.views.CastExpenseTemplateViewSet._record", side_effect=RuntimeError("audit failed")):
            with self.assertRaises(RuntimeError):
                self.restore(before)
        self.fixed.refresh_from_db()
        self.assertEqual(self.fixed.amount, 7000)

    def test_locked_settlement_is_not_rewritten_by_restore(self):
        self.update(amount=7000)
        before = self.fixed.history.get(action="BASELINE")
        self.assertEqual(self.manager_client.post("/api/op/daily-settlement/lock/", day_review(self.manager_client, "2026-10-02"), format="json").status_code, 200)
        self.assertEqual(self.restore(before).status_code, 200)
        row = self.manager_client.get("/api/op/daily-settlement/?date=2026-10-02").data["rows"][0]
        self.assertEqual(row["fixed_expense_total"], 7000)

    def test_submitted_expense_snapshot_is_not_rewritten_by_restore(self):
        with patch("core.views.timezone.now", return_value=datetime(2026, 10, 2, 20, tzinfo=ZoneInfo("Asia/Tokyo"))):
            submitted = self.cast_client.post("/api/cast/checkout/", {"room_cash_taken_amount": 0, "checklist_json": {}}, format="json")
        self.assertEqual(submitted.status_code, 201, submitted.data)
        self.update(amount=7000)
        changed = self.fixed.history.get(action="UPDATE")
        self.update(amount=9000)
        self.assertEqual(self.restore(changed).status_code, 200)
        row = self.manager_client.get("/api/op/daily-settlement/?date=2026-10-02").data["rows"][0]
        self.assertEqual(row["fixed_expense_total"], 5000)
