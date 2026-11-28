from django.conf import settings
from django.db import models


class FinancialExportAuditLog(models.Model):
    """Trilha de exportações financeiras (CSV/XLSX) — RN-036/LGPD."""

    class ExportFormat(models.TextChoices):
        CSV = "csv", "CSV"
        XLSX = "xlsx", "XLSX"

    class ReportType(models.TextChoices):
        FINANCIAL = "financial", "Financeiro"
        AUDIT = "audit", "Auditoria"

    report_type = models.CharField(
        max_length=20,
        choices=ReportType.choices,
        default=ReportType.FINANCIAL,
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="financial_export_logs",
    )
    export_format = models.CharField(max_length=10, choices=ExportFormat.choices)
    term = models.ForeignKey(
        "terms.AcademicTerm",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="financial_export_logs",
    )
    filters = models.JSONField(null=True, blank=True)
    row_count = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "financial_export_audit_logs"
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"Exportação {self.export_format} ({self.row_count} linhas)"
