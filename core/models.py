import secrets
import string
import unicodedata
import uuid

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models, transaction
from django.utils import timezone

from .fields import EncryptedTextField


DAY_OFFSET_CHOICES = ((0, "当日"), (1, "翌日"))


def generate_line_link_code():
    """6桁の英数字連携コードを生成"""
    alphabet = string.ascii_uppercase + string.digits
    return "".join(secrets.choice(alphabet) for _ in range(6))


def generate_line_webhook_token():
    """Store 識別用 webhook パストークン (32文字 hex)"""
    return secrets.token_hex(16)


def generate_line_operations_link_code():
    """運営通知先をLINEから登録するための使い切りコードを生成。"""
    alphabet = string.ascii_uppercase + string.digits
    return "".join(secrets.choice(alphabet) for _ in range(8))


def generate_store_slug():
    """設定前でも衝突しない店舗URL識別子を生成する。"""
    return f"store-{uuid.uuid4().hex[:12]}"


def generate_order_guest_token():
    """予約ごとのゲストURLに使う推測困難な公開トークン。"""
    return secrets.token_urlsafe(16)


class LineRegistrationSession(models.Model):
    """Short-lived opt-in to code entry; no raw LINE identifier or message is retained."""

    identity_key = models.CharField(max_length=64, unique=True)
    expires_at = models.DateTimeField(db_index=True)
    failed_attempts = models.PositiveSmallIntegerField(default=0)


class OperationGroup(models.Model):
    """Internal contract boundary for safely managing multiple stores.

    This model never combines customer, billing, phone, SMS, or sales data.
    It only limits which stores a contract-side administrator may manage.
    """

    internal_label = models.CharField(max_length=120)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.internal_label


class Store(models.Model):
    room_handover_enabled = models.BooleanField(default=False, db_default=False, editable=False)
    deferred_settlement_from = models.DateField(
        null=True, blank=True,
        help_text="後日経理確認方式の開始営業日。未設定なら従来方式を継続。",
    )
    voice_receiver = models.CharField(
        max_length=12,
        choices=[("groundwire", "Groundwire"), ("work", "Roomink Work")],
        default="groundwire",
        db_default="groundwire",
    )
    class LineOperationsRecipientType(models.TextChoices):
        USER = "user", "個人トーク"
        GROUP = "group", "グループ"
        ROOM = "room", "複数人トーク"

    name = models.CharField(max_length=100)
    operation_group = models.ForeignKey(
        OperationGroup,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="stores",
        help_text="契約上の運営グループ。店舗利用者へ一覧表示しない。",
    )
    slug = models.SlugField(
        max_length=80,
        unique=True,
        default=generate_store_slug,
        help_text="顧客向けURLに使用する店舗識別子（例: rs-spa）",
    )
    timezone = models.CharField(max_length=40, default="Asia/Tokyo")
    business_day_boundary_hour = models.PositiveSmallIntegerField(
        default=5,
        validators=[MinValueValidator(0), MaxValueValidator(5)],
        help_text="この時刻から次の営業日として扱う（例: 5=29:00まで前営業日）",
    )
    shift_request_start_hour = models.PositiveSmallIntegerField(
        default=11,
        validators=[MinValueValidator(0), MaxValueValidator(23)],
        help_text="キャストがシフト申請で選択できる最も早い開始時刻",
    )
    line_add_friend_url = models.URLField(blank=True, default="")
    line_channel_secret = EncryptedTextField(blank=True, default="")
    line_channel_access_token = EncryptedTextField(blank=True, default="")
    # 旧版が読む line_is_enabled 列は移行0129のトリガーで個別OFF時に閉じる。
    line_is_enabled = models.BooleanField(default=False, db_column="line_connection_enabled")
    cast_line_enabled = models.BooleanField(default=True, db_default=True)

    @property
    def cast_line_active(self):
        return self.line_is_operational and self.cast_line_enabled
    line_setup_completed_at = models.DateTimeField(null=True, blank=True)
    line_started_at = models.DateTimeField(null=True, blank=True)
    line_morning_enabled = models.BooleanField(default=True)
    line_morning_time = models.TimeField(default="09:00")
    line_two_hours_enabled = models.BooleanField(default=True)
    line_fifteen_minutes_enabled = models.BooleanField(default=True)
    line_shift_end_alert_enabled = models.BooleanField(default=False)
    line_operations_recipient_id = models.CharField(max_length=64, blank=True, default="")
    line_operations_recipient_type = models.CharField(
        max_length=10,
        choices=LineOperationsRecipientType.choices,
        blank=True,
        default="",
    )
    line_operations_link_code = models.CharField(
        max_length=8,
        blank=True,
        default=generate_line_operations_link_code,
    )
    line_operations_linked_at = models.DateTimeField(null=True, blank=True)
    line_webhook_token = models.CharField(
        max_length=64, blank=True, default="", unique=True,
        help_text="webhook URL に埋め込む store 識別トークン",
    )

    @property
    def line_is_operational(self):
        """技術接続だけでなく、店舗が利用開始済みのときだけ True。"""
        return bool(
            self.line_is_enabled
            and self.line_setup_completed_at
            and self.line_started_at
        )
    # カード率は顧客への上乗せ率。現金・PayPay は店舗側手数料の参考値。
    cash_fee_rate = models.PositiveSmallIntegerField(default=0, help_text="現金決済手数料率（%・参考値）")
    paypay_fee_rate = models.PositiveSmallIntegerField(default=5, help_text="PayPay決済手数料率（%・参考値）")
    card_fee_rate = models.PositiveSmallIntegerField(default=10, help_text="カード決済時の顧客上乗せ率（%）")
    nomination_fullback_enabled = models.BooleanField(
        default=False, db_default=False,
        help_text="指名料を種類に関わらず全額キャストへバックする",
    )
    card_payment_url = models.URLField(
        max_length=500,
        blank=True,
        default="",
        help_text="カード予約時に送る店舗別の共通決済URL",
    )
    sms_billing_exempt = models.BooleanField(
        default=False,
        help_text="検証店舗など、SMS利用量は計測するが月額課金の対象外とする店舗",
    )
    public_booking_notice = models.TextField(
        blank=True,
        default="",
        help_text="店舗別のWeb予約画面へ表示する注意事項",
    )
    reservation_confirmation_notice = models.TextField(
        blank=True,
        default="",
        help_text="予約確定後のお客様向け予約確認URLに表示する注意事項",
    )
    public_booking_notification_email = models.EmailField(
        blank=True,
        default="",
        help_text="Web予約成立時の店舗向け通知先メールアドレス",
    )
    guest_contact_phone = models.CharField(
        max_length=32,
        blank=True,
        default="",
        help_text="予約確認ページへ表示するお客様向け問い合わせ電話番号",
    )
    guest_contact_phone_memo = models.CharField(
        max_length=500,
        blank=True,
        default="",
        help_text="問い合わせ電話番号の差し替え予定など、店舗内だけで確認するメモ",
    )
    sip_username = models.CharField(
        max_length=64,
        blank=True,
        default="",
        help_text="受付アプリがTwilio SIPへ登録するときの店舗別ユーザー名",
    )
    sip_password = EncryptedTextField(
        blank=True,
        default="",
        help_text="受付アプリ用SIPパスワード（API応答には含めない）",
    )
    sip_domain = models.CharField(
        max_length=255,
        blank=True,
        default="",
        help_text="Twilio SIP Domain（例: store.sip.twilio.com）",
    )

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        if not self.line_webhook_token:
            self.line_webhook_token = generate_line_webhook_token()
        super().save(*args, **kwargs)
        # Stores created by the internal contract process begin in an isolated
        # group. Joining a second store remains an audited Roomink operation.
        if self.operation_group_id is None:
            group = OperationGroup.objects.create(
                internal_label=f"契約グループ {self.pk}",
            )
            type(self).objects.filter(
                pk=self.pk,
                operation_group__isnull=True,
            ).update(operation_group=group)
            self.operation_group_id = group.pk

    @classmethod
    def resolve_slug(cls, slug):
        """現在または過去のslugから店舗を解決する。"""
        value = (slug or "").strip().lower()
        if not value:
            return None
        return (
            cls.objects.filter(slug=value).first()
            or cls.objects.filter(slug_aliases__slug=value).first()
        )


class StoreSlugAlias(models.Model):
    store = models.ForeignKey(
        Store,
        on_delete=models.CASCADE,
        related_name="slug_aliases",
    )
    slug = models.SlugField(max_length=80, unique=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.slug} -> {self.store.slug}"


def normalize_area_name(value):
    """Stable comparison key for a store's area master names."""
    return unicodedata.normalize("NFKC", value or "").strip().casefold()


class Area(models.Model):
    """A store-owned area label used by rooms, casts and shift allocation."""

    store = models.ForeignKey(Store, on_delete=models.CASCADE, related_name="areas")
    name = models.CharField(max_length=50)
    normalized_name = models.CharField(max_length=100, editable=False)
    is_active = models.BooleanField(default=True)
    sort_order = models.PositiveSmallIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("store", "normalized_name"),
                name="core_area_store_normalized_name_unique",
            ),
        ]
        ordering = ("sort_order", "name", "id")

    def clean(self):
        self.name = (self.name or "").strip()
        self.normalized_name = normalize_area_name(self.name)
        if not self.normalized_name:
            raise ValidationError({"name": "エリア名を入力してください。"})

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)

    def __str__(self):
        return self.name


class Room(models.Model):
    store = models.ForeignKey(Store, on_delete=models.CASCADE, related_name="rooms")
    name = models.CharField(max_length=50)
    address = models.CharField(
        max_length=255,
        blank=True,
        default="",
        help_text="予約確定後に顧客マイページへ表示する住所",
    )
    map_url = models.URLField(
        max_length=500,
        blank=True,
        default="",
        help_text="予約確認SMSへ掲載する地図URL",
    )
    sms_notice = models.TextField(
        blank=True,
        default="",
        help_text="予約確認SMSへ掲載するルーム固有の注意事項",
    )
    sort_order = models.PositiveSmallIntegerField(default=0)
    background_color = models.CharField(max_length=7, blank=True, default="", help_text="HEX形式 例: #fde2e4")
    area = models.ForeignKey(
        Area,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="rooms",
        help_text="店舗のエリアマスタから選択する。",
    )
    area_name = models.CharField(
        max_length=50, blank=True, default="",
        help_text="エリアタグ（例: 新宿・池袋・渋谷・五反田）。空欄可＝未設定扱い。",
    )

    class Meta:
        unique_together = ("store", "name")
        ordering = ("sort_order",)

    def __str__(self):
        return self.name


class CastLoginInvitation(models.Model):
    """Readable only through the manager action, removed on login or password change."""
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    store = models.ForeignKey(Store, on_delete=models.CASCADE)
    secret = EncryptedTextField()


class Cast(models.Model):
    is_booking_queue = models.BooleanField(default=False, db_default=False, help_text="担当未定のフリー受付用。実在の担当者ではありません。")
    store = models.ForeignKey(Store, on_delete=models.CASCADE, related_name="casts")
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        null=True, blank=True,
        on_delete=models.SET_NULL,
        related_name="cast_profile",
    )
    name = models.CharField(max_length=50)
    avatar_url = models.URLField(blank=True, default="")
    age = models.PositiveSmallIntegerField(null=True, blank=True, help_text="年齢")
    hp_url = models.URLField(blank=True, default="", help_text="HPのURL")
    staff_memo = models.TextField(blank=True, default="", help_text="運営専用メモ（manager/staffのみ閲覧可）")
    introduction = models.TextField(blank=True, default="", help_text="店側紹介用コメント（お客様マイページ表示用）")
    interval_minutes = models.PositiveSmallIntegerField(default=15, help_text="イ��ターバル時間（分）")
    course_back_rate = models.PositiveSmallIntegerField(default=0, help_text="コースバック率（%）")
    option_fullback_enabled = models.BooleanField(default=False, help_text="オプション全額バック")
    option_back_rate = models.PositiveSmallIntegerField(
        default=0,
        validators=[MinValueValidator(0), MaxValueValidator(100)],
        help_text="オプションバック率（%）",
    )
    preferred_area_1 = models.CharField(max_length=50, blank=True, default="", help_text="希望エリア 第1希望")
    preferred_area_2 = models.CharField(max_length=50, blank=True, default="", help_text="希望エリア 第2希望")
    preferred_area_3 = models.CharField(max_length=50, blank=True, default="", help_text="希望エリア 第3希望")
    preferred_area_4 = models.CharField(max_length=50, blank=True, default="", help_text="希望エリア 第4希望")
    preferred_area_5 = models.CharField(max_length=50, blank=True, default="", help_text="希望エリア 第5希望")
    line_user_id = models.CharField(max_length=64, null=True, blank=True, unique=True)
    line_link_code = models.CharField(
        max_length=8, null=True, blank=True, unique=True,
        default=generate_line_link_code,
    )
    line_linked_at = models.DateTimeField(null=True, blank=True)

    def save(self, *args, **kwargs):
        # 「フリー」 is the existing intake lane even if a legacy login is linked.
        # Keep this classification when the lane is later renamed.
        if self.name.strip() == "フリー" and not self.is_booking_queue:
            self.is_booking_queue = True
            if kwargs.get("update_fields") is not None:
                kwargs["update_fields"] = set(kwargs["update_fields"]) | {"is_booking_queue"}
        return super().save(*args, **kwargs)

    def __str__(self):
        return self.name


