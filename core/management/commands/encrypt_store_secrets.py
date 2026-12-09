"""Backfill plaintext Store / SipReceptionDevice secrets into EncryptedTextField format."""

from django.core.management.base import BaseCommand
from django.db import connection, transaction

from core.fields import is_encrypted_value
from core.models import SipReceptionDevice, Store

STORE_SECRET_FIELDS = (
    "line_channel_secret",
    "line_channel_access_token",
    "sip_password",
)
SIP_DEVICE_SECRET_FIELDS = ("provisioning_password",)


class Command(BaseCommand):
    help = "Encrypt legacy plaintext secrets on Store and SipReceptionDevice (idempotent)."

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Count plaintext records without modifying the database.",
        )

    def _find_plaintext_ids(self, table: str, fields: tuple[str, ...]) -> dict[int, list[str]]:
        cols = ", ".join(fields)
        targets: dict[int, list[str]] = {}
        with connection.cursor() as cursor:
            cursor.execute(f"SELECT id, {cols} FROM {table}")
            for row in cursor.fetchall():
                pk = row[0]
                dirty = []
                for field_name, raw_val in zip(fields, row[1:]):
                    if raw_val and not is_encrypted_value(raw_val):
                        dirty.append(field_name)
                if dirty:
                    targets[pk] = dirty
        return targets

    def handle(self, *args, **options):
        dry_run = options["dry_run"]
        store_targets = self._find_plaintext_ids(Store._meta.db_table, STORE_SECRET_FIELDS)
        device_targets = self._find_plaintext_ids(
            SipReceptionDevice._meta.db_table, SIP_DEVICE_SECRET_FIELDS
        )

        if dry_run:
            self.stdout.write(
                f"[dry-run] plaintext records found: Store={len(store_targets)}, "
                f"SipReceptionDevice={len(device_targets)}"
            )
            return

        updated_stores = 0
        updated_devices = 0
        with transaction.atomic():
            for pk, fields in store_targets.items():
                obj = Store.objects.get(pk=pk)
                obj.save(update_fields=fields)
                updated_stores += 1
            for pk, fields in device_targets.items():
                obj = SipReceptionDevice.objects.get(pk=pk)
                obj.save(update_fields=fields)
                updated_devices += 1

        self.stdout.write(
            f"Encrypted plaintext records: Store={updated_stores}, "
            f"SipReceptionDevice={updated_devices}"
        )
