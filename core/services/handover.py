"""Room constraints are derived from orders. Never rewrite the roster."""
from datetime import timedelta
from zoneinfo import ZoneInfo

from django.core import signing
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from core.models import Order, ShiftAssignment
from .business_datetime import build_business_interval, business_date_for_datetime, format_business_time
from .order_availability import find_covering_shift

GAP = timedelta(minutes=40)
PROTECTED = (*Order.ACTIVE_STATUSES, Order.Status.DONE)


def bounds(store, shift):
    return build_business_interval(
        shift.date, shift.start_time, shift.end_time,
        start_day_offset=shift.start_day_offset, end_day_offset=shift.end_day_offset,
        timezone_name=store.timezone,
    )


def room_orders(store, rooms, start, end):
    return Order.objects.filter(store=store, room_id__in=rooms, status__in=PROTECTED,
                                start__lt=end + GAP, end__gt=start - GAP)


def protect(store, room_id, cast_id, start, end, exclude=None):
    if store.room_handover_enabled and room_id and room_orders(
        store, [room_id], start, end
    ).exclude(pk=exclude).exclude(cast_id=cast_id).exists():
        raise ValidationError("同じルームの先約と入れ替え時間が重なります。別の担当との間は40分以上空けてください。")


def operator_shift(store, cast, start, end, request, order=None):
    shift = find_covering_shift(store, cast, start, end)
    if shift or not store.room_handover_enabled:
        return shift
    shift = find_covering_shift(store, cast, start, start + timedelta(microseconds=1))
    if not shift:
        return None
    protect(store, shift.room_id, cast.pk, start, end, order and order.pk)
    _, limit = bounds(store, shift)
    if order and order.cast_id == cast.pk and order.start == start and end == order.end:
        return shift
    # Bind confirmation to this operator, booking, room and time, including the current roster.
    key = [request.user.pk, shift.pk, shift.room_id, cast.pk, order and order.pk,
           start.timestamp(), end.timestamp(), limit.timestamp()]
    token = request.data.get("confirm_overtime")
    if isinstance(token, str):
        try:
            if signing.loads(token, salt="room-overtime", max_age=300) == key:
                return shift
        except signing.BadSignature:
            pass
    zone = ZoneInfo(store.timezone)
    raise ValidationError({
        "overtime_warning": f"退勤予定 {limit.astimezone(zone):%H:%M} を超えています。"
                            f"施術終了は {end.astimezone(zone):%H:%M}（{int((end-limit).total_seconds()/60)}分超過）です。"
                            "このまま登録しますか？",
        "confirm_overtime": signing.dumps(key, salt="room-overtime"),
    })


def bands(store, shifts, date, left, right):
    active = [s for s in shifts if s.room_id and not s.is_absent]
    orders = list(room_orders(store, {s.room_id for s in active}, left, right))
    for shift in active:
        begin, finish = bounds(store, shift)
        spans = sorted((max(begin, o.start-GAP), min(finish, o.end+GAP))
                       for o in orders if o.room_id == shift.room_id and o.cast_id != shift.cast_id)
        merged = []
        for a, b in spans:
            if a >= b:
                continue
            if merged and a <= merged[-1][1]:
                merged[-1][1] = max(merged[-1][1], b)
            else:
                merged.append([a, b])
        for a, b in merged:
            yield dict(cast_id=shift.cast_id, cast_name=shift.cast.name, start_at=a, end_at=b,
                       start_time_extended=format_business_time(a, date, store.timezone),
                       end_time_extended=format_business_time(b, date, store.timezone),
                       type="ROOM_TURNOVER", type_display="入れ替え", memo="")


def end_reminders(store, ack=None):
    now = timezone.now()
    date = business_date_for_datetime(now, store.timezone, store.business_day_boundary_hour)
    shifts = ShiftAssignment.objects.filter(store=store, date=date, is_absent=False,
                                           cast__is_booking_queue=False).select_related("cast")
    if ack:
        shifts = shifts.select_for_update(of=("self",))
    result = []
    for s in shifts:
        start, end = bounds(store, s)
        if not end - timedelta(minutes=70) <= now < end or s.acknowledged_shift_end == end:
            continue
        if ack and ack.get("shift_id") == s.pk and ack.get("ends_at") == end.isoformat():
            s.acknowledged_shift_end = end
            s.save(update_fields=["acknowledged_shift_end"])
            continue
        count = Order.objects.filter(store=store, cast_id=s.cast_id, start__lt=end,
                                     end__gt=start, status__in=PROTECTED).count()
        result.append(dict(id=s.pk, shift_id=s.pk, cast_name=s.cast.name, business_date=str(date),
                           ends_at=end.isoformat(), shift_end_time_extended=format_business_time(end, date, store.timezone),
                           valid_order_count=count, handover=True))
    return {"open_alerts": result, "handover": True}
