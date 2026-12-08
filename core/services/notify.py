"""
通知サービス層 — Twilio SMS 送信
環境変数 TWILIO_ACCOUNT_SID / TWILIO_AUTH_TOKEN / TWILIO_FROM_PHONE が設定されていれば
Twilio 経由で実送信する。未設定時は明示的な SMS_DUMMY_MODE の場合だけダミー記録する。

予約通知は、決済や住所をSMS本文へ載せず、予約ごとのゲストページへ誘導する。
"""
import logging
import math
import os
from typing import Optional
from urllib.parse import urlencode
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.conf import settings
from django.utils import timezone

from core.models import Order, SmsLog, SmsTemplate
from core.services.reservation_access import build_order_guest_url, customer_facing_cast_name

logger = logging.getLogger(__name__)

TWILIO_ACCOUNT_SID = os.getenv("TWILIO_ACCOUNT_SID", "")
TWILIO_AUTH_TOKEN = os.getenv("TWILIO_AUTH_TOKEN", "")
TWILIO_FROM_PHONE = os.getenv("TWILIO_FROM_PHONE", "")

GSM_BASIC_CHARS = set(
    "@£$¥èéùìòÇ\nØø\rÅåΔ_ΦΓΛΩΠΨΣΘΞ"
    " !\"#¤%&'()*+,-./0123456789:;<=>?"
    "¡ABCDEFGHIJKLMNOPQRSTUVWXYZÄÖÑÜ§¿abcdefghijklmnopqrstuvwxyzäöñüà"
)
GSM_EXTENDED_CHARS = set("^{}\\[~]|€")


# ── low-level ─────────────────────────────────

def _mask_phone(phone: str) -> str:
    digits = "".join(char for char in str(phone or "") if char.isdigit())
    return f"***{digits[-4:]}" if digits else "***"

def _format_to_e164(phone: str) -> str:
    """国内番号を E.164 形式に変換（0XX → +81XX）"""
    if phone.startswith("+"):
        return phone
    if phone.startswith("0"):
        return "+81" + phone[1:]
    return phone


def sms_encoding_and_segments(body: str):
    """Twilio課金単位に合わせてGSM-7/UCS-2と概算セグメント数を返す。"""
    if all(char in GSM_BASIC_CHARS or char in GSM_EXTENDED_CHARS for char in body):
        units = sum(2 if char in GSM_EXTENDED_CHARS else 1 for char in body)
        limit = 160 if units <= 160 else 153
        return "GSM-7", max(1, math.ceil(units / limit))
    units = len(body.encode("utf-16-be")) // 2
    limit = 70 if units <= 70 else 67
    return "UCS-2", max(1, math.ceil(units / limit))


def _local_order_datetimes(order: Order):
    """予約日時を店舗タイムゾーンへ変換する。"""
    timezone_name = order.store.timezone or settings.TIME_ZONE
    try:
        store_timezone = ZoneInfo(timezone_name)
    except ZoneInfoNotFoundError:
        logger.warning(
            "Invalid store timezone; using Django default → store=%s timezone=%s",
            order.store_id,
            timezone_name,
        )
        store_timezone = timezone.get_default_timezone()
    return (
        timezone.localtime(order.start, store_timezone),
        timezone.localtime(order.end, store_timezone),
    )


