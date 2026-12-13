from django.db import migrations, models


def preserve_current_eligibility(apps, schema_editor):
    Course = apps.get_model("core", "Course")
    Cast = apps.get_model("core", "Cast")
    database = schema_editor.connection.alias
    for store_id in Course.objects.using(database).values_list("store_id", flat=True).distinct():
        cast_ids = set(Cast.objects.using(database).filter(
            store_id=store_id, is_booking_queue=False,
        ).values_list("pk", flat=True))
        for course in Course.objects.using(database).filter(store_id=store_id).prefetch_related("target_casts"):
            targets = {cast.pk for cast in course.target_casts.all()}
            course.excluded_cast_ids = sorted(cast_ids - targets) if targets else []
            course.save(using=database, update_fields=["excluded_cast_ids"])


class Migration(migrations.Migration):
    dependencies = [("core", "0119_allow_negative_accounting_unpaid")]
    operations = [
        migrations.AddField(
            model_name="course",
            name="excluded_cast_ids",
            field=models.JSONField(blank=True, default=None, null=True),
        ),
        migrations.RunPython(preserve_current_eligibility, migrations.RunPython.noop),
    ]
