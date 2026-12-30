import os
import re
from datetime import timedelta
from pathlib import Path
from django.core.exceptions import ImproperlyConfigured
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

_deployment_environment = os.getenv("DJANGO_ENV", "").strip().lower()
IS_STAGING = _deployment_environment == "staging"
IS_PRODUCTION = "DYNO" in os.environ or _deployment_environment == "production"

SECRET_KEY = os.getenv("DJANGO_SECRET_KEY", "")
if IS_PRODUCTION and not SECRET_KEY:
    raise ImproperlyConfigured("DJANGO_SECRET_KEY is required in production")
if not SECRET_KEY:
    SECRET_KEY = "dev-secret-key"

# アプリ層 DB 暗号化キー（Fernet キー、カンマ区切りで複数指定してローテーション可能）。
ROOMINK_FIELD_ENCRYPTION_KEY = os.getenv("ROOMINK_FIELD_ENCRYPTION_KEY", "")

DEBUG = False if IS_PRODUCTION else os.getenv("DJANGO_DEBUG", "1") == "1"

# Cloudflare が付与する秘密ヘッダーを検証し、Heroku の既知URLへの
# 直アクセスをアプリケーション層で拒否する。段階導入のため、既存環境は
# 明示的に有効化するまで従来どおりに動作する。
CLOUDFLARE_ORIGIN_LOCK_ENABLED = os.getenv("CLOUDFLARE_ORIGIN_LOCK_ENABLED", "0") == "1"
CLOUDFLARE_ORIGIN_SECRET = os.getenv("CLOUDFLARE_ORIGIN_SECRET", "")
CLOUDFLARE_ORIGIN_SECRET_NEXT = os.getenv("CLOUDFLARE_ORIGIN_SECRET_NEXT", "")
if CLOUDFLARE_ORIGIN_LOCK_ENABLED and not CLOUDFLARE_ORIGIN_SECRET.strip():
    raise ImproperlyConfigured(
        "CLOUDFLARE_ORIGIN_SECRET is required when CLOUDFLARE_ORIGIN_LOCK_ENABLED=1"
    )

_allowed_hosts_env = os.getenv("DJANGO_ALLOWED_HOSTS", "")
if _allowed_hosts_env:
    ALLOWED_HOSTS = [h.strip() for h in _allowed_hosts_env.split(",") if h.strip()]
elif IS_STAGING:
    ALLOWED_HOSTS = (
        ["api-staging.roomink.net"]
        if "DYNO" in os.environ
        else ["localhost", "127.0.0.1", "0.0.0.0", "api-staging.roomink.net"]
    )
elif "DYNO" in os.environ:
    ALLOWED_HOSTS = []
else:
    ALLOWED_HOSTS = [
        "localhost",
        "127.0.0.1",
        "0.0.0.0",
        ".ngrok-free.dev",
        ".ngrok-free.app",
    ]
if "DYNO" in os.environ and not IS_STAGING:
    for _prod_host in ("roomink-0315e6e58623.herokuapp.com", "api.roomink.net"):
        if _prod_host not in ALLOWED_HOSTS:
            ALLOWED_HOSTS.append(_prod_host)

# Heroku / reverse proxy 配下の公開URLを正しく復元する。
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
USE_X_FORWARDED_HOST = True
SECURE_SSL_REDIRECT = IS_PRODUCTION
SECURE_HSTS_SECONDS = int(os.getenv("DJANGO_SECURE_HSTS_SECONDS", "31536000" if IS_PRODUCTION else "0"))
SECURE_HSTS_INCLUDE_SUBDOMAINS = os.getenv("DJANGO_SECURE_HSTS_INCLUDE_SUBDOMAINS", "0") == "1"
SECURE_HSTS_PRELOAD = os.getenv("DJANGO_SECURE_HSTS_PRELOAD", "0") == "1"
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "strict-origin-when-cross-origin"
SECURE_CROSS_ORIGIN_OPENER_POLICY = "same-origin"
X_FRAME_OPTIONS = "DENY"

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "simple": {"format": "[%(asctime)s] %(levelname)s %(name)s: %(message)s"},
    },
    "handlers": {
        "console": {"class": "logging.StreamHandler", "formatter": "simple"},
    },
    "root": {"handlers": ["console"], "level": os.getenv("DJANGO_LOG_LEVEL", "INFO")},
    "loggers": {
        "django.server": {"handlers": ["console"], "level": "INFO", "propagate": False},
        "core": {"handlers": ["console"], "level": os.getenv("DJANGO_LOG_LEVEL", "INFO"), "propagate": False},
    },
}