def send_sms(
    to_phone: str,
    body: str,
    order: Optional[Order] = None,
    template_type: str = SmsLog.TemplateType.OTHER,
    created_by=None,
    log_body: Optional[str] = None,
) -> SmsLog:
    """
    SMS 送信。Twilio 環境変数があれば実送信する。
    log_body を指定した場合、機密URLを含む実送信本文の代わりに安全な本文を保存する。
    成功/失敗/対象外いずれも SmsLog に記録する。
    """
    meta = _log_meta(order, template_type, created_by)
    persisted_body = log_body if log_body is not None else body
    encoding, segment_count = sms_encoding_and_segments(body)

    if not to_phone or to_phone == "cast":
        logger.info("SMS skip (no valid phone) → %s", _mask_phone(to_phone))
        return SmsLog.objects.create(
            to_phone=to_phone or "", body=persisted_body,
            status=SmsLog.Status.SKIPPED,
            provider=SmsLog.Provider.NONE,
            error_message="送信先電話番号が未設定のため送信していません",
            encoding=encoding,
            segment_count=segment_count,
            **meta,
        )

    if settings.SMS_DUMMY_MODE:
        logger.info("SMS development dummy → %s", _mask_phone(to_phone))
        return SmsLog.objects.create(
            to_phone=to_phone, body=persisted_body,
            status=SmsLog.Status.DUMMY,
            provider=SmsLog.Provider.NONE,
            error_message="DEVELOPMENT_DUMMY",
            encoding=encoding,
            segment_count=segment_count,
            **meta,
        )

    if TWILIO_ACCOUNT_SID and TWILIO_AUTH_TOKEN and TWILIO_FROM_PHONE:
        return _send_twilio(
            to_phone, body, persisted_body, meta,
            encoding=encoding,
            segment_count=segment_count,
        )

    logger.warning("SMS not sent (configuration missing) → %s", _mask_phone(to_phone))
    return SmsLog.objects.create(
        to_phone=to_phone, body=persisted_body,
        status=SmsLog.Status.CONFIG_MISSING,
        provider=SmsLog.Provider.NONE,
        error_message="SMS_CONFIG_MISSING",
        encoding=encoding,
        segment_count=segment_count,
        **meta,
    )


def _log_meta(order: Optional[Order], template_type: str, created_by) -> dict:
    """SmsLog に共通で載せる付帯情報を組み立てる。"""
    return {
        "order": order,
        "store": order.store if order else None,
        "customer": order.customer if order else None,
        "payment_method": order.payment_method if order else "",
        "template_type": template_type,
        "created_by": created_by if (created_by and created_by.is_authenticated) else None,
    }


def _send_twilio(
    to_phone: str,
    body: str,
    persisted_body: str,
    meta: dict,
    *,
    encoding: str,
    segment_count: int,
) -> SmsLog:
    """Twilio API で SMS を送信。TWILIO_FROM_PHONE は取得済みの SMS 送信可能な Twilio 番号。"""
    try:
        from twilio.http.http_client import TwilioHttpClient
        from twilio.rest import Client
        e164_phone = _format_to_e164(to_phone)
        client = Client(
            TWILIO_ACCOUNT_SID,
            TWILIO_AUTH_TOKEN,
            http_client=TwilioHttpClient(timeout=10),
        )
        create_kwargs = {
            "body": body,
            "from_": TWILIO_FROM_PHONE,
            "to": e164_phone,
        }
        if settings.TWILIO_WEBHOOK_PUBLIC_BASE_URL:
            create_kwargs["status_callback"] = (
                f"{settings.TWILIO_WEBHOOK_PUBLIC_BASE_URL}/api/webhook/twilio/sms-status/"
            )
        message = client.messages.create(
            **create_kwargs,
        )
        message_sid = message.sid if isinstance(getattr(message, "sid", None), str) else ""
        provider_status = (
            message.status if isinstance(getattr(message, "status", None), str) else ""
        )
        raw_segments = getattr(message, "num_segments", None)
        actual_segments = (
            int(raw_segments)
            if isinstance(raw_segments, (int, str))
            and not isinstance(raw_segments, bool)
            and str(raw_segments).isdigit()
            and int(raw_segments) > 0
            else segment_count
        )
        logger.info("SMS sent via Twilio → %s sid=%s", _mask_phone(to_phone), message_sid)
        return SmsLog.objects.create(
            to_phone=to_phone, body=persisted_body,
            status=SmsLog.Status.SENT,
            provider=SmsLog.Provider.TWILIO,
            provider_message_id=message_sid,
            provider_status=provider_status,
            encoding=encoding,
            segment_count=actual_segments,
            **meta,
        )
    except Exception as e:
        masked = _mask_phone(to_phone)
        safe_error = str(e).replace(_format_to_e164(to_phone), masked).replace(str(to_phone), masked)
        logger.error("SMS send failed → %s : %s", masked, safe_error)
        return SmsLog.objects.create(
            to_phone=to_phone, body=persisted_body,
            status=SmsLog.Status.FAILED,
            provider=SmsLog.Provider.TWILIO,
            error_message=safe_error,
            encoding=encoding,
            segment_count=segment_count,
            **meta,
        )


# ── 文面テンプレート ──────────────────────────