class CastLoginGuard(models.Model):
    """Once credentials have been retired, never trust an unversioned reset."""
    cast = models.OneToOneField(Cast, primary_key=True, on_delete=models.CASCADE)


class CastAreaPreference(models.Model):
    cast = models.ForeignKey(Cast, on_delete=models.CASCADE, related_name="area_preferences")
    area = models.ForeignKey(Area, on_delete=models.PROTECT, related_name="cast_preferences")
    rank = models.PositiveSmallIntegerField()

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("cast", "rank"), name="core_cast_area_preference_rank_unique"),
            models.UniqueConstraint(fields=("cast", "area"), name="core_cast_area_preference_area_unique"),
        ]
        ordering = ("rank", "id")

    def clean(self):
        if self.rank not in range(1, 6):
            raise ValidationError({"rank": "希望順位は1〜5で指定してください。"})
        if self.area_id and self.cast_id and self.area.store_id != self.cast.store_id:
            raise ValidationError({"area": "キャストと同じ店舗のエリアを指定してください。"})

    def __str__(self):
        return f"{self.cast} / {self.rank}: {self.area}"


class Customer(models.Model):
    class Flag(models.TextChoices):
        NONE = "NONE", "なし"
        BAN = "BAN", "出禁"
        ATTENTION = "ATTENTION", "要注意"

    class BanType(models.TextChoices):
        NONE = "NONE", "なし"
        STORE_BAN = "STORE_BAN", "店出禁"
        CAST_NG = "CAST_NG", "個別セラピNG"

    store = models.ForeignKey(Store, on_delete=models.CASCADE, related_name="customers")
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True, blank=True,
        on_delete=models.SET_NULL,
        related_name="customer_profiles",
    )
    phone = models.CharField(max_length=20)
    display_name = models.CharField(max_length=50, blank=True, default="")
    email = models.EmailField(blank=True, default="")
    flag = models.CharField(max_length=12, choices=Flag.choices, default=Flag.NONE)
    ban_type = models.CharField(
        max_length=12, choices=BanType.choices, default=BanType.NONE,
        help_text="出禁種別（flag=BAN 時に参照）",
    )
    online_booking_ng = models.BooleanField(
        default=False,
        help_text="ネット予約NG。現段階では受付画面の注意表示に使用する。",
    )
    ng_casts = models.ManyToManyField(
        Cast,
        blank=True,
        related_name="ng_customers",
        help_text="個別セラピストNGの対象。flag=BAN / ban_type=CAST_NG 時に参照する。",
    )
    memo = models.TextField(blank=True, default="")
    attention_memo = models.TextField(blank=True, default="", help_text="要注意メモ（運営専用・メモの先頭に表示）")
    staff_memo = models.TextField(blank=True, default="", help_text="運営専用メモ（manager/staffのみ閲覧可）")
    legacy_usage_history = models.TextField(
        blank=True,
        default="",
        help_text="旧システムから移行した利用履歴（参照用・売上集計対象外）",
    )

    class Meta:
        unique_together = ("store", "phone")

    def __str__(self):
        return self.display_name or self.phone


class CastCustomerMemo(models.Model):
    cast = models.ForeignKey(Cast, on_delete=models.CASCADE, related_name="customer_memos")
    customer = models.ForeignKey(Customer, on_delete=models.CASCADE, related_name="cast_memos")
    memo = models.TextField(blank=True, default="")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("cast", "customer"),
                name="core_cast_customer_memo_unique",
            ),
        ]

    def __str__(self):
        return f"{self.cast} / {self.customer}"


class ShiftAssignment(models.Model):
    acknowledged_shift_end = models.DateTimeField(null=True, editable=False)
    store = models.ForeignKey(Store, on_delete=models.CASCADE, related_name="shift_assignments")
    date = models.DateField()
    cast = models.ForeignKey(Cast, on_delete=models.CASCADE, related_name="shift_assignments")
    room = models.ForeignKey(
        Room,
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="shift_assignments",
        help_text="未定のまま登録し、必要になった時点で割り当てる",
    )
    requested_area = models.ForeignKey(
        Area,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="shift_assignments",
        help_text="運営が指定した割当希望エリア。空欄はキャスト希望順で判定する。",
    )
    start_time = models.TimeField()
    start_day_offset = models.PositiveSmallIntegerField(
        choices=DAY_OFFSET_CHOICES,
        default=0,
        help_text="開始時刻がシフト日の翌日に属する場合は1",
    )
    end_time = models.TimeField()
    end_day_offset = models.PositiveSmallIntegerField(
        choices=DAY_OFFSET_CHOICES,
        default=0,
        help_text="終了時刻がシフト日の翌日に属する場合は1",
    )
    clocked_in_at = models.DateTimeField(null=True, blank=True)
    clocked_out_at = models.DateTimeField(null=True, blank=True)
    daily_memo = models.TextField(blank=True, default="", help_text="その日だけのメモ")
    is_absent = models.BooleanField(default=False, help_text="当欠フラグ")
    evaluate_absence = models.BooleanField(default=False, db_default=False)
    confirmed_at = models.DateTimeField(
        null=True, blank=True,
        help_text="キャストによる出勤確認（事前）日時。Phase 3-B-1。clocked_in_at（実打刻）とは別概念。",
    )
    display_order = models.PositiveSmallIntegerField(
        default=0,
        help_text="タイムライン（キャスト別表示）の並び順。0=未設定で既存順（名前順）。シフト時間・部屋には影響しない。",
    )

    class Meta:
        unique_together = ("store", "date", "cast", "start_time", "end_time")
        indexes = [
            models.Index(fields=["store", "date"]),
        ]

    def __str__(self):
        return f"{self.cast} {self.date} {self.start_time}-{self.end_time}"


class ShiftAttendanceEvent(models.Model):
    """打刻と訂正の履歴。現在値と元の操作時刻を分け、給与計算には接続しない。"""
    shift = models.ForeignKey(ShiftAssignment, on_delete=models.PROTECT, related_name="attendance_events")
    action = models.CharField(max_length=20)
    before = models.JSONField(default=dict)
    after = models.JSONField(default=dict)
    reason = models.CharField(max_length=500, blank=True)
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    recorded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-id"]


class CastUnavailableTime(models.Model):
    class Type(models.TextChoices):
        BREAK = "BREAK", "休憩"
        LATE = "LATE", "遅刻"
        EARLY_LEAVE = "EARLY_LEAVE", "早退"
        OUT = "OUT", "中抜け"
        CHANGEOVER = "CHANGEOVER", "入れ替え"
        STORE = "STORE", "店舗都合"
        OTHER = "OTHER", "その他"

    store = models.ForeignKey(
        Store,
        on_delete=models.CASCADE,
        related_name="cast_unavailable_times",
    )
    cast = models.ForeignKey(
        Cast,
        on_delete=models.CASCADE,
        related_name="unavailable_times",
    )
    start_at = models.DateTimeField()
    end_at = models.DateTimeField()
    type = models.CharField(max_length=12, choices=Type.choices)
    # NULL = 評価対象外。0 は遅刻のみ記録し、時間単位の減点なし。
    evaluation_hours = models.PositiveSmallIntegerField(null=True, blank=True)
    memo = models.TextField(blank=True, default="")
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="created_cast_unavailable_times",
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="updated_cast_unavailable_times",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [
            models.Index(fields=["store", "cast", "start_at"]),
            models.Index(fields=["store", "start_at", "end_at"]),
        ]
        ordering = ["start_at", "id"]

    def __str__(self):
        return f"{self.cast} {self.get_type_display()} {self.start_at}-{self.end_at}"


class ShiftRequest(models.Model):
    class Status(models.TextChoices):
        REQUESTED = "REQUESTED", "申請中"
        APPROVED = "APPROVED", "承認済"
        REJECTED = "REJECTED", "却下"
        CANCELLED = "CANCELLED", "取消"

    store = models.ForeignKey(Store, on_delete=models.CASCADE, related_name="shift_requests")
    cast = models.ForeignKey(Cast, on_delete=models.CASCADE, related_name="shift_requests")
    date = models.DateField()
    start_time = models.TimeField()
    start_day_offset = models.PositiveSmallIntegerField(choices=DAY_OFFSET_CHOICES, default=0)
    end_time = models.TimeField()
    end_day_offset = models.PositiveSmallIntegerField(
        choices=DAY_OFFSET_CHOICES,
        default=0,
        help_text="終了時刻が申請日の翌日に属する場合は1",
    )
    desired_room = models.ForeignKey(Room, null=True, blank=True, on_delete=models.SET_NULL, related_name="shift_requests")
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.REQUESTED)
    memo = models.TextField(blank=True, default="")
    admin_memo = models.TextField(blank=True, default="")
    approved_date = models.DateField(null=True, blank=True)
    approved_start_time = models.TimeField(null=True, blank=True)
    approved_start_day_offset = models.PositiveSmallIntegerField(choices=DAY_OFFSET_CHOICES, default=0)
    approved_end_time = models.TimeField(null=True, blank=True)
    approved_end_day_offset = models.PositiveSmallIntegerField(
        choices=DAY_OFFSET_CHOICES,
        default=0,
        help_text="承認終了時刻が承認日の翌日に属する場合は1",
    )
    approved_room = models.ForeignKey(
        Room, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="approved_shift_requests",
    )
    decided_at = models.DateTimeField(null=True, blank=True)
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="decided_shift_requests",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [
            models.Index(fields=["store", "date", "status"]),
        ]

    def __str__(self):
        return f"ShiftRequest#{self.pk} {self.cast} {self.date} {self.start_time}-{self.end_time} ({self.status})"


class Course(models.Model):
    store = models.ForeignKey(Store, on_delete=models.CASCADE, related_name="courses")
    name = models.CharField(max_length=50)
    duration = models.PositiveIntegerField(help_text="分")
    price = models.PositiveIntegerField()
    target_casts = models.ManyToManyField(
        "Cast", blank=True, related_name="available_courses",
        help_text="表示対象キャスト（空なら全員に表示）",
    )
    # Null retains legacy allow-list semantics. An empty exclusion list means everyone.
    excluded_cast_ids = models.JSONField(null=True, blank=True, default=None)

    def cast_policy(self):
        if self.excluded_cast_ids is not None:
            return True, set(self.excluded_cast_ids)
        return False, {cast.pk for cast in self.target_casts.all()}

    def allows_cast(self, cast_id):
        excludes, ids = self.cast_policy()
        return cast_id not in ids if excludes else not ids or cast_id in ids

    def booking_cast_fields(self):
        excludes, ids = self.cast_policy()
        return {
            "target_cast_ids": [] if excludes else sorted(ids),
            "excluded_cast_ids": sorted(ids) if excludes else None,
        }

    def __str__(self):
        return self.name


class Option(models.Model):
    store = models.ForeignKey(Store, on_delete=models.CASCADE, related_name="options")
    name = models.CharField(max_length=50)
    price = models.PositiveIntegerField()

    def __str__(self):
        return self.name


