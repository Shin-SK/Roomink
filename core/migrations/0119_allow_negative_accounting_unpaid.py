from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("core", "0118_encrypt_store_and_sip_secrets")]

    operations = [
        migrations.AlterField(
            model_name="castaccountingconfirmation",
            name="unpaid_amount",
            field=models.IntegerField(blank=True, null=True),
        ),
    ]
