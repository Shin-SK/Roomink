"""Signed balances from the recipient's perspective. No envelope writes here."""
from collections import defaultdict
from datetime import date
from uuid import UUID

from django.db.models import Max, Q, Sum
from drf_spectacular.utils import extend_schema, OpenApiTypes
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import (Cast, CastAdjustment, CastAccountingConfirmation, CastDailyCheckout,
                     DailySettlement, Order, SettlementEntry, Store)
from .services.business_datetime import business_date_for_datetime, business_day_range
from .services.envelope_receipts import digest
from .services.settlement_policy import uses_deferred_settlement
from .settlement_access import SettlementAccess, SettlementWriteLock, require_grant, today
from .store_access import get_user_store


def switch(store):
    return SettlementEntry.objects.filter(store=store, cast=None, kind__in=("enable", "pause")).order_by("-pk").first()


def rounding_policy(store, day):
    return SettlementEntry.objects.filter(store=store, cast=None, date__lte=day,
                                          kind__in=("round_on", "round_off")).order_by("-pk").first()


def split_cash(balance, cash, pay, rounding=False):
    take = min(cash, max(0, pay - balance))
    deposit = cash - take
    extra = min(take, (-deposit) % 1000) if rounding else 0
    result = dict(take_home=take - extra, deposit=deposit + extra,
                  shortfall=min(0, balance + take - pay))
    if rounding:
        result["rounding_amount"] = extra
    return result


