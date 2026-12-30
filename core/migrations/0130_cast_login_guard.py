from django.db import migrations, models


def limit_wait(apps, editor):
    if editor.connection.vendor == "postgresql":
        editor.execute("SET LOCAL lock_timeout = '5s'")


def protect_previous_removals(apps, editor):
    # The first staging version recorded removals only in the admin history.
    db = editor.connection.alias
    logs = apps.get_model("admin", "LogEntry").objects.using(db)
    ids = logs.filter(
        content_type__app_label="core", content_type__model="cast",
        change_message__endswith=" cast.login.remove",
    ).values_list("object_id", flat=True)
    casts = apps.get_model("core", "Cast").objects.using(db)
    previous = casts.filter(pk__in=[int(pk) for pk in ids if pk and pk.isdecimal()])
    guard = apps.get_model("core", "CastLoginGuard")
    guard.objects.using(db).bulk_create([guard(cast_id=pk) for pk in previous.values_list("pk", flat=True)])


def refuse_guard_loss(apps, editor):
    if apps.get_model("core", "CastLoginGuard").objects.using(editor.connection.alias).exists():
        raise RuntimeError("Keep cast login guards when rolling back application code.")


class Migration(migrations.Migration):
    dependencies = [("core", "0129_line_rollback_guard"), ("admin", "0003_logentry_add_action_flag_choices")]
    operations = [
        migrations.RunPython(limit_wait, migrations.RunPython.noop),
        migrations.CreateModel(
            name="CastLoginGuard",
            fields=[("cast", models.OneToOneField(
                on_delete=models.CASCADE, primary_key=True, serialize=False, to="core.cast",
            ))],
        ),
        # Do not roll back the protection table when rolling back application code.
        migrations.RunPython(protect_previous_removals, refuse_guard_loss),
    ]
