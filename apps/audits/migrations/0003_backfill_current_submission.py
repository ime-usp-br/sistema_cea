from django.db import migrations


def mark_current(apps, schema_editor):
    DatasetAuditSubmission = apps.get_model("audits", "DatasetAuditSubmission")
    application_ids = (
        DatasetAuditSubmission.objects.values_list("application_id", flat=True)
        .distinct()
    )
    for application_id in application_ids:
        submissions = list(
            DatasetAuditSubmission.objects.filter(application_id=application_id)
            .order_by("-submitted_at", "-pk")
        )
        if not submissions:
            continue
        current = submissions[0]
        DatasetAuditSubmission.objects.filter(
            application_id=application_id
        ).exclude(pk=current.pk).update(
            is_current=False, current_unique_lock=None
        )
        DatasetAuditSubmission.objects.filter(pk=current.pk).update(
            is_current=True, current_unique_lock=application_id
        )


def noop(apps, schema_editor):
    return None


class Migration(migrations.Migration):
    dependencies = [
        ("audits", "0002_datasetauditsubmission_current_unique_lock_and_more")
    ]
    operations = [migrations.RunPython(mark_current, reverse_code=noop)]