def ledger(store, day, rows, forecasts, person=None):
    gate = switch(store)
    result = dict(enabled=bool(gate and gate.kind == "enable"), revision=gate.pk if gate else 0,
                  start=gate.date.isoformat() if gate else None, people=[])
    if not result["enabled"] or day < gate.date:
        return result
    result["active"] = True
    policy = rounding_policy(store, day)
    result.update(rounding=bool(policy and policy.kind == "round_on"),
                  policy_version=policy.pk if policy else 0)
    casts = Cast.objects.filter(store=store, is_booking_queue=False)
    if person:
        casts = casts.filter(pk=person.pk)
    names = dict(casts.values_list("pk", "name"))
    events = SettlementEntry.objects.filter(store=store, cast_id__in=names)
    totals = {r["cast_id"]: r for r in events.values("cast_id").annotate(
        balance=Sum("delta", filter=Q(date__lte=day)), last=Max("id"))}
    refunds = defaultdict(list)
    for group in events.filter(refund_month__isnull=False, date__lte=day).values(
            "cast_id", "refund_month").annotate(
                outstanding=Sum("refund_delta"),
                accrued=Sum("refund_delta", filter=Q(source__type="close"))).order_by("refund_month"):
        if not group["accrued"] and not group["outstanding"]:
            continue
        month = group["refund_month"]
        refunds[group["cast_id"]].append(dict(
            month=month.strftime("%Y-%m"), amount=group["outstanding"], accrued=group["accrued"] or 0,
            due=month < day.replace(day=1)))
    entries = defaultdict(list)
    replaced = set()
    for e in events.filter(Q(date=day) | Q(kind="opening")).select_related("actor").order_by("pk"):
        entries[e.cast_id].append(e)
        replaced.add(e.replaces_id)
    legacy = defaultdict(list)
    for cid, pk, amount in CastAdjustment.objects.filter(
            store=store, cast_id__in=names, status="OPEN").order_by("pk").values_list("cast_id", "pk", "amount"):
        legacy[cid].append([pk, -amount])
    prior = {}
    for a in CastAccountingConfirmation.objects.filter(
            store=store, cast_id__in=names, date__lt=gate.date,
            unpaid_amount__isnull=False).order_by("date"):
        prior[a.cast_id] = dict(date=str(a.date), balance=-a.unpaid_amount, version=a.version)
    collected = dict(CastAccountingConfirmation.objects.filter(
        store=store, date=day).values_list("cast_id", "collected_amount"))
    start, _ = business_day_range(gate.date, store.timezone)
    _, end = business_day_range(day, store.timezone)
    orders = defaultdict(lambda: defaultdict(list))
    locked = set(DailySettlement.objects.filter(store=store, date__range=(gate.date, day),
                                               status="LOCKED").values_list("date", flat=True))
    prior_closes = set(events.filter(kind="close", date__lt=day).values_list("cast_id", "date"))
    for cid, dt, pk, status, method in Order.objects.filter(
            store=store, cast_id__in=names, start__gte=start, start__lt=end,
            status__in=["DONE", "CONFIRMED", "IN_PROGRESS", "PENDING_FINALIZE"]
    ).order_by("pk").values_list("cast_id", "start", "pk", "status", "payment_method"):
        business_day = business_date_for_datetime(dt, store.timezone)
        if business_day == day or business_day not in locked or (cid, business_day) not in prior_closes:
            orders[cid][business_day].append([pk, status, method])
    for cid, prior_day in prior_closes:
        if prior_day not in locked:
            orders[cid].setdefault(prior_day, [])
    actual = {r["cast_id"]: r for r in rows}
    estimates = {r["cast_id"]: r for r in forecasts}
    for cid, name in names.items():
        history = entries[cid]
        effective = [e for e in history if e.pk not in replaced]
        closes = {e.date: e for e in effective if e.source["type"] == "close"}
        closed = closes.get(day)
        old = dict(legacy=legacy[cid], accounting=prior.get(cid))
        opening = cid not in totals and bool(legacy[cid] or cid in prior)
        missing = min((d for d in orders[cid] if d < day), default=None)
        items = orders[cid].get(day, [])
        row = actual.get(cid, {})
        cash, pay = row.get("cash_sales_total", 0), row.get("compensation", 0)
        unfinished = any(status != "DONE" or method == Order.PaymentMethod.UNSET for _, status, method in items)
        required = bool(items or pay or closed)
        basis = dict(type="close", cash=cash, pay=pay, orders=items)
        rounding = closed.source.get("rounding", False) if closed else result["rounding"]
        stale = bool(closed and any(closed.source[k] != v for k, v in basis.items())) if not person else False
        monthly = refunds[cid]
        balance = totals.get(cid, {}).get("balance") or 0
        saved_extra = closed.source.get("extra", 0) if closed else 0
        before = balance - (closed.amount + saved_extra - closed.source["pay"] if closed else 0)
        # A later direct payment must not change the basis for correcting a confirmed deposit.
        base = closed.source.get("before", before) if closed else before
        projection = split_cash(base, cash, pay, rounding)
        suggested = projection.get("rounding_amount", 0)
        if closed:
            projection.update(rounding_amount=saved_extra, deposit=cash - closed.amount, take_home=closed.amount, shortfall=min(balance, 0))
        if cid in estimates:
            forecast = estimates[cid]
            forecast.update(carry=before, hold=bool(missing or opening), settled=bool(closed))
            if missing or opening:
                forecast.update(deposit=None, take_home=None, shortfall=None)
            elif closed:
                forecast.update(rounding_amount=saved_extra, deposit=closed.source["cash"] - closed.amount,
                                take_home=closed.amount, shortfall=min(balance, 0))
            elif not forecast["pending"]:
                forecast.update(split_cash(before, forecast["cash"], forecast["pay"], rounding))
        if person:
            result["refunds"] = monthly
            result["balance"] = None if opening else balance
            result["missing"] = str(missing) if missing else None
            continue
        if not (required or opening or balance or any(m["amount"] for m in monthly) or history or cid in actual or missing or cid in estimates):
            continue
        received = collected.get(cid)
        result["people"].append(dict(
            cast_id=cid, cast_name=name, balance=balance, before=base, opening=opening,
            refunds=monthly, rounding=rounding, suggested=suggested,
            legacy=sum(v for _, v in legacy[cid]), accounting=prior.get(cid),
            missing=str(missing) if missing else None, unfinished=unfinished, required=required,
            stale=stale, closed=closed.pk if closed else None, cash=cash, pay=pay, **projection,
            difference=received - projection["deposit"] if received is not None and closed else None,
            version=digest([gate.pk, result["policy_version"], cid, str(day), old, basis, totals.get(cid), missing, day in locked]),
            history=[dict(id=e.pk, date=str(e.date), kind=e.kind, type=e.source["type"], reason=e.reason,
                          amount=e.amount, delta=e.delta, extra=e.source.get("extra", 0),
                          month=e.refund_month.strftime("%Y-%m") if e.refund_month else None, replaces=e.replaces_id, current=e.pk not in replaced,
                          actor=e.actor.get_username() if e.actor else "—", at=e.created_at.isoformat())
                     for e in reversed(history) if e.date == day or e.kind == "opening"],
            _basis=basis, _old=old))
    return result


