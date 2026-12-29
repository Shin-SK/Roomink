from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from core.models import Cast, Store, UserProfile


User = get_user_model()


class CastAccountProvisioningTest(TestCase):
    def setUp(self):
        self.store = Store.objects.create(name="アカウント発行テスト店")
        self.other_store = Store.objects.create(name="別店舗")
        self.manager = self.create_operator("account_manager", self.store, UserProfile.Role.MANAGER)
        self.staff = self.create_operator("account_staff", self.store, UserProfile.Role.STAFF)
        self.cast = Cast.objects.create(store=self.store, name="未発行キャスト")
        self.other_cast = Cast.objects.create(store=self.other_store, name="別店舗キャスト")

    def create_operator(self, username, store, role):
        user = User.objects.create_user(username=username, password="operator-pass")
        UserProfile.objects.create(user=user, store=store, role=role)
        return user

    def client_as(self, user):
        client = APIClient()
        client.force_authenticate(user)
        return client

    def test_retire_reissue_preserves_history_and_revokes_sessions(self):
        from django.contrib.admin.models import LogEntry
        from core.models import CastLoginInvitation, ShiftAssignment
        manager = self.client_as(self.manager)
        url = f"/api/casts/{self.cast.pk}/"
        issue = url + "provision-account/"
        remove = url + "remove-account/"
        body = {"username": "test_cast", "password": "temp-12345"}
        issued = manager.post(issue, body, format="json").data
        self.assertEqual(issued["account_status"], "pending")
        self.cast.refresh_from_db()
        user = self.cast.user
        shift = ShiftAssignment.objects.create(store=self.store, cast=self.cast, date="2026-12-27",
                                               start_time="10:00", end_time="15:00")
        old = APIClient()
        old.force_login(user)
        current = manager.get(url).data
        self.assertEqual(current["account_status"], "active")
        token = {"account_version": current["account_version"]}
        self.assertEqual(self.client_as(self.staff).post(remove, token).status_code, 403)
        other = self.create_operator("another", self.other_store, UserProfile.Role.MANAGER)
        self.assertEqual(self.client_as(other).post(remove, token).status_code, 404)
        self.assertEqual(manager.post(remove, {}).status_code, 400)
        removed = manager.post(remove, token).data
        self.assertEqual(removed["account_status"], "unregistered")
        self.assertEqual(removed["account_username"], "")
        user.refresh_from_db()
        self.assertFalse(user.is_active or user.has_usable_password())
        self.assertFalse(CastLoginInvitation.objects.filter(user=user).exists())
        self.assertEqual(manager.post(issue, body).status_code, 400)
        self.assertEqual(manager.post(remove, token).status_code, 400)
        body.update(account_version=removed["account_version"], username="new_cast", password="fresh-12345")
        new = manager.post(issue, body, format="json")
        self.assertEqual(new.data["account_status"], "pending")
        self.assertEqual(new.data["account_username"], "new_cast")
        self.assertEqual(manager.post(remove, token).status_code, 400)
        self.assertEqual(manager.post(issue, body, format="json").status_code, 400)
        self.assertNotIn("_auth_user_id", old.get("/api/auth/me/").wsgi_request.session)
        self.assertTrue(ShiftAssignment.objects.filter(pk=shift.pk, cast__user=user).exists())
        self.assertEqual(LogEntry.objects.filter(change_message__endswith="login.remove").count(), 1)
        client = APIClient()
        csrf = client.get("/api/auth/csrf/").data["csrf_token"]
        credentials = {k: body[k] for k in ("username", "password")}
        self.assertEqual(client.post("/api/auth/login/", credentials, format="json", HTTP_X_CSRFTOKEN=csrf).status_code, 200)

    def test_legacy_retry_cannot_overwrite_reissued_same_id(self):
        from django.contrib.admin.models import LogEntry
        from core.models import CastLoginInvitation
        manager = self.client_as(self.manager)
        url = f"/api/casts/{self.cast.pk}/"
        issue = url + "provision-account/"
        legacy = dict(username="same_cast", password="prior-temp-123")
        issued = manager.post(issue, legacy, format="json")
        self.assertEqual(issued.status_code, 200)
        stale = dict(legacy, account_version=issued.data["account_version"])
        removed = manager.post(url + "remove-account/", {"account_version": stale["account_version"]})
        self.assertEqual(removed.status_code, 200)
        self.assertEqual(manager.post(issue, legacy).status_code, 400)
        fresh = dict(legacy, password="new-temp-123", account_version=removed.data["account_version"])
        active = manager.post(issue, fresh, format="json")
        self.assertEqual(active.status_code, 200)
        for request in (legacy, stale, fresh, dict(legacy, account_version=None)):
            self.assertEqual(manager.post(issue, request, format="json").status_code, 400)
        self.cast.refresh_from_db()
        self.assertTrue(self.cast.user.check_password(fresh["password"]))
        self.assertEqual(CastLoginInvitation.objects.get(user=self.cast.user).secret, fresh["password"])
        self.assertEqual(LogEntry.objects.filter(change_message__contains="cast.login.").count(), 3)
        LogEntry.objects.all().delete()
        self.assertEqual(manager.post(issue, legacy).status_code, 400)
        valid = dict(legacy, password="reset-temp-123", account_version=active.data["account_version"])
        self.assertEqual(manager.post(issue, valid, format="json").status_code, 200)
        self.assertEqual(manager.post(issue, legacy).status_code, 400)

    def test_rollback_keeps_guard_after_first_login_and_without_audit_log(self):
        from importlib import import_module
        from django.apps import apps
        from django.contrib.admin.models import LogEntry
        from django.db import connection
        from core.models import CastLoginGuard, CastLoginInvitation

        manager = self.client_as(self.manager)
        url = f"/api/casts/{self.cast.pk}/"
        issue = url + "provision-account/"
        old = dict(username="rollback_cast", password="first-temp-123")
        issued = manager.post(issue, old, format="json")
        removed = manager.post(url + "remove-account/",
                               {"account_version": issued.data["account_version"]}, format="json")
        self.assertEqual(removed.status_code, 200)
        fresh = dict(old, password="second-temp-123", account_version=removed.data["account_version"])
        self.assertEqual(manager.post(issue, fresh, format="json").status_code, 200)
        self.cast.refresh_from_db()
        owner = APIClient()
        csrf = owner.get("/api/auth/csrf/").data["csrf_token"]
        login = owner.post("/api/auth/login/", {"username": old["username"], "password": fresh["password"]},
                           format="json", HTTP_X_CSRFTOKEN=csrf)
        self.assertEqual(login.status_code, 200)
        self.assertFalse(CastLoginInvitation.objects.filter(user=self.cast.user).exists())
        LogEntry.objects.filter(user=self.manager).delete()
        migration = import_module("core.migrations.0130_cast_login_guard")
        with self.assertRaisesRegex(RuntimeError, "Keep cast login guards"):
            migration.refuse_guard_loss(apps, connection.schema_editor())
        self.assertTrue(CastLoginGuard.objects.filter(cast=self.cast).exists())
        self.assertEqual(manager.post(issue, old, format="json").status_code, 400)
        self.cast.refresh_from_db()
        self.assertTrue(self.cast.user.check_password(fresh["password"]))
        self.assertFalse(self.cast.user.check_password(old["password"]))

    def test_inflight_self_change_cannot_replace_reissued_password(self):
        manager = self.client_as(self.manager)
        url = f"/api/casts/{self.cast.pk}/"
        issue = url + "provision-account/"
        credentials = dict(username="same_cast", password="prior-temp-123")
        issued = manager.post(issue, credentials)
        self.cast.refresh_from_db()
        # Authentication has completed, but this request has not yet saved.
        inflight = self.client_as(self.cast.user)
        removed = manager.post(url + "remove-account/", {"account_version": issued.data["account_version"]})
        fresh = dict(credentials, password="new-temp-123", account_version=removed.data["account_version"])
        self.assertEqual(manager.post(issue, fresh).status_code, 200)
        response = inflight.post("/api/auth/change-password/", {
            "current_password": credentials["password"],
            "new_password": "River8Moon!",
            "new_password_confirm": "River8Moon!",
        }, format="json")
        self.assertEqual(response.status_code, 403)
        self.cast.refresh_from_db()
        self.assertTrue(self.cast.user.check_password(fresh["password"]))

    def test_pending_invitation_deleted_and_shared_user_protected(self):
        from core.models import CastLoginInvitation, StoreMembership
        manager = self.client_as(self.manager)
        cast = manager.post("/api/casts/", {"name": "確認"}, format="json").data
        url = f"/api/casts/{cast['id']}/remove-account/"
        token = {"account_version": cast["account_version"]}
        membership = StoreMembership.objects.create(user_id=cast["user"], store=self.other_store, role="staff")
        self.assertEqual(manager.post(url, token).status_code, 400)
        membership.delete()
        self.assertTrue(CastLoginInvitation.objects.exists())
        self.assertEqual(manager.post(url, token).status_code, 200)
        self.assertFalse(CastLoginInvitation.objects.exists())

    def test_manager_can_issue_login_for_existing_cast(self):
        response = self.client_as(self.manager).post(
            f"/api/casts/{self.cast.pk}/provision-account/",
            {"username": "rs_cast_001", "password": "temporary-pass-123"},
            format="json",
        )

        self.assertEqual(response.status_code, 200, response.data)
        self.cast.refresh_from_db()
        self.assertIsNotNone(self.cast.user_id)
        self.assertEqual(self.cast.user.username, "rs_cast_001")
        self.assertTrue(self.cast.user.check_password("temporary-pass-123"))
        self.assertEqual(self.cast.user.profile.store, self.store)
        self.assertEqual(self.cast.user.profile.role, UserProfile.Role.CAST)
        self.assertTrue(response.data["account_enabled"])
        self.assertEqual(response.data["account_username"], "rs_cast_001")

    def test_create_and_copy_until_login_manager_only(self):
        from django.db import connection
        from core.models import CastLoginInvitation

        manager = self.client_as(self.manager)
        result = manager.post("/api/casts/", {"name": "新規"}, format="json")
        self.assertEqual(result.status_code, 201, result.data)
        cast = Cast.objects.get(pk=result.data["id"])
        url = f"/api/casts/{cast.pk}/login-invitation/"
        self.assertTrue(result.data["account_enabled"])
        first = manager.post(url, {}, format="json")
        self.assertIn("no-store", first["Cache-Control"])
        self.assertEqual(first.data, manager.post(url, {}, format="json").data)
        self.assertTrue(cast.user.check_password(first.data["password"]))
        self.assertNotIn(first.data["password"], str(manager.get("/api/casts/").data))
        with connection.cursor() as cursor:
            cursor.execute("SELECT secret FROM core_castlogininvitation")
            self.assertTrue(cursor.fetchone()[0].startswith("enc:v1:"))
        other = self.create_operator("other_manager", self.other_store, UserProfile.Role.MANAGER)
        for user, status in [(other, 404), (self.staff, 403), (cast.user, 403)]:
            self.assertEqual(self.client_as(user).post(url, {}, format="json").status_code, status)
        APIClient().force_login(cast.user)
        self.assertFalse(CastLoginInvitation.objects.exists())
        self.assertEqual(manager.post(url, {}, format="json").data, {})
        reset = {"username": cast.user.username, "password": "temporary-pass-123"}
        self.assertEqual(manager.post(f"/api/casts/{cast.pk}/provision-account/", reset, format="json").status_code, 200)
        self.assertEqual(manager.post(url, {}, format="json").data, reset)
        cast.user.set_password("changed-by-user")
        cast.user.save(update_fields=["password"])
        self.assertEqual(manager.post(url, {}, format="json").data, {})

    def test_manager_can_reset_existing_cast_temporary_password(self):
        cast_user = self.create_operator("existing_cast", self.store, UserProfile.Role.CAST)
        self.cast.user = cast_user
        self.cast.save(update_fields=["user"])

        response = self.client_as(self.manager).post(
            f"/api/casts/{self.cast.pk}/provision-account/",
            {"username": "existing_cast", "password": "new-temporary-pass-123"},
            format="json",
        )

        self.assertEqual(response.status_code, 200, response.data)
        cast_user.refresh_from_db()
        self.assertTrue(cast_user.check_password("new-temporary-pass-123"))

    def test_staff_cannot_issue_cast_account(self):
        response = self.client_as(self.staff).post(
            f"/api/casts/{self.cast.pk}/provision-account/",
            {"username": "blocked_cast", "password": "temporary-pass-123"},
            format="json",
        )

        self.assertEqual(response.status_code, 403, response.data)
        self.cast.refresh_from_db()
        self.assertIsNone(self.cast.user_id)

    def test_manager_cannot_issue_account_for_other_store_cast(self):
        response = self.client_as(self.manager).post(
            f"/api/casts/{self.other_cast.pk}/provision-account/",
            {"username": "other_store_cast", "password": "temporary-pass-123"},
            format="json",
        )

        self.assertEqual(response.status_code, 404, response.data)
        self.other_cast.refresh_from_db()
        self.assertIsNone(self.other_cast.user_id)

    def test_existing_account_username_cannot_be_silently_changed(self):
        cast_user = self.create_operator("fixed_cast_username", self.store, UserProfile.Role.CAST)
        self.cast.user = cast_user
        self.cast.save(update_fields=["user"])

        response = self.client_as(self.manager).post(
            f"/api/casts/{self.cast.pk}/provision-account/",
            {"username": "different_username", "password": "temporary-pass-123"},
            format="json",
        )

        self.assertEqual(response.status_code, 400, response.data)
        cast_user.refresh_from_db()
        self.assertEqual(cast_user.username, "fixed_cast_username")
