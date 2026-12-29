"""Store-local therapist evaluations, independent of payroll and PointLog."""
from calendar import monthrange
from collections import defaultdict
from datetime import date

from django.db import connection, transaction
from django.db.models import F
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import Cast, CastUnavailableTime, EvaluationClose, EvaluationEntry, Order, ShiftAssignment, Store
from .permissions import IsManagerOrStaff
from .services.business_datetime import business_date_for_datetime, business_day_range
from .services.sales import nomination_label
from .services.close_review import changed, review_id
from .store_access import get_request_profile, get_user_store


# Unit values are server-owned. Quantity is explicit for discretionary awards.
MANUAL = {
    "急募出勤": 3, "出勤時間延長": 1, "スタッフ業務ミス": 1,
    "客飛ばし": -20, "当欠": -10, "無欠": -20, "シフト確定後欠勤": -5,
    "アンケート未記入": -1, "ルーム清掃不備": -3,
}
NOMINATIONS = {"本指名": 5, "姫予約": 5, "指名": 2, "写真指名": 2, "ネット指名": 2}
NOMINATIONS.update({f"姫予約({kind})": 5 for kind in ("初指名", "本指名", "指名料込み")})
ABSENCE = ("当欠", "無欠", "シフト確定後欠勤")

# Keep every reader and the month-close transaction on the same rule until
# clients with the hard-coded monthly explanation have been phased out.
DAILY_ATTENDANCE_BONUS = False


def extension_points(course_name, minutes):
    # Count complete units only. Keep the flat award for other/legacy courses.
    if "フラッグシップ" in course_name or course_name in {"フラッグ70分", "フラッグ100分"}:
        return minutes // 15
    if "スタンダード" in course_name:
        return (minutes // 30) * 2
    return 2 if minutes else 0


def current_day(store):
    return business_date_for_datetime(timezone.now(), store.timezone, store.business_day_boundary_hour)


def month_start(month, today):
    try:
        first = date.fromisoformat(f"{month}-01") if month else today.replace(day=1)
        if not 2000 <= first.year <= 2099 or first.strftime("%Y-%m") != (month or today.strftime("%Y-%m")):
            raise ValueError
    except ValueError:
        raise ValidationError({"detail": "年月を確認してください"})
    return first


def active_close(store, day):
    return EvaluationClose.objects.filter(store=store, month=day.replace(day=1), reopened_at=None)


def require_open(store, day):
    if active_close(store, day).exists():
        raise ValidationError({"detail": "締め済みです。管理者が締めを解除してから修正してください。"})


def report(store, month, owner=None):
    today = current_day(store)
    first = month_start(month, today)
    last = first.replace(day=monthrange(first.year, first.month)[1])
    through = min(today, last)
    ended = today > last
    header = dict(month=first.strftime("%Y-%m"), today=today.isoformat(), ended=ended)
    if not owner and ended:
        cycle = EvaluationClose.objects.filter(
            store=store, month=first,
        ).order_by("-pk").values_list("pk", flat=True).first()
    closed = active_close(store, first).first()
    if closed:
        saved = closed.rows
        if owner:
            saved = [row for row in saved if row["id"] == owner.pk]
        return dict(**header, rows=saved, reasons={}, closed=True,
                    close_id=None if owner else closed.pk, closed_at=closed.closed_at)
    casts = Cast.objects.filter(store=store, is_booking_queue=False)
    if owner:
        casts = casts.filter(pk=owner.pk)
    rows = {c.pk: dict(id=c.pk, name=c.name, history=[]) for c in casts.order_by("name", "pk")}
    scope = {"store": store, "cast_id__in": list(rows)}
    work = defaultdict(set)
    late = defaultdict(set)
    excluded = defaultdict(set)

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
                                                     "course_name", "extension_duration")
    for order in orders.order_by("start", "id"):
        day = business_date_for_datetime(order.start, *clock)
        label = nomination_label(order)
        key = (label or "").replace("（", "(").replace("）", ")")
        if key in NOMINATIONS:
            record(order.cast_id, day, label, NOMINATIONS[key], "注文")
        if order.extension_duration:
            minutes = order.extension_duration
            points = extension_points(order.course_name, minutes)
            if points:
                record(order.cast_id, day, f"コース延長 {minutes}分", points, "注文")

    events = CastUnavailableTime.objects.filter(
        **scope, start_at__gte=start, start_at__lt=end,
        type__in=["LATE", "EARLY_LEAVE"], evaluation_hours__isnull=False)
    for event in events.order_by("start_at", "id"):
        day = business_date_for_datetime(event.start_at, *clock)
        excluded[event.cast_id].add(day)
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
        if DAILY_ATTENDANCE_BONUS:
            eligible = work[pk] - excluded[pk]
            bonus = len(eligible)
            for day in sorted(eligible):
                record(pk, day, "出勤（遅刻・早退なし）", 1, "勤怠")
        else:
            bonus = 0 if late[pk] else len(work[pk])
            if ended and bonus:
                record(pk, last, f"無遅刻出勤 {bonus}日", bonus, "月末")
        history = row["history"]
        history.sort(key=lambda e: e["date"], reverse=True)
        row.update(days=len(work[pk]), late=len(late[pk]), bonus=bonus,
                   daily_bonus=DAILY_ATTENDANCE_BONUS,
                   added=sum(max(e["points"], 0) for e in history),
                   deducted=sum(min(e["points"], 0) for e in history))
        row["total"] = row["added"] + row["deducted"]
    if not owner and ended:
        # Even older panels echo close_id. Only closed months use a numeric ID.
        header["close_id"] = review_id(store, first, cycle, list(rows.values()))
    return dict(**header, closed=False,
                rows=list(rows.values()), reasons={} if owner else MANUAL)