# SENTRY_DSN を明示設定した環境だけで有効になる。未設定時は外部通信しない。
from config.monitoring import initialize_sentry

SENTRY_ENABLED = initialize_sentry()

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",

    # third-party
    "rest_framework",
    "corsheaders",
    "django_filters",
    "drf_spectacular",
    "axes",

    # local
    "core",
]

MIDDLEWARE = [
    "core.middleware.ApiNoStoreMiddleware",
    "corsheaders.middleware.CorsMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "core.middleware.CloudflareOriginLockMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "axes.middleware.AxesMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

# --- CORS (Vue dev server etc.) ---
_cors_env = os.getenv("DJANGO_CORS_ALLOWED_ORIGINS", "")
if _cors_env:
    CORS_ALLOWED_ORIGINS = [o.strip() for o in _cors_env.split(",") if o.strip()]
elif IS_STAGING:
    CORS_ALLOWED_ORIGINS = (
        ["https://staging.roomink.net"]
        if "DYNO" in os.environ
        else ["http://localhost:5173", "http://127.0.0.1:5173", "https://staging.roomink.net"]
    )
elif "DYNO" in os.environ:
    CORS_ALLOWED_ORIGINS = [
        "https://roomink-0315e6e58623.herokuapp.com",
        "https://roomink.netlify.app",
        "https://app.roomink.net",
    ]
else:
    CORS_ALLOWED_ORIGINS = [
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "https://roomink-0315e6e58623.herokuapp.com",
        "https://roomink.netlify.app",
        "https://app.roomink.net",
    ]
CORS_ALLOW_CREDENTIALS = True
CORS_ALLOW_HEADERS = [
    "accept",
    "authorization",
    "content-type",
    "origin",
    "x-csrftoken",
    "x-requested-with",
    "x-roomink-store",
    "x-roomink-call",
]

# --- CSRF ---
_csrf_env = os.getenv("DJANGO_CSRF_TRUSTED_ORIGINS", "")
if _csrf_env:
    CSRF_TRUSTED_ORIGINS = [o.strip() for o in _csrf_env.split(",") if o.strip()]
elif IS_STAGING:
    CSRF_TRUSTED_ORIGINS = (
        ["https://staging.roomink.net"]
        if "DYNO" in os.environ
        else ["http://localhost:5173", "http://127.0.0.1:5173", "https://staging.roomink.net"]
    )
elif "DYNO" in os.environ:
    CSRF_TRUSTED_ORIGINS = []
else:
    CSRF_TRUSTED_ORIGINS = [
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    ]
if "DYNO" in os.environ and not IS_STAGING:
    for _prod_origin in (
        "https://roomink-0315e6e58623.herokuapp.com",
        "https://roomink.netlify.app",
        "https://app.roomink.net",
    ):
        if _prod_origin not in CSRF_TRUSTED_ORIGINS:
            CSRF_TRUSTED_ORIGINS.append(_prod_origin)

# --- Cross-origin cookie settings (for Amplify ↔ App Runner) ---
if _cors_env or IS_PRODUCTION:
    SESSION_COOKIE_SAMESITE = "None"
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SAMESITE = "None"
    CSRF_COOKIE_SECURE = True

SESSION_COOKIE_HTTPONLY = True

# --- DRF minimal ---
REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "rest_framework.authentication.SessionAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": [
        "rest_framework.permissions.IsAuthenticated",
    ],
    "DEFAULT_FILTER_BACKENDS": [
        "django_filters.rest_framework.DjangoFilterBackend",
        "rest_framework.filters.OrderingFilter",
        "rest_framework.filters.SearchFilter",
    ],
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    "DEFAULT_PAGINATION_CLASS": "rest_framework.pagination.LimitOffsetPagination",
    "PAGE_SIZE": 200,
    "DEFAULT_THROTTLE_RATES": {
        "auth_login": "30/hour",
        "customer_login": "30/hour",
        "public_booking_verification": "10/hour",
        "public_booking_confirm": "30/hour",
    },
    # Heroku / Netlify proxy one hop behind the client. This prevents a caller
    # supplied left-most X-Forwarded-For value from becoming the throttle key.
    "NUM_PROXIES": 1,
}

