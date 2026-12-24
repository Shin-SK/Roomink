"""Store-local therapist evaluations, independent of payroll and PointLog."""
from calendar import monthrange
from collections import defaultdict
from datetime import date

from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import Cast, CastUnavailableTime, EvaluationEntry, Order, ShiftAssignment
from .permissions import IsManagerOrStaff
from .services.business_datetime import business_date_for_datetime, business_day_range
from .services.sales import nomination_label
from .store_access import get_request_profile, get_user_store


# Unit values are server-owned. Quantity is explicit for discretionary awards.
MANUAL = {
    "急募出勤": 3, "出勤時間延長": 1, "スタッフ業務ミス": 1,
    "客飛ばし": -20, "当欠": -10, "無欠": -20, "シフト確定後欠勤": -5,
    "アンケート未記入": -1, "ルーム清掃不備": -3,
}
NOMINATIONS = {"本指名": 5, "姫予約": 5, "指名": 2, "写真指名": 2, "ネット指名": 2}
ABSENCE = ("当欠", "無欠", "シフト確定後欠勤")


def punctual_bonus(work_days, late_days):
    return 0 if late_days else len(work_days)


def current_day(store):
    return business_date_for_datetime(timezone.now(), store.timezone, store.business_day_boundary_hour)


def report(store, month, owner=None):
    today = current_day(store)
    try:
        first = date.fromisoformat(f"{month}-01") if month else today.replace(day=1)
        if not 2000 <= first.year <= 2099 or first.strftime("%Y-%m") != (month or today.strftime("%Y-%m")):
            raise ValueError
    except ValueError:
        raise ValidationError({"detail": "年月を確認してください"})
    last = first.replace(day=monthrange(first.year, first.month)[1])
    through = min(today, last)
    ended = today > last
    casts = Cast.objects.filter(store=store, is_booking_queue=False)
    if owner:
        casts = casts.filter(pk=owner.pk)
    rows = {c.pk: dict(id=c.pk, name=c.name, history=[]) for c in casts.order_by("name", "pk")}
    scope = {"store": store, "cast_id__in": list(rows)}
    work = defaultdict(set)
    late = defaultdict(set)

    def record(pk, day, reason, points, source, **extra):
        rows[pk]["history"].append(dict(date=day.isoformat(), reason=reason, points=points,
                                        source=source, **extra))

    shifts = ShiftAssignment.objects.filter(**scope, date__range=(first, through),
                                            clocked_in_at__lte=timezone.now(), is_absent=False)
    for pk, day in shifts.values_list("cast_id", "date").distinct():
        work[pk].add(day)

    clock = (store.timezone, store.business_day_boundary_hour)
    start, _ = business_day_range(first, *clock)
    _, end = business_day_range(through, *clock)
    orders = Order.objects.filter(**scope, status=Order.Status.DONE, start__gte=start,
                                  start__lt=end).only("start", "cast_id", "nomination_fee_name",
                                                     "nomination_fee_id", "nomination_fee_price",
                                                     "extension_duration")
    for order in orders.order_by("start", "id"):
        day = business_date_for_datetime(order.start, *clock)
        label = nomination_label(order)
        if label in NOMINATIONS:
            record(order.cast_id, day, label, NOMINATIONS[label], "注文")
        if order.extension_duration:
            minutes = order.extension_duration
            record(order.cast_id, day, f"コース延長 {minutes}分", 2, "注文")

    events = CastUnavailableTime.objects.filter(
        **scope, start_at__gte=start, start_at__lt=end,
        type__in=["LATE", "EARLY_LEAVE"], evaluation_hours__isnull=False)
    for event in events.order_by("start_at", "id"):
        day = business_date_for_datetime(event.start_at, *clock)
        if event.type == "LATE":
            late[event.cast_id].add(day)
        hours = event.evaluation_hours
        label = event.get_type_display() + (f" {hours}時間分" if hours else "（減点なし）")
        record(event.cast_id, day, label, -5 * hours, "勤怠")

    absences = set(ShiftAssignment.objects.filter(
        **scope, date__range=(first, through), is_absent=True,
        evaluate_absence=True).values_list("cast_id", "date"))
    entries = EvaluationEntry.objects.filter(**scope, date__range=(first, through), voided_at=None)
    for entry in entries.order_by("-pk"):
        if entry.reason in ABSENCE:
            absences.discard((entry.cast_id, entry.date))
        record(entry.cast_id, entry.date, entry.reason, entry.points, "手動",
               **({} if owner else {"entry": entry.pk}))
    for pk, day in sorted(absences):
        record(pk, day, "当欠", MANUAL["当欠"], "勤怠")

    for pk, row in rows.items():
        bonus = punctual_bonus(work[pk], late[pk])
        if ended and bonus:
            record(pk, last, f"無遅刻出勤 {len(work[pk])}日", bonus, "月末")
        history = row["history"]
        history.sort(key=lambda e: e["date"], reverse=True)
        row.update(days=len(work[pk]), late=len(late[pk]), bonus=bonus,
                   added=sum(max(e["points"], 0) for e in history),
                   deducted=sum(min(e["points"], 0) for e in history))
        row["total"] = row["added"] + row["deducted"]
    return dict(month=first.strftime("%Y-%m"), today=today.isoformat(), ended=ended,
                rows=list(rows.values()), reasons={} if owner else MANUAL)