def _payment_method_note(payment_method: str) -> str:
    """決済方法に応じたSMS末尾の一文（テンプレート未設定時の既定文言）"""
    if payment_method == Order.PaymentMethod.CASH:
        return "当日は現金でのお支払いをお願いいたします。"
    if payment_method == Order.PaymentMethod.CARD:
        return "当日はカード決済でのご案内となります（手数料10%が発生します）。"
    if payment_method == Order.PaymentMethod.PAYPAY:
        return "当日はPayPay決済でのご案内となります（手数料5%が発生します）。"
    return "支払い方法については当日スタッフよりご案内いたします。"


def _room_guidance(order: Order) -> str:
    """予約に確定したルームの顧客向け案内。未定時は住所等を出さない。"""
    if not order.room:
        return "ルーム: 調整中"

    room = order.room
    lines = [f"ルーム: {room.name}"]
    if room.address:
        lines.append(f"住所: {room.address}")
    if room.map_url:
        lines.append(f"地図: {room.map_url}")
    if room.sms_notice:
        lines.append(f"※{room.sms_notice}")
    return "\n".join(lines)


def build_template_context(order: Order) -> dict:
    """テンプレートの差し込み変数。SmsTemplate.PLACEHOLDERS と対応させること。"""
    start, end = _local_order_datetimes(order)
    subtotal_price = order.total_price + order.discount_amount
    option_names = "、".join(order.options.values_list("name", flat=True))
    return {
        "customer_name": order.customer.display_name or "",
        "date": f"{start:%Y-%m-%d}",
        "start_time": f"{start:%H:%M}",
        "end_time": f"{end:%H:%M}",
        "course_name": order.course_name or order.course.name,
        "cast_name": customer_facing_cast_name(order),
        "room_name": order.room.name if order.room else "",
        "room_address": order.room.address if order.room else "",
        "room_map_url": order.room.map_url if order.room else "",
        "room_notice": order.room.sms_notice if order.room else "",
        "room_guidance": _room_guidance(order),
        "payment_method": order.get_payment_method_display(),
        "discount_name": order.discount_name or "",
        "discount_amount": f"{order.discount_amount:,}",
        "nomination_type": order.nomination_fee_name or "",
        "nomination_price": f"{order.nomination_fee_price:,}",
        "course_price": f"{order.course_price:,}",
        "option_names": option_names,
        "option_price": f"{order.options_price:,}",
        "subtotal_price": f"{subtotal_price:,}",
        "total_price": f"{order.total_price:,}",
        "payment_url": order.store.card_payment_url,
    }


def render_template(body: str, context: dict) -> str:
    """{placeholder} を差し込む。未知の変数が入っていても送信を止めない。"""
    class _SafeDict(dict):
        def __missing__(self, key):
            return "{" + key + "}"

    try:
        return body.format_map(_SafeDict(context))
    except (ValueError, IndexError) as e:
        # 波括弧の対応が壊れている等。テンプレートをそのまま送るより既定文言に倒す。
        logger.warning("SMS template render failed: %s", e)
        return ""


def default_confirmation_preview(
    payment_method: str,
    template_type: str = SmsTemplate.TemplateType.RESERVATION_CONFIRMATION,
) -> str:
    """テンプレート未設定時に送信される既定文言（設定画面のプレビュー用）。"""
    if template_type == SmsTemplate.TemplateType.CARD_PAYMENT_REQUEST:
        return (
            "【Roomink】カード決済のご案内です。\n"
            "日時: {date} {start_time}〜{end_time}\n"
            "コース: {course_name}\n"
            "お支払い金額: {total_price}円\n"
            "決済はこちら: {payment_url}\n"
            "決済確認後にルーム情報をお送りします。"
        )
    if template_type == SmsTemplate.TemplateType.CARD_PAYMENT_CONFIRMED:
        return (
            "【Roomink】カード決済を確認しました。\n"
            "日時: {date} {start_time}〜{end_time}\n"
            "担当: {cast_name}\n"
            "{room_guidance}\n"
            "ありがとうございます。"
        )
    return (
        "【Roomink】ご予約が確定しました。\n"
        "日時: {date} {start_time}〜{end_time}\n"
        "コース: {course_name}\n"
        "担当: {cast_name}\n"
        "{room_guidance}\n"
        f"{_payment_method_note(payment_method)}\n"
        "ありがとうございます。"
    )


