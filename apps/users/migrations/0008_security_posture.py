import django.db.models.deletion
import django.utils.timezone
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("users", "0007_revoke_secretariat_admin"),
    ]

    operations = [
        migrations.CreateModel(
            name="AdminCodpesApproval",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                ("codpes", models.IntegerField()),
                (
                    "second_factor_kind",
                    models.CharField(
                        choices=[
                            ("out_of_band", "Aprovação fora de banda"),
                            ("admin_signature", "Assinatura de Administrador"),
                            ("admin_token", "Token administrativo de uso único"),
                        ],
                        max_length=32,
                    ),
                ),
                ("second_factor_hash", models.CharField(max_length=128)),
                (
                    "payload_hash",
                    models.CharField(blank=True, default="", max_length=64),
                ),
                (
                    "reason",
                    models.CharField(blank=True, default="", max_length=255),
                ),
                (
                    "approved_at",
                    models.DateTimeField(default=django.utils.timezone.now),
                ),
                ("expires_at", models.DateTimeField()),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                (
                    "approver",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="admin_codpes_approvals",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
            options={
                "db_table": "admin_codpes_approvals",
                "ordering": ["-approved_at"],
                "indexes": [
                    models.Index(
                        fields=["codpes", "expires_at"],
                        name="idx_admin_approval_codpes_exp",
                    ),
                ],
            },
        ),
        migrations.CreateModel(
            name="SecurityAccessLog",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                (
                    "event",
                    models.CharField(
                        choices=[
                            ("promotion_denied", "Promoção negada"),
                            ("promotion_granted", "Promoção concedida"),
                            ("approval_created", "Aprovação criada"),
                            ("privileged_access", "Acesso privilegiado"),
                            ("anomalous_access", "Acesso privilegiado anômalo"),
                            ("boot_verified", "Verificação de boot"),
                        ],
                        max_length=32,
                    ),
                ),
                ("codpes", models.IntegerField(blank=True, null=True)),
                ("path", models.CharField(blank=True, default="", max_length=255)),
                ("method", models.CharField(blank=True, default="", max_length=10)),
                (
                    "ip_address",
                    models.CharField(blank=True, default="", max_length=64),
                ),
                (
                    "detail",
                    models.CharField(blank=True, default="", max_length=255),
                ),
                (
                    "created_at",
                    models.DateTimeField(default=django.utils.timezone.now),
                ),
                (
                    "actor",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="security_access_logs",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
            options={
                "db_table": "security_access_logs",
                "ordering": ["-created_at"],
                "indexes": [
                    models.Index(
                        fields=["actor", "created_at"],
                        name="idx_sec_access_actor_created",
                    ),
                    models.Index(
                        fields=["event", "created_at"],
                        name="idx_sec_access_event_created",
                    ),
                ],
            },
        ),
    ]
