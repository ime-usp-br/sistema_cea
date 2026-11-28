import ipaddress
import re
from typing import Any
from urllib.parse import urlparse

from django.core.files.uploadedfile import UploadedFile
from django.db import transaction
from django.utils import timezone

from applications.models import ServiceApplication
from files.models import FileAsset
from files.services import create_file_asset
from payments.services import (
    APPLICATION_FEE_CONSULTATION,
    FeeCalculationService,
    record_application_event,
)
from terms.models import AcademicTerm

from .models import (
    DatasetAuditResolution,
    DatasetAuditReview,
    DatasetAuditSubmission,
)

MAX_DATASET_FILE_SIZE = 10 * 1024 * 1024

URL_MAX_LENGTH = 2048

_VALID_SUBMISSION_STATUSES = {
    ServiceApplication.LifecycleStatus.AWAITING_DATASET_SUBMISSION,
    ServiceApplication.LifecycleStatus.AWAITING_DATASET_CORRECTION,
}

_URL_PATH_SAFE_RE = re.compile(r"^[A-Za-z0-9._~:/?#\[\]@!$&'()*+,;=%-]*$")


class DatasetAuditError(ValueError):
    """Erro de domínio para falhas de validação no fluxo de auditoria."""


# Hostnames que nunca devem ser acessados via SSRF.
_FORBIDDEN_HOSTNAMES = {"localhost", "localhost.localdomain", "metadata.google.internal"}

# IPs/redes proibidos: loopback, link-local, privados e reservados (SSRF).
def _is_forbidden_ip(host: str) -> bool:
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    return (
        address.is_loopback
        or address.is_link_local
        or address.is_private
        or address.is_reserved
        or address.is_multicast
        or address.is_unspecified
    )


def _assert_host_not_forbidden(host: str) -> None:
    """Bloqueia hosts de loopback/IPs internos (proteção contra SSRF, TS-AUD-GAP-001)."""
    lower = host.lower()
    if lower in _FORBIDDEN_HOSTNAMES:
        raise DatasetAuditError(
            "A URL externa não pode apontar para endereços de rede internos."
        )
    if lower.endswith((".local", ".internal", ".localhost")):
        raise DatasetAuditError(
            "A URL externa não pode apontar para endereços de rede internos."
        )
    if _is_forbidden_ip(lower):
        raise DatasetAuditError(
            "A URL externa não pode apontar para endereços de rede internos."
        )


def validate_external_url(url: str) -> str:
    """Valida o formato seguro de uma URL externa (HTTP/HTTPS) (TS-AUD-006).

    Além do protocolo, bloqueia hosts de loopback/redes locais para mitigar
    Server-Side Request Forgery (TS-AUD-GAP-001).
    """
    if not isinstance(url, str) or not url:
        raise DatasetAuditError("A URL externa é obrigatória para o canal por link.")
    if len(url) > URL_MAX_LENGTH:
        raise DatasetAuditError("A URL externa excede o comprimento máximo permitido.")
    try:
        parsed = urlparse(url)
    except ValueError as exc:
        raise DatasetAuditError("URL externa malformada.") from exc
    scheme = (parsed.scheme or "").lower()
    if scheme not in {"http", "https"}:
        raise DatasetAuditError("A URL externa deve utilizar o protocolo HTTP ou HTTPS.")
    if not parsed.netloc:
        raise DatasetAuditError("A URL externa não possui um domínio válido.")
    host = parsed.hostname or ""
    _assert_host_not_forbidden(host)
    if not _URL_PATH_SAFE_RE.match(parsed.path or ""):
        raise DatasetAuditError("A URL externa contém caracteres inválidos.")
    return url