def _default_confirmation_body(order: Order) -> str:
    start, end = _local_order_datetimes(order)
    return (
        f"【Roomink】ご予約が確定しました。\n"
        f"日時: {start:%Y-%m-%d %H:%M}〜{end:%H:%M}\n"
        f"コース: {order.course.name}\n"
        f"担当: {customer_facing_cast_name(order)}\n"
        f"{_room_guidance(order)}\n"
        f"{_payment_method_note(order.payment_method)}\n"
        f"ありがとうございます。"
    )


def _build_template_body(order: Order, template_type: str) -> str:
    """指定種別のSMS本文。店舗テンプレートが無ければ種別ごとの既定文言を返す。"""
    tpl = (
        SmsTemplate.objects
        .filter(
            store=order.store,
            template_type=template_type,
            payment_method=order.payment_method or Order.PaymentMethod.UNSET,
            is_active=True,
        )
        .first()
    )
    if tpl and tpl.body.strip():
        rendered = render_template(tpl.body, build_template_context(order))
        if rendered.strip():
            return rendered
    if template_type == SmsTemplate.TemplateType.RESERVATION_CONFIRMATION:
        return _default_confirmation_body(order)
    return render_template(
        default_confirmation_preview(order.payment_method, template_type),
        build_template_context(order),
    )


def build_confirmation_body(order: Order) -> str:
    return _build_template_body(order, SmsTemplate.TemplateType.RESERVATION_CONFIRMATION)


def build_card_payment_request_body(order: Order) -> str:
    return _build_template_body(order, SmsTemplate.TemplateType.CARD_PAYMENT_REQUEST)


def build_card_payment_confirmed_body(order: Order) -> str:
    return _build_template_body(order, SmsTemplate.TemplateType.CARD_PAYMENT_CONFIRMED)


# ── high-level: 予約承認 ─────────────────────

def notify_web_booking_received(order: Order, created_by=None) -> SmsLog:
    """受付を知らせる。店舗確認前の金額・住所・決済リンクは送らない。"""
    notice = "予約を受け付けました。店舗で確認中のため未確定です。確認後にSMSでご案内します。"
    body = f"【{order.store.name}】{notice}"
    if sms_encoding_and_segments(body)[1] > 1:
        # Long store names (including supplementary Unicode) must not split the SMS.
        body = f"【Roomink】{notice}"
    return send_sms(
        to_phone=order.customer.phone,
        body=body,
        order=order,
        template_type=SmsLog.TemplateType.OTHER,
        created_by=created_by,
    )


def notify_order_confirmed(order: Order, created_by=None) -> SmsLog:
    """予約確定時に顧客へ通知"""
    if order.payment_method == Order.PaymentMethod.CARD:
        return notify_card_payment_requested(order, created_by=created_by)
    return _send_guest_reservation_sms(
        order,
        body_prefix="ご予約が確定しました。\n詳細はこちら",
        template_type=SmsLog.TemplateType.RESERVATION_CONFIRMATION,
        created_by=created_by,
    )


def _send_guest_reservation_sms(order, body_prefix, template_type, created_by=None):
    guest_url = build_order_guest_url(order)
    if not guest_url:
        logger.warning(
            "Reservation SMS not sent (link base URL missing) → %s",
            _mask_phone(order.customer.phone),
        )
        return SmsLog.objects.create(
            to_phone=order.customer.phone,
            body=f"{body_prefix}\n[予約リンク未設定]",
            status=SmsLog.Status.CONFIG_MISSING,
            provider=SmsLog.Provider.NONE,
            error_message="RESERVATION_LINK_BASE_URL_MISSING",
            **_log_meta(order, template_type, created_by),
        )
    body = f"{body_prefix}\n{guest_url}"
    return send_sms(
        to_phone=order.customer.phone,
        body=body,
        order=order,
        template_type=template_type,
        created_by=created_by,
        log_body=f"{body_prefix}\n[予約リンク]",
    )