class Extension(models.Model):
    store = models.ForeignKey(Store, on_delete=models.CASCADE, related_name="extensions")
    name = models.CharField(max_length=50)
    duration = models.PositiveIntegerField(help_text="分")
    price = models.PositiveIntegerField()
    sort_order = models.PositiveSmallIntegerField(default=0)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ("sort_order", "id")

    def __str__(self):
        return self.name


class NominationFee(models.Model):
    store = models.ForeignKey(Store, on_delete=models.CASCADE, related_name="nomination_fees")
    name = models.CharField(max_length=50)
    price = models.PositiveIntegerField()
    sort_order = models.PositiveSmallIntegerField(default=0)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ("sort_order", "id")

    def __str__(self):
        return self.name


class Discount(models.Model):
    class DiscountType(models.TextChoices):
        FIXED = "fixed", "固定額"
        PERCENT = "percent", "パーセント"

    store = models.ForeignKey(Store, on_delete=models.CASCADE, related_name="discounts")
    name = models.CharField(max_length=50)
    discount_type = models.CharField(max_length=10, choices=DiscountType.choices, default=DiscountType.FIXED)
    value = models.PositiveIntegerField()
    sort_order = models.PositiveSmallIntegerField(default=0)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ("sort_order", "id")

    def __str__(self):
        return self.name


class Medium(models.Model):
    store = models.ForeignKey(Store, on_delete=models.CASCADE, related_name="media")
    name = models.CharField(max_length=50)
    sort_order = models.PositiveSmallIntegerField(default=0)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ("sort_order", "id")

    def __str__(self):
        return self.name


class Order(models.Model):
    is_free_pending = models.BooleanField(default=False, db_default=False, help_text="フリー受付・担当選択待ち")
    reception_staff = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name="received_orders",
    )
    reception_staff_name = models.CharField(max_length=320, blank=True, default="")

    class Status(models.TextChoices):
        REQUESTED = "REQUESTED", "リクエスト"
        CONFIRMED = "CONFIRMED", "確定"
        IN_PROGRESS = "IN_PROGRESS", "施術中"
        PENDING_FINALIZE = "PENDING_FINALIZE", "会計待ち"
        DONE = "DONE", "完了"
        CANCELLED = "CANCELLED", "キャンセル"

    class PaymentMethod(models.TextChoices):
        UNSET = "UNSET", "未設定"
        CARD = "CARD", "カード"
        CASH = "CASH", "現金"
        PAYPAY = "PAYPAY", "PayPay"

    class TimelineStatus(models.TextChoices):
        AUTO = "AUTO", "自動表示"
        SMS_SENT = "SMS_SENT", "SMS送信済み"
        SMS_CONFIRMED = "SMS_CONFIRMED", "SMS確認済み"
        CARD_PAID = "CARD_PAID", "カード決済済み"

    ACTIVE_STATUSES = (
        Status.REQUESTED,
        Status.CONFIRMED,
        Status.IN_PROGRESS,
        Status.PENDING_FINALIZE,
    )

    store = models.ForeignKey(Store, on_delete=models.CASCADE, related_name="orders")
    cast = models.ForeignKey(Cast, on_delete=models.PROTECT, related_name="orders")
    room = models.ForeignKey(
        Room,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="orders",
        help_text="シフト外予約では未定のまま保存し、シフト登録時に割り当てる",
    )
    customer = models.ForeignKey(Customer, on_delete=models.PROTECT, related_name="orders")
    sales_area = models.ForeignKey(
        Area, null=True, blank=True, editable=False, on_delete=models.PROTECT,
        related_name="sales_orders", help_text="会計完了時のルームのエリア。過去分を現在の設定から推測しない。",
    )
    sales_area_recorded_at = models.DateTimeField(null=True, blank=True, editable=False)
    service_recipient_name = models.CharField(
        max_length=50,
        blank=True,
        default="",
        help_text="実際の利用者名。空欄は連絡者本人として扱う",
    )
    service_recipient_customer = models.ForeignKey(
        Customer,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="service_recipient_orders",
        help_text="管理者が確認して紐付けた実利用者の顧客レコード",
    )
    course = models.ForeignKey(Course, on_delete=models.PROTECT, related_name="orders")
    options = models.ManyToManyField("Option", through="OrderOption", blank=True)
    extension = models.ForeignKey(
        "Extension", null=True, blank=True, on_delete=models.SET_NULL, related_name="orders",
    )
    nomination_fee = models.ForeignKey(
        "NominationFee", null=True, blank=True, on_delete=models.SET_NULL, related_name="orders",
    )
    discount = models.ForeignKey(
        "Discount", null=True, blank=True, on_delete=models.SET_NULL, related_name="orders",
    )
    medium = models.ForeignKey(
        "Medium", null=True, blank=True, on_delete=models.SET_NULL, related_name="orders",
    )
    course_name = models.CharField(max_length=50, default="")
    course_price = models.PositiveIntegerField(default=0)
    options_price = models.PositiveIntegerField(default=0)
    extension_name = models.CharField(max_length=50, default="")
    extension_duration = models.PositiveIntegerField(default=0)
    extension_price = models.PositiveIntegerField(default=0)
    nomination_fee_name = models.CharField(max_length=50, default="")
    nomination_fee_price = models.PositiveIntegerField(default=0)
    discount_name = models.CharField(max_length=50, default="")
    discount_type_snapshot = models.CharField(max_length=10, default="")
    discount_value_snapshot = models.PositiveIntegerField(default=0)
    discount_amount = models.PositiveIntegerField(default=0)
    medium_name = models.CharField(max_length=50, default="")
    total_price = models.PositiveIntegerField(default=0)
    start = models.DateTimeField()
    end = models.DateTimeField()
    status = models.CharField(
        max_length=20, choices=Status.choices, default=Status.REQUESTED,
    )
    timeline_status = models.CharField(
        max_length=20,
        choices=TimelineStatus.choices,
        default=TimelineStatus.AUTO,
        help_text="予約タイムライン上の手動表示区分。予約状態そのものには影響しない。",
    )
    payment_method = models.CharField(
        max_length=10, choices=PaymentMethod.choices, default=PaymentMethod.UNSET,
    )
    card_include_options = models.BooleanField(
        default=False,
        help_text="カード決済額にオプション代を含めるか（Falseの場合はオプション代を現金で受領）",
    )
    card_payment_confirmed_at = models.DateTimeField(null=True, blank=True)
    card_payment_confirmed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="confirmed_card_payment_orders",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="created_orders",
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="updated_orders",
    )
    cancelled_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="cancelled_orders",
    )
    memo = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [
            models.Index(fields=["store", "cast", "start"]),
            models.Index(fields=["store", "room", "start"]),
            models.Index(fields=["store", "is_free_pending", "status", "start"], name="order_free_queue_idx"),
        ]
        constraints = [models.CheckConstraint(
            condition=models.Q(is_free_pending=False) | models.Q(
                status__in=['REQUESTED', 'CANCELLED'], room__isnull=True, nomination_fee_price=0,
            ), name='free_queue_pending_state',
        )]

    def clean(self):
        """店舗をまたぐ参照を永続化しない。

        ``ForeignKey`` 単体では、別店舗のIDを指定してもDBは拒否しない。
        API以外（admin、management command、shell）からの作成も含め、売上の
        店舗帰属を壊さないための最後の防波堤にする。
        """
        if not self.store_id:
            return

        related = (
            ("cast", Cast),
            ("room", Room),
            ("sales_area", Area),
            ("customer", Customer),
            ("service_recipient_customer", Customer),
            ("course", Course),
            ("extension", Extension),
            ("nomination_fee", NominationFee),
            ("discount", Discount),
            ("medium", Medium),
        )
        errors = {}
        for field_name, model in related:
            related_id = getattr(self, f"{field_name}_id")
            if related_id and not model.objects.filter(
                pk=related_id,
                store_id=self.store_id,
            ).exists():
                errors[field_name] = "別店舗のデータは予約に紐付けられません。"
        if errors:
            raise ValidationError(errors)

        if self.is_free_pending and (
            not self.cast.is_booking_queue or self.room_id is not None
            or self.status not in (self.Status.REQUESTED, self.Status.CANCELLED)
            or self.nomination_fee_price != 0
        ):
            raise ValidationError("フリー受付は担当選択待ち・指名料0円で保存してください。")

    def save(self, *args, **kwargs):
        # Model.save() は通常 clean() を呼ばないため、店舗境界だけを全書込み経路で検査する。
        # full_clean() まで呼ぶと、既存の段階保存フローまで無関係に拒否してしまう。
        from .services.room_cash import record_cash_source_change
        with transaction.atomic():
            Store.objects.select_for_update().get(pk=self.store_id)
            before = type(self).objects.filter(pk=self.pk).first() if self.pk else None
            self.clean()
            # All booking writes already share the store lock. A named booking or
            # a staff assignment must not consume capacity promised to free requests.
            capacity_fields = {"cast", "cast_id", "start", "end", "course", "course_id", "status", "is_free_pending"}
            changed_fields = kwargs.get("update_fields")
            check_capacity = before is None or changed_fields is None or bool(capacity_fields.intersection(changed_fields))
            if check_capacity and self.status in self.ACTIVE_STATUSES and (
                self.is_free_pending or type(self).objects.filter(
                    store_id=self.store_id, is_free_pending=True, status=self.Status.REQUESTED,
                ).exclude(pk=self.pk).exists()
            ):
                from .services.free_booking_capacity import pending_capacity_available
                if not pending_capacity_available(
                    self.store, start=self.start, end=self.end, course=self.course,
                    customer=self.customer, cast=None if self.is_free_pending else self.cast,
                    exclude_order_id=self.pk,
                    online=self.is_free_pending and self.created_by_id is None,
                ):
                    from rest_framework.exceptions import ValidationError as APIValidationError
                    raise APIValidationError("フリー受付を含めると対応できる空き枠がありません。")
            # Partial saves must use the room/status actually being persisted, not
            # unrelated in-memory changes. Lock the room against concurrent moves.
            fields = kwargs.get("update_fields")
            target_status = self.status if before is None or fields is None or "status" in fields else before.status
            target_room_id = self.room_id if before is None or fields is None or "room" in fields or "room_id" in fields else before.room_id
            if target_room_id and target_status in self.ACTIVE_STATUSES and self.store.room_handover_enabled:
                from .services.handover import protect
                window = tuple(getattr(self if not before or fields is None or key in fields
                                       or (key == 'cast_id' and 'cast' in fields) else before, key)
                               for key in ('cast_id', 'start', 'end'))
                if (not before or before.room_id != target_room_id or before.status == self.Status.CANCELLED
                        or window != (before.cast_id, before.start, before.end)):
                    protect(self.store, target_room_id, *window, exclude=self.pk)
            capture_area = target_status == self.Status.DONE and (
                before is None or before.status != self.Status.DONE or before.room_id != target_room_id
            )
            if capture_area:
                room = Room.objects.select_for_update().get(pk=target_room_id, store_id=self.store_id) if target_room_id else None
                self.sales_area_id = room.area_id if room else None
                self.sales_area_recorded_at = timezone.now()
            elif before is not None:
                self.sales_area_id = before.sales_area_id
                self.sales_area_recorded_at = before.sales_area_recorded_at
            if fields is not None and capture_area:
                kwargs["update_fields"] = set(fields) | {"sales_area", "sales_area_recorded_at"}
            result = super().save(*args, **kwargs)
            persisted = type(self).objects.get(pk=self.pk)
            if capture_area:
                OrderSalesAreaLog.objects.create(
                    store_id=self.store_id, order=self, acted_by_id=persisted.updated_by_id or persisted.created_by_id,
                    before={"room_id": before.room_id if before else None, "sales_area_id": before.sales_area_id if before else None},
                    after={"room_id": persisted.room_id, "sales_area_id": persisted.sales_area_id},
                )
            record_cash_source_change(before, persisted, actor_id=getattr(self, "_cash_recorded_by_id", None) or self.updated_by_id)
            return result

    def __str__(self):
        return f"Order#{self.pk} {self.cast} {self.start:%m/%d %H:%M}"