# django-axes stores failures in the shared database, so lockouts stay
# consistent across processes without introducing a paid Redis dependency.
AUTHENTICATION_BACKENDS = [
    "axes.backends.AxesStandaloneBackend",
    "django.contrib.auth.backends.ModelBackend",
]
AXES_FAILURE_LIMIT = 5
AXES_COOLOFF_TIME = timedelta(minutes=15)
AXES_RESET_ON_SUCCESS = True
AXES_LOCKOUT_PARAMETERS = [["username", "ip_address"]]
# Heroku appends the address it observed to the right side of
# X-Forwarded-For. Prefer that value over the dyno-facing REMOTE_ADDR; the
# latter changes between routers and would let repeated failures evade the
# lockout. A caller-supplied X-Forwarded-For value can only appear to its left.
AXES_CLIENT_IP_CALLABLE = "core.security.axes_client_ip_address"
AXES_COOLOFF_MESSAGE = "ログイン試行が多すぎます。15分後にもう一度お試しください。"
AXES_LOCKOUT_CALLABLE = "core.security.axes_lockout_response"

SPECTACULAR_SETTINGS = {
    "TITLE": "Roomink API",
    "VERSION": "0.1.0",
    "ENUM_NAME_OVERRIDES": {
        "EndDayOffsetEnum": "core.models.DAY_OFFSET_CHOICES",
        "ShiftRequestStatusEnum": "core.models.ShiftRequest.Status",
        "OrderStatusEnum": "core.models.Order.Status",
        "CallLogStatusEnum": "core.models.CallLog.Status",
        "SmsLogStatusEnum": "core.models.SmsLog.Status",
        "LineNotificationStatusEnum": "core.models.LineNotificationLog.Status",
        "DailySettlementStatusEnum": "core.models.DailySettlement.Status",
        "CastDailyCheckoutStatusEnum": "core.models.CastDailyCheckout.Status",
        "CastAdjustmentStatusEnum": "core.models.CastAdjustment.Status",
        "CastNoteStatusEnum": "core.models.CastNote.Status",
        "ShiftConfirmNotificationStatusEnum": "core.models.ShiftConfirmNotificationLog.Status",
        "OperatorRoleEnum": [("staff", "スタッフ"), ("manager", "マネージャー")],
        "OperatorRoleInputEnum": ["staff", "manager"],
    },
}

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"

# --- Database ---
# DATABASE_URL があれば Postgres（Heroku等）、なければ個別環境変数 or sqlite3
DATABASE_URL = os.getenv("DATABASE_URL")

if DATABASE_URL:
    import urllib.parse
    url = urllib.parse.urlparse(DATABASE_URL)
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": url.path.lstrip("/"),
            "USER": url.username or "",
            "PASSWORD": url.password or "",
            "HOST": url.hostname or "localhost",
            "PORT": url.port or 5432,
            "CONN_MAX_AGE": int(os.getenv("DJANGO_CONN_MAX_AGE", "60")),
            "CONN_HEALTH_CHECKS": True,
        }
    }
elif os.getenv("USE_POSTGRES", "0") == "1":
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": os.getenv("POSTGRES_DB", "roomink"),
            "USER": os.getenv("POSTGRES_USER", "roomink"),
            "PASSWORD": os.getenv("POSTGRES_PASSWORD", "roomink"),
            "HOST": os.getenv("POSTGRES_HOST", "localhost"),
            "PORT": os.getenv("POSTGRES_PORT", "5432"),
        }
    }
else:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": os.getenv("SQLITE_PATH", BASE_DIR / "db.sqlite3"),
        }
    }

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "ja"
TIME_ZONE = "Asia/Tokyo"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STORAGES = {
    "staticfiles": {
        "BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage",
    },
}
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# --- Cache (shared across Gunicorn workers in production/staging) ---
# Production/staging use DatabaseCache (table created by Procfile release command)
# so DRF throttles stay consistent across workers without requiring paid Redis.
if IS_PRODUCTION and os.getenv("DJANGO_USE_LOCMEM_CACHE", "0") != "1":
    CACHES = {
        "default": {
            "BACKEND": "django.core.cache.backends.db.DatabaseCache",
            "LOCATION": "roomink_cache",
        }
    }
else:
    CACHES = {
        "default": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION": "roomink-local-cache",
        }
    }