class Adjustment(serializers.Serializer):
    cast = serializers.IntegerField(min_value=1, max_value=2**63-1)
    date = serializers.DateField()
    reason = serializers.ChoiceField(choices=list(MANUAL))
    quantity = serializers.IntegerField(min_value=1, max_value=100, default=1)


class EvaluationView(APIView):
    permission_classes = [IsAuthenticated, IsManagerOrStaff]

    def get(self, request):
        return Response(report(get_user_store(request), request.query_params.get("month")))

    @transaction.atomic
    def post(self, request):
        store = get_user_store(request)
        if "void" in request.data:
            pk = serializers.IntegerField(min_value=1, max_value=2**63-1).run_validation(request.data["void"])
            entry = get_object_or_404(EvaluationEntry.objects.select_for_update(), pk=pk,
                                      store=store, cast__store=store, voided_at=None)
            entry.voided_at = timezone.now()
            entry.voided_by = request.user
            entry.save(update_fields=["voided_at", "voided_by"])
            return Response({"void": pk})
        form = Adjustment(data=request.data)
        form.is_valid(raise_exception=True)
        data = form.validated_data
        cast = get_object_or_404(Cast.objects.select_for_update(), pk=data["cast"],
                                 store=store, is_booking_queue=False)
        if data["date"] > current_day(store) or data["date"].year < 2000:
            raise ValidationError({"detail": "営業日を確認してください"})
        reason = data["reason"]
        if data["quantity"] > 1 and reason not in ("出勤時間延長", "スタッフ業務ミス", "客飛ばし"):
            raise ValidationError({"detail": "この項目は1日1回です"})
        same_day = EvaluationEntry.objects.filter(store=store, cast=cast, date=data["date"], voided_at=None)
        if reason in ABSENCE and ShiftAssignment.objects.filter(
                store=store, cast=cast, date=data["date"], is_absent=True, evaluate_absence=True).exists():
            raise ValidationError({"detail": "勤怠で当欠を反映済みです。先に当欠を解除してください"})
        if same_day.filter(reason__in=ABSENCE if reason in ABSENCE else [reason]).exists():
            raise ValidationError({"detail": "登録済みです。変更する場合は先に取り消してください"})
        entry = EvaluationEntry.objects.create(store=store, cast=cast, date=data["date"],
                                               reason=reason, points=MANUAL[reason] * data["quantity"],
                                               created_by=request.user)
        return Response({"id": entry.pk}, status=201)


class MyEvaluationView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        cast = getattr(request.user, "cast_profile", None)
        profile = get_request_profile(request)
        if (not cast or cast.is_booking_queue or not profile or profile.role != "cast"
                or profile.store_id != cast.store_id):
            raise PermissionDenied()
        return Response(report(cast.store, request.query_params.get("month"), owner=cast))