class CustomerAccountInvitation(models.Model):
    customer = models.ForeignKey(
        Customer,
        on_delete=models.CASCADE,
        related_name="account_invitations",
    )
    order = models.ForeignKey(
        Order,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="customer_account_invitations",
    )
    token_hash = models.CharField(max_length=64, unique=True)
    expires_at = models.DateTimeField()
    used_at = models.DateTimeField(null=True, blank=True)
    invalidated_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="created_customer_account_invitations",
    )
    sms_log = models.ForeignKey(
        "SmsLog",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="customer_account_invitations",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [
            models.Index(fields=["customer", "-created_at"]),
        ]

    def __str__(self):
        return f"CustomerAccountInvitation#{self.pk} customer={self.customer_id}"


class OrderGuestAccess(models.Model):
    """アカウント登録なしで予約詳細を確認するための予約単位アクセス。"""

    order = models.OneToOneField(
        Order,
        on_delete=models.CASCADE,
        related_name="guest_access",
    )
    token = models.CharField(
        max_length=32,
        unique=True,
        default=generate_order_guest_token,
        editable=False,
    )
    expires_at = models.DateTimeField(db_index=True)
    invalidated_at = models.DateTimeField(null=True, blank=True)
    first_opened_at = models.DateTimeField(null=True, blank=True)
    last_opened_at = models.DateTimeField(null=True, blank=True)
    open_count = models.PositiveIntegerField(default=0)
    last_seen_state = models.CharField(max_length=32, blank=True, default="")
    last_seen_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [
            models.Index(fields=["expires_at", "invalidated_at"]),
        ]

    def __str__(self):
        return f"OrderGuestAccess#{self.pk} order={self.order_id}"


class PublicBookingVerification(models.Model):
    """公開Web予約のSMS本人確認。予約・顧客は確認完了後にだけ作成する。"""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    store = models.ForeignKey(
        Store,
        on_delete=models.CASCADE,
        related_name="public_booking_verifications",
    )
    phone = models.CharField(max_length=20)
    display_name = models.CharField(max_length=50)
    booking_payload = models.JSONField()
    code_hash = models.CharField(max_length=255)
    failed_attempts = models.PositiveSmallIntegerField(default=0)
    expires_at = models.DateTimeField()
    consumed_at = models.DateTimeField(null=True, blank=True)
    sms_log = models.ForeignKey(
        "SmsLog",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="public_booking_verifications",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [
            models.Index(
                fields=["phone", "-created_at"],
                name="core_publi_phone_eb42af_idx",
            ),
            models.Index(
                fields=["expires_at"],
                name="core_publi_expires_c8e502_idx",
            ),
        ]

    def __str__(self):
        return f"PublicBookingVerification#{self.pk} store={self.store_id}"


class OrderOption(models.Model):
    order = models.ForeignKey(Order, on_delete=models.CASCADE)
    option = models.ForeignKey(Option, on_delete=models.PROTECT)

    class Meta:
        unique_together = ("order", "option")

    def clean(self):
        if self.order_id and self.option_id and self.order.store_id != self.option.store_id:
            raise ValidationError({"option": "別店舗のオプションは予約に紐付けられません。"})

    def save(self, *args, **kwargs):
        self.clean()
        return super().save(*args, **kwargs)


class CastAck(models.Model):
    order = models.OneToOneField(Order, on_delete=models.CASCADE, related_name="cast_ack")
    acked_at = models.DateTimeField(null=True, blank=True)
    token = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)

    def __str__(self):
        status = "ACK" if self.acked_at else "PENDING"
        return f"CastAck#{self.pk} {status}"


class StorePhoneNumber(models.Model):
    store = models.ForeignKey(Store, on_delete=models.CASCADE, related_name="phone_numbers")
    phone = models.CharField(max_length=20, unique=True)
    source_phone = models.CharField(max_length=20, blank=True, default="")
    label = models.CharField(max_length=50, blank=True, default="")
    memo = models.TextField(blank=True, default="")
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True, null=True)
    updated_at = models.DateTimeField(auto_now=True, null=True)

    def __str__(self):
        return f"{self.store.name} - {self.phone}"


class SipReceptionDevice(models.Model):
    store = models.ForeignKey(
        Store,
        on_delete=models.CASCADE,
        related_name="sip_reception_devices",
    )
    label = models.CharField(max_length=80)
    sip_username = models.CharField(max_length=64, unique=True)
    provisioning_password = EncryptedTextField(
        blank=True,
        default="",
        help_text="Groundwire初期設定用。使い切り画面表示後に消去する。",
    )
    twilio_credential_sid = models.CharField(max_length=34, blank=True, default="")
    is_active = models.BooleanField(default=True, db_index=True)
    provisioned_at = models.DateTimeField(null=True, blank=True)
    disabled_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="created_sip_reception_devices",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["created_at", "id"]

    def __str__(self):
        return f"{self.store} - {self.label}"


class SipProvisioningLink(models.Model):
    store = models.ForeignKey(
        Store,
        on_delete=models.CASCADE,
        related_name="sip_provisioning_links",
    )
    device = models.ForeignKey(
        SipReceptionDevice,
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="provisioning_links",
    )
    token_hash = models.CharField(max_length=64, unique=True)
    expires_at = models.DateTimeField(db_index=True)
    used_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="created_sip_provisioning_links",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]

    def __str__(self):
        return f"SIP provisioning #{self.pk} ({self.store})"


class VoiceRouteEvent(models.Model):
    store = models.ForeignKey(Store, on_delete=models.CASCADE)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True)
    previous = models.CharField(max_length=12)
    selected = models.CharField(max_length=12)
    created_at = models.DateTimeField(auto_now_add=True)


class WorkDevice(models.Model):
    """Roomink Work installation, separate from legacy Groundwire SIP devices."""

    class Kind(models.TextChoices):
        PERSONAL = "personal", "個人端末"
        SHARED = "shared", "共用端末"

    class Platform(models.TextChoices):
        IOS = "ios", "iOS"
        ANDROID = "android", "Android"
        OTHER = "other", "その他"

    class Status(models.TextChoices):
        ACTIVE = "active", "受付中"
        PAUSED = "paused", "受付停止"
        REVOKED = "revoked", "失効済み"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    device_key = models.UUIDField(unique=True, help_text="アプリインストール単位の公開識別子")
    kind = models.CharField(max_length=12, choices=Kind.choices)
    label = models.CharField(max_length=80)
    platform = models.CharField(max_length=12, choices=Platform.choices)
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="work_devices",
    )
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="approved_work_devices",
    )
    status = models.CharField(
        max_length=12,
        choices=Status.choices,
        default=Status.ACTIVE,
        db_index=True,
    )
    last_seen_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at", "-created_at"]

    def __str__(self):
        return f"{self.label} ({self.get_kind_display()})"


class WorkDeviceStore(models.Model):
    device = models.ForeignKey(
        WorkDevice,
        on_delete=models.CASCADE,
        related_name="store_subscriptions",
    )
    store = models.ForeignKey(
        Store,
        on_delete=models.CASCADE,
        related_name="work_device_subscriptions",
    )
    is_receiving = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["device", "store"],
                name="unique_work_device_store",
            ),
        ]
        ordering = ["store__name", "store_id"]


class WorkDeviceCredential(models.Model):
    """Hashed, rotatable device credential. Plaintext is returned only once."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    device = models.ForeignKey(
        WorkDevice,
        on_delete=models.CASCADE,
        related_name="credentials",
    )
    token_hash = models.CharField(max_length=64, unique=True)
    token_prefix = models.CharField(max_length=12, blank=True, default="")
    expires_at = models.DateTimeField(db_index=True)
    last_used_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]


class WorkDeviceLinkRequest(models.Model):
    """One-time shared-device pairing request initiated on the device."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    device_key = models.UUIDField()
    label = models.CharField(max_length=80)
    platform = models.CharField(max_length=12, choices=WorkDevice.Platform.choices)
    code_hash = models.CharField(max_length=64, unique=True)
    claim_secret_hash = models.CharField(max_length=64)
    expires_at = models.DateTimeField(db_index=True)
    approved_stores = models.ManyToManyField(
        Store,
        blank=True,
        related_name="work_device_link_requests",
    )
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="approved_work_device_links",
    )
    approved_at = models.DateTimeField(null=True, blank=True)
    claimed_at = models.DateTimeField(null=True, blank=True)
    rejected_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["device_key", "-created_at"])]


class WorkDeviceEvent(models.Model):
    """Authorization audit without storing phone numbers, codes, or tokens."""

    device = models.ForeignKey(
        WorkDevice,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="events",
    )
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="work_device_actions",
    )
    store = models.ForeignKey(Store, null=True, blank=True, on_delete=models.SET_NULL)
    action = models.CharField(max_length=40)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]


class LegacyCustomerHistory(models.Model):
    """Reference-only source records; never reservations or accounting entries."""

    store = models.ForeignKey(Store, on_delete=models.CASCADE, related_name="legacy_customer_histories")
    customer = models.ForeignKey(Customer, null=True, blank=True, on_delete=models.SET_NULL, related_name="legacy_histories")
    source = models.CharField(max_length=50)
    legacy_customer_id = models.CharField(max_length=80)
    display_name = models.CharField(max_length=200)
    phone = models.CharField(max_length=100, blank=True)
    entries = models.JSONField(default=list)
    source_fingerprint = models.CharField(max_length=64)
    link_reason = models.CharField(max_length=40)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["store", "source", "legacy_customer_id"], name="unique_legacy_customer_history")]
        ordering = ["legacy_customer_id", "id"]

    @property
    def history_text(self):
        return "\n\n".join(
            "\n".join(filter(None, [
                f"{entry['date']} {entry['time']}　{entry['therapist']} / {entry['course']}",
                f"料金 {entry['charge']}円 / {entry['payment']}",
                *[f"{label}: {entry[key]}" for key, label in (("nomination", "指名"), ("extension", "延長"), ("options", "オプション"), ("discount", "割引"), ("memo", "備考")) if entry.get(key)],
            ]))
            for entry in self.entries
        )


class CallLog(models.Model):
    class Status(models.TextChoices):
        NEW = "NEW", "新規"
        IN_PROGRESS = "IN_PROGRESS", "対応中"
        DONE = "DONE", "完了"
        MISSED = "MISSED", "不在"

    store = models.ForeignKey(Store, on_delete=models.CASCADE, related_name="call_logs")
    contact_id = models.CharField(max_length=128, unique=True)
    from_phone = models.CharField(max_length=20)
    to_phone = models.CharField(max_length=20)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.NEW)
    assigned_to = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True, blank=True,
        on_delete=models.SET_NULL,
        related_name="assigned_calls",
    )
    customer = models.ForeignKey(
        Customer, null=True, blank=True,
        on_delete=models.SET_NULL,
        related_name="call_logs",
    )
    is_repeat = models.BooleanField(default=False)
    duration_seconds = models.PositiveIntegerField(
        default=0,
        help_text="TwilioのStatusCallbackで確定した通話時間（秒）",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [
            models.Index(fields=["store", "status", "created_at"]),
            models.Index(fields=["store", "from_phone", "created_at"]),
        ]

    def __str__(self):
        return f"Call#{self.pk} {self.from_phone} → {self.to_phone} ({self.status})"


class WorkDiagnosticEvent(models.Model):
    """Bounded, structured observations from authenticated Work installations."""
    device = models.ForeignKey(WorkDevice, on_delete=models.CASCADE)
    event_id = models.UUIDField()
    call_sid = models.CharField(max_length=34, blank=True)
    stage = models.CharField(max_length=32)
    observed_at = models.DateTimeField()
    received_at = models.DateTimeField(auto_now_add=True)
    snapshot = models.JSONField(default=dict)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["device", "event_id"], name="work_diagnostic_device_event"),
        ]
        indexes = [models.Index(fields=["call_sid"], name="work_diagnostic_call_idx")]


class VoiceDiagnosticEvent(models.Model):
    """Internal call tracing only; never store raw webhook bodies or phone numbers."""
    call = models.ForeignKey(CallLog, on_delete=models.CASCADE, related_name="diagnostic_events")
    event_key = models.CharField(max_length=64, unique=True)
    stage = models.CharField(max_length=32)
    call_sid = models.CharField(max_length=128)
    details = models.JSONField(default=dict)
    received_at = models.DateTimeField(auto_now_add=True)