# --- Transactional email (Web予約の店舗通知など) ---
# 本番は環境変数でSMTPを設定する。未設定環境では外部送信しない。
EMAIL_BACKEND = os.getenv(
    "DJANGO_EMAIL_BACKEND",
    "django.core.mail.backends.dummy.EmailBackend",
)
EMAIL_HOST = os.getenv("EMAIL_HOST", "")
EMAIL_PORT = int(os.getenv("EMAIL_PORT", "587"))
EMAIL_HOST_USER = os.getenv("EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = os.getenv("EMAIL_HOST_PASSWORD", "")
EMAIL_USE_TLS = os.getenv("EMAIL_USE_TLS", "1") == "1"
EMAIL_USE_SSL = os.getenv("EMAIL_USE_SSL", "0") == "1"
EMAIL_TIMEOUT = int(os.getenv("EMAIL_TIMEOUT", "10"))
DEFAULT_FROM_EMAIL = os.getenv("DEFAULT_FROM_EMAIL", "Roomink <no-reply@roomink.net>")

# --- Twilio Webhook signature validation ---
TWILIO_AUTH_TOKEN = os.getenv("TWILIO_AUTH_TOKEN", "")
TWILIO_ACCOUNT_SID = os.getenv("TWILIO_ACCOUNT_SID", "")
TWILIO_WORK_ACCOUNT_SID = os.getenv("TWILIO_WORK_ACCOUNT_SID", "")
TWILIO_WORK_AUTH_TOKEN = os.getenv("TWILIO_WORK_AUTH_TOKEN", "")
TWILIO_VOICE_API_KEY_SID = os.getenv("TWILIO_VOICE_API_KEY_SID", "")
TWILIO_VOICE_API_KEY_SECRET = os.getenv("TWILIO_VOICE_API_KEY_SECRET", "")
TWILIO_VOICE_PUSH_CREDENTIAL_SID = os.getenv("TWILIO_VOICE_PUSH_CREDENTIAL_SID", "")
WORK_VOICE_TEST_ENABLED = os.getenv("WORK_VOICE_TEST_ENABLED", "0") == "1"
WORK_VOICE_ROUTING_ENABLED = os.getenv("WORK_VOICE_ROUTING_ENABLED", "0") == "1"
WORK_VOICE_ENV = os.getenv("DJANGO_ENV", "").strip().lower()
WORK_VOICE_TEST_DEVICE_ID = os.getenv("WORK_VOICE_TEST_DEVICE_ID", "")
WORK_VOICE_TEST_STORE_ID = os.getenv("WORK_VOICE_TEST_STORE_ID", "")
WORK_VOICE_TEST_NUMBER = os.getenv("WORK_VOICE_TEST_NUMBER", "")
WORK_VOICE_DEMO_ENABLED = os.getenv("WORK_VOICE_DEMO_ENABLED", "0") == "1"
WORK_VOICE_DEMO_STORE_ID = os.getenv("WORK_VOICE_DEMO_STORE_ID", "")
WORK_VOICE_DEMO_USERNAMES = tuple(filter(None, (
    name.strip() for name in os.getenv("WORK_VOICE_DEMO_USERNAMES", "").split(",")
)))
WORK_VOICE_DEMO_FROM_NUMBER = os.getenv("WORK_VOICE_DEMO_FROM_NUMBER", "")
TWILIO_FROM_PHONE = os.getenv("TWILIO_FROM_PHONE", "").strip()
TWILIO_SIP_CREDENTIAL_LIST_SID = os.getenv(
    "TWILIO_SIP_CREDENTIAL_LIST_SID",
    "CL61459635521ae572c76b9d689df74f7a",
)
TWILIO_SIP_REGISTRATION_DOMAIN_SID = os.getenv(
    "TWILIO_SIP_REGISTRATION_DOMAIN_SID", ""
).strip()
TWILIO_SIP_URI = os.getenv(
    "TWILIO_SIP_URI",
    "roomink-reception@roomink-reception.sip.twilio.com",
).strip()
TWILIO_BYOC_TRUNK_SID = os.getenv("TWILIO_BYOC_TRUNK_SID", "").strip()
TWILIO_BYOC_TERMINATION_DOMAIN_SID = os.getenv(
    "TWILIO_BYOC_TERMINATION_DOMAIN_SID", ""
).strip()
TWILIO_BYOC_TERMINATION_DOMAIN_NAME = os.getenv(
    "TWILIO_BYOC_TERMINATION_DOMAIN_NAME",
    "roomink-reception.sip.twilio.com",
).strip().lower()
TWILIO_BYOC_CREDENTIAL_LIST_SID = os.getenv(
    "TWILIO_BYOC_CREDENTIAL_LIST_SID", ""
).strip()
TWILIO_BYOC_IP_ACCESS_CONTROL_LIST_SID = os.getenv(
    "TWILIO_BYOC_IP_ACCESS_CONTROL_LIST_SID", ""
).strip()
TWILIO_WEBHOOK_PUBLIC_BASE_URL = os.getenv("TWILIO_WEBHOOK_PUBLIC_BASE_URL", "").rstrip("/")
TWILIO_WEBHOOK_ALLOW_UNSIGNED = os.getenv("TWILIO_WEBHOOK_ALLOW_UNSIGNED", "0") == "1"

# --- Customer account invitation / SMS delivery ---
FRONTEND_URL = os.getenv("FRONTEND_URL", "").rstrip("/")
RESERVATION_LINK_BASE_URL = os.getenv(
    "RESERVATION_LINK_BASE_URL",
    FRONTEND_URL,
).rstrip("/")
SMS_DUMMY_MODE = os.getenv("SMS_DUMMY_MODE", "0") == "1"

# Staging must be isolated and must never send a real customer SMS by accident.
PUBLIC_BOOKING_TEST_CODE = os.getenv("PUBLIC_BOOKING_TEST_CODE", "").strip()
if IS_STAGING:
    if not FRONTEND_URL or not RESERVATION_LINK_BASE_URL:
        raise ImproperlyConfigured(
            "FRONTEND_URL and RESERVATION_LINK_BASE_URL are required in staging"
        )
    if any(
        production_host in url
        for production_host in ("app.roomink.net", "r.roomink.net")
        for url in (FRONTEND_URL, RESERVATION_LINK_BASE_URL)
    ):
        raise ImproperlyConfigured("staging URLs must not point to production")
    if not SMS_DUMMY_MODE:
        raise ImproperlyConfigured("SMS_DUMMY_MODE=1 is required in staging")
    if PUBLIC_BOOKING_TEST_CODE and not re.fullmatch(r"\d{6}", PUBLIC_BOOKING_TEST_CODE):
        raise ImproperlyConfigured("PUBLIC_BOOKING_TEST_CODE must be exactly 6 digits")
elif PUBLIC_BOOKING_TEST_CODE:
    raise ImproperlyConfigured(
        "PUBLIC_BOOKING_TEST_CODE is allowed only when DJANGO_ENV=staging"
    )

# --- Roomink support assistant ---
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "")
OPENAI_SUPPORT_MODEL = os.getenv("OPENAI_SUPPORT_MODEL", "gpt-5-mini")
OPENAI_SUPPORT_API_URL = os.getenv(
    "OPENAI_SUPPORT_API_URL",
    "https://api.openai.com/v1/responses",
)
SUPPORT_SLACK_WEBHOOK_URL = os.getenv("SUPPORT_SLACK_WEBHOOK_URL", "")
SUPPORT_AUTO_REPLY_ENABLED = os.getenv("SUPPORT_AUTO_REPLY_ENABLED", "0") == "1"
SUPPORT_AUTO_REPLY_DELAY_MINUTES = int(os.getenv("SUPPORT_AUTO_REPLY_DELAY_MINUTES", "30"))