def public_ledger(state):
    for row in state["people"]:
        row.pop("_basis")
        row.pop("_old")
    return state


def conflict():
    return Response({"detail": "精算内容が変わりました。再読み込みして確認してください。"}, status=409)


class LedgerView(SettlementWriteLock, APIView):
    permission_classes = [IsAuthenticated, SettlementAccess]
    settlement_actions = {"POST": "view"}

    @extend_schema(request=OpenApiTypes.OBJECT, responses=OpenApiTypes.OBJECT)
    def post(self, request):
        from .views import _require_manager, _allocation_amounts
        from .services.daily_settlement import compute_daily_settlement
        store = Store.objects.get(pk=get_user_store(request).pk)
        data = request.data
        if not isinstance(data, dict):
            raise ValidationError("入力形式を確認してください。")
        try:
            key = UUID(str(data.get("request_id")))
            day = date.fromisoformat(data.get("date"))
        except (TypeError, ValueError):
            raise ValidationError("営業日と操作IDを確認してください。")
        kind = data.get("kind")
        rights = {"opening": "adjust", "close": "confirm", "payment": "pay", "refund": "pay", "correct": "correct"}
        if kind in ("enable", "pause", "round_on", "round_off"):
            _require_manager(request)
        elif isinstance(kind, str) and kind in rights:
            require_grant(request, rights[kind])
        else:
            raise ValidationError("操作を確認してください。")
        signature = digest([request.user.pk, data])
        events = SettlementEntry.objects.filter(store=store)
        existing = events.filter(request_id=key).first()
        if existing:
            return Response({"id": existing.pk}) if signature == existing.signature else conflict()
        gate = switch(store)
        now = today(store)
        if day > now:
            raise ValidationError("未来の営業日は確定できません。")
        fields = dict(store=store, actor=request.user, date=day, kind=kind, request_id=key, signature=signature)
        locked = DailySettlement.objects.filter(store=store, date=day, status="LOCKED").exists()
        if kind in ("round_on", "round_off"):
            policy = rounding_policy(store, day)
            if (not gate or gate.kind != "enable" or day != now or locked or
                    type(data.get("version")) is not int or data["version"] != (policy.pk if policy else 0)
                    or type(data.get("gate")) is not int or data.get("gate") != gate.pk or (policy and policy.kind == kind)
                    or events.filter(date=day, kind="close").exists()):
                return conflict()
        elif kind in ("enable", "pause"):
            if type(data.get("version")) is not int or data.get("version") != (gate.pk if gate else 0) or (gate and gate.kind == kind):
                return conflict()
            if kind == "enable" and (day != now or not uses_deferred_settlement(store, day) or
                    (not gate and (locked or CastDailyCheckout.objects.filter(
                        store=store, date__gte=day, cash_handover_recorded=True).exists()))):
                raise ValidationError("後日経理方式の未確定の本日から開始してください。")
            fields.update(date=gate.date if gate else day, source={"switched_on": str(now)})
        else:
            if not gate or gate.kind != "enable" or day < gate.date or not uses_deferred_settlement(store, day):
                return conflict()
            cid = data.get("cast")
            amount = data.get("amount")
            reason = data.get("reason", "")
            if (type(cid) is not int or type(amount) is not int or abs(amount) > 2147483647
                    or not isinstance(reason, str) or len(reason) > 500):
                raise ValidationError("対象・整数の金額・理由（500文字以内）を確認してください。")
            live = compute_daily_settlement(store, day, allocation_amounts_fn=_allocation_amounts)
            state = ledger(store, day, live.get("rows", []), [])
            row = next((r for r in state["people"] if r["cast_id"] == cid), None)
            if not row or row["version"] != data.get("version"):
                return conflict()
            target = None
            action = kind
            if kind == "correct":
                target = events.filter(pk=data.get("target") if type(data.get("target")) is int else None,
                                       cast_id=cid, date=day, settlemententry__isnull=True).first()
                if not target:
                    return conflict()
                action = target.source["type"]
            elif day != now and kind != "opening":
                require_grant(request, "correct")
            if kind == "opening" and day != now and day != gate.date:
                require_grant(request, "correct")
            if row["opening"] != (kind == "opening"):
                return conflict()
            if (kind in ("opening", "payment", "refund", "correct") or
                    (action == "close" and amount > max(0, row["pay"] - row["before"]))) and not reason.strip():
                raise ValidationError("確認理由を入力してください。")
            source = dict(type=action)
            delta = amount
            if action == "opening":
                fields["date"] = gate.date
                source.update(row["_old"])
            elif action == "close":
                if (row["missing"] or row["unfinished"] or not row["required"] or
                        (locked and not target) or (row["closed"] and not target)):
                    return conflict()
                if not 0 <= amount <= row["cash"]:
                    raise ValidationError("実受取は現金預りの範囲で入力してください。別払いは直接払いで記録します。")
                source = row["_basis"]
                extra = data.get("extra", 0)
                capacity = min(row["suggested"], max(0, row["pay"] - row["before"] - amount),
                               row["cash"] - amount)
                if (type(extra) is not int or not 0 <= extra <= capacity or
                        (row["rounding"] and row["suggested"] and "extra" not in data)):
                    raise ValidationError("翌月返金に分ける端数を確認してください。")
                source.update(rounding=row["rounding"], extra=extra, before=row["before"])
                delta += extra - row["pay"]
                fields.update(refund_month=day.replace(day=1) if extra or (target and target.refund_month) else None,
                              refund_delta=extra - (target.source.get("extra", 0) if target else 0))
            elif action == "refund":
                require_grant(request, "pay")
                month = target.refund_month if target else None
                if not target:
                    month = next((date.fromisoformat(m["month"] + "-01") for m in row["refunds"]
                                  if m["month"] == data.get("month") and m["due"]), None)
                if (not month or month >= day.replace(day=1) or amount < 0 or
                        (not target and (day != now or not amount))):
                    raise ValidationError("前月以前の未返金分を本日付で記録してください。")
                locked_days = DailySettlement.objects.filter(store=store, status="LOCKED").values("date")
                if events.filter(cast_id=cid, refund_month=month, kind="close").exclude(date__in=locked_days).exists():
                    raise ValidationError("対象月の営業日を確定してから返金してください。")
                fields.update(refund_month=month, refund_delta=(target.amount if target else 0) - amount)
                delta = 0
            elif amount < 0 or (not target and (not amount or amount > -row["balance"] or day != now)):
                raise ValidationError("直接払いは本日の不足額以内で入力してください。")
            if fields.get("refund_delta", 0) < 0:
                remaining = events.filter(cast_id=cid, refund_month=fields["refund_month"]).aggregate(
                    total=Sum("refund_delta"))["total"] or 0
                if remaining + fields["refund_delta"] < 0:
                    raise ValidationError("返金済みの額を確認してください。未返金額を超えています。")
            if target and action != "refund":
                delta -= target.amount + target.source.get("extra", 0) - target.source.get("pay", 0)
            fields.update(cast_id=cid, amount=amount, delta=delta, reason=reason.strip(),
                          source=source, replaces=target)
        return Response({"id": SettlementEntry.objects.create(**fields).pk})