class CallLogReadReceipt(models.Model):
    """着信カードを誰が確認したかを、対応ステータスとは分けて記録する。"""

    call = models.ForeignKey(
        CallLog,
        on_delete=models.CASCADE,
        related_name="read_receipts",
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="call_read_receipts",
    )
    seen_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["call", "user"],
                name="unique_call_read_receipt",
            ),
        ]
        ordering = ["seen_at", "id"]

    def __str__(self):
        return f"Call#{self.call_id} seen by {self.user_id}"


class OperatorNotification(models.Model):
    """店舗運営画面へ残す、担当者ごとに既読管理できる通知。"""

    class Kind(models.TextChoices):
        PUBLIC_BOOKING = "PUBLIC_BOOKING", "Web予約"

    store = models.ForeignKey(
        Store,
        on_delete=models.CASCADE,
        related_name="operator_notifications",
    )
    kind = models.CharField(max_length=32, choices=Kind.choices)
    order = models.ForeignKey(
        Order,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="operator_notifications",
    )
    title = models.CharField(max_length=120)
    message = models.TextField(blank=True, default="")
    target_path = models.CharField(max_length=255, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [
            models.Index(
                fields=["store", "created_at"],
                name="op_notice_store_created_idx",
            ),
        ]

    def __str__(self):
        return f"{self.store_id} {self.kind} {self.title}"


class OperatorNotificationReadReceipt(models.Model):
    """通知の既読は店舗全体ではなく、確認した担当者ごとに記録する。"""

    notification = models.ForeignKey(
        OperatorNotification,
        on_delete=models.CASCADE,
        related_name="read_receipts",
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="operator_notification_read_receipts",
    )
    read_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["notification", "user"],
                name="unique_operator_notification_read_receipt",
            ),
        ]
        ordering = ["read_at", "id"]

    def __str__(self):
        return f"Notification#{self.notification_id} read by {self.user_id}"


class CallNote(models.Model):
    call = models.ForeignKey(CallLog, on_delete=models.CASCADE, related_name="notes")
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name="call_notes",
    )
    body = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Note#{self.pk} on Call#{self.call_id}"


class SmsTemplate(models.Model):
    """店舗ごと・支払方法ごとのSMS文面テンプレート。
    未設定（レコード無し or is_active=False）の場合は notify.py の既定文言を使う。"""

    class TemplateType(models.TextChoices):
        RESERVATION_CONFIRMATION = "RESERVATION_CONFIRMATION", "予約確認"
        CARD_PAYMENT_REQUEST = "CARD_PAYMENT_REQUEST", "カード決済前"
        CARD_PAYMENT_CONFIRMED = "CARD_PAYMENT_CONFIRMED", "カード決済完了後"

    # 差し込み可能な変数（画面の「使用可能な差し込み項目」と対応）
    PLACEHOLDERS = (
        "customer_name", "date", "start_time", "end_time",
        "course_name", "cast_name", "room_name", "room_address",
        "room_map_url", "room_notice", "room_guidance",
        "payment_method", "discount_name", "discount_amount",
        "nomination_type", "nomination_price", "course_price",
        "option_names", "option_price",
        "subtotal_price", "total_price", "payment_url",
    )

    store = models.ForeignKey(Store, on_delete=models.CASCADE, related_name="sms_templates")
    template_type = models.CharField(
        max_length=32, choices=TemplateType.choices,
        default=TemplateType.RESERVATION_CONFIRMATION,
    )
    payment_method = models.CharField(
        max_length=10, choices=Order.PaymentMethod.choices,
        default=Order.PaymentMethod.UNSET,
    )
    body = models.TextField(blank=True, default="")
    is_active = models.BooleanField(default=False, help_text="OFFの場合は既定文言を使用")
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="updated_sms_templates",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ("store", "template_type", "payment_method")

    def __str__(self):
        return f"SmsTemplate({self.store_id}/{self.template_type}/{self.payment_method})"


class SmsLog(models.Model):
    class Status(models.TextChoices):
        PENDING = "PENDING", "送信中"
        SENT = "SENT", "送信済"
        FAILED = "FAILED", "失敗"
        SKIPPED = "SKIPPED", "対象外"
        DUMMY = "DUMMY", "開発用ダミー"
        CONFIG_MISSING = "CONFIG_MISSING", "設定不足"

    class TemplateType(models.TextChoices):
        RESERVATION_CONFIRMATION = "RESERVATION_CONFIRMATION", "予約確認"
        CARD_PAYMENT_REQUEST = "CARD_PAYMENT_REQUEST", "カード決済前"
        CARD_PAYMENT_CONFIRMED = "CARD_PAYMENT_CONFIRMED", "カード決済完了後"
        RESERVATION_CANCELLED = "RESERVATION_CANCELLED", "予約キャンセル"
        CAST_NOTICE = "CAST_NOTICE", "キャスト通知"
        REMINDER = "REMINDER", "リマインド"
        OTHER = "OTHER", "その他"

    class Provider(models.TextChoices):
        TWILIO = "TWILIO", "Twilio"
        NONE = "NONE", "未送信（ダミー）"
        OTHER = "OTHER", "その他"

    store = models.ForeignKey(
        Store, on_delete=models.CASCADE, null=True, blank=True, related_name="sms_logs",
    )
    order = models.ForeignKey(
        Order, on_delete=models.SET_NULL, null=True, blank=True, related_name="sms_logs",
    )
    customer = models.ForeignKey(
        Customer, on_delete=models.SET_NULL, null=True, blank=True, related_name="sms_logs",
    )
    to_phone = models.CharField(max_length=20)
    body = models.TextField()
    status = models.CharField(max_length=20, choices=Status.choices)
    template_type = models.CharField(
        max_length=32, choices=TemplateType.choices, default=TemplateType.OTHER,
    )
    payment_method = models.CharField(
        max_length=10, choices=Order.PaymentMethod.choices, blank=True, default="",
    )
    provider = models.CharField(
        max_length=10, choices=Provider.choices, default=Provider.NONE,
    )
    provider_message_id = models.CharField(max_length=64, blank=True, default="")
    provider_status = models.CharField(max_length=32, blank=True, default="")
    encoding = models.CharField(max_length=12, blank=True, default="")
    segment_count = models.PositiveSmallIntegerField(default=0)
    delivered_at = models.DateTimeField(null=True, blank=True)
    delivery_updated_at = models.DateTimeField(null=True, blank=True)
    error_message = models.TextField(blank=True, default="")
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="created_sms_logs",
    )
    # 既存フィールド。送信試行の記録日時として維持する（FAILED/SKIPPED でも記録される）。
    sent_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [
            models.Index(fields=["order", "-sent_at"]),
        ]

    def __str__(self):
        return f"SMS→{self.to_phone} {self.status}"


class LineNotificationLog(models.Model):
    class NotificationType(models.TextChoices):
        MORNING = "MORNING", "朝通知"
        TWO_HOURS_BEFORE = "TWO_HOURS_BEFORE", "2時間前"
        FIFTEEN_MIN_BEFORE = "FIFTEEN_MIN_BEFORE", "15分前"
        SHIFT_END_70 = "SHIFT_END_70", "終了70分前"
        ORDER_CONFIRMED = "ORDER_CONFIRMED", "予約確定"

    class Status(models.TextChoices):
        SENT = "SENT", "送信済"
        FAILED = "FAILED", "失敗"
        SKIPPED = "SKIPPED", "スキップ"

    store = models.ForeignKey(Store, on_delete=models.CASCADE, related_name="line_notification_logs")
    cast = models.ForeignKey(Cast, on_delete=models.CASCADE, related_name="line_notification_logs")
    shift_assignment = models.ForeignKey(
        ShiftAssignment,
        on_delete=models.CASCADE,
        related_name="line_notification_logs",
        null=True,
        blank=True,
    )
    order = models.ForeignKey(
        Order,
        on_delete=models.CASCADE,
        related_name="line_notification_logs",
        null=True,
        blank=True,
    )
    notification_type = models.CharField(max_length=20, choices=NotificationType.choices)
    status = models.CharField(max_length=10, choices=Status.choices)
    message = models.TextField(blank=True, default="")
    error_message = models.TextField(blank=True, default="")
    sent_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [
            models.Index(fields=["store", "shift_assignment", "notification_type"]),
        ]

    def __str__(self):
        return f"LINE→{self.cast} {self.notification_type} {self.status}"


class CustomerMergeLog(models.Model):
    store = models.ForeignKey(Store, on_delete=models.CASCADE, related_name="merge_logs")
    keep_customer = models.ForeignKey(
        "Customer", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="merge_logs_as_keep",
    )
    merged_customer_id = models.IntegerField(help_text="削除された顧客の元ID")
    merged_customer_name = models.CharField(max_length=50, blank=True, default="")
    merged_customer_phone = models.CharField(max_length=20, blank=True, default="")
    orders_moved = models.PositiveIntegerField(default=0)
    call_logs_moved = models.PositiveIntegerField(default=0)
    executed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="executed_merges",
    )
    executed_at = models.DateTimeField(auto_now_add=True)
    note = models.TextField(blank=True, default="")

    class Meta:
        ordering = ["-executed_at"]

    def __str__(self):
        return f"Merge#{self.pk} keep={self.keep_customer_id} merged={self.merged_customer_id}"


class OrderSalesAreaLog(models.Model):
    """Area attribution only; never changes the accounting edit history."""

    store = models.ForeignKey(Store, on_delete=models.CASCADE)
    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="sales_area_logs")
    acted_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)
    before = models.JSONField(default=dict)
    after = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)


class OrderEditLog(models.Model):
    """Option/payment edits; written in the same transaction as the reservation."""

    store = models.ForeignKey(Store, on_delete=models.CASCADE, related_name="order_edit_logs")
    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="edit_logs")
    acted_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)
    source = models.CharField(max_length=20)
    before = models.JSONField(default=dict)
    after = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at", "id"]


class OrderServiceRecipientLinkLog(models.Model):
    """予約と実利用者顧客の手動紐付け監査ログ。"""

    store = models.ForeignKey(Store, on_delete=models.CASCADE, related_name="recipient_link_logs")
    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="recipient_link_logs")
    previous_customer_id = models.PositiveIntegerField(null=True, blank=True)
    previous_customer_name = models.CharField(max_length=50, blank=True, default="")
    linked_customer_id = models.PositiveIntegerField(null=True, blank=True)
    linked_customer_name = models.CharField(max_length=50, blank=True, default="")
    executed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="executed_recipient_links",
    )
    executed_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-executed_at", "-id"]

    def __str__(self):
        return f"Order#{self.order_id} recipient={self.linked_customer_id or '-'}"


class DailySettlement(models.Model):
    class Status(models.TextChoices):
        OPEN = "OPEN", "未確定"
        LOCKED = "LOCKED", "確定済"

    store = models.ForeignKey(Store, on_delete=models.CASCADE, related_name="daily_settlements")
    date = models.DateField()
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.OPEN)
    snapshot_json = models.JSONField(default=dict, blank=True)
    locked_at = models.DateTimeField(null=True, blank=True)
    locked_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="locked_settlements",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ("store", "date")
        ordering = ["-date"]

    def __str__(self):
        return f"{self.store.name} {self.date} ({self.status})"


class DailySettlementAuditEvent(models.Model):
    """日締めの確定・解除を、解除操作で失われない監査記録として残す。"""

    class Action(models.TextChoices):
        LOCK = "LOCK", "確定"
        UNLOCK = "UNLOCK", "解除"

    settlement = models.ForeignKey(
        DailySettlement,
        on_delete=models.CASCADE,
        related_name="audit_events",
    )
    action = models.CharField(max_length=10, choices=Action.choices)
    snapshot_json = models.JSONField(default=dict, blank=True)
    reason = models.CharField(max_length=500, blank=True, default="")
    acted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="daily_settlement_audit_events",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at", "id"]
        indexes = [models.Index(fields=["settlement", "created_at"])]

    def __str__(self):
        return f"DailySettlement#{self.settlement_id} {self.action}"


