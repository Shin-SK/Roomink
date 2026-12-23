from django.db import migrations, models


def enable_target(apps, schema_editor):
    apps.get_model("core", "Store").objects.using(schema_editor.connection.alias).filter(
        slug__in=["flagship", "flagship-staging"],
    ).update(room_handover_enabled=True)


class Migration(migrations.Migration):
    dependencies = [("core", "0123_monthly_deposit_refunds")]
    operations = [
        migrations.AddField("store", "room_handover_enabled",
                            models.BooleanField(default=False, db_default=False, editable=False)),
        migrations.AddField("shiftassignment", "acknowledged_shift_end",
                            models.DateTimeField(null=True, editable=False)),
        migrations.RunPython(enable_target, migrations.RunPython.noop),
    ]