class Adjustment(serializers.Serializer):
    cast = serializers.IntegerField(min_value=1, max_value=2**63-1)
    date = serializers.DateField()
    reason = serializers.ChoiceField(choices=list(MANUAL))
    quantity = serializers.IntegerField(min_value=1, max_value=100, default=1)


class EvaluationView(APIView):
    permission_classes = [IsAuthenticated, IsManagerOrStaff]

    def get(self, request):
        data = report(get_user_store(request), request.query_params.get("month"))
        data["can_close"] = get_request_profile(request).role == "manager"
        return Response(data)

    def post(self, request):
        store = get_user_store(request)
        with transaction.atomic():
            if connection.vendor == "sqlite":
                # SQLite ignores SELECT FOR UPDATE. Acquire its writer lock before reading.
                Store.objects.filter(pk=store.pk).update(name=F("name"))
            else:
                store = Store.objects.select_for_update().get(pk=store.pk)
            return self._save(request, store)

    def _save(self, request, store):
        if "action" in request.data:
            if get_request_profile(request).role != "manager":
                raise PermissionDenied()
            month = request.data.get("month")
            today = current_day(store)
            first = month_start(month, today)
            if first >= today.replace(day=1):
                raise ValidationError({"detail": "締められるのは前月以前のみです。"})
            if request.data["action"] in ("close", "reviewed_close"):
                require_open(store, first)
                current = report(store, month)
                if request.data.get("close_id") != current["close_id"]:
                    return changed(month, "別の月に切り替えて戻り、")
                rows = current["rows"]
                for row in rows:
                    for item in row["history"]:
                        item.pop("entry", None)
                saved = EvaluationClose.objects.create(store=store, month=first, rows=rows,
                                                       closed_by=request.user)
                return Response({"close_id": saved.pk})
            if request.data["action"] == "reopen":
                saved = active_close(store, first).first()
                if not saved or request.data.get("close_id") != saved.pk:
                    raise ValidationError({"detail": "締め状態が変わりました。再読み込みしてください。"})
                saved.reopened_at = timezone.now()
                saved.reopened_by = request.user
                saved.save(update_fields=["reopened_at", "reopened_by"])
                return Response({"closed": False})
            raise ValidationError({"detail": "操作を確認してください。"})
        if "void" in request.data:
            pk = serializers.IntegerField(min_value=1, max_value=2**63-1).run_validation(request.data["void"])
            entry = get_object_or_404(EvaluationEntry.objects.select_for_update(), pk=pk,
                                      store=store, cast__store=store, voided_at=None)
            require_open(store, entry.date)
            entry.voided_at = timezone.now()
            entry.voided_by = request.user
            entry.save(update_fields=["voided_at", "voided_by"])
            return Response({"void": pk})
        form = Adjustment(data=request.data)
        form.is_valid(raise_exception=True)
        data = form.validated_data
        require_open(store, data["date"])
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