class EvaluationClose(models.Model):
    store = models.ForeignKey(Store, on_delete=models.CASCADE)
    month = models.DateField()
    rows = models.JSONField()
    closed_at = models.DateTimeField(auto_now_add=True)
    closed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                                  related_name="+", null=True)
    reopened_at = models.DateTimeField(null=True)
    reopened_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                                    related_name="+", null=True)

    class Meta:
        constraints = [models.UniqueConstraint(
            fields=["store", "month"], condition=models.Q(reopened_at__isnull=True),
            name="one_active_evaluation_close",
        )]


class EvaluationEntry(models.Model):
    """Manual adjustments only. Never enters the settlement ledger."""
    store = models.ForeignKey(Store, on_delete=models.CASCADE)
    cast = models.ForeignKey(Cast, on_delete=models.PROTECT)
    date = models.DateField()
    reason = models.CharField(max_length=40)
    points = models.SmallIntegerField()
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True)
    created_at = models.DateTimeField(auto_now_add=True)
    voided_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                                  related_name="+", null=True)
    voided_at = models.DateTimeField(null=True)

    class Meta:
        indexes = [models.Index(fields=["store", "date", "cast"])]


class PointLog(models.Model):
    store = models.ForeignKey(Store, on_delete=models.CASCADE, related_name="point_logs")
    cast = models.ForeignKey(Cast, on_delete=models.CASCADE, related_name="point_logs")
    date = models.DateField()
    points = models.IntegerField(help_text="正=加点 / 負=減点")
    reason = models.CharField(max_length=100, blank=True, default="")
    memo = models.TextField(blank=True, default="")
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="created_point_logs",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [
            models.Index(fields=["store", "cast", "date"]),
        ]
        ordering = ["-date", "-created_at"]

    def __str__(self):
        sign = "+" if self.points >= 0 else ""
        return f"{self.cast.name} {self.date} {sign}{self.points}pt"


class CastExpense(models.Model):
    store = models.ForeignKey(Store, on_delete=models.CASCADE, related_name="cast_expenses")
    cast = models.ForeignKey(Cast, on_delete=models.CASCADE, related_name="expenses")
    date = models.DateField()
    name = models.CharField(max_length=50, help_text="名目（例: 雑費, 交通費, 備品代）")
    amount = models.PositiveIntegerField(help_text="金額（円）")
    per_order = models.BooleanField(default=False, help_text="True=予約件数×amount / False=日額amount")
    memo = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [
            models.Index(fields=["store", "cast", "date"]),
        ]
        ordering = ["-date", "cast", "id"]

    def __str__(self):
        mode = "×件" if self.per_order else "日額"
        return f"{self.cast.name} {self.date} {self.name} ¥{self.amount}({mode})"


class CastExpenseTemplate(models.Model):
    """キャスト別固定雑費テンプレ（日次実績ではなく、紐づく定常項目）"""
    store = models.ForeignKey(Store, on_delete=models.CASCADE, related_name="cast_expense_templates")
    cast = models.ForeignKey(Cast, on_delete=models.CASCADE, related_name="expense_templates")
    name = models.CharField(max_length=50, help_text="固定雑費名")
    amount = models.PositiveIntegerField()
    memo = models.TextField(blank=True, default="")
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["cast", "-is_active", "id"]

    def __str__(self):
        return f"{self.cast.name} {self.name} ¥{self.amount}"


class CastExpenseTemplateHistory(models.Model):
    class Action(models.TextChoices):
        BASELINE = "BASELINE", "変更前の設定"
        RESTORE = "RESTORE", "復元"
        CREATE = "CREATE", "新規作成"
        UPDATE = "UPDATE", "更新"
        ACTIVATE = "ACTIVATE", "有効化"
        DEACTIVATE = "DEACTIVATE", "無効化"

    template = models.ForeignKey(
        CastExpenseTemplate, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="history",
    )
    cast = models.ForeignKey(
        Cast, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="expense_template_history",
    )
    name = models.CharField(max_length=50)
    amount = models.PositiveIntegerField()
    memo = models.TextField(blank=True, default="")
    is_active = models.BooleanField()
    action = models.CharField(max_length=10, choices=Action.choices)
    edited_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="cast_expense_template_edits",
    )
    edited_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-edited_at"]

    def __str__(self):
        return f"{self.cast} {self.name} {self.action} {self.edited_at:%Y-%m-%d %H:%M}"


class CastDailyCheckout(models.Model):
    cash_handover_recorded = models.BooleanField(
        default=True, db_default=True,
        help_text="実受渡の記録を含むか。後日確認方式の退勤チェックはFalse。",
    )
    """キャスト退勤提出（Phase 3-A）。給与確定ではなく、退勤時点の見込みスナップショット+manager確認の土台。"""
    class Status(models.TextChoices):
        SUBMITTED = "SUBMITTED", "提出済"
        REVIEWED = "REVIEWED", "確認済"
        RETURNED = "RETURNED", "差戻し"

    store = models.ForeignKey(Store, on_delete=models.CASCADE, related_name="cast_daily_checkouts")
    cast = models.ForeignKey(Cast, on_delete=models.CASCADE, related_name="daily_checkouts")
    date = models.DateField()
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.SUBMITTED)

    # 提出時点の見込みスナップショット（Order DONE 集計。CastTodaySalesViewと同じ計算方針）
    done_count = models.PositiveIntegerField(default=0)
    total_sales = models.PositiveIntegerField(default=0)
    estimated_pay = models.PositiveIntegerField(default=0)
    pay_calculation_version = models.PositiveSmallIntegerField(
        default=2, db_default=1, choices=[(1, "旧計算"), (2, "延長を含む計算")],
        help_text="提出時の報酬計算方式。既存提出と旧プロセスの保存は1を保持する。",
    )
    course_sales = models.PositiveIntegerField(default=0)
    options_sales = models.PositiveIntegerField(default=0)
    daily_expense_total = models.PositiveIntegerField(
        null=True, blank=True, db_default=None,
        help_text="退勤提出時の個別雑費。旧提出はNULLのまま保持する。",
    )
    customer_payment_surcharge = models.PositiveIntegerField(
        default=0, help_text="カード決済時に顧客へ上乗せした金額",
    )
    customer_payment_total = models.PositiveIntegerField(
        default=0, help_text="顧客決済額合計（カード上乗せ分を含む）",
    )
    payment_fee_estimate = models.PositiveIntegerField(
        default=0, help_text="店舗側決済手数料見込み（参考値。給与確定・支払い処理には接続しない）",
    )
    net_sales_after_payment_fee = models.IntegerField(
        default=0, help_text="顧客決済額から店舗側手数料を引いた売上見込み（参考値）",
    )

    # 現金精算は退勤提出に紐づける。独立した「未払い台帳」は作らず、
    # キャストが次回いくら持ち帰れるかをこの履歴から再計算する。
    room = models.ForeignKey(
        Room, null=True, blank=True, on_delete=models.SET_NULL,
        related_name="cash_checkouts", help_text="当日の現金を管理する主なルーム",
    )
    room_cash_taken_amount = models.PositiveIntegerField(
        default=0, help_text="ルーム内の現金からキャストが持ち帰った額",
    )
    office_cash_paid_amount = models.PositiveIntegerField(
        default=0, help_text="事務所からキャストへ別途渡した額（manager記録）",
    )
    cash_returned_to_room_amount = models.PositiveIntegerField(
        default=0, help_text="キャストがルームへ戻した現金（manager記録）",
    )
    # 既存データ/APIとの互換用。新規では room_cash_taken_amount と同じ値を保存する。
    actual_take_home_amount = models.PositiveIntegerField(default=0, help_text="旧形式の持ち帰り金額（ルーム現金持ち帰り額と同期）")
    checklist_json = models.JSONField(default=dict, blank=True, help_text="退勤チェックリストの回答")
    cast_memo = models.TextField(blank=True, default="")
    manager_memo = models.TextField(blank=True, default="")

    registration_source = models.CharField(max_length=5, default="CAST", db_default="CAST", choices=[("CAST", "本人提出"), ("STORE", "店舗登録")])
    registered_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name="registered_cast_checkouts",
    )

    submitted_at = models.DateTimeField(null=True, blank=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="cast_checkout_reviews",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ("store", "cast", "date")
        indexes = [
            models.Index(fields=["store", "date"]),
        ]
        ordering = ["-date", "cast"]

    def __str__(self):
        return f"{self.cast.name} {self.date} ({self.status})"

    def save(self, *args, **kwargs):
        from .services.room_cash import record_cash_source_change
        with transaction.atomic():
            Store.objects.select_for_update().get(pk=self.store_id)
            before = type(self).objects.filter(pk=self.pk).first() if self.pk else None
            result = super().save(*args, **kwargs)
            record_cash_source_change(before, type(self).objects.get(pk=self.pk), actor_id=getattr(self, "_cash_recorded_by_id", None))
            return result


class CastAccountingConfirmation(models.Model):
    """Accountant-observed amounts, never an inferred payment or room movement."""
    store = models.ForeignKey(Store, on_delete=models.CASCADE)
    cast = models.ForeignKey(Cast, on_delete=models.CASCADE)
    date = models.DateField()
    collected_amount = models.PositiveIntegerField(null=True, blank=True)
    unpaid_amount = models.IntegerField(null=True, blank=True)
    memo = models.TextField(blank=True, default="")
    version = models.PositiveIntegerField(default=0)
    reviewed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["store", "cast", "date"], name="unique_cast_accounting_day")]


class CastAccountingConfirmationEvent(models.Model):
    confirmation = models.ForeignKey(CastAccountingConfirmation, on_delete=models.CASCADE, related_name="events")
    request_id = models.UUIDField(unique=True)
    request_signature = models.CharField(max_length=64)
    before = models.JSONField(default=dict)
    after = models.JSONField(default=dict)
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)


class CastCheckoutRegistration(models.Model):
    """Immutable provenance and retry protection for store-entered settlements."""
    checkout = models.ForeignKey(CastDailyCheckout, on_delete=models.CASCADE, related_name="registrations")
    request_id = models.UUIDField(unique=True)
    request_signature = models.CharField(max_length=64)
    reason = models.CharField(max_length=500)
    snapshot = models.JSONField(default=dict)
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)


class EnvelopeSubmission(models.Model):
    """Immutable envelope expectation captured only on a real checkout submission."""
    checkout = models.ForeignKey(CastDailyCheckout, on_delete=models.CASCADE, related_name="envelope_submissions")
    cash_amount = models.PositiveIntegerField()
    taken_amount = models.PositiveIntegerField()
    deposit_amount = models.PositiveIntegerField()
    withdrawal_amount = models.PositiveIntegerField()
    source_signature = models.CharField(max_length=64)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-id"]


class EnvelopeReceipt(models.Model):
    """Accounting verification only; never a cash movement or salary payment."""
    checkout = models.OneToOneField(CastDailyCheckout, on_delete=models.CASCADE, related_name="envelope_receipt")
    actual_amount = models.PositiveIntegerField(null=True)
    memo = models.CharField(max_length=1000, blank=True, default="")
    received = models.BooleanField(default=False)
    source_revision = models.CharField(max_length=64, blank=True, default="")
    version = models.PositiveIntegerField(default=0)
    reviewed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    reviewed_at = models.DateTimeField(null=True)


class EnvelopeReceiptEvent(models.Model):
    receipt = models.ForeignKey(EnvelopeReceipt, on_delete=models.CASCADE, related_name="events")
    request_id = models.UUIDField(unique=True)
    request_signature = models.CharField(max_length=64)
    before = models.JSONField(default=dict)
    after = models.JSONField(default=dict)
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-id"]


class OrderAccountingCorrection(models.Model):
    """日締め前の予約会計訂正。現金の受渡履歴とは分けて保存する。"""
    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="accounting_corrections")
    checkout = models.ForeignKey(CastDailyCheckout, null=True, blank=True, on_delete=models.SET_NULL)
    reason = models.CharField(max_length=500)
    before = models.JSONField(default=dict)
    after = models.JSONField(default=dict)
    corrected_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]