def notify_customer_account(
    customer,
    order=None,
    created_by=None,
    force=False,
    base_body=None,
    template_type=SmsLog.TemplateType.RESERVATION_CONFIRMATION,
) -> SmsLog:
    """顧客の登録状態に応じ、初回設定URLまたはログインURLを予約案内へ付加する。"""
    from core.services.customer_invitation import issue_customer_invitation

    base_body = base_body or (
        build_confirmation_body(order) if order else "【Roomink】お客様アカウントのご案内です。"
    )
    frontend_url = settings.FRONTEND_URL
    if not frontend_url:
        logger.warning("Customer account SMS not sent (FRONTEND_URL missing) → %s", _mask_phone(customer.phone))
        return SmsLog.objects.create(
            to_phone=customer.phone,
            body="【Roomink】顧客案内（URL設定不足のため未送信）",
            status=SmsLog.Status.CONFIG_MISSING,
            provider=SmsLog.Provider.NONE,
            error_message="FRONTEND_URL_MISSING",
            **_log_meta(order, template_type, created_by),
        )

    invitation = None
    customer_base_url = f"{frontend_url}/s/{customer.store.slug}"
    if customer.user_id:
        next_path = f"/s/{customer.store.slug}/mypage/reservations/{order.id}" if order else f"/s/{customer.store.slug}/mypage"
        customer_url = f"{customer_base_url}/login?{urlencode({'next': next_path})}"
        guidance = "予約内容は次のURLから確認できます。"
    else:
        invitation, raw_token = issue_customer_invitation(
            customer,
            order=order,
            created_by=created_by,
            force=force,
        )
        if raw_token:
            customer_url = f"{customer_base_url}/activate?{urlencode({'token': raw_token})}"
            guidance = "次のURLから72時間以内にパスワードを設定してください。"
        else:
            customer_url = f"{customer_base_url}/signup"
            guidance = "すでに初回設定のご案内を送信済みです。案内が見つからない場合は店舗へお問い合わせください。"

    body = f"{base_body}\n{guidance}\n{customer_url}"
    safe_body = f"{base_body}\n{guidance}\n[顧客用リンク]"
    sms_log = send_sms(
        to_phone=customer.phone,
        body=body,
        order=order,
        template_type=template_type,
        created_by=created_by,
        log_body=safe_body,
    )
    if invitation and invitation.sms_log_id is None:
        invitation.sms_log = sms_log
        invitation.save(update_fields=["sms_log"])
    return sms_log


def notify_card_payment_requested(order: Order, created_by=None) -> SmsLog:
    """カード仮予約時に、ゲスト予約ページを含む1通目を送る。"""
    if not order.store.card_payment_url:
        logger.warning(
            "Card payment SMS not sent (payment URL missing) → %s",
            _mask_phone(order.customer.phone),
        )
        return SmsLog.objects.create(
            to_phone=order.customer.phone,
            body="【Roomink】カード決済URL未設定のため未送信",
            status=SmsLog.Status.CONFIG_MISSING,
            provider=SmsLog.Provider.NONE,
            error_message="CARD_PAYMENT_URL_MISSING",
            **_log_meta(order, SmsLog.TemplateType.CARD_PAYMENT_REQUEST, created_by),
        )
    return _send_guest_reservation_sms(
        order,
        body_prefix="仮予約を受け付けました。\nカード決済はこちら",
        template_type=SmsLog.TemplateType.CARD_PAYMENT_REQUEST,
        created_by=created_by,
    )


def notify_card_payment_confirmed(order: Order, created_by=None) -> SmsLog:
    """店舗の決済確認操作後に、本予約ページを含む2通目を送る。"""
    return _send_guest_reservation_sms(
        order,
        body_prefix="決済を確認しました。予約確定です。",
        template_type=SmsLog.TemplateType.CARD_PAYMENT_CONFIRMED,
        created_by=created_by,
    )


def notify_cast_order(order: Order, created_by=None):
    """予約確定時に、開始済み店舗の公式LINEから担当キャスト個人へ通知する。"""
    from core.services.line_notify import send_order_confirmation_push_once

    return send_order_confirmation_push_once(order.pk)


# ── high-level: 予約キャンセル ────────────────

def notify_order_cancelled(order: Order, created_by=None) -> SmsLog:
    """予約キャンセル時に顧客へ通知"""
    return _send_guest_reservation_sms(
        order,
        body_prefix="ご予約がキャンセルされました。\n詳細はこちら",
        template_type=SmsLog.TemplateType.RESERVATION_CANCELLED,
        created_by=created_by,
    )
