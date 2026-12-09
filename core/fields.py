"""Application-layer encrypted Django model fields using Fernet."""

import base64
import hashlib

from cryptography.fernet import Fernet, MultiFernet
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.db import models

ENC_PREFIX = "enc:v1:"


def is_encrypted_value(value) -> bool:
    return isinstance(value, str) and value.startswith(ENC_PREFIX)


def _build_fernet() -> MultiFernet:
    raw_keys = getattr(settings, "ROOMINK_FIELD_ENCRYPTION_KEY", "") or ""
    keys = [k.strip() for k in raw_keys.split(",") if k.strip()]
    if keys:
        return MultiFernet([Fernet(k.encode("ascii")) for k in keys])
    if getattr(settings, "IS_PRODUCTION", False):
        raise ImproperlyConfigured(
            "ROOMINK_FIELD_ENCRYPTION_KEY is required in production"
        )
    digest = hashlib.sha256(str(settings.SECRET_KEY).encode("utf-8")).digest()
    fallback_key = base64.urlsafe_b64encode(digest)
    return MultiFernet([Fernet(fallback_key)])


def encrypt_value(value):
    if value is None or value == "":
        return value
    text = str(value)
    if is_encrypted_value(text):
        return text
    token = _build_fernet().encrypt(text.encode("utf-8")).decode("ascii")
    return f"{ENC_PREFIX}{token}"


def decrypt_value(value):
    if value is None or value == "":
        return value
    text = str(value)
    if not is_encrypted_value(text):
        # Backward-compatible read for legacy plaintext records prior to backfill.
        return text
    token = text[len(ENC_PREFIX):].encode("ascii")
    return _build_fernet().decrypt(token).decode("utf-8")


class EncryptedTextField(models.TextField):
    """TextField that encrypts values at rest with Fernet while keeping plaintext read compatibility."""

    def from_db_value(self, value, expression, connection):
        return decrypt_value(value)

    def to_python(self, value):
        value = super().to_python(value)
        return decrypt_value(value)

    def get_prep_value(self, value):
        value = super().get_prep_value(value)
        return encrypt_value(value)
