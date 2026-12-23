import logging
from zoneinfo import ZoneInfo

from django.conf import settings
from django.core.mail import send_mail
from django.db.models import Q

from core.models import OperatorNotification, Order
from core.services.legacy_history_import import legacy_record_counts


logger = logging.getLogger(__name__)


def send_public_booking_test_email(store, recipient):
    """店舗が入力した通知先へ、予約を作らずに疎通確認メールを送る。"""
    frontend_url = (settings.FRONTEND_URL or "").rstrip("/")
    settings_url = f"{frontend_url}/op/settings/public-booking" if frontend_url else ""
    body_lines = [
        f"{store.name}のWeb予約メール通知テストです。",
        "",
        "このメールが届いていれば、通知先メールアドレスは利用できます。",
        "実際の予約データは作成されていません。",
    ]
    if settings_url:
        body_lines.extend(["", f"Web予約設定：{settings_url}"])
    body_lines.extend(["", "このメールはRoominkから自動送信されています。"])
    return send_mail(
        subject=f"【Roomink】{store.name} Web予約メール通知テスト",
        message="\n".join(body_lines),
        from_email=settings.DEFAULT_FROM_EMAIL,
        recipient_list=[recipient],
        fail_silently=False,
    )


def _cast_prior_usage_count(order) -> int:
    if order.is_free_pending or not order.cast_id or not order.customer_id:
        return 0
    target_customer_id = order.service_recipient_customer_id or order.customer_id
    return (
        Order.objects.filter(
            store_id=order.store_id,
            cast_id=order.cast_id,
            status=Order.Status.DONE,
        )
        .filter(Q(customer_id=target_customer_id) | Q(service_recipient_customer_id=target_customer_id))
        .exclude(pk=order.pk)
        .distinct()
        .count()
    )


def _cast_booking_label(order) -> str:
    if order.is_free_pending:
        return "フリー・担当未定"
    prior_count = _cast_prior_usage_count(order)
    legacy = legacy_record_counts(
        order.store_id, order.service_recipient_customer_id or order.customer_id,
    ).get(order.cast_id)
    labels = []
    if prior_count:
        labels.append(f"利用 {prior_count}回")
    if legacy:
        labels.append(f"旧システム記録 {legacy}件")
    usage_label = "｜".join(labels) or "利用なし"
    return f"{order.cast.name}（{usage_label}）"


def _public_booking_text(order):
    local_start = order.start.astimezone(ZoneInfo(order.store.timezone))
    local_end = order.end.astimezone(ZoneInfo(order.store.timezone))
    customer_name = order.customer.display_name or order.customer.phone
    date_label = local_start.strftime("%Y年%m月%d日")
    time_label = f"{local_start:%H:%M}〜{local_end:%H:%M}"
    title = f"{'フリー予約の受付・担当選択待ち' if order.is_free_pending else 'Web予約の受付がきました'}（{local_start:%m/%d %H:%M}）"
    cast_label = _cast_booking_label(order)
    message = (
        f"{customer_name}様／{cast_label}／"
        f"{order.course_name}／{date_label} {time_label}"
    )
    return title, message, date_label, time_label, customer_name, cast_label


def notify_public_booking_created(order):
    """Web予約成立をアプリ内へ残し、設定済みなら店舗へメールする。

    メール配送の障害で予約そのものを失敗させない。アプリ内通知は必ず先に保存する。
    """
    title, message, date_label, time_label, customer_name, cast_label = _public_booking_text(order)
    notification = OperatorNotification.objects.create(
        store=order.store,
        kind=OperatorNotification.Kind.PUBLIC_BOOKING,
        order=order,
        title=title,
        message=message,
        target_path=f"/op/orders/{order.id}",
    )

    recipient = (order.store.public_booking_notification_email or "").strip()
    if not recipient:
        return notification

    frontend_url = (settings.FRONTEND_URL or "").rstrip("/")
    schedule_url = f"{frontend_url}{notification.target_path}" if frontend_url else ""
    body_lines = [
        f"{order.store.name}にWeb予約のお申し込みが入りました。",
        "仮予約・店舗確認待ちです。内容と割引を確認してから、お客様へSMSをご案内ください。",
        "",
        f"日時：{date_label} {time_label}",
        f"お客様：{customer_name}様",
        f"担当：{'フリー・担当未定。スタッフが担当を選択してから確定してください。' if order.is_free_pending else cast_label}",
        f"コース：{order.course_name}",
    ]
    if schedule_url:
        body_lines.extend(["", f"予約内容の確認：{schedule_url}"])
    body_lines.extend(["", "このメールはRoominkから自動送信されています。"])

    try:
        send_mail(
            subject=f"【Roomink】{title}",
            message="\n".join(body_lines),
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=[recipient],
            fail_silently=False,
        )
    except Exception:
        logger.exception(
            "Public booking email notification failed: store_id=%s order_id=%s",
            order.store_id,
            order.id,
        )
    return notification
