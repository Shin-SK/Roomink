from copy import copy

from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext

from . import test_settlement_access
from .models import Cast, CastAdjustment, DailySettlement
from .services.checkout_registration import settlement_state


class SettlementListTests(TestCase):
    setUp = test_settlement_access.SettlementAccessTests.setUp
    grant = test_settlement_access.SettlementAccessTests.grant

    def test_bounded_queries_and_registration_revision(self):
        expected = settlement_state(self.cast, self.day)
        for i in range(99):
            order = copy(self.order)
            order.pk = None
            order.cast = Cast.objects.create(store=self.store, name=f'架空{i}', course_back_rate=70)
            order.save(force_insert=True)
        for deferred in (None, self.day):
            self.store.deferred_settlement_from = deferred
            self.store.save()
            with CaptureQueriesContext(connection) as queries:
                result = self.manager_client.get(self.daily).data
            self.assertLess(len(queries), 40)
            self.assertEqual(len(result['forecasts']), 100)
            self.assertEqual(len(result['rows']), 100)
            row = next(r for r in result['rows'] if r['cast_id'] == self.cast.pk)
            self.assertEqual(row['expense_total'], 5000)
            if deferred is None:
                self.assertEqual(row['settlement_source_revision'], expected['settlement_source_revision'])

    def test_inline_ledger(self):
        url = '/api/cast-adjustments/'
        before = self.manager_client.get(self.daily).data
        for amount in (100, -50):
            response = self.manager_client.post(url, dict(cast=self.cast.pk, date=str(self.day),
                title='調整', amount=amount, from_daily_list=True), format='json')
            self.assertEqual(response.status_code, 201, response.data)
        after = self.manager_client.get(self.daily).data
        self.assertEqual(before['totals'], after['totals'])
        self.assertEqual(len(after['open_adjustments']), 2)
        first = after['open_adjustments'][0]
        target = f"{url}{first['id']}/"
        change = dict(expected_updated_at=first['updated_at'], amount=300)
        self.grant('view')
        self.assertEqual(self.staff.get(self.daily).data['open_adjustments'], [])
        self.assertEqual(self.staff.patch(target, change, format='json').status_code, 403)
        self.assertEqual(self.manager_client.patch(target, change, format='json').status_code, 200)
        self.assertEqual(self.manager_client.patch(target, change, format='json').status_code, 409)
        self.assertEqual(sorted(CastAdjustment.objects.values_list('amount', flat=True)), [-50, 300])
        DailySettlement.objects.create(store=self.store, date=self.day, status='LOCKED')
        change['expected_updated_at'] = CastAdjustment.objects.get(pk=first['id']).updated_at.isoformat()
        self.assertEqual(self.manager_client.patch(target, change, format='json').status_code, 400)
