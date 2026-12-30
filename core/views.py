import csv
import hashlib
import io
import logging
import os
import re
import secrets
import uuid
from collections import defaultdict
from datetime import date as date_type, datetime, timedelta

from django.conf import settings
from django.contrib.auth import authenticate, get_user_model, login, logout, update_session_auth_hash
from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.validators import validate_email, validate_slug
from django.middleware.csrf import get_token
from zoneinfo import ZoneInfo
from django.shortcuts import get_object_or_404
from django.views.decorators.csrf import ensure_csrf_cookie
from django.db import IntegrityError, transaction
from django.db.models import Count, Max, ProtectedError, Q, Sum
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.utils.html import escape
from django.http import HttpResponse
from django.views.decorators.csrf import csrf_exempt
from rest_framework import parsers, viewsets, status
from rest_framework.authentication import SessionAuthentication
from rest_framework.decorators import action, api_view, authentication_classes, permission_classes, throttle_classes
from rest_framework.exceptions import MethodNotAllowed, PermissionDenied, ValidationError
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle, SimpleRateThrottle
from rest_framework.views import APIView
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema, extend_schema_view
from twilio.request_validator import RequestValidator
from twilio.twiml.voice_response import Dial, VoiceResponse
from .settlement_ledger import ledger, public_ledger, switch
from .settlement_access import SettlementAccess, SettlementWriteLock, grants, require_grant, today as settlement_today
from .store_access import (
    get_request_profile,
    get_user_store,
    is_operation_group_manager,
    operator_memberships,
)
from .membership_views import audit_membership, require_manager

from .models import (
    Area,
    StoreMembership, StoreInvitation,
    CallLog, CallLogReadReceipt, CallNote, Cast, CastAck, CastAdjustment, CastCheckoutExpenseSnapshot,
    CastUnavailableTime, CastCustomerMemo,
    CastDailyCheckout, CastExpense, CastExpenseTemplate, CastOfficeCashReceipt, RoomCashCount,
    CastExpenseTemplateHistory, CastNote, Course, Customer,
    CustomerMergeLog, DailySettlement, DailySettlementAuditEvent, Discount, Extension, Medium,
    LegacyCustomerHistory, LineNotificationLog, NominationFee, OperatorNotification,
    OperatorNotificationReadReceipt, Option, Order, OrderOption, PointLog,
    OrderServiceRecipientLinkLog, OrderAccountingCorrection,
    Room, ShiftAssignment, ShiftConfirmNotificationLog, ShiftRequest, SmsLog,
    SipProvisioningLink, SipReceptionDevice, SmsTemplate, Store, StorePhoneNumber,
    StoreSlugAlias, SystemAnnouncement, SystemAnnouncementReadReceipt, UserProfile,
    generate_line_link_code,
    generate_line_operations_link_code,
)
from .security import (
    apply_session_expiry,
    password_policy_for_user,
    validate_password_for_role,
)
from .permissions import (
    IsCtiOperator,
    IsManager,
    IsManagerOrStaff,
    IsManagerOrStaffReadOnlyManagerWrite,
    IsOperatorOrCastReadOnlyManagerWrite,
    IsPlatformAdmin,
    PastOrderManagerOnlyPermission,
)
from .serializers import (
    CallLogSerializer,
    CallNoteSerializer,
    CastAdjustmentSerializer,
    CastAdjustmentCastSerializer,
    CastCheckoutExpenseSnapshotSerializer,
    CastDailyCheckoutSerializer,
    CastExpenseSerializer,
    CastExpenseTemplateSerializer,
    CastExpenseRestoreSerializer,
    CastExpenseTemplateHistorySerializer,
    CastNoteSerializer,
    CastNoteCastSerializer,
    CastSerializer,
    AreaSerializer,
    CastAccountProvisionSerializer,
    CastUnavailableTimeSerializer,
    PointLogSerializer,
    CastShiftRequestBulkCreateSerializer,
    CastShiftRequestSerializer,
    CastTodayOrderSerializer,
    CourseSerializer,
    CustomerSerializer,
    DiscountSerializer,
    StaffSerializer,
    StaffCreateSerializer,
    StaffUpdateSerializer,
    ExtensionSerializer,
    ExtensionApplySerializer,
    MediumSerializer,
    NominationFeeSerializer,
    OpShiftRequestSerializer,
    OptionSerializer,
    OrderCreateSerializer,
    OrderSerializer,
    OrderUpdateSerializer,
    ServiceRecipientCustomerLinkSerializer,
    RoomSerializer,
    ScheduleResponseSerializer,
    ShiftAssignmentSerializer,
    ShiftConfirmNotificationLogSerializer,
    SmsLogSerializer,
    StorePhoneNumberSerializer,
    build_customer_label,
    build_schedule_data,
    build_room_schedule_data,
    validate_extension_duration_value,
)
from .utils.phone import normalize_phone

logger = logging.getLogger(__name__)
from .services.cast_user import (
    ensure_user_profile,
    provision_cast_account,
    update_or_create_cast_with_user,
)
from .services.customer_context import resolve_customer
from .services.legacy_history_import import legacy_record_counts
from .services.operator_notifications import send_public_booking_test_email
from .services.pricing import recalculate_order_total
from .services.compensation import CURRENT_PAY_VERSION, compensation_total
from .services.order_editing import require_current_order, order_edit_snapshot, record_order_edit
from .services.sales import (
    get_sales_summary, get_sales_csv,
    get_sales_dashboard, get_sales_dashboard_csv,
    get_sales_cast_detail,
    get_done_orders_for_business_range,
)
from .services.notify import (
    default_confirmation_preview as _default_sms_preview,
    render_template as _render_sms_template,
    notify_cast_order,
    notify_card_payment_confirmed,
    notify_card_payment_requested,
    notify_order_cancelled,
    notify_order_confirmed,
    notify_customer_account,
    sms_encoding_and_segments,
)
from .services.sms_billing import parse_usage_month, sms_usage_summary, usage_month_bounds
from .services.customer_invitation import (
    INVALID_INVITATION_MESSAGE,
    activate_customer_invitation,
    get_valid_invitation,
    serialize_invitation_status,
)
from .services.reservation_access import (
    customer_facing_cast_name,
    get_valid_order_guest_access,
    guest_reservation_state,
    mark_guest_access_opened,
    serialize_guest_reservation,
)
from .services.business_datetime import (
    BusinessDateTimeError,
    business_date_for_datetime,
    business_day_range,
    build_business_interval,
    format_business_time,
    format_extended_time,
    intervals_overlap,
    parse_extended_time,
)
from .services.order_availability import (
    build_available_order_slots,
    cast_has_order_conflict,
    cast_has_unavailable_time_conflict,
    find_covering_shift,
)
from .services.daily_settlement_lock import is_daily_settlement_locked
from .services.shift_end_alerts import evaluate_shift_end_alerts
from .services.public_booking import (
    PublicBookingError,
    confirm_public_booking,
    get_public_booking_slots,
    request_public_booking_verification,
    serialize_public_booking_options,
)


def document_object_api_view(cls):
    """手書きAPIViewを汎用JSON契約としてOpenAPIへ含める。"""
    for method_name in ("get", "post", "put", "patch", "delete"):
        method = cls.__dict__.get(method_name)
        if method is None:
            continue
        request_schema = None if method_name in ("get", "delete") else OpenApiTypes.OBJECT
        decorated = extend_schema(
            operation_id=f"{cls.__name__}_{method_name}".lower(),
            request=request_schema,
            responses=OpenApiTypes.OBJECT,
        )(method)
        setattr(cls, method_name, decorated)
    return cls


def _require_daily_settlement_open(store, business_date):
    """確定済み日を変える操作は、明示解除を要求する。"""
    if is_daily_settlement_locked(store, business_date):
        raise ValidationError(
            "この営業日は日締め済みです。変更するには先に日締めを解除してください。"
        )


# ──────────────────────────────────────
# Auth
# ──────────────────────────────────────

class _LoginIPThrottle(SimpleRateThrottle):
    """未認証ログインをIP単位で制限する。"""

    def get_ident(self, request):
        from .security import axes_client_ip_address
        return axes_client_ip_address(request) or super().get_ident(request)

    def get_cache_key(self, request, view):
        return self.cache_format % {
            "scope": self.scope,
            "ident": self.get_ident(request),
        }


class OperatorLoginThrottle(_LoginIPThrottle):
    scope = "auth_login"


class CustomerLoginThrottle(_LoginIPThrottle):
    scope = "customer_login"

@extend_schema(operation_id="auth_login", request=OpenApiTypes.OBJECT, responses=OpenApiTypes.OBJECT)
@api_view(["POST"])
@authentication_classes([])
@permission_classes([AllowAny])
@throttle_classes([OperatorLoginThrottle])
def auth_login(request):
    # DRF deliberately exempts API views from Django's outer CSRF middleware.
    # Login still creates an authenticated cookie, so enforce the standard
    # cookie/header CSRF handshake explicitly before checking credentials.
    SessionAuthentication().enforce_csrf(request)
    # 運営・キャスト用APIでは、見た目にかかわらずDjango usernameとして扱う。
    # 顧客の電話番号認証と正規化は customer_login に限定する。
    username = (request.data.get("username") or "").strip()
    password = request.data.get("password", "")
    user = authenticate(request._request, username=username, password=password)
    if user is None:
        return Response(
            {"detail": "ユーザー名またはパスワードが正しくありません"},
            status=status.HTTP_401_UNAUTHORIZED,
        )
    login(request, user)
    apply_session_expiry(request, user)
    return Response({
        "ok": True,
        "username": user.username,
        "csrf_token": get_token(request),
    })


@extend_schema(operation_id="auth_logout", request=None, responses=OpenApiTypes.OBJECT)
@api_view(["POST"])
def auth_logout(request):
    logout(request)
    return Response({"ok": True})


@extend_schema(operation_id="auth_change_password", request=OpenApiTypes.OBJECT, responses=OpenApiTypes.OBJECT)
@api_view(["POST"])
@transaction.atomic
def auth_change_password(request):
    current_password = request.data.get("current_password", "")
    new_password = request.data.get("new_password", "")
    new_password_confirm = request.data.get("new_password_confirm", "")

    # Serialize with account retirement/reissue, including requests authenticated
    # before the manager's change. Never write the stale session's user object.
    user = get_user_model().objects.select_for_update().filter(pk=request.user.pk, is_active=True).first()
    if user is None or user.password != request.user.password:
        return Response({"detail": "ログイン情報が変更されたため、保存できません。"},
                        status=status.HTTP_403_FORBIDDEN)
    if not user.check_password(current_password):
        return Response(
            {"current_password": ["現在のパスワードが正しくありません。"]},
            status=status.HTTP_400_BAD_REQUEST,
        )
    if new_password != new_password_confirm:
        return Response(
            {"new_password_confirm": ["新しいパスワードが一致しません。"]},
            status=status.HTTP_400_BAD_REQUEST,
        )
    if current_password == new_password:
        return Response(
            {"new_password": ["現在とは異なるパスワードを設定してください。"]},
            status=status.HTTP_400_BAD_REQUEST,
        )

    try:
        validate_password_for_role(new_password, user=user)
    except DjangoValidationError as exc:
        return Response(
            {"new_password": exc.messages},
            status=status.HTTP_400_BAD_REQUEST,
        )

    user.set_password(new_password)
    user.save(update_fields=["password"])
    # Keep only this browser signed in. Other sessions retain the old auth hash
    # and are rejected on their next authenticated request.
    update_session_auth_hash(request, user)
    apply_session_expiry(request, user)
    logger.info("Password changed: user_id=%s", request.user.pk)
    return Response({
        "ok": True,
        "detail": "パスワードを変更しました。ほかの端末からはログアウトされます。",
    })


@extend_schema(operation_id="auth_password_reset", request=OpenApiTypes.OBJECT, responses=OpenApiTypes.OBJECT)
@api_view(["POST"])
@authentication_classes([])
@permission_classes([AllowAny])
def auth_password_reset(request):
    """公開パスワード再設定は、本人確認手段を導入するまで利用不可。"""
    return Response(
        {"detail": "パスワード再設定は現在利用できません。管理者へお問い合わせください。"},
        status=status.HTTP_503_SERVICE_UNAVAILABLE,
    )


@extend_schema(operation_id="auth_me", request=None, responses=OpenApiTypes.OBJECT)
@api_view(["GET"])
@ensure_csrf_cookie
def auth_me(request):
    profile = get_request_profile(request)
    customer_profiles = list(
        Customer.objects.filter(user=request.user).select_related("store").order_by("id")
    )
    legacy_profile = getattr(request.user, "profile", None)
    if profile is None and not legacy_profile and not customer_profiles and not request.user.is_superuser:
        return Response(
            {"detail": "プロフィールが未作成です。管理者に連絡してください。"},
            status=status.HTTP_403_FORBIDDEN,
        )
    roles = []
    if request.user.is_superuser:
        roles.append("superuser")
    if profile:
        roles.append(profile.role)
    if customer_profiles:
        roles.append("customer")
    if request.user.is_superuser:
        store = get_user_store(request)
        primary_role = "superuser"
    else:
        store = profile.store if profile else (customer_profiles[0].store if customer_profiles else None)
        primary_role = profile.role if profile else ("customer" if customer_profiles else "unassigned")
    return Response({
        "id": request.user.id,
        "username": request.user.username,
        "display_name": request.user.first_name or request.user.username,
        "avatar_url": profile.avatar_url if profile else "",
        "store_id": store.id if store else None,
        "store_name": store.name if store else "",
        "role": primary_role,
        "settlement_permissions": grants(request.user, store) if primary_role in ("manager", "staff", "superuser") else [],
        "business_date": settlement_today(store) if store else None,
        "roles": roles,
        "is_superuser": request.user.is_superuser,
        "is_operation_group_manager": bool(
            store
            and store.operation_group_id
            and is_operation_group_manager(request.user, store.operation_group_id)
        ),
        "memberships": [
            {"store_id": member.store_id, "store_name": member.store.name, "role": member.role}
            for member in operator_memberships(request.user).order_by("store__name", "id")
        ],
        "password_policy": password_policy_for_user(request.user),
        "csrf_token": get_token(request),
    })


@extend_schema(operation_id="auth_profile_update", request=OpenApiTypes.OBJECT, responses=OpenApiTypes.OBJECT)
@api_view(["PATCH"])
def auth_profile_update(request):
    user = request.user
    access = get_request_profile(request)
    try:
        profile = UserProfile.objects.select_related("store").get(user=user)
    except UserProfile.DoesNotExist:
        return Response(
            {"detail": "プロフィールが未作成です。管理者に連絡してください。"},
            status=status.HTTP_403_FORBIDDEN,
        )
    if "display_name" in request.data:
        user.first_name = request.data["display_name"]
        user.save(update_fields=["first_name"])
    if "avatar_url" in request.data:
        raw_avatar = str(request.data["avatar_url"] or "").strip()
        if raw_avatar:
            from django.core.validators import URLValidator
            if len(raw_avatar) > 200:
                return Response(
                    {"avatar_url": ["画像URLは200文字以内で指定してください。"]},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            try:
                URLValidator(schemes=["http", "https"])(raw_avatar)
            except DjangoValidationError:
                return Response(
                    {"avatar_url": ["有効なURL（http/https）を指定してください。"]},
                    status=status.HTTP_400_BAD_REQUEST,
                )
        profile.avatar_url = raw_avatar
        profile.save(update_fields=["avatar_url"])
    store = access.store if access else profile.store
    return Response({
        "id": user.id,
        "username": user.username,
        "display_name": user.first_name or user.username,
        "avatar_url": profile.avatar_url,
        "store_id": store.id if store else None,
        "store_name": store.name if store else "",
        "role": access.role if access else profile.role,
    })


@extend_schema(operation_id="csrf_token", request=None, responses=OpenApiTypes.OBJECT)
@api_view(["GET"])
@authentication_classes([])
@permission_classes([AllowAny])
@ensure_csrf_cookie
def csrf_token_view(request):
    """CSRF cookieを発行するだけのエンドポイント（クロスオリジン用）"""
    return Response({"ok": True, "csrf_token": get_token(request)})


def _visible_system_announcements(user, request=None):
    now = timezone.now()
    queryset = SystemAnnouncement.objects.filter(
        is_active=True,
        published_at__lte=now,
    ).filter(
        Q(expires_at__isnull=True) | Q(expires_at__gt=now),
    )
    if user.is_superuser:
        return queryset.distinct()

    audiences = {SystemAnnouncement.Audience.ALL}
    store_ids = set()
    profile = get_request_profile(request) if request else getattr(user, "profile", None)
    if profile is not None:
        store_ids.add(profile.store_id)
        if profile.role in (UserProfile.Role.MANAGER, UserProfile.Role.STAFF):
            audiences.add(SystemAnnouncement.Audience.OPERATORS)
        if profile.role == UserProfile.Role.MANAGER:
            audiences.add(SystemAnnouncement.Audience.MANAGERS)
        elif profile.role == UserProfile.Role.STAFF:
            audiences.add(SystemAnnouncement.Audience.STAFF)
        elif profile.role == UserProfile.Role.CAST:
            audiences.add(SystemAnnouncement.Audience.CASTS)

    customer_store_ids = list(
        Customer.objects.filter(user=user).values_list("store_id", flat=True)
    )
    if customer_store_ids:
        audiences.add(SystemAnnouncement.Audience.CUSTOMERS)
        store_ids.update(customer_store_ids)

    queryset = queryset.filter(audience__in=audiences)
    if store_ids:
        queryset = queryset.filter(
            Q(target_stores__isnull=True) | Q(target_stores__id__in=store_ids),
        )
    else:
        queryset = queryset.filter(target_stores__isnull=True)
    return queryset.distinct()


@document_object_api_view
class SystemAnnouncementListView(APIView):
    """GET active notices; POST marks only notices visible to the current user as read."""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        announcements = list(_visible_system_announcements(request.user, request)[:50])
        announcement_ids = [item.id for item in announcements]
        read_ids = set(
            SystemAnnouncementReadReceipt.objects.filter(
                user=request.user,
                announcement_id__in=announcement_ids,
            ).values_list("announcement_id", flat=True)
        )
        return Response({
            "unread_count": sum(item.id not in read_ids for item in announcements),
            "announcements": [
                {
                    "id": item.id,
                    "title": item.title,
                    "body": item.body,
                    "kind": item.kind,
                    "kind_label": item.get_kind_display(),
                    "target_path": (
                        item.target_path
                        if item.target_path.startswith("/") and not item.target_path.startswith("//")
                        else ""
                    ),
                    "published_at": item.published_at.isoformat(),
                    "is_read": item.id in read_ids,
                }
                for item in announcements
            ],
        })

    def post(self, request):
        raw_ids = request.data.get("announcement_ids", [])
        mark_all = request.data.get("all") is True
        if not mark_all and not isinstance(raw_ids, list):
            return Response(
                {"detail": "announcement_idsは配列で指定してください。"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        queryset = _visible_system_announcements(request.user, request)
        if not mark_all:
            try:
                announcement_ids = {int(value) for value in raw_ids}
            except (TypeError, ValueError):
                return Response(
                    {"detail": "お知らせIDが正しくありません。"},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            queryset = queryset.filter(id__in=announcement_ids)

        SystemAnnouncementReadReceipt.objects.bulk_create(
            [
                SystemAnnouncementReadReceipt(
                    announcement_id=announcement_id,
                    user=request.user,
                )
                for announcement_id in queryset.values_list("id", flat=True)
            ],
            ignore_conflicts=True,
        )
        unread_count = (
            _visible_system_announcements(request.user, request)
            .exclude(read_receipts__user=request.user)
            .count()
        )
        return Response({"unread_count": unread_count})


# ──────────────────────────────────────
# Schedule
# ──────────────────────────────────────

@document_object_api_view
class ScheduleView(APIView):
    permission_classes = [IsAuthenticated, IsManagerOrStaff]

    def get(self, request):
        date_str = request.query_params.get("date")
        if not date_str:
            return Response(
                {"detail": "date パラメータは必須です（YYYY-MM-DD）"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            d = date_type.fromisoformat(date_str)
        except ValueError:
            return Response(
                {"detail": "date の形式が不正です（YYYY-MM-DD）"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        store = get_user_store(request)
        data = build_schedule_data(store, d)
        serializer = ScheduleResponseSerializer(data)
        return Response(serializer.data)


@document_object_api_view
class RoomScheduleView(APIView):
    permission_classes = [IsAuthenticated, IsManagerOrStaff]

    def get(self, request):
        date_str = request.query_params.get("date")
        if not date_str:
            return Response(
                {"detail": "date パラメータは必須です（YYYY-MM-DD）"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            d = date_type.fromisoformat(date_str)
        except ValueError:
            return Response(
                {"detail": "date の形式が不正です（YYYY-MM-DD）"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        store = get_user_store(request)
        data = build_room_schedule_data(store, d)
        return Response(data)


@document_object_api_view
class StoreBusinessDaySettingsView(APIView):
    """営業日切替とシフト申請時刻の設定。変更はマネージャーだけが行える。"""

    permission_classes = [IsAuthenticated, IsManagerOrStaffReadOnlyManagerWrite]

    @staticmethod
    def _payload(store):
        return {
            "business_day_boundary_hour": store.business_day_boundary_hour,
            "shift_request_start_hour": store.shift_request_start_hour,
        }

    def get(self, request):
        return Response(self._payload(get_user_store(request)))

    def patch(self, request):
        _require_manager(request)
        store = get_user_store(request)
        try:
            boundary_hour = int(
                request.data.get("business_day_boundary_hour", store.business_day_boundary_hour)
            )
        except (TypeError, ValueError):
            return Response({"detail": "切替時刻は0〜5の整数で指定してください。"}, status=400)
        if not 0 <= boundary_hour <= 5:
            return Response({"detail": "切替時刻は0〜5の範囲で指定してください。"}, status=400)
        try:
            shift_request_start_hour = int(
                request.data.get("shift_request_start_hour", store.shift_request_start_hour)
            )
        except (TypeError, ValueError):
            return Response({"detail": "シフト申請開始時刻は0〜23の整数で指定してください。"}, status=400)
        if not 0 <= shift_request_start_hour <= 23:
            return Response({"detail": "シフト申請開始時刻は0〜23の範囲で指定してください。"}, status=400)
        store.business_day_boundary_hour = boundary_hour
        store.shift_request_start_hour = shift_request_start_hour
        store.save(update_fields=["business_day_boundary_hour", "shift_request_start_hour"])
        return Response(self._payload(store))


# ──────────────────────────────────────
# Order CRUD + status actions
# ──────────────────────────────────────

class OrderViewSet(viewsets.ModelViewSet):
    permission_classes = [
        IsAuthenticated,
        IsManagerOrStaff,
        PastOrderManagerOnlyPermission,
    ]
    queryset = Order.objects.select_related(
        "store", "cast", "room", "customer", "service_recipient_customer", "course",
        "created_by", "updated_by", "cancelled_by", "guest_access",
    ).prefetch_related("options", "edit_logs__acted_by").order_by("start")

    filterset_fields = {
        "status": ["exact", "in"],
        "cast": ["exact"],
        "room": ["exact"],
        "customer": ["exact"],
        "start": ["date", "gte", "lte"],
        "end": ["gte", "lte"],
    }
    search_fields = [
        "memo", "customer__display_name", "customer__phone", "service_recipient_name",
        "service_recipient_customer__display_name", "service_recipient_customer__phone",
    ]
    ordering_fields = ["start", "end", "created_at", "updated_at"]
    ordering = ["start"]

    def get_queryset(self):
        store = get_user_store(self.request)
        return super().get_queryset().filter(store=store)

    def get_serializer_class(self):
        if self.action == "create":
            return OrderCreateSerializer
        if self.action in ("update", "partial_update"):
            return OrderUpdateSerializer
        return OrderSerializer

    def get_serializer_context(self):
        context = super().get_serializer_context()
        context["store"] = get_user_store(self.request)
        return context

    def perform_create(self, serializer):
        serializer.save(created_by=self.request.user, updated_by=self.request.user)

    @extend_schema(responses=OpenApiTypes.OBJECT)
    @action(detail=False, methods=["get"], url_path="reception-staffs")
    def reception_staffs(self, request):
        members = StoreMembership.objects.filter(
            store=get_user_store(request), is_active=True, user__is_active=True,
            role__in=("manager", "staff"),
        ).select_related("user").order_by("user__username")
        return Response({
            "current_user": request.user.pk,
            "staffs": [{"id": member.user_id, "name": member.user.get_full_name() or member.user.username}
                       for member in members],
        })

    def perform_update(self, serializer):
        serializer.save(updated_by=self.request.user)

    @staticmethod
    def _lock_order_for_mutation(order):
        """日締めと状態遷移を同じトランザクションで直列化する。"""
        store = Store.objects.select_for_update().get(pk=order.store_id)
        locked_order = Order.objects.select_for_update().get(pk=order.pk, store=store)
        _require_daily_settlement_open(
            store,
            business_date_for_datetime(locked_order.start, store.timezone),
        )
        return locked_order

    @staticmethod
    def _finalized_order_response(order):
        if order.status in (Order.Status.DONE, Order.Status.CANCELLED):
            return Response(
                {"detail": "会計完了またはキャンセル済みの予約は変更できません。"},
                status=status.HTTP_403_FORBIDDEN,
            )
        return None

    @extend_schema(request=OpenApiTypes.OBJECT, responses=OrderSerializer)
    @action(detail=True, methods=["post"], url_path="correct-accounting")
    def correct_accounting(self, request, pk=None):
        """完了状態を維持し、日締め前の予約内容と関連する退勤提出を訂正する。"""
        order = self.get_object()
        if not isinstance(request.data, dict):
            raise ValidationError("訂正内容を正しい形式で送信してください。")
        allowed = set(OrderUpdateSerializer.Meta.fields) - {"expected_updated_at"}
        if set(request.data) - allowed - {"reason", "expected_updated_at"}:
            raise ValidationError("変更できない予約項目が含まれています。")
        reason = request.data.get("reason")
        if not isinstance(reason, str) or not reason.strip() or len(reason) > 500:
            raise ValidationError("訂正理由を500文字以内で入力してください。")
        from django.utils.dateparse import parse_datetime
        try:
            expected = parse_datetime(str(request.data.get("expected_updated_at") or ""))
        except ValueError:
            expected = None
        if expected is None:
            raise ValidationError("予約を読み直してから訂正してください。")
        fields = (
            "cast_id", "course_id", "course_name", "course_price", "room_id", "medium_id",
            "nomination_fee_id", "nomination_fee_name", "nomination_fee_price", "options_price",
            "payment_method", "card_include_options", "timeline_status",
            "extension_id", "extension_name", "extension_duration", "extension_price",
            "discount_id", "discount_name", "discount_type_snapshot", "discount_value_snapshot",
            "discount_amount", "total_price",
        )
        def snapshot(item):
            # 自由記述の本文を訂正履歴へ複製せず、変更の有無を照合する。
            from hashlib import sha256
            return {
                **{field: getattr(item, field) for field in fields},
                "start": item.start.astimezone(ZoneInfo(item.store.timezone)).isoformat(),
                "end": item.end.astimezone(ZoneInfo(item.store.timezone)).isoformat(),
                "option_ids": sorted(item.options.values_list("id", flat=True)),
                "notes_digest": sha256(f"{item.memo}\0{item.service_recipient_name}".encode()).hexdigest(),
            }

        with transaction.atomic():
            order = self._lock_order_for_mutation(order)
            if order.status != Order.Status.DONE:
                raise ValidationError("完了済みの予約だけを訂正できます。")
            if order.updated_at != expected:
                return Response({"detail": "ほかの操作で予約が更新されています。読み直してから訂正してください。"}, status=409)
            before = snapshot(order)
            from .services.sales import payment_financial_summary
            serializer = OrderUpdateSerializer(
                order, data={key: value for key, value in request.data.items() if key in allowed or key == "expected_updated_at"}, partial=True,
                context={**self.get_serializer_context(), "allow_completed_addons": True},
            )
            serializer.is_valid(raise_exception=True)
            target_cast = serializer.validated_data.get("cast", order.cast)
            target_start = serializer.validated_data.get("start", order.start)
            groups = {
                (order.cast_id, business_date_for_datetime(order.start, order.store.timezone)): order.cast,
                (target_cast.pk, business_date_for_datetime(target_start, order.store.timezone)): target_cast,
            }
            def totals(cast, date, version):
                return {
                    **_compute_cast_done_sales(cast, date, pay_version=version),
                    **payment_financial_summary(order.store, get_done_orders_for_business_range(order.store, date, date).filter(cast=cast)),
                }
            checkouts = []
            for (cast_id, date), cast in sorted(groups.items()):
                checkout = CastDailyCheckout.objects.select_for_update().filter(store=order.store, cast_id=cast_id, date=date, cash_handover_recorded=True).first()
                if checkout:
                    previous = totals(cast, date, checkout.pay_calculation_version)
                    if checkout.total_sales != previous["total_sales"]:
                        raise ValidationError("退勤提出と現在の売上が一致しません。先に退勤内容を確認してください。")
                    checkouts.append((checkout, cast, date, previous))
            order = serializer.save(updated_by=request.user)
            after = snapshot(order)
            if before == after:
                raise ValidationError("変更する予約内容を入力してください。")
            for checkout, cast, date, previous in checkouts:
                current = totals(cast, date, checkout.pay_calculation_version)
                # 訂正差分だけ反映し、過去の報酬スナップショット・雑費・受渡現金を保つ。
                for field in previous:
                    value = getattr(checkout, field) + current[field] - previous[field]
                    if field != "net_sales_after_payment_fee" and value < 0:
                        raise ValidationError("退勤提出の売上と予約が一致しません。店舗管理者へ確認してください。")
                    setattr(checkout, field, value)
                if checkout.status != CastDailyCheckout.Status.RETURNED:
                    checkout.status = CastDailyCheckout.Status.SUBMITTED
                checkout.reviewed_at = None
                checkout.reviewed_by = None
                checkout.save(update_fields=[*previous, "status", "reviewed_at", "reviewed_by", "updated_at"])
            OrderAccountingCorrection.objects.create(
                order=order, checkout=checkouts[0][0] if checkouts else None, reason=reason.strip(),
                before=before, after=after, corrected_by=request.user,
            )
        return Response(OrderSerializer(order, context=self.get_serializer_context()).data)

    # --- status actions ---

    @extend_schema(request=ServiceRecipientCustomerLinkSerializer, responses=OrderSerializer)
    @action(detail=True, methods=["post"], url_path="link-service-recipient")
    def link_service_recipient(self, request, pk=None):
        """managerが確認した実利用者顧客を予約へ手動で紐付ける。"""
        profile = get_request_profile(request)
        if profile is None or profile.role != UserProfile.Role.MANAGER:
            return Response(
                {"detail": "実利用者アカウントを紐付けできるのはマネージャーのみです。"},
                status=status.HTTP_403_FORBIDDEN,
            )

        order = self.get_object()
        input_serializer = ServiceRecipientCustomerLinkSerializer(data=request.data)
        input_serializer.is_valid(raise_exception=True)
        customer_id = input_serializer.validated_data.get("customer_id")

        linked_customer = None
        if customer_id is not None:
            linked_customer = Customer.objects.filter(
                pk=customer_id,
                store=order.store,
            ).first()
            if linked_customer is None:
                return Response(
                    {"detail": "指定された顧客が同じ店舗に見つかりません。"},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        previous = order.service_recipient_customer
        if previous == linked_customer:
            return Response(OrderSerializer(order, context={"request": request}).data)

        with transaction.atomic():
            Store.objects.select_for_update().get(pk=order.store_id)
            locked_order = Order.objects.select_for_update().get(pk=order.pk)
            previous = locked_order.service_recipient_customer
            locked_order.service_recipient_customer = linked_customer
            locked_order.updated_by = request.user
            update_fields = ["service_recipient_customer", "updated_by", "updated_at"]
            if linked_customer and not locked_order.service_recipient_name:
                locked_order.service_recipient_name = linked_customer.display_name
                update_fields.append("service_recipient_name")
            locked_order.save(update_fields=update_fields)
            OrderServiceRecipientLinkLog.objects.create(
                store=locked_order.store,
                order=locked_order,
                previous_customer_id=previous.pk if previous else None,
                previous_customer_name=previous.display_name if previous else "",
                linked_customer_id=linked_customer.pk if linked_customer else None,
                linked_customer_name=linked_customer.display_name if linked_customer else "",
                executed_by=request.user,
            )

        return Response(OrderSerializer(locked_order, context={"request": request}).data)

    @action(detail=True, methods=["post"])
    def confirm(self, request, pk=None):
        order = self.get_object()
        with transaction.atomic():
            order = self._lock_order_for_mutation(order)
            if order.status != Order.Status.REQUESTED:
                return Response(
                    {"detail": f"ステータスが {order.get_status_display()} のため承認できません"},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if order.is_free_pending:
                raise ValidationError("担当セラピストを選択してから予約を確定してください。")
            order.status = Order.Status.CONFIRMED
            order.updated_by = request.user
            order.save(update_fields=["status", "updated_by", "updated_at"])
            web_card_waiting = (
                order.payment_method == Order.PaymentMethod.CARD
                and OperatorNotification.objects.filter(
                    order=order, kind=OperatorNotification.Kind.PUBLIC_BOOKING,
                ).exists()
            )
        # 外部通知（SMS/LINE）は Store/Order 行ロック解放後に実行する。
        notify_order_confirmed(order, created_by=request.user)
        if not web_card_waiting:
            notify_cast_order(order, created_by=request.user)
        return Response(OrderSerializer(order).data)

    @action(detail=True, methods=["post"], url_path="retry-booking-sms")
    def retry_booking_sms(self, request, pk=None):
        """失敗した受付/案内だけを再試行する。送信済み・送信中は再送しない。"""
        from .services.notify import notify_web_booking_received

        with transaction.atomic():
            order = self._lock_order_for_mutation(self.get_object())
            if order.status not in (Order.Status.REQUESTED, Order.Status.CONFIRMED):
                raise ValidationError("受付中または確定済みの予約だけが対象です。")
            if order.status == Order.Status.REQUESTED:
                if not OperatorNotification.objects.filter(order=order, kind=OperatorNotification.Kind.PUBLIC_BOOKING).exists():
                    raise ValidationError("Web予約の受付だけが対象です。")
                template_type = SmsLog.TemplateType.OTHER
                send = notify_web_booking_received
            elif order.payment_method == Order.PaymentMethod.CARD:
                template_type = (SmsLog.TemplateType.CARD_PAYMENT_CONFIRMED if order.card_payment_confirmed_at else SmsLog.TemplateType.CARD_PAYMENT_REQUEST)
                send = notify_card_payment_confirmed if order.card_payment_confirmed_at else notify_card_payment_requested
            else:
                template_type = SmsLog.TemplateType.RESERVATION_CONFIRMATION
                send = notify_order_confirmed
            logs = order.sms_logs.filter(template_type=template_type)
            if not logs.exists() or logs.filter(status__in=(SmsLog.Status.SENT, SmsLog.Status.DUMMY, SmsLog.Status.PENDING)).exists():
                raise ValidationError("失敗したSMSだけを再送できます。送信済みの場合は重複送信しません。")
            send(order, created_by=request.user)
        return Response(OrderSerializer(order, context={"request": request}).data)

    @action(detail=True, methods=["post"], url_path="send-card-payment-request")
    def send_card_payment_request(self, request, pk=None):
        """カード決済案内付きの予約ページSMSを安全に再送する。"""
        order = self.get_object()
        if order.payment_method != Order.PaymentMethod.CARD:
            return Response(
                {"detail": "カード決済の予約だけが対象です。"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if order.status in (Order.Status.REQUESTED, Order.Status.CANCELLED, Order.Status.DONE):
            return Response(
                {"detail": "確定済みの有効な予約だけが対象です。"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if order.card_payment_confirmed_at is not None:
            return Response(
                {"detail": "決済確認済みのため、仮予約SMSは再送できません。"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        notify_card_payment_requested(order, created_by=request.user)
        return Response(OrderSerializer(order, context={"request": request}).data)

    @action(detail=True, methods=["post"], url_path="confirm-card-payment")
    def confirm_card_payment(self, request, pk=None):
        """店舗による外部決済確認を記録し、予約確定の2通目を送る。"""
        order = self.get_object()
        if order.payment_method != Order.PaymentMethod.CARD:
            return Response(
                {"detail": "カード決済の予約だけが対象です。"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if order.status in (Order.Status.REQUESTED, Order.Status.CANCELLED, Order.Status.DONE):
            return Response(
                {"detail": "確定済みの有効な予約だけが対象です。"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if order.room_id is None:
            return Response(
                {"detail": "ルームを確定してから本予約にしてください。"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        with transaction.atomic():
            store = Store.objects.select_for_update().get(pk=order.store_id)
            locked_order = (
                Order.objects.select_for_update()
                .get(pk=order.pk, store=store)
            )
            if locked_order.status in (Order.Status.REQUESTED, Order.Status.CANCELLED, Order.Status.DONE):
                raise ValidationError("確定済みの有効な予約だけが対象です。")
            _require_daily_settlement_open(
                store,
                business_date_for_datetime(locked_order.start, store.timezone),
            )
            already_sent = locked_order.sms_logs.filter(
                template_type=SmsLog.TemplateType.CARD_PAYMENT_CONFIRMED,
                status__in=(SmsLog.Status.SENT, SmsLog.Status.DUMMY),
            ).exists()
            if already_sent:
                return Response(
                    {"detail": "決済確認後の予約確定SMSは送信済みです。"},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if locked_order.card_payment_confirmed_at is None:
                locked_order.card_payment_confirmed_at = timezone.now()
                locked_order.card_payment_confirmed_by = request.user
                locked_order.updated_by = request.user
                locked_order.save(update_fields=[
                    "card_payment_confirmed_at",
                    "card_payment_confirmed_by",
                    "updated_by",
                    "updated_at",
                ])
            notify_card_payment_confirmed(locked_order, created_by=request.user)
            notify_cast_order(locked_order, created_by=request.user)

        return Response(
            OrderSerializer(locked_order, context={"request": request}).data,
        )

    @extend_schema(responses=OpenApiTypes.OBJECT)
    @action(detail=True, methods=["get"], url_path="cancellation-checkout")
    def cancellation_checkout(self, request, pk=None):
        order = self.get_object()
        day = business_date_for_datetime(order.start, order.store.timezone)
        checkout = CastDailyCheckout.objects.filter(store=order.store, cast=order.cast, date=day).first()
        return Response({"checkout": ({
            "id": checkout.pk, "date": checkout.date.isoformat(), "cast_name": checkout.cast.name,
            "room_cash_taken_amount": checkout.room_cash_taken_amount,
            "office_cash_paid_amount": checkout.office_cash_paid_amount,
            "cash_returned_to_room_amount": checkout.cash_returned_to_room_amount,
            "expected_updated_at": checkout.updated_at.isoformat(),
            "can_correct": checkout.cash_handover_recorded and get_request_profile(request).role == "manager",
        } if checkout and checkout.cash_handover_recorded else None)})

    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        order = self.get_object()
        if not isinstance(request.data, dict):
            raise ValidationError("取消内容を正しい形式で送信してください。")
        with transaction.atomic():
            order = self._lock_order_for_mutation(order)
            if order.status == Order.Status.CANCELLED:
                return Response(
                    {"detail": f"ステータスが {order.get_status_display()} のためキャンセルできません"},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            completed = order.status == Order.Status.DONE
            checkout = None
            cancellation_before = {"status": "DONE"}
            if completed:
                from .services.order_editing import require_current_order
                require_current_order(order, request.data.get("expected_updated_at"), required=True)
                from .services.sales import payment_financial_summary
                day = business_date_for_datetime(order.start, order.store.timezone)
                def totals():
                    return {**_compute_cast_done_sales(
                                order.cast, day,
                                pay_version=checkout.pay_calculation_version if checkout else CURRENT_PAY_VERSION,
                            ),
                            **payment_financial_summary(order.store, get_done_orders_for_business_range(order.store, day, day).filter(cast=order.cast))}
                checkout = CastDailyCheckout.objects.select_for_update().filter(store=order.store, cast=order.cast, date=day, cash_handover_recorded=True).first()
                cash_review = request.data.get("checkout_cash_review")
                cash_correction = None
                if checkout and (cash_review is not None or checkout.room_cash_taken_amount or checkout.office_cash_paid_amount):
                    from .services.checkout_cash_correction import require_current_checkout, validate_cash_correction
                    if not isinstance(cash_review, dict) or cash_review.get("action") not in ("keep", "correct"):
                        raise ValidationError("精算済みです。その日の実際の受渡額を確認してから取り消してください。")
                    require_current_checkout(checkout, cash_review.get("expected_updated_at"))
                    if cash_review["action"] == "correct":
                        if get_request_profile(request).role != "manager":
                            raise PermissionDenied("実受渡額の訂正は店舗管理者のみ行えます。")
                        cash_correction = validate_cash_correction(cash_review)
                previous = totals()
                if checkout and checkout.total_sales != previous["total_sales"]:
                    raise ValidationError("退勤提出と現在の売上が一致しません。先に退勤内容を確認してください。")
            order.status = Order.Status.CANCELLED
            order.updated_by = request.user
            order.cancelled_by = request.user
            order.save(update_fields=["status", "updated_by", "cancelled_by", "updated_at"])
            if completed:
                if checkout:
                    current = totals()
                    for field in previous:
                        value = getattr(checkout, field) + current[field] - previous[field]
                        if field != "net_sales_after_payment_fee" and value < 0:
                            raise ValidationError("退勤提出と予約の集計が一致しません。店舗管理者へ確認してください。")
                        setattr(checkout, field, value)
                    if current["done_count"] == 0:
                        # 完了接客0件の日は固定雑費を免除する。原額は監査履歴に残す。
                        cancellation_before["checkout_fixed_expenses"] = list(
                            checkout.expense_snapshots.values("id", "amount")
                        )
                        checkout.expense_snapshots.update(amount=0)
                    if checkout.status != CastDailyCheckout.Status.RETURNED:
                        checkout.status = CastDailyCheckout.Status.SUBMITTED
                    checkout.reviewed_at = None
                    checkout.reviewed_by = None
                    checkout.save(update_fields=[*previous, "status", "reviewed_at", "reviewed_by", "updated_at"])
                    if cash_correction:
                        from .services.checkout_cash_correction import correct_cash_receipt
                        correct_cash_receipt(checkout, *cash_correction, request.user, order=order)
                OrderAccountingCorrection.objects.create(
                    order=order, checkout=checkout, corrected_by=request.user,
                    reason="終了後の予約取消", before=cancellation_before, after={"status": "CANCELLED"},
                )
        notify_order_cancelled(order, created_by=request.user)
        return Response(OrderSerializer(order, context=self.get_serializer_context()).data)

    @action(detail=True, methods=["post"])
    def done(self, request, pk=None):
        """旧画面は終了の再送と会計確定を区別できないため、終了だけを許可する。"""
        return self._advance_order(request, "finish", legacy=True)

    @extend_schema(request=OpenApiTypes.OBJECT, responses=OrderSerializer)
    @action(detail=True, methods=["post"])
    def advance(self, request, pk=None):
        """旧APIが操作の指定を無視して会計まで進めないよう、別URLにする。"""
        intent = request.data.get("action") if isinstance(request.data, dict) else None
        if intent not in ("finish", "finalize") or not request.data.get("expected_updated_at"):
            raise ValidationError("操作と予約の更新日時を指定してください。")
        return self._advance_order(request, intent)

    def _advance_order(self, request, intent, *, legacy=False):
        target = Order.Status.DONE if intent == "finalize" else Order.Status.PENDING_FINALIZE
        order = self.get_object()
        with transaction.atomic():
            order = self._lock_order_for_mutation(order)
            self.check_object_permissions(request, order)
            if not legacy:
                if order.status == target:
                    return Response(OrderSerializer(order, context=self.get_serializer_context()).data)
                require_current_order(order, request.data["expected_updated_at"], required=True)
            if (
                order.payment_method == Order.PaymentMethod.CARD
                and order.card_payment_confirmed_at is None
            ):
                return Response(
                    {"detail": "店舗でカード決済を確認し、本予約にしてから施術を進めてください。"},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if legacy and order.status == Order.Status.PENDING_FINALIZE:
                return Response(
                    {"detail": "施術は終了済みです。会計を確定するには画面を再読み込みし、金額と支払い方法を確認してください。"},
                    status=status.HTTP_409_CONFLICT,
                )
            if intent == "finish" and order.status in (Order.Status.CONFIRMED, Order.Status.IN_PROGRESS):
                order.status = Order.Status.PENDING_FINALIZE
            elif intent == "finalize" and order.status == Order.Status.PENDING_FINALIZE:
                if order.payment_method not in (
                    Order.PaymentMethod.CARD, Order.PaymentMethod.CASH, Order.PaymentMethod.PAYPAY,
                ):
                    return Response(
                        {"detail": "支払い方法（カード/現金/PayPay）を選択してから会計確定してください"},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                order.status = Order.Status.DONE
            else:
                return Response(
                    {"detail": f"ステータスが {order.get_status_display()} のため進められません"},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            order.updated_by = request.user
            order.save(update_fields=["status", "updated_by", "updated_at"])
        return Response(OrderSerializer(order, context=self.get_serializer_context()).data)

    @extend_schema(request=ExtensionApplySerializer, responses=OrderSerializer)
    @action(detail=True, methods=["post"])
    def apply_extension(self, request, pk=None):
        order = self.get_object()
        store = get_user_store(request)
        profile = get_request_profile(request)
        if profile is None or profile.role not in (
            UserProfile.Role.MANAGER,
            UserProfile.Role.STAFF,
        ):
            return Response(
                {"detail": "延長を設定できるのはマネージャーまたはスタッフのみです。"},
                status=status.HTTP_403_FORBIDDEN,
            )
        input_serializer = ExtensionApplySerializer(data=request.data)
        input_serializer.is_valid(raise_exception=True)
        extension_id = input_serializer.validated_data.get("extension_id")
        with transaction.atomic():
            order = self._lock_order_for_mutation(order)
            finalized_response = self._finalized_order_response(order)
            if finalized_response is not None:
                return finalized_response
            if extension_id is None:
                extension = None
            else:
                try:
                    extension = Extension.objects.get(
                        pk=extension_id,
                        store=store,
                        is_active=True,
                    )
                except Extension.DoesNotExist:
                    return Response(
                        {"detail": "有効な延長が見つかりません"},
                        status=status.HTTP_400_BAD_REQUEST,
                    )

            extension_duration = input_serializer.validated_data.get(
                "extension_duration",
                extension.duration if extension else 0,
            )
            extension_price = input_serializer.validated_data.get(
                "extension_price",
                extension.price if extension else 0,
            )
            validate_extension_duration_value(extension_duration)
            if extension is not None and extension_duration == 0:
                return Response(
                    {"extension_duration": ["延長時間は1分以上にしてください"]},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if extension_duration == 0 and extension_price:
                return Response(
                    {"extension_price": ["延長時間が0分の場合、料金は0円にしてください"]},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            duration = order.course.duration + extension_duration
            new_end = order.start + timedelta(minutes=duration)
            from .services.handover import operator_shift
            assignment = operator_shift(store, order.cast, order.start, new_end, request, order)
            if assignment is None and order.room_id is not None:
                return Response(
                    {"detail": "延長後の終了時刻がキャストのシフトを超えます"},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if cast_has_order_conflict(
                order.cast,
                order.start,
                new_end,
                exclude_order_id=order.pk,
            ):
                return Response(
                    {"detail": "延長後の時間にキャストの別予約があります"},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if cast_has_unavailable_time_conflict(order.cast, order.start, new_end):
                return Response(
                    {"detail": "延長後の時間はキャストの予約不可時間です"},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            target_room = assignment.room if assignment else None
            if target_room is not None and Order.objects.filter(
                room=target_room,
                status__in=Order.ACTIVE_STATUSES,
                start__lt=new_end,
                end__gt=order.start,
            ).exclude(pk=order.pk).exists():
                return Response(
                    {"detail": "延長後の時間はルームが使用中です"},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            order.extension = extension
            order.extension_name = (
                extension.name
                if extension and extension_duration == extension.duration
                else f"{extension_duration}分延長"
            ) if extension_duration else ""
            order.extension_duration = extension_duration
            order.extension_price = extension_price
            order.end = new_end
            order.room = target_room
            order.updated_by = request.user
            order.save(update_fields=[
                "extension", "extension_name", "extension_duration", "extension_price",
                "end", "room", "updated_by", "updated_at",
            ])
            recalculate_order_total(order)
        return Response(OrderSerializer(order).data)

    @action(detail=True, methods=["post"])
    def apply_nomination_fee(self, request, pk=None):
        order = self.get_object()
        store = get_user_store(request)
        nomination_fee_id = request.data.get("nomination_fee_id")

        with transaction.atomic():
            order = self._lock_order_for_mutation(order)
            finalized_response = self._finalized_order_response(order)
            if finalized_response is not None:
                return finalized_response
            if nomination_fee_id is None:
                order.nomination_fee = None
                order.nomination_fee_name = ""
                order.nomination_fee_price = 0
            else:
                try:
                    nf = NominationFee.objects.get(pk=nomination_fee_id, store=store)
                except NominationFee.DoesNotExist:
                    return Response({"detail": "指名料が見つかりません"}, status=status.HTTP_400_BAD_REQUEST)
                order.nomination_fee = nf
                order.nomination_fee_name = nf.name
                order.nomination_fee_price = nf.price

            order.updated_by = request.user
            order.save(update_fields=[
                "nomination_fee", "nomination_fee_name", "nomination_fee_price",
                "updated_by", "updated_at",
            ])
            recalculate_order_total(order)
        return Response(OrderSerializer(order).data)

    @action(detail=True, methods=["post"])
    def apply_discount(self, request, pk=None):
        order = self.get_object()
        store = get_user_store(request)
        discount_id = request.data.get("discount_id")
        if "discount_id" not in request.data:
            return Response({"detail": "割引を選択してください。解除する場合は「なし」を指定してください。"}, status=400)
        if discount_id is not None and (isinstance(discount_id, bool) or not str(discount_id).isascii() or not str(discount_id).isdigit()):
            return Response({"detail": "割引を一覧から選択してください"}, status=400)

        with transaction.atomic():
            order = self._lock_order_for_mutation(order)
            finalized_response = self._finalized_order_response(order)
            if finalized_response is not None:
                return finalized_response
            if discount_id is None:
                order.discount = None
                order.discount_name = ""
                order.discount_type_snapshot = ""
                order.discount_value_snapshot = 0
                order.discount_amount = 0
            else:
                try:
                    dc = Discount.objects.get(pk=discount_id, store=store, is_active=True)
                except Discount.DoesNotExist:
                    return Response({"detail": "割引が見つかりません"}, status=status.HTTP_400_BAD_REQUEST)
                order.discount = dc
                order.discount_name = dc.name
                order.discount_type_snapshot = dc.discount_type
                order.discount_value_snapshot = dc.value

            order.updated_by = request.user
            order.save(update_fields=[
                "discount", "discount_name", "discount_type_snapshot", "discount_value_snapshot",
                "updated_by", "updated_at",
            ])
            recalculate_order_total(order)
        return Response(OrderSerializer(order).data)

    @action(detail=True, methods=["post"], url_path="manual-guidance")
    @transaction.atomic
    def manual_guidance(self, request, pk=None):
        from .services.reservation_access import build_order_guest_url

        Store.objects.select_for_update().get(pk=get_user_store(request).pk)
        order = self.get_object()
        if order.status in (Order.Status.REQUESTED, Order.Status.CANCELLED, Order.Status.DONE):
            return Response({"detail": "確定済みの有効な予約だけが対象です。"}, status=400)
        existing = getattr(order, "guest_access", None)
        if existing is not None and existing.invalidated_at is not None:
            return Response({"detail": "この予約の案内リンクは無効です。店舗管理者へご確認ください。"}, status=400)
        url = build_order_guest_url(order)
        if not url:
            return Response({"detail": "予約案内URLが設定されていません"}, status=400)
        access = order.guest_access
        visible = serialize_guest_reservation(access)
        local_start = timezone.localtime(order.start, ZoneInfo(order.store.timezone or "Asia/Tokyo"))
        when = local_start.strftime("%Y/%m/%d %H:%M")
        customer_lines = [f"【{order.store.name}】{visible['state_label']}", f"日時：{when}",
                          f"セラピスト：{visible['cast_name']}", f"コース：{order.course_name}",
                          f"指名：{order.nomination_fee_name or '指名なし'}",
                          f"割引：{order.discount_name or 'なし'}（{order.discount_amount:,}円）",
                          f"お支払い方法：{order.get_payment_method_display()}", f"合計：{order.total_price:,}円"]
        options = "、".join(order.options.values_list("name", flat=True)) or "なし"
        customer_lines.extend([f"オプション：{options}（{order.options_price:,}円）",
                               f"延長：{order.extension_duration}分（{order.extension_price:,}円）"])
        if order.payment_method == Order.PaymentMethod.CARD:
            customer_lines.extend([f"カード請求額（手数料込み）：{visible['payment_amount']:,}円",
                                   f"別途現金でのお支払い：{visible['cash_due_on_site']:,}円"])
        for key, label in (("room_name", "ルーム"), ("room_address", "住所"), ("room_map_url", "地図"), ("room_notice", "ご案内"), ("confirmation_notice", "注意事項")):
            if visible[key]:
                customer_lines.append(f"{label}：{visible[key]}")
        customer_lines.extend([visible["message"], f"最新の予約内容はこちら：{url}"])
        therapist_lines = ["予約のご案内です。", f"日時：{when}", f"コース：{order.course_name}",
                           f"ルーム：{order.room.name if order.room else '未定'}", f"オプション：{options}",
                           f"延長：{order.extension_duration}分", "詳細はRoominkでご確認ください。"]
        response = Response({"customer": "\n".join(customer_lines), "therapist": "\n".join(therapist_lines)})
        response["Cache-Control"] = "no-store"
        return response

    @action(detail=True, methods=["post"])
    def apply_medium(self, request, pk=None):
        order = self.get_object()
        store = get_user_store(request)
        medium_id = request.data.get("medium_id")

        with transaction.atomic():
            order = self._lock_order_for_mutation(order)
            finalized_response = self._finalized_order_response(order)
            if finalized_response is not None:
                return finalized_response
            if medium_id is None:
                order.medium = None
                order.medium_name = ""
            else:
                try:
                    med = Medium.objects.get(pk=medium_id, store=store)
                except Medium.DoesNotExist:
                    return Response({"detail": "媒体が見つかりません"}, status=status.HTTP_400_BAD_REQUEST)
                order.medium = med
                order.medium_name = med.name

            order.updated_by = request.user
            order.save(update_fields=["medium", "medium_name", "updated_by", "updated_at"])
        return Response(OrderSerializer(order).data)


# ──────────────────────────────────────
# Cast Today / ACK
# ──────────────────────────────────────

def _serialize_cast_today_order(order, cast, business_date, *, is_unconfirmed):
    is_unconfirmed = is_unconfirmed and order.status != Order.Status.DONE
    option_rows = [
        {"id": option.id, "name": option.name, "price": option.price}
        for option in order.options.all()
    ]
    reservation_name = (
        order.service_recipient_name
        or order.customer.display_name
        or "予約名未設定"
    )
    return {
        "id": order.id,
        "start": order.start,
        "end": order.end,
        "start_time_extended": format_business_time(
            order.start,
            business_date,
            cast.store.timezone,
        ),
        "end_time_extended": format_business_time(
            order.end,
            business_date,
            cast.store.timezone,
        ),
        "status": order.status,
        "customer_reservation_state": guest_reservation_state(order),
        "room_id": order.room_id,
        "room_name": order.room.name if order.room_id else "",
        "is_room_pending": order.room_id is None,
        "customer_label": build_customer_label(order.customer),
        "reservation_name": reservation_name,
        "service_recipient_name": order.service_recipient_name,
        "course_name": order.course_name,
        "course_price": order.course_price,
        "option_ids": [row["id"] for row in option_rows],
        "options_payment_locked": _cast_options_payment_locked(order),
        "updated_at": order.updated_at,
        "options": option_rows,
        "options_price": order.options_price,
        "nomination_fee_name": order.nomination_fee_name,
        "nomination_fee_price": order.nomination_fee_price,
        "total_price": order.total_price,
        "payment_method": order.payment_method,
        "payment_method_label": order.get_payment_method_display(),
        "memo": order.memo,
        "is_unconfirmed": is_unconfirmed,
    }


def _cast_options_payment_locked(order):
    return (
        order.payment_method == Order.PaymentMethod.CARD
        and order.card_include_options
        and order.card_payment_confirmed_at is not None
    )


def _get_cast_owned_order(request, pk):
    cast = getattr(request.user, "cast_profile", None)
    if cast is None:
        return None, None, Response(
            {"detail": "このユーザーにキャストが紐づいていません"},
            status=status.HTTP_403_FORBIDDEN,
        )
    order = (
        Order.objects
        .select_related("room", "customer", "course")
        .prefetch_related("options")
        .filter(pk=pk)
        .first()
    )
    if order is None:
        return cast, None, Response(
            {"detail": "予約が見つかりません"},
            status=status.HTTP_404_NOT_FOUND,
        )
    if order.cast_id != cast.id:
        return cast, order, Response(
            {"detail": "この予約は別のキャストに割り当てられています"},
            status=status.HTTP_403_FORBIDDEN,
        )
    return cast, order, None


def _lock_cast_order_for_mutation(order, cast):
    """キャスト画面の更新も、運営画面と同じ日締め・状態遷移境界に入れる。"""
    store = Store.objects.select_for_update().get(pk=cast.store_id)
    locked_order = Order.objects.select_for_update().get(
        pk=order.pk,
        store=store,
        cast=cast,
    )
    _require_daily_settlement_open(
        store,
        business_date_for_datetime(locked_order.start, store.timezone),
    )
    return locked_order


def _cast_order_response(order, cast):
    order_business_date = business_date_for_datetime(
        order.start,
        cast.store.timezone,
    )
    is_unconfirmed = not CastAck.objects.filter(
        order=order,
        acked_at__isnull=False,
    ).exists()
    data = _serialize_cast_today_order(
        order,
        cast,
        order_business_date,
        is_unconfirmed=is_unconfirmed,
    )
    return Response(CastTodayOrderSerializer(data).data)

@document_object_api_view
class CastTodayView(APIView):
    """GET /api/cast/today/?date=YYYY-MM-DD — キャスト本人の営業日別予約一覧。日付省略時は現在営業日。"""

    def get(self, request):
        cast = getattr(request.user, "cast_profile", None)
        if cast is None:
            return Response(
                {"detail": "このユーザーにキャストが紐づいていません"},
                status=status.HTTP_403_FORBIDDEN,
            )

        date_str = request.query_params.get("date")
        if date_str:
            try:
                d = date_type.fromisoformat(date_str)
            except ValueError:
                return Response(
                    {"detail": "date の形式が不正です（YYYY-MM-DD）"},
                    status=status.HTTP_400_BAD_REQUEST,
                )
        else:
            d = business_date_for_datetime(timezone.now(), cast.store.timezone)

        range_start, range_end = business_day_range(d, cast.store.timezone)
        excluded_statuses = [Order.Status.CANCELLED]
        if request.query_params.get("include_completed") != "1":
            excluded_statuses.append(Order.Status.DONE)
        orders = (
            Order.objects
            .filter(store=cast.store, cast=cast, start__gte=range_start, start__lt=range_end)
            .exclude(status__in=excluded_statuses)
            .select_related("room", "customer", "course")
            .prefetch_related("options")
            .order_by("start")
        )

        acked_ids = set(
            CastAck.objects
            .filter(order__in=orders, acked_at__isnull=False)
            .values_list("order_id", flat=True)
        )

        # シフト情報
        shift = (
            ShiftAssignment.objects
            .filter(cast=cast, date=d)
            .select_related("room")
            .first()
        )

        data = []
        for o in orders:
            data.append(_serialize_cast_today_order(
                o,
                cast,
                d,
                is_unconfirmed=o.id not in acked_ids,
            ))

        serializer = CastTodayOrderSerializer(data, many=True)

        return Response({
            "cast_name": cast.name,
            "avatar_url": cast.avatar_url,
            "date": d.isoformat(),
            "current_business_date": business_date_for_datetime(timezone.now(), cast.store.timezone).isoformat(),
            "is_locked": is_daily_settlement_locked(cast.store, d),
            "shift": {
                "date": shift.date.isoformat() if shift else None,
                "start_time": str(shift.start_time)[:5] if shift else None,
                "start_time_extended": (
                    format_extended_time(shift.start_time, shift.start_day_offset)
                    if shift else None
                ),
                "end_time": str(shift.end_time)[:5] if shift else None,
                "end_time_extended": (
                    format_extended_time(shift.end_time, shift.end_day_offset)
                    if shift else None
                ),
                "room_name": shift.room.name if shift and shift.room_id else None,
                "room_address": shift.room.address if shift and shift.room_id else "",
                "room_map_url": shift.room.map_url if shift and shift.room_id else "",
            } if shift else None,
            "total_orders": len(data),
            "unconfirmed_count": sum(1 for o in data if o["is_unconfirmed"]),
            "orders": serializer.data,
            "available_options": [
                {"id": option.id, "name": option.name, "price": option.price}
                for option in Option.objects.filter(store=cast.store).order_by("id")
            ],
            "line_enabled": cast.store.cast_line_active,
            "line_linked": cast.store.cast_line_active and cast.line_user_id is not None,
            "line_link_code": cast.line_link_code if cast.store.cast_line_active else "",
            "line_add_friend_url": cast.store.line_add_friend_url if cast.store.cast_line_active else "",
        })


CAST_CUSTOMER_VISIBLE_STATUSES = (
    Order.Status.CONFIRMED,
    Order.Status.IN_PROGRESS,
    Order.Status.PENDING_FINALIZE,
    Order.Status.DONE,
)


def _cast_customer_orders(cast, customer, *, completed_only=True):
    return (
        Order.objects
        .filter(
            cast=cast, store=cast.store,
            status__in=(Order.Status.DONE,) if completed_only else CAST_CUSTOMER_VISIBLE_STATUSES,
        )
        .filter(
            Q(service_recipient_customer=customer)
            | Q(service_recipient_customer__isnull=True, customer=customer)
        )
        .order_by("-start", "-id")
    )


@document_object_api_view
class CastCustomerListView(APIView):
    """本人の確定済み担当予約・完了履歴に紐づく顧客だけを表示する。"""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        cast = getattr(request.user, "cast_profile", None)
        if cast is None:
            return Response(
                {"detail": "このユーザーにキャストが紐づいていません"},
                status=status.HTTP_403_FORBIDDEN,
            )

        history = defaultdict(lambda: {
            "visit_count": 0,
            "last_visit_at": None,
            "nomination_labels": set(),
            "next_booking_at": None,
        })
        orders = (
            Order.objects
            .filter(cast=cast, store=cast.store, status__in=CAST_CUSTOMER_VISIBLE_STATUSES)
            .select_related("customer", "service_recipient_customer")
            .order_by("-start", "-id")
        )
        for order in orders:
            customer = order.service_recipient_customer or order.customer
            if customer is None or customer.store_id != cast.store_id:
                continue
            row = history[customer.id]
            if order.status != Order.Status.DONE:
                if row["next_booking_at"] is None or order.start < row["next_booking_at"]:
                    row["next_booking_at"] = order.start
                continue
            row["visit_count"] += 1
            if row["last_visit_at"] is None:
                row["last_visit_at"] = order.start
            if order.nomination_fee_name:
                row["nomination_labels"].add(order.nomination_fee_name)

        customer_ids = list(history)
        customers = {
            customer.id: customer
            for customer in Customer.objects.filter(id__in=customer_ids, store=cast.store)
        }
        memos = {
            memo.customer_id: memo.memo
            for memo in CastCustomerMemo.objects.filter(
                cast=cast,
                customer_id__in=customer_ids,
            )
        }
        query = request.query_params.get("q", "").strip().lower()
        items = []
        for customer_id, row in history.items():
            customer = customers.get(customer_id)
            if customer is None:
                continue
            display_name = customer.display_name or "名前未登録"
            if query and query not in display_name.lower():
                continue
            items.append({
                "id": customer.id,
                "display_name": display_name,
                "visit_count": row["visit_count"],
                "last_visit_at": row["last_visit_at"],
                "next_booking_at": row["next_booking_at"],
                "nomination_labels": sorted(row["nomination_labels"]),
                "memo": memos.get(customer.id, ""),
            })
        items.sort(key=lambda item: item["last_visit_at"] or item["next_booking_at"], reverse=True)
        return Response({"customers": items})


@document_object_api_view
class CastCustomerDetailView(APIView):
    permission_classes = [IsAuthenticated]

    def _get_context(self, request, customer_id):
        cast = getattr(request.user, "cast_profile", None)
        if cast is None:
            return None, None, Response(
                {"detail": "このユーザーにキャストが紐づいていません"},
                status=status.HTTP_403_FORBIDDEN,
            )
        customer = Customer.objects.filter(pk=customer_id, store=cast.store).first()
        if customer is None or not _cast_customer_orders(cast, customer, completed_only=False).exists():
            return cast, None, Response(
                {"detail": "顧客情報が見つかりません"},
                status=status.HTTP_404_NOT_FOUND,
            )
        return cast, customer, None

    def get(self, request, customer_id):
        cast, customer, error = self._get_context(request, customer_id)
        if error:
            return error
        memo = CastCustomerMemo.objects.filter(cast=cast, customer=customer).first()
        history = [{
            "id": order.id,
            "start": order.start,
            "course_name": order.course_name,
            "nomination_label": order.nomination_fee_name,
        } for order in _cast_customer_orders(cast, customer)]
        return Response({
            "id": customer.id,
            "display_name": customer.display_name or "名前未登録",
            "memo": memo.memo if memo else "",
            "history": history,
        })

    def patch(self, request, customer_id):
        cast, customer, error = self._get_context(request, customer_id)
        if error:
            return error
        memo_text = request.data.get("memo", "")
        if not isinstance(memo_text, str):
            return Response(
                {"detail": "顧客メモを文字列で指定してください。"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        memo_text = memo_text.strip()
        if len(memo_text) > 2000:
            return Response(
                {"detail": "顧客メモは2000文字以内で入力してください。"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        memo, _ = CastCustomerMemo.objects.update_or_create(
            cast=cast,
            customer=customer,
            defaults={"memo": memo_text},
        )
        return Response({"memo": memo.memo, "updated_at": memo.updated_at})


@document_object_api_view
class CastScheduleView(APIView):
    """キャスト本人の週間勤務・予約と、同店舗の匿名化した部屋使用時間。"""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        cast = getattr(request.user, "cast_profile", None)
        if cast is None:
            return Response(
                {"detail": "このユーザーにキャストが紐づいていません"},
                status=status.HTTP_403_FORBIDDEN,
            )

        selected = request.query_params.get("date")
        if selected:
            try:
                selected_date = date_type.fromisoformat(selected)
            except ValueError:
                return Response(
                    {"detail": "date の形式が不正です（YYYY-MM-DD）"},
                    status=status.HTTP_400_BAD_REQUEST,
                )
        else:
            selected_date = business_date_for_datetime(timezone.now(), cast.store.timezone)

        requested_week_start = request.query_params.get("week_start")
        if requested_week_start:
            try:
                week_start = date_type.fromisoformat(requested_week_start)
            except ValueError:
                return Response(
                    {"detail": "week_start の形式が不正です（YYYY-MM-DD）"},
                    status=status.HTTP_400_BAD_REQUEST,
                )
        else:
            week_start = selected_date
        week_end = week_start + timedelta(days=7)
        if not week_start <= selected_date < week_end:
            return Response(
                {"detail": "選択日を表示中の7日間に含めてください"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        range_start, _ = business_day_range(week_start, cast.store.timezone)
        range_end, _ = business_day_range(week_end, cast.store.timezone)

        own_shifts = list(
            ShiftAssignment.objects.filter(
                cast=cast,
                date__gte=week_start,
                date__lt=week_end,
                is_absent=False,
            ).select_related("room").order_by("date", "start_day_offset", "start_time", "id")
        )
        weekly_orders = list(
            Order.objects.filter(
                cast=cast,
                start__gte=range_start,
                start__lt=range_end,
            ).exclude(status=Order.Status.CANCELLED)
            .select_related("room")
            .order_by("start", "id")
        )
        orders_by_date = defaultdict(list)
        for order in weekly_orders:
            day = business_date_for_datetime(order.start, cast.store.timezone)
            orders_by_date[day].append(order)

        shifts_by_date = defaultdict(list)
        for shift in own_shifts:
            shifts_by_date[shift.date].append({
                "start": format_extended_time(shift.start_time, shift.start_day_offset),
                "end": format_extended_time(shift.end_time, shift.end_day_offset),
                "room_name": shift.room.name if shift.room_id else "未定",
                "room_address": shift.room.address if shift.room_id else "",
                "room_map_url": shift.room.map_url if shift.room_id else "",
            })

        def serialize_day_orders(day):
            return [{
                "id": order.id,
                "start": format_business_time(order.start, day, cast.store.timezone),
                "end": format_business_time(order.end, day, cast.store.timezone),
                "room_name": order.room.name if order.room_id else "未定",
                "course_name": order.course_name,
                "status": order.status,
            } for order in orders_by_date[day]]

        days = []
        for offset in range(7):
            day = week_start + timedelta(days=offset)
            days.append({
                "date": day.isoformat(),
                "shifts": shifts_by_date[day],
                "order_count": len(orders_by_date[day]),
                "orders": serialize_day_orders(day),
            })

        day_orders = next(day["orders"] for day in days if day["date"] == selected_date.isoformat())

        # 部屋一覧には他キャスト名・顧客名・予約詳細を載せない。
        occupied_by_room = defaultdict(list)
        room_shifts = ShiftAssignment.objects.filter(
            store=cast.store,
            date=selected_date,
            is_absent=False,
        )
        for shift in room_shifts:
            occupied_by_room[shift.room_id].append((
                (shift.start_time.hour + 24 * shift.start_day_offset) * 60 + shift.start_time.minute,
                (shift.end_time.hour + 24 * shift.end_day_offset) * 60 + shift.end_time.minute,
            ))

        day_start, day_end = business_day_range(selected_date, cast.store.timezone)
        room_orders = Order.objects.filter(
            store=cast.store,
            room__isnull=False,
            start__gte=day_start,
            start__lt=day_end,
            status__in=(*Order.ACTIVE_STATUSES, Order.Status.DONE),
        ).only("room_id", "start", "end")
        for order in room_orders:
            start = format_business_time(order.start, selected_date, cast.store.timezone)
            end = format_business_time(order.end, selected_date, cast.store.timezone)
            occupied_by_room[order.room_id].append((
                int(start[:2]) * 60 + int(start[3:]),
                int(end[:2]) * 60 + int(end[3:]),
            ))

        def time_label(minutes):
            return f"{minutes // 60:02d}:{minutes % 60:02d}"

        rooms = []
        for room in Room.objects.filter(store=cast.store).order_by("sort_order", "id"):
            merged = []
            for start, end in sorted(occupied_by_room[room.id]):
                if merged and start <= merged[-1][1]:
                    merged[-1][1] = max(merged[-1][1], end)
                else:
                    merged.append([start, end])
            rooms.append({
                "name": room.name,
                "occupied": [
                    {"start": time_label(start), "end": time_label(end)}
                    for start, end in merged
                ],
            })

        return Response({
            "selected_date": selected_date.isoformat(),
            "week_start": week_start.isoformat(),
            "days": days,
            "orders": day_orders,
            "rooms": rooms,
        })


def _compute_cast_done_sales(cast, d, *, pay_version=CURRENT_PAY_VERSION):
    """指定キャスト・指定日のDONE注文を集計し、売上/給与見込みを返す（CastTodaySalesView/CastCheckoutViewで共用）"""
    done_orders = get_done_orders_for_business_range(cast.store, d, d).filter(cast=cast)

    return _sales_for_orders(cast, list(done_orders), pay_version)


def _sales_for_orders(cast, done_orders, pay_version):
    done_count = len(done_orders)
    total_sales = sum(o.total_price for o in done_orders)
    course_sales = sum(o.course_price for o in done_orders)
    options_sales = sum(o.options_price for o in done_orders)

    estimated_pay = compensation_total(
        cast, course_sales, options_sales,
        sum(o.nomination_fee_price for o in done_orders),
        sum(o.extension_price for o in done_orders), version=pay_version,
    )

    return {
        "done_count": done_count,
        "total_sales": total_sales,
        "estimated_pay": estimated_pay,
        "course_sales": course_sales,
        "options_sales": options_sales,
    }


def _settlement_forecasts(store, day, cast=None):
    """Reservation estimates only. Never feed checkout snapshots or the ledger."""
    from .services.sales import cash_received_total

    start, end = business_day_range(day, store.timezone)
    orders = Order.objects.filter(
        store=store, cast__store=store, cast__is_booking_queue=False, start__gte=start, start__lt=end,
        status__in=[Order.Status.CONFIRMED, Order.Status.IN_PROGRESS,
                    Order.Status.PENDING_FINALIZE, Order.Status.DONE],
    ).select_related("cast__store", "store").order_by("cast_id", "start", "id")
    if cast is not None:
        orders = orders.filter(cast=cast)
    grouped = {}
    for order in orders:
        grouped.setdefault(order.cast_id, []).append(order)

    from .services.settlement_batch import SettlementBatch
    batch = SettlementBatch(store, day, grouped.keys())
    result = []
    for items in grouped.values():
        person = items[0].cast
        sales = _sales_for_orders(person, items, CURRENT_PAY_VERSION)
        expenses = batch.expenses(person.pk, len(items))
        pay = sales["estimated_pay"] - expenses["expense_total"]
        pending = sum(order.payment_method == Order.PaymentMethod.UNSET for order in items)
        cash = cash_received_total(items)
        result.append({
            "cast_id": person.pk, "cast_name": person.name, "count": len(items),
            "sales": sales["total_sales"], "pay": pay, "pending": pending,
            "cash": None if pending else cash,
            "deposit": None if pending else max(0, cash - pay),
            "take_home": None if pending else min(cash, max(0, pay)),
            "shortfall": None if pending else min(0, cash - pay),
        })
    return result


def _checkout_sales_items(cast, d):
    """キャスト本人が退勤時に確認する、当日の完了済み売上の簡潔な一覧。"""
    orders = (
        get_done_orders_for_business_range(cast.store, d, d)
        .filter(cast=cast)
        .select_related("room")
        .prefetch_related("options")
        .order_by("start", "id")
    )
    return [
        {
            "id": order.id,
            "start_time": format_business_time(order.start, d, cast.store.timezone),
            "room_name": order.room.name if order.room_id else "",
            "course_name": order.course_name,
            "option_names": [option.name for option in order.options.all()],
            "total_price": order.total_price,
            "payment_method_label": order.get_payment_method_display(),
        }
        for order in orders
    ]


def _compute_payment_summary(store, cast, d):
    """指定キャスト・指定営業日の顧客決済額と店舗側参考手数料を返す。"""
    from .services.sales import payment_financial_summary

    done_orders = get_done_orders_for_business_range(store, d, d).filter(cast=cast)
    return payment_financial_summary(store, done_orders)


def _cast_expense_totals(cast, d, done_count):
    """退勤画面と日給一覧で同じ雑費を使う。提出済み固定雑費は当時の値を維持。"""
    checkout = CastDailyCheckout.objects.filter(cast=cast, date=d).first()
    if checkout and checkout.cash_handover_recorded and checkout.status != CastDailyCheckout.Status.RETURNED:
        fixed_expense_total = sum(
            checkout.expense_snapshots.values_list("amount", flat=True)
        )
    else:
        fixed_expense_total = sum(
            CastExpenseTemplate.objects.filter(cast=cast, is_active=True)
            .values_list("amount", flat=True)
        ) if done_count else 0
    daily_expense_total = sum(
        exp.amount * (done_count if exp.per_order else 1)
        for exp in CastExpense.objects.filter(store=cast.store, cast=cast, date=d)
    )
    if checkout and checkout.cash_handover_recorded and checkout.status != CastDailyCheckout.Status.RETURNED and checkout.daily_expense_total is not None:
        daily_expense_total = checkout.daily_expense_total
    return {
        "fixed_expense_total": fixed_expense_total,
        "daily_expense_total": daily_expense_total,
        "expense_total": fixed_expense_total + daily_expense_total,
    }


def _allocation_amounts(gross_pay, net_sales_after_fee, expenses):
    compensation = gross_pay - expenses["expense_total"]
    return {
        **expenses,
        "compensation": compensation,
        "store_allocation": net_sales_after_fee - compensation,
    }


def _checkout_compensation(checkout):
    """退勤提出に固定された売上・雑費から、当日の報酬を算出する。"""
    return (checkout.estimated_pay
            - sum(item.amount for item in checkout.expense_snapshots.all())
            - (checkout.daily_expense_total or 0))


def _cast_carryover_before(cast, d):
    """指定日の開始時点でキャストがまだ持ち帰れる金額。"""
    checkouts = (
        CastDailyCheckout.objects.filter(cast=cast, date__lt=d, cash_handover_recorded=True)
        .exclude(status=CastDailyCheckout.Status.RETURNED)
        .prefetch_related("expense_snapshots")
        .order_by("date", "id")
    )
    return sum(
        _checkout_compensation(item)
        - item.room_cash_taken_amount
        - item.office_cash_paid_amount
        for item in checkouts
    )


def _checkout_settlement(checkout):
    opening = _cast_carryover_before(checkout.cast, checkout.date)
    compensation = _checkout_compensation(checkout)
    return {
        "carryover_opening_amount": opening,
        "compensation_amount": compensation,
        "room_cash_taken_amount": checkout.room_cash_taken_amount,
        "office_cash_paid_amount": checkout.office_cash_paid_amount,
        "cash_returned_to_room_amount": checkout.cash_returned_to_room_amount,
        "carryover_closing_amount": (
            opening + compensation - checkout.room_cash_taken_amount - checkout.office_cash_paid_amount
        ),
    }


def _cast_office_receipt_history(cast):
    """キャスト本人に見せる、事務所受取の消さない履歴。"""
    return [
        {
            "id": receipt.id,
            "received_on": receipt.received_on.isoformat(),
            "amount": receipt.amount,
        }
        for receipt in CastOfficeCashReceipt.objects.filter(cast=cast).order_by("-received_on", "-id")
    ]


def _suggest_checkout_room(cast, d):
    room_id = (
        get_done_orders_for_business_range(cast.store, d, d)
        .filter(cast=cast, room__isnull=False)
        .order_by("start", "id")
        .values_list("room_id", flat=True)
        .first()
    )
    if room_id:
        return Room.objects.filter(id=room_id, store=cast.store).first()
    shift = ShiftAssignment.objects.filter(cast=cast, date=d, room__isnull=False).select_related("room").first()
    return shift.room if shift else None


def _room_cash_summary(store, d):
    from .services.room_cash import room_cash_summary
    return room_cash_summary(store, d)


@document_object_api_view
@method_decorator(transaction.atomic, name="dispatch")
class CastRoomCashView(APIView):
    """本人の当日担当ルームのみ。管理者向け情報を明示DTOで除外する。"""
    permission_classes = [IsAuthenticated]

    def _context(self, request):
        from .services.room_cash import cast_room_cash_ids
        profile = get_request_profile(request)
        cast = getattr(request.user, "cast_profile", None)
        if profile is None or profile.role != UserProfile.Role.CAST or cast is None or profile.store_id != cast.store_id:
            raise PermissionDenied("この操作は所属店舗のセラピスト本人だけ利用できます")
        source = request.data if request.method == "POST" else request.query_params
        allowed_keys = {"date", "room", "actual_cash_amount", "memo", "expected_revision", "request_id"} if request.method == "POST" else {"date", "room"}
        if not hasattr(source, "keys") or set(source.keys()) - allowed_keys:
            raise ValidationError({"detail": "指定できない項目が含まれています"})
        today = business_date_for_datetime(timezone.now(), cast.store.timezone)
        try:
            target = date_type.fromisoformat(source["date"]) if source.get("date") else today
        except (ValueError, TypeError):
            raise ValidationError({"detail": "日付の形式が不正です"})
        if target != today:
            raise ValidationError({"detail": "本日の担当ルームだけ確認できます"})
        Store.objects.select_for_update().get(pk=cast.store_id)
        allowed_ids = cast_room_cash_ids(cast, today)
        room_id = None
        if source.get("room") is not None:
            value = source.get("room")
            try:
                if isinstance(value, bool) or not isinstance(value, (int, str)) or (isinstance(value, str) and not value.isdecimal()):
                    raise ValueError
                room_id = int(value)
            except (TypeError, ValueError):
                raise ValidationError({"detail": "ルームの形式が不正です"})
            if room_id not in allowed_ids:
                raise PermissionDenied("本日担当しているルームだけ利用できます")
        return cast, today, allowed_ids, room_id

    def get(self, request):
        from .services.room_cash import cast_room_cash_summary
        cast, today, allowed_ids, room_id = self._context(request)
        return Response(cast_room_cash_summary(cast, today, allowed_ids, room_id))

    def post(self, request):
        from .services.room_cash import cast_room_cash_summary, save_room_cash_checkpoint
        cast, today, allowed_ids, room_id = self._context(request)
        if room_id is None:
            raise ValidationError({"detail": "確認したルームを選択してください"})
        save_room_cash_checkpoint(cast.store, today, request.data, request.user, allowed_room_ids=allowed_ids)
        return Response(cast_room_cash_summary(cast, today, allowed_ids, room_id))


@document_object_api_view
class CastTodaySalesView(APIView):
    """GET /api/cast/today-sales/ — キャスト本人の本日の売上/給与見込み（DONEのみ）"""

    def get(self, request):
        cast = getattr(request.user, "cast_profile", None)
        if cast is None:
            return Response(
                {"detail": "このユーザーにキャストが紐づいていません"},
                status=status.HTTP_403_FORBIDDEN,
            )

        today = business_date_for_datetime(timezone.now(), cast.store.timezone)
        return Response(_compute_cast_done_sales(cast, today))


@document_object_api_view
@method_decorator(transaction.atomic, name="dispatch")
class CastCheckoutView(APIView):
    """
    GET /api/cast/checkout/?date=YYYY-MM-DD — 対象営業日の精算見込みと既存提出内容を返す
    POST /api/cast/checkout/ — 対象営業日の精算提出。打刻とは独立し、差戻し後は再提出可。

    Phase 3-A: 給与確定ではなく、退勤提出時点の見込みスナップショット + manager確認の土台。
    """

    def get(self, request):
        from .services.cast_checkout_dates import checkout_context
        from .services.checkout_registration import unrecorded_prior_dates
        cast, today, current_day, pending, locked = checkout_context(request)
        existing = CastDailyCheckout.objects.filter(cast=cast, date=today).select_related("reviewed_by").prefetch_related("expense_snapshots").first()
        from .services.settlement_policy import uses_deferred_settlement
        deferred = uses_deferred_settlement(cast.store, today, existing)
        pay_version = existing.pay_calculation_version if existing and existing.cash_handover_recorded and existing.status != CastDailyCheckout.Status.RETURNED else CURRENT_PAY_VERSION
        sales = _compute_cast_done_sales(cast, today, pay_version=pay_version)
        fee = _compute_payment_summary(cast.store, cast, today)
        expenses = _cast_expense_totals(cast, today, sales["done_count"])
        allocation = _allocation_amounts(
            sales["estimated_pay"], fee["net_sales_after_payment_fee"], expenses,
        )

        if existing and existing.cash_handover_recorded and existing.status != CastDailyCheckout.Status.RETURNED:
            fixed_items = existing.expense_snapshots.all()
        else:
            fixed_items = CastExpenseTemplate.objects.filter(cast=cast, is_active=True).order_by("id")
        template_data = [
            {"id": item.id, "name": item.name,
             "amount": item.amount if (sales["done_count"] or (existing and existing.cash_handover_recorded and existing.status != CastDailyCheckout.Status.RETURNED)) else 0,
             "memo": item.memo}
            for item in fixed_items
        ]

        from .services.sales import cash_received_total
        from .accounting_views import latest_unpaid
        result = {
            "date": today.isoformat(),
            "forecasts": (forecasts := [] if current_day in locked else _settlement_forecasts(cast.store, current_day, cast)),
            "ledger": ledger(cast.store, current_day, [], forecasts, cast),
            "settlement_mode": "DEFERRED" if deferred else "LEGACY",
            "confirmed_unpaid": latest_unpaid(cast, today) if deferred else None,
            "current_business_date": current_day.isoformat(),
            "pending_dates": [day.isoformat() for day in pending],
            "is_locked": today in locked,
            **sales,
            "cash_sales_total": cash_received_total(
                get_done_orders_for_business_range(cast.store, today, today).filter(cast=cast)
            ),
            "sales_items": _checkout_sales_items(cast, today),
            **fee,
            **allocation,
            "carryover_opening_amount": None if deferred else _cast_carryover_before(cast, today),
            "unrecorded_prior_dates": [] if deferred else [day.isoformat() for day in unrecorded_prior_dates(cast, today)],
            "receipt_history": _cast_office_receipt_history(cast),
            "expense_templates": template_data,
            "checkout": CastDailyCheckoutSerializer(existing).data if existing else None,
            "can_submit": today not in locked and (existing is None or existing.status == CastDailyCheckout.Status.RETURNED),
        }
        if deferred:
            from .services.settlement_policy import checklist_financial_reference
            result.update(checklist_financial_reference(cast, today))
        return Response(result)

    def post(self, request):
        from .services.cast_checkout_dates import checkout_context
        cast, today, _, _, _ = checkout_context(request)
        Store.objects.select_for_update().get(pk=cast.store_id)
        _require_daily_settlement_open(cast.store, today)
        existing = CastDailyCheckout.objects.select_for_update().filter(cast=cast, date=today).first()
        from .services.settlement_policy import uses_deferred_settlement
        deferred = uses_deferred_settlement(cast.store, today, existing)
        if deferred and any(key in request.data for key in ("room_cash_taken_amount", "actual_take_home_amount")):
            return Response({"detail": "後日経理確認方式では金額を送信しないでください。画面を更新してください。"}, status=400)
        if existing is not None and existing.status != CastDailyCheckout.Status.RETURNED:
            return Response(
                {"detail": "本日はすでに退勤提出済みです"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            room_cash_taken_amount = int(
                request.data.get("room_cash_taken_amount", request.data.get("actual_take_home_amount", 0)) or 0
            )
        except (TypeError, ValueError):
            return Response(
                {"detail": "ルームから持ち帰った現金の形式が不正です"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if room_cash_taken_amount < 0:
            return Response(
                {"detail": "ルームから持ち帰った現金は0以上で入力してください"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        checklist_json = request.data.get("checklist_json", {})
        if not isinstance(checklist_json, dict):
            return Response(
                {"detail": "checklist_json の形式が不正です"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        cast_memo = request.data.get("cast_memo", "") or ""

        if deferred:
            # A voluntary checklist is not a financial submission. In particular,
            # never freeze expenses, rates, sales or create a cash/envelope record.
            instance = existing or CastDailyCheckout(store=cast.store, cast=cast, date=today,
                                                     cash_handover_recorded=False)
            instance.checklist_json = checklist_json
            instance.cast_memo = cast_memo
            instance.registration_source = "CAST"
            instance.registered_by = request.user
            instance.status = CastDailyCheckout.Status.SUBMITTED
            instance.submitted_at = timezone.now()
            instance.reviewed_at = instance.reviewed_by = None
            instance.save()
            return Response(CastDailyCheckoutSerializer(instance).data, status=status.HTTP_201_CREATED)

        sales = _compute_cast_done_sales(cast, today)
        fee = _compute_payment_summary(cast.store, cast, today)
        templates = list(CastExpenseTemplate.objects.filter(cast=cast, is_active=True).order_by("id"))
        expenses = _cast_expense_totals(cast, today, sales["done_count"])
        allocation = _allocation_amounts(
            sales["estimated_pay"], fee["net_sales_after_payment_fee"], expenses,
        )
        available_amount = (_cast_carryover_before(cast, today) + allocation["compensation"]
                            - (existing.office_cash_paid_amount if existing else 0))
        if room_cash_taken_amount > max(0, available_amount):
            return Response(
                {"detail": "受取可能額を超える金額は入力できません"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        with transaction.atomic():
            if existing is not None:
                instance = existing
                instance.expense_snapshots.all().delete()
            else:
                instance = CastDailyCheckout(store=cast.store, cast=cast, date=today)

            instance.done_count = sales["done_count"]
            instance.total_sales = sales["total_sales"]
            instance.estimated_pay = sales["estimated_pay"]
            instance.pay_calculation_version = CURRENT_PAY_VERSION
            instance.course_sales = sales["course_sales"]
            instance.options_sales = sales["options_sales"]
            instance.daily_expense_total = expenses["daily_expense_total"]
            instance.customer_payment_surcharge = fee["customer_payment_surcharge"]
            instance.customer_payment_total = fee["customer_payment_total"]
            instance.payment_fee_estimate = fee["payment_fee_estimate"]
            instance.net_sales_after_payment_fee = fee["net_sales_after_payment_fee"]
            instance.room = _suggest_checkout_room(cast, today)
            instance.room_cash_taken_amount = room_cash_taken_amount
            instance.cash_handover_recorded = not deferred
            # 既存の出力/APIを壊さないため、旧フィールドにも同じ値を保存する。
            instance.actual_take_home_amount = room_cash_taken_amount
            # Re-submission does not undo recorded office payments or cash returns.
            if existing is None:
                instance.office_cash_paid_amount = 0
                instance.cash_returned_to_room_amount = 0
            instance.checklist_json = checklist_json
            instance.cast_memo = cast_memo
            instance.registration_source = "CAST"
            instance.registered_by = request.user
            instance.status = CastDailyCheckout.Status.SUBMITTED
            instance.submitted_at = timezone.now()
            instance._cash_recorded_by_id = request.user.pk
            instance.save()

            CastCheckoutExpenseSnapshot.objects.bulk_create([
                CastCheckoutExpenseSnapshot(
                    checkout=instance, template=t, name=t.name,
                    amount=t.amount if sales["done_count"] else 0, memo=t.memo,
                )
                for t in templates
            ])
            from .services.envelope_receipts import capture
            capture(instance)
        instance.refresh_from_db()
        return Response(
            CastDailyCheckoutSerializer(instance).data,
            status=status.HTTP_201_CREATED,
        )


def _serialize_shift_for_confirm(shift):
    if shift is None:
        return None
    return {
        "id": shift.id,
        "date": shift.date.isoformat(),
        "start_time": str(shift.start_time)[:5],
        "start_time_extended": format_extended_time(shift.start_time, shift.start_day_offset),
        "end_time": str(shift.end_time)[:5],
        "end_time_extended": format_extended_time(
            shift.end_time,
            shift.end_day_offset,
        ),
        "room_name": shift.room.name if shift.room_id else None,
        "room_address": shift.room.address if shift.room_id else "",
        "room_map_url": shift.room.map_url if shift.room_id else "",
        "confirmed_at": shift.confirmed_at,
    }


@document_object_api_view
class CastShiftConfirmView(APIView):
    """
    GET /api/cast/shift-confirm/ — 本日 or 直近未来のShiftAssignmentと出勤確認状況を返す
    POST /api/cast/shift-confirm/ — 出勤確認する（{"shift_id": <id>}）

    Phase 3-B-1: 出勤確認の状態保存 + 表示のみ。通知・リマインド・出勤打刻（clocked_in_at）とは無関係。
    """

    def _find_target_shift(self, cast):
        today = business_date_for_datetime(timezone.now(), cast.store.timezone)
        return (
            ShiftAssignment.objects
            .filter(cast=cast, date__gte=today)
            .select_related("room")
            .order_by("date", "start_day_offset", "start_time")
            .first()
        )

    def get(self, request):
        cast = getattr(request.user, "cast_profile", None)
        if cast is None:
            return Response(
                {"detail": "このユーザーにキャストが紐づいていません"},
                status=status.HTTP_403_FORBIDDEN,
            )

        shift = self._find_target_shift(cast)
        today = business_date_for_datetime(timezone.now(), cast.store.timezone)
        return Response({
            "shift": _serialize_shift_for_confirm(shift),
            "is_today": bool(shift and shift.date == today),
        })

    def post(self, request):
        cast = getattr(request.user, "cast_profile", None)
        if cast is None:
            return Response(
                {"detail": "このユーザーにキャストが紐づいていません"},
                status=status.HTTP_403_FORBIDDEN,
            )

        shift_id = request.data.get("shift_id")
        shift = ShiftAssignment.objects.select_related("room").filter(pk=shift_id, cast=cast).first()
        if shift is None:
            return Response(
                {"detail": "対象のシフトが見つかりません"},
                status=status.HTTP_404_NOT_FOUND,
            )

        if shift.confirmed_at is None:
            shift.confirmed_at = timezone.now()
            shift.save(update_fields=["confirmed_at"])

        today = business_date_for_datetime(timezone.now(), cast.store.timezone)
        return Response({
            "shift": _serialize_shift_for_confirm(shift),
            "is_today": shift.date == today,
        })


@document_object_api_view
class CastAckView(APIView):
    """POST /api/cast/orders/{id}/ack/ — キャストが予約を確認"""

    def post(self, request, pk):
        cast, order, error_response = _get_cast_owned_order(request, pk)
        if error_response is not None:
            return error_response

        from django.utils import timezone
        ack, _ = CastAck.objects.get_or_create(order=order)
        ack.acked_at = timezone.now()
        ack.save(update_fields=["acked_at"])

        return _cast_order_response(order, cast)


@document_object_api_view
class CastOrderOptionsView(APIView):
    """POST /api/cast/orders/{id}/options/ — キャスト本人が担当予約のオプションを更新。"""

    def post(self, request, pk):
        cast, order, error_response = _get_cast_owned_order(request, pk)
        if error_response is not None:
            return error_response

        option_ids = request.data.get("option_ids")
        if not isinstance(option_ids, list) or any(
            not isinstance(option_id, int) for option_id in option_ids
        ):
            return Response(
                {"detail": "オプションを正しく選択してください"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        unique_ids = list(dict.fromkeys(option_ids))
        options = list(Option.objects.filter(store=cast.store, pk__in=unique_ids))
        if len(options) != len(unique_ids):
            return Response(
                {"detail": "選択できないオプションが含まれています"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        with transaction.atomic():
            order = _lock_cast_order_for_mutation(order, cast)
            if order.status == Order.Status.CANCELLED:
                raise ValidationError("キャンセル済みの予約は変更できません")
            if _cast_options_payment_locked(order):
                return Response(
                    {"detail": "カード決済確認済みのため、店舗へオプション変更を依頼してください"},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            require_current_order(order, request.data.get("expected_updated_at"), required=True)
            before = order_edit_snapshot(order)
            completed = order.status == Order.Status.DONE
            checkout = None
            if completed:
                day = business_date_for_datetime(order.start, cast.store.timezone)
                checkout = CastDailyCheckout.objects.select_for_update().filter(
                    store=cast.store, cast=cast, date=day, cash_handover_recorded=True,
                ).first()
                if checkout:
                    previous = _cast_option_correction_totals(cast, day, checkout)
                    if checkout.total_sales != previous["total_sales"]:
                        raise ValidationError("退勤提出と現在の売上が一致しません。店舗へ確認してください。")
            OrderOption.objects.filter(order=order).delete()
            for option in options:
                OrderOption.objects.create(order=order, option=option)
            order.options_price = sum(option.price for option in options)
            order.updated_by = request.user
            order.save(update_fields=["options_price", "updated_by", "updated_at"])
            recalculate_order_total(order)

            record_order_edit(order, before, request.user, "cast")
            if completed:
                after = order_edit_snapshot(order)
                if after != before:
                    if checkout:
                        current = _cast_option_correction_totals(cast, day, checkout)
                        for field in previous:
                            value = getattr(checkout, field) + current[field] - previous[field]
                            if field != "net_sales_after_payment_fee" and value < 0:
                                raise ValidationError("退勤提出の売上と予約が一致しません。店舗へ確認してください。")
                            setattr(checkout, field, value)
                        if checkout.status != CastDailyCheckout.Status.RETURNED:
                            checkout.status = CastDailyCheckout.Status.SUBMITTED
                        checkout.reviewed_at = None
                        checkout.reviewed_by = None
                        checkout.save(update_fields=[*previous, "status", "reviewed_at", "reviewed_by", "updated_at"])
                    OrderAccountingCorrection.objects.create(
                        order=order, checkout=checkout, corrected_by=request.user,
                        reason="セラピスト本人による終了後のオプション訂正", before=before, after=after,
                    )

        order.refresh_from_db()
        return _cast_order_response(order, cast)


def _cast_option_correction_totals(cast, day, checkout):
    from .services.sales import payment_financial_summary

    orders = get_done_orders_for_business_range(cast.store, day, day).filter(cast=cast)
    return {
        **_compute_cast_done_sales(cast, day, pay_version=checkout.pay_calculation_version),
        **payment_financial_summary(cast.store, orders),
    }


@document_object_api_view
class CastOrderStartView(APIView):
    """POST /api/cast/orders/{id}/start/ — キャスト本人が接客開始。"""

    def post(self, request, pk):
        cast, order, error_response = _get_cast_owned_order(request, pk)
        if error_response is not None:
            return error_response
        with transaction.atomic():
            order = _lock_cast_order_for_mutation(order, cast)
            if guest_reservation_state(order) == "PAYMENT_REQUIRED":
                return Response(
                    {"detail": "店舗でカード決済を確認し、本予約にしてから接客を開始してください。"},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if not CastAck.objects.filter(order=order, acked_at__isnull=False).exists():
                return Response(
                    {"detail": "先に予約内容を確認してください"},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if order.status != Order.Status.CONFIRMED:
                return Response(
                    {"detail": f"現在の状態では接客を開始できません（{order.get_status_display()}）"},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            order.status = Order.Status.IN_PROGRESS
            order.updated_by = request.user
            order.save(update_fields=["status", "updated_by", "updated_at"])
        return _cast_order_response(order, cast)


@document_object_api_view
class CastOrderCompleteView(APIView):
    """POST /api/cast/orders/{id}/complete/ — キャスト本人の接客終了で会計完了。"""

    def post(self, request, pk):
        cast, order, error_response = _get_cast_owned_order(request, pk)
        if error_response is not None:
            return error_response
        with transaction.atomic():
            order = _lock_cast_order_for_mutation(order, cast)
            order_day = business_date_for_datetime(order.start, cast.store.timezone)
            current_day = business_date_for_datetime(timezone.now(), cast.store.timezone)
            if order_day > current_day:
                return Response(
                    {"detail": "未来日の予約は接客終了できません。"},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if order_day < current_day and CastDailyCheckout.objects.filter(
                store=cast.store, cast=cast, date=order_day, cash_handover_recorded=True,
            ).exclude(status=CastDailyCheckout.Status.RETURNED).exists():
                return Response(
                    {"detail": "この営業日は精算提出済みです。店舗で精算を差し戻してから接客終了し、精算を再提出してください。"},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if order.status not in (Order.Status.IN_PROGRESS, Order.Status.PENDING_FINALIZE):
                return Response(
                    {"detail": f"現在の状態では接客を終了できません（{order.get_status_display()}）"},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if order.payment_method == Order.PaymentMethod.CARD and order.card_payment_confirmed_at is None:
                return Response(
                    {"detail": "カード決済が未確認です。店舗へ確認を依頼してください"},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if order.payment_method not in (
                Order.PaymentMethod.CARD,
                Order.PaymentMethod.CASH,
                Order.PaymentMethod.PAYPAY,
            ):
                return Response(
                    {"detail": "支払い方法が未設定です。店舗へ設定を依頼してください"},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            order.status = Order.Status.DONE
            order.updated_by = request.user
            order.save(update_fields=["status", "updated_by", "updated_at"])
        return _cast_order_response(order, cast)


@document_object_api_view
class OpOrderCastAckView(APIView):
    """POST /api/op/orders/{id}/cast-ack/ — 運営が代理でキャスト確認済みにする"""

    permission_classes = [IsAuthenticated, IsManagerOrStaff]

    def post(self, request, pk):
        store = get_user_store(request)
        try:
            order = Order.objects.select_related("room", "customer", "course").get(
                pk=pk,
                store=store,
            )
        except Order.DoesNotExist:
            return Response(
                {"detail": "予約が見つかりません"},
                status=status.HTTP_404_NOT_FOUND,
            )

        ack, _ = CastAck.objects.get_or_create(order=order)
        if ack.acked_at is None:
            ack.acked_at = timezone.now()
            ack.save(update_fields=["acked_at"])

        return Response({
            "id": order.id,
            "start": order.start,
            "end": order.end,
            "status": order.status,
            "room_id": order.room_id,
            "room_name": order.room.name if order.room_id else "",
            "customer_label": build_customer_label(order.customer),
            "service_recipient_name": order.service_recipient_name,
            "course_name": order.course_name,
            "course_price": order.course_price,
            "memo": order.memo,
            "is_unconfirmed": False,
        })


# ──────────────────────────────────────
# Customer — signup / mypage / booking
# ──────────────────────────────────────

@document_object_api_view
class PublicBookingOptionsView(APIView):
    """GET /api/public/booking/options/?store={id} — 公開予約の選択肢。"""

    authentication_classes = []
    permission_classes = [AllowAny]

    def get(self, request):
        store_slug = request.query_params.get("store_slug")
        store = Store.resolve_slug(store_slug) if store_slug else None
        if store is None:
            try:
                store_id = int(request.query_params.get("store"))
            except (TypeError, ValueError):
                store_id = None
            store = Store.objects.filter(pk=store_id).first() if store_id else None
        if store is None:
            return Response(
                {"detail": "店舗を選択してください。"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        business_date = None
        if request.query_params.get("date"):
            try:
                business_date = date_type.fromisoformat(request.query_params["date"])
            except ValueError:
                return Response(
                    {"detail": "予約日を確認してください。"},
                    status=status.HTTP_400_BAD_REQUEST,
                )
        return Response(serialize_public_booking_options(store, business_date))


@document_object_api_view
class PublicBookingSlotsView(APIView):
    """GET /api/public/booking/slots/ — コース時間全体を確保できる公開枠。"""

    authentication_classes = []
    permission_classes = [AllowAny]

    def get(self, request):
        try:
            cast_selection = request.query_params.get("cast")
            cast_id = "free" if cast_selection == "free" else int(cast_selection)
            course_id = int(request.query_params.get("course"))
            business_date = date_type.fromisoformat(request.query_params.get("date", ""))
        except (TypeError, ValueError):
            return Response(
                {"detail": "店舗、キャスト、コース、予約日を選択してください。"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        store_slug = request.query_params.get("store_slug")
        store = Store.resolve_slug(store_slug) if store_slug else None
        if store is None:
            try:
                store_id = int(request.query_params.get("store"))
            except (TypeError, ValueError):
                store_id = None
            store = Store.objects.filter(pk=store_id).first() if store_id else None
        if store is None:
            return Response(
                {"detail": "店舗を選択してください。"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        return Response({
            "date": business_date.isoformat(),
            "slots": get_public_booking_slots(
                store,
                cast_id,
                course_id,
                business_date,
            ),
        })


@document_object_api_view
class PublicBookingVerificationRequestView(APIView):
    """POST /api/public/booking/request-verification/ — SMS認証を開始。"""

    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "public_booking_verification"

    def post(self, request):
        try:
            result = request_public_booking_verification(request.data)
        except PublicBookingError as exc:
            return Response({"detail": exc.message}, status=exc.status_code)
        return Response(result, status=status.HTTP_201_CREATED)


@document_object_api_view
class PublicBookingConfirmView(APIView):
    """POST /api/public/booking/confirm/ — SMS確認後に空き枠を再確認して即時確定。"""

    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "public_booking_confirm"

    def post(self, request):
        try:
            result = confirm_public_booking(
                request.data.get("verification_id"),
                request.data.get("code"),
            )
        except PublicBookingError as exc:
            return Response({"detail": exc.message}, status=exc.status_code)
        return Response(result, status=status.HTTP_201_CREATED)


@document_object_api_view
class CustomerStoresView(APIView):
    """GET /api/cu/stores/ — 顧客が所属する店舗一覧"""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        customers = Customer.objects.filter(
            user=request.user,
        ).select_related("store")
        if not customers.exists():
            return Response(
                {"detail": "このユーザーに顧客プロフィールが紐づいていません"},
                status=status.HTTP_403_FORBIDDEN,
            )
        stores = [
            {
                "store_id": c.store_id,
                "store_name": c.store.name,
                "store_slug": c.store.slug,
                "logo_url": "",
            }
            for c in customers
        ]
        return Response({"stores": stores})


@extend_schema(operation_id="customer_signup", request=OpenApiTypes.OBJECT, responses=OpenApiTypes.OBJECT)
@api_view(["POST"])
@authentication_classes([])
@permission_classes([AllowAny])
def customer_signup(request):
    """本人確認のない公開登録は停止し、予約確定時の招待に限定する。"""
    return Response(
        {"detail": "新規登録は予約確定後にSMSで届く案内から行ってください。"},
        status=status.HTTP_410_GONE,
    )


@extend_schema(operation_id="customer_login", request=OpenApiTypes.OBJECT, responses=OpenApiTypes.OBJECT)
@api_view(["POST"])
@authentication_classes([])
@permission_classes([AllowAny])
@throttle_classes([CustomerLoginThrottle])
def customer_login(request):
    SessionAuthentication().enforce_csrf(request)
    phone = normalize_phone((request.data.get("phone") or "").strip())
    password = request.data.get("password", "")
    failure = {"detail": "電話番号またはパスワードが正しくありません"}
    if not phone or not password:
        return Response(failure, status=status.HTTP_401_UNAUTHORIZED)

    candidates = Customer.objects.filter(
        user__isnull=False,
        phone__endswith=phone[-4:],
    ).select_related("user")
    store_slug = (request.data.get("store_slug") or "").strip().lower()
    store = Store.resolve_slug(store_slug) if store_slug else None
    if store_slug and store is None:
        candidates = candidates.none()
    elif store is not None:
        candidates = candidates.filter(store=store)
    users = {
        customer.user_id: customer.user
        for customer in candidates
        if normalize_phone(customer.phone) == phone
    }
    if len(users) != 1:
        # 存在しない電話番号でもpassword hash計算を行い、応答時間による列挙を抑える。
        authenticate(
            request._request,
            username="__roomink_customer_login_dummy__",
            password=password,
        )
        return Response(failure, status=status.HTTP_401_UNAUTHORIZED)

    candidate = next(iter(users.values()))
    user = authenticate(
        request._request,
        username=candidate.username,
        password=password,
    )
    if user is None:
        return Response(failure, status=status.HTTP_401_UNAUTHORIZED)
    login(request, user)
    apply_session_expiry(request, user)
    return Response({
        "ok": True,
        "store_slug": store.slug if store is not None else "",
    })


@extend_schema(
    operation_id="customer_activation_preview",
    request=OpenApiTypes.OBJECT,
    responses=OpenApiTypes.OBJECT,
)
@api_view(["POST"])
@authentication_classes([])
@permission_classes([AllowAny])
def customer_activation_preview(request):
    invitation = get_valid_invitation(request.data.get("token", ""))
    if invitation is None:
        return Response(
            {"detail": INVALID_INVITATION_MESSAGE},
            status=status.HTTP_400_BAD_REQUEST,
        )
    requested_store_slug = (request.data.get("store_slug") or "").strip().lower()
    if requested_store_slug:
        requested_store = Store.resolve_slug(requested_store_slug)
        if requested_store is None or requested_store.pk != invitation.customer.store_id:
            return Response(
                {"detail": INVALID_INVITATION_MESSAGE},
                status=status.HTTP_400_BAD_REQUEST,
            )
    digits = normalize_phone(invitation.customer.phone)
    return Response({
        "masked_phone": f"***{digits[-4:]}" if digits else "***",
        "expires_at": invitation.expires_at,
        "store_name": invitation.customer.store.name,
        "store_slug": invitation.customer.store.slug,
    })


@extend_schema(
    operation_id="customer_activation_complete",
    request=OpenApiTypes.OBJECT,
    responses=OpenApiTypes.OBJECT,
)
@api_view(["POST"])
@authentication_classes([])
@permission_classes([AllowAny])
def customer_activate(request):
    SessionAuthentication().enforce_csrf(request)
    try:
        user, next_path = activate_customer_invitation(
            request,
            request.data.get("token", ""),
            request.data.get("password", ""),
            request.data.get("password_confirm", ""),
        )
        apply_session_expiry(request, user)
    except DjangoValidationError as exc:
        messages = list(exc.messages)
        return Response(
            {"detail": messages[0] if len(messages) == 1 else messages},
            status=status.HTTP_400_BAD_REQUEST,
        )
    return Response({"ok": True, "next": next_path})


@document_object_api_view
class CustomerMypageView(APIView):
    """GET /api/cu/mypage/ — 顧客マイページ"""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        customer = resolve_customer(request)

        from django.db.models import Count, Sum
        from django.utils import timezone

        now = timezone.now()

        # ── 次回予約 ──
        visible_orders = Order.objects.filter(
            Q(customer=customer) | Q(service_recipient_customer=customer)
        ).distinct()

        next_order = (
            visible_orders
            .filter(
                status__in=[Order.Status.REQUESTED, Order.Status.CONFIRMED, Order.Status.IN_PROGRESS],
                start__gt=now,
            )
            .select_related("cast", "course", "room")
            .order_by("start")
            .first()
        )
        next_reservation = None
        if next_order:
            next_reservation = {
                "id": next_order.id,
                "start": next_order.start,
                "end": next_order.end,
                "status": next_order.status,
                "cast_name": customer_facing_cast_name(next_order),
                "course_name": next_order.course_name,
                "total_price": next_order.total_price,
                "room_name": next_order.room.name if next_order.room else "",
                "room_address": _customer_visible_room_address(next_order),
                "service_recipient_name": next_order.service_recipient_name,
            }

        # ── 推しセラピスト（直近指名キャスト 1名）──
        fav_cast_id = (
            visible_orders
            .filter(status__in=[Order.Status.DONE, Order.Status.CONFIRMED], cast__is_booking_queue=False)
            .values("cast_id")
            .annotate(cnt=Count("id"))
            .order_by("-cnt")
            .values_list("cast_id", flat=True)
            .first()
        )
        favorites = []
        if fav_cast_id:
            fav_cast = Cast.objects.filter(pk=fav_cast_id).first()
            if fav_cast:
                fav_agg = visible_orders.filter(
                    cast=fav_cast, status=Order.Status.DONE,
                ).aggregate(visit_count=Count("id"), total_spend=Sum("total_price"))
                favorites.append({
                    "id": fav_cast.id,
                    "name": fav_cast.name,
                    "avatar_url": fav_cast.avatar_url,
                    "visit_count": fav_agg["visit_count"],
                    "total_spend": fav_agg["total_spend"] or 0,
                })

        # ── おすすめ（store 内キャスト最大3名、推し除外）──
        rec_qs = Cast.objects.filter(store=customer.store, is_booking_queue=False).exclude(pk=fav_cast_id or 0).order_by("name")[:3]
        recommended = [
            {"id": c.id, "name": c.name, "avatar_url": c.avatar_url, "introduction": c.introduction}
            for c in rec_qs
        ]

        # ── 来店履歴 ──
        history_qs = (
            visible_orders
            .exclude(status=Order.Status.CANCELLED)
            .select_related("cast", "course")
            .prefetch_related("options")
            .order_by("-start")[:10]
        )
        history = []
        for o in history_qs:
            history.append({
                "id": o.id,
                "date": o.start.date().isoformat(),
                "cast_name": customer_facing_cast_name(o),
                "course_name": o.course_name,
                "total_price": o.total_price,
                "status": o.status,
                "service_recipient_name": o.service_recipient_name,
            })

        # ── 累計 ──
        done_agg = visible_orders.filter(
            status=Order.Status.DONE,
        ).aggregate(total_visits=Count("id"), total_spend=Sum("total_price"))
        total_visits = done_agg["total_visits"]
        total_spend = done_agg["total_spend"] or 0

        return Response({
            "customer": {
                "display_name": customer.display_name or customer.phone,
                "phone": customer.phone,
                "total_visits": total_visits,
                "total_spend": total_spend,
            },
            "next_reservation": next_reservation,
            "favorites": favorites,
            "recommended": recommended,
            "history": history,
        })


@document_object_api_view
class CustomerAvailableSlotsView(APIView):
    """GET /api/cu/available-slots/?cast={id}&date={YYYY-MM-DD}"""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        customer = resolve_customer(request)
        store = customer.store

        cast_id = request.query_params.get("cast")
        date_str = request.query_params.get("date")
        if not cast_id or not date_str:
            return Response(
                {"detail": "cast と date は必須です"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            d = date_type.fromisoformat(date_str)
        except ValueError:
            return Response(
                {"detail": "date の形式が不正です（YYYY-MM-DD）"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        cast = Cast.objects.filter(store=store, pk=cast_id, is_booking_queue=False).first()
        if cast is None:
            return Response({"date": date_str, "cast_id": int(cast_id), "cast_name": "", "slots": []})

        slots = build_available_order_slots(store, cast, d)

        return Response({
            "date": date_str,
            "cast_id": cast.id,
            "cast_name": cast.name,
            "slots": slots,
        })


@document_object_api_view
class CustomerBookingOptionsView(APIView):
    """GET /api/cu/booking/options/ — 予約フォーム選択肢"""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        customer = resolve_customer(request)
        store = customer.store
        casts = [{"id": c.id, "name": c.name, "avatar_url": c.avatar_url, "introduction": c.introduction} for c in Cast.objects.filter(store=store, is_booking_queue=False).order_by("name")]
        courses_qs = Course.objects.filter(store=store).prefetch_related("target_casts").order_by("id")
        courses = []
        for c in courses_qs:
            courses.append({
                "id": c.id, "name": c.name, "duration": c.duration,
                "price": c.price, **c.booking_cast_fields(),
            })
        options = [{"id": o.id, "name": o.name, "price": o.price} for o in Option.objects.filter(store=store).order_by("id")]

        return Response({"casts": casts, "courses": courses, "options": options})


@document_object_api_view
class CustomerBookingCreateView(APIView):
    """POST /api/cu/bookings/ — 顧客からの予約申請"""
    permission_classes = [IsAuthenticated]

    def post(self, request):
        customer = resolve_customer(request)

        data = request.data.copy()
        data["customer"] = customer.id
        data["service_recipient_name"] = ""

        serializer = OrderCreateSerializer(data=data, context={"member_booking": True})
        serializer.is_valid(raise_exception=True)
        order = serializer.save()
        return Response(OrderSerializer(order).data, status=status.HTTP_201_CREATED)


CUSTOMER_ROOM_ADDRESS_STATUSES = {
    Order.Status.CONFIRMED,
    Order.Status.IN_PROGRESS,
    Order.Status.PENDING_FINALIZE,
    Order.Status.DONE,
}


def _customer_visible_room_address(order):
    """予約確定後に限り、顧客本人へルーム住所を返す。"""
    if order.status not in CUSTOMER_ROOM_ADDRESS_STATUSES or not order.room:
        return ""
    if (
        order.payment_method == Order.PaymentMethod.CARD
        and order.card_payment_confirmed_at is None
    ):
        return ""
    return order.room.address


@document_object_api_view
class PublicGuestReservationView(APIView):
    """SMSの予約URLから、アカウント登録なしで安全な予約情報だけを返す。"""

    authentication_classes = []
    permission_classes = [AllowAny]

    def get(self, request, token):
        access = get_valid_order_guest_access(token)
        if access is None:
            return Response(
                {"detail": "この予約案内は利用できません。店舗へお問い合わせください。"},
                status=status.HTTP_404_NOT_FOUND,
            )
        state = guest_reservation_state(access.order)
        mark_guest_access_opened(access, state)
        return Response(serialize_guest_reservation(access))


@document_object_api_view
class CustomerReservationDetailView(APIView):
    """GET /api/cu/reservations/<id>/ — 顧客向け予約詳細"""
    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        customer = resolve_customer(request)
        try:
            order = Order.objects.select_related(
                "cast", "room", "course", "customer", "extension",
                "nomination_fee", "discount", "medium",
            ).prefetch_related("options").get(
                Q(customer=customer) | Q(service_recipient_customer=customer),
                pk=pk,
            )
        except Order.DoesNotExist:
            return Response(
                {"detail": "予約が見つかりません"},
                status=status.HTTP_404_NOT_FOUND,
            )

        return Response({
            "id": order.id,
            "status": order.status,
            "status_display": order.get_status_display(),
            "start": order.start,
            "end": order.end,
            "cast_name": customer_facing_cast_name(order),
            "cast_avatar_url": order.cast.avatar_url if order.cast else "",
            "room_name": order.room.name if order.room else "",
            "room_address": _customer_visible_room_address(order),
            "course_name": order.course_name,
            "course_price": order.course_price,
            "options": [o.name for o in order.options.all()],
            "options_price": order.options_price,
            "extension_name": order.extension_name,
            "extension_duration": order.extension_duration,
            "extension_price": order.extension_price,
            "nomination_fee_name": order.nomination_fee_name,
            "nomination_fee_price": order.nomination_fee_price,
            "discount_name": order.discount_name,
            "discount_amount": order.discount_amount,
            "total_price": order.total_price,
            "memo": order.memo,
            "service_recipient_name": order.service_recipient_name,
            "store_name": order.store.name if order.store_id else "",
            "created_at": order.created_at,
        })


# ──────────────────────────────────────
# Shift / Customer / Master
# ──────────────────────────────────────

def _shift_deletion_error(shift):
    if shift.clocked_in_at or shift.attendance_events.exists():
        return "打刻履歴のある勤務は削除できません。打刻の訂正を利用してください"
    shift_start, shift_end = build_business_interval(
        shift.date, shift.start_time, shift.end_time,
        start_day_offset=shift.start_day_offset,
        end_day_offset=shift.end_day_offset,
        timezone_name=shift.store.timezone,
    )
    if Order.objects.filter(
        store=shift.store, cast=shift.cast, status__in=Order.ACTIVE_STATUSES,
        start__lt=shift_end, end__gt=shift_start,
    ).exists():
        return "予約があるシフトは削除できません。先に予約を変更またはキャンセルしてください。"
    return None


class ShiftAssignmentViewSet(viewsets.ModelViewSet):
    permission_classes = [IsAuthenticated, IsManagerOrStaff]
    queryset = ShiftAssignment.objects.select_related("cast", "room", "requested_area").order_by(
        "date", "start_day_offset", "start_time",
    )
    serializer_class = ShiftAssignmentSerializer
    filterset_fields = {
        "date": ["exact", "gte", "lte"],
        "cast": ["exact"],
        "room": ["exact"],
    }
    ordering_fields = ["date", "start_day_offset", "start_time"]
    ordering = ["date", "start_day_offset", "start_time"]

    @transaction.atomic
    def create(self, request, *args, **kwargs):
        Store.objects.select_for_update().get(pk=get_user_store(request).pk)
        return super().create(request, *args, **kwargs)

    @transaction.atomic
    def update(self, request, *args, **kwargs):
        Store.objects.select_for_update().get(pk=get_user_store(request).pk)
        return super().update(request, *args, **kwargs)

    def get_queryset(self):
        store = get_user_store(self.request)
        return super().get_queryset().filter(store=store)

    def get_serializer_context(self):
        # store は read_only のため、シリアライザの重複チェック用に context で渡す
        context = super().get_serializer_context()
        if self.request.user.is_authenticated:
            context["store"] = get_user_store(self.request)
        return context

    def perform_create(self, serializer):
        serializer.save(store=get_user_store(self.request))

    @transaction.atomic
    def destroy(self, request, *args, **kwargs):
        Store.objects.select_for_update().get(pk=get_user_store(request).pk)
        shift = self.get_object()
        deletion_error = _shift_deletion_error(shift)
        if deletion_error:
            return Response(
                {"detail": deletion_error},
                status=status.HTTP_400_BAD_REQUEST,
            )
        return super().destroy(request, *args, **kwargs)

    @action(detail=True, methods=["post"], url_path="clock-in")
    @transaction.atomic
    def clock_in(self, request, pk=None):
        from .services.attendance import save_attendance
        Store.objects.select_for_update().get(pk=get_user_store(request).pk)
        shift = self.get_object()
        now = timezone.now()
        today = business_date_for_datetime(
            now, shift.store.timezone, shift.store.business_day_boundary_hour,
        )
        if shift.date < today:
            # 過去日のレトロ記録: シフト開始時刻を打刻時刻として扱う
            naive = datetime.combine(shift.date + timedelta(days=shift.start_day_offset), shift.start_time)
            punched_at = timezone.make_aware(naive, ZoneInfo(shift.store.timezone))
        else:
            punched_at = now
        save_attendance(shift, actor=request.user, action="manager_clock_in",
                        clocked_in_at=punched_at, clocked_out_at=shift.clocked_out_at,
                        reason="店舗による出勤記録")
        return Response(self.get_serializer(shift).data)

    @action(detail=True, methods=["post"], url_path="clear-clock-in")
    @transaction.atomic
    def clear_clock_in(self, request, pk=None):
        from .services.attendance import save_attendance
        Store.objects.select_for_update().get(pk=get_user_store(request).pk)
        shift = self.get_object()
        if shift.clocked_out_at:
            raise ValidationError("退勤済みの記録は、打刻の訂正から理由を付けて変更してください")
        save_attendance(shift, actor=request.user, action="manager_clear", clocked_in_at=None,
                        clocked_out_at=None, reason="店舗による出勤記録の取消")
        return Response(self.get_serializer(shift).data)


class CastUnavailableTimeViewSet(viewsets.ModelViewSet):
    queryset = CastUnavailableTime.objects.none()
    serializer_class = CastUnavailableTimeSerializer
    permission_classes = [IsAuthenticated, IsManagerOrStaff]
    filterset_fields = {
        "cast": ["exact"],
        "type": ["exact"],
        "start_at": ["gte", "lte"],
        "end_at": ["gte", "lte"],
    }
    ordering_fields = ["start_at", "end_at", "created_at"]
    ordering = ["start_at", "id"]

    def get_queryset(self):
        store = get_user_store(self.request)
        queryset = CastUnavailableTime.objects.filter(store=store).select_related(
            "cast", "created_by", "updated_by",
        )
        date_str = self.request.query_params.get("date")
        if date_str:
            try:
                business_date = date_type.fromisoformat(date_str)
            except ValueError as exc:
                from rest_framework.exceptions import ValidationError
                raise ValidationError(
                    {"date": "date の形式が不正です（YYYY-MM-DD）"}
                ) from exc
            range_start, range_end = business_day_range(business_date, store.timezone)
            queryset = queryset.filter(start_at__lt=range_end, end_at__gt=range_start)
        return queryset

    def get_serializer_context(self):
        context = super().get_serializer_context()
        context["store"] = get_user_store(self.request)
        return context

    def perform_create(self, serializer):
        serializer.save(
            store=get_user_store(self.request),
            created_by=self.request.user,
            updated_by=self.request.user,
        )

    def perform_update(self, serializer):
        serializer.save(updated_by=self.request.user)


def _customer_restriction_context(customer):
    ng_casts = list(customer.ng_casts.order_by("name", "id").values("id", "name"))
    return {
        "store_ng": (
            customer.flag == Customer.Flag.BAN
            and customer.ban_type == Customer.BanType.STORE_BAN
        ),
        "individual_cast_ng": (
            customer.flag == Customer.Flag.BAN
            and customer.ban_type == Customer.BanType.CAST_NG
        ),
        "online_booking_ng": customer.online_booking_ng,
        "ng_casts": ng_casts,
        "individual_cast_ng_target_missing": (
            customer.flag == Customer.Flag.BAN
            and customer.ban_type == Customer.BanType.CAST_NG
            and not ng_casts
        ),
    }


class CustomerViewSet(viewsets.ModelViewSet):
    permission_classes = [IsAuthenticated, IsManagerOrStaff]
    queryset = Customer.objects.prefetch_related("ng_casts").order_by("id")
    serializer_class = CustomerSerializer
    filterset_fields = {
        "flag": ["exact"],
        "phone": ["exact"],
    }
    search_fields = ["display_name", "phone", "email"]
    ordering_fields = ["id", "display_name"]
    ordering = ["id"]

    def get_queryset(self):
        store = get_user_store(self.request)
        return super().get_queryset().filter(store=store)

    def get_serializer_context(self):
        context = super().get_serializer_context()
        context["store"] = get_user_store(self.request)
        return context

    def list(self, request, *args, **kwargs):
        response = super().list(request, *args, **kwargs)
        customers_data = response.data
        if isinstance(customers_data, dict) and "results" in customers_data:
            items = customers_data["results"]
        elif isinstance(customers_data, list):
            items = customers_data
        else:
            return response

        # 重複候補カウントを一括計算
        phone_map = {}
        name_map = {}
        for item in items:
            digits = normalize_phone(item.get("phone", ""))
            if digits:
                phone_map.setdefault(digits, []).append(item["id"])
            name = (item.get("display_name") or "").strip().lower()
            if name:
                name_map.setdefault(name, []).append(item["id"])

        dup_counts = {}
        for ids in phone_map.values():
            if len(ids) > 1:
                for cid in ids:
                    dup_counts[cid] = dup_counts.get(cid, 0) + len(ids) - 1
        for ids in name_map.values():
            if len(ids) > 1:
                for cid in ids:
                    dup_counts[cid] = dup_counts.get(cid, 0) + len(ids) - 1

        for item in items:
            item["duplicate_count"] = dup_counts.get(item["id"], 0)

        return response

    def perform_create(self, serializer):
        try:
            serializer.save(store=get_user_store(self.request))
        except IntegrityError as exc:
            # A concurrent create can pass serializer validation before the
            # database's unique constraint is checked. Never expose it as 500.
            raise ValidationError({
                "phone": "この電話番号は既に登録されています。既存顧客を選択してください。"
            }) from exc

    @action(detail=True, methods=["get"], url_path="reservation-context")
    def reservation_context(self, request, pk=None):
        """予約受付で使うNG区分と、担当セラピスト別の完了済み利用履歴。"""
        customer = self.get_object()
        completed_orders = (
            Order.objects
            .filter(store=customer.store, status=Order.Status.DONE)
            .filter(Q(customer=customer) | Q(service_recipient_customer=customer))
        )
        exclude_order_raw = (request.query_params.get("exclude_order") or "").strip()
        if exclude_order_raw:
            try:
                exclude_order_id = int(exclude_order_raw)
            except (TypeError, ValueError) as exc:
                raise ValidationError({"exclude_order": "予約IDは整数で指定してください。"}) from exc
            completed_orders = completed_orders.exclude(pk=exclude_order_id)
        history_rows = completed_orders.values("cast_id").annotate(
            visit_count=Count("id", distinct=True),
            last_visit_at=Max("start"),
        )
        nomination_labels = defaultdict(set)
        for cast_id, label in completed_orders.exclude(
            nomination_fee_name="",
        ).values_list("cast_id", "nomination_fee_name"):
            nomination_labels[cast_id].add(label)

        return Response({
            "customer_id": customer.id,
            "restrictions": _customer_restriction_context(customer),
            "staff_memo": customer.staff_memo or "",
            "attention_memo": customer.attention_memo or "",
            "legacy_record_counts": legacy_record_counts(customer.store_id, customer.pk),
            "cast_history": [
                {
                    "cast_id": row["cast_id"],
                    "visit_count": row["visit_count"],
                    "last_visit_at": row["last_visit_at"],
                    "nomination_labels": sorted(nomination_labels[row["cast_id"]]),
                }
                for row in history_rows
            ],
        })

    @action(detail=False, methods=["get"], url_path="check-duplicate")
    def check_duplicate(self, request):
        """GET /api/customers/check-duplicate/?phone=...&name=... — 新規作成前の重複チェック"""
        store = get_user_store(request)
        phone = request.query_params.get("phone", "").strip()
        name = request.query_params.get("name", "").strip()

        phone_digits = normalize_phone(phone) if phone else ""
        name_lower = name.lower() if name else ""

        qs = Customer.objects.filter(store=store)
        candidates = []
        seen = set()

        if phone_digits:
            for c in qs:
                c_digits = normalize_phone(c.phone)
                if c_digits and c_digits == phone_digits and c.pk not in seen:
                    seen.add(c.pk)
                    candidates.append({"id": c.id, "phone": c.phone, "display_name": c.display_name, "flag": c.flag, "ban_type": c.ban_type, "reason": "電話番号一致"})

        if name_lower:
            for c in qs:
                c_name = (c.display_name or "").strip().lower()
                if c_name and c_name == name_lower and c.pk not in seen:
                    seen.add(c.pk)
                    candidates.append({"id": c.id, "phone": c.phone, "display_name": c.display_name, "flag": c.flag, "ban_type": c.ban_type, "reason": "名前一致"})

        return Response(candidates[:10])

    @action(detail=True, methods=["post"], url_path="merge")
    def merge(self, request, pk=None):
        """POST /api/customers/{keep_id}/merge/ { merge_id }
        keep_id を残し、merge_id の参照を keep_id に寄せてから merge_id を削除する。
        """
        profile = get_request_profile(request)
        if profile is None or profile.role != "manager":
            from rest_framework.exceptions import PermissionDenied
            raise PermissionDenied("この操作はマネージャーのみ利用可能です")

        keep = self.get_object()
        store = get_user_store(request)
        merge_id = request.data.get("merge_id")
        if not merge_id:
            return Response({"detail": "merge_id は必須です"}, status=status.HTTP_400_BAD_REQUEST)

        try:
            merge_customer = Customer.objects.get(pk=merge_id, store=store)
        except Customer.DoesNotExist:
            return Response({"detail": "統合対象の顧客が見つかりません"}, status=status.HTTP_404_NOT_FOUND)

        if keep.pk == merge_customer.pk:
            return Response({"detail": "同じ���客には統合できません"}, status=status.HTTP_400_BAD_REQUEST)

        with transaction.atomic():
            # スナップショット（削除前に保存）
            snap_name = merge_customer.display_name or ""
            snap_phone = merge_customer.phone or ""
            snap_id = merge_customer.pk
            merged_ng_cast_ids = list(
                merge_customer.ng_casts.filter(store=store).values_list("id", flat=True)
            )

            # 1) FK 付け替え
            orders_moved = Order.objects.filter(customer=merge_customer).update(customer=keep)
            recipient_orders_moved = Order.objects.filter(
                service_recipient_customer=merge_customer,
            ).update(service_recipient_customer=keep)
            calls_moved = CallLog.objects.filter(customer=merge_customer).update(customer=keep)
            LegacyCustomerHistory.objects.filter(store=store, customer=merge_customer).update(customer=keep)

            # 2) 空欄補完
            if not keep.display_name and merge_customer.display_name:
                keep.display_name = merge_customer.display_name
            if not keep.phone and merge_customer.phone:
                keep.phone = merge_customer.phone

            # 3) flag / ban_type — 強い方を優先
            flag_priority = {"BAN": 3, "ATTENTION": 2, "NONE": 1}
            if flag_priority.get(merge_customer.flag, 0) > flag_priority.get(keep.flag, 0):
                keep.flag = merge_customer.flag
            ban_priority = {"STORE_BAN": 3, "CAST_NG": 2, "NONE": 1}
            if ban_priority.get(merge_customer.ban_type, 0) > ban_priority.get(keep.ban_type, 0):
                keep.ban_type = merge_customer.ban_type
            keep.online_booking_ng = (
                keep.online_booking_ng or merge_customer.online_booking_ng
            )

            # 4) user 引き継ぎ
            if not keep.user and merge_customer.user:
                keep.user = merge_customer.user
                merge_customer.user = None
                merge_customer.save(update_fields=["user"])

            keep.save()
            if merged_ng_cast_ids:
                keep.ng_casts.add(*merged_ng_cast_ids)

            # セラピスト個人のメモも統合先へ引き継ぐ。
            for source_memo in CastCustomerMemo.objects.filter(customer=merge_customer):
                destination_memo = CastCustomerMemo.objects.filter(
                    cast=source_memo.cast,
                    customer=keep,
                ).first()
                if destination_memo:
                    if source_memo.memo and source_memo.memo not in destination_memo.memo:
                        destination_memo.memo = "\n\n".join(filter(None, [
                            destination_memo.memo,
                            source_memo.memo,
                        ]))
                        destination_memo.save(update_fields=["memo", "updated_at"])
                else:
                    source_memo.customer = keep
                    source_memo.save(update_fields=["customer", "updated_at"])

            # 5) merge 顧客を削除
            merge_customer.delete()

            # 6) 監査ログ
            CustomerMergeLog.objects.create(
                store=store,
                keep_customer=keep,
                merged_customer_id=snap_id,
                merged_customer_name=snap_name,
                merged_customer_phone=snap_phone,
                orders_moved=orders_moved,
                call_logs_moved=calls_moved,
                executed_by=request.user,
                note=(
                    f"実利用者として紐付いた予約 {recipient_orders_moved}件も移行"
                    if recipient_orders_moved else ""
                ),
            )

        return Response({
            "ok": True,
            "keep_id": keep.pk,
            "merged_id": int(merge_id),
        })

    @action(detail=True, methods=["get"], url_path="duplicates")
    def duplicates(self, request, pk=None):
        """GET /api/customers/{id}/duplicates/ — 重複候補を返す"""
        customer = self.get_object()
        store = get_user_store(request)
        qs = Customer.objects.filter(store=store).exclude(pk=customer.pk)

        candidates = []
        seen = set()

        phone_digits = normalize_phone(customer.phone)
        name_lower = (customer.display_name or "").strip().lower()

        # 1) phone 数字一致
        if phone_digits:
            for c in qs:
                c_digits = normalize_phone(c.phone)
                if c_digits and c_digits == phone_digits and c.pk not in seen:
                    seen.add(c.pk)
                    candidates.append({"customer": c, "reason": "電話番号一致"})

        # 2) display_name 一致（空でない場合のみ）
        if name_lower:
            for c in qs:
                c_name = (c.display_name or "").strip().lower()
                if c_name and c_name == name_lower and c.pk not in seen:
                    seen.add(c.pk)
                    candidates.append({"customer": c, "reason": "名前一致"})

        result = []
        for item in candidates[:20]:
            c = item["customer"]
            result.append({
                "id": c.id,
                "phone": c.phone,
                "display_name": c.display_name,
                "flag": c.flag,
                "ban_type": c.ban_type,
                "memo": (c.memo or "")[:50],
                "reason": item["reason"],
            })

        return Response(result)


class CastViewSet(viewsets.ModelViewSet):
    permission_classes = [IsAuthenticated, IsManagerOrStaffReadOnlyManagerWrite]
    queryset = Cast.objects.select_related("user", "store").order_by("name")
    serializer_class = CastSerializer

    def get_queryset(self):
        from django.db.models import Exists, OuterRef
        from .models import CastLoginInvitation
        store = get_user_store(self.request)
        invitations = CastLoginInvitation.objects.filter(store=store, user_id=OuterRef("user_id"))
        return super().get_queryset().filter(store=store).annotate(pending_login=Exists(invitations))

    @transaction.atomic
    def perform_create(self, serializer):
        from django.utils.crypto import get_random_string
        from .models import CastLoginInvitation

        cast = serializer.save(store=get_user_store(self.request))
        if not cast.is_booking_queue:
            password = get_random_string(16)
            username = f"cast_{cast.pk}_{get_random_string(6).lower()}"
            user = provision_cast_account(cast, username, password)
            CastLoginInvitation.objects.create(user=user, store=cast.store, secret=password)
            from .services.cast_user import record_account_change
            record_account_change(cast, self.request.user, "issue")

    @extend_schema(request=None, responses=OpenApiTypes.OBJECT)
    @action(detail=True, methods=["post"], url_path="login-invitation")
    def login_invitation(self, request, pk=None):
        from .models import CastLoginInvitation

        cast = self.get_object()
        invitation = CastLoginInvitation.objects.filter(
            store=cast.store, user_id=cast.user_id, user__is_active=True,
            user__profile__store=cast.store, user__profile__role=UserProfile.Role.CAST,
        ).first()
        data = {}
        if invitation and cast.user.check_password(invitation.secret):
            data = {"username": cast.user.username, "password": invitation.secret}
        return Response(data, headers={"Cache-Control": "private, no-store"})

    def _locked_account(self, request, *, deleting=False):
        from .models import CastLoginGuard
        from .services.cast_user import account_version
        cast = Cast.objects.select_for_update().get(pk=self.get_object().pk, store=get_user_store(request))
        if cast.is_booking_queue:
            raise ValidationError({"detail": "フリー受付には発行できません。"})
        if cast.user_id:
            user = get_user_model().objects.select_for_update().get(pk=cast.user_id)
            cast.user = user
            if (user.is_staff or user.is_superuser or user.store_memberships.exists()
                    or not UserProfile.objects.filter(user=user, store=cast.store, role=UserProfile.Role.CAST).exists()):
                raise ValidationError({"detail": "本人専用アカウントのみ操作できます。"})
        version = request.data.get("account_version")
        if not version and CastLoginGuard.objects.filter(cast_id=cast.pk).exists():
            raise ValidationError({"detail": "削除履歴があるため、最新のキャスト管理画面から発行・再設定してください。"})
        if deleting or "account_version" in request.data or (cast.user_id and not cast.user.is_active):
            if version != account_version(cast):
                raise ValidationError({"detail": "ログイン情報が変わりました。最新の状態を確認してください。"})
        return cast

    @extend_schema(request=OpenApiTypes.OBJECT, responses=CastSerializer)
    @action(detail=True, methods=["post"], url_path="remove-account")
    @transaction.atomic
    def remove_account(self, request, pk=None):
        from uuid import uuid4
        from .models import CastLoginGuard, CastLoginInvitation
        from .services.cast_user import record_account_change
        cast = self._locked_account(request, deleting=True)
        user = cast.user
        if not user or not user.is_active:
            raise ValidationError({"detail": "ログイン情報は未登録です。"})
        # Keep the user PK for historical references. Retire both credentials and sessions.
        CastLoginGuard.objects.get_or_create(cast_id=cast.pk)
        user.is_active = False
        user.username = f"retired_{uuid4().hex}"
        user.set_unusable_password()
        user.save(update_fields=["username", "password", "is_active"])
        CastLoginInvitation.objects.filter(user=user).delete()
        record_account_change(cast, request.user, "remove")
        return Response(self.get_serializer(cast).data)

    @action(detail=True, methods=["post"], url_path="provision-account")
    @transaction.atomic
    def provision_account(self, request, pk=None):
        from .models import CastLoginGuard, CastLoginInvitation

        from .services.cast_user import record_account_change
        from django.db import IntegrityError
        cast = self._locked_account(request)
        serializer = CastAccountProvisionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        resetting = bool(cast.user_id and cast.user.is_active)
        try:
            if cast.user_id and not resetting:
                CastLoginGuard.objects.get_or_create(cast_id=cast.pk)
                cast.user.username = serializer.validated_data["username"]
                cast.user.save(update_fields=["username"])
            user = provision_cast_account(cast, **serializer.validated_data)
            CastLoginInvitation.objects.update_or_create(
                user=user, defaults={"store": cast.store, "secret": serializer.validated_data["password"]},
            )
        except IntegrityError as exc:
            raise ValidationError({"detail": "このログインIDは使用できません。"}) from exc
        except ValueError as exc:
            raise ValidationError({"detail": str(exc)}) from exc
        record_account_change(cast, request.user, "reset" if resetting else "issue")
        cast.refresh_from_db()
        return Response(CastSerializer(cast, context={"request": request}).data)

    def destroy(self, request, *args, **kwargs):
        instance = self.get_object()
        try:
            with transaction.atomic():
                locked_instance = Cast.objects.select_for_update().get(pk=instance.pk)
                if locked_instance.user_id:
                    locked_instance.user.is_active = False
                    locked_instance.user.save(update_fields=["is_active"])
                self.perform_destroy(locked_instance)
        except ProtectedError:
            return Response(
                {"detail": "予約・シフト・精算履歴などがあるため、このキャストは削除できません。"},
                status=status.HTTP_409_CONFLICT,
            )
        return Response(status=status.HTTP_204_NO_CONTENT)


class StaffViewSet(viewsets.ViewSet):
    """スタッフ (role=staff/manager) の CRUD"""

    permission_classes = [IsAuthenticated, IsManager]
    queryset = StoreMembership.objects.none()
    serializer_class = StaffSerializer

    def list(self, request):
        store = get_user_store(request)
        qs = StoreMembership.objects.filter(
            store=store, is_active=True,
        ).select_related("user__profile").order_by("user__username")
        serializer = StaffSerializer(qs, many=True)
        return Response(serializer.data)

    def create(self, request):
        with transaction.atomic():
            store = Store.objects.select_for_update().get(pk=get_user_store(request).pk)
            require_manager(request.user, store)
            serializer = StaffCreateSerializer(data=request.data)
            serializer.is_valid(raise_exception=True)
            profile = serializer.save(store=store)
            audit_membership(store, profile.user, request.user, "created", profile.role)
        return Response(StaffSerializer(profile).data, status=status.HTTP_201_CREATED)

    def partial_update(self, request, pk=None):
        with transaction.atomic():
            store = Store.objects.select_for_update().get(pk=get_user_store(request).pk)
            require_manager(request.user, store)
            profile = get_object_or_404(
                StoreMembership.objects.select_related("user__profile"),
                user__profile__pk=pk, store=store, is_active=True,
            )
            serializer = StaffUpdateSerializer(profile, data=request.data, partial=True)
            get_user_model().objects.select_for_update().get(pk=profile.user_id)
            serializer.is_valid(raise_exception=True)
            if profile.role == "manager" and serializer.validated_data.get("role") == "staff":
                if not StoreMembership.objects.filter(store=store, role="manager", is_active=True, user__is_active=True).exclude(pk=profile.pk).exists():
                    raise ValidationError("最後の有効なマネージャーの権限は変更できません。")
                StoreInvitation.objects.filter(store=store, invited_by=profile.user, status="pending").update(status="revoked", responded_at=timezone.now())
            profile = serializer.save()
            audit_membership(store, profile.user, request.user, "updated", profile.role)
        return Response(StaffSerializer(profile).data)

    def destroy(self, request, pk=None):
        with transaction.atomic():
            store = Store.objects.select_for_update().get(pk=get_user_store(request).pk)
            require_manager(request.user, store)
            try:
                profile = StoreMembership.objects.select_related("user").get(
                    user__profile__pk=pk, store=store, is_active=True,
                )
            except StoreMembership.DoesNotExist:
                return Response(status=status.HTTP_404_NOT_FOUND)
            if profile.user == request.user:
                return Response(
                    {"detail": "自分自身は削除できません"},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if profile.role == UserProfile.Role.MANAGER:
                active_manager_count = StoreMembership.objects.filter(
                    store=store,
                    role=UserProfile.Role.MANAGER,
                    is_active=True,
                    user__is_active=True,
                ).count()
                if active_manager_count <= 1:
                    return Response(
                        {"detail": "最後の有効なマネージャーは削除できません"},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
            profile.is_active = False
            profile.settlement_permissions = []
            profile.save(update_fields=["is_active", "settlement_permissions", "updated_at"])
            StoreInvitation.objects.filter(store=store, recipient=profile.user, status="pending").update(status="revoked", responded_at=timezone.now())
            # Invitations issued by a removed manager must not become grants later.
            StoreInvitation.objects.filter(store=store, invited_by=profile.user, status="pending").update(status="revoked", responded_at=timezone.now())
            audit_membership(store, profile.user, request.user, "removed", profile.role)
        return Response(status=status.HTTP_204_NO_CONTENT)


class CourseViewSet(viewsets.ModelViewSet):
    permission_classes = [IsAuthenticated, IsManagerOrStaffReadOnlyManagerWrite]
    queryset = Course.objects.order_by("id")
    serializer_class = CourseSerializer

    def get_queryset(self):
        store = get_user_store(self.request)
        return super().get_queryset().filter(store=store)

    def get_serializer_context(self):
        context = super().get_serializer_context()
        context["store"] = get_user_store(self.request)
        return context

    def perform_create(self, serializer):
        serializer.save(store=get_user_store(self.request))

    def destroy(self, request, *args, **kwargs):
        instance = self.get_object()
        try:
            self.perform_destroy(instance)
        except ProtectedError:
            return Response(
                {"detail": "このコースは予約で使用されているため削除できません"},
                status=status.HTTP_409_CONFLICT,
            )
        return Response(status=status.HTTP_204_NO_CONTENT)


class StorePhoneNumberViewSet(viewsets.ModelViewSet):
    permission_classes = [IsAuthenticated, IsPlatformAdmin]
    queryset = StorePhoneNumber.objects.order_by("id")
    serializer_class = StorePhoneNumberSerializer

    def get_queryset(self):
        store = get_user_store(self.request)
        return super().get_queryset().filter(store=store)

    def perform_create(self, serializer):
        serializer.save(store=get_user_store(self.request))

    def destroy(self, request, *args, **kwargs):
        # 削除は使わない。無効化は PATCH is_active=False で行う
        return Response(
            {"detail": "削除は使用できません。無効化してください"},
            status=status.HTTP_405_METHOD_NOT_ALLOWED,
        )


class OptionViewSet(viewsets.ModelViewSet):
    permission_classes = [IsAuthenticated, IsManagerOrStaffReadOnlyManagerWrite]
    queryset = Option.objects.order_by("id")
    serializer_class = OptionSerializer

    def get_queryset(self):
        store = get_user_store(self.request)
        return super().get_queryset().filter(store=store)

    def perform_create(self, serializer):
        serializer.save(store=get_user_store(self.request))

    def destroy(self, request, *args, **kwargs):
        instance = self.get_object()
        try:
            self.perform_destroy(instance)
        except ProtectedError:
            return Response(
                {"detail": "このオプションは予約で使用されているため削除できません"},
                status=status.HTTP_409_CONFLICT,
            )
        return Response(status=status.HTTP_204_NO_CONTENT)


class RoomViewSet(viewsets.ModelViewSet):
    permission_classes = [IsAuthenticated, IsOperatorOrCastReadOnlyManagerWrite]
    queryset = Room.objects.order_by("sort_order")
    serializer_class = RoomSerializer

    def get_queryset(self):
        store = get_user_store(self.request)
        return super().get_queryset().filter(store=store)

    def perform_create(self, serializer):
        serializer.save(store=get_user_store(self.request))

    def destroy(self, request, *args, **kwargs):
        instance = self.get_object()
        try:
            self.perform_destroy(instance)
        except ProtectedError:
            return Response(
                {"detail": "このルームは予約やシフトで使用されているため削除できません"},
                status=status.HTTP_409_CONFLICT,
            )
        return Response(status=status.HTTP_204_NO_CONTENT)


class AreaViewSet(viewsets.ModelViewSet):
    """Store-owned area master. Only managers can mutate it."""

    permission_classes = [IsAuthenticated, IsManagerOrStaffReadOnlyManagerWrite]
    queryset = Area.objects.order_by("sort_order", "name", "id")
    serializer_class = AreaSerializer

    def get_queryset(self):
        return super().get_queryset().filter(store=get_user_store(self.request))

    def get_serializer_context(self):
        context = super().get_serializer_context()
        if self.request.user.is_authenticated:
            context["store"] = get_user_store(self.request)
        return context

    def perform_create(self, serializer):
        serializer.save(store=get_user_store(self.request))

    def destroy(self, request, *args, **kwargs):
        instance = self.get_object()
        if instance.rooms.exists() or instance.cast_preferences.exists() or instance.shift_assignments.exists():
            return Response(
                {"detail": "部屋・希望エリア・シフトで使用中のエリアは削除できません。先に紐づけ先を変更してください。"},
                status=status.HTTP_409_CONFLICT,
            )
        if instance.sales_orders.exists():
            return Response(
                {"detail": "売上履歴に使用されているエリアは削除できません。今後使わない場合は無効化してください。"},
                status=status.HTTP_409_CONFLICT,
            )
        return super().destroy(request, *args, **kwargs)


class ExtensionViewSet(viewsets.ModelViewSet):
    permission_classes = [IsAuthenticated, IsManagerOrStaffReadOnlyManagerWrite]
    queryset = Extension.objects.order_by("sort_order", "id")
    serializer_class = ExtensionSerializer

    def get_queryset(self):
        store = get_user_store(self.request)
        return super().get_queryset().filter(store=store)

    def perform_create(self, serializer):
        serializer.save(store=get_user_store(self.request))

    def destroy(self, request, *args, **kwargs):
        instance = self.get_object()
        try:
            self.perform_destroy(instance)
        except ProtectedError:
            return Response(
                {"detail": "この延長は使用されているため削除できません"},
                status=status.HTTP_409_CONFLICT,
            )
        return Response(status=status.HTTP_204_NO_CONTENT)


class NominationFeeViewSet(viewsets.ModelViewSet):
    permission_classes = [IsAuthenticated, IsManagerOrStaffReadOnlyManagerWrite]
    queryset = NominationFee.objects.order_by("sort_order", "id")
    serializer_class = NominationFeeSerializer

    def get_queryset(self):
        store = get_user_store(self.request)
        return super().get_queryset().filter(store=store)

    def perform_create(self, serializer):
        serializer.save(store=get_user_store(self.request))

    def destroy(self, request, *args, **kwargs):
        instance = self.get_object()
        try:
            self.perform_destroy(instance)
        except ProtectedError:
            return Response(
                {"detail": "この指名料は使用されているため削除できません"},
                status=status.HTTP_409_CONFLICT,
            )
        return Response(status=status.HTTP_204_NO_CONTENT)


class DiscountViewSet(viewsets.ModelViewSet):
    permission_classes = [IsAuthenticated, IsManagerOrStaffReadOnlyManagerWrite]
    queryset = Discount.objects.order_by("sort_order", "id")
    serializer_class = DiscountSerializer

    def get_queryset(self):
        store = get_user_store(self.request)
        return super().get_queryset().filter(store=store)

    def perform_create(self, serializer):
        serializer.save(store=get_user_store(self.request))

    def destroy(self, request, *args, **kwargs):
        instance = self.get_object()
        try:
            self.perform_destroy(instance)
        except ProtectedError:
            return Response(
                {"detail": "この割引は使用されているため削除できません"},
                status=status.HTTP_409_CONFLICT,
            )
        return Response(status=status.HTTP_204_NO_CONTENT)


class MediumViewSet(viewsets.ModelViewSet):
    permission_classes = [IsAuthenticated, IsManagerOrStaffReadOnlyManagerWrite]
    queryset = Medium.objects.order_by("sort_order", "id")
    serializer_class = MediumSerializer

    def get_queryset(self):
        store = get_user_store(self.request)
        return super().get_queryset().filter(store=store)

    def perform_create(self, serializer):
        serializer.save(store=get_user_store(self.request))

    def destroy(self, request, *args, **kwargs):
        instance = self.get_object()
        try:
            self.perform_destroy(instance)
        except ProtectedError:
            return Response(
                {"detail": "この媒体は使用されているため削除できません"},
                status=status.HTTP_409_CONFLICT,
            )
        return Response(status=status.HTTP_204_NO_CONTENT)


# ──────────────────────────────────────
# CastExpense — manager only
# ──────────────────────────────────────

class CastExpenseViewSet(viewsets.ModelViewSet):
    """雑費（キャスト控除）の CRUD — manager のみ"""
    permission_classes = [IsAuthenticated, IsManagerOrStaffReadOnlyManagerWrite]
    queryset = CastExpense.objects.select_related("cast").order_by("-date", "cast", "id")
    serializer_class = CastExpenseSerializer
    filterset_fields = {
        "date": ["exact", "gte", "lte"],
        "cast": ["exact"],
    }
    ordering_fields = ["date", "cast"]
    ordering = ["-date", "cast"]

    def get_queryset(self):
        store = get_user_store(self.request)
        return super().get_queryset().filter(store=store)

    def get_serializer_context(self):
        context = super().get_serializer_context()
        context["store"] = get_user_store(self.request)
        return context

    def check_manager(self, request):
        profile = get_request_profile(request)
        if profile is None or profile.role != "manager":
            from rest_framework.exceptions import PermissionDenied
            raise PermissionDenied("この操作はマネージャーのみ利用可能です")

    def create(self, request, *args, **kwargs):
        self.check_manager(request)
        return super().create(request, *args, **kwargs)

    def update(self, request, *args, **kwargs):
        self.check_manager(request)
        return super().update(request, *args, **kwargs)

    def partial_update(self, request, *args, **kwargs):
        self.check_manager(request)
        return super().partial_update(request, *args, **kwargs)

    def destroy(self, request, *args, **kwargs):
        self.check_manager(request)
        return super().destroy(request, *args, **kwargs)

    def perform_create(self, serializer):
        store = get_user_store(self.request)
        with transaction.atomic():
            store = Store.objects.select_for_update().get(pk=store.pk)
            _require_daily_settlement_open(store, serializer.validated_data["date"])
            serializer.save(store=store)

    def perform_update(self, serializer):
        store = get_user_store(self.request)
        with transaction.atomic():
            store = Store.objects.select_for_update().get(pk=store.pk)
            _require_daily_settlement_open(store, serializer.instance.date)
            _require_daily_settlement_open(
                store,
                serializer.validated_data.get("date", serializer.instance.date),
            )
            serializer.save()

    def perform_destroy(self, instance):
        with transaction.atomic():
            store = Store.objects.select_for_update().get(pk=instance.store_id)
            _require_daily_settlement_open(store, instance.date)
            super().perform_destroy(instance)


# ──────────────────────────────────────
# CastExpenseTemplate — manager only（固定雑費テンプレ）
# ──────────────────────────────────────

@method_decorator(transaction.atomic, name="dispatch")
class CastExpenseTemplateViewSet(viewsets.ModelViewSet):
    """キャスト別固定雑費テンプレの CRUD — manager のみ。削除は不可（is_activeで無効化）"""
    permission_classes = [IsAuthenticated, IsManager]
    http_method_names = ["get", "post", "patch", "head", "options"]
    queryset = CastExpenseTemplate.objects.select_related("cast").order_by("cast", "-is_active", "id")
    serializer_class = CastExpenseTemplateSerializer
    filterset_fields = {
        "cast": ["exact"],
        "is_active": ["exact"],
    }

    def get_queryset(self):
        store = get_user_store(self.request)
        return super().get_queryset().filter(store=store)

    def check_manager(self, request):
        profile = get_request_profile(request)
        if profile is None or profile.role != "manager":
            from rest_framework.exceptions import PermissionDenied
            raise PermissionDenied("この操作はマネージャーのみ利用可能です")

    def create(self, request, *args, **kwargs):
        self.check_manager(request)
        return super().create(request, *args, **kwargs)

    def update(self, request, *args, **kwargs):
        self.check_manager(request)
        Store.objects.select_for_update().get(pk=get_user_store(request).pk)
        return super().update(request, *args, **kwargs)

    def partial_update(self, request, *args, **kwargs):
        self.check_manager(request)
        return super().partial_update(request, *args, **kwargs)

    def perform_create(self, serializer):
        serializer.validated_data.pop("expected_updated_at", None)
        instance = serializer.save(store=get_user_store(self.request))
        CastExpenseTemplateHistory.objects.create(
            template=instance, cast=instance.cast,
            name=instance.name, amount=instance.amount, memo=instance.memo,
            is_active=instance.is_active,
            action=CastExpenseTemplateHistory.Action.CREATE,
            edited_by=self.request.user,
        )

    def perform_update(self, serializer):
        expected = serializer.validated_data.pop("expected_updated_at", None)
        self._check_revision(serializer.instance, expected)
        self._preserve_current(serializer.instance)
        previous_is_active = serializer.instance.is_active
        instance = serializer.save()
        if "is_active" in serializer.validated_data and instance.is_active != previous_is_active:
            action = (
                CastExpenseTemplateHistory.Action.ACTIVATE
                if instance.is_active
                else CastExpenseTemplateHistory.Action.DEACTIVATE
            )
        else:
            action = CastExpenseTemplateHistory.Action.UPDATE
        CastExpenseTemplateHistory.objects.create(
            template=instance, cast=instance.cast,
            name=instance.name, amount=instance.amount, memo=instance.memo,
            is_active=instance.is_active,
            action=action,
            edited_by=self.request.user,
        )

    def _check_revision(self, instance, expected):
        if expected is not None and expected != instance.updated_at:
            from rest_framework.exceptions import APIException
            error = APIException("雑費設定が更新されています。一覧を読み直して確認してください。")
            error.status_code = 409
            raise error

    def _record(self, instance, action):
        return CastExpenseTemplateHistory.objects.create(
            template=instance, cast=instance.cast, name=instance.name,
            amount=instance.amount, memo=instance.memo, is_active=instance.is_active,
            action=action, edited_by=self.request.user,
        )

    def _preserve_current(self, instance):
        # Legacy/admin-created templates may have no matching recorded state.
        latest = instance.history.order_by("-edited_at", "-pk").first()
        fields = ("cast_id", "name", "amount", "memo", "is_active")
        if latest is None or any(getattr(latest, key) != getattr(instance, key) for key in fields):
            self._record(instance, CastExpenseTemplateHistory.Action.BASELINE)

    @extend_schema(request=CastExpenseRestoreSerializer, responses=CastExpenseTemplateSerializer)
    @action(detail=True, methods=["post"])
    def restore(self, request, pk=None):
        self.check_manager(request)
        Store.objects.select_for_update().get(pk=get_user_store(request).pk)
        instance = self.get_object()
        data = CastExpenseRestoreSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        self._check_revision(instance, data.validated_data["expected_updated_at"])
        history = get_object_or_404(
            CastExpenseTemplateHistory, pk=data.validated_data["history_id"],
            template=instance, cast=instance.cast,
        )
        fields = ("name", "amount", "memo", "is_active")
        if any(getattr(instance, key) != getattr(history, key) for key in fields):
            self._preserve_current(instance)
            for key in fields:
                setattr(instance, key, getattr(history, key))
            instance.save(update_fields=[*fields, "updated_at"])
            self._record(instance, CastExpenseTemplateHistory.Action.RESTORE)
        return Response(self.get_serializer(instance).data)


class CastExpenseTemplateHistoryViewSet(viewsets.ReadOnlyModelViewSet):
    """固定雑費テンプレ履歴の閲覧 — manager のみ"""
    permission_classes = [IsAuthenticated, IsManager]
    serializer_class = CastExpenseTemplateHistorySerializer
    queryset = CastExpenseTemplateHistory.objects.select_related("cast", "edited_by").order_by("-edited_at", "-pk")
    filterset_fields = {
        "template": ["exact"],
        "cast": ["exact"],
    }

    def get_queryset(self):
        store = get_user_store(self.request)
        return super().get_queryset().filter(cast__store=store)

    def list(self, request, *args, **kwargs):
        self.check_manager(request)
        return super().list(request, *args, **kwargs)

    def retrieve(self, request, *args, **kwargs):
        self.check_manager(request)
        return super().retrieve(request, *args, **kwargs)

    def check_manager(self, request):
        profile = get_request_profile(request)
        if profile is None or profile.role != "manager":
            from rest_framework.exceptions import PermissionDenied
            raise PermissionDenied("この操作はマネージャーのみ利用可能です")


# ──────────────────────────────────────
# CastDailyCheckout — manager only（退勤提出の閲覧/確認, Phase 3-A）
# ──────────────────────────────────────

@method_decorator(transaction.atomic, name="dispatch")
class CastCheckoutViewSet(viewsets.ModelViewSet):
    """退勤提出一覧/詳細の閲覧 + manager_memo編集 + 確認/差戻し/未確認に戻す — manager のみ。
    提出自体はキャスト側 CastCheckoutView からのみ行う（create/delete はここでは提供しない）。"""
    permission_classes = [IsAuthenticated, SettlementAccess]
    settlement_actions = {
        "list": "view", "retrieve": "view", "review": "confirm",
        "register_by_store": "confirm", "return_to_cast": "correct",
        "reset_to_submitted": "correct", "cash_receipt_correction": "correct",
        "office_payment": "pay",
    }
    http_method_names = ["get", "post", "patch", "head", "options"]
    queryset = (
        CastDailyCheckout.objects
        .select_related("cast", "room", "reviewed_by")
        .prefetch_related("expense_snapshots", "cash_corrections__corrected_by")
        .order_by("-date", "cast")
    )
    serializer_class = CastDailyCheckoutSerializer
    filterset_fields = {
        "date": ["exact", "gte", "lte"],
        "cast": ["exact"],
        "status": ["exact"],
    }

    def get_queryset(self):
        self.check_manager(self.request)
        store = get_user_store(self.request)
        if self.request.method not in ("GET", "HEAD", "OPTIONS"):
            Store.objects.select_for_update().get(pk=store.pk)
        return super().get_queryset().filter(store=store)

    def check_manager(self, request):
        self.check_permissions(request)

    def partial_update(self, request, *args, **kwargs):
        # manager_memo以外はserializerのread_only_fieldsで書き込み不可
        self.check_manager(request)
        return super().partial_update(request, *args, **kwargs)

    def create(self, request, *args, **kwargs):
        # POST は detail action（確認・事務所払い）のみ。空の退勤提出は作らせない。
        raise MethodNotAllowed("POST")

    @extend_schema(request=OpenApiTypes.OBJECT, responses=CastDailyCheckoutSerializer)
    @action(detail=False, methods=["post"], url_path="register-by-store")
    def register_by_store(self, request):
        self.check_manager(request)
        if request.data.get("date") != settlement_today(get_user_store(request)).isoformat():
            require_grant(request, "correct")
        from .services.checkout_registration import register_by_store
        instance, created = register_by_store(get_user_store(request), request.user, request.data)
        return Response(CastDailyCheckoutSerializer(instance).data, status=201 if created else 200)

    @action(detail=True, methods=["post"])
    def review(self, request, pk=None):
        """確認済みにする"""
        self.check_manager(request)
        instance = self.get_object()
        memo = request.data.get("manager_memo")
        if memo is not None:
            instance.manager_memo = memo
        instance.status = CastDailyCheckout.Status.REVIEWED
        instance.reviewed_at = timezone.now()
        instance.reviewed_by = request.user
        instance.save(update_fields=["manager_memo", "status", "reviewed_at", "reviewed_by", "updated_at"])
        return Response(CastDailyCheckoutSerializer(instance).data)

    @action(detail=True, methods=["post"])
    def return_to_cast(self, request, pk=None):
        """差戻し（キャストが再提出できる状態に戻す）"""
        self.check_manager(request)
        instance = self.get_object()
        memo = request.data.get("manager_memo")
        if memo is not None:
            instance.manager_memo = memo
        instance.status = CastDailyCheckout.Status.RETURNED
        instance.reviewed_at = timezone.now()
        instance.reviewed_by = request.user
        instance.save(update_fields=["manager_memo", "status", "reviewed_at", "reviewed_by", "updated_at"])
        return Response(CastDailyCheckoutSerializer(instance).data)

    @action(detail=True, methods=["post"])
    def reset_to_submitted(self, request, pk=None):
        """確認済み/差戻しを未確認（提出済み）に戻す"""
        self.check_manager(request)
        instance = self.get_object()
        instance.status = CastDailyCheckout.Status.SUBMITTED
        instance.reviewed_at = None
        instance.reviewed_by = None
        instance.save(update_fields=["status", "reviewed_at", "reviewed_by", "updated_at"])
        return Response(CastDailyCheckoutSerializer(instance).data)

    @action(detail=True, methods=["patch"], url_path="cash-settlement")
    def cash_settlement(self, request, pk=None):
        """運営だけが、ルーム現金・返金・メモを退勤精算に追記する。"""
        self.check_manager(request)
        instance = self.get_object()
        from .services.settlement_policy import require_legacy_handover
        require_legacy_handover(instance)
        audit_fields = ("room_cash_taken_amount", "actual_take_home_amount", "office_cash_paid_amount", "cash_returned_to_room_amount", "room_id")
        before_cash = {field: getattr(instance, field) for field in audit_fields}
        if any(field in request.data for field in ("room_cash_taken_amount", "cash_returned_to_room_amount", "room")):
            _require_daily_settlement_open(instance.store, instance.date)
        if "room_cash_taken_amount" in request.data and instance.room_cash_taken_amount:
            from .services.checkout_cash_correction import require_current_checkout, validate_cash_correction
            validate_cash_correction(request.data)
            require_current_checkout(instance, request.data.get("expected_updated_at"))
        numeric_fields = (
            "room_cash_taken_amount",
            "cash_returned_to_room_amount",
        )
        updates = []
        for field in numeric_fields:
            if field not in request.data:
                continue
            try:
                value = int(request.data[field] or 0)
            except (TypeError, ValueError):
                return Response({"detail": f"{field} の形式が不正です"}, status=status.HTTP_400_BAD_REQUEST)
            if value < 0:
                return Response({"detail": "金額は0以上で入力してください"}, status=status.HTTP_400_BAD_REQUEST)
            setattr(instance, field, value)
            updates.append(field)
        if "room_cash_taken_amount" in updates:
            settlement = _checkout_settlement(instance)
            available_amount = (
                settlement["carryover_opening_amount"]
                + settlement["compensation_amount"]
                - instance.office_cash_paid_amount
            )
            if instance.room_cash_taken_amount > max(0, available_amount):
                return Response(
                    {"detail": "受取可能額を超える金額は入力できません"},
                    status=status.HTTP_400_BAD_REQUEST,
                )
        if "room" in request.data:
            room_id = request.data["room"]
            if room_id in (None, ""):
                instance.room = None
            else:
                room = Room.objects.filter(id=room_id, store=instance.store).first()
                if room is None:
                    return Response({"detail": "対象ルームが見つかりません"}, status=status.HTTP_400_BAD_REQUEST)
                instance.room = room
            updates.append("room")
        if "manager_memo" in request.data:
            instance.manager_memo = request.data.get("manager_memo") or ""
            updates.append("manager_memo")
        if not updates:
            return Response({"detail": "更新する精算項目を指定してください"}, status=status.HTTP_400_BAD_REQUEST)
        if "room_cash_taken_amount" in updates:
            instance.actual_take_home_amount = instance.room_cash_taken_amount
            updates.append("actual_take_home_amount")
        instance._cash_recorded_by_id = request.user.pk
        instance.save(update_fields=[*updates, "updated_at"])
        after_cash = {field: getattr(instance, field) for field in audit_fields}
        if before_cash != after_cash:
            from .models import CastCheckoutCashCorrection
            reason = request.data.get("reason") or request.data.get("manager_memo") or "店舗による現金精算入力"
            CastCheckoutCashCorrection.objects.create(checkout=instance, before=before_cash, after=after_cash, reason=str(reason)[:500], corrected_by=request.user)
            instance._prefetched_objects_cache = {}
        return Response(CastDailyCheckoutSerializer(instance).data)

    @extend_schema(request=OpenApiTypes.OBJECT, responses=CastDailyCheckoutSerializer)
    @action(detail=True, methods=["patch"], url_path="cash-receipt-correction")
    def cash_receipt_correction(self, request, pk=None):
        """既に取消済みの日も含め、実受渡額だけを理由付きで訂正する。"""
        self.check_manager(request)
        instance = self.get_object()
        from .services.settlement_policy import require_legacy_handover
        require_legacy_handover(instance)
        instance = CastDailyCheckout.objects.select_for_update().get(pk=instance.pk, store=instance.store)
        _require_daily_settlement_open(instance.store, instance.date)
        from .services.checkout_cash_correction import require_current_checkout, validate_cash_correction, correct_cash_receipt
        amount, reason = validate_cash_correction(request.data)
        require_current_checkout(instance, request.data.get("expected_updated_at"))
        correct_cash_receipt(instance, amount, reason, request.user)
        if "manager_memo" in request.data:
            memo = request.data["manager_memo"]
            if not isinstance(memo, str):
                raise ValidationError("管理者メモは文字列で入力してください。")
            instance.manager_memo = memo
            instance.save(update_fields=["manager_memo", "updated_at"])
        return Response(CastDailyCheckoutSerializer(instance).data)

    @action(detail=True, methods=["post"], url_path="office-payment")
    def office_payment(self, request, pk=None):
        """事務所で渡した現金を、後から消えない受取履歴として記録する。"""
        self.check_manager(request)
        instance = self.get_object()
        from .services.settlement_policy import require_legacy_handover
        require_legacy_handover(instance)
        try:
            amount = int(request.data.get("amount") or 0)
        except (TypeError, ValueError):
            return Response({"detail": "金額の形式が不正です"}, status=status.HTTP_400_BAD_REQUEST)
        if amount <= 0:
            return Response({"detail": "金額は1円以上で入力してください"}, status=status.HTTP_400_BAD_REQUEST)
        raw_date = request.data.get("received_on")
        if raw_date:
            try:
                received_on = date_type.fromisoformat(raw_date)
            except ValueError:
                return Response({"detail": "受取日の形式が不正です"}, status=status.HTTP_400_BAD_REQUEST)
        else:
            received_on = business_date_for_datetime(timezone.now(), instance.store.timezone)

        if received_on != settlement_today(instance.store):
            require_grant(request, "correct")
        with transaction.atomic():
            instance = (
                CastDailyCheckout.objects.select_for_update()
                .select_related("cast")
                .prefetch_related("expense_snapshots")
                .get(pk=instance.pk)
            )
            if amount > max(0, _checkout_settlement(instance)["carryover_closing_amount"]):
                return Response(
                    {"detail": "未受取残を超える金額は記録できません"},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            CastOfficeCashReceipt.objects.create(
                store=instance.store,
                cast=instance.cast,
                checkout=instance,
                amount=amount,
                received_on=received_on,
                memo=request.data.get("memo", "") or "",
                recorded_by=request.user,
            )
            instance.office_cash_paid_amount += amount
            instance.save(update_fields=["office_cash_paid_amount", "updated_at"])

        return Response(CastDailyCheckoutSerializer(instance).data, status=status.HTTP_201_CREATED)

    @action(detail=False, methods=["get", "post"], url_path="room-cash")
    def room_cash(self, request):
        """ルーム現金状況の参照と実残カウントの記録。"""
        self.check_manager(request)
        raw_date = request.data.get("date") if request.method == "POST" else request.query_params.get("date")
        try:
            target_date = date_type.fromisoformat(raw_date) if raw_date else business_date_for_datetime(
                timezone.now(), get_user_store(request).timezone,
            )
        except ValueError:
            return Response({"detail": "日付の形式が不正です"}, status=status.HTTP_400_BAD_REQUEST)
        store = get_user_store(request)
        # All cash-source saves take this same lock. The count and its source
        # snapshot are therefore one consistent instant, including on GET.
        Store.objects.select_for_update().get(pk=store.pk)
        if request.method == "POST":
            from .services.room_cash import save_room_cash_checkpoint, save_room_cash_collection
            operation = request.data.get("operation", "count")
            if operation == "count":
                save_room_cash_checkpoint(store, target_date, request.data, request.user)
            else:
                save_room_cash_collection(store, target_date, request.data, request.user)
        return Response({"date": target_date.isoformat(), "rooms": _room_cash_summary(store, target_date)})

    @action(detail=False, methods=["get"])
    def export_csv(self, request):
        """GET /api/cast-checkouts/export_csv/?date=&cast=&status= — 一覧と同じ絞り込みでCSV出力（manager限定）"""
        self.check_manager(request)
        queryset = self.filter_queryset(self.get_queryset())

        output = io.StringIO()
        output.write("﻿")  # BOM
        writer = csv.writer(output)
        writer.writerow([
            "日付", "キャスト名", "ステータス", "DONE件数", "売上", "給与見込み",
            "実際の持ち帰り金額", "提出日時", "確認者", "確認日時", "manager_memo", "cast_memo",
        ])
        from .utils.csv_safe import sanitize_csv_row
        for c in queryset:
            values = CastDailyCheckoutSerializer(c).data
            writer.writerow(sanitize_csv_row([
                c.date.isoformat(),
                c.cast.name,
                c.get_status_display(),
                values['done_count'],
                values['total_sales'],
                values['estimated_pay'],
                c.actual_take_home_amount if c.cash_handover_recorded else "未記録（後日経理確認）",
                c.submitted_at.strftime("%Y-%m-%d %H:%M") if c.submitted_at else "",
                c.reviewed_by.username if c.reviewed_by else "",
                c.reviewed_at.strftime("%Y-%m-%d %H:%M") if c.reviewed_at else "",
                c.manager_memo,
                c.cast_memo,
            ]))

        resp = HttpResponse(output.getvalue(), content_type="text/csv; charset=utf-8")
        resp["Content-Disposition"] = 'attachment; filename="cast_checkouts.csv"'
        return resp


# ──────────────────────────────────────
# CastAdjustment — 調整金台帳（Phase 3-E）
# manager: 自店舗の調整金 CRUD + 未解消/解消/無効化。
# cast: 自分の分のみ閲覧（作成/編集/解消/無効化は不可）。
# 給与確定・支払い処理・DailySettlementView・CastDailyCheckoutの給与計算には一切接続しない。
# ──────────────────────────────────────

class CastAdjustmentViewSet(SettlementWriteLock, viewsets.ModelViewSet):
    """調整金台帳の CRUD — manager のみ。削除は不可（無効化=VOIDで対応）。"""
    permission_classes = [IsAuthenticated, SettlementAccess]
    settlement_actions = {
        "list": "adjust", "retrieve": "adjust", "create": "adjust",
        "partial_update": "adjust", "resolve": "adjust", "void": "adjust",
    }
    http_method_names = ["get", "post", "patch", "head", "options"]
    queryset = (
        CastAdjustment.objects
        .select_related("cast", "created_by", "resolved_by", "source_checkout", "source_order")
        .order_by("-date", "-created_at")
    )
    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            gate = switch(get_user_store(request))
            if gate and gate.kind == "enable":
                from rest_framework.exceptions import ValidationError
                raise ValidationError("繰越利用中は日給一覧から調整金を記録してください。")

    serializer_class = CastAdjustmentSerializer
    filterset_fields = {
        "date": ["exact", "gte", "lte"],
        "cast": ["exact"],
        "status": ["exact"],
    }
    ordering_fields = ["date", "cast"]
    ordering = ["-date", "-created_at"]

    def get_queryset(self):
        self.check_manager(self.request)
        store = get_user_store(self.request)
        return super().get_queryset().filter(store=store)

    def check_manager(self, request):
        self.check_permissions(request)

    def create(self, request, *args, **kwargs):
        self.check_manager(request)
        return super().create(request, *args, **kwargs)

    def partial_update(self, request, *args, **kwargs):
        self.check_manager(request)
        instance = self.get_object()
        if "expected_updated_at" in request.data:
            if (instance.status != CastAdjustment.Status.OPEN or
                    request.data["expected_updated_at"] != instance.updated_at.isoformat()):
                return Response({"detail": "明細が変更されました。一覧を再読み込みしてください。"}, status=409)
            _require_daily_settlement_open(instance.store, instance.date)
        # 未解消（OPEN）以外は、メモ以外の変更を認めない（解消/無効化後の履歴を保護するため）
        if instance.status != CastAdjustment.Status.OPEN:
            non_memo_fields = [f for f in request.data.keys() if f != "memo"]
            if non_memo_fields:
                return Response(
                    {"detail": "未解消（OPEN）のもののみメモ以外を編集できます"},
                    status=status.HTTP_400_BAD_REQUEST,
                )
        return super().partial_update(request, *args, **kwargs)

    def perform_create(self, serializer):
        if self.request.data.get("from_daily_list"):
            _require_daily_settlement_open(get_user_store(self.request), serializer.validated_data["date"])
        serializer.save(store=get_user_store(self.request), created_by=self.request.user)

    @action(detail=True, methods=["post"])
    def resolve(self, request, pk=None):
        """未解消(OPEN) → 解消済み(RESOLVED)。resolved_by/resolved_at/resolved_memoを記録する。"""
        self.check_manager(request)
        instance = self.get_object()
        if instance.status != CastAdjustment.Status.OPEN:
            return Response(
                {"detail": "未解消のもののみ解消済みにできます"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        instance.status = CastAdjustment.Status.RESOLVED
        instance.resolved_by = request.user
        instance.resolved_at = timezone.now()
        instance.resolved_memo = request.data.get("resolved_memo", "") or ""
        instance.save(update_fields=["status", "resolved_by", "resolved_at", "resolved_memo", "updated_at"])
        return Response(CastAdjustmentSerializer(instance).data)

    @action(detail=True, methods=["post"])
    def void(self, request, pk=None):
        """OPEN/RESOLVED → 無効化(VOID)。resolved_by/resolved_atは無効化した操作者/日時として記録する。"""
        self.check_manager(request)
        instance = self.get_object()
        if instance.status == CastAdjustment.Status.VOID:
            return Response(
                {"detail": "すでに無効化されています"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        instance.status = CastAdjustment.Status.VOID
        instance.resolved_by = request.user
        instance.resolved_at = timezone.now()
        memo = request.data.get("resolved_memo")
        if memo is not None:
            instance.resolved_memo = memo
        instance.save(update_fields=["status", "resolved_by", "resolved_at", "resolved_memo", "updated_at"])
        return Response(CastAdjustmentSerializer(instance).data)

    @action(detail=False, methods=["get"])
    def export_csv(self, request):
        """GET /api/cast-adjustments/export_csv/?date=&cast=&status= — 一覧と同じ絞り込みでCSV出力（manager限定）"""
        self.check_manager(request)
        queryset = self.filter_queryset(self.get_queryset())

        output = io.StringIO()
        output.write("﻿")  # BOM
        writer = csv.writer(output)
        writer.writerow([
            "日付", "キャスト名", "タイトル", "金額", "ステータス", "メモ",
            "作成者", "作成日時", "解消者", "解消日時", "解消メモ",
            "source_type", "source_checkout_id", "source_order_id",
        ])
        from .utils.csv_safe import sanitize_csv_row
        for a in queryset:
            writer.writerow(sanitize_csv_row([
                a.date.isoformat(),
                a.cast.name,
                a.title,
                a.amount,
                a.get_status_display(),
                a.memo,
                a.created_by.username if a.created_by else "",
                a.created_at.strftime("%Y-%m-%d %H:%M") if a.created_at else "",
                a.resolved_by.username if a.resolved_by else "",
                a.resolved_at.strftime("%Y-%m-%d %H:%M") if a.resolved_at else "",
                a.resolved_memo,
                a.source_type,
                a.source_checkout_id or "",
                a.source_order_id or "",
            ]))

        resp = HttpResponse(output.getvalue(), content_type="text/csv; charset=utf-8")
        resp["Content-Disposition"] = 'attachment; filename="cast_adjustments.csv"'
        return resp


@document_object_api_view
class CastAdjustmentListView(APIView):
    """GET /api/cast/adjustments/ — cast本人の未解消調整金一覧+合計、解消済み履歴（直近分のみ）。
    Phase 3-E: 給与確定・支払い処理とは接続しない、閲覧専用（作成/編集/解消/無効化は不可）。"""

    def get(self, request):
        cast = getattr(request.user, "cast_profile", None)
        if cast is None:
            return Response(
                {"detail": "このユーザーにキャストが紐づいていません"},
                status=status.HTTP_403_FORBIDDEN,
            )

        from django.db.models import Sum

        qs = CastAdjustment.objects.filter(cast=cast).exclude(status=CastAdjustment.Status.VOID)
        open_qs = qs.filter(status=CastAdjustment.Status.OPEN).order_by("-date", "-created_at")
        resolved_qs = qs.filter(status=CastAdjustment.Status.RESOLVED).order_by("-resolved_at")[:20]

        open_total = open_qs.aggregate(total=Sum("amount"))["total"] or 0

        return Response({
            "open_total": open_total,
            "open": CastAdjustmentCastSerializer(open_qs, many=True).data,
            "resolved_recent": CastAdjustmentCastSerializer(resolved_qs, many=True).data,
        })


# ──────────────────────────────────────
# CastNote — ノート/施術マニュアル（Phase 4）
# 店舗がキャスト向けに出す施術マニュアル/接客メモ/店舗ルール/連絡事項/お知らせ記事。
# 既存のRoomink操作マニュアル機能（フロントエンド静的データ manualData.js）とは別物で、互いに影響しない。
# manager: 自店舗の記事 CRUD + 公開/下書き/アーカイブ + ピン留め。cast: 公開済み・自分向け可視性の記事のみ閲覧。
# ──────────────────────────────────────

class CastNoteViewSet(viewsets.ModelViewSet):
    """ノート/施術マニュアル — staffは閲覧のみ、managerはCRUD可能。"""
    permission_classes = [IsAuthenticated, IsManagerOrStaffReadOnlyManagerWrite]
    queryset = CastNote.objects.prefetch_related("target_casts").order_by(
        "-is_pinned", "sort_order", "pk",
    )
    serializer_class = CastNoteSerializer
    filterset_fields = {
        "status": ["exact"],
        "category": ["exact"],
        "is_pinned": ["exact"],
        "visibility": ["exact"],
    }
    search_fields = ["title", "body"]
    ordering = ["-is_pinned", "sort_order", "pk"]

    def get_queryset(self):
        store = get_user_store(self.request)
        return super().get_queryset().filter(store=store)

    def check_manager(self, request):
        profile = get_request_profile(request)
        if profile is None or profile.role != "manager":
            from rest_framework.exceptions import PermissionDenied
            raise PermissionDenied("この操作はマネージャーのみ利用可能です")

    def create(self, request, *args, **kwargs):
        self.check_manager(request)
        return super().create(request, *args, **kwargs)

    def perform_create(self, serializer):
        store = get_user_store(self.request)
        is_pinned = serializer.validated_data.get("is_pinned", False)
        current_max = CastNote.objects.filter(
            store=store,
            is_pinned=is_pinned,
        ).aggregate(max_order=Max("sort_order"))["max_order"] or 0
        instance = serializer.save(
            store=store,
            sort_order=current_max + 10,
            created_by=self.request.user,
            updated_by=self.request.user,
        )
        if instance.status == CastNote.Status.PUBLISHED and instance.published_at is None:
            instance.published_at = timezone.now()
            instance.save(update_fields=["published_at"])

    def partial_update(self, request, *args, **kwargs):
        self.check_manager(request)
        return super().partial_update(request, *args, **kwargs)

    def update(self, request, *args, **kwargs):
        self.check_manager(request)
        return super().update(request, *args, **kwargs)

    def perform_update(self, serializer):
        instance = serializer.save(updated_by=self.request.user)
        if instance.status == CastNote.Status.PUBLISHED and instance.published_at is None:
            instance.published_at = timezone.now()
            instance.save(update_fields=["published_at"])

    def destroy(self, request, *args, **kwargs):
        self.check_manager(request)
        return super().destroy(request, *args, **kwargs)

    @action(detail=True, methods=["post"])
    def move(self, request, pk=None):
        """同じピン留め区分内でノートを1件ずつ上下移動する。"""
        self.check_manager(request)
        direction = request.data.get("direction")
        if direction not in ("up", "down"):
            return Response(
                {"detail": "direction は up または down を指定してください"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        instance = self.get_object()
        with transaction.atomic():
            notes = list(
                CastNote.objects.select_for_update()
                .filter(store=instance.store, is_pinned=instance.is_pinned)
                .order_by("sort_order", "pk")
            )
            current_index = next(
                index for index, note in enumerate(notes) if note.pk == instance.pk
            )
            target_index = current_index - 1 if direction == "up" else current_index + 1
            if target_index < 0 or target_index >= len(notes):
                return Response({"moved": False})

            for index, note in enumerate(notes, start=1):
                note.sort_order = index * 10
            notes[current_index].sort_order, notes[target_index].sort_order = (
                notes[target_index].sort_order,
                notes[current_index].sort_order,
            )
            CastNote.objects.bulk_update(notes, ["sort_order"])

        instance.refresh_from_db()
        return Response({
            "moved": True,
            "note": CastNoteSerializer(instance, context={"request": request}).data,
        })

    @action(detail=True, methods=["post"])
    def place(self, request, pk=None):
        """ドラッグ操作で、同じピン留め区分内の指定記事の前後へ移動する。"""
        self.check_manager(request)
        position = request.data.get("position")
        if position not in ("before", "after"):
            return Response(
                {"detail": "position は before または after を指定してください"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            target_id = int(request.data.get("target_id"))
        except (TypeError, ValueError):
            return Response(
                {"detail": "target_id を指定してください"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        instance = self.get_object()
        if target_id == instance.pk:
            return Response({"moved": False})

        with transaction.atomic():
            notes = list(
                CastNote.objects.select_for_update()
                .filter(store=instance.store, is_pinned=instance.is_pinned)
                .order_by("sort_order", "pk")
            )
            original_ids = [note.pk for note in notes]
            moving_note = next(note for note in notes if note.pk == instance.pk)
            target_note = next((note for note in notes if note.pk == target_id), None)
            if target_note is None:
                return Response(
                    {"detail": "ピン留め記事と通常記事の間では移動できません"},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            notes.remove(moving_note)
            target_index = notes.index(target_note)
            if position == "after":
                target_index += 1
            notes.insert(target_index, moving_note)
            if [note.pk for note in notes] == original_ids:
                return Response({"moved": False})

            for index, note in enumerate(notes, start=1):
                note.sort_order = index * 10
            CastNote.objects.bulk_update(notes, ["sort_order"])

        instance.refresh_from_db()
        return Response({
            "moved": True,
            "note": CastNoteSerializer(instance, context={"request": request}).data,
        })

    @action(detail=True, methods=["post"])
    def publish(self, request, pk=None):
        """下書き/アーカイブ → 公開"""
        self.check_manager(request)
        instance = self.get_object()
        instance.status = CastNote.Status.PUBLISHED
        if instance.published_at is None:
            instance.published_at = timezone.now()
        instance.updated_by = request.user
        instance.save(update_fields=["status", "published_at", "updated_by", "updated_at"])
        return Response(CastNoteSerializer(instance).data)

    @action(detail=True, methods=["post"])
    def unpublish(self, request, pk=None):
        """公開 → 下書きに戻す"""
        self.check_manager(request)
        instance = self.get_object()
        instance.status = CastNote.Status.DRAFT
        instance.updated_by = request.user
        instance.save(update_fields=["status", "updated_by", "updated_at"])
        return Response(CastNoteSerializer(instance).data)

    @action(detail=True, methods=["post"])
    def archive(self, request, pk=None):
        """アーカイブへ移動"""
        self.check_manager(request)
        instance = self.get_object()
        instance.status = CastNote.Status.ARCHIVED
        instance.updated_by = request.user
        instance.save(update_fields=["status", "updated_by", "updated_at"])
        return Response(CastNoteSerializer(instance).data)

    @action(detail=True, methods=["post"])
    def pin(self, request, pk=None):
        self.check_manager(request)
        instance = self.get_object()
        instance.is_pinned = True
        instance.sort_order = (
            CastNote.objects.filter(store=instance.store, is_pinned=True)
            .aggregate(max_order=Max("sort_order"))["max_order"] or 0
        ) + 10
        instance.updated_by = request.user
        instance.save(update_fields=["is_pinned", "sort_order", "updated_by", "updated_at"])
        return Response(CastNoteSerializer(instance).data)

    @action(detail=True, methods=["post"])
    def unpin(self, request, pk=None):
        self.check_manager(request)
        instance = self.get_object()
        instance.is_pinned = False
        instance.sort_order = (
            CastNote.objects.filter(store=instance.store, is_pinned=False)
            .aggregate(max_order=Max("sort_order"))["max_order"] or 0
        ) + 10
        instance.updated_by = request.user
        instance.save(update_fields=["is_pinned", "sort_order", "updated_by", "updated_at"])
        return Response(CastNoteSerializer(instance).data)


@document_object_api_view
class CastNoteListView(APIView):
    """GET /api/cast/notes/ — cast本人がマイページから閲覧するノート一覧（公開済み・自分向け可視性のみ）。
    まずは一覧+本文同梱（フロント側でモーダル詳細表示する想定）。既読管理・コメント機能は今回対象外。"""

    def get(self, request):
        cast = getattr(request.user, "cast_profile", None)
        if cast is None:
            return Response(
                {"detail": "このユーザーにキャストが紐づいていません"},
                status=status.HTTP_403_FORBIDDEN,
            )

        qs = CastNote.objects.filter(
            store=cast.store,
            status=CastNote.Status.PUBLISHED,
            visibility__in=[CastNote.Visibility.CAST, CastNote.Visibility.ALL],
        ).filter(
            Q(target_casts__isnull=True) | Q(target_casts=cast),
        ).distinct().order_by("-is_pinned", "sort_order", "pk")

        category = request.query_params.get("category")
        if category:
            qs = qs.filter(category=category)

        categories = sorted({c for c in qs.exclude(category="").values_list("category", flat=True)})

        pinned = qs.filter(is_pinned=True)
        recent = qs.filter(is_pinned=False)[:50]

        return Response({
            "categories": categories,
            "pinned": CastNoteCastSerializer(pinned, many=True).data,
            "recent": CastNoteCastSerializer(recent, many=True).data,
        })


# ──────────────────────────────────────
# ShiftAssignment — 出勤確認アラート土台（Phase 3-F）
# 通知送信は行わない。DB変更なし（confirmed_at + 現在時刻から都度判定）。
# ──────────────────────────────────────

@document_object_api_view
class ShiftConfirmAlertsView(APIView):
    """GET /api/op/shift-confirm-alerts/ — 本日以降の未確認シフトのうち、開始2時間前を切ったものをアラートとして返す。
    manager/staff共通（ShiftList.vueと同じ店舗スコープ）。LINE/SMS/メール等の外部送信は一切行わない。
    Phase 4: 各アラートに通知ログの有無/最終状態を付与する（土台のみ。実送信は行わない）。"""

    permission_classes = [IsAuthenticated, IsManagerOrStaff]

    def get(self, request):
        store = get_user_store(request)
        now = timezone.now()
        today = timezone.localdate()
        date_str = request.query_params.get("date")
        selected_date = None
        if date_str is not None:
            try:
                selected_date = date_type.fromisoformat(date_str)
            except ValueError:
                return Response(
                    {"detail": "date の形式が不正です（YYYY-MM-DD）"},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        shifts = (
            ShiftAssignment.objects
            .filter(store=store, confirmed_at__isnull=True, is_absent=False)
            .select_related("cast", "room")
            .order_by("date", "start_day_offset", "start_time", "id")
        )
        shifts = shifts.filter(date=selected_date) if selected_date else shifts.filter(date__gte=today)

        shift_ids = [s.id for s in shifts]
        latest_logs = {}
        if shift_ids:
            for log in (
                ShiftConfirmNotificationLog.objects
                .filter(shift_assignment_id__in=shift_ids)
                .order_by("shift_assignment_id", "-created_at")
            ):
                key = (log.shift_assignment_id, log.alert_level)
                if key not in latest_logs:
                    latest_logs[key] = log

        alerts = []
        from .services.business_datetime import build_store_datetime, format_extended_time

        for s in shifts:
            start_dt = build_store_datetime(
                s.date, s.start_time, day_offset=s.start_day_offset,
                timezone_name=store.timezone,
            )
            end_dt = build_store_datetime(
                s.date, s.end_time, day_offset=s.end_day_offset,
                timezone_name=store.timezone,
            )
            # 日付指定はタイムライン用。終了済みのシフトを翌日以降まで警告しない。
            if selected_date and now >= end_dt:
                continue
            until_start = start_dt - now
            minutes_until_start = int(until_start.total_seconds() // 60)
            if until_start > timedelta(hours=2):
                continue  # 2時間より前は対象外
            alert_level = "ONE_HOUR" if until_start <= timedelta(hours=1) else "TWO_HOURS"
            last_log = latest_logs.get((s.id, alert_level))
            alerts.append({
                "shift_id": s.id,
                "cast_name": s.cast.name,
                "date": s.date.isoformat(),
                "start_time": str(s.start_time)[:5],
                "start_time_extended": format_extended_time(s.start_time, s.start_day_offset),
                "has_started": now >= start_dt,
                "room_name": s.room.name if s.room_id else None,
                "confirmed_at": s.confirmed_at,
                "minutes_until_start": minutes_until_start,
                "alert_level": alert_level,
                "has_notification_log": last_log is not None,
                "last_notification_status": last_log.status if last_log else None,
                "last_notification_channel": last_log.channel if last_log else None,
                "last_notification_at": last_log.created_at if last_log else None,
                "external_send_supported": False,
            })

        return Response({"alerts": alerts, "external_send_supported": False})


@document_object_api_view
class ShiftConfirmNotificationTestView(APIView):
    """POST /api/op/shift-confirm-alerts/{shift_id}/mark_notification_test/
    出勤確認アラートの外部通知の土台（Phase 4）。実送信は行わず、
    「送信予定/送った扱い」のテストログ（ShiftConfirmNotificationLog）を1件作成するだけ。
    LINE/SMS/メール等の外部API呼び出しは一切行わない。manager のみ実行可能。"""

    permission_classes = [IsAuthenticated, IsManager]

    def post(self, request, shift_id):
        _require_manager(request)
        store = get_user_store(request)

        shift = ShiftAssignment.objects.select_related("cast").filter(pk=shift_id, store=store).first()
        if shift is None:
            return Response(
                {"detail": "対象のシフトが見つかりません"},
                status=status.HTTP_404_NOT_FOUND,
            )

        alert_level = request.data.get("alert_level") or "TWO_HOURS"
        if alert_level not in ShiftConfirmNotificationLog.AlertLevel.values:
            return Response(
                {"detail": "alert_level は TWO_HOURS または ONE_HOUR を指定してください"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        target_type = request.data.get("target_type") or ShiftConfirmNotificationLog.TargetType.CAST
        if target_type not in ShiftConfirmNotificationLog.TargetType.values:
            target_type = ShiftConfirmNotificationLog.TargetType.CAST

        message = (
            f"[テストログ] {shift.cast.name} {shift.date.isoformat()} "
            f"{str(shift.start_time)[:5]} 出勤確認アラート（{alert_level}）"
        )
        log = ShiftConfirmNotificationLog.objects.create(
            store=store,
            shift_assignment=shift,
            cast=shift.cast,
            alert_level=alert_level,
            target_type=target_type,
            channel=ShiftConfirmNotificationLog.Channel.NONE,
            status=ShiftConfirmNotificationLog.Status.SKIPPED,
            message=message,
            error_message="実送信は現在無効化されています（テストログのみ。LINE/SMS/メール等の外部送信は行っていません）。",
            sent_at=None,
            created_by=request.user,
        )
        return Response(ShiftConfirmNotificationLogSerializer(log).data, status=status.HTTP_201_CREATED)


class ShiftConfirmNotificationLogViewSet(viewsets.ReadOnlyModelViewSet):
    """GET /api/shift-confirm-notification-logs/ — 出勤確認外部通知ログの閲覧（manager/staff共通、自店舗のみ）。
    実送信は行わない土台のため、作成はShiftConfirmNotificationTestView経由のテストログ作成のみ。"""
    permission_classes = [IsAuthenticated, IsManagerOrStaff]
    serializer_class = ShiftConfirmNotificationLogSerializer
    queryset = ShiftConfirmNotificationLog.objects.select_related("cast", "shift_assignment", "created_by").order_by("-created_at")
    filterset_fields = {
        "shift_assignment": ["exact"],
        "cast": ["exact"],
        "alert_level": ["exact"],
        "status": ["exact"],
    }

    def get_queryset(self):
        store = get_user_store(self.request)
        return super().get_queryset().filter(store=store)


# ──────────────────────────────────────
# PointLog — manager only
# ──────────────────────────────────────

class PointLogViewSet(viewsets.ModelViewSet):
    """ポイント記録の CRUD — manager のみ"""
    permission_classes = [IsAuthenticated, IsManagerOrStaffReadOnlyManagerWrite]
    queryset = PointLog.objects.select_related("cast", "created_by").order_by("-date", "-created_at")
    serializer_class = PointLogSerializer
    filterset_fields = {
        "date": ["exact", "gte", "lte"],
        "cast": ["exact"],
    }
    ordering_fields = ["date", "cast"]
    ordering = ["-date", "-created_at"]

    def get_queryset(self):
        store = get_user_store(self.request)
        return super().get_queryset().filter(store=store)

    def get_serializer_context(self):
        context = super().get_serializer_context()
        context["store"] = get_user_store(self.request)
        return context

    def check_manager(self, request):
        profile = get_request_profile(request)
        if profile is None or profile.role != "manager":
            from rest_framework.exceptions import PermissionDenied
            raise PermissionDenied("この操作はマネージャーのみ利用可能です")

    def create(self, request, *args, **kwargs):
        self.check_manager(request)
        return super().create(request, *args, **kwargs)

    def update(self, request, *args, **kwargs):
        self.check_manager(request)
        return super().update(request, *args, **kwargs)

    def partial_update(self, request, *args, **kwargs):
        self.check_manager(request)
        return super().partial_update(request, *args, **kwargs)

    def destroy(self, request, *args, **kwargs):
        self.check_manager(request)
        return super().destroy(request, *args, **kwargs)

    def perform_create(self, serializer):
        store = get_user_store(self.request)
        with transaction.atomic():
            store = Store.objects.select_for_update().get(pk=store.pk)
            _require_daily_settlement_open(store, serializer.validated_data["date"])
            serializer.save(
                store=store,
                created_by=self.request.user,
            )

    def perform_update(self, serializer):
        store = get_user_store(self.request)
        with transaction.atomic():
            store = Store.objects.select_for_update().get(pk=store.pk)
            _require_daily_settlement_open(store, serializer.instance.date)
            _require_daily_settlement_open(
                store,
                serializer.validated_data.get("date", serializer.instance.date),
            )
            serializer.save()

    def perform_destroy(self, instance):
        with transaction.atomic():
            store = Store.objects.select_for_update().get(pk=instance.store_id)
            _require_daily_settlement_open(store, instance.date)
            super().perform_destroy(instance)


# ──────────────────────────────────────
# Cast Point Summary API
# ──────────────────────────────────────

@document_object_api_view
class CastPointSummaryView(APIView):
    """GET /api/cast/points/ — cast 本人のポイント累計 + 直近履歴"""

    def get(self, request):
        cast = getattr(request.user, "cast_profile", None)
        if cast is None:
            return Response(
                {"detail": "このユーザーにキャストが紐づいていません"},
                status=status.HTTP_403_FORBIDDEN,
            )

        from django.db.models import Sum

        total = PointLog.objects.filter(cast=cast).aggregate(
            total=Sum("points")
        )["total"] or 0

        recent = PointLog.objects.filter(cast=cast).order_by("-date", "-created_at")[:20]
        history = [
            {
                "id": p.id,
                "date": p.date.isoformat(),
                "points": p.points,
                "reason": p.reason,
            }
            for p in recent
        ]

        return Response({
            "total_points": total,
            "history": history,
        })


# ──────────────────────────────────────
# ShiftRequest — Cast API
# ──────────────────────────────────────

class CastShiftRequestTimeSettingsView(APIView):
    """キャスト本人の店舗に適用されるシフト申請開始時刻を返す。"""

    permission_classes = [IsAuthenticated]

    @extend_schema(
        operation_id="cast_shift_request_time_settings_get",
        responses=OpenApiTypes.OBJECT,
    )
    def get(self, request):
        cast = getattr(request.user, "cast_profile", None)
        if cast is None:
            from rest_framework.exceptions import PermissionDenied
            raise PermissionDenied("このユーザーにキャストが紐づいていません")
        store = Store.objects.only("shift_request_start_hour").get(pk=cast.store_id)
        return Response({"shift_request_start_hour": store.shift_request_start_hour})


class CastShiftRequestViewSet(viewsets.ModelViewSet):
    serializer_class = CastShiftRequestSerializer
    http_method_names = ["get", "post", "patch", "head", "options"]
    filterset_fields = {
        "date": ["exact", "gte", "lte"],
        "status": ["exact"],
    }
    ordering = ["-created_at"]

    def get_queryset(self):
        cast = getattr(self.request.user, "cast_profile", None)
        if cast is None:
            return ShiftRequest.objects.none()
        return ShiftRequest.objects.filter(cast=cast).select_related("cast", "desired_room").order_by("-created_at")

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        cast = getattr(request.user, "cast_profile", None)
        if cast is None:
            from rest_framework.exceptions import PermissionDenied
            raise PermissionDenied("このユーザーにキャストが紐づいていません")

    def perform_create(self, serializer):
        cast = self.request.user.cast_profile
        serializer.save(cast=cast, store=cast.store)

    @transaction.atomic
    def create(self, request, *args, **kwargs):
        Store.objects.select_for_update().get(pk=request.user.cast_profile.store_id)
        return super().create(request, *args, **kwargs)

    @transaction.atomic
    def update(self, request, *args, **kwargs):
        Store.objects.select_for_update().get(pk=request.user.cast_profile.store_id)
        return super().update(request, *args, **kwargs)

    def perform_update(self, serializer):
        if serializer.instance.status != ShiftRequest.Status.REQUESTED:
            from rest_framework.exceptions import ValidationError
            raise ValidationError("申請中のもののみ編集できます")
        serializer.save()

    @extend_schema(
        request=CastShiftRequestBulkCreateSerializer,
        responses=CastShiftRequestSerializer(many=True),
    )
    @action(detail=False, methods=["post"], url_path="bulk-create")
    def bulk_create(self, request):
        bulk_serializer = CastShiftRequestBulkCreateSerializer(
            data=request.data,
            context=self.get_serializer_context(),
        )
        bulk_serializer.is_valid(raise_exception=True)
        data = bulk_serializer.validated_data
        cast = request.user.cast_profile

        if data.get("items"):
            request_items = []
            for item in data["items"]:
                request_data = {
                    "date": item["date"],
                    "start_time": item["start_time"],
                    "start_day_offset": item.get("start_day_offset", 0),
                    "end_time": item["end_time"],
                    "end_day_offset": item.get("end_day_offset", 0),
                    "memo": item.get("memo", data["memo"]),
                }
                request_items.append(request_data)
        else:
            common_data = {
                "start_time": data["start_time"],
                "start_day_offset": data["start_day_offset"],
                "end_time": data["end_time"],
                "end_day_offset": data["end_day_offset"],
                "memo": data["memo"],
            }
            request_items = [
                {"date": request_date, **common_data}
                for request_date in data["dates"]
            ]

        created = []
        updated = []
        context = self.get_serializer_context()
        with transaction.atomic():
            Store.objects.select_for_update().get(pk=cast.store_id)
            pending_by_date = {}
            if data["replace_pending"]:
                pending = ShiftRequest.objects.filter(
                    store_id=cast.store_id,
                    cast=cast,
                    date__in=[item["date"] for item in request_items],
                    status=ShiftRequest.Status.REQUESTED,
                )
                for existing in pending:
                    if existing.date in pending_by_date:
                        raise ValidationError({existing.date.isoformat(): (
                            "同じ日に申請中のシフトが複数あります。申請一覧から対象を編集してください。"
                        )})
                    pending_by_date[existing.date] = existing

            for request_data in request_items:
                request_date = request_data["date"]
                existing = pending_by_date.pop(request_date, None)
                serializer = CastShiftRequestSerializer(
                    instance=existing,
                    data=request_data,
                    context={
                        **context,
                        "remaining_shift_request_replacements": [obj.pk for obj in pending_by_date.values()],
                    },
                )
                try:
                    serializer.is_valid(raise_exception=True)
                except ValidationError as exc:
                    raise ValidationError({request_date.isoformat(): exc.detail}) from exc
                if existing is None:
                    created.append(serializer.save(cast=cast, store=cast.store))
                else:
                    updated.append(serializer.save())

        response_data = {
            "created_count": len(created),
            "created": CastShiftRequestSerializer(created, many=True, context=context).data,
        }
        if data["replace_pending"]:
            response_data["updated_count"] = len(updated)
            response_data["updated"] = CastShiftRequestSerializer(updated, many=True, context=context).data
        return Response(response_data, status=status.HTTP_201_CREATED if created else status.HTTP_200_OK)

    @action(detail=True, methods=["post"])
    @transaction.atomic
    def cancel(self, request, pk=None):
        Store.objects.select_for_update().get(pk=request.user.cast_profile.store_id)
        obj = self.get_object()
        if obj.status != ShiftRequest.Status.REQUESTED:
            return Response(
                {"detail": "申請中のもののみ取消できます"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        obj.status = ShiftRequest.Status.CANCELLED
        obj.save(update_fields=["status", "updated_at"])
        return Response(CastShiftRequestSerializer(obj).data)


# ──────────────────────────────────────
# ShiftRequest — Operator API
# ──────────────────────────────────────

@transaction.atomic
def _apply_shift_request_approval(
    obj,
    store,
    date,
    start_time,
    end_time,
    end_day_offset,
    admin_memo,
    user,
    room=None,
    start_day_offset=0,
    allow_room_overlap=False,
):
    """ShiftRequest承認の共通処理（ShiftAssignment作成 + ShiftRequestの承認内容/履歴保存）。
    OpShiftRequestViewSet.approve() と シフト申請CSV戻し承認(import_apply) の両方から呼ばれる。
    戻り値: (成功したか, エラーメッセージ or None)"""
    from .serializers import ShiftAssignmentSerializer

    Store.objects.select_for_update().get(pk=store.pk)
    ShiftRequest.objects.select_for_update().get(pk=obj.pk, store=store)
    obj.refresh_from_db()
    if obj.status != ShiftRequest.Status.REQUESTED:
        return False, "申請中のもののみ承認できます。最新の一覧をご確認ください。"

    sa_data = {
        "allow_room_overlap": allow_room_overlap,
        "date": date,
        "cast": obj.cast_id,
        "start_time": start_time,
        "start_day_offset": start_day_offset,
        "end_time": end_time,
        "end_day_offset": end_day_offset,
    }
    sa_data["room"] = room.id if room else None
    sa_serializer = ShiftAssignmentSerializer(
        data=sa_data,
        context={"store": store},
    )
    if not sa_serializer.is_valid():
        if "room_overlap" in sa_serializer.errors:
            return False, sa_serializer.errors
        messages = []
        for field, errs in sa_serializer.errors.items():
            for e in errs:
                messages.append(str(e))
        return False, "; ".join(messages) or "シフト登録に失敗しました"
    shift = sa_serializer.save(store=store)

    obj.status = ShiftRequest.Status.APPROVED
    obj.admin_memo = admin_memo
    obj.approved_date = shift.date
    obj.approved_start_time = shift.start_time
    obj.approved_start_day_offset = shift.start_day_offset
    obj.approved_end_time = shift.end_time
    obj.approved_end_day_offset = shift.end_day_offset
    obj.approved_room = shift.room
    obj.decided_at = timezone.now()
    obj.decided_by = user
    obj.save(update_fields=[
        "status", "admin_memo",
        "approved_date", "approved_start_time", "approved_start_day_offset", "approved_end_time",
        "approved_end_day_offset", "approved_room",
        "decided_at", "decided_by", "updated_at",
    ])
    return True, None


SHIFT_REQUEST_CSV_HEADERS = [
    "shift_request_id", "cast_id", "cast_name",
    "requested_date", "requested_start_time", "requested_end_time",
    "requested_room_id", "requested_room_name",
    "approved_date", "approved_start_time", "approved_end_time",
    "approved_room_id", "approved_room_name",
    "status", "submitted_at", "admin_memo",
]

SHIFT_REQUEST_IMPORT_REQUIRED_COLUMNS = [
    "shift_request_id", "approved_date", "approved_start_time", "approved_end_time", "approved_room_id",
]


class OpShiftRequestViewSet(viewsets.ReadOnlyModelViewSet):
    permission_classes = [IsAuthenticated, IsManagerOrStaff]
    serializer_class = OpShiftRequestSerializer
    queryset = ShiftRequest.objects.select_related("cast", "desired_room", "approved_room").order_by("-created_at")
    filterset_fields = {
        "date": ["exact", "gte", "lte"],
        "status": ["exact"],
        "cast": ["exact"],
    }
    ordering = ["-created_at"]

    def get_queryset(self):
        store = get_user_store(self.request)
        return super().get_queryset().filter(store=store)

    def check_manager(self, request):
        """CSVエクスポート/インポートはmanagerのみ（staff/castによる操作は非対象）。
        既存の approve/reject はこれまで通りstaff/managerともに利用可能（変更しない）。"""
        profile = get_request_profile(request)
        if profile is None or profile.role != "manager":
            from rest_framework.exceptions import PermissionDenied
            raise PermissionDenied("この操作はマネージャーのみ利用可能です")

    @action(detail=True, methods=["post"])
    @transaction.atomic
    def approve(self, request, pk=None):
        store = get_user_store(request)
        Store.objects.select_for_update().get(pk=store.pk)
        obj = self.get_object()
        if obj.status != ShiftRequest.Status.REQUESTED:
            return Response(
                {"detail": "申請中のもののみ承認できます"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        room_id = request.data.get("room")
        room = None
        if room_id not in (None, ""):
            if isinstance(room_id, bool) or not str(room_id).isascii() or not str(room_id).isdigit() or len(str(room_id)) > 18:
                return Response({"detail": "ルームを一覧から選択してください"}, status=400)
            room = Room.objects.filter(pk=room_id, store=store).first()
            if room is None:
                return Response({"detail": "同じ店舗のルームを指定してください"}, status=status.HTTP_400_BAD_REQUEST)

        admin_memo = request.data.get("admin_memo", "")

        date = request.data.get("date") or obj.date
        start_time = request.data.get("start_time") or str(obj.start_time)
        start_day_offset = request.data.get("start_day_offset", obj.start_day_offset)
        end_time = request.data.get("end_time") or str(obj.end_time)
        end_day_offset = request.data.get("end_day_offset", obj.end_day_offset)

        ok, err = _apply_shift_request_approval(
            obj,
            store,
            date,
            start_time,
            end_time,
            end_day_offset,
            admin_memo,
            request.user,
            room=room,
            start_day_offset=start_day_offset,
            allow_room_overlap=request.data.get("allow_room_overlap", False),
        )
        if not ok:
            return Response(err if isinstance(err, dict) else {"detail": err}, status=status.HTTP_400_BAD_REQUEST)
        return Response(OpShiftRequestSerializer(obj).data)

    @action(detail=True, methods=["post"])
    @transaction.atomic
    def reject(self, request, pk=None):
        Store.objects.select_for_update().get(pk=get_user_store(request).pk)
        obj = self.get_object()
        if obj.status != ShiftRequest.Status.REQUESTED:
            return Response(
                {"detail": "申請中のもののみ却下できます"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        admin_memo = request.data.get("admin_memo", "")
        obj.status = ShiftRequest.Status.REJECTED
        obj.admin_memo = admin_memo
        obj.decided_at = timezone.now()
        obj.decided_by = request.user
        obj.save(update_fields=["status", "admin_memo", "decided_at", "decided_by", "updated_at"])
        return Response(OpShiftRequestSerializer(obj).data)

    # ──────────────────────────────────────
    # シフト申請 CSV/Excel戻し承認の土台（v1: export → import(preview) → import(apply)）
    # 危険度が高いため、いきなり本承認まで自動実行しない。
    # apply は既存の approve() と同じ _apply_shift_request_approval() を再利用し、
    # 承認ロジック自体を重複実装しない。manager のみ利用可能。
    # ──────────────────────────────────────

    @action(detail=False, methods=["get"])
    def export_csv(self, request):
        """GET /api/op/shift-requests/export_csv/?date=&status=&cast= — 一覧と同じ絞り込みでCSV出力（manager限定）。
        Excelで編集する想定の列: approved_date/approved_start_time/approved_end_time/approved_room_id/admin_memo"""
        self.check_manager(request)
        queryset = self.filter_queryset(self.get_queryset())

        output = io.StringIO()
        output.write("﻿")  # BOM
        writer = csv.writer(output)
        writer.writerow(SHIFT_REQUEST_CSV_HEADERS)
        from .utils.csv_safe import sanitize_csv_row
        for r in queryset:
            writer.writerow(sanitize_csv_row([
                r.id, r.cast_id, r.cast.name,
                r.date.isoformat(), format_extended_time(r.start_time, r.start_day_offset),
                format_extended_time(r.end_time, r.end_day_offset),
                r.desired_room_id or "", r.desired_room.name if r.desired_room_id else "",
                r.approved_date.isoformat() if r.approved_date else "",
                format_extended_time(r.approved_start_time, r.approved_start_day_offset) if r.approved_start_time else "",
                format_extended_time(
                    r.approved_end_time,
                    r.approved_end_day_offset,
                ) if r.approved_end_time else "",
                r.approved_room_id or "", r.approved_room.name if r.approved_room_id else "",
                r.status,
                r.created_at.strftime("%Y-%m-%d %H:%M") if r.created_at else "",
                r.admin_memo,
            ]))

        resp = HttpResponse(output.getvalue(), content_type="text/csv; charset=utf-8")
        resp["Content-Disposition"] = 'attachment; filename="shift_requests.csv"'
        return resp

    def _validate_import_row(self, store, row, row_number):
        """CSV/戻し承認1行分の検証。DBは更新しない（preview/apply共通のバリデーションのみ）。"""
        from datetime import time as dt_time

        errors = []
        warnings = []

        raw_id = (row.get("shift_request_id") or "").strip()
        csv_data = {
            "approved_date": (row.get("approved_date") or "").strip(),
            "approved_start_time": (row.get("approved_start_time") or "").strip(),
            "approved_end_time": (row.get("approved_end_time") or "").strip(),
            "approved_room_id": (row.get("approved_room_id") or "").strip(),
            "approved_room_name": None,
            "admin_memo": row.get("admin_memo") or "",
        }

        if not raw_id.isascii() or not raw_id.isdigit() or len(raw_id) > 18:
            errors.append("shift_request_id が不正です（数値を指定してください）")
            return {
                "row_number": row_number, "shift_request_id": raw_id or None,
                "original": None, "csv": csv_data, "errors": errors, "warnings": warnings,
                "can_apply": False,
            }

        obj = (
            ShiftRequest.objects
            .select_related("cast", "desired_room", "approved_room")
            .filter(pk=int(raw_id), store=store)
            .first()
        )
        if obj is None:
            errors.append("shift_request_id が見つかりません（自店舗の申請でない可能性があります）")
            return {
                "row_number": row_number, "shift_request_id": int(raw_id),
                "original": None, "csv": csv_data, "errors": errors, "warnings": warnings,
                "can_apply": False,
            }

        original = {
            "cast_id": obj.cast_id,
            "cast_name": obj.cast.name,
            "date": obj.date.isoformat(),
            "start_time": format_extended_time(obj.start_time, obj.start_day_offset),
            "end_time": format_extended_time(obj.end_time, obj.end_day_offset),
            "desired_room_name": obj.desired_room.name if obj.desired_room_id else None,
            "status": obj.status,
            "status_display": obj.get_status_display(),
        }

        cast_id_col = (row.get("cast_id") or "").strip()
        if cast_id_col and (not cast_id_col.isascii() or not cast_id_col.isdigit() or int(cast_id_col) != obj.cast_id):
            errors.append("cast_id がこの申請のキャストと一致しません")

        if obj.status != ShiftRequest.Status.REQUESTED:
            errors.append(f"申請中（REQUESTED）ではないため反映できません（現在: {obj.get_status_display()}）")

        approved_date = None
        if not csv_data["approved_date"]:
            errors.append("approved_date は必須です")
        else:
            try:
                approved_date = datetime.strptime(csv_data["approved_date"], "%Y/%m/%d").date() if "/" in csv_data["approved_date"] else date_type.fromisoformat(csv_data["approved_date"])
                csv_data["approved_date"] = approved_date.isoformat()
            except ValueError:
                errors.append("approved_date の形式が不正です（YYYY-MM-DD）")

        start_t = None
        start_day_offset = 0
        if not csv_data["approved_start_time"]:
            errors.append("approved_start_time は必須です")
        else:
            try:
                raw_start = csv_data["approved_start_time"]
                normalized_start = raw_start[:-3] if raw_start.endswith(":00") and raw_start.count(":") == 2 else raw_start
                start_t, start_day_offset = parse_extended_time(normalized_start)
                csv_data["approved_start_time"] = normalized_start
            except BusinessDateTimeError:
                errors.append("approved_start_time の形式が不正です（00:00〜29:00）")

        end_t = None
        end_day_offset = 0
        if not csv_data["approved_end_time"]:
            errors.append("approved_end_time は必須です")
        else:
            try:
                raw_end = csv_data["approved_end_time"]
                normalized_end = raw_end[:-3] if raw_end.endswith(":00") and raw_end.count(":") == 2 else raw_end
                end_t, end_day_offset = parse_extended_time(normalized_end)
                csv_data["approved_end_time"] = normalized_end
            except BusinessDateTimeError as exc:
                errors.append(str(exc))

        approved_start = approved_end = None
        if approved_date and start_t and end_t:
            try:
                approved_start, approved_end = build_business_interval(
                    approved_date,
                    start_t,
                    end_t,
                    start_day_offset=start_day_offset,
                    end_day_offset=end_day_offset,
                    timezone_name=store.timezone,
                )
            except BusinessDateTimeError as exc:
                errors.append(str(exc))

        room = None
        if not csv_data["approved_room_id"] and (row.get("approved_room_name") or "").strip():
            matching_rooms = list(Room.objects.filter(store=store, name=row["approved_room_name"].strip())[:2])
            if len(matching_rooms) == 1:
                csv_data["approved_room_id"] = str(matching_rooms[0].pk)
        if not csv_data["approved_room_id"]:
            errors.append("approved_room_id は必須です")
        elif not csv_data["approved_room_id"].isascii() or not csv_data["approved_room_id"].isdigit() or len(csv_data["approved_room_id"]) > 18:
            errors.append("approved_room_id が不正です（数値を指定してください）")
        else:
            room = Room.objects.filter(pk=int(csv_data["approved_room_id"]), store=store).first()
            if room is None:
                errors.append("approved_room_id が自店舗の部屋として見つかりません")
        csv_data["approved_room_name"] = room.name if room else None

        if not errors:
            validator = ShiftAssignmentSerializer(data={
                "date": csv_data["approved_date"], "cast": obj.cast_id,
                "room": room.pk, "start_time": start_t, "end_time": end_t,
                "start_day_offset": start_day_offset,
                "end_day_offset": end_day_offset,
            }, context={"store": store})
            if not validator.is_valid():
                errors.extend(str(error) for values in validator.errors.values() for error in values)

        if approved_start and approved_end:
            existing_shifts = ShiftAssignment.objects.filter(
                store=store,
                cast_id=obj.cast_id,
                date__range=(approved_date - timedelta(days=1), approved_date + timedelta(days=1)),
            )
            for existing in existing_shifts:
                try:
                    existing_start, existing_end = build_business_interval(
                        existing.date,
                        existing.start_time,
                        existing.end_time,
                        start_day_offset=existing.start_day_offset,
                        end_day_offset=existing.end_day_offset,
                        timezone_name=store.timezone,
                    )
                except BusinessDateTimeError:
                    continue
                if intervals_overlap(
                    approved_start,
                    approved_end,
                    existing_start,
                    existing_end,
                ):
                    warnings.append("同じキャストの既存シフトと時間帯が重複しています")
                    break

        return {
            "row_number": row_number,
            "shift_request_id": obj.id,
            "original": original,
            "csv": csv_data,
            "errors": errors,
            "warnings": warnings,
            "can_apply": len(errors) == 0,
        }

    @action(detail=False, methods=["post"])
    def import_preview(self, request):
        """POST /api/op/shift-requests/import_preview/ multipart file=<csv> — 反映せず検証結果のみ返す（manager限定）"""
        self.check_manager(request)
        store = get_user_store(request)

        file_obj = request.FILES.get("file")
        if not file_obj:
            return Response({"detail": "file が必要です"}, status=status.HTTP_400_BAD_REQUEST)

        raw_file = file_obj.read()
        try:
            text = raw_file.decode("utf-8-sig")
        except UnicodeDecodeError:
            try:
                text = raw_file.decode("cp932")
            except UnicodeDecodeError:
                return Response({"detail": "UTF-8またはShift-JISで保存してください"}, status=400)

        reader = csv.DictReader(io.StringIO(text))
        fieldnames = reader.fieldnames or []
        if len(set(fieldnames)) != len(fieldnames):
            return Response({"detail": "同じ列名が複数あります。列名を重複させないでください"}, status=400)
        missing = [h for h in SHIFT_REQUEST_IMPORT_REQUIRED_COLUMNS if h not in fieldnames]
        if missing:
            return Response(
                {"detail": f"必須列が不足しています: {', '.join(missing)}"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        rows = []
        projected = []
        seen_requests = set()
        for i, row in enumerate(reader, start=2):  # 1行目はヘッダ
            if None in row:
                return Response({"detail": f"{i}行目の列数が見出しと一致しません"}, status=400)
            if not any((row or {}).values()):
                continue
            result = self._validate_import_row(store, row, i)
            if result["can_apply"]:
                data = result["csv"]
                end_time, offset = parse_extended_time(data["approved_end_time"])
                start_time, start_offset = parse_extended_time(data["approved_start_time"])
                start_at, end_at = build_business_interval(
                    date_type.fromisoformat(data["approved_date"]), start_time, end_time,
                    start_day_offset=start_offset,
                    end_day_offset=offset, timezone_name=store.timezone,
                )
                cast_id = result["original"]["cast_id"]
                room_id = data["approved_room_id"]
                if result["shift_request_id"] in seen_requests:
                    result["errors"].append("同じ申請がCSV内で重複しています")
                elif any((cast_id == other_cast or room_id == other_room) and intervals_overlap(start_at, end_at, other_start, other_end)
                         for other_cast, other_room, other_start, other_end in projected):
                    result["errors"].append("CSV内の別の行とキャストまたはルームの時間が重複しています")
                result["can_apply"] = not result["errors"]
                if result["can_apply"]:
                    seen_requests.add(result["shift_request_id"])
                    projected.append((cast_id, room_id, start_at, end_at))
            rows.append(result)

        applicable = sum(1 for r in rows if r["can_apply"])
        return Response({
            "total_rows": len(rows),
            "applicable_rows": applicable,
            "rows": rows,
        })

    @action(detail=False, methods=["post"])
    def import_apply(self, request):
        """POST /api/op/shift-requests/import_apply/ body: {"rows": [{shift_request_id, approved_date, ...}, ...]}
        manager が明示的に確認したもの（import_previewのレスポンスから選択した行）のみをサーバ側で再検証し、
        問題ない行だけ既存の承認ロジック（_apply_shift_request_approval）で反映する。manager限定。"""
        self.check_manager(request)
        store = get_user_store(request)

        rows = request.data.get("rows")
        if not isinstance(rows, list) or not rows:
            return Response(
                {"detail": "rows は必須です（反映する行の配列。import_previewの結果から選択してください）"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        results = []
        with transaction.atomic():
            Store.objects.select_for_update().get(pk=store.pk)
            for raw_row in rows:
                if not isinstance(raw_row, dict):
                    continue
                row_number = raw_row.get("row_number") or 0
                row_for_validation = {
                    "shift_request_id": raw_row.get("shift_request_id"),
                    "cast_id": raw_row.get("cast_id"),
                    "approved_date": raw_row.get("approved_date"),
                    "approved_start_time": raw_row.get("approved_start_time"),
                    "approved_end_time": raw_row.get("approved_end_time"),
                    "approved_room_id": raw_row.get("approved_room_id"),
                    "approved_room_name": raw_row.get("approved_room_name"),
                    "admin_memo": raw_row.get("admin_memo") or "",
                }
                # 文字列化（プレビュー時と同じ検証ロジックを再利用するため）
                row_for_validation = {k: ("" if v is None else str(v)) for k, v in row_for_validation.items()}

                validated = self._validate_import_row(store, row_for_validation, row_number)
                if not validated["can_apply"]:
                    results.append({**validated, "applied": False})
                    continue

                row_for_validation.update(validated["csv"])

                room = Room.objects.filter(pk=int(row_for_validation["approved_room_id"]), store=store).first()
                obj = ShiftRequest.objects.filter(pk=validated["shift_request_id"], store=store).first()
                if obj is None or obj.status != ShiftRequest.Status.REQUESTED or room is None:
                    validated["can_apply"] = False
                    validated["errors"].append("反映直前に状態が変わったため反映できませんでした（再度エクスポートしてご確認ください）")
                    results.append({**validated, "applied": False})
                    continue

                end_t, end_day_offset = parse_extended_time(
                    row_for_validation["approved_end_time"]
                )
                start_t, start_day_offset = parse_extended_time(row_for_validation["approved_start_time"])

                ok, err = _apply_shift_request_approval(
                    obj, store,
                    row_for_validation["approved_date"],
                    start_t,
                    end_t,
                    end_day_offset,
                    row_for_validation["admin_memo"],
                    request.user,
                    room=room,
                    start_day_offset=start_day_offset,
                )
                if not ok:
                    validated["can_apply"] = False
                    validated["errors"].append(err)
                    results.append({**validated, "applied": False})
                else:
                    results.append({**validated, "applied": True})

        applied_count = sum(1 for r in results if r["applied"])
        return Response({
            "applied_count": applied_count,
            "total": len(results),
            "results": results,
        })



# ──────────────────────────────────────
# CSV Import  (2-stage: preview → execute)
# ──────────────────────────────────────

MODEL_MAP = {
    "room": Room,
    "cast": Cast,
    "course": Course,
    "option": Option,
    "customer": Customer,
}

REQUIRED_HEADERS = {
    "room": ["name"],
    "cast": ["name"],
    "course": ["name", "duration", "price"],
    "option": ["name", "price"],
    "customer": ["phone"],
}

OPTIONAL_HEADERS = {
    "room": ["sort_order"],
    "cast": ["avatar_url"],
    "course": [],
    "option": [],
    "customer": [
        "display_name", "email", "flag", "ban_type", "memo", "staff_memo",
        "legacy_usage_history",
    ],
}

CUSTOMER_HEADER_ALIASES = {
    "phone": "phone",
    "電話番号": "phone",
    "電話番号1": "phone",
    "tel": "phone",
    "display_name": "display_name",
    "名前": "display_name",
    "氏名": "display_name",
    "顧客名": "display_name",
    "email": "email",
    "メール": "email",
    "メールアドレス": "email",
    "flag": "flag",
    "フラグ": "flag",
    "顧客区分": "flag",
    "ban_type": "ban_type",
    "出禁種別": "ban_type",
    "memo": "memo",
    "顧客メモ": "memo",
    "お客様備考": "memo",
    "staff_memo": "staff_memo",
    "運営メモ": "staff_memo",
    "運営専用メモ": "staff_memo",
    "備考": "staff_memo",
    "legacy_usage_history": "legacy_usage_history",
    "利用履歴": "legacy_usage_history",
    "旧システム利用履歴": "legacy_usage_history",
}

CUSTOMER_FLAG_ALIASES = {
    "": Customer.Flag.NONE,
    "NONE": Customer.Flag.NONE,
    "なし": Customer.Flag.NONE,
    "ATTENTION": Customer.Flag.ATTENTION,
    "注意": Customer.Flag.ATTENTION,
    "要注意": Customer.Flag.ATTENTION,
    "BAN": Customer.Flag.BAN,
    "NG": Customer.Flag.BAN,
    "出禁": Customer.Flag.BAN,
}

CUSTOMER_BAN_TYPE_ALIASES = {
    "": Customer.BanType.NONE,
    "NONE": Customer.BanType.NONE,
    "なし": Customer.BanType.NONE,
    "STORE_BAN": Customer.BanType.STORE_BAN,
    "店出禁": Customer.BanType.STORE_BAN,
    "店舗出禁": Customer.BanType.STORE_BAN,
    "CAST_NG": Customer.BanType.CAST_NG,
    "個別NG": Customer.BanType.CAST_NG,
    "個別セラピNG": Customer.BanType.CAST_NG,
}

CSV_TEMPLATE_HEADERS = {
    "room": ["name", "sort_order"],
    "cast": ["name", "avatar_url"],
    "course": ["name", "duration", "price"],
    "option": ["name", "price"],
    "customer": [
        "名前", "電話番号", "メールアドレス", "利用履歴", "顧客メモ", "運営メモ",
        "フラグ", "出禁種別",
    ],
}


def _parse_csv(file_obj):
    """UTF-8 (BOM対応) または CP932 で CSV を読み、行リストを返す。"""
    raw = file_obj.read()
    try:
        text = raw.decode("utf-8-sig")
        encoding = "utf-8"
    except UnicodeDecodeError:
        try:
            text = raw.decode("cp932")
            encoding = "cp932"
        except UnicodeDecodeError as exc:
            raise ValueError("文字コードは UTF-8 または Shift-JIS で保存してください") from exc
    reader = csv.DictReader(io.StringIO(text))
    return list(reader), reader.fieldnames or [], encoding


def _canonicalize_rows(model_key, rows, fieldnames):
    """日本語ヘッダを内部項目名へ揃える。顧客以外は空白除去だけ行う。"""
    aliases = CUSTOMER_HEADER_ALIASES if model_key == "customer" else {}
    canonical_headers = []
    header_map = {}
    for raw_header in fieldnames:
        header = (raw_header or "").strip()
        canonical = aliases.get(header, aliases.get(header.lower(), header))
        if canonical in canonical_headers:
            raise ValueError(f"同じ項目として扱われるヘッダが重複しています: {header}")
        canonical_headers.append(canonical)
        header_map[raw_header] = canonical

    canonical_rows = []
    for row in rows:
        canonical_rows.append({
            header_map[raw_header]: (value or "").strip()
            for raw_header, value in row.items()
            if raw_header is not None
        })
    return canonical_rows, canonical_headers


def _validate_headers(model_key, fieldnames):
    required = REQUIRED_HEADERS[model_key]
    missing = [h for h in required if h not in fieldnames]
    if missing:
        return f"必須ヘッダが不足: {', '.join(missing)}"
    return None


def _normalize_customer_choice(value, aliases, label):
    normalized = (value or "").strip()
    result = aliases.get(normalized, aliases.get(normalized.upper()))
    if result is None:
        allowed = "、".join(sorted({key for key in aliases if key and key.isascii() is False}))
        raise ValueError(f"{label}は {allowed} のいずれかで入力してください")
    return result


def _validate_customer_rows(store, rows):
    normalized_rows = []
    errors = []
    warnings = []
    seen_phones = {}
    row_numbers = []

    for index, row in enumerate(rows, start=2):
        if not any(row.values()):
            continue

        item = dict(row)
        phone = normalize_phone(item.get("phone", ""))
        if not phone:
            errors.append({"row": index, "message": "電話番号は必須です"})
            continue
        if len(phone) not in (10, 11) or not phone.startswith("0"):
            errors.append({"row": index, "message": "電話番号は0から始まる10桁または11桁で入力してください"})
            continue
        item["phone"] = phone

        display_name = item.get("display_name", "")
        if len(display_name) > 50:
            errors.append({"row": index, "message": "名前は50文字以内で入力してください"})

        email = item.get("email", "")
        if email:
            try:
                validate_email(email)
            except DjangoValidationError:
                errors.append({"row": index, "message": "メールアドレスの形式が正しくありません"})

        item["_flag_supplied"] = bool(item.get("flag", ""))
        item["_ban_type_supplied"] = bool(item.get("ban_type", ""))
        try:
            item["flag"] = _normalize_customer_choice(
                item.get("flag", ""), CUSTOMER_FLAG_ALIASES, "フラグ",
            )
            item["ban_type"] = _normalize_customer_choice(
                item.get("ban_type", ""), CUSTOMER_BAN_TYPE_ALIASES, "出禁種別",
            )
        except ValueError as exc:
            errors.append({"row": index, "message": str(exc)})

        if item.get("ban_type") not in ("", Customer.BanType.NONE):
            item["flag"] = Customer.Flag.BAN
        if item.get("flag") != Customer.Flag.BAN:
            item["ban_type"] = Customer.BanType.NONE

        if phone in seen_phones:
            errors.append({
                "row": index,
                "message": f"同じCSV内で電話番号が重複しています（{seen_phones[phone]}行目）",
            })
        else:
            seen_phones[phone] = index

        normalized_rows.append(item)
        row_numbers.append(index)

    existing = set(Customer.objects.filter(
        store=store,
        phone__in=[row["phone"] for row in normalized_rows],
    ).values_list("phone", flat=True))
    for index, item in zip(row_numbers, normalized_rows):
        if item["phone"] in existing:
            warnings.append({"row": index, "message": "既存顧客を電話番号一致で更新します"})

    return normalized_rows, errors, warnings


def _upsert_rows(store, model_key, rows):
    """upsert して (created, updated) のカウントを返す"""
    created = 0
    updated = 0

    for row in rows:
        # 空行スキップ
        if not any(row.values()):
            continue

        if model_key == "room":
            obj, is_new = Room.objects.update_or_create(
                store=store, name=row["name"],
                defaults={"sort_order": int(row.get("sort_order") or 0)},
            )
        elif model_key == "cast":
            obj, is_new = update_or_create_cast_with_user(
                store=store, name=row["name"],
                defaults={"avatar_url": row.get("avatar_url") or ""},
            )
        elif model_key == "course":
            obj, is_new = Course.objects.update_or_create(
                store=store, name=row["name"],
                defaults={
                    "duration": int(row["duration"]),
                    "price": int(row["price"]),
                },
            )
        elif model_key == "option":
            obj, is_new = Option.objects.update_or_create(
                store=store, name=row["name"],
                defaults={"price": int(row["price"])},
            )
        elif model_key == "customer":
            defaults = {}
            for field in ("display_name", "email", "legacy_usage_history", "memo", "staff_memo"):
                if row.get(field):
                    defaults[field] = row[field]
            if row.get("_flag_supplied") or row.get("_ban_type_supplied"):
                defaults["flag"] = row.get("flag", Customer.Flag.NONE)
                defaults["ban_type"] = row.get("ban_type", Customer.BanType.NONE)
            obj, is_new = Customer.objects.update_or_create(
                store=store, phone=row["phone"],
                defaults=defaults,
            )

        if is_new:
            created += 1
        else:
            updated += 1

    return created, updated


@document_object_api_view
class CsvImportView(APIView):
    """
    POST /api/op/csv-import/?model=room
      - multipart/form-data  file=<csv>
      - query: model = room|cast|course|option|customer
      - query: preview = 1  → プレビューのみ（先頭10行）
    """
    permission_classes = [IsAuthenticated, IsManager]
    parser_classes = [parsers.MultiPartParser]

    def post(self, request):
        model_key = request.query_params.get("model", "").lower()
        if model_key not in MODEL_MAP:
            return Response(
                {"detail": f"model は {', '.join(MODEL_MAP.keys())} のいずれかを指定してください"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        file_obj = request.FILES.get("file")
        if not file_obj:
            return Response(
                {"detail": "file が必要です"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            rows, fieldnames, encoding = _parse_csv(file_obj)
            rows, fieldnames = _canonicalize_rows(model_key, rows, fieldnames)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        header_err = _validate_headers(model_key, fieldnames)
        if header_err:
            return Response({"detail": header_err}, status=status.HTTP_400_BAD_REQUEST)

        store = get_user_store(request)
        errors = []
        warnings = []
        if model_key == "customer":
            rows, errors, warnings = _validate_customer_rows(store, rows)

        is_preview = request.query_params.get("preview") == "1"

        if is_preview:
            preview_rows = [
                {key: value for key, value in row.items() if not key.startswith("_")}
                for row in rows[:10]
            ]
            return Response({
                "model": model_key,
                "total_rows": len(rows),
                "headers": fieldnames,
                "preview": preview_rows,
                "encoding": encoding,
                "errors": errors,
                "warnings": warnings,
                "can_import": not errors,
            })

        if errors:
            return Response(
                {"detail": "入力内容にエラーがあります。プレビューで確認してください", "errors": errors},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            with transaction.atomic():
                created, updated = _upsert_rows(store, model_key, rows)
        except ValueError as exc:
            return Response(
                {"detail": str(exc)},
                status=status.HTTP_400_BAD_REQUEST,
            )
        except Exception:
            logger.exception("CSV import failed: model=%s store=%s", model_key, store.pk)
            return Response(
                {"detail": "インポートできませんでした。入力内容を確認してください"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        return Response({
            "model": model_key,
            "total_rows": len(rows),
            "created": created,
            "updated": updated,
        })


@document_object_api_view
class CsvImportTemplateView(APIView):
    """GET /api/op/csv-import/template/?model=customer — CSV雛形を返す。"""
    permission_classes = [IsAuthenticated, IsManager]

    def get(self, request):
        model_key = request.query_params.get("model", "").lower()
        if model_key not in CSV_TEMPLATE_HEADERS:
            return Response(
                {"detail": f"model は {', '.join(CSV_TEMPLATE_HEADERS.keys())} のいずれかを指定してください"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        output = io.StringIO()
        output.write("\ufeff")
        csv.writer(output).writerow(CSV_TEMPLATE_HEADERS[model_key])
        response = HttpResponse(output.getvalue(), content_type="text/csv; charset=utf-8")
        response["Content-Disposition"] = f'attachment; filename="{model_key}_import_template.csv"'
        return response


# ──────────────────────────────────────
# CTI — Webhook / Queue
# ──────────────────────────────────────

def _is_valid_cti_token(token):
    configured_token = os.getenv("CTI_SHARED_TOKEN", "")
    if not configured_token.strip():
        return False
    return secrets.compare_digest(str(token or ""), configured_token)


def _record_inbound_call(*, contact_id, store_phone, from_phone):
    """Persist the server-resolved destination without allowing it to drift.

    A provider can retry a webhook, but a retry must never reassign an
    existing provider call ID to another store or caller.  The StorePhoneNumber
    lookup happened before this function, so no browser-supplied store value is
    involved in the decision.
    """
    with transaction.atomic():
        store = store_phone.store
        customer = Customer.objects.filter(store=store, phone=from_phone).first() if from_phone.isascii() and from_phone.isdigit() else None
        threshold = timezone.now() - timedelta(minutes=10)
        is_repeat = CallLog.objects.filter(
            store=store, from_phone=from_phone, created_at__gte=threshold,
        ).exclude(contact_id=contact_id).exists()
        # get_or_create resolves a concurrent first delivery using the unique
        # contact_id constraint; a lock on a missing row alone cannot do that.
        call, created = CallLog.objects.select_for_update().get_or_create(
            contact_id=contact_id,
            defaults=dict(store=store, from_phone=from_phone,
                          to_phone=store_phone.phone, customer=customer,
                          is_repeat=is_repeat, status=CallLog.Status.NEW),
        )
        matches = (call.store_id == store.pk and call.to_phone == store_phone.phone
                   and call.from_phone == from_phone)
        return call, created, matches


def _cti_call_payload(call, *, include_attention=False):
    customer = call.customer
    if customer and customer.store_id != call.store_id:
        customer = None
    payload = {
        "id": call.id,
        "contact_id": call.contact_id,
        "store_id": call.store_id,
        "store_name": call.store.name,
        "from_phone": call.from_phone,
        "to_phone": call.to_phone,
        "customer_id": customer.pk if customer else None,
        "customer_name": str(customer) if customer else None,
        "is_repeat": call.is_repeat,
        "status": call.status,
        "assigned_to": call.assigned_to.username if call.assigned_to else None,
        "created_at": call.created_at,
        "updated_at": call.updated_at,
    }
    if include_attention:
        restrictions = _customer_restriction_context(customer) if customer else None
        payload["customer_attention"] = (
            {
                "flag": customer.flag,
                "ban_type": customer.ban_type,
                "staff_memo": customer.staff_memo,
                "attention_memo": customer.attention_memo,
                "restrictions": restrictions,
            }
            if customer else None
        )
        # This is the explicit, server-resolved context a later reservation
        # flow must consume. It is intentionally not derived from a selected
        # browser store.
        payload["reservation_context"] = {
            "call_id": call.id,
            "store_id": call.store_id,
            "store_name": call.store.name,
            "customer_id": customer.pk if customer else None,
            "phone": call.from_phone,
        }
        # Resolve this on the server from the persisted call context.  This
        # keeps a CTI popup from ever reading another store's customer data.
        history_calls = (
            CallLog.objects.filter(store_id=call.store_id, from_phone=call.from_phone)
            .exclude(pk=call.pk)
            .filter(notes__isnull=False)
            .distinct()
            .prefetch_related("notes")
            .order_by("-created_at", "-id")[:10]
        ) if call.from_phone.isascii() and call.from_phone.isdigit() and 10 <= len(call.from_phone) <= 15 else []
        payload["customer_history"] = {
            "visits": [
                {"id": order.pk, "start": order.start, "cast_name": order.cast.name, "course_name": order.course_name or order.course.name}
                for order in (
                    Order.objects.filter(store_id=call.store_id, customer=customer, status=Order.Status.DONE)
                    .select_related("cast", "course").order_by("-start", "-id")[:5]
                    if customer else []
                )
            ],
            "legacy_records": [
                {"id": item.pk, "visit_count": len(item.entries)}
                for item in (LegacyCustomerHistory.objects.filter(store_id=call.store_id, customer=customer) if customer else [])
            ],
            # Migrated usage exists only when the caller is a matched member.
            "legacy_usage_history": customer.legacy_usage_history if customer else "",
            # Inquiry memos can predate customer registration, so match them
            # to this incoming number inside the same store.
            "inquiries": [
                {
                    "created_at": history_call.created_at,
                    "notes": [note.body for note in history_call.notes.all() if note.body],
                }
                for history_call in history_calls
                if history_call.notes.all()
            ],
            "current_notes": [
                {"id": note.pk, "body": note.body, "created_at": note.created_at}
                for note in call.notes.order_by("created_at", "id")
            ],
        }
    return payload


def _accessible_cti_calls(request):
    """Return only calls for stores the authenticated operator belongs to."""
    if request.user.is_superuser:
        return CallLog.objects.all()
    store_ids = operator_memberships(request.user).filter(role__in=("manager", "staff")).values("store_id")
    return CallLog.objects.filter(store_id__in=store_ids)


@document_object_api_view
class CtiInboundView(APIView):
    """
    POST /api/op/cti/inbound/
    CTI Webhook: 着信通知を受けて CallLog を作成/更新する。
    認証: X-CTI-TOKEN ヘッダーのみ。SessionAuth/CSRF は無効化。
    """
    authentication_classes = []
    permission_classes = [AllowAny]

    def post(self, request):
        token = request.META.get("HTTP_X_CTI_TOKEN", "")
        if not _is_valid_cti_token(token):
            return Response({"detail": "無効なトークンです"}, status=status.HTTP_403_FORBIDDEN)

        contact_id = request.data.get("contact_id")
        raw_from = request.data.get("from_phone", "")
        raw_to = request.data.get("to_phone", "")

        if not contact_id or not raw_from or not raw_to:
            return Response(
                {"detail": "contact_id, from_phone, to_phone は必須です"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        from_phone = normalize_phone(raw_from)
        to_phone = normalize_phone(raw_to)

        # to_phone → StorePhoneNumber で store 特定
        try:
            store_phone = StorePhoneNumber.objects.select_related("store").get(phone=to_phone, is_active=True)
        except StorePhoneNumber.DoesNotExist:
            return Response(
                {"detail": "着信先番号に対応する有効な店舗が見つかりません"},
                status=status.HTTP_422_UNPROCESSABLE_ENTITY,
            )

        call, created, route_matches = _record_inbound_call(
            contact_id=contact_id,
            store_phone=store_phone,
            from_phone=from_phone,
        )
        if not route_matches:
            logger.warning("CTI inbound rejected: contact route did not match its original record")
            return Response(
                {"detail": "この通話IDは既存の着信情報と一致しません"},
                status=status.HTTP_409_CONFLICT,
            )

        return Response({
            "id": call.id,
            "contact_id": call.contact_id,
            "store_id": call.store_id,
            "store_name": call.store.name,
            "from_phone": call.from_phone,
            "customer_id": call.customer_id,
            "customer_name": str(call.customer) if call.customer else None,
            "is_repeat": call.is_repeat,
            "status": call.status,
            "created": created,
        }, status=status.HTTP_201_CREATED if created else status.HTTP_200_OK)


@document_object_api_view
class CtiQueueView(APIView):
    """GET /api/op/cti/queue/ — 未対応 / 対応中コール一覧"""

    permission_classes = [IsAuthenticated, IsManagerOrStaff]

    def get(self, request):
        store = get_user_store(request)
        calls = (
            CallLog.objects
            .filter(store=store, status__in=[CallLog.Status.NEW, CallLog.Status.IN_PROGRESS])
            .select_related("store", "customer", "assigned_to")
            .prefetch_related("read_receipts__user")
            .order_by("-created_at")
        )
        data = []
        for c in calls:
            read_receipts = list(c.read_receipts.all())
            data.append({
                "id": c.id,
                "contact_id": c.contact_id,
                "store_id": c.store_id,
                "store_name": c.store.name,
                "from_phone": c.from_phone,
                "to_phone": c.to_phone,
                "customer_id": c.customer_id,
                "customer_name": str(c.customer) if c.customer else None,
                "is_repeat": c.is_repeat,
                "status": c.status,
                "assigned_to": c.assigned_to.username if c.assigned_to else None,
                "seen_by_me": any(receipt.user_id == request.user.id for receipt in read_receipts),
                "seen_by": [
                    receipt.user.first_name or receipt.user.username
                    for receipt in read_receipts
                ],
                "created_at": c.created_at,
                "updated_at": c.updated_at,
            })
        return Response({"calls": data})


@document_object_api_view
class CtiWorkQueueView(APIView):
    """GET /api/op/cti/work-queue/ — 所属店舗をまたぐ着信作業キュー。

    Existing /queue/ remains tied to the selected dashboard store for backward
    compatibility. Roomink Work and the future fixed-store reservation flow use
    this endpoint so a call is authorized from its stored store, not a client
    chosen store ID.
    """

    permission_classes = [IsAuthenticated, IsCtiOperator]

    def get(self, request):
        calls = (
            _accessible_cti_calls(request)
            .filter(status__in=[CallLog.Status.NEW, CallLog.Status.IN_PROGRESS])
            .select_related("store", "customer", "assigned_to")
            .prefetch_related("read_receipts__user")
            .order_by("-created_at")
        )
        data = []
        for call in calls[:100]:
            payload = _cti_call_payload(call, include_attention=True)
            receipts = list(call.read_receipts.all())
            payload["seen_by_me"] = any(r.user_id == request.user.id for r in receipts)
            payload["seen_by"] = [r.user.first_name or r.user.username for r in receipts]
            data.append(payload)
        return Response({"calls": data})


@document_object_api_view
class CtiCallHistoryView(APIView):
    """GET /api/op/cti/history/ — 所属店舗の受電履歴。

    手動で作成した架電メモは混ぜず、CTI 経由の受電だけを返す。作業キューと
    同じく、選択中店舗ヘッダーではなく CallLog の店舗権限で絞り込む。
    """

    permission_classes = [IsAuthenticated, IsCtiOperator]

    def get(self, request):
        raw_date = request.query_params.get("date")
        try:
            day = datetime.strptime(raw_date, "%Y-%m-%d").date() if raw_date else None
            offset = int(request.query_params.get("offset", "0"))
            if offset < 0:
                raise ValueError
        except (ValueError, TypeError):
            return Response({"detail": "営業日はYYYY-MM-DD、offsetは0以上で指定してください。"}, status=400)
        accessible = _accessible_cti_calls(request)
        stores = list(Store.objects.filter(pk__in=accessible.values("store_id")).order_by("id"))
        # One displayed date must mean the same requested business date for
        # every store, even when their day boundaries differ.
        if day is None:
            first = stores[0] if stores else None
            day = business_date_for_datetime(timezone.now(), first.timezone if first else "Asia/Tokyo", first.business_day_boundary_hour if first else 5)
        periods = Q(pk__in=[])
        for store in stores:
            start, end = business_day_range(day, store.timezone, store.business_day_boundary_hour)
            periods |= Q(store_id=store.pk, created_at__gte=start, created_at__lt=end)
        calls = (
            accessible.filter(periods)
            .exclude(contact_id__startswith="manual-")
            .filter(status__in=[CallLog.Status.DONE, CallLog.Status.MISSED])
            .select_related("store", "customer", "assigned_to")
            .order_by("-created_at", "-id")
        )
        page = list(calls[offset:offset + 101])
        return Response({
            "calls": [_cti_call_payload(call) for call in page[:100]],
            "date": day,
            "has_more": len(page) > 100,
        })


@document_object_api_view
class CtiCallContextView(APIView):
    """GET /api/op/cti/calls/{id}/context/ — one immutable call context."""

    permission_classes = [IsAuthenticated, IsCtiOperator]

    def get(self, request, pk):
        try:
            call = _accessible_cti_calls(request).select_related("store", "customer", "assigned_to").get(pk=pk)
        except CallLog.DoesNotExist:
            return Response({"detail": "コールが見つかりません"}, status=status.HTTP_404_NOT_FOUND)
        return Response(_cti_call_payload(call, include_attention=True))


@document_object_api_view
class CtiCallsMarkSeenView(APIView):
    """POST /api/op/cti/calls/mark-seen/ — 表示した着信を操作者ごとに既読化。"""

    permission_classes = [IsAuthenticated, IsManagerOrStaff]

    def post(self, request):
        raw_ids = request.data.get("call_ids", [])
        if not isinstance(raw_ids, list):
            return Response(
                {"detail": "call_ids は配列で指定してください"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        call_ids = []
        for raw_id in raw_ids[:100]:
            try:
                call_ids.append(int(raw_id))
            except (TypeError, ValueError):
                continue
        calls = CallLog.objects.filter(
            store=get_user_store(request),
            pk__in=call_ids,
            status__in=[CallLog.Status.NEW, CallLog.Status.IN_PROGRESS],
        )
        created_count = 0
        for call in calls:
            _, created = CallLogReadReceipt.objects.get_or_create(
                call=call,
                user=request.user,
            )
            created_count += int(created)
        return Response({"ok": True, "created": created_count})


@document_object_api_view
class CtiCallStartView(APIView):
    """POST /api/op/cti/calls/{id}/start/ — 対応開始"""

    permission_classes = [IsAuthenticated, IsManagerOrStaff]

    def post(self, request, pk):
        store = get_user_store(request)
        try:
            call = CallLog.objects.get(pk=pk, store=store)
        except CallLog.DoesNotExist:
            return Response({"detail": "コールが見つかりません"}, status=status.HTTP_404_NOT_FOUND)

        if call.status not in (CallLog.Status.NEW, CallLog.Status.IN_PROGRESS):
            return Response(
                {"detail": f"ステータスが {call.get_status_display()} のため開始できません"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        call.status = CallLog.Status.IN_PROGRESS
        call.assigned_to = request.user
        call.save(update_fields=["status", "assigned_to", "updated_at"])
        return Response({"id": call.id, "status": call.status})


@document_object_api_view
class CtiCallDoneView(APIView):
    """POST /api/op/cti/calls/{id}/done/ — 対応完了"""

    permission_classes = [IsAuthenticated, IsManagerOrStaff]

    def post(self, request, pk):
        store = get_user_store(request)
        try:
            call = CallLog.objects.get(pk=pk, store=store)
        except CallLog.DoesNotExist:
            return Response({"detail": "コールが見つかりません"}, status=status.HTTP_404_NOT_FOUND)

        if call.status in (CallLog.Status.DONE, CallLog.Status.MISSED):
            return Response(
                {"detail": f"ステータスが {call.get_status_display()} のため完了にできません"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        call.status = CallLog.Status.DONE
        call.save(update_fields=["status", "updated_at"])
        return Response({"id": call.id, "status": call.status})


@document_object_api_view
class CtiCallNoteView(APIView):
    """POST /api/op/cti/calls/{id}/notes/ — メモ追加"""

    permission_classes = [IsAuthenticated, IsManagerOrStaff]

    def post(self, request, pk):
        store = get_user_store(request)
        raw_body = request.data.get("body")
        body = raw_body.strip() if isinstance(raw_body, str) else ""
        if not body:
            return Response(
                {"detail": "body は必須です"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if len(body) > 2000:
            return Response({"detail": "メモは2,000文字以内で入力してください"}, status=status.HTTP_400_BAD_REQUEST)
        complete = request.data.get("complete_reception", False)
        if not isinstance(complete, bool):
            return Response({"detail": "受付完了の指定が正しくありません"}, status=status.HTTP_400_BAD_REQUEST)
        with transaction.atomic():
            try:
                call = CallLog.objects.select_for_update().get(pk=pk, store=store)
            except CallLog.DoesNotExist:
                return Response({"detail": "コールが見つかりません"}, status=status.HTTP_404_NOT_FOUND)
            # A lost response or repeated click must not duplicate the same
            # operator's memo on the same call. The call lock serializes retries.
            note = CallNote.objects.filter(call=call, author=request.user, body=body).order_by("id").first()
            created = note is None
            if created:
                note = CallNote.objects.create(call=call, author=request.user, body=body)
            if complete and call.status != CallLog.Status.DONE:
                call.status = CallLog.Status.DONE
                call.save(update_fields=["status", "updated_at"])
        return Response({
            "id": note.id,
            "call_id": call.id,
            "author": request.user.username,
            "body": note.body,
            "created_at": note.created_at,
            "status": call.status,
        }, status=status.HTTP_201_CREATED if created else status.HTTP_200_OK)


# ──────────────────────────────────────
# CallLog op manual API (Phase 3-A)
# 既存 CTI/Webhook 系 View とは別に、運営画面用の手動架電履歴 API を提供する。
# ──────────────────────────────────────

class CallLogViewSet(viewsets.ModelViewSet):
    """
    /api/op/call-logs/ — 運営画面用 手動架電履歴。
    既存 CtiInboundView / CtiCallNoteView 等とは認証思想が異なるため別 ViewSet として独立させる。
    """
    queryset = CallLog.objects.all()
    serializer_class = CallLogSerializer
    permission_classes = [IsAuthenticated, IsManagerOrStaff]
    http_method_names = ["get", "post", "head", "options"]

    def get_queryset(self):
        store = get_user_store(self.request)
        qs = (
            CallLog.objects
            .filter(store=store)
            .select_related("customer", "assigned_to")
            .prefetch_related("notes", "notes__author")
            .order_by("-created_at")
        )

        customer_id = self.request.query_params.get("customer")
        if customer_id:
            try:
                qs = qs.filter(customer_id=int(customer_id))
            except (TypeError, ValueError):
                qs = qs.none()

        phone = self.request.query_params.get("phone")
        if phone:
            normalized = normalize_phone(phone)
            if normalized:
                qs = qs.filter(from_phone=normalized)
            else:
                qs = qs.none()

        return qs

    def create(self, request, *args, **kwargs):
        store = get_user_store(request)
        from_phone_raw = request.data.get("from_phone") or ""
        from_phone = normalize_phone(from_phone_raw)
        if not from_phone:
            return Response(
                {"detail": "from_phone は必須です"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        customer = None
        customer_id = request.data.get("customer")
        if customer_id not in (None, "", 0):
            try:
                customer = Customer.objects.get(pk=int(customer_id), store=store)
            except (Customer.DoesNotExist, TypeError, ValueError):
                return Response(
                    {"detail": "customer が不正です（同一店舗の顧客を指定してください）"},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        note_body = (request.data.get("note_body") or "").strip()

        with transaction.atomic():
            call = CallLog.objects.create(
                store=store,
                contact_id=f"manual-{uuid.uuid4().hex}",
                from_phone=from_phone,
                to_phone="",
                status=CallLog.Status.DONE,
                assigned_to=request.user,
                customer=customer,
                is_repeat=False,
            )
            if note_body:
                CallNote.objects.create(call=call, author=request.user, body=note_body)

        call = (
            CallLog.objects
            .select_related("customer", "assigned_to")
            .prefetch_related("notes", "notes__author")
            .get(pk=call.pk)
        )
        return Response(
            CallLogSerializer(call).data,
            status=status.HTTP_201_CREATED,
        )

    @action(detail=True, methods=["post"], url_path="add-note")
    def add_note(self, request, pk=None):
        store = get_user_store(request)
        try:
            call = CallLog.objects.get(pk=pk, store=store)
        except CallLog.DoesNotExist:
            return Response(
                {"detail": "コールが見つかりません"},
                status=status.HTTP_404_NOT_FOUND,
            )

        body = (request.data.get("body") or "").strip()
        if not body:
            return Response(
                {"detail": "body は必須です"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        note = CallNote.objects.create(call=call, author=request.user, body=body)
        return Response(
            CallNoteSerializer(note).data,
            status=status.HTTP_201_CREATED,
        )


# ──────────────────────────────────────
# Twilio Webhook
# ──────────────────────────────────────

def _mask_phone(phone):
    digits = "".join(char for char in str(phone or "") if char.isdigit())
    return f"***{digits[-4:]}" if digits else "***"


def _twilio_validation_url(request):
    public_base_url = settings.TWILIO_WEBHOOK_PUBLIC_BASE_URL
    if public_base_url:
        return f"{public_base_url}{request.get_full_path()}"
    return request.build_absolute_uri()


def _is_valid_twilio_request(request):
    allow_unsigned = (
        settings.TWILIO_WEBHOOK_ALLOW_UNSIGNED
        and settings.DEBUG
        and "DYNO" not in os.environ
    )
    if allow_unsigned:
        logger.warning("Twilio webhook signature validation is explicitly disabled")
        return True

    auth_token = settings.TWILIO_AUTH_TOKEN
    signature = request.headers.get("X-Twilio-Signature", "")
    if not auth_token:
        logger.error("Twilio webhook rejected: Auth Token is not configured")
        return False
    if not signature:
        logger.warning("Twilio webhook rejected: missing signature")
        return False

    try:
        is_valid = RequestValidator(auth_token).validate(
            _twilio_validation_url(request),
            request.POST,
            signature,
        )
    except Exception:
        logger.warning("Twilio webhook rejected: signature validation failed")
        return False
    if not is_valid:
        logger.warning("Twilio webhook rejected: invalid signature")
    return is_valid


def _twilio_forbidden_response():
    return HttpResponse("Forbidden", content_type="text/plain", status=403)


def _phone_from_twilio_party(value):
    """PSTN番号またはSIP URIのuser部から、国内比較用の電話番号を取り出す。"""
    party = str(value or "").strip()
    if not party:
        return ""
    angle_match = re.search(r"<([^>]+)>", party)
    if angle_match:
        party = angle_match.group(1)
    party = re.sub(r"^(?:sip|sips|tel):", "", party, flags=re.IGNORECASE)
    party = party.split("@", 1)[0]
    party = party.split(";", 1)[0]
    party = party.split("?", 1)[0]
    return normalize_phone(party)


def _twilio_request_phone(request, *field_names):
    for field_name in field_names:
        phone = _phone_from_twilio_party(request.data.get(field_name, ""))
        if phone:
            return phone
    return ""


def _twilio_request_caller_phone(request, *field_names):
    """発信者番号非通知でも着信自体は拒否せず、顧客未照合として扱う。"""
    phone = _twilio_request_phone(request, *field_names)
    if phone:
        return phone
    for field_name in field_names:
        party = str(request.data.get(field_name, "")).strip().lower()
        if any(
            value in party
            for value in ("anonymous", "unknown", "unavailable", "restricted", "private")
        ):
            return "anonymous"
    return ""


def _configured_twilio_sip_uri():
    sip_uri = settings.TWILIO_SIP_URI.strip()
    if sip_uri.lower().startswith("sip:"):
        sip_uri = sip_uri[4:]
    if not re.fullmatch(r"[A-Za-z0-9_.!~*'()%+\-]+@[A-Za-z0-9.-]+\.sip\.twilio\.com", sip_uri):
        return ""
    return sip_uri


def _legacy_store_twilio_sip_uri(store):
    username = (store.sip_username or "").strip()
    domain = (store.sip_domain or "").strip().lower()
    if username and domain:
        sip_uri = f"{username}@{domain}"
        if re.fullmatch(r"[A-Za-z0-9_.!~*'()%+\-]+@[A-Za-z0-9.-]+\.sip\.twilio\.com", sip_uri):
            return sip_uri
    return _configured_twilio_sip_uri()


def _store_twilio_sip_uris(store):
    devices = store.sip_reception_devices.all()
    if devices.exists():
        domain = (store.sip_domain or "").strip().lower()
        if not re.fullmatch(r"[a-z0-9][a-z0-9.-]*\.sip\.twilio\.com", domain):
            return []
        active_uris = [
            f"{username}@{domain}"
            for username in devices.filter(is_active=True, provisioned_at__isnull=False)
            .order_by("created_at", "id")
            .values_list("sip_username", flat=True)[:10]
        ]
        if active_uris:
            return active_uris
        if devices.filter(provisioned_at__isnull=False).exists() or not devices.filter(is_active=True).exists():
            return []
        legacy_uri = _legacy_store_twilio_sip_uri(store)
        return [legacy_uri] if legacy_uri else []
    legacy_uri = _legacy_store_twilio_sip_uri(store)
    return [legacy_uri] if legacy_uri else []


def _twilio_sip_credential_api_configured():
    return bool(
        settings.TWILIO_ACCOUNT_SID
        and settings.TWILIO_AUTH_TOKEN
        and settings.TWILIO_SIP_CREDENTIAL_LIST_SID
    )


def _sip_settings_payload(store):
    return {
        "sip_domain": store.sip_domain or "",
        "credential_api_configured": _twilio_sip_credential_api_configured(),
        "configured": bool(store.sip_domain and _twilio_sip_credential_api_configured()),
        "max_devices": 10,
    }


def _twilio_sip_credentials():
    from twilio.rest import Client

    return Client(
        settings.TWILIO_ACCOUNT_SID,
        settings.TWILIO_AUTH_TOKEN,
    ).sip.credential_lists(
        settings.TWILIO_SIP_CREDENTIAL_LIST_SID,
    ).credentials


def _create_twilio_sip_credential(username, password):
    return _twilio_sip_credentials().create(
        username=username,
        password=password,
    ).sid


def _update_twilio_sip_credential(credential_sid, password):
    _twilio_sip_credentials()(credential_sid).update(password=password)


def _delete_twilio_sip_credential(credential_sid):
    return _twilio_sip_credentials()(credential_sid).delete()


def _device_payload(device):
    return {
        "id": device.pk,
        "label": device.label,
        "sip_username": device.sip_username,
        "is_active": device.is_active,
        "provisioned_at": device.provisioned_at,
        "disabled_at": device.disabled_at,
        "created_at": device.created_at,
        "revocation_pending": bool(
            not device.is_active and device.twilio_credential_sid
        ),
    }


def _issue_device_provisioning_link(request, device):
    now = timezone.now()
    device.provisioning_links.filter(used_at__isnull=True).update(used_at=now)
    token = secrets.token_urlsafe(32)
    expires_at = now + timedelta(minutes=10)
    SipProvisioningLink.objects.create(
        store=device.store,
        device=device,
        token_hash=hashlib.sha256(token.encode()).hexdigest(),
        expires_at=expires_at,
        created_by=request.user,
    )
    path = f"/api/provisioning/groundwire/{token}/"
    return {
        "device": _device_payload(device),
        "provisioning_url": request.build_absolute_uri(path),
        "expires_at": expires_at,
    }


def _build_groundwire_setup_page(store, device):
    fields = (
        ("タイトル", f"{store.name} - {device.label}"),
        ("ユーザー名", device.sip_username),
        ("パスワード", device.provisioning_password),
        ("ドメイン", store.sip_domain),
        ("プロキシ", "sip.tokyo.twilio.com"),
        ("トランスポートプロトコル", "tls (sip)"),
    )
    field_html = "".join(
        f"""
        <div class="field">
          <label>{escape(label)}</label>
          <div class="copy-row">
            <input type="text" value="{escape(str(value))}" readonly autocomplete="off">
            <button type="button" onclick="copyField(this)">コピー</button>
          </div>
        </div>
        """
        for label, value in fields
    )
    return f"""<!doctype html>
<html lang="ja">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Groundwire受付設定</title>
  <style>
    * {{ box-sizing: border-box; }}
    body {{ margin: 0; background: #f4f7f7; color: #273332; font-family: -apple-system, BlinkMacSystemFont, "Helvetica Neue", sans-serif; }}
    main {{ width: min(100% - 24px, 560px); margin: 24px auto; }}
    .card {{ background: white; border-radius: 16px; padding: 22px; box-shadow: 0 8px 28px rgba(24, 73, 68, .10); }}
    h1 {{ margin: 0 0 8px; color: #258f84; font-size: 24px; }}
    .lead {{ margin: 0 0 20px; line-height: 1.7; }}
    .steps {{ margin: 0 0 22px; padding-left: 22px; line-height: 1.8; }}
    .field {{ margin-top: 16px; }}
    label {{ display: block; margin-bottom: 6px; font-weight: 700; }}
    .copy-row {{ display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: 8px; }}
    input {{ width: 100%; min-height: 46px; border: 1px solid #cdd9d8; border-radius: 9px; padding: 10px 12px; font-size: 16px; background: #f9fbfb; }}
    button, .app-link {{ min-height: 46px; border: 0; border-radius: 9px; padding: 10px 14px; background: #258f84; color: white; font-size: 15px; font-weight: 700; text-decoration: none; }}
    .app-link {{ display: block; margin-top: 20px; text-align: center; }}
    .finish {{ width: 100%; margin-top: 12px; }}
    .warning {{ margin-top: 20px; padding: 12px; border-radius: 10px; background: #fff4dd; color: #76520a; font-size: 14px; line-height: 1.6; }}
  </style>
</head>
<body>
  <main>
    <section class="card">
      <h1>Groundwire受付設定</h1>
      <p class="lead">Groundwireの「新しいSIPアカウント」へ、以下を順番にコピーしてください。</p>
      <ol class="steps">
        <li>Groundwireを開き「設定 → Accounts → ＋ → New SIP Account」を選ぶ</li>
        <li>タイトル、ユーザー名、パスワード、ドメインを入力する</li>
        <li>ドメインの下にある「詳細設定」を開き、「プロキシ」へ下の値を入力する</li>
        <li>詳細設定の下部にある「トランスポートプロトコル」で「tls (sip)」を選ぶ</li>
        <li>右上の「完了」を押して保存する</li>
        <li>通知とマイクを許可し、アカウント表示が緑色になれば完了</li>
      </ol>
      {field_html}
      <a class="app-link" href="https://apps.apple.com/jp/app/groundwire-voip-sip-softphone/id378503081">GroundwireをApp Storeで開く</a>
      <button class="finish" type="button" onclick="finishSetup(this)">設定完了</button>
      <div class="warning">この画面には受付電話の認証情報が含まれます。有効期限内は再表示できます。Groundwireが緑色になったら「設定完了」を押し、スクリーンショットや第三者への転送はしないでください。</div>
    </section>
  </main>
  <script>
    async function copyField(button) {{
      const input = button.previousElementSibling;
      try {{
        await navigator.clipboard.writeText(input.value);
        button.textContent = 'コピー済み';
      }} catch (error) {{
        input.select();
        button.textContent = '長押ししてコピー';
      }}
    }}
    async function finishSetup(button) {{
      button.disabled = true;
      button.textContent = '完了処理中…';
      try {{
        const response = await fetch(window.location.pathname, {{ method: 'POST' }});
        if (!response.ok) throw new Error('finish failed');
        document.querySelector('.card').innerHTML = '<h1>設定完了</h1><p class="lead">この画面を閉じてください。</p>';
      }} catch (error) {{
        button.disabled = false;
        button.textContent = 'もう一度、設定完了を押す';
      }}
    }}
  </script>
</body>
</html>"""


class StoreSipProvisioningSettingsView(APIView):
    permission_classes = [IsAuthenticated, IsPlatformAdmin]

    @extend_schema(
        operation_id="store_sip_provisioning_settings_get",
        responses=OpenApiTypes.OBJECT,
    )
    def get(self, request):
        return Response(_sip_settings_payload(get_user_store(request)))

    @extend_schema(
        operation_id="store_sip_provisioning_settings_update",
        request=OpenApiTypes.OBJECT,
        responses=OpenApiTypes.OBJECT,
    )
    def patch(self, request):
        store = get_user_store(request)
        domain = (request.data.get("sip_domain") or "").strip().lower()
        if not re.fullmatch(r"[a-z0-9][a-z0-9.-]*\.sip\.twilio\.com", domain):
            return Response(
                {"detail": "Twilio SIP Domainの形式が正しくありません。"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        store.sip_domain = domain
        store.save(update_fields=["sip_domain"])
        return Response(_sip_settings_payload(store))


class SipReceptionDeviceListCreateView(APIView):
    permission_classes = [IsAuthenticated, IsPlatformAdmin]

    @extend_schema(
        operation_id="sip_reception_device_list",
        responses=OpenApiTypes.OBJECT,
    )
    def get(self, request):
        store = get_user_store(request)
        return Response([
            _device_payload(device)
            for device in store.sip_reception_devices.all()
        ])

    @extend_schema(
        operation_id="sip_reception_device_create",
        request=OpenApiTypes.OBJECT,
        responses=OpenApiTypes.OBJECT,
    )
    def post(self, request):
        store = get_user_store(request)
        label = str(request.data.get("label") or "").strip()
        if not label or len(label) > 80:
            return Response(
                {"detail": "端末名を80文字以内で入力してください。"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if not store.sip_domain:
            return Response(
                {"detail": "Twilio SIP Domainを先に保存してください。"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if not _twilio_sip_credential_api_configured():
            return Response(
                {"detail": "Twilioの端末認証APIが設定されていません。"},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        if store.sip_reception_devices.filter(is_active=True).count() >= 10:
            return Response(
                {"detail": "1店舗に登録できる受付端末は10台までです。"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        username = f"roomink-{store.pk}-{secrets.token_hex(6)}"
        password = secrets.token_urlsafe(24)
        try:
            credential_sid = _create_twilio_sip_credential(username, password)
        except Exception:
            logger.exception("Twilio SIP credential creation failed for store=%s", store.pk)
            return Response(
                {"detail": "Twilioで端末認証を作成できませんでした。"},
                status=status.HTTP_502_BAD_GATEWAY,
            )

        try:
            with transaction.atomic():
                device = SipReceptionDevice.objects.create(
                    store=store,
                    label=label,
                    sip_username=username,
                    provisioning_password=password,
                    twilio_credential_sid=credential_sid,
                    created_by=request.user,
                )
                payload = _issue_device_provisioning_link(request, device)
        except Exception:
            try:
                _delete_twilio_sip_credential(credential_sid)
            except Exception:
                logger.exception("Orphaned Twilio SIP credential cleanup failed")
            raise
        return Response(payload, status=status.HTTP_201_CREATED)


class SipReceptionDeviceProvisionView(APIView):
    permission_classes = [IsAuthenticated, IsPlatformAdmin]

    @extend_schema(
        operation_id="sip_reception_device_provision",
        request=None,
        responses=OpenApiTypes.OBJECT,
    )
    def post(self, request, device_id):
        device = SipReceptionDevice.objects.filter(
            pk=device_id,
            store=get_user_store(request),
            is_active=True,
        ).first()
        if not device:
            return Response(status=status.HTTP_404_NOT_FOUND)
        if not device.twilio_credential_sid:
            return Response(
                {"detail": "Twilio端末認証が見つかりません。新しい端末を登録してください。"},
                status=status.HTTP_409_CONFLICT,
            )

        password = secrets.token_urlsafe(24)
        try:
            _update_twilio_sip_credential(device.twilio_credential_sid, password)
        except Exception:
            logger.exception("Twilio SIP credential update failed for device=%s", device.pk)
            return Response(
                {"detail": "Twilioで端末認証を更新できませんでした。"},
                status=status.HTTP_502_BAD_GATEWAY,
            )

        with transaction.atomic():
            device.provisioning_password = password
            device.provisioned_at = None
            device.save(update_fields=["provisioning_password", "provisioned_at", "updated_at"])
            payload = _issue_device_provisioning_link(request, device)
        return Response(payload, status=status.HTTP_201_CREATED)


class SipReceptionDeviceDeactivateView(APIView):
    permission_classes = [IsAuthenticated, IsPlatformAdmin]

    @extend_schema(
        operation_id="sip_reception_device_deactivate",
        request=None,
        responses=OpenApiTypes.OBJECT,
    )
    def post(self, request, device_id):
        device = SipReceptionDevice.objects.filter(
            pk=device_id,
            store=get_user_store(request),
        ).first()
        if not device:
            return Response(status=status.HTTP_404_NOT_FOUND)

        now = timezone.now()
        with transaction.atomic():
            device.is_active = False
            device.disabled_at = device.disabled_at or now
            device.provisioning_password = ""
            device.save(update_fields=[
                "is_active", "disabled_at", "provisioning_password", "updated_at",
            ])
            device.provisioning_links.filter(used_at__isnull=True).update(used_at=now)

        credential_sid = device.twilio_credential_sid
        if credential_sid:
            try:
                _delete_twilio_sip_credential(credential_sid)
            except Exception:
                logger.exception("Twilio SIP credential deletion failed for device=%s", device.pk)
                return Response(
                    {
                        "detail": "端末への着信は停止しましたが、Twilio認証の削除に失敗しました。再試行してください。",
                        "device": _device_payload(device),
                    },
                    status=status.HTTP_502_BAD_GATEWAY,
                )
            device.twilio_credential_sid = ""
            device.save(update_fields=["twilio_credential_sid", "updated_at"])
        return Response({"device": _device_payload(device)})


class GroundwireProvisioningView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]

    @extend_schema(
        operation_id="groundwire_provisioning",
        responses=OpenApiTypes.STR,
    )
    def get(self, request, token):
        token_hash = hashlib.sha256(token.encode()).hexdigest()
        with transaction.atomic():
            try:
                link = (
                    SipProvisioningLink.objects.select_for_update(of=("self",))
                    .select_related("store", "device")
                    .get(token_hash=token_hash)
                )
            except SipProvisioningLink.DoesNotExist:
                return HttpResponse(status=404)

            if link.used_at is not None:
                return HttpResponse(status=410)
            if link.expires_at <= timezone.now():
                link.used_at = timezone.now()
                link.save(update_fields=["used_at"])
                if link.device and link.device.provisioning_password:
                    link.device.provisioning_password = ""
                    link.device.save(update_fields=["provisioning_password", "updated_at"])
                return HttpResponse(status=410)
            store = link.store
            device = link.device
            if (
                not device
                or not device.is_active
                or not device.provisioning_password
                or not store.sip_domain
            ):
                return HttpResponse(status=410)

            body = _build_groundwire_setup_page(store, device)

        response = HttpResponse(body, content_type="text/html; charset=utf-8")
        response["Cache-Control"] = "no-store"
        response["Pragma"] = "no-cache"
        response["X-Robots-Tag"] = "noindex, nofollow"
        response["Referrer-Policy"] = "no-referrer"
        response["Content-Security-Policy"] = (
            "default-src 'none'; style-src 'unsafe-inline'; "
            "script-src 'unsafe-inline'; connect-src 'self'; "
            "img-src 'none'; form-action 'none'; base-uri 'none'"
        )
        return response

    @extend_schema(
        operation_id="groundwire_provisioning_complete",
        request=None,
        responses={204: None},
    )
    def post(self, request, token):
        token_hash = hashlib.sha256(token.encode()).hexdigest()
        with transaction.atomic():
            try:
                link = (
                    SipProvisioningLink.objects.select_for_update(of=("self",))
                    .select_related("device")
                    .get(token_hash=token_hash)
                )
            except SipProvisioningLink.DoesNotExist:
                return HttpResponse(status=404)
            if link.used_at is not None or link.expires_at <= timezone.now():
                return HttpResponse(status=410)
            device = link.device
            if not device or not device.is_active or not device.provisioning_password:
                return HttpResponse(status=410)
            now = timezone.now()
            link.used_at = now
            link.save(update_fields=["used_at"])
            device.provisioning_password = ""
            device.provisioned_at = now
            device.save(update_fields=["provisioning_password", "provisioned_at", "updated_at"])
        response = HttpResponse(status=204)
        response["Cache-Control"] = "no-store"
        return response


def _twilio_regulatory_status_value(request, *keys):
    for key in keys:
        value = request.data.get(key)
        if value:
            return str(value).strip()
    return ""


@extend_schema(
    operation_id="twilio_regulatory_status_webhook",
    request=OpenApiTypes.OBJECT,
    responses=OpenApiTypes.STR,
)
@csrf_exempt
@api_view(["POST"])
@authentication_classes([])
@permission_classes([AllowAny])
def twilio_regulatory_status_webhook(request):
    """Twilio Regulatory Bundle の審査状態変更を監視ログへ反映する。"""
    if not _is_valid_twilio_request(request):
        return _twilio_forbidden_response()

    bundle_sid = _twilio_regulatory_status_value(
        request, "BundleSID", "BundleSid", "bundle_sid"
    )
    bundle_status = _twilio_regulatory_status_value(request, "Status", "status")
    failure_reason = _twilio_regulatory_status_value(
        request, "FailureReason", "failure_reason"
    )

    if not bundle_sid or not bundle_status:
        logger.warning("Twilio regulatory webhook: missing BundleSID or Status")
        return HttpResponse("Bad Request", content_type="text/plain", status=400)

    normalized_status = bundle_status.lower().replace("_", "-")
    if normalized_status in {"twilio-rejected", "rejected"}:
        if failure_reason:
            safe_reason = " ".join(failure_reason.split())[:500]
            logger.warning(
                "Twilio regulatory rejection detail: BundleSid=%s Reason=%s",
                bundle_sid,
                safe_reason,
            )
        logger.error("Twilio regulatory bundle rejected: BundleSid=%s", bundle_sid)
    elif normalized_status in {"twilio-approved", "approved"}:
        logger.info("Twilio regulatory bundle approved: BundleSid=%s", bundle_sid)
    else:
        logger.info(
            "Twilio regulatory bundle status changed: BundleSid=%s Status=%s",
            bundle_sid,
            normalized_status,
        )

    return HttpResponse("ok", content_type="text/plain")


@extend_schema(operation_id="twilio_voice_webhook", request=OpenApiTypes.OBJECT, responses=OpenApiTypes.STR)
@csrf_exempt
@api_view(["POST"])
@authentication_classes([])
@permission_classes([AllowAny])
def twilio_voice_webhook(request):
    """
    POST /api/webhook/twilio/voice/
    Twilio Voice webhook: 着信時に呼ばれる。
    form-encoded で From, To, CallSid, CallStatus が届く。
    既存 CTI ロジックで CallLog を作成し、TwiML を返す。
    """
    if not _is_valid_twilio_request(request):
        return _twilio_forbidden_response()

    call_sid = request.data.get("CallSid", "")
    raw_from = request.data.get("From", "")
    raw_to = request.data.get("To", "")
    call_status = request.data.get("CallStatus", "")

    logger.info(
        "Twilio voice webhook: CallSid=%s From=%s To=%s Status=%s",
        call_sid, _mask_phone(raw_from), _mask_phone(raw_to), call_status,
    )

    from_phone = _twilio_request_caller_phone(
        request,
        "From", "Caller", "SipHeader_X-Original-From", "SipHeader_X-Caller-Number",
    )
    to_phone = _twilio_request_phone(
        request,
        "To", "Called", "SipHeader_X-Original-To", "SipHeader_X-Called-Number",
    )
    if not call_sid or not from_phone or not to_phone:
        logger.warning("Twilio voice webhook: missing required fields")
        return HttpResponse(
            '<?xml version="1.0" encoding="UTF-8"?><Response><Say language="ja-JP">エラーが発生しました</Say></Response>',
            content_type="application/xml",
            status=400,
        )

    logger.info(
        "Twilio voice: normalized from=%s to=%s",
        _mask_phone(from_phone), _mask_phone(to_phone),
    )

    # to_phone → StorePhoneNumber で store 特定
    store_phone = StorePhoneNumber.objects.select_related("store").filter(phone=to_phone, is_active=True).first()
    if not store_phone:
        logger.warning(
            "Twilio voice: StorePhoneNumber not found for to=%s",
            _mask_phone(to_phone),
        )
        return HttpResponse(
            '<?xml version="1.0" encoding="UTF-8"?><Response><Say language="ja-JP">この番号は登録されていません</Say></Response>',
            content_type="application/xml",
        )

    call, created, route_matches = _record_inbound_call(
        contact_id=call_sid,
        store_phone=store_phone,
        from_phone=from_phone,
    )
    if not route_matches:
        logger.warning("Twilio voice rejected: CallSid route did not match its original record")
        return HttpResponse(
            '<?xml version="1.0" encoding="UTF-8"?><Response><Say language="ja-JP">エラーが発生しました</Say></Response>',
            content_type="application/xml",
            status=409,
        )

    store = store_phone.store
    customer = call.customer

    from .services.voice_diagnostics import record_voice_event
    record_voice_event(call, "inbound_received", request.data)

    # TwiML レスポンス（受付メッセージ + 登録済みSIP端末への接続）
    customer_name = customer.display_name if customer and customer.display_name else ""
    if customer_name:
        say_text = f"お電話ありがとうございます。{customer_name}様ですね。少々お待ちください。"
    else:
        say_text = "お電話ありがとうございます。少々お待ちください。"

    voice_response = VoiceResponse()
    voice_response.say(say_text, language="ja-JP")

    from .voice_routing import configured, eligible_devices
    work_devices = eligible_devices(store.pk) if store.voice_receiver == "work" and configured() else []
    if work_devices and len(work_devices) <= 10:
        record_voice_event(call, "work_route_requested", {"CallSid": call_sid})
        callback = settings.TWILIO_WEBHOOK_PUBLIC_BASE_URL + "/api/webhook/twilio/work-status/"
        dial = voice_response.dial(answer_on_bridge=True, timeout=30, action=callback, method="POST")
        for device in work_devices:
            record_voice_event(call, "work_target_requested", {
                "CallSid": call_sid, "DeviceId": str(device.pk),
            })
            dial.client("roomink_work_" + device.pk.hex,
                        status_callback=callback + "?parent=" + call_sid,
                        status_callback_event="initiated ringing answered completed", status_callback_method="POST")
        return HttpResponse(str(voice_response), content_type="application/xml")

    # No eligible Work receiver/configuration: preserve the existing SIP escape path.
    sip_uris = _store_twilio_sip_uris(store)
    if not sip_uris:
        logger.error("Twilio SIP reception is not configured")
        record_voice_event(call, "sip_not_configured", {"CallSid": call_sid})
        voice_response.say(
            "申し訳ありません。ただいま電話をおつなぎできません。",
            language="ja-JP",
        )
        return HttpResponse(str(voice_response), content_type="application/xml")

    callback = settings.TWILIO_WEBHOOK_PUBLIC_BASE_URL + "/api/webhook/twilio/diagnostics/"
    dial = Dial(answer_on_bridge=True, timeout=30, action=callback, method="POST")
    record_voice_event(call, "sip_route_requested", {"CallSid": call_sid})
    for sip_uri in sip_uris:
        # Groundwire is registered over TLS. Keep the endpoint leg on TLS even
        # though the shared carrier ingress must accept UDP/5060.
        dial.sip(f"sip:{sip_uri};transport=tls", status_callback=callback,
                 status_callback_event="initiated ringing answered completed", status_callback_method="POST")
    voice_response.append(dial)
    return HttpResponse(str(voice_response), content_type="application/xml")


@extend_schema(operation_id="twilio_status_webhook", request=OpenApiTypes.OBJECT, responses=OpenApiTypes.STR)
@csrf_exempt
@api_view(["POST"])
@authentication_classes([])
@permission_classes([AllowAny])
def twilio_status_webhook(request):
    """
    POST /api/webhook/twilio/status/
    Twilio StatusCallback: 通話ステータス変更時に呼ばれる。
    completed / no-answer / busy / failed / canceled を CallLog に反映。
    """
    if not _is_valid_twilio_request(request):
        return _twilio_forbidden_response()

    call_sid = request.data.get("CallSid", "")
    call_status = request.data.get("CallStatus", "")
    raw_from = request.data.get("From", "")
    raw_to = request.data.get("To", "")

    logger.info(
        "Twilio status webhook: CallSid=%s Status=%s From=%s To=%s",
        call_sid, call_status, _mask_phone(raw_from), _mask_phone(raw_to),
    )

    if not call_sid:
        return HttpResponse("ok", content_type="text/plain")

    try:
        call = CallLog.objects.get(contact_id=call_sid)
    except CallLog.DoesNotExist:
        # Fallback: voice webhook で CallLog が作られなかった場合、ここで作成を試みる
        from_phone = _twilio_request_caller_phone(
            request,
            "From", "Caller", "SipHeader_X-Original-From", "SipHeader_X-Caller-Number",
        )
        to_phone = _twilio_request_phone(
            request,
            "To", "Called", "SipHeader_X-Original-To", "SipHeader_X-Called-Number",
        )
        if from_phone and to_phone:
            store_phone = StorePhoneNumber.objects.select_related("store").filter(phone=to_phone, is_active=True).first()
            if store_phone:
                store = store_phone.store
                customer = Customer.objects.filter(store=store, phone=from_phone).first()
                call = CallLog.objects.create(
                    contact_id=call_sid,
                    store=store,
                    from_phone=from_phone,
                    to_phone=to_phone,
                    customer=customer,
                    status=CallLog.Status.NEW,
                )
                logger.info("Twilio status fallback: created CallLog#%s for %s", call.pk, call_sid)
            else:
                logger.warning(
                    "Twilio status fallback: StorePhoneNumber not found for to=%s",
                    _mask_phone(to_phone),
                )
                return HttpResponse("ok", content_type="text/plain")
        else:
            logger.warning(
                "Twilio status webhook: CallLog not found for %s and no caller/called number for fallback",
                call_sid,
            )
            return HttpResponse("ok", content_type="text/plain")

    from .services.voice_diagnostics import record_voice_event
    record_voice_event(call, "inbound_status", request.data)
    duration_raw = request.data.get("CallDuration", "")
    duration_seconds = int(duration_raw) if str(duration_raw).isdigit() else 0
    if duration_seconds > call.duration_seconds:
        call.duration_seconds = duration_seconds
        call.save(update_fields=["duration_seconds", "updated_at"])

    # オペレーターが既に対応完了にしている場合はステータスを上書きしない
    if call.status in (CallLog.Status.DONE,):
        return HttpResponse("ok", content_type="text/plain")

    # Twilio ステータス → Roomink ステータスへのマッピング
    # 通話不成立(failed/busy/no-answer/canceled)のみ MISSED に遷移する。
    # completed は通話成立なので、NEW のまま画面パネルに残し、人間が対応完了するまで消さない。
    if call_status in ("no-answer", "busy", "failed", "canceled"):
        call.status = CallLog.Status.MISSED
        call.save(update_fields=["status", "updated_at"])

    return HttpResponse("ok", content_type="text/plain")


@extend_schema(operation_id="twilio_diagnostics_webhook", request=OpenApiTypes.OBJECT, responses=OpenApiTypes.STR)
@csrf_exempt
@api_view(["POST"])
@authentication_classes([])
@permission_classes([AllowAny])
def twilio_diagnostics_webhook(request):
    if not _is_valid_twilio_request(request):
        return _twilio_forbidden_response()
    # Dial action carries the parent CallSid; child progress carries ParentCallSid.
    parent = request.data.get("ParentCallSid") or request.data.get("CallSid", "")
    call = CallLog.objects.filter(contact_id=parent).first()
    if call:
        from .services.voice_diagnostics import record_voice_event
        record_voice_event(call, "dial_result" if "DialCallStatus" in request.data else "sip_progress", request.data)
    return HttpResponse('<?xml version="1.0" encoding="UTF-8"?><Response/>', content_type="application/xml")


@document_object_api_view
class PlatformDashboardView(APIView):
    """Roomink全体の契約・通信利用状況。スーパーユーザー専用。"""

    permission_classes = [IsAuthenticated, IsPlatformAdmin]

    def get(self, request):
        stores = Store.objects.order_by("id")
        requested_month = request.query_params.get("month")
        rows = []
        for store in stores:
            try:
                month = parse_usage_month(requested_month, store.timezone)
            except ValueError as exc:
                return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
            start, end = usage_month_bounds(month, store.timezone)
            monthly_calls = CallLog.objects.filter(
                store=store,
                created_at__gte=start,
                created_at__lt=end,
            )
            call_totals = monthly_calls.aggregate(
                count=Count("id"),
                duration_seconds=Sum("duration_seconds"),
                last_at=Max("created_at"),
            )
            active_phones = list(
                store.phone_numbers.filter(is_active=True)
                .order_by("id")
                .values("id", "phone", "source_phone", "label")
            )
            active_devices = list(
                store.sip_reception_devices.filter(is_active=True)
                .order_by("id")
                .values("id", "label", "provisioned_at")
            )
            sms = sms_usage_summary(store, month=month)
            rows.append({
                "id": store.id,
                "name": store.name,
                "slug": store.slug,
                "contact_phone": store.guest_contact_phone,
                "phones": active_phones,
                "devices": active_devices,
                "connection_ready": bool(active_phones and any(d["provisioned_at"] for d in active_devices)),
                "calls": {
                    "count": call_totals["count"] or 0,
                    "duration_seconds": call_totals["duration_seconds"] or 0,
                    "unresolved": CallLog.objects.filter(
                        store=store,
                        status__in=[CallLog.Status.NEW, CallLog.Status.IN_PROGRESS],
                    ).count(),
                    "last_at": call_totals["last_at"],
                },
                "sms": sms,
            })
        active_store = get_user_store(request)
        return Response({
            "month": rows[0]["sms"]["month"] if rows else requested_month,
            "active_store_id": active_store.id if active_store else None,
            "stores": rows,
        })


@document_object_api_view
class PlatformActiveStoreView(APIView):
    """運営管理者が通常の店舗画面で操作する対象店舗を切り替える。"""

    permission_classes = [IsAuthenticated, IsPlatformAdmin]

    def post(self, request):
        try:
            store_id = int(request.data.get("store_id"))
        except (TypeError, ValueError):
            return Response(
                {"detail": "store_id を指定してください"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        store = Store.objects.filter(pk=store_id).first()
        if not store:
            return Response({"detail": "店舗が見つかりません"}, status=status.HTTP_404_NOT_FOUND)
        request.session["platform_store_id"] = store.id
        request.session.modified = True
        return Response({"ok": True, "store_id": store.id, "store_name": store.name})


@extend_schema(operation_id="twilio_sms_status_webhook", request=OpenApiTypes.OBJECT, responses=OpenApiTypes.STR)
@csrf_exempt
@api_view(["POST"])
@authentication_classes([])
@permission_classes([AllowAny])
def twilio_sms_status_webhook(request):
    """Twilio SMSの配信結果と確定セグメント数をSmsLogへ反映する。"""
    if not _is_valid_twilio_request(request):
        return _twilio_forbidden_response()

    message_sid = request.data.get("MessageSid", "")
    message_status = request.data.get("MessageStatus", "")
    if not message_sid:
        return HttpResponse("ok", content_type="text/plain")

    with transaction.atomic():
        sms_log = SmsLog.objects.select_for_update().filter(provider_message_id=message_sid).first()
        if sms_log is None:
            logger.warning("Twilio SMS status: SmsLog not found sid=%s", message_sid)
            return HttpResponse("ok", content_type="text/plain")

        now = timezone.now()
        current_rank = (
            3 if sms_log.delivered_at is not None or sms_log.provider_status == "delivered"
            else 2 if sms_log.status == SmsLog.Status.FAILED
            else 1
        )
        incoming_rank = (
            3 if message_status == "delivered"
            else 2 if message_status in ("failed", "undelivered")
            else 1
        )
        update_fields = ["delivery_updated_at"]
        sms_log.delivery_updated_at = now

        # Twilio callbacks are at-least-once and can arrive out of order.  A terminal
        # delivery state must never be downgraded by an older callback.
        if incoming_rank >= current_rank:
            sms_log.provider_status = message_status
            update_fields.append("provider_status")
            if message_status == "delivered":
                sms_log.status = SmsLog.Status.SENT
                sms_log.error_message = ""
                update_fields.extend(["status", "error_message"])
                if sms_log.delivered_at is None:
                    sms_log.delivered_at = now
                    update_fields.append("delivered_at")
            elif message_status in ("failed", "undelivered"):
                sms_log.status = SmsLog.Status.FAILED
                error_code = request.data.get("ErrorCode", "")
                sms_log.error_message = f"TWILIO_{message_status.upper()}_{error_code}".rstrip("_")
                update_fields.extend(["status", "error_message"])

        callback_segments = request.data.get("NumSegments", "")
        if str(callback_segments).isdigit() and int(callback_segments) > 0:
            sms_log.segment_count = int(callback_segments)
            update_fields.append("segment_count")
        elif message_status in ("delivered", "failed", "undelivered"):
            try:
                from twilio.rest import Client

                message = Client(
                    settings.TWILIO_ACCOUNT_SID,
                    settings.TWILIO_AUTH_TOKEN,
                ).messages(message_sid).fetch()
                if str(message.num_segments).isdigit() and int(message.num_segments) > 0:
                    sms_log.segment_count = int(message.num_segments)
                    update_fields.append("segment_count")
            except Exception:
                logger.exception("Twilio SMS segment fetch failed sid=%s", message_sid)

        sms_log.save(update_fields=list(dict.fromkeys(update_fields)))
    return HttpResponse("ok", content_type="text/plain")


# ──────────────────────────────────────
# Sales
# ──────────────────────────────────────

def _parse_sales_range(request, store):
    """range / date_from / date_to パラメータを解析して (date_from, date_to) を返す。"""
    today = business_date_for_datetime(timezone.now(), store.timezone)
    range_key = request.query_params.get("range")

    if range_key == "today":
        return today, today
    elif range_key == "week":
        # 月曜始まり
        mon = today - timedelta(days=today.weekday())
        return mon, today
    elif range_key == "month":
        return today.replace(day=1), today
    else:
        df = request.query_params.get("date_from")
        dt = request.query_params.get("date_to")
        if not df or not dt:
            return None, None
        try:
            return date_type.fromisoformat(df), date_type.fromisoformat(dt)
        except ValueError:
            return None, None


def _require_manager(request):
    """manager でなければ PermissionDenied を返す。OK なら None。"""
    profile = get_request_profile(request)
    if profile is None or profile.role != "manager":
        from rest_framework.exceptions import PermissionDenied
        raise PermissionDenied("この機能はマネージャーのみ利用できます。")


@document_object_api_view
class SalesSummaryView(APIView):
    """GET /api/op/sales-summary/?range=today|week|month or date_from&date_to"""
    permission_classes = [IsAuthenticated, IsManager]

    def get(self, request):
        _require_manager(request)
        store = get_user_store(request)
        date_from, date_to = _parse_sales_range(request, store)
        if date_from is None:
            return Response(
                {"detail": "range (today/week/month) または date_from, date_to を指定してください"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        return Response(get_sales_summary(store, date_from, date_to))


@document_object_api_view
class SalesExportView(APIView):
    """GET /api/op/sales-export.csv?range=..."""
    permission_classes = [IsAuthenticated, IsManager]

    def get(self, request):
        _require_manager(request)
        store = get_user_store(request)
        date_from, date_to = _parse_sales_range(request, store)
        if date_from is None:
            return Response(
                {"detail": "range (today/week/month) または date_from, date_to を指定してください"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        from django.http import HttpResponse
        csv_content = get_sales_csv(store, date_from, date_to)
        resp = HttpResponse(csv_content, content_type="text/csv; charset=utf-8")
        resp["Content-Disposition"] = (
            f'attachment; filename="sales_{date_from}_{date_to}.csv"'
        )
        return resp


def _parse_sales_dashboard_filters(request):
    """cast / room / payment_method のオプションフィルタを解析する（不正値は無視して絞り込みなし扱い）。"""
    def _int_or_none(v):
        try:
            return int(v)
        except (TypeError, ValueError):
            return None

    cast_id = _int_or_none(request.query_params.get("cast"))
    room_id = _int_or_none(request.query_params.get("room"))
    payment_method = request.query_params.get("payment_method") or None
    if payment_method not in Order.PaymentMethod.values:
        payment_method = None
    return cast_id, room_id, payment_method


@document_object_api_view
class SalesDashboardView(APIView):
    """GET /api/op/sales-dashboard/?range=today|week|month or date_from&date_to&cast=&room=&payment_method=

    Phase 3-D: manager向け売上集計ダッシュボード。既存 SalesSummaryView（/op/sales-summary/、Sales.vue用）
    とは独立した別APIで、決済方法別/キャスト別（給与見込み込み）/部屋別の内訳を追加で返す。
    """
    permission_classes = [IsAuthenticated, IsManager]

    def get(self, request):
        _require_manager(request)
        store = get_user_store(request)
        date_from, date_to = _parse_sales_range(request, store)
        if date_from is None:
            return Response(
                {"detail": "range (today/week/month) または date_from, date_to を指定してください"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        cast_id, room_id, payment_method = _parse_sales_dashboard_filters(request)
        return Response(get_sales_dashboard(store, date_from, date_to, cast_id, room_id, payment_method))


@document_object_api_view
class SalesDashboardCastDetailView(APIView):
    """GET /api/op/sales-dashboard/cast-detail/?date_from=&date_to=&cast="""
    permission_classes = [IsAuthenticated, IsManager]

    def get(self, request):
        _require_manager(request)
        store = get_user_store(request)
        date_from, date_to = _parse_sales_range(request, store)
        if date_from is None:
            return Response(
                {"detail": "range (today/week/month) または date_from, date_to を指定してください"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        cast_id, room_id, payment_method = _parse_sales_dashboard_filters(request)
        if cast_id is None:
            return Response(
                {"detail": "cast は必須です"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        cast = get_object_or_404(Cast, pk=cast_id, store=store)
        return Response(
            get_sales_cast_detail(
                store,
                date_from,
                date_to,
                cast,
                room_id=room_id,
                payment_method=payment_method,
            )
        )


@document_object_api_view
class SalesDashboardExportView(APIView):
    """GET /api/op/sales-dashboard-export.csv?range=... または date_from&date_to&cast=&room=&payment_method=

    集計値（サマリー/決済方法別/キャスト別/部屋別/日別）をセクション区切りのCSVで出力する。
    """
    permission_classes = [IsAuthenticated, IsManager]

    def get(self, request):
        _require_manager(request)
        store = get_user_store(request)
        date_from, date_to = _parse_sales_range(request, store)
        if date_from is None:
            return Response(
                {"detail": "range (today/week/month) または date_from, date_to を指定してください"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        cast_id, room_id, payment_method = _parse_sales_dashboard_filters(request)
        csv_content = get_sales_dashboard_csv(store, date_from, date_to, cast_id, room_id, payment_method)
        resp = HttpResponse(csv_content, content_type="text/csv; charset=utf-8")
        resp["Content-Disposition"] = (
            f'attachment; filename="sales_dashboard_{date_from}_{date_to}.csv"'
        )
        return resp


@document_object_api_view
class CustomerExportView(APIView):
    """GET /api/op/customers-export.csv — 現在の店舗の顧客一覧をCSV出力（manager限定）"""
    permission_classes = [IsAuthenticated, IsManager]

    def get(self, request):
        _require_manager(request)
        store = get_user_store(request)

        output = io.StringIO()
        output.write("\ufeff")  # BOM
        writer = csv.writer(output)
        writer.writerow([
            "ID", "名前", "電話番号", "メールアドレス", "利用履歴", "フラグ",
            "出禁種別", "顧客メモ", "運営メモ",
        ])
        from .utils.csv_safe import sanitize_csv_row
        for c in Customer.objects.filter(store=store).order_by("id"):
            writer.writerow(sanitize_csv_row([
                c.id,
                c.display_name,
                c.phone,
                c.email,
                c.legacy_usage_history,
                c.get_flag_display(),
                c.get_ban_type_display(),
                c.memo,
                c.staff_memo,
            ]))

        from django.http import HttpResponse
        resp = HttpResponse(output.getvalue(), content_type="text/csv; charset=utf-8")
        resp["Content-Disposition"] = 'attachment; filename="customers.csv"'
        return resp


# ──────────────────────────────────────
# Daily Settlement — manager only
# ──────────────────────────────────────

@document_object_api_view
class DailySettlementView(APIView):
    """GET /api/op/daily-settlement/?date=YYYY-MM-DD"""
    permission_classes = [IsAuthenticated, SettlementAccess]
    settlement_actions = {"GET": "view"}

    def _parse_date(self, request):
        date_str = request.query_params.get("date") or request.data.get("date")
        if not date_str:
            return None, Response(
                {"detail": "date は必須です"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            return date_type.fromisoformat(date_str), None
        except ValueError:
            return None, Response(
                {"detail": "date の形式が不正です（YYYY-MM-DD）"},
                status=status.HTTP_400_BAD_REQUEST,
            )

    def get(self, request):
        store = get_user_store(request)

        d, err = self._parse_date(request)
        if err:
            return err
        from .services.daily_settlement import compute_daily_settlement
        from .services.close_review import daily_cycle, review_id
        cycle = daily_cycle(store, d)
        payload = compute_daily_settlement(
            store,
            d,
            allocation_amounts_fn=_allocation_amounts,
        )
        if payload.get("settlement_status") != "LOCKED":
            payload["review"] = review_id(store, d, cycle, payload["rows"], payload["totals"])
            if cycle:
                payload["totals"] = dict(payload["totals"], review_cycle=cycle)
        forecasts = [] if payload.get("settlement_status") == "LOCKED" else _settlement_forecasts(store, d)
        state = public_ledger(ledger(store, d, payload.get("rows", []), forecasts))
        state["manager"] = getattr(get_request_profile(request), "role", "") == "manager"
        return Response({
            **payload,
            "ledger": state,
            "open_adjustments": [
                dict(id=a.pk, cast_id=a.cast_id, cast_name=a.cast.name, amount=a.amount,
                     title=a.title, updated_at=a.updated_at.isoformat())
                for a in CastAdjustment.objects.filter(store=store, cast__store=store, date=d,
                    status=CastAdjustment.Status.OPEN).select_related("cast").order_by("pk")
            ] if "adjust" in grants(request.user, store) else [],
            "forecasts": forecasts,
        })


@document_object_api_view
class DailySettlementLockView(APIView):
    """POST /api/op/daily-settlement/lock/ — 清算確定
    body: { reviewed_date, review } or legacy { date, rows, totals }
    確定時点の数値をサーバーで再計算し、改ざん・古い画面の値を保存しない。
    """
    permission_classes = [IsAuthenticated, IsManager]

    def post(self, request):
        _require_manager(request)
        store = get_user_store(request)

        date_str = request.data.get("reviewed_date", request.data.get("date"))
        if not isinstance(date_str, str) or not date_str:
            return Response({"detail": "date は必須です"}, status=status.HTTP_400_BAD_REQUEST)
        try:
            d = date_type.fromisoformat(date_str)
        except ValueError:
            return Response({"detail": "date の形式が不正です"}, status=status.HTTP_400_BAD_REQUEST)

        with transaction.atomic():
            # 売上・雑費・ポイントの書込みもこの Store 行をロックする。
            # これにより再計算から確定までの間に数字だけが変わる競合を防ぐ。
            store = Store.objects.select_for_update().get(pk=store.pk)
            existing = DailySettlement.objects.select_for_update().filter(
                store=store,
                date=d,
                status=DailySettlement.Status.LOCKED,
            ).first()
            if existing:
                return Response({"detail": "この日は既に確定済みです"}, status=status.HTTP_400_BAD_REQUEST)

            from .services.daily_settlement import compute_daily_settlement
            live_data = compute_daily_settlement(
                store,
                d,
                allocation_amounts_fn=_allocation_amounts,
            )
            from .services.close_review import changed, daily_cycle, reviewed_day
            if not reviewed_day(request.data, store, d, daily_cycle(store, d), live_data):
                return changed(d, "別の営業日に切り替えて戻り、")
            state = ledger(store, d, live_data.get("rows", []), [])
            if any(r["required"] and (not r["closed"] or r["stale"] or r["missing"] or r["unfinished"])
                   for r in state["people"]):
                return Response({"detail": "未確定の予約・前営業日・実受取額を確認してください。"}, status=409)
            snapshot = {
                "date": date_str,
                "rows": live_data.get("rows", []),
                "totals": live_data.get("totals", {}),
            }

            settlement, _ = DailySettlement.objects.get_or_create(
                store=store, date=d,
                defaults={"status": DailySettlement.Status.OPEN},
            )
            settlement.status = DailySettlement.Status.LOCKED
            settlement.snapshot_json = snapshot
            settlement.locked_at = timezone.now()
            settlement.locked_by = request.user
            settlement.save()
            DailySettlementAuditEvent.objects.create(
                settlement=settlement,
                action=DailySettlementAuditEvent.Action.LOCK,
                snapshot_json=snapshot,
                acted_by=request.user,
            )

        return Response({"ok": True, "status": "LOCKED", "date": date_str})


@document_object_api_view
class DailySettlementUnlockView(APIView):
    """POST /api/op/daily-settlement/unlock/ — 清算ロック解除"""
    permission_classes = [IsAuthenticated, IsManager]

    def post(self, request):
        _require_manager(request)
        store = get_user_store(request)

        date_str = request.data.get("date")
        reason = (request.data.get("reason") or "").strip()
        if not date_str:
            return Response({"detail": "date は必須です"}, status=status.HTTP_400_BAD_REQUEST)
        if not reason:
            return Response({"detail": "解除理由は必須です"}, status=status.HTTP_400_BAD_REQUEST)
        try:
            d = date_type.fromisoformat(date_str)
        except ValueError:
            return Response({"detail": "date の形式が不正です"}, status=status.HTTP_400_BAD_REQUEST)

        with transaction.atomic():
            store = Store.objects.select_for_update().get(pk=store.pk)
            settlement = DailySettlement.objects.select_for_update().filter(store=store, date=d).first()
            if not settlement or settlement.status != DailySettlement.Status.LOCKED:
                return Response({"detail": "この日は確定されていません"}, status=status.HTTP_400_BAD_REQUEST)

            DailySettlementAuditEvent.objects.create(
                settlement=settlement,
                action=DailySettlementAuditEvent.Action.UNLOCK,
                snapshot_json=settlement.snapshot_json,
                reason=reason,
                acted_by=request.user,
            )
            settlement.status = DailySettlement.Status.OPEN
            settlement.snapshot_json = {}
            settlement.locked_at = None
            settlement.locked_by = None
            settlement.save()

        return Response({"ok": True, "status": "OPEN", "date": date_str})


@document_object_api_view
class DailySettlementExportView(APIView):
    """GET /api/op/daily-settlement/export/?date=YYYY-MM-DD — CSV出力"""
    permission_classes = [IsAuthenticated, IsManager]

    def get(self, request):
        _require_manager(request)
        store = get_user_store(request)

        date_str = request.query_params.get("date")
        if not date_str:
            return Response({"detail": "date は必須です"}, status=status.HTTP_400_BAD_REQUEST)
        try:
            d = date_type.fromisoformat(date_str)
        except ValueError:
            return Response({"detail": "date の形式が不正です"}, status=status.HTTP_400_BAD_REQUEST)

        # LOCKED ならスナップショット、OPEN なら都度計算
        from .services.daily_settlement import compute_daily_settlement
        data = compute_daily_settlement(
            store,
            d,
            allocation_amounts_fn=_allocation_amounts,
        )

        rows = data.get("rows", [])
        totals = data.get("totals", {})
        settlement_status = data.get("settlement_status", "OPEN")

        output = io.StringIO()
        output.write("\ufeff")  # BOM
        writer = csv.writer(output)

        # ヘッダー
        writer.writerow([
            "キャスト名", "出勤", "予約件数",
            "コース売上", "オプション売上",
            "コースバック率(%)", "OPバック率(%)",
            "バック額", "雑費", "ポイント",
            "現金件数", "現金預り", "振込額",
            "売上", "固定雑費", "当日雑費", "報酬", "店落ち",
            "現金精算額（正＝店へ残す／負＝店から支払う）",
            "前回までの未受取", "当日報酬（精算記録基準）", "受取可能額（繰越込）",
            "ルーム受取済", "事務所受取済", "未受取残（繰越込）", "過去の未登録日", "精算登録元",
        ])

        from .services.sales import settlement_store_share
        from .utils.csv_safe import sanitize_csv_row

        for r in rows:
            writer.writerow(sanitize_csv_row([
                r.get("cast_name", ""),
                r.get("shift", ""),
                r.get("order_count", 0),
                r.get("course_sales", 0),
                r.get("options_sales", 0),
                r.get("course_back_rate", 0),
                r.get("option_back_rate", 100 if r.get("option_fullback_enabled") else 0),
                r.get("back_amount", 0),
                r.get("expense_total", 0),
                r.get("point_total", 0),
                r.get("cash_order_count", 0),
                r.get("cash_sales_total", 0),
                r.get("net_pay", 0),
                r.get("total_sales", ""),
                r.get("fixed_expense_total", ""),
                r.get("daily_expense_total", ""),
                r.get("compensation", ""),
                settlement_store_share(r),
                r.get("cash_settlement_amount", ""),
                r.get("carryover_opening_amount", ""), r.get("settlement_compensation_amount", ""),
                r.get("receivable_amount", ""), r.get("room_cash_taken_amount", ""),
                r.get("office_cash_paid_amount", ""), r.get("remaining_receivable_amount", ""),
                " / ".join(r.get("unrecorded_prior_dates", [])),
                {"STORE": "店舗登録", "CAST": "本人提出"}.get(r.get("registration_source"), "未登録"),
            ]))

        # 合計行
        writer.writerow([
            "合計", "", "",
            totals.get("course_sales", 0),
            totals.get("options_sales", 0),
            "", "",
            totals.get("back_amount", 0),
            totals.get("expense_total", 0),
            totals.get("point_total", 0),
            totals.get("cash_order_count", 0),
            totals.get("cash_sales_total", 0),
            totals.get("net_pay", 0),
            totals.get("total_sales", ""),
            totals.get("fixed_expense_total", ""),
            totals.get("daily_expense_total", ""),
            totals.get("compensation", ""),
            settlement_store_share(totals),
            totals.get("cash_settlement_amount", ""),
            "", "", "", "", "", "", "", "",
        ])

        # 状態行
        writer.writerow([])
        writer.writerow(["状態", settlement_status])

        resp = HttpResponse(output.getvalue(), content_type="text/csv; charset=utf-8")
        resp["Content-Disposition"] = f'attachment; filename="daily-settlement-{date_str}.csv"'
        return resp


# ──────────────────────────────────────
# LINE Webhook
# ──────────────────────────────────────

@extend_schema(operation_id="line_webhook", request=OpenApiTypes.OBJECT, responses=OpenApiTypes.OBJECT)
@csrf_exempt
@api_view(["POST"])
@authentication_classes([])
@permission_classes([AllowAny])
def line_webhook(request):
    """POST /api/webhook/line/ — レガシー (グローバル env) LINE webhook"""
    channel_secret = getattr(settings, "LINE_CHANNEL_SECRET", "")
    channel_token = getattr(settings, "LINE_CHANNEL_ACCESS_TOKEN", "")
    return _handle_line_webhook(request, channel_secret, channel_token)


@extend_schema(operation_id="line_webhook_store", request=OpenApiTypes.OBJECT, responses=OpenApiTypes.OBJECT)
@csrf_exempt
@api_view(["POST"])
@authentication_classes([])
@permission_classes([AllowAny])
def line_webhook_store(request, webhook_token):
    """POST /api/webhook/line/<webhook_token>/ — Store 別 LINE webhook"""
    store = Store.objects.filter(line_webhook_token=webhook_token, line_is_enabled=True).first()
    if store is None:
        return Response({"detail": "Unknown webhook"}, status=status.HTTP_403_FORBIDDEN)
    return _handle_line_webhook(request, store.line_channel_secret, store.line_channel_access_token, store=store)


def _handle_line_webhook(request, channel_secret, channel_token, store=None):
    import hashlib
    import hmac
    import base64

    # 設定漏れ時に署名検証を飛ばすと、任意の第三者がイベントを偽装できる。
    if not channel_secret:
        logger.error("LINE webhook rejected because channel secret is not configured")
        return Response(
            {"detail": "LINE webhook is not configured"},
            status=status.HTTP_503_SERVICE_UNAVAILABLE,
        )

    # 署名検証
    signature = request.headers.get("X-Line-Signature", "")
    body_bytes = request.body
    hash_val = hmac.new(
        channel_secret.encode("utf-8"),
        body_bytes,
        hashlib.sha256,
    ).digest()
    expected = base64.b64encode(hash_val).decode("utf-8")
    if not hmac.compare_digest(signature, expected):
        return Response({"detail": "Invalid signature"}, status=status.HTTP_403_FORBIDDEN)

    body = request.data
    events = body.get("events", [])

    # 接続テストは受け付けるが、店舗が開始するまではユーザーイベントを処理しない。
    if store is not None and not store.line_is_operational:
        return Response({"ok": True, "status": "not_started"})

    for event in events:
        event_type = event.get("type")
        reply_token = event.get("replyToken")
        source = event.get("source", {})
        line_user_id = source.get("userId", "")

        if event_type == "follow":
            # Customers and job applicants also add the store's official LINE.
            # Registration begins only when the user explicitly sends 「登録」.
            continue

        elif event_type == "message":
            msg = event.get("message", {})
            if msg.get("type") != "text":
                continue
            code = msg.get("text", "").strip().upper()

            source_type = source.get("type", "")
            source_recipient_id = {
                Store.LineOperationsRecipientType.USER: source.get("userId", ""),
                Store.LineOperationsRecipientType.GROUP: source.get("groupId", ""),
                Store.LineOperationsRecipientType.ROOM: source.get("roomId", ""),
            }.get(source_type, "")

            # 通知先として登録済みのトークでは、通常会話を連携コードとして扱わない。
            # 返信も行わず、通知専用のトークとして静かに受け流す。
            if (
                store
                and source_recipient_id
                and source_type == store.line_operations_recipient_type
                and source_recipient_id == store.line_operations_recipient_id
            ):
                continue

            # 運営通知先の使い切りコード。store別webhookでのみ受け付ける。
            if store and code == store.line_operations_link_code:
                if not source_recipient_id:
                    _line_reply(
                        channel_token,
                        reply_token,
                        "このトークは運営通知先として登録できませんでした。",
                    )
                    continue
                store.line_operations_recipient_id = source_recipient_id
                store.line_operations_recipient_type = source_type
                store.line_operations_linked_at = timezone.now()
                store.line_operations_link_code = generate_line_operations_link_code()
                store.save(update_fields=[
                    "line_operations_recipient_id",
                    "line_operations_recipient_type",
                    "line_operations_linked_at",
                    "line_operations_link_code",
                ])
                _line_reply(
                    channel_token,
                    reply_token,
                    "このトークをRoominkの運営通知先として登録しました。",
                )
                continue

            if store and not store.cast_line_enabled:
                continue
            from .services.line_registration import handle_cast_registration
            reply = handle_cast_registration(code, source, channel_secret, store)
            if reply:
                _line_reply(channel_token, reply_token, reply)

    return Response({"ok": True})


def _line_reply(channel_token, reply_token, text):
    """LINE Reply Message API でテキストを返す"""
    if not channel_token or not reply_token:
        logger.info("LINE reply skip (no token): %s", text[:40])
        return
    import requests as http_requests
    http_requests.post(
        "https://api.line.me/v2/bot/message/reply",
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {channel_token}",
        },
        json={
            "replyToken": reply_token,
            "messages": [{"type": "text", "text": text}],
        },
        timeout=5,
    )


# ──────────────────────────────────────
# LINE 連携コード再発行
# ──────────────────────────────────────

@document_object_api_view
class CastLineLinkView(APIView):
    """GET  /api/cast/line-link/ — 連携状態取得
       POST /api/cast/line-link/regenerate/ — 連携コード再発行
       POST /api/cast/line-link/unlink/ — 連携解除
    """

    def get(self, request):
        cast = getattr(request.user, "cast_profile", None)
        if cast is None:
            return Response({"detail": "キャストが紐づいていません"}, status=status.HTTP_403_FORBIDDEN)
        if not cast.store.cast_line_active:
            return Response({"detail": "この店舗ではLINE連携を利用していません"}, status=status.HTTP_403_FORBIDDEN)
        return Response({
            "line_link_code": cast.line_link_code,
            "line_linked": cast.line_user_id is not None,
            "line_linked_at": cast.line_linked_at,
        })

    def post(self, request):
        cast = getattr(request.user, "cast_profile", None)
        if cast is None:
            return Response({"detail": "キャストが紐づいていません"}, status=status.HTTP_403_FORBIDDEN)
        if not cast.store.cast_line_active:
            return Response({"detail": "この店舗ではLINE連携を利用していません"}, status=status.HTTP_403_FORBIDDEN)

        action = request.data.get("action", "regenerate")

        if action == "unlink":
            cast.line_user_id = None
            cast.line_linked_at = None
            cast.line_link_code = generate_line_link_code()
            cast.save(update_fields=["line_user_id", "line_linked_at", "line_link_code"])
            return Response({"ok": True, "line_link_code": cast.line_link_code, "line_linked": False})

        # regenerate
        if cast.line_user_id:
            return Response({"detail": "連携済みです。解除してから再発行してください。"}, status=status.HTTP_400_BAD_REQUEST)
        cast.line_link_code = generate_line_link_code()
        cast.save(update_fields=["line_link_code"])
        return Response({"ok": True, "line_link_code": cast.line_link_code})


# ──────────────────────────────────────
# LINE アラート API（operator 向け）
# ──────────────────────────────────────

@document_object_api_view
class LineAlertsView(APIView):
    """GET /api/op/line-alerts/ — 当日の LINE 未連携 cast + 送信失敗を返す"""

    permission_classes = [IsAuthenticated, IsManagerOrStaff]

    def get(self, request):
        store = get_user_store(request)
        if not store.line_is_operational:
            now_local = timezone.localtime()
            not_clocked_in = ShiftAssignment.objects.filter(
                store=store,
                date=date_type.today(),
                clocked_in_at__isnull=True,
                start_time__lte=now_local.time(),
            ).select_related("cast").order_by("start_time")
            return Response({
                "unlinked_casts": [],
                "failed_notifications": [],
                "not_clocked_in_casts": [
                    {"id": s.id, "cast_id": s.cast_id, "name": s.cast.name,
                     "start_time": str(s.start_time)[:5]}
                    for s in not_clocked_in
                ],
            })
        today = date_type.today()
        now_local = timezone.localtime()

        # 当日出勤予定で LINE 未連携の Cast
        today_shift_cast_ids = (
            ShiftAssignment.objects
            .filter(store=store, date=today)
            .values_list("cast_id", flat=True)
        )
        unlinked = (
            Cast.objects
            .filter(id__in=today_shift_cast_ids)
            .filter(Q(line_user_id__isnull=True) | Q(line_user_id=""))
            .values("id", "name")
        )
        # 各 unlinked cast の最初のシフト時間を取得
        unlinked_list = []
        for c in (unlinked if store.cast_line_enabled else []):
            shift = (
                ShiftAssignment.objects
                .filter(store=store, date=today, cast_id=c["id"])
                .order_by("start_time")
                .first()
            )
            unlinked_list.append({
                "id": c["id"],
                "name": c["name"],
                "start_time": str(shift.start_time)[:5] if shift else None,
            })

        # 当日の送信失敗ログ
        failed = (
            LineNotificationLog.objects
            .filter(
                store=store,
                status=LineNotificationLog.Status.FAILED,
            )
            .filter(
                Q(shift_assignment__date=today)
                | Q(order__start__date=today)
            )
            .select_related("cast")
            .order_by("-sent_at")[:20]
        )
        failed_list = [
            {
                "id": f.id,
                "cast_name": f.cast.name,
                "notification_type": f.notification_type,
                "error_message": f.error_message[:100],
                "sent_at": f.sent_at.isoformat(),
            }
            for f in failed
        ]

        # 当日シフトで開始時刻を過ぎているのに未打刻（未出勤）の Cast
        not_clocked_in = (
            ShiftAssignment.objects
            .filter(
                store=store,
                date=today,
                clocked_in_at__isnull=True,
                start_time__lte=now_local.time(),
            )
            .select_related("cast")
            .order_by("start_time")
        )
        not_clocked_in_list = [
            {
                "id": s.id,
                "cast_id": s.cast_id,
                "name": s.cast.name,
                "start_time": str(s.start_time)[:5],
            }
            for s in not_clocked_in
        ]

        return Response({
            "unlinked_casts": unlinked_list,
            "failed_notifications": failed_list,
            "not_clocked_in_casts": not_clocked_in_list,
        })


@document_object_api_view
class ShiftEndAlertsView(APIView):
    """GET /api/op/shift-end-alerts/ — シフト終了70分前の受付終了確認。"""

    permission_classes = [IsManagerOrStaff]

    def get(self, request):
        store = get_user_store(request)
        if store.room_handover_enabled:
            from .services.handover import end_reminders
            return Response(end_reminders(store))
        if request.query_params.get("handover_only"):
            return Response({"open_alerts": []})
        return Response(evaluate_shift_end_alerts(store))

    @transaction.atomic
    def post(self, request):
        from .services.handover import end_reminders
        store = get_user_store(request)
        if not store.room_handover_enabled or not isinstance(request.data, dict):
            return Response(status=404)
        if not isinstance(request.data.get("shift_id"), int) or not ShiftAssignment.objects.filter(
            store=store, pk=request.data["shift_id"]
        ).exists():
            return Response(status=404)
        return Response(end_reminders(store, request.data))


# ──────────────────────────────────────
# Store LINE設定 (Roomink運営管理者のみ)
# ──────────────────────────────────────

@document_object_api_view
class StoreLineSettingsView(APIView):
    """GET / PATCH /api/op/line-settings/"""

    permission_classes = [IsAuthenticated, IsPlatformAdmin]

    @staticmethod
    def _webhook_url(request, store):
        origin = request.build_absolute_uri("/").rstrip("/")
        return f"{origin}/api/webhook/line/{store.line_webhook_token}/"

    @classmethod
    def _response_data(cls, request, store):
        morning_time = store.line_morning_time
        if hasattr(morning_time, "strftime"):
            morning_time = morning_time.strftime("%H:%M")
        else:
            morning_time = str(morning_time or "09:00")[:5]
        return {
            "line_is_enabled": store.line_is_enabled,
            "line_activation_status": (
                "active" if store.line_is_operational
                else "ready" if store.line_is_enabled and store.line_setup_completed_at
                else "preparing"
            ),
            "line_setup_completed_at": store.line_setup_completed_at,
            "line_started_at": store.line_started_at,
            "line_add_friend_url": store.line_add_friend_url,
            # 秘密値そのものは、権限者であってもAPIから読み出せない。
            "line_channel_secret_configured": bool(store.line_channel_secret),
            "line_channel_access_token_configured": bool(store.line_channel_access_token),
            "line_webhook_url": cls._webhook_url(request, store),
            "line_morning_enabled": store.line_morning_enabled,
            "line_morning_time": morning_time,
            "line_two_hours_enabled": store.line_two_hours_enabled,
            "line_fifteen_minutes_enabled": store.line_fifteen_minutes_enabled,
            "line_shift_end_alert_enabled": store.line_shift_end_alert_enabled,
            "line_operations_linked": bool(store.line_operations_recipient_id),
            "line_operations_recipient_type": store.line_operations_recipient_type,
            "line_operations_link_code": store.line_operations_link_code,
            "line_operations_linked_at": store.line_operations_linked_at,
        }

    def get(self, request):
        store = get_user_store(request)
        return Response(self._response_data(request, store))

    def patch(self, request):
        store = get_user_store(request)
        fields = []
        connection_changed = False
        connection_fields = {
            "line_is_enabled",
            "line_add_friend_url",
            "line_channel_secret",
            "line_channel_access_token",
        }
        for key in ("line_is_enabled", "line_add_friend_url",
                     "line_morning_enabled", "line_two_hours_enabled",
                     "line_fifteen_minutes_enabled",
                     "line_shift_end_alert_enabled"):
            if key in request.data:
                new_value = request.data[key]
                if getattr(store, key) != new_value:
                    setattr(store, key, new_value)
                    fields.append(key)
                    if key in connection_fields:
                        connection_changed = True
        # 空欄送信は「現在値を維持」。明示した非空文字列だけをローテーションする。
        for key in ("line_channel_secret", "line_channel_access_token"):
            if key not in request.data:
                continue
            new_value = request.data[key]
            if not isinstance(new_value, str):
                return Response({"detail": f"{key} の形式が不正です"}, status=status.HTTP_400_BAD_REQUEST)
            new_value = new_value.strip()
            if new_value and getattr(store, key) != new_value:
                setattr(store, key, new_value)
                fields.append(key)
                connection_changed = True
        if "line_morning_time" in request.data:
            from datetime import time as dt_time
            val = request.data["line_morning_time"]
            if isinstance(val, str):
                parts = val.split(":")
                val = dt_time(int(parts[0]), int(parts[1]))
            store.line_morning_time = val
            fields.append("line_morning_time")
        if connection_changed:
            store.line_setup_completed_at = None
            store.line_started_at = None
            fields.extend(["line_setup_completed_at", "line_started_at"])
        if request.data.get("line_mark_ready") is True:
            missing = []
            if not store.line_is_enabled:
                missing.append("技術接続")
            if not store.line_add_friend_url:
                missing.append("友だち追加URL")
            if not store.line_channel_secret:
                missing.append("Channel secret")
            if not store.line_channel_access_token:
                missing.append("Channel access token")
            if missing:
                return Response(
                    {"detail": f"開始待ちにする前に設定してください: {', '.join(missing)}"},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            store.line_setup_completed_at = timezone.now()
            store.line_started_at = None
            fields.extend(["line_setup_completed_at", "line_started_at"])
        if request.data.get("line_operations_unlink") is True:
            store.line_operations_recipient_id = ""
            store.line_operations_recipient_type = ""
            store.line_operations_linked_at = None
            store.line_operations_link_code = generate_line_operations_link_code()
            store.line_shift_end_alert_enabled = False
            fields.extend([
                "line_operations_recipient_id",
                "line_operations_recipient_type",
                "line_operations_linked_at",
                "line_operations_link_code",
                "line_shift_end_alert_enabled",
            ])
        elif request.data.get("line_operations_regenerate_code") is True:
            store.line_operations_link_code = generate_line_operations_link_code()
            fields.append("line_operations_link_code")
        if fields:
            store.save(update_fields=list(dict.fromkeys(fields)))
        return Response(self._response_data(request, store))


@document_object_api_view
class StoreLineActivationView(APIView):
    """店舗マネージャーが、接続テスト済みのLINE連携を一度だけ開始する。"""

    permission_classes = [IsAuthenticated, IsManager]

    @staticmethod
    def _response_data(store):
        if store.line_is_operational:
            activation_status = "active"
        elif store.line_is_enabled and store.line_setup_completed_at:
            activation_status = "ready"
        else:
            activation_status = "preparing"
        return {
            "status": activation_status,
            "can_start": activation_status == "ready",
            "cast_line_enabled": store.cast_line_enabled,
            "started_at": store.line_started_at,
        }

    def get(self, request):
        return Response(self._response_data(get_user_store(request)))

    def patch(self, request):
        enabled = request.data.get("cast_line_enabled")
        if not isinstance(enabled, bool):
            return Response({"detail": "個別通知のON・OFFを指定してください。"}, status=400)
        store = get_user_store(request)
        store.cast_line_enabled = enabled
        store.save(update_fields=["cast_line_enabled"])
        return Response(self._response_data(store))

    def post(self, request):
        store = get_user_store(request)
        if store.line_is_operational:
            return Response(self._response_data(store))
        if not (store.line_is_enabled and store.line_setup_completed_at):
            return Response(
                {"detail": "LINE連携はまだ開始できる状態ではありません。"},
                status=status.HTTP_409_CONFLICT,
            )
        store.line_started_at = timezone.now()
        store.save(update_fields=["line_started_at"])
        return Response(self._response_data(store))


@document_object_api_view
class StorePaymentFeeSettingsView(APIView):
    """GET / PATCH /api/op/payment-fee-settings/ — 決済料率の設定。
    GETは運営スタッフも参照可、PATCHはmanagerのみ。
    カード率は予約画面の請求額への上乗せ、現金・PayPay率は店舗側手数料の参考値に使用する。"""

    permission_classes = [IsAuthenticated, IsManagerOrStaffReadOnlyManagerWrite]

    def get(self, request):
        store = get_user_store(request)
        return Response({
            "cash_fee_rate": store.cash_fee_rate,
            "paypay_fee_rate": store.paypay_fee_rate,
            "card_fee_rate": store.card_fee_rate,
        })

    def patch(self, request):
        _require_manager(request)
        store = get_user_store(request)
        fields = []
        for key in ("cash_fee_rate", "paypay_fee_rate", "card_fee_rate"):
            if key in request.data:
                try:
                    value = int(request.data[key])
                except (TypeError, ValueError):
                    return Response(
                        {"detail": f"{key} は0〜100の整数で指定してください"},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                if value < 0 or value > 100:
                    return Response(
                        {"detail": f"{key} は0〜100の範囲で指定してください"},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                setattr(store, key, value)
                fields.append(key)
        if fields:
            store.save(update_fields=fields)
        return Response({
            "cash_fee_rate": store.cash_fee_rate,
            "paypay_fee_rate": store.paypay_fee_rate,
            "card_fee_rate": store.card_fee_rate,
        })


@document_object_api_view
class StorePublicBookingSettingsView(APIView):
    """GET/PATCH /api/op/public-booking-settings/ — 店舗固定URLと公開注意事項。"""

    permission_classes = [IsAuthenticated, IsManager]

    def _payload(self, store):
        frontend_url = settings.FRONTEND_URL.rstrip("/")
        return {
            "store_name": store.name,
            "store_slug": store.slug,
            "public_booking_notice": store.public_booking_notice,
            "reservation_confirmation_notice": store.reservation_confirmation_notice,
            "public_booking_notification_email": store.public_booking_notification_email,
            "guest_contact_phone": store.guest_contact_phone,
            "guest_contact_phone_memo": store.guest_contact_phone_memo,
            "public_booking_url": f"{frontend_url}/s/{store.slug}/booking",
        }

    def get(self, request):
        _require_manager(request)
        return Response(self._payload(get_user_store(request)))

    def patch(self, request):
        _require_manager(request)
        store = get_user_store(request)
        notice = request.data.get("public_booking_notice", store.public_booking_notice)
        if not isinstance(notice, str):
            return Response(
                {"detail": "注意事項を文字列で指定してください。"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        notice = notice.strip()
        if len(notice) > 3000:
            return Response(
                {"detail": "注意事項は3000文字以内で入力してください。"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        confirmation_notice = request.data.get(
            "reservation_confirmation_notice",
            store.reservation_confirmation_notice,
        )
        if not isinstance(confirmation_notice, str):
            return Response(
                {"detail": "予約確定後の注意事項を文字列で指定してください。"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        confirmation_notice = confirmation_notice.strip()
        if len(confirmation_notice) > 3000:
            return Response(
                {"detail": "予約確定後の注意事項は3000文字以内で入力してください。"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        contact_phone = request.data.get("guest_contact_phone", store.guest_contact_phone)
        if not isinstance(contact_phone, str):
            return Response(
                {"detail": "問い合わせ電話番号を文字列で指定してください。"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        contact_phone = contact_phone.strip()
        if contact_phone:
            normalized_phone = normalize_phone(contact_phone)
            if (
                re.fullmatch(r"[0-9+()（）\-\s]+", contact_phone) is None
                or len(normalized_phone) not in (10, 11)
                or not normalized_phone.startswith("0")
            ):
                return Response(
                    {"detail": "問い合わせ電話番号は0から始まる10桁または11桁で入力してください。"},
                    status=status.HTTP_400_BAD_REQUEST,
                )
        contact_phone_memo = request.data.get(
            "guest_contact_phone_memo",
            store.guest_contact_phone_memo,
        )
        if not isinstance(contact_phone_memo, str):
            return Response(
                {"detail": "問い合わせ番号のメモを文字列で指定してください。"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        contact_phone_memo = contact_phone_memo.strip()
        if len(contact_phone_memo) > 500:
            return Response(
                {"detail": "問い合わせ番号のメモは500文字以内で入力してください。"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        notification_email = request.data.get(
            "public_booking_notification_email",
            store.public_booking_notification_email,
        )
        if not isinstance(notification_email, str):
            return Response(
                {"detail": "通知先メールアドレスを文字列で指定してください。"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        notification_email = notification_email.strip().lower()
        if notification_email:
            try:
                validate_email(notification_email)
            except DjangoValidationError:
                return Response(
                    {"detail": "有効な通知先メールアドレスを入力してください。"},
                    status=status.HTTP_400_BAD_REQUEST,
                )
        update_fields = [
            "public_booking_notice",
            "reservation_confirmation_notice",
            "public_booking_notification_email",
            "guest_contact_phone",
            "guest_contact_phone_memo",
        ]
        new_slug = request.data.get("store_slug")
        if new_slug is not None:
            new_slug = str(new_slug).strip().lower()
            try:
                validate_slug(new_slug)
            except DjangoValidationError:
                new_slug = ""
            if not new_slug or re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", new_slug) is None:
                return Response(
                    {"detail": "URL識別子は半角英小文字・数字・ハイフンで入力してください。"},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            conflict = Store.objects.exclude(pk=store.pk).filter(slug=new_slug).exists()
            alias_conflict = StoreSlugAlias.objects.exclude(store=store).filter(slug=new_slug).exists()
            if conflict or alias_conflict:
                return Response(
                    {"detail": "このURL識別子はすでに使用されています。"},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if new_slug != store.slug:
                StoreSlugAlias.objects.get_or_create(store=store, slug=store.slug)
                store.slug = new_slug
                update_fields.append("slug")
        store.public_booking_notice = notice
        store.reservation_confirmation_notice = confirmation_notice
        store.public_booking_notification_email = notification_email
        store.guest_contact_phone = contact_phone
        store.guest_contact_phone_memo = contact_phone_memo
        store.save(update_fields=update_fields)
        return Response(self._payload(store))


@document_object_api_view
class StorePublicBookingNotificationEmailTestView(APIView):
    """POST /api/op/public-booking-settings/test-email/ — 予約を作らず通知先を確認。"""

    permission_classes = [IsAuthenticated, IsManager]

    def post(self, request):
        _require_manager(request)
        recipient = request.data.get("email", "")
        if not isinstance(recipient, str):
            return Response(
                {"detail": "通知先メールアドレスを文字列で指定してください。"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        recipient = recipient.strip().lower()
        if not recipient:
            return Response(
                {"detail": "テスト送信するメールアドレスを入力してください。"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            validate_email(recipient)
        except DjangoValidationError:
            return Response(
                {"detail": "有効な通知先メールアドレスを入力してください。"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        store = get_user_store(request)
        try:
            sent_count = send_public_booking_test_email(store, recipient)
        except Exception:
            logger.exception(
                "Public booking test email failed: store_id=%s",
                store.id,
            )
            return Response(
                {"detail": "テストメールを送信できませんでした。時間をおいて再度お試しください。"},
                status=status.HTTP_502_BAD_GATEWAY,
            )
        if sent_count != 1:
            return Response(
                {"detail": "テストメールを送信できませんでした。時間をおいて再度お試しください。"},
                status=status.HTTP_502_BAD_GATEWAY,
            )
        return Response({"detail": f"{recipient} へテストメールを送信しました。"})


@document_object_api_view
class OperatorNotificationListView(APIView):
    """GET: 通知一覧、POST: 担当者単位で既読化。"""

    permission_classes = [IsAuthenticated, IsManagerOrStaff]

    def get(self, request):
        store = get_user_store(request)
        notifications = list(
            OperatorNotification.objects.filter(store=store)
            .select_related("order")[:50]
        )
        notification_ids = [item.id for item in notifications]
        read_ids = set(
            OperatorNotificationReadReceipt.objects.filter(
                user=request.user,
                notification_id__in=notification_ids,
            ).values_list("notification_id", flat=True)
        )
        unread_count = (
            OperatorNotification.objects.filter(store=store)
            .exclude(read_receipts__user=request.user)
            .count()
        )
        return Response({
            "unread_count": unread_count,
            "notifications": [
                {
                    "id": item.id,
                    "kind": item.kind,
                    "title": item.title,
                    "message": item.message,
                    "order_status": item.order.status if item.order_id else None,
                    "target_path": item.target_path,
                    "created_at": item.created_at.isoformat(),
                    "is_read": item.id in read_ids,
                }
                for item in notifications
            ],
        })

    def post(self, request):
        store = get_user_store(request)
        mark_all = request.data.get("all") is True
        raw_ids = request.data.get("notification_ids", [])
        if not mark_all and not isinstance(raw_ids, list):
            return Response(
                {"detail": "notification_idsは配列で指定してください。"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        queryset = OperatorNotification.objects.filter(store=store)
        if not mark_all:
            try:
                notification_ids = {int(value) for value in raw_ids}
            except (TypeError, ValueError):
                return Response(
                    {"detail": "通知IDが正しくありません。"},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            queryset = queryset.filter(id__in=notification_ids)
        receipts = [
            OperatorNotificationReadReceipt(
                notification_id=notification_id,
                user=request.user,
            )
            for notification_id in queryset.values_list("id", flat=True)
        ]
        OperatorNotificationReadReceipt.objects.bulk_create(
            receipts,
            ignore_conflicts=True,
        )
        unread_count = (
            OperatorNotification.objects.filter(store=store)
            .exclude(read_receipts__user=request.user)
            .count()
        )
        return Response({"unread_count": unread_count})


# ──────────────────────────────────────
# 週次シフト入力 / タイムライン並び替え / SMS設定・履歴
# ──────────────────────────────────────

def _require_staff_or_manager(request):
    """staff / manager 以外（cast・customer）は PermissionDenied。"""
    profile = get_request_profile(request)
    if profile is None or profile.role not in (UserProfile.Role.STAFF, UserProfile.Role.MANAGER):
        from rest_framework.exceptions import PermissionDenied
        raise PermissionDenied("この機能はスタッフ／マネージャーのみ利用できます。")


def _parse_date(value, field="date"):
    """YYYY-MM-DD → date。不正なら ValidationError。"""
    from rest_framework.exceptions import ValidationError
    if not value:
        raise ValidationError({field: "日付を指定してください（YYYY-MM-DD）"})
    try:
        return datetime.strptime(str(value), "%Y-%m-%d").date()
    except ValueError:
        raise ValidationError({field: f"日付の形式が不正です: {value}"})


WEEKDAY_LABELS = ["月", "火", "水", "木", "金", "土", "日"]


@extend_schema_view(delete=extend_schema(request=OpenApiTypes.OBJECT))
@document_object_api_view
class WeeklyShiftView(APIView):
    """1キャスト×1週間のシフトを取得・新規登録・選択削除。staff/manager のみ。"""

    permission_classes = [IsAuthenticated, IsManagerOrStaff]

    @transaction.atomic
    def delete(self, request):
        _require_staff_or_manager(request)
        store = Store.objects.select_for_update().get(pk=get_user_store(request).pk)
        week_start = _parse_date(request.data.get("week_start"), "week_start")
        cast = Cast.objects.filter(pk=request.data.get("cast"), store=store).first()
        if cast is None:
            return Response({"detail": "対象のキャストが見つかりません"}, status=404)
        ids = request.data.get("shift_ids")
        if (not isinstance(ids, list) or not ids or len(ids) > 100
                or any(type(value) is not int or value <= 0 for value in ids)
                or len(set(ids)) != len(ids)):
            return Response({"detail": "削除するシフトIDを重複なく1〜100件指定してください"}, status=400)
        shifts = list(ShiftAssignment.objects.select_for_update().filter(
            store=store, cast=cast, date__gte=week_start,
            date__lte=week_start + timedelta(days=6), pk__in=ids,
        ).order_by("date", "id"))
        if len(shifts) != len(ids):
            return Response({"detail": "対象外または変更済みのシフトがあるため、1件も削除していません。再読み込みしてください。"}, status=400)
        errors = []
        for shift in shifts:
            detail = _shift_deletion_error(shift)
            if detail:
                errors.append({"date": shift.date.isoformat(), "detail": detail})
        if errors:
            return Response({"detail": "削除できないシフトがあるため、1件も削除していません", "errors": errors}, status=400)
        ShiftAssignment.objects.filter(store=store, pk__in=ids).delete()
        return Response({"deleted_count": len(shifts)})

    def get(self, request):
        _require_staff_or_manager(request)
        store = get_user_store(request)

        week_start = _parse_date(request.query_params.get("week_start"), "week_start")
        cast_id = request.query_params.get("cast")
        if not cast_id:
            return Response({"detail": "cast を指定してください"}, status=status.HTTP_400_BAD_REQUEST)

        cast = Cast.objects.filter(pk=cast_id, store=store).first()
        if cast is None:
            return Response({"detail": "対象のキャストが見つかりません"}, status=status.HTTP_404_NOT_FOUND)

        week_end = week_start + timedelta(days=6)
        existing = (
            ShiftAssignment.objects
            .filter(store=store, cast=cast, date__gte=week_start, date__lte=week_end)
            .select_related("room")
            .order_by("date", "start_time")
        )
        by_date = defaultdict(list)
        for s in existing:
            by_date[s.date].append(s)

        days = []
        for i in range(7):
            d = week_start + timedelta(days=i)
            days.append({
                "date": d.isoformat(),
                "weekday": WEEKDAY_LABELS[d.weekday()],
                "existing_shifts": ShiftAssignmentSerializer(by_date.get(d, []), many=True).data,
            })

        return Response({
            "cast": cast.id,
            "cast_name": cast.name,
            "week_start": week_start.isoformat(),
            "week_end": week_end.isoformat(),
            "days": days,
        })

    @transaction.atomic
    def post(self, request):
        _require_staff_or_manager(request)
        store = Store.objects.select_for_update().get(pk=get_user_store(request).pk)

        week_start = _parse_date(request.data.get("week_start"), "week_start")
        week_end = week_start + timedelta(days=6)

        cast = Cast.objects.filter(pk=request.data.get("cast"), store=store).first()
        if cast is None:
            return Response({"detail": "対象のキャストが見つかりません"}, status=status.HTTP_404_NOT_FOUND)

        items = request.data.get("items")
        if not isinstance(items, list) or not items:
            return Response({"detail": "items を1件以上指定してください"}, status=status.HTTP_400_BAD_REQUEST)

        errors = []
        payloads = []
        for item in items:
            if not isinstance(item, dict) or not item.get("enabled"):
                continue
            d = _parse_date(item.get("date"), "date")
            if d < week_start or d > week_end:
                errors.append({"date": item.get("date"), "detail": "指定した週の範囲外です"})
                continue
            payloads.append({
                "allow_room_overlap": request.data.get("allow_room_overlap", False),
                "date": d.isoformat(),
                "cast": cast.id,
                "room": item.get("room"),
                "requested_area": item.get("requested_area"),
                "start_time": item.get("start_time"),
                "start_day_offset": item.get("start_day_offset", 0),
                "end_time": item.get("end_time"),
                "end_day_offset": item.get("end_day_offset", 0),
                "daily_memo": item.get("daily_memo") or "",
            })

        if not payloads and not errors:
            return Response(
                {"detail": "出勤する日が1日も選択されていません"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # 全件バリデーション（既存シフト衝突は ShiftAssignmentSerializer.validate が検出）
        serializers_ok = []
        for p in payloads:
            ser = ShiftAssignmentSerializer(data=p, context={"store": store})
            if ser.is_valid():
                serializers_ok.append(ser)
            else:
                detail = "; ".join(
                    f"{k}: {' '.join(str(x) for x in v)}" if isinstance(v, list) else f"{k}: {v}"
                    for k, v in ser.errors.items()
                )
                errors.append({"date": p["date"], "detail": detail, **({"room_overlap": ser.errors["room_overlap"]} if "room_overlap" in ser.errors else {})})

        # リクエスト内での重複（翌日まで続くシフトも含む）
        seen_intervals = []
        for ser in serializers_ok:
            v = ser.validated_data
            start_at, end_at = build_business_interval(
                v["date"],
                v["start_time"],
                v["end_time"],
                start_day_offset=v.get("start_day_offset", 0),
                end_day_offset=v.get("end_day_offset", 0),
                timezone_name=store.timezone,
            )
            for other_start, other_end in seen_intervals:
                if intervals_overlap(start_at, end_at, other_start, other_end):
                    errors.append({
                        "date": v["date"].isoformat(),
                        "detail": "同じリクエスト内で時間が重複しています",
                    })
            seen_intervals.append((start_at, end_at))

        if errors:
            return Response(
                {"detail": "登録できない日があるため、1件も登録していません", "errors": errors},
                status=status.HTTP_400_BAD_REQUEST,
            )

        with transaction.atomic():
            created = [ser.save(store=store) for ser in serializers_ok]

        return Response(
            {
                "created_count": len(created),
                "created": ShiftAssignmentSerializer(created, many=True).data,
            },
            status=status.HTTP_201_CREATED,
        )


@document_object_api_view
class ScheduleCastOrderView(APIView):
    """GET/POST /api/op/schedule-cast-order/
    タイムライン（キャスト別表示）の出勤セラピスト表示順。
    display_order のみ更新し、シフト時間・部屋には影響しない。staff/manager のみ。"""

    permission_classes = [IsAuthenticated, IsManagerOrStaff]

    def get(self, request):
        _require_staff_or_manager(request)
        store = get_user_store(request)
        d = _parse_date(request.query_params.get("date"))

        shifts = (
            ShiftAssignment.objects
            .filter(store=store, date=d)
            .select_related("cast", "room")
        )
        rows = [
            {
                "shift_assignment_id": s.id,
                "cast_id": s.cast_id,
                "cast_name": s.cast.name,
                "room_name": s.room.name if s.room else "",
                "start_time": s.start_time,
                "start_time_extended": format_extended_time(s.start_time, s.start_day_offset),
                "end_time": s.end_time,
                "end_time_extended": format_extended_time(s.end_time, s.end_day_offset),
                "display_order": s.display_order,
            }
            for s in shifts
        ]
        # 未設定(0)は後ろ、それ以外は display_order 順。タイムライン表示と同じ並び。
        rows.sort(key=lambda r: (
            1 if not r["display_order"] else 0,
            r["display_order"] or 0,
            r["cast_name"],
        ))
        return Response({"date": d.isoformat(), "items": rows})

    def post(self, request):
        _require_staff_or_manager(request)
        store = get_user_store(request)
        d = _parse_date(request.data.get("date"))

        items = request.data.get("items")
        if not isinstance(items, list):
            return Response({"detail": "items を指定してください"}, status=status.HTTP_400_BAD_REQUEST)

        # 他店舗・他日付のシフトを並び替えられないよう、対象を store+date に限定する
        allowed = {
            s.id: s for s in ShiftAssignment.objects.filter(store=store, date=d)
        }
        updates = []
        for item in items:
            if not isinstance(item, dict):
                continue
            sid = item.get("shift_assignment_id")
            shift = allowed.get(sid)
            if shift is None:
                return Response(
                    {"detail": f"対象外のシフトが含まれています (id={sid})"},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            try:
                order_value = int(item.get("display_order") or 0)
            except (TypeError, ValueError):
                return Response(
                    {"detail": "display_order は整数で指定してください"},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if order_value < 0 or order_value > 32767:
                return Response(
                    {"detail": "display_order は0以上の整数で指定してください"},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            shift.display_order = order_value
            updates.append(shift)

        if updates:
            ShiftAssignment.objects.bulk_update(updates, ["display_order"])

        return Response({"updated_count": len(updates)})


@document_object_api_view
class OrderSmsLogsView(APIView):
    """GET /api/op/orders/<pk>/sms-logs/ — 予約ごとのSMS送信履歴。staff/manager のみ・自店舗のみ。"""

    permission_classes = [IsAuthenticated, IsManagerOrStaff]

    def get(self, request, pk):
        _require_staff_or_manager(request)
        store = get_user_store(request)

        order = Order.objects.filter(pk=pk, store=store).first()
        if order is None:
            return Response({"detail": "対象の予約が見つかりません"}, status=status.HTTP_404_NOT_FOUND)

        logs = (
            SmsLog.objects
            .filter(order=order)
            .select_related("created_by")
            .order_by("-sent_at", "-id")
        )
        return Response(SmsLogSerializer(logs, many=True).data)


@document_object_api_view
class CustomerInvitationStatusView(APIView):
    """顧客アカウント招待の状態確認と、運営による安全な再発行。"""

    permission_classes = [IsAuthenticated, IsManagerOrStaff]

    def _customer(self, request, pk):
        _require_staff_or_manager(request)
        store = get_user_store(request)
        customer = Customer.objects.filter(pk=pk, store=store).first()
        if customer is None:
            from rest_framework.exceptions import NotFound
            raise NotFound("対象の顧客が見つかりません")
        return customer

    def get(self, request, pk):
        return Response(serialize_invitation_status(self._customer(request, pk)))

    def post(self, request, pk):
        customer = self._customer(request, pk)
        if customer.user_id:
            return Response(
                {"detail": "この顧客はアカウント設定済みです。"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        order = (
            customer.orders
            .exclude(status__in=[Order.Status.REQUESTED, Order.Status.CANCELLED])
            .order_by("-created_at")
            .first()
        )
        if order is None and not customer.account_invitations.exists():
            return Response(
                {"detail": "予約確定後に初回案内を発行できます。"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        notify_customer_account(customer, order=order, created_by=request.user, force=True)
        return Response(serialize_invitation_status(customer))


@document_object_api_view
class SmsTemplateSettingsView(APIView):
    """GET/POST/PUT /api/op/sms-templates/
    支払方法・カード決済段階別のSMS文面設定。閲覧は staff/manager、編集は manager のみ。"""

    permission_classes = [IsAuthenticated, IsManagerOrStaff]

    TEMPLATE_SPECS = (
        (SmsTemplate.TemplateType.RESERVATION_CONFIRMATION, Order.PaymentMethod.UNSET, "予約確認SMS ／ 未設定"),
        (SmsTemplate.TemplateType.CARD_PAYMENT_REQUEST, Order.PaymentMethod.CARD, "カード決済前（決済リンク）"),
        (SmsTemplate.TemplateType.CARD_PAYMENT_CONFIRMED, Order.PaymentMethod.CARD, "カード決済完了後（ルーム案内）"),
        (SmsTemplate.TemplateType.RESERVATION_CONFIRMATION, Order.PaymentMethod.CASH, "予約確認SMS ／ 現金"),
        (SmsTemplate.TemplateType.RESERVATION_CONFIRMATION, Order.PaymentMethod.PAYPAY, "予約確認SMS ／ PayPay"),
    )

    def _payload(self, store):
        existing = {
            (t.template_type, t.payment_method): t
            for t in SmsTemplate.objects.filter(store=store)
        }
        items = []
        payment_labels = dict(Order.PaymentMethod.choices)
        for template_type, payment_method, label in self.TEMPLATE_SPECS:
            tpl = existing.get((template_type, payment_method))
            items.append({
                "template_type": template_type,
                "label": label,
                "payment_method": payment_method,
                "payment_method_label": payment_labels[payment_method],
                "body": tpl.body if tpl else "",
                "is_active": tpl.is_active if tpl else False,
                "updated_by_name": (
                    (tpl.updated_by.get_full_name() or tpl.updated_by.username)
                    if tpl and tpl.updated_by else ""
                ),
                "updated_at": tpl.updated_at if tpl else None,
                "default_body": _default_sms_preview(payment_method, template_type),
            })
        sample_url = "https://r.roomink.net/r/abcdefghijklmnopqrstuv"
        system_messages = []
        for key, label, prefix in (
            ("confirmed", "現金・PayPay：予約確定", "ご予約が確定しました。\n詳細はこちら"),
            ("card_pending", "カード：仮予約・決済待ち", "仮予約を受け付けました。\nカード決済はこちら"),
            ("card_confirmed", "カード：店舗確認後の予約確定", "決済を確認しました。予約確定です。"),
            ("cancelled", "キャンセル", "ご予約がキャンセルされました。\n詳細はこちら"),
        ):
            body = f"{prefix}\n{sample_url}"
            encoding, segments = sms_encoding_and_segments(body)
            system_messages.append({
                "key": key,
                "label": label,
                "body": body,
                "encoding": encoding,
                "segment_count": segments,
            })
        return {
            "placeholders": list(SmsTemplate.PLACEHOLDERS),
            "card_payment_url": store.card_payment_url,
            "items": items,
            "system_messages": system_messages,
        }

    def get(self, request):
        _require_staff_or_manager(request)
        store = get_user_store(request)
        return Response(self._payload(store))

    def post(self, request):
        """サンプルデータで完成文面を返す。DB更新・Twilio送信は行わない。"""
        _require_staff_or_manager(request)
        store = get_user_store(request)
        payment_method = request.data.get("payment_method", Order.PaymentMethod.UNSET)
        template_type = request.data.get(
            "template_type",
            SmsTemplate.TemplateType.RESERVATION_CONFIRMATION,
        )
        valid_specs = {(spec[0], spec[1]) for spec in self.TEMPLATE_SPECS}
        if (template_type, payment_method) not in valid_specs:
            return Response(
                {"detail": "SMS文面の種別または支払方法が不正です。"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        scenario = request.data.get("scenario", "discount")
        if scenario not in {"standard", "discount", "room_pending"}:
            return Response(
                {"detail": "プレビュー条件が不正です。"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        body = request.data.get("body") or _default_sms_preview(payment_method, template_type)
        if not isinstance(body, str) or len(body) > 5000:
            return Response(
                {"detail": "SMS本文は5000文字以内で指定してください。"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        payment_labels = dict(Order.PaymentMethod.choices)
        has_discount = scenario == "discount"
        room_pending = scenario == "room_pending"
        room_guidance = "ルーム: 調整中" if room_pending else (
            "ルーム: 新宿サンプルルーム\n"
            "住所: 東京都新宿区○○1-2-3 サンプルマンション101\n"
            "地図: https://maps.example/room\n"
            "※建物名を確認してお越しください。"
        )
        context = {
            "customer_name": "山田太郎",
            "date": "2026-08-20",
            "start_time": "19:00",
            "end_time": "21:00",
            "course_name": "スタンダードコース120分",
            "cast_name": "サンプルキャスト",
            "room_name": "" if room_pending else "新宿サンプルルーム",
            "room_address": "" if room_pending else "東京都新宿区○○1-2-3 サンプルマンション101",
            "room_map_url": "" if room_pending else "https://maps.example/room",
            "room_notice": "" if room_pending else "建物名を確認してお越しください。",
            "room_guidance": room_guidance,
            "payment_method": payment_labels[payment_method],
            "discount_name": "初回割引" if has_discount else "",
            "discount_amount": "2,000" if has_discount else "0",
            "nomination_type": "本指名",
            "nomination_price": "3,000",
            "course_price": "15,000",
            "option_names": "衣装チェンジ、延長オプション",
            "option_price": "2,000",
            "subtotal_price": "20,000",
            "total_price": "18,000" if has_discount else "20,000",
            "payment_url": store.card_payment_url or "https://payment.example/store",
        }
        rendered = _render_sms_template(body, context)
        return Response({
            "rendered_body": rendered,
            "character_count": len(rendered),
            "unresolved_placeholders": sorted(set(re.findall(r"\{([^{}]+)\}", rendered))),
            "sent": False,
        })

    def put(self, request):
        _require_manager(request)
        store = get_user_store(request)

        items = request.data.get("items")
        if not isinstance(items, list):
            return Response({"detail": "items を指定してください"}, status=status.HTTP_400_BAD_REQUEST)

        card_payment_url = (request.data.get("card_payment_url") or "").strip()
        if card_payment_url and not card_payment_url.startswith("https://"):
            return Response(
                {"detail": "カード決済URLは https:// から始まる正しいURLを入力してください。"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        valid_specs = {(spec[0], spec[1]) for spec in self.TEMPLATE_SPECS}
        store.card_payment_url = card_payment_url
        try:
            store.full_clean(exclude=[
                field.name
                for field in Store._meta.fields
                if field.name != "card_payment_url"
            ])
        except DjangoValidationError:
            return Response(
                {"detail": "カード決済URLは https:// から始まる正しいURLを入力してください。"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        validated_items = []
        for item in items:
            if not isinstance(item, dict):
                continue
            pm = item.get("payment_method")
            template_type = item.get(
                "template_type",
                SmsTemplate.TemplateType.RESERVATION_CONFIRMATION,
            )
            if (template_type, pm) not in valid_specs:
                return Response(
                    {"detail": "SMS文面の種別または支払方法が不正です。"},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            body = item.get("body") or ""
            is_active = bool(item.get("is_active"))
            if is_active and not body.strip():
                return Response(
                    {"detail": "有効にする場合は本文を入力してください"},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            validated_items.append((template_type, pm, body, is_active))

        with transaction.atomic():
            store.save(update_fields=["card_payment_url"])
            for template_type, pm, body, is_active in validated_items:
                SmsTemplate.objects.update_or_create(
                    store=store,
                    template_type=template_type,
                    payment_method=pm,
                    defaults={
                        "body": body,
                        "is_active": is_active,
                        "updated_by": request.user,
                    },
                )

        return Response(self._payload(store))


@document_object_api_view
class SmsUsageView(APIView):
    """店舗の月次SMS送信数（実体は課金セグメント数）と料金ブロックを返す。"""

    permission_classes = [IsAuthenticated, IsManagerOrStaff]

    def get(self, request):
        _require_staff_or_manager(request)
        store = get_user_store(request)
        try:
            month = parse_usage_month(request.query_params.get("month"), store.timezone)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(sms_usage_summary(store, month=month))
