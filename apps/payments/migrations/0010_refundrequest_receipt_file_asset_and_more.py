from django.conf import settings
from django.db import migrations, models
from django.db.models import F, Q


def backfill_refund_active_lock(apps, schema_editor):
    RefundRequest = apps.get_model("payments", "RefundRequest")
    active_statuses = ["requested", "approved"]

    duplicates = (
        RefundRequest.objects.filter(status__in=active_statuses)
        .values("application_id")
        .annotate(total=models.Count("pk"))
        .filter(total__gt=1)
        .order_by("application_id")
    )
    duplicate_report = [
        f"inscrição {row['application_id']}: {row['total']} solicitações ativas"
        for row in duplicates
    ]
    if duplicate_report:
        raise RuntimeError(
            "Migração abortada: mais de uma solicitação de reembolso ativa "
            "por inscrição. Resolva manualmente antes de aplicar:\n"
            + "\n".join(duplicate_report)
        )

    invalid_denied = RefundRequest.objects.filter(status="denied").filter(
        Q(denial_reason__isnull=True) | Q(denied_at__isnull=True)
    )
    invalid_approved = RefundRequest.objects.filter(status="approved").filter(
        approved_at__isnull=True
    )
    invalid_executed = RefundRequest.objects.filter(status="executed").filter(
        Q(approved_at__isnull=True)
        | Q(executed_at__isnull=True)
        | Q(receipt_file_asset__isnull=True)
    )
    violations: list[str] = []
    for label, queryset in (
        ("denied sem fundamento/data", invalid_denied),
        ("approved sem approved_at", invalid_approved),
        ("executed sem aprovação/data/comprovante", invalid_executed),
    ):
        ids = list(queryset.values_list("pk", flat=True))
        if ids:
            violations.append(f"{label}: {ids}")
    if violations:
        raise RuntimeError(
            "Migração abortada: solicitações de reembolso inconsistentes com "
            "os novos campos obrigatórios:\n" + "\n".join(violations)
        )

    RefundRequest.objects.filter(status__in=active_statuses).update(
        active_refund_lock=F("application_id")
    )


def clear_refund_active_lock(apps, schema_editor):
    RefundRequest = apps.get_model("payments", "RefundRequest")
    RefundRequest.objects.update(active_refund_lock=None)


class Migration(migrations.Migration):
    dependencies = [
        ("files", "0001_initial"),
        ("payments", "0009_remove_paymentinstrument_chk_payment_instruments_settled_lock_and_more"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name="refundrequest",
            name="active_refund_lock",
            field=models.BigIntegerField(blank=True, null=True, unique=True),
        ),
        migrations.AddField(
            model_name="refundrequest",
            name="denial_reason",
            field=models.TextField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="refundrequest",
            name="denied_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="refundrequest",
            name="denied_by",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=models.deletion.SET_NULL,
                related_name="refund_requests_denied",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AddField(
            model_name="refundrequest",
            name="receipt_file_asset",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=models.deletion.PROTECT,
                related_name="refund_requests",
                to="files.fileasset",
            ),
        ),
        migrations.RunPython(
            backfill_refund_active_lock,
            reverse_code=clear_refund_active_lock,
        ),
        migrations.AddConstraint(
            model_name="refundrequest",
            constraint=models.CheckConstraint(
                condition=(
                    Q(status="requested")
                    | Q(status="approved", approved_at__isnull=False)
                    | Q(
                        status="executed",
                        approved_at__isnull=False,
                        executed_at__isnull=False,
                        receipt_file_asset__isnull=False,
                    )
                    | Q(
                        status="denied",
                        denial_reason__isnull=False,
                        denied_at__isnull=False,
                    )
                ),
                name="chk_refund_requests_status_fields",
            ),
        ),
        migrations.AddConstraint(
            model_name="refundrequest",
            constraint=models.CheckConstraint(
                condition=(
                    Q(
                        status__in=["requested", "approved"],
                        active_refund_lock=F("application_id"),
                    )
                    | (
                        ~Q(status__in=["requested", "approved"])
                        & Q(active_refund_lock__isnull=True)
                    )
                ),
                name="chk_refund_requests_active_lock",
            ),
        ),
    ]
