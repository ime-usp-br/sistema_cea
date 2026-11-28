from django.db import migrations


def backfill(apps, schema_editor):
    PixWebhookEvent = apps.get_model("pix", "PixWebhookEvent")
    PixWebhookEvent.objects.filter(processed=True).update(
        processing_state="confirmed"
    )
    PixWebhookEvent.objects.filter(processed=False).update(
        processing_state="received"
    )


def noop(apps, schema_editor):
    return None


class Migration(migrations.Migration):
    dependencies = [("pix", "0002_pixwebhookevent_processing_state_and_more")]
    operations = [migrations.RunPython(backfill, reverse_code=noop)]
