from django.db import migrations, models

CATALOG_VERSION = 1

TEMPLATE_CATALOG = {
    "account_created": False,
    "application_submitted_candidate": False,
    "application_submitted_center": False,
    "audit_selection_invitation": False,
    "bank_slip_generation_failure": False,
    "consultation_canceled": False,
    "consultation_scheduled": False,
    "dataset_correction_requested": False,
    "dataset_rejected_secretariat": False,
    "email_verification": False,
    "legacy_claim_code": False,
    "screening_canceled": False,
    "screening_scheduled": False,
    "dataset_approved": True,
    "dataset_rejected": True,
    "final_decision_approved_consultation": True,
    "final_decision_approved_project": True,
    "final_decision_not_approved": True,
    "screening_decision": True,
    "consultation_decision": True,
    "payment_created": True,
    "payment_confirmed": True,
    "overdue_payment_reminder": True,
    "payment_failure_regenerated": True,
    "payment_slip_regenerated": True,
    "service_modality_changed": True,
}


def seed_catalog(apps, schema_editor):
    NotificationTemplate = apps.get_model("notifications", "NotificationTemplate")
    for code, mandatory in TEMPLATE_CATALOG.items():
        NotificationTemplate.objects.filter(code=code).update(
            is_mandatory=mandatory,
            catalog_version=CATALOG_VERSION,
        )
    NotificationTemplate.objects.exclude(code__in=TEMPLATE_CATALOG).update(
        is_mandatory=False,
        catalog_version=CATALOG_VERSION,
    )


def unseed_catalog(apps, schema_editor):
    NotificationTemplate = apps.get_model("notifications", "NotificationTemplate")
    NotificationTemplate.objects.update(is_mandatory=False, catalog_version=0)


class Migration(migrations.Migration):
    dependencies = [
        ("notifications", "0012_seed_legacy_claim_code_template"),
    ]

    operations = [
        migrations.AddField(
            model_name="notificationtemplate",
            name="is_mandatory",
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name="notificationtemplate",
            name="catalog_version",
            field=models.PositiveIntegerField(default=0),
        ),
        migrations.AddField(
            model_name="notificationdispatch",
            name="next_retry_at",
            field=models.DateTimeField(null=True, blank=True),
        ),
        migrations.RunPython(seed_catalog, unseed_catalog),
    ]