class CastCheckoutCashCorrection(models.Model):
    """日単位の実受渡入力の訂正。予約取消・事務所払いの履歴とは分ける。"""
    checkout = models.ForeignKey(CastDailyCheckout, on_delete=models.CASCADE, related_name="cash_corrections")
    order = models.ForeignKey(Order, null=True, blank=True, on_delete=models.SET_NULL)
    reason = models.CharField(max_length=500)
    before = models.JSONField(default=dict)
    after = models.JSONField(default=dict)
    corrected_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]


class CastOfficeCashReceipt(models.Model):
    """事務所でキャストへ渡した現金の、消さない受取履歴。"""
    store = models.ForeignKey(Store, on_delete=models.CASCADE, related_name="cast_office_cash_receipts")
    cast = models.ForeignKey(Cast, on_delete=models.CASCADE, related_name="office_cash_receipts")
    checkout = models.ForeignKey(
        CastDailyCheckout, on_delete=models.CASCADE, related_name="office_cash_receipts",
    )
    amount = models.PositiveIntegerField()
    received_on = models.DateField()
    memo = models.TextField(blank=True, default="")
    recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="recorded_cast_office_cash_receipts",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-received_on", "-id"]
        indexes = [models.Index(fields=["store", "cast", "received_on"])]

    def __str__(self):
        return f"{self.cast.name} 事務所受取 ¥{self.amount} ({self.received_on})"


class RoomCashCount(models.Model):
    """ルームの閉店時現金カウント。予定額は売上・精算履歴から都度算出する。"""
    store = models.ForeignKey(Store, on_delete=models.CASCADE, related_name="room_cash_counts")
    room = models.ForeignKey(Room, on_delete=models.CASCADE, related_name="cash_counts")
    date = models.DateField()
    actual_cash_amount = models.PositiveIntegerField(default=0)
    memo = models.TextField(blank=True, default="")
    counted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="room_cash_counts",
    )
    counted_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ("store", "room", "date")
        ordering = ["-date", "room"]

    def __str__(self):
        return f"{self.room.name} {self.date} ¥{self.actual_cash_amount}"


class RoomCashCheckpoint(models.Model):
    """現時点の実残。元業務の集計値を固定し、以後の計算上の増減の起点にする。"""
    store = models.ForeignKey(Store, on_delete=models.CASCADE)
    room = models.ForeignKey(Room, on_delete=models.CASCADE, related_name="cash_checkpoints")
    date = models.DateField()
    actual_cash_amount = models.PositiveIntegerField()
    source_cash_amount = models.BigIntegerField()
    collected_cash_amount = models.BigIntegerField(default=0)
    expected_cash_amount = models.BigIntegerField(null=True)
    source_revision = models.CharField(max_length=64)
    movement_cursor = models.PositiveBigIntegerField(default=0)
    request_id = models.UUIDField()
    memo = models.TextField(blank=True, default="")
    counted_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    counted_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-id"]
        constraints = [models.UniqueConstraint(fields=["store", "request_id"], name="room_cash_count_request_unique")]
        indexes = [models.Index(fields=["store", "room", "date"])]


class RoomCashCollection(models.Model):
    """実際の金庫回収。取消も削除せず記録する。"""
    store = models.ForeignKey(Store, on_delete=models.CASCADE)
    room = models.ForeignKey(Room, on_delete=models.CASCADE)
    date = models.DateField()
    amount = models.PositiveIntegerField()
    memo = models.TextField(blank=True, default="")
    request_id = models.UUIDField()
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="room_cash_collections")
    created_at = models.DateTimeField(auto_now_add=True)
    cancelled_at = models.DateTimeField(null=True)
    cancelled_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="cancelled_cash_collections")

    class Meta:
        ordering = ["-id"]
        constraints = [models.UniqueConstraint(fields=["store", "request_id"], name="room_cash_collection_request_unique")]
        indexes = [models.Index(fields=["store", "room", "date"])]


class RoomCashMovement(models.Model):
    """元予約・退勤情報の現金投影の変更履歴。現物の受渡完了を証明する台帳ではない。"""
    store = models.ForeignKey(Store, on_delete=models.CASCADE)
    room = models.ForeignKey(Room, on_delete=models.CASCADE, related_name="cash_movements")
    date = models.DateField()
    source_type = models.CharField(max_length=16)
    source_id = models.PositiveBigIntegerField()
    kind = models.CharField(max_length=24)
    amount = models.BigIntegerField()
    before = models.JSONField(default=dict)
    after = models.JSONField(default=dict)
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-id"]
        indexes = [models.Index(fields=["store", "room", "date"])]


class CastCheckoutExpenseSnapshot(models.Model):
    """退勤提出時点の固定雑費テンプレのスナップショット（テンプレ本体が後から変わっても金額を固定）"""
    checkout = models.ForeignKey(CastDailyCheckout, on_delete=models.CASCADE, related_name="expense_snapshots")
    template = models.ForeignKey(
        CastExpenseTemplate, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="checkout_snapshots",
    )
    name = models.CharField(max_length=50)
    amount = models.PositiveIntegerField()
    memo = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["id"]

    def __str__(self):
        return f"{self.checkout} {self.name} ¥{self.amount}"


class SettlementEntry(models.Model):
    """Append-only store switches and cast cash movements. Corrections post a difference."""
    store = models.ForeignKey(Store, on_delete=models.CASCADE)
    cast = models.ForeignKey(Cast, null=True, on_delete=models.PROTECT)
    date = models.DateField()
    kind = models.CharField(max_length=12)
    refund_month = models.DateField(null=True)
    refund_delta = models.IntegerField(default=0, db_default=0)
    amount = models.BigIntegerField(default=0)
    delta = models.BigIntegerField(default=0)
    reason = models.CharField(max_length=500, blank=True)
    source = models.JSONField(default=dict)
    replaces = models.OneToOneField("self", null=True, on_delete=models.CASCADE)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)
    request_id = models.UUIDField()
    signature = models.CharField(max_length=64)

    class Meta:
        indexes = [models.Index(fields=["store", "cast", "date"])]
        constraints = [
            models.UniqueConstraint(fields=["store", "request_id"], name="settlement_request_once"),
            models.UniqueConstraint(fields=["store", "cast"], condition=models.Q(kind="opening"),
                                    name="one_settlement_opening"),
            models.UniqueConstraint(fields=["store", "cast", "date"], condition=models.Q(kind="close"),
                                    name="one_settlement_close"),
        ]



class CastAdjustment(models.Model):
    """調整金台帳（Phase 3-E）。退勤精算や日々の運用で発生する調整金の未解消/解消管理のみを行う。
    給与確定・支払い処理・退勤提出の給与計算には一切接続しない。"""
    class Status(models.TextChoices):
        OPEN = "OPEN", "未解消"
        RESOLVED = "RESOLVED", "解消済"
        VOID = "VOID", "無効"

    class SourceType(models.TextChoices):
        MANUAL = "MANUAL", "手動"
        CHECKOUT = "CHECKOUT", "退勤提出"
        ORDER = "ORDER", "予約"
        OTHER = "OTHER", "その他"

    store = models.ForeignKey(Store, on_delete=models.CASCADE, related_name="cast_adjustments")
    cast = models.ForeignKey(Cast, on_delete=models.CASCADE, related_name="adjustments")
    date = models.DateField()
    amount = models.IntegerField(
        help_text="正=キャストへ追加で渡す金額 / 負=キャストから店へ戻す（差し引く）金額",
    )
    title = models.CharField(max_length=100)
    memo = models.TextField(blank=True, default="", help_text="マネージャーメモ（キャストにも表示される）")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.OPEN)
    source_type = models.CharField(max_length=10, choices=SourceType.choices, default=SourceType.MANUAL)
    source_checkout = models.ForeignKey(
        CastDailyCheckout, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="adjustments",
    )
    source_order = models.ForeignKey(
        Order, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="adjustments",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="created_cast_adjustments",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    resolved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="resolved_cast_adjustments",
    )
    resolved_at = models.DateTimeField(null=True, blank=True)
    resolved_memo = models.TextField(blank=True, default="", help_text="解消・無効化時のメモ")

    class Meta:
        indexes = [
            models.Index(fields=["store", "cast", "date"]),
            models.Index(fields=["store", "status"]),
        ]
        ordering = ["-date", "-created_at"]

    def __str__(self):
        sign = "+" if self.amount >= 0 else ""
        return f"{self.cast.name} {self.date} {self.title} {sign}{self.amount} ({self.status})"


class CastNote(models.Model):
    """店舗がキャスト向けに出す施術マニュアル/接客メモ/店舗ルール/連絡事項/お知らせ記事。
    既存のRoomink操作マニュアル機能（フロントエンド静的データ manualData.js）とは別物。
    manager が作成し、cast がマイページから閲覧する。"""
    class Status(models.TextChoices):
        DRAFT = "DRAFT", "下書き"
        PUBLISHED = "PUBLISHED", "公開"
        ARCHIVED = "ARCHIVED", "アーカイブ"

    class Visibility(models.TextChoices):
        CAST = "CAST", "キャストのみ"
        STAFF = "STAFF", "スタッフのみ"
        ALL = "ALL", "全員"

    store = models.ForeignKey(Store, on_delete=models.CASCADE, related_name="cast_notes")
    title = models.CharField(max_length=100)
    category = models.CharField(max_length=50, blank=True, default="", help_text="カテゴリ（例: 施術マニュアル・接客メモ・店舗ルール・お知らせ）")
    body = models.TextField(blank=True, default="", help_text="本文（プレーンテキストまたは簡易Markdown）")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.DRAFT)
    is_pinned = models.BooleanField(default=False)
    sort_order = models.PositiveIntegerField(default=0)
    visibility = models.CharField(max_length=10, choices=Visibility.choices, default=Visibility.CAST)
    video_url = models.URLField(
        blank=True, default="",
        help_text="将来の動画掲載用URL（今回はアップロード等は未実装。任意入力欄のみ）",
    )
    target_casts = models.ManyToManyField(
        Cast,
        blank=True,
        related_name="targeted_notes",
        help_text="指定なしの場合は全キャストへ公開",
    )
    image_urls = models.JSONField(
        blank=True,
        default=list,
        help_text="ノートへ添付する画像URL（表示順）",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="created_cast_notes",
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="updated_cast_notes",
    )
    published_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [
            models.Index(fields=["store", "status", "is_pinned"]),
        ]
        ordering = ["-is_pinned", "sort_order", "pk"]

    def __str__(self):
        return f"{self.title} ({self.status})"


class ShiftConfirmNotificationLog(models.Model):
    """出勤確認アラートの外部通知の土台（Phase 4）。
    実送信は行わない。ログ作成のみで、通知チャネルの初期値は NONE。
    将来 LINE/SMS/メール等を有効化する際の記録先として用意する。"""
    class AlertLevel(models.TextChoices):
        TWO_HOURS = "TWO_HOURS", "2時間前"
        ONE_HOUR = "ONE_HOUR", "1時間前"

    class TargetType(models.TextChoices):
        CAST = "CAST", "キャスト"
        MANAGER = "MANAGER", "マネージャー"
        STAFF = "STAFF", "スタッフ"

    class Channel(models.TextChoices):
        NONE = "NONE", "未設定（実送信なし）"
        LINE = "LINE", "LINE"
        SMS = "SMS", "SMS"
        EMAIL = "EMAIL", "メール"

    class Status(models.TextChoices):
        PENDING = "PENDING", "送信予定"
        SENT = "SENT", "送信済"
        SKIPPED = "SKIPPED", "スキップ（テスト/実送信無効）"
        FAILED = "FAILED", "失敗"

    store = models.ForeignKey(Store, on_delete=models.CASCADE, related_name="shift_confirm_notification_logs")
    shift_assignment = models.ForeignKey(
        ShiftAssignment, on_delete=models.CASCADE, related_name="confirm_notification_logs",
    )
    cast = models.ForeignKey(Cast, on_delete=models.CASCADE, related_name="shift_confirm_notification_logs")
    alert_level = models.CharField(max_length=10, choices=AlertLevel.choices)
    target_type = models.CharField(max_length=10, choices=TargetType.choices, default=TargetType.CAST)
    channel = models.CharField(max_length=10, choices=Channel.choices, default=Channel.NONE)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    message = models.TextField(blank=True, default="")
    error_message = models.TextField(blank=True, default="")
    sent_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="created_shift_confirm_notification_logs",
        help_text="テストログを作成したユーザー（手動作成の場合）",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [
            models.Index(fields=["store", "shift_assignment", "alert_level"]),
        ]
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.cast} {self.alert_level} {self.channel} {self.status}"


