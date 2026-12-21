"""Store-scoped settlement grants. No implicit staff access on upgrade."""
from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import BasePermission, SAFE_METHODS

from .models import Store
from .services.business_datetime import business_date_for_datetime
from .store_access import get_user_store, operator_memberships

GRANTS = ("view", "confirm", "collect", "adjust", "pay", "correct")


def grants(user, store):
    if not store or not user.is_active:
        return []
    if user.is_superuser:
        return list(GRANTS)
    member = operator_memberships(user).filter(store=store).first()
    if not member:
        return []
    if member.role == "manager":
        return list(GRANTS)
    return member.settlement_permissions


def today(store):
    return business_date_for_datetime(timezone.now(), store.timezone)


def require_grant(request, key):
    if key not in grants(request.user, get_user_store(request)):
        raise PermissionDenied("この精算操作の権限がありません。")


class SettlementWriteLock:
    """Serialize permission changes and writes using the staff editor's store lock."""
    def dispatch(self, request, *args, **kwargs):
        if request.method in SAFE_METHODS:
            return super().dispatch(request, *args, **kwargs)
        with transaction.atomic():
            response = super().dispatch(request, *args, **kwargs)
            if response.status_code >= 400:
                transaction.set_rollback(True)
            return response


class SettlementAccess(BasePermission):
    def has_permission(self, request, view):
        store = get_user_store(request)
        if request.method not in SAFE_METHODS:
            Store.objects.select_for_update().get(pk=store.pk)
        if request.user.is_superuser:
            return True
        member = operator_memberships(request.user).filter(store=store).first()
        if not member:
            return False
        if member.role == "manager":
            return True
        action = getattr(view, "action", request.method)
        required = view.settlement_actions.get(action)
        allowed = member.settlement_permissions
        return "view" in allowed and required in allowed

    def has_object_permission(self, request, view, obj):
        if request.method in SAFE_METHODS or view.action == "office_payment":
            return True
        if (obj.date != today(get_user_store(request))
                or (view.action == "review" and obj.status != "SUBMITTED")
                or (view.action == "void" and obj.status != "OPEN")):
            require_grant(request, "correct")
        return True
