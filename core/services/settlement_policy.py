"""A dated, per-store transition; historical submissions keep their original mode."""


def uses_deferred_settlement(store, day, checkout=None):
    if checkout is not None:
        return not checkout.cash_handover_recorded
    return bool(store.deferred_settlement_from and day >= store.deferred_settlement_from)


def require_legacy_handover(checkout):
    from rest_framework.exceptions import ValidationError
    if not checkout.cash_handover_recorded:
        raise ValidationError("後日経理確認方式です。受渡・繰越の自動記録は行わず、日給一覧の経理確認で記録してください。")


def checklist_financial_reference(cast, day):
    """Read-only amounts; a checklist never chooses or freezes their source."""
    from core.models import DailySettlement
    from core.views import (_compute_cast_done_sales, _compute_payment_summary,
                            _cast_expense_totals, _allocation_amounts)
    from core.services.sales import cash_received_total, get_done_orders_for_business_range
    sales = _compute_cast_done_sales(cast, day)
    fee = _compute_payment_summary(cast.store, cast, day)
    result = {**sales, **fee, **_allocation_amounts(
        sales['estimated_pay'], fee['net_sales_after_payment_fee'],
        _cast_expense_totals(cast, day, sales['done_count'])),
        'cash_sales_total': cash_received_total(get_done_orders_for_business_range(
            cast.store, day, day).filter(cast=cast))}
    locked = DailySettlement.objects.filter(store=cast.store, date=day,
                                            status=DailySettlement.Status.LOCKED).first()
    if locked:
        row = next((r for r in (locked.snapshot_json or {}).get('rows', [])
                    if r['cast_id'] == cast.pk), None)
        if row:
            for key in result:
                if key in row:
                    result[key] = row[key]
            result['done_count'] = row['order_count']
            result['estimated_pay'] = row['back_amount']
    return result
