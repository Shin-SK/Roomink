"""
LINE 出勤リマインド通知を送信する management command。
5分間隔の cron / Heroku Scheduler で実行する想定。

Usage:
    python3 manage.py send_line_reminders
"""
import logging
from datetime import datetime, timedelta

from django.core.management.base import BaseCommand
from django.utils import timezone

from core.models import LineNotificationLog, ShiftAssignment, Store
from core.services.line_notify import send_line_push_once
from core.services.shift_end_line_notifications import send_shift_end_line_alerts

logger = logging.getLogger(__name__)

# 判定窓の幅（分）。cron 間隔と合わせる。
WINDOW_MINUTES = 10


class Command(BaseCommand):
    help = "LINE 出勤リマインド通知を送信"

    def handle(self, *args, **options):
        stores = Store.objects.filter(
            line_is_enabled=True,
            line_setup_completed_at__isnull=False,
            line_started_at__isnull=False,
        )
        total_sent = 0
        total_shift_end_sent = 0

        for store in stores:
            try:
                import zoneinfo
                tz = zoneinfo.ZoneInfo(store.timezone)
            except Exception:
                import pytz
                tz = pytz.timezone(store.timezone)

            now = timezone.now().astimezone(tz)
            today = now.date()

            shifts = (
                ShiftAssignment.objects
                .filter(store=store, date=today)
                .select_related("cast")
            )

            for shift in (shifts if store.cast_line_enabled else []):
                shift_start_dt = datetime.combine(today, shift.start_time, tzinfo=tz)
                # Display existing values without imposing new input validation
                # (legacy shifts can contain seconds).
                start_label = f"{shift.start_time.hour + 24 * shift.start_day_offset:02d}:{shift.start_time.minute:02d}"

                # 朝通知: store.line_morning_time の窓内
                if store.line_morning_enabled:
                    mt = store.line_morning_time
                    morning_target = now.replace(hour=mt.hour, minute=mt.minute, second=0, microsecond=0)
                    if morning_target <= now < morning_target + timedelta(minutes=WINDOW_MINUTES):
                        msg = f"【Roomink】{shift.cast.name}さん、本日 {start_label} から出勤です。よろしくお願いします。"
                        log = send_line_push_once(
                            store.pk, shift.pk, msg,
                            LineNotificationLog.NotificationType.MORNING,
                        )
                        if log and log.status == LineNotificationLog.Status.SENT:
                            total_sent += 1

                # 2時間前
                if store.line_two_hours_enabled:
                    two_h_before = shift_start_dt - timedelta(hours=2)
                    if two_h_before <= now < two_h_before + timedelta(minutes=WINDOW_MINUTES):
                        msg = f"【Roomink】{shift.cast.name}さん、出勤2時間前です（{start_label}〜）。"
                        log = send_line_push_once(
                            store.pk, shift.pk, msg,
                            LineNotificationLog.NotificationType.TWO_HOURS_BEFORE,
                        )
                        if log and log.status == LineNotificationLog.Status.SENT:
                            total_sent += 1

                # 15分前
                if store.line_fifteen_minutes_enabled:
                    fifteen_min_before = shift_start_dt - timedelta(minutes=15)
                    if fifteen_min_before <= now < fifteen_min_before + timedelta(minutes=WINDOW_MINUTES):
                        msg = f"【Roomink】{shift.cast.name}さん、出勤15分前です（{start_label}〜）。準備をお願いします。"
                        log = send_line_push_once(
                            store.pk, shift.pk, msg,
                            LineNotificationLog.NotificationType.FIFTEEN_MIN_BEFORE,
                        )
                        if log and log.status == LineNotificationLog.Status.SENT:
                            total_sent += 1

            shift_end_result = send_shift_end_line_alerts(
                store,
                reference_at=timezone.now(),
            )
            total_shift_end_sent += shift_end_result["sent"]

        self.stdout.write(
            f"送信完了: 出勤リマインド{total_sent}件 / 受付終了{total_shift_end_sent}件"
        )