class DatasetAuditService:
    """Serviço de domínio responsável pelo fluxo de auditoria de dados."""

    def submit_dataset(
        self,
        *,
        application: ServiceApplication,
        submitted_by: Any,
        channel: str,
        uploaded_file: UploadedFile | None = None,
        external_url: str | None = None,
        external_link_declaration: bool = False,
        note: str | None = None,
    ) -> DatasetAuditSubmission:
        self._assert_submittable(application)
        channel_enum = DatasetAuditSubmission.Channel(channel)

        if channel_enum == DatasetAuditSubmission.Channel.FILE:
            if uploaded_file is None:
                raise DatasetAuditError("Um arquivo é obrigatório para o canal por arquivo.")
            if external_url:
                raise DatasetAuditError(
                    "Não é permitido enviar arquivo e link externo simultaneamente."
                )
            self._assert_file_size(uploaded_file)
            with transaction.atomic():
                file_asset = create_file_asset(
                    application=application,
                    uploaded_by=submitted_by,
                    uploaded_file=uploaded_file,
                    purpose=FileAsset.Purpose.DATASET_SUBMISSION,
                )
                submission = DatasetAuditSubmission.objects.create(
                    application=application,
                    submitted_by=submitted_by,
                    submission_channel=channel_enum.value,
                    file_asset=file_asset,
                    external_url=None,
                    external_link_declaration=False,
                    note=note,
                    state=DatasetAuditSubmission.State.SUBMITTED,
                )
                self._record_submission_event(
                    application=application,
                    submission=submission,
                    actor=submitted_by,
                    channel=channel_enum.value,
                )
                self._move_to_review(application)
        elif channel_enum == DatasetAuditSubmission.Channel.EXTERNAL_LINK:
            if external_link_declaration is not True:
                raise DatasetAuditError(
                    "É obrigatório declarar que o link externo está acessível."
                )
            if uploaded_file is not None:
                raise DatasetAuditError(
                    "Não é permitido enviar arquivo e link externo simultaneamente."
                )
            safe_url = validate_external_url(external_url or "")
            with transaction.atomic():
                submission = DatasetAuditSubmission.objects.create(
                    application=application,
                    submitted_by=submitted_by,
                    submission_channel=channel_enum.value,
                    file_asset=None,
                    external_url=safe_url,
                    external_link_declaration=True,
                    note=note,
                    state=DatasetAuditSubmission.State.SUBMITTED,
                )
                self._record_submission_event(
                    application=application,
                    submission=submission,
                    actor=submitted_by,
                    channel=channel_enum.value,
                )
                self._move_to_review(application)
        else:  # pragma: no cover - protegido pela enum
            raise DatasetAuditError(f"Canal de submissão inválido: {channel}.")
        return submission

    def review_submission(
        self,
        *,
        submission: DatasetAuditSubmission,
        reviewer: Any,
        outcome: str,
        note: str | None = None,
    ) -> DatasetAuditReview:
        from users.models import User

        if not (
            getattr(reviewer, "is_superuser", False)
            or getattr(reviewer, "role", None)
            in {
                User.Role.TEACHER,
                User.Role.SECRETARIAT,
                User.Role.ADMINISTRATOR,
            }
        ):
            raise DatasetAuditError(
                "Apenas docente, secretaria ou administrador pode revisar auditoria."
            )
        outcome_enum = DatasetAuditReview.Outcome(outcome)
        application = submission.application
        from users.permissions import assert_no_conflict_of_interest

        assert_no_conflict_of_interest(
            reviewer, application=application, submission=submission
        )
        if application.lifecycle_status != ServiceApplication.LifecycleStatus.AWAITING_DATASET_REVIEW:
            raise DatasetAuditError(
                "Apenas submissões em análise podem ser revisadas."
            )
        self._assert_submission_not_reviewed(submission)
        now = timezone.now()
        with transaction.atomic():
            review = DatasetAuditReview.objects.create(
                submission=submission,
                reviewer=reviewer,
                outcome=outcome_enum.value,
                note=note,
                reviewed_at=now,
            )
            self._apply_review_outcome(submission, application, outcome_enum, note)
            record_application_event(
                application=application,
                event_code="audit.reviewed",
                actor=reviewer,
                description=f"Auditoria revisada: {outcome_enum.value}.",
                metadata={
                    "submission_id": submission.pk,
                    "outcome": outcome_enum.value,
                },
            )
        return review

    def resolve_rejection(
        self,
        *,
        submission: DatasetAuditSubmission,
        decided_by: Any,
        resolution: str,
        note: str | None = None,
        target_term: AcademicTerm | None = None,
    ) -> DatasetAuditResolution:
        resolution_enum = DatasetAuditResolution.Resolution(resolution)
        application = submission.application
        if application.lifecycle_status != (
            ServiceApplication.LifecycleStatus.DATASET_REJECTED_PENDING_RESOLUTION
        ):
            raise DatasetAuditError(
                "Apenas inscrições rejeitadas pendentes de decisão podem ser resolvidas."
            )
        now = timezone.now()
        with transaction.atomic():
            resolution_record = DatasetAuditResolution.objects.create(
                submission=submission,
                application=application,
                target_term=(
                    target_term
                    if resolution_enum == DatasetAuditResolution.Resolution.TRANSFER_TERM
                    else None
                ),
                decided_by=decided_by,
                resolution=resolution_enum.value,
                note=note,
                decided_at=now,
            )
            self._apply_resolution(application, resolution_enum, target_term)
            record_application_event(
                application=application,
                event_code="audit.resolved",
                actor=decided_by,
                description=f"Rejeição de auditoria resolvida: {resolution_enum.value}.",
                metadata={
                    "submission_id": submission.pk,
                    "resolution": resolution_enum.value,
                    "target_term": target_term.pk if target_term else None,
                },
            )
        return resolution_record

    @staticmethod
    def _record_submission_event(
        *,
        application: ServiceApplication,
        submission: DatasetAuditSubmission,
        actor: Any,
        channel: str,
    ) -> None:
        record_application_event(
            application=application,
            event_code="audit.submitted",
            actor=actor,
            description=f"Dados enviados para auditoria ({channel}).",
            metadata={"submission_id": submission.pk, "channel": channel},
        )

    def enable_audit(self, *, application: ServiceApplication) -> None:
        """Habilita manualmente a auditoria (TS-AUD-016)."""
        from applications.models import ApplicationEvent

        if application.owner_id is None:
            raise DatasetAuditError(
                "A auditoria só pode ser habilitada para inscrições com dono."
            )
        if application.modality != ServiceApplication.Modality.PROJECT:
            raise DatasetAuditError(
                "A auditoria só se aplica a inscrições da modalidade Projeto."
            )
        with transaction.atomic():
            application.dataset_audit_required = True
            application.dataset_audit_state = (
                ServiceApplication.DatasetAuditState.AWAITING_SUBMISSION
            )
            application.lifecycle_status = (
                ServiceApplication.LifecycleStatus.AWAITING_DATASET_SUBMISSION
            )
            application.save(
                update_fields=[
                    "dataset_audit_required",
                    "dataset_audit_state",
                    "lifecycle_status",
                    "updated_at",
                ]
            )
            ApplicationEvent.objects.create(
                application=application,
                event_code="audit.enabled",
                description="Auditoria de dados habilitada manualmente.",
            )

    def _assert_submittable(self, application: ServiceApplication) -> None:
        if application.modality != ServiceApplication.Modality.PROJECT:
            raise DatasetAuditError("Apenas inscrições da modalidade Projeto aceitam auditoria.")
        if application.owner_id is None:
            raise DatasetAuditError("Inscrições sem dono não entram em auditoria.")
        if application.lifecycle_status not in _VALID_SUBMISSION_STATUSES:
            raise DatasetAuditError(
                "A inscrição não está em estado que permita envio de dados para auditoria."
            )
        if not application.dataset_audit_required:
            raise DatasetAuditError("A auditoria não está habilitada para esta inscrição.")

    def _assert_file_size(self, uploaded_file: UploadedFile) -> None:
        size = getattr(uploaded_file, "size", 0) or 0
        if size <= 0:
            raise DatasetAuditError("O arquivo enviado está vazio.")
        if size > MAX_DATASET_FILE_SIZE:
            raise DatasetAuditError("O arquivo excede o limite máximo de 10 MB.")

    def _assert_submission_not_reviewed(self, submission: DatasetAuditSubmission) -> None:
        if submission.reviews.exists():
            raise DatasetAuditError("Esta submissão já foi revisada.")

    def _move_to_review(self, application: ServiceApplication) -> None:
        application.lifecycle_status = (
            ServiceApplication.LifecycleStatus.AWAITING_DATASET_REVIEW
        )
        application.dataset_audit_state = (
            ServiceApplication.DatasetAuditState.AWAITING_REVIEW
        )
        application.save(update_fields=["lifecycle_status", "dataset_audit_state", "updated_at"])

    def _apply_review_outcome(
        self,
        submission: DatasetAuditSubmission,
        application: ServiceApplication,
        outcome_enum: DatasetAuditReview.Outcome,
        note: str | None = None,
    ) -> None:
        from notifications.services import NotificationService

        notification_service = NotificationService()
        if outcome_enum == DatasetAuditReview.Outcome.NEEDS_CORRECTION:
            submission.state = DatasetAuditSubmission.State.NEEDS_CORRECTION
            submission.save(update_fields=["state", "updated_at"])
            application.lifecycle_status = (
                ServiceApplication.LifecycleStatus.AWAITING_DATASET_CORRECTION
            )
            application.dataset_audit_state = (
                ServiceApplication.DatasetAuditState.NEEDS_CORRECTION
            )
            notification_service.notify_correction_requested(application, note)
        elif outcome_enum == DatasetAuditReview.Outcome.APPROVED:
            submission.state = DatasetAuditSubmission.State.APPROVED
            submission.save(update_fields=["state", "updated_at"])
            application.dataset_audit_state = (
                ServiceApplication.DatasetAuditState.APPROVED
            )
            # A inscrição já pagou a taxa de inscrição antes de enviar os dados
            # (fluxo sequencial), então a aprovação libera o agendamento da triagem.
            application.lifecycle_status = (
                ServiceApplication.LifecycleStatus.AWAITING_SCREENING_SCHEDULING
            )
            notification_service.notify_dataset_approved(application)
        else:  # rejected
            submission.state = DatasetAuditSubmission.State.REJECTED
            submission.save(update_fields=["state", "updated_at"])
            application.lifecycle_status = (
                ServiceApplication.LifecycleStatus.DATASET_REJECTED_PENDING_RESOLUTION
            )
            application.dataset_audit_state = (
                ServiceApplication.DatasetAuditState.REJECTED_PENDING_RESOLUTION
            )
            notification_service.notify_dataset_rejected(application, note)
        application.save(
            update_fields=["lifecycle_status", "dataset_audit_state", "updated_at"]
        )

    def _apply_resolution(
        self,
        application: ServiceApplication,
        resolution_enum: DatasetAuditResolution.Resolution,
        target_term: AcademicTerm | None,
    ) -> None:
        if resolution_enum == DatasetAuditResolution.Resolution.CONVERT_TO_CONSULTATION:
            application.modality = ServiceApplication.Modality.CONSULTATION
            application.dataset_audit_required = False
            application.lifecycle_status = (
                ServiceApplication.LifecycleStatus.AWAITING_PAYMENT
            )
            application.dataset_audit_state = None
            application.save(
                update_fields=[
                    "modality",
                    "dataset_audit_required",
                    "lifecycle_status",
                    "dataset_audit_state",
                    "updated_at",
                ]
            )
            # A taxa de inscrição de Projeto (R$ 80,00) já existe na inscrição.
            # Se ainda não paga, substitui o valor pelo de Consulta (R$ 140,00);
            # se já paga, cobra apenas o complemento (R$ 60,00); caso contrário
            # (sem taxa), cria a taxa de inscrição de Consulta (fallback).
            app_fee = application.fee_requirements.filter(
                fee_type="application_fee", is_waived=False
            ).first()
            if app_fee is not None and not app_fee.is_paid:
                from payments.services import ModalityChangeService

                ModalityChangeService()._replace_application_fee(
                    app_fee, APPLICATION_FEE_CONSULTATION
                )
            elif app_fee is not None and app_fee.is_paid:
                difference = APPLICATION_FEE_CONSULTATION - app_fee.paid_amount
                if difference > 0:
                    FeeCalculationService().create_supplement_fee(
                        application, amount=difference
                    )
            else:
                FeeCalculationService().create_application_fee(application)
        elif resolution_enum == DatasetAuditResolution.Resolution.REJECT_APPLICATION:
            application.lifecycle_status = (
                ServiceApplication.LifecycleStatus.NOT_APPROVED
            )
            application.save(update_fields=["lifecycle_status", "updated_at"])
        else:  # transfer_term
            if target_term is None:
                raise DatasetAuditError("Um período alvo é obrigatório para a transferência.")
            application.term = target_term
            application.save(update_fields=["term", "updated_at"])
