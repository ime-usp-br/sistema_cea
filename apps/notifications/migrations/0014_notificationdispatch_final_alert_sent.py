from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("notifications", "0013_notification_catalog_and_retry"),
    ]

    operations = [
        migrations.AddField(
            model_name="notificationdispatch",
            name="final_alert_sent",
            field=models.BooleanField(default=False),
        ),
    ]