class ShiftEndAlert(models.Model):
    """シフト終了70分前の受付終了確認アラート。"""

    class Status(models.TextChoices):
        OPEN = "OPEN", "対応待ち"
        RESOLVED = "RESOLVED", "解消済み"

    store = models.ForeignKey(
        Store,
        on_delete=models.CASCADE,
        related_name="shift_end_alerts",
    )
    shift_assignment = models.OneToOneField(
        ShiftAssignment,
        on_delete=models.CASCADE,
        related_name="shift_end_alert",
    )
    cast = models.ForeignKey(
        Cast,
        on_delete=models.CASCADE,
        related_name="shift_end_alerts",
    )
    alert_at = models.DateTimeField()
    status = models.CharField(
        max_length=10,
        choices=Status.choices,
        default=Status.OPEN,
    )
    resolved_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [
            models.Index(fields=["store", "status"], name="core_sea_store_status_idx"),
            models.Index(fields=["alert_at"], name="core_sea_alert_at_idx"),
        ]
        ordering = ["-alert_at", "-id"]

    def __str__(self):
        return f"{self.cast} {self.alert_at} {self.status}"


class UserProfile(models.Model):
    class Role(models.TextChoices):
        CAST = "cast", "キャスト"
        STAFF = "staff", "スタッフ"
        MANAGER = "manager", "マネージャー"

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="profile",
    )
    store = models.ForeignKey(
        Store, on_delete=models.SET_NULL, null=True, blank=True, related_name="user_profiles",
    )
    role = models.CharField(
        max_length=10, choices=Role.choices, default=Role.STAFF,
    )
    avatar_url = models.URLField(blank=True, default="")

    def __str__(self):
        return f"Profile({self.user.username})"


class StoreMembership(models.Model):
    """Operator authorization. UserProfile.store is only the legacy default."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="store_memberships")
    store = models.ForeignKey(Store, on_delete=models.CASCADE, related_name="memberships")
    role = models.CharField(max_length=10, choices=[("staff", "スタッフ"), ("manager", "マネージャー")])
    settlement_permissions = models.JSONField(default=list, db_default=[], blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["user", "store"], name="unique_store_membership"),
            models.CheckConstraint(condition=models.Q(role__in=["staff", "manager"]), name="operator_membership_role"),
        ]


class StoreInvitation(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "承認待ち"
        ACCEPTED = "accepted", "承認済み"
        DECLINED = "declined", "辞退"
        REVOKED = "revoked", "取消済み"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    store = models.ForeignKey(Store, on_delete=models.CASCADE, related_name="invitations")
    recipient = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="store_invitations")
    invited_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="sent_store_invitations")
    role = models.CharField(max_length=10, choices=[("staff", "スタッフ"), ("manager", "マネージャー")])
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    responded_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["store", "recipient"], condition=models.Q(status="pending"), name="unique_pending_store_invite"),
            models.CheckConstraint(condition=models.Q(role__in=["staff", "manager"]), name="operator_invitation_role"),
        ]


class StoreMembershipEvent(models.Model):
    """Minimal authorization audit trail; never store passwords or tokens."""

    store = models.ForeignKey(Store, on_delete=models.CASCADE)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="membership_events")
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="membership_actions")
    settlement_permissions = models.JSONField(default=list, db_default=[], blank=True)
    action = models.CharField(max_length=32)
    role = models.CharField(max_length=10, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)


class OperationGroupMembership(models.Model):
    """A contract-side manager, separate from a store-specific manager."""

    class Role(models.TextChoices):
        MANAGER = "manager", "運営管理者"

    operation_group = models.ForeignKey(
        OperationGroup,
        on_delete=models.PROTECT,
        related_name="manager_memberships",
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="operation_group_memberships",
    )
    role = models.CharField(max_length=10, choices=Role.choices, default=Role.MANAGER)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["operation_group", "user"],
                name="unique_operation_group_membership",
            ),
        ]


class OperationGroupEvent(models.Model):
    """Audit trail for group creation, manager changes, and store reassignment."""

    operation_group = models.ForeignKey(OperationGroup, on_delete=models.PROTECT)
    store = models.ForeignKey(Store, on_delete=models.SET_NULL, null=True, blank=True)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="operation_group_events",
    )
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="operation_group_actions",
    )
    action = models.CharField(max_length=32)
    created_at = models.DateTimeField(auto_now_add=True)


class SystemAnnouncement(models.Model):
    """Roomink運営から、ログインユーザーへ配信する全体お知らせ。"""

    class Kind(models.TextChoices):
        UPDATE = "UPDATE", "アップデート"
        IMPORTANT = "IMPORTANT", "重要"
        MAINTENANCE = "MAINTENANCE", "メンテナンス"

    class Audience(models.TextChoices):
        ALL = "ALL", "全ユーザー"
        OPERATORS = "OPERATORS", "マネージャー・スタッフ"
        MANAGERS = "MANAGERS", "マネージャー"
        STAFF = "STAFF", "スタッフ"
        CASTS = "CASTS", "キャスト"
        CUSTOMERS = "CUSTOMERS", "顧客"

    title = models.CharField(max_length=120)
    body = models.TextField()
    kind = models.CharField(max_length=16, choices=Kind.choices, default=Kind.UPDATE)
    audience = models.CharField(
        max_length=16,
        choices=Audience.choices,
        default=Audience.ALL,
    )
    target_stores = models.ManyToManyField(
        Store,
        blank=True,
        related_name="system_announcements",
        help_text="指定なしの場合は全店舗へ配信します。",
    )
    target_path = models.CharField(
        max_length=255,
        blank=True,
        default="",
        help_text="Roomink内の移動先。例: /account/security",
    )
    published_at = models.DateTimeField(default=timezone.now)
    expires_at = models.DateTimeField(null=True, blank=True)
    is_active = models.BooleanField(default=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="created_system_announcements",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-published_at", "-id"]
        indexes = [
            models.Index(
                fields=["is_active", "published_at"],
                name="sys_notice_active_pub_idx",
            ),
        ]

    def __str__(self):
        return self.title


class SystemAnnouncementReadReceipt(models.Model):
    announcement = models.ForeignKey(
        SystemAnnouncement,
        on_delete=models.CASCADE,
        related_name="read_receipts",
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="system_announcement_read_receipts",
    )
    read_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["announcement", "user"],
                name="unique_system_announcement_read_receipt",
            ),
        ]
        ordering = ["read_at", "id"]

    def __str__(self):
        return f"Announcement#{self.announcement_id} read by {self.user_id}"


class SupportConversation(models.Model):
    """Roomink内の操作案内と、解決しなかった問い合わせの記録。"""

    class Kind(models.TextChoices):
        SUPPORT = "SUPPORT", "操作・不具合の問い合わせ"
        FEATURE_REQUEST = "FEATURE", "ご意見・機能要望"

    class Status(models.TextChoices):
        OPEN = "OPEN", "対応中"
        RESOLVED = "RESOLVED", "解決済み"
        ESCALATED = "ESCALATED", "運営確認待ち"

    store = models.ForeignKey(
        Store,
        on_delete=models.CASCADE,
        related_name="support_conversations",
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="support_conversations",
    )
    user_role = models.CharField(max_length=20)
    page_path = models.CharField(max_length=500, blank=True, default="")
    page_title = models.CharField(max_length=200, blank=True, default="")
    kind = models.CharField(
        max_length=10,
        choices=Kind.choices,
        default=Kind.SUPPORT,
    )
    status = models.CharField(
        max_length=12,
        choices=Status.choices,
        default=Status.OPEN,
    )
    summary = models.TextField(blank=True, default="")
    unresolved_reason = models.TextField(blank=True, default="")
    unresolved_at = models.DateTimeField(null=True, blank=True)
    inquiry_submitted_at = models.DateTimeField(null=True, blank=True)
    ai_reply_draft = models.TextField(blank=True, default="")
    auto_reply_scheduled_at = models.DateTimeField(null=True, blank=True)
    auto_reply_sent_at = models.DateTimeField(null=True, blank=True)
    auto_reply_cancelled_at = models.DateTimeField(null=True, blank=True)
    user_last_viewed_at = models.DateTimeField(null=True, blank=True)
    resolved_at = models.DateTimeField(null=True, blank=True)
    escalated_at = models.DateTimeField(null=True, blank=True)
    slack_notified_at = models.DateTimeField(null=True, blank=True)
    trend_notified_at = models.DateTimeField(null=True, blank=True)
    slack_error = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [
            models.Index(fields=["store", "status"], name="core_sup_store_status_idx"),
            models.Index(fields=["user", "created_at"], name="core_sup_user_created_idx"),
        ]
        ordering = ["-updated_at", "-id"]

    def __str__(self):
        return f"Support #{self.pk} {self.store} {self.status}"


class SupportMessage(models.Model):
    """サポート会話。個人情報をマスキングした本文だけを保存する。"""

    class Role(models.TextChoices):
        USER = "USER", "利用者"
        ASSISTANT = "ASSISTANT", "サポート"
        OPERATOR = "OPERATOR", "運営"

    conversation = models.ForeignKey(
        SupportConversation,
        on_delete=models.CASCADE,
        related_name="messages",
    )
    role = models.CharField(max_length=10, choices=Role.choices)
    content = models.TextField()
    sources = models.JSONField(blank=True, default=list)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at", "id"]

    def __str__(self):
        return f"SupportMessage #{self.pk} {self.role}"


class OperationsLineInboxMessage(models.Model):
    """受信専用のRoomink運営公式LINE。店舗LINEや自動返信とは無関係。"""

    class MessageType(models.TextChoices):
        TEXT = "text", "テキスト"
        IMAGE = "image", "画像"
        VIDEO = "video", "動画"
        AUDIO = "audio", "音声"
        FILE = "file", "ファイル"
        OTHER = "other", "その他"

    line_event_id = models.CharField(max_length=100, unique=True, db_index=True)
    line_message_id = models.CharField(max_length=100, blank=True, default="", db_index=True)
    source_type = models.CharField(max_length=12, blank=True, default="")
    source_id = models.CharField(max_length=100, blank=True, default="", db_index=True)
    sender_user_id = models.CharField(max_length=100, blank=True, default="")
    message_type = models.CharField(max_length=12, choices=MessageType.choices)
    text = models.TextField(blank=True, default="")
    received_at = models.DateTimeField()
    expires_at = models.DateTimeField(db_index=True)
    withdrawn_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-received_at", "-id"]
        indexes = [
            models.Index(fields=["source_id", "received_at"], name="core_opli_source_received_idx"),
        ]

    def __str__(self):
        return f"Operations LINE inbox #{self.pk} {self.message_type}"


class OperationsLineInboxAttachment(models.Model):
    """LINEから直ちに取得した添付。外部ストレージ導入前はPostgreSQLへ限定保存する。"""

    class Status(models.TextChoices):
        PENDING = "PENDING", "取得待ち"
        STORED = "STORED", "保存済み"
        TOO_LARGE = "TOO_LARGE", "容量超過"
        FAILED = "FAILED", "取得失敗"
        WITHDRAWN = "WITHDRAWN", "取り消し済み"

    message = models.ForeignKey(
        OperationsLineInboxMessage,
        on_delete=models.CASCADE,
        related_name="attachments",
    )
    line_message_id = models.CharField(max_length=100, db_index=True)
    filename = models.CharField(max_length=255, blank=True, default="")
    content_type = models.CharField(max_length=255, blank=True, default="")
    size_bytes = models.PositiveBigIntegerField(default=0)
    duration_ms = models.PositiveIntegerField(null=True, blank=True)
    content = models.BinaryField(null=True, blank=True, editable=False)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.PENDING)
    error = models.CharField(max_length=300, blank=True, default="")
    fetch_attempts = models.PositiveSmallIntegerField(default=0)
    last_attempted_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [models.Index(fields=["status", "created_at"], name="core_oplia_status_created_idx")]

    def __str__(self):
        return f"Operations LINE attachment #{self.pk} {self.status}"