# --- LINE Messaging API ---
LINE_CHANNEL_ACCESS_TOKEN = os.getenv("LINE_CHANNEL_ACCESS_TOKEN", "")
LINE_CHANNEL_SECRET = os.getenv("LINE_CHANNEL_SECRET", "")

# --- Roomink operations LINE inbox ---
# This is intentionally separate from every store's LINE integration.  It is a
# read-only inbox for the Roomink operator and Codex; it never replies to users.
OPERATIONS_LINE_INBOX_ENABLED = os.getenv("OPERATIONS_LINE_INBOX_ENABLED", "0") == "1"
OPERATIONS_LINE_INBOX_CHANNEL_ACCESS_TOKEN = os.getenv(
    "OPERATIONS_LINE_INBOX_CHANNEL_ACCESS_TOKEN", ""
)
OPERATIONS_LINE_INBOX_CHANNEL_SECRET = os.getenv(
    "OPERATIONS_LINE_INBOX_CHANNEL_SECRET", ""
)
OPERATIONS_LINE_INBOX_READ_TOKEN = os.getenv("OPERATIONS_LINE_INBOX_READ_TOKEN", "")
OPERATIONS_LINE_INBOX_RETENTION_DAYS = int(
    os.getenv("OPERATIONS_LINE_INBOX_RETENTION_DAYS", "30")
)
OPERATIONS_LINE_INBOX_MAX_ATTACHMENT_BYTES = int(
    os.getenv("OPERATIONS_LINE_INBOX_MAX_ATTACHMENT_BYTES", str(50 * 1024 * 1024))
)
