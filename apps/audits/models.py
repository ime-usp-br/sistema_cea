from urllib.parse import urlparse

from django.conf import settings
from django.db import models

_ALLOWED_EXTERNAL_LINK_SCHEMES = frozenset({"http", "https"})


class DatasetAuditSubmission(models.Model):
    """Submissão de dados para auditoria (Fluxo do Docente)."""

    class Channel(models.TextChoices):
        FILE = "file", "Arquivo"
        EXTERNAL_LINK = "external_link", "Link externo"

    class State(models.TextChoices):
        SUBMITTED = "submitted", "Enviada"
        NEEDS_CORRECTION = "needs_correction", "Correção necessária"
        APPROVED = "approved", "Aprovada"
        REJECTED = "rejected", "Rejeitada"

    application = models.ForeignKey(
        "applications.ServiceApplication",
        on_delete=models.RESTRICT,
        related_name="audit_submissions",
    )
    submitted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="audit_submissions",
    )
    submission_channel = models.CharField(max_length=20, choices=Channel.choices)
    file_asset = models.ForeignKey(
        "files.FileAsset",
        on_delete=models.RESTRICT,
        null=True,
        blank=True,
        related_name="audit_submissions",
    )
    external_url = models.CharField(max_length=2048, null=True, blank=True)
    external_link_declaration = models.BooleanField(default=False)
    desidentification_declared = models.BooleanField(default=False)
    is_current = models.BooleanField(default=False)
    current_unique_lock = models.BigIntegerField(null=True, blank=True, unique=True)
    note = models.TextField(null=True, blank=True)
    state = models.CharField(max_length=30, choices=State.choices, default=State.SUBMITTED)
    submitted_at = models.DateTimeField(auto_now_add=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "dataset_audit_submissions"
        ordering = ["-submitted_at"]
        indexes = [
            models.Index(
                fields=["state", "submitted_at"],
                name="idx_audit_sub_state_submitted",
            ),
        ]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(submission_channel__in=["file", "external_link"]),
                name="chk_audit_submissions_channel",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(
                        submission_channel="file",
                        file_asset__isnull=False,
                        external_url__isnull=True,
                    )
                    | models.Q(
                        submission_channel="external_link",
                        external_url__isnull=False,
                        file_asset__isnull=True,
                        external_link_declaration=True,
                    )
                ),
                name="chk_audit_submissions_single_channel",
            ),
            models.CheckConstraint(
                condition=models.Q(
                    state__in=[
                        "submitted",
                        "needs_correction",
                        "approved",
                        "rejected",
                    ]
                ),
                name="chk_audit_submissions_state",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(
                        is_current=True,
                        current_unique_lock=models.F("application_id"),
                    )
                    | models.Q(
                        is_current=False,
                        current_unique_lock__isnull=True,
                    )
                ),
                name="chk_audit_submissions_current_lock",
            ),
            models.UniqueConstraint(
                fields=["application"],
                condition=models.Q(is_current=True),
                name="uq_audit_submissions_current_per_application",
            ),
        ]

    def __str__(self) -> str:
        return f"Submissão #{self.pk} ({self.submission_channel})"

    @property
    def safe_external_url(self) -> str:
        """URL externa apenas com esquema http/https (DTC-010).

        Links importados do legado podem conter esquemas perigosos
        (``javascript:``, ``data:``); a ficha só renderiza http/https.
        """
        url = (self.external_url or "").strip()
        if not url:
            return ""
        try:
            scheme = urlparse(url).scheme.lower()
        except ValueError:
            return ""
        return url if scheme in _ALLOWED_EXTERNAL_LINK_SCHEMES else ""


class DatasetAuditReview(models.Model):
    """Revisão docente de uma submissão de auditoria."""

    class Outcome(models.TextChoices):
        APPROVED = "approved", "Aprovado"
        REJECTED = "rejected", "Rejeitado"
        NEEDS_CORRECTION = "needs_correction", "Correção solicitada"

    submission = models.ForeignKey(
        DatasetAuditSubmission,
        on_delete=models.CASCADE,
        related_name="reviews",
    )
    reviewer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="audit_reviews",
    )
    outcome = models.CharField(max_length=20, choices=Outcome.choices)
    note = models.TextField(null=True, blank=True)
    revision_number = models.PositiveIntegerField(default=1)
    is_current = models.BooleanField(default=True)
    supersedes = models.ForeignKey(
        "self",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="superseded_by",
    )
    current_unique_lock = models.BigIntegerField(null=True, blank=True, unique=True)
    reviewed_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "dataset_audit_reviews"
        constraints = [
            models.UniqueConstraint(
                fields=["submission", "revision_number"],
                name="uq_dataset_audit_reviews_submission_revision",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(
                        is_current=True,
                        current_unique_lock=models.F("submission_id"),
                    )
                    | models.Q(
                        is_current=False,
                        current_unique_lock__isnull=True,
                    )
                ),
                name="chk_audit_reviews_current_lock",
            ),
            models.CheckConstraint(
                condition=models.Q(
                    outcome__in=["approved", "rejected", "needs_correction"]
                ),
                name="chk_audit_reviews_outcome",
            ),
        ]

    def __str__(self) -> str:
        return f"Revisão #{self.pk} ({self.outcome})"


class DatasetAuditResolution(models.Model):
    """Decisão administrativa da secretaria sobre auditoria rejeitada."""

    class Resolution(models.TextChoices):
        CONVERT_TO_CONSULTATION = "convert_to_consultation", "Converter em consulta"
        REJECT_APPLICATION = "reject_application", "Rejeitar inscrição"
        TRANSFER_TERM = "transfer_term", "Transferir de período"

    submission = models.ForeignKey(
        DatasetAuditSubmission,
        on_delete=models.CASCADE,
        related_name="resolutions",
    )
    application = models.ForeignKey(
        "applications.ServiceApplication",
        on_delete=models.RESTRICT,
        related_name="audit_resolutions",
    )
    target_term = models.ForeignKey(
        "terms.AcademicTerm",
        on_delete=models.RESTRICT,
        null=True,
        blank=True,
        related_name="audit_resolutions",
    )
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="audit_resolutions",
    )
    resolution = models.CharField(max_length=30, choices=Resolution.choices)
    note = models.TextField(null=True, blank=True)
    decided_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "dataset_audit_resolutions"
        constraints = [
            models.UniqueConstraint(
                fields=["submission"],
                name="uq_dataset_audit_resolutions_submission",
            ),
            models.CheckConstraint(
                condition=models.Q(
                    resolution__in=[
                        "convert_to_consultation",
                        "reject_application",
                        "transfer_term",
                    ]
                ),
                name="chk_audit_resolutions_resolution",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(resolution="transfer_term", target_term__isnull=False)
                    | models.Q(resolution="convert_to_consultation", target_term__isnull=True)
                    | models.Q(resolution="reject_application", target_term__isnull=True)
                ),
                name="chk_audit_resolutions_transfer_requires_term",
            ),
        ]

    def __str__(self) -> str:
        return f"Resolução #{self.pk} ({self.resolution})"
