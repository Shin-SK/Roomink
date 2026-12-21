"""Read-only inputs shared by all rows of a single store's daily list."""
from collections import defaultdict

from core.models import (CastAccountingConfirmation, CastDailyCheckout, CastExpense,
                         CastExpenseTemplate, Order, ShiftAssignment)
from .business_datetime import business_date_for_datetime, business_day_range
from .settlement_policy import uses_deferred_settlement


class SettlementBatch:
    def __init__(self, store, day, ids):
        self.checkouts = {c.cast_id: c for c in CastDailyCheckout.objects.filter(
            store=store, date=day, cast_id__in=ids).prefetch_related('expense_snapshots')}
        self.templates = defaultdict(list)
        self.daily = defaultdict(list)
        for cid, *fields in CastExpenseTemplate.objects.filter(
                cast_id__in=ids, is_active=True).order_by('pk').values_list(
                    'cast_id', 'pk', 'name', 'amount', 'memo'):
            self.templates[cid].append(tuple(fields))
        for expense in CastExpense.objects.filter(store=store, date=day, cast_id__in=ids):
            self.daily[expense.cast_id].append(expense)

    def expenses(self, cid, count):
        checkout = self.checkouts.get(cid)
        frozen = checkout and checkout.cash_handover_recorded and checkout.status != 'RETURNED'
        fixed = sum(t[2] for t in self.templates[cid]) if count else 0
        daily = sum(e.amount * (count if e.per_order else 1) for e in self.daily[cid])
        if frozen:
            fixed = sum(e.amount for e in checkout.expense_snapshots.all())
            if checkout.daily_expense_total is not None:
                daily = checkout.daily_expense_total
        return dict(fixed_expense_total=fixed, daily_expense_total=daily, expense_total=fixed + daily)

    def load_history(self, store, day, ids):
        from core.views import _checkout_compensation
        self.unpaid = {}
        self.opening = defaultdict(int)
        self.pending = defaultdict(set)
        self.rooms = {}
        legacy = {cid for cid in ids if not uses_deferred_settlement(store, day, self.checkouts.get(cid))}
        for cid, date, amount in CastAccountingConfirmation.objects.filter(
                store=store, cast_id__in=set(ids) - legacy, date__lte=day, unpaid_amount__isnull=False
                ).order_by('cast_id', '-date').values_list('cast_id', 'date', 'unpaid_amount'):
            self.unpaid.setdefault(cid, dict(amount=amount, date=date.isoformat()))
        if not legacy:
            return
        scope = dict(store=store, cast_id__in=legacy)
        shifts = ShiftAssignment.objects.filter(**scope)
        for cid, room in shifts.filter(date=day, room__isnull=False).order_by('pk').values_list('cast_id', 'room_id'):
            self.rooms.setdefault(cid, room)
        for cid, date in shifts.filter(date__lt=day, is_absent=False).values_list('cast_id', 'date'):
            self.pending[cid].add(date)
        start, _ = business_day_range(day, store.timezone)
        for cid, stamp in Order.objects.filter(**scope, status='DONE', start__lt=start).values_list(
                'cast_id', 'start').iterator():
            self.pending[cid].add(business_date_for_datetime(stamp, store.timezone))
        for c in CastDailyCheckout.objects.filter(**scope, date__lt=day).prefetch_related(
                'expense_snapshots').iterator(chunk_size=1000):
            if c.status == 'RETURNED':
                self.pending[c.cast_id].add(c.date)
            else:
                self.pending[c.cast_id].discard(c.date)
                if c.cash_handover_recorded:
                    self.opening[c.cast_id] += (_checkout_compensation(c) - c.room_cash_taken_amount
                                                - c.office_cash_paid_amount)
