"""Daily settlement calculation service extracted from DailySettlementView."""

from collections import defaultdict

from django.db.models import Sum
from django.utils import timezone

from ..models import (
    Cast,
    CastAccountingConfirmation,
    CastDailyCheckout,
    CastExpense,
    DailySettlement,
    Order,
    PointLog,
    ShiftAssignment,
)
from .business_datetime import business_date_for_datetime, format_extended_time
from .settlement_batch import SettlementBatch
from .checkout_registration import settlement_state
from .compensation import CURRENT_PAY_VERSION, compensation_total
from .reservation_access import card_payment_amount
from .sales import get_done_orders_for_business_range, payment_financial_summary


def compute_daily_settlement(store, d, *, allocation_amounts_fn):
    """Return daily settlement payload dict for ``store`` on date ``d``.

    Returns the locked snapshot when a LOCKED DailySettlement exists, otherwise
    computes live OPEN rows and totals.
    """
    date_str = d.isoformat()

    settlement = DailySettlement.objects.filter(store=store, date=d).first()
    if settlement and settlement.status == DailySettlement.Status.LOCKED:
        snap = dict(settlement.snapshot_json or {})
        snap["settlement_status"] = "LOCKED"
        snap["locked_at"] = settlement.locked_at.isoformat() if settlement.locked_at else None
        snap["locked_by"] = settlement.locked_by.username if settlement.locked_by else None
        return snap

    shifts = (
        ShiftAssignment.objects
        .filter(store=store, date=d)
        .select_related("cast", "room")
    )
    cast_ids = set()
    cast_shifts = {}
    absent_cast_ids = set()
    active_cast_ids = set()
    for s in shifts:
        cast_ids.add(s.cast_id)
        (absent_cast_ids if s.is_absent else active_cast_ids).add(s.cast_id)
        if s.cast_id not in cast_shifts:
            cast_shifts[s.cast_id] = []
        cast_shifts[s.cast_id].append(
            f"{str(s.start_time)[:5]}-"
            f"{format_extended_time(s.end_time, s.end_day_offset)}"
        )

    # Hide absence-only rows, but never hide existing accounting records.
    cast_ids.update(get_done_orders_for_business_range(store, d, d).values_list("cast_id", flat=True))
    cast_ids.discard(None)
    cast_ids.update(CastDailyCheckout.objects.filter(store=store, date=d).values_list("cast_id", flat=True))
    cast_ids.update(CastAccountingConfirmation.objects.filter(store=store, date=d).values_list("cast_id", flat=True))
    absent_only = absent_cast_ids - active_cast_ids
    if absent_only:
        recorded = set(
            get_done_orders_for_business_range(store, d, d)
            .filter(cast_id__in=absent_only)
            .values_list("cast_id", flat=True)
        )
        for model in (CastDailyCheckout, CastAccountingConfirmation, CastExpense, PointLog):
            recorded.update(
                model.objects.filter(store=store, date=d, cast_id__in=absent_only)
                .values_list("cast_id", flat=True)
            )
        cast_ids -= absent_only - recorded

    if not cast_ids:
        return {"date": date_str, "rows": [], "totals": {}}

    casts = {c.id: c for c in Cast.objects.filter(pk__in=cast_ids).select_related("store")}

    done_orders = get_done_orders_for_business_range(store, d, d).filter(
        cast_id__in=cast_ids,
    ).select_related("store")
    batch = SettlementBatch(store, d, cast_ids)
    batch.load_history(store, d, cast_ids)
    orders_by_cast = defaultdict(list)
    for o in done_orders:
        orders_by_cast[o.cast_id].append(o)

    point_agg = (
        PointLog.objects
        .filter(store=store, date=d, cast_id__in=cast_ids)
        .values("cast_id")
        .annotate(total=Sum("points"))
    )
    points_by_cast = {row["cast_id"]: row["total"] or 0 for row in point_agg}

    rows = []
    total_course = 0
    total_options = 0
    total_back = 0
    total_expense = 0
    total_fixed_expense = 0
    total_daily_expense = 0
    total_sales = 0
    total_customer_payment_surcharge = 0
    total_customer_payment = 0
    total_payment_fee = 0
    total_compensation = 0
    total_store_allocation = 0
    total_points = 0
    total_cash_count = 0
    total_cash_sales = 0
    total_net = 0

    pay_versions = dict(
        CastDailyCheckout.objects.filter(store=store, date=d, cash_handover_recorded=True)
        .exclude(status=CastDailyCheckout.Status.RETURNED)
        .values_list("cast_id", "pay_calculation_version")
    )

    for cast_id in sorted(cast_ids, key=lambda cid: casts[cid].name):
        cast = casts[cast_id]
        cast_orders = orders_by_cast.get(cast_id, [])
        order_count = len(cast_orders)

        course_sales = sum(o.course_price for o in cast_orders)
        options_sales = sum(o.options_price for o in cast_orders)

        back_amount = compensation_total(
            cast,
            course_sales,
            options_sales,
            sum(o.nomination_fee_price for o in cast_orders),
            sum(o.extension_price for o in cast_orders),
            version=pay_versions.get(cast_id, CURRENT_PAY_VERSION),
        )

        payment_summary = payment_financial_summary(store, cast_orders)
        cast_sales = payment_summary["total_sales"]
        customer_payment_surcharge = payment_summary["customer_payment_surcharge"]
        customer_payment_total = payment_summary["customer_payment_total"]
        payment_fee_estimate = payment_summary["payment_fee_estimate"]
        net_sales_after_payment_fee = payment_summary["net_sales_after_payment_fee"]
        allocation = allocation_amounts_fn(
            back_amount,
            net_sales_after_payment_fee,
            batch.expenses(cast_id, order_count),
        )
        expense_total = allocation["expense_total"]

        point_total = points_by_cast.get(cast_id, 0)

        cash_orders = [o for o in cast_orders if o.payment_method == Order.PaymentMethod.CASH]
        cash_order_count = len(cash_orders)
        cash_sales_total = sum(o.total_price for o in cash_orders)
        cash_sales_total += sum(
            card_payment_amount(o)[1]
            for o in cast_orders
            if o.payment_method == Order.PaymentMethod.CARD
        )

        net_pay = back_amount - expense_total + point_total - cash_sales_total

        shift_text = " / ".join(cast_shifts.get(cast_id, []))
        handover = settlement_state(cast, d, batch=batch, orders=cast_orders)
        handover["can_register_by_store"] = (
            handover.get("settlement_mode") != "DEFERRED"
            and not handover["cash_handover_recorded"]
            and d <= business_date_for_datetime(timezone.now(), store.timezone)
        )

        rows.append({
            **handover,
            "cast_id": cast.id,
            "cast_name": cast.name,
            "shift": shift_text,
            "order_count": order_count,
            "course_sales": course_sales,
            "options_sales": options_sales,
            "course_back_rate": cast.course_back_rate,
            "option_back_rate": cast.option_back_rate,
            "option_fullback_enabled": cast.option_fullback_enabled,
            "back_amount": back_amount,
            "total_sales": cast_sales,
            "customer_payment_surcharge": customer_payment_surcharge,
            "customer_payment_total": customer_payment_total,
            "payment_fee_estimate": payment_fee_estimate,
            "net_sales_after_payment_fee": net_sales_after_payment_fee,
            "fixed_expense_total": allocation["fixed_expense_total"],
            "daily_expense_total": allocation["daily_expense_total"],
            "expense_total": expense_total,
            "compensation": allocation["compensation"],
            "store_allocation": allocation["store_allocation"],
            "point_total": point_total,
            "cash_order_count": cash_order_count,
            "cash_sales_total": cash_sales_total,
            "net_pay": net_pay,
            "cash_settlement_amount": -net_pay,
        })

        total_course += course_sales
        total_options += options_sales
        total_back += back_amount
        total_expense += expense_total
        total_fixed_expense += allocation["fixed_expense_total"]
        total_daily_expense += allocation["daily_expense_total"]
        total_sales += cast_sales
        total_customer_payment_surcharge += customer_payment_surcharge
        total_customer_payment += customer_payment_total
        total_payment_fee += payment_fee_estimate
        total_compensation += allocation["compensation"]
        total_store_allocation += allocation["store_allocation"]
        total_points += point_total
        total_cash_count += cash_order_count
        total_cash_sales += cash_sales_total
        total_net += net_pay

    return {
        "date": date_str,
        "settlement_status": "OPEN",
        "locked_at": None,
        "locked_by": None,
        "rows": rows,
        "totals": {
            "course_sales": total_course,
            "options_sales": total_options,
            "back_amount": total_back,
            "total_sales": total_sales,
            "customer_payment_surcharge": total_customer_payment_surcharge,
            "customer_payment_total": total_customer_payment,
            "payment_fee_estimate": total_payment_fee,
            "net_sales_after_payment_fee": total_customer_payment - total_payment_fee,
            "fixed_expense_total": total_fixed_expense,
            "daily_expense_total": total_daily_expense,
            "expense_total": total_expense,
            "compensation": total_compensation,
            "store_allocation": total_store_allocation,
            "point_total": total_points,
            "cash_order_count": total_cash_count,
            "cash_sales_total": total_cash_sales,
            "net_pay": total_net,
            "cash_settlement_amount": -total_net,
        },
    }
