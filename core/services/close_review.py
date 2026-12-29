"""Tie a confirmation to the displayed snapshot and its close/reopen cycle."""
import hashlib
import json

from rest_framework.renderers import JSONRenderer
from rest_framework.response import Response

from ..models import DailySettlementAuditEvent


def review_id(store, period, cycle, rows, totals=None):
    snapshot = [store.pk, str(period), cycle, rows, totals]
    return hashlib.sha256(json.dumps(
        snapshot, cls=JSONRenderer.encoder_class, sort_keys=True, allow_nan=False,
    ).encode()).hexdigest()


def changed(period, navigation):
    return Response({
        "detail": f"{period} の表示内容または締め状態を確認できないため確定していません。"
                  f"{navigation}最新の明細を確認してから確定してください。",
        "code": "review_changed",
    }, status=409)


def daily_cycle(store, day):
    return DailySettlementAuditEvent.objects.filter(
        settlement__store=store, settlement__date=day,
    ).order_by("-pk").values_list("pk", flat=True).first()


def reviewed_day(body, store, day, cycle, live):
    rows, totals = live["rows"], live["totals"]
    if "reviewed_date" in body:
        return body.get("review") == review_id(store, day, cycle, rows, totals)
    # Previous clients send the displayed rows and totals, including the
    # cycle marker after reopening. confirmed_unpaid belongs to another API.
    supplied = body.get("rows")
    if not isinstance(supplied, list) or not all(isinstance(r, dict) for r in supplied):
        return False
    clean = [{k: v for k, v in r.items() if k != "confirmed_unpaid"} for r in supplied]
    expected = dict(totals, review_cycle=cycle) if cycle else totals
    return clean == json.loads(JSONRenderer().render(rows)) and body.get("totals") == expected
