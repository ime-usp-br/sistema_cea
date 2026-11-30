"""Fluxo de auditoria de dados do processo acadêmico 09/11 (RN-028/RN-029).

A seleção para auditoria é manual, em levas, após o feedback ``screening_completed``
(ou ``consultation_completed`` de uma Consulta promovida a Projeto). A revisão
apenas aprova/rejeita a submissão vigente, encaminhando a inscrição ao Parecer
Final soberano. A antiga resolução administrativa (``DatasetAuditResolution``) foi
aposentada dos fluxos ativos, permanecendo apenas como histórico somente leitura.
"""

from __future__ import annotations

import ipaddress
import re
import socket
from collections.abc import Iterable
from datetime import date
from typing import Any
from urllib.parse import urlparse

from django.conf import settings
from django.core.files.uploadedfile import UploadedFile
from django.db import transaction
from django.db.models import Max
from django.utils import timezone

from applications.events import record_application_event
from applications.models import ServiceApplication
from files.models import FileAsset
from files.services import create_file_asset

from .models import DatasetAuditReview, DatasetAuditSubmission

MAX_DATASET_FILE_SIZE = 10 * 1024 * 1024
URL_MAX_LENGTH = 2048

_ALLOWED_EXTENSIONS = {
    ".csv",
    ".xls",
    ".xlsx",
    ".ods",
    ".pdf",
    ".txt",
    ".json",
    ".zip",
    ".sav",
    ".dta",
}
_FORBIDDEN_MIME_PREFIXES = (
    "text/html",
    "application/javascript",
    "application/x-javascript",
    "application/x-msdownload",
    "application/x-executable",
    "application/x-sh",
    "image/svg+xml",
)

_VALID_SUBMISSION_STATUSES = {
    ServiceApplication.LifecycleStatus.AWAITING_DATASET_SUBMISSION,
    ServiceApplication.LifecycleStatus.AWAITING_DATASET_CORRECTION,
}

_VALID_REVIEW_STATUSES = {
    ServiceApplication.LifecycleStatus.AWAITING_DATASET_REVIEW,
}

_URL_PATH_SAFE_RE = re.compile(r"^[A-Za-z0-9._~:/?#\[\]@!$&'()*+,;=%-]*$")


class DatasetAuditError(ValueError):
    """Erro de domínio para falhas de validação no fluxo de auditoria."""


_FORBIDDEN_HOSTNAMES = {"localhost", "localhost.localdomain", "metadata.google.internal"}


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
    """Bloqueia hosts de loopback/IPs internos (proteção contra SSRF)."""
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


def _dataset_allowlist_entry(host: str, port: int) -> dict[str, str]:
    """Retorna o registro de DPA do host exato ou recusa o envio (RGN-013)."""
    allowed = getattr(settings, "DATASET_ALLOWED_HOSTS", {}) or {}
    key = f"{host.lower()}:{port}"
    entry = allowed.get(key)
    if entry is None:
        raise DatasetAuditError(
            "O host externo não está na allowlist aprovada para envio de dados."
        )
    dpa_reference = (entry.get("dpa_reference") or "").strip()
    if not dpa_reference:
        raise DatasetAuditError(
            "O host externo não possui registro de DPA (dpa_reference)."
        )
    raw_valid_until = (entry.get("dpa_valid_until") or "").strip()
    try:
        valid_until = date.fromisoformat(raw_valid_until)
    except ValueError as exc:
        raise DatasetAuditError(
            "A validade do DPA do host externo é inválida."
        ) from exc
    if valid_until <= date.today():
        raise DatasetAuditError("O DPA do host externo está vencido.")
    return entry


def _assert_egress_policy() -> None:
    """Em homolog/prod o envio externo exige proxy de egress configurado."""
    app_env = getattr(settings, "APP_ENV", "")
    proxy = (getattr(settings, "DATASET_EGRESS_PROXY", "") or "").strip()
    if app_env in {"homolog", "prod"} and not proxy:
        raise DatasetAuditError(
            "O envio de dataset externo exige o proxy de egress "
            "(DATASET_EGRESS_PROXY) configurado."
        )


def _getaddrinfo(host: str, port: int) -> list[Any]:
    """Indireção testável para resolução DNS (patchada nos testes)."""
    return socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)


def _assert_dns_resolves_public(host: str, port: int) -> None:
    """Resolve o host e recusa qualquer destino privado/reservado (SSRF/DNS).

    Quando há proxy de egress configurado, a resolução é delegada ao proxy
    confiável (o app não abre conexão direta com o host).
    """
    if (getattr(settings, "DATASET_EGRESS_PROXY", "") or "").strip():
        return
    try:
        infos = _getaddrinfo(host, port)
    except (socket.gaierror, OSError) as exc:
        raise DatasetAuditError(
            "Não foi possível resolver o host externo."
        ) from exc
    resolved = 0
    for info in infos:
        sockaddr = info[4]
        address = (sockaddr[0] if sockaddr else "") or ""
        address = address.split("%", 1)[0]
        if not address:
            continue
        resolved += 1
        if _is_forbidden_ip(address):
            raise DatasetAuditError(
                "O host externo resolve para endereço de rede interno."
            )
    if resolved == 0:
        raise DatasetAuditError(
            "O host externo não resolve para nenhum endereço público."
        )


def validate_external_url(url: str) -> str:
    """Valida URL externa HTTPS, allowlist exata, DPA, DNS e egress (RGN-013)."""
    if not isinstance(url, str) or not url:
        raise DatasetAuditError("A URL externa é obrigatória para o canal por link.")
    if len(url) > URL_MAX_LENGTH:
        raise DatasetAuditError("A URL externa excede o comprimento máximo permitido.")
    try:
        parsed = urlparse(url)
    except ValueError as exc:
        raise DatasetAuditError("URL externa malformada.") from exc
    if (parsed.scheme or "").lower() != "https":
        raise DatasetAuditError("A URL externa deve utilizar exclusivamente HTTPS.")
    if not parsed.netloc:
        raise DatasetAuditError("A URL externa não possui um domínio válido.")
    host = parsed.hostname or ""
    _assert_host_not_forbidden(host)
    try:
        port = parsed.port or 443
    except ValueError as exc:
        raise DatasetAuditError("A porta da URL externa é inválida.") from exc
    if not _URL_PATH_SAFE_RE.match(parsed.path or ""):
        raise DatasetAuditError("A URL externa contém caracteres inválidos.")
    _assert_egress_policy()
    _dataset_allowlist_entry(host, port)
    _assert_dns_resolves_public(host, port)
    return url


def _assert_file_allowed(uploaded_file: UploadedFile) -> None:
    size = getattr(uploaded_file, "size", 0) or 0
    if size <= 0:
        raise DatasetAuditError("O arquivo enviado está vazio.")
    if size > MAX_DATASET_FILE_SIZE:
        raise DatasetAuditError("O arquivo excede o limite máximo de 10 MB.")
    name = (getattr(uploaded_file, "name", "") or "").lower()
    extension = name[name.rfind(".") :] if "." in name else ""
    if extension not in _ALLOWED_EXTENSIONS:
        raise DatasetAuditError(
            "Extensão de arquivo não permitida para auditoria de dados."
        )
    content_type = (getattr(uploaded_file, "content_type", "") or "").lower()
    if any(content_type.startswith(prefix) for prefix in _FORBIDDEN_MIME_PREFIXES):
        raise DatasetAuditError("Tipo de arquivo não permitido para auditoria de dados.")


def close_current_submissions(
    application: ServiceApplication, *, exclude_pk: int | None = None
) -> None:
    """Encerra submissões vigentes preservando o histórico (3=A)."""
    queryset = DatasetAuditSubmission.objects.filter(
        application=application, is_current=True
    )
    if exclude_pk is not None:
        queryset = queryset.exclude(pk=exclude_pk)
    for submission in queryset:
        submission.is_current = False
        submission.current_unique_lock = None
        submission.save(update_fields=["is_current", "current_unique_lock", "updated_at"])


class DatasetAuditService:
    """Serviço de domínio responsável pelo fluxo de auditoria de dados."""

    # ------------------------------------------------------------------
    # Seleção em levas (RN-028)
    # ------------------------------------------------------------------

    def select_for_audit(
        self,
        *,
        applications: Iterable[ServiceApplication],
        selected_by: Any,
    ) -> list[ServiceApplication]:
        """Seleciona uma leva de inscrições elegíveis e dispara a convocação."""
        targets = list(applications)
        if not targets:
            raise DatasetAuditError("Selecione ao menos uma inscrição para auditoria.")
        term_ids = {application.term_id for application in targets}
        if len(term_ids) != 1:
            raise DatasetAuditError(
                "A seleção em levas deve conter inscrições de um único semestre."
            )
        term_id = term_ids.pop()
        selected: list[ServiceApplication] = []
        with transaction.atomic():
            from terms.models import AcademicTerm

            # Serializa a numeração de levas por semestre (sem skip_locked).
            term = AcademicTerm.objects.select_for_update().get(pk=term_id)
            current_max = (
                ServiceApplication.objects.filter(
                    term=term, audit_selection_batch__isnull=False
                ).aggregate(max_batch=Max("audit_selection_batch"))["max_batch"]
                or 0
            )
            batch = current_max + 1
            now = timezone.now()
            for target in targets:
                application = ServiceApplication.objects.select_for_update().get(
                    pk=target.pk
                )
                self._assert_selectable(application)
                application.dataset_audit_required = True
                application.dataset_audit_state = (
                    ServiceApplication.DatasetAuditState.AWAITING_SUBMISSION
                )
                application.lifecycle_status = (
                    ServiceApplication.LifecycleStatus.AWAITING_DATASET_SUBMISSION
                )
                application.audit_selection_batch = batch
                application.selected_for_audit_at = now
                application.save(
                    update_fields=[
                        "dataset_audit_required",
                        "dataset_audit_state",
                        "lifecycle_status",
                        "audit_selection_batch",
                        "selected_for_audit_at",
                        "updated_at",
                    ]
                )
                record_application_event(
                    application=application,
                    event_code="audit.selected_for_audit",
                    actor=selected_by,
                    description=f"Inscrição selecionada para auditoria (leva {batch}).",
                    metadata={"batch": batch, "selected_for_audit_at": now.isoformat()},
                )
                selected.append(application)
        from notifications.services import NotificationService

        notification_service = NotificationService()
        for application in selected:
            notification_service.notify_audit_selection_invitation(application)
        return selected

    def _assert_selectable(self, application: ServiceApplication) -> None:
        if application.soft_deleted_at is not None:
            raise DatasetAuditError("Inscrições na Lixeira não entram em auditoria.")
        if application.modality != ServiceApplication.Modality.PROJECT:
            raise DatasetAuditError(
                "Apenas inscrições da modalidade Projeto entram em auditoria."
            )
        if (
            application.lifecycle_status
            != ServiceApplication.LifecycleStatus.AWAITING_AUDIT_SELECTION
        ):
            raise DatasetAuditError(
                "A inscrição não está aguardando seleção para auditoria."
            )
        if application.origin != ServiceApplication.Origin.IMPORTED:
            app_fee = application.fee_requirements.filter(
                fee_type="application_fee"
            ).first()
            if app_fee is None or not (app_fee.is_paid or app_fee.is_waived):
                raise DatasetAuditError(
                    "A taxa de inscrição precisa estar paga ou isenta (RN-025)."
                )

    # ------------------------------------------------------------------
    # Submissão e revisão (RN-029)
    # ------------------------------------------------------------------

    def submit_dataset(
        self,
        *,
        application: ServiceApplication,
        submitted_by: Any,
        channel: str,
        uploaded_file: UploadedFile | None = None,
        external_url: str | None = None,
        external_link_declaration: bool = False,
        desidentification_declared: bool = False,
        note: str | None = None,
    ) -> DatasetAuditSubmission:
        self._assert_submittable(application)
        if not desidentification_declared:
            raise DatasetAuditError(
                "É obrigatório declarar a desidentificação dos participantes."
            )
        channel_enum = DatasetAuditSubmission.Channel(channel)

        if channel_enum == DatasetAuditSubmission.Channel.FILE:
            if uploaded_file is None:
                raise DatasetAuditError("Um arquivo é obrigatório para o canal por arquivo.")
            if external_url:
                raise DatasetAuditError(
                    "Não é permitido enviar arquivo e link externo simultaneamente."
                )
            _assert_file_allowed(uploaded_file)
            with transaction.atomic():
                locked = ServiceApplication.objects.select_for_update().get(
                    pk=application.pk
                )
                self._assert_submittable(locked)
                close_current_submissions(locked)
                file_asset = create_file_asset(
                    application=locked,
                    uploaded_by=submitted_by,
                    uploaded_file=uploaded_file,
                    purpose=FileAsset.Purpose.DATASET_SUBMISSION,
                )
                submission = DatasetAuditSubmission.objects.create(
                    application=locked,
                    submitted_by=submitted_by,
                    submission_channel=channel_enum.value,
                    file_asset=file_asset,
                    external_url=None,
                    external_link_declaration=False,
                    desidentification_declared=True,
                    is_current=True,
                    current_unique_lock=locked.pk,
                    note=note,
                    state=DatasetAuditSubmission.State.SUBMITTED,
                )
                self._record_submission_event(
                    application=locked,
                    submission=submission,
                    actor=submitted_by,
                    channel=channel_enum.value,
                )
                self._move_to_review(locked)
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
                locked = ServiceApplication.objects.select_for_update().get(
                    pk=application.pk
                )
                self._assert_submittable(locked)
                close_current_submissions(locked)
                submission = DatasetAuditSubmission.objects.create(
                    application=locked,
                    submitted_by=submitted_by,
                    submission_channel=channel_enum.value,
                    file_asset=None,
                    external_url=safe_url,
                    external_link_declaration=True,
                    desidentification_declared=True,
                    is_current=True,
                    current_unique_lock=locked.pk,
                    note=note,
                    state=DatasetAuditSubmission.State.SUBMITTED,
                )
                self._record_submission_event(
                    application=locked,
                    submission=submission,
                    actor=submitted_by,
                    channel=channel_enum.value,
                )
                self._move_to_review(locked)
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
        note = self._assert_review_note(note)
        from users.permissions import assert_no_conflict_of_interest

        now = timezone.now()
        with transaction.atomic():
            application = ServiceApplication.objects.select_for_update().get(
                pk=submission.application_id
            )
            submission = DatasetAuditSubmission.objects.select_for_update().get(
                pk=submission.pk
            )
            assert_no_conflict_of_interest(
                reviewer, application=application, submission=submission
            )
            if not submission.is_current:
                raise DatasetAuditError(
                    "Apenas a submissão vigente pode ser revisada."
                )
            if application.lifecycle_status not in _VALID_REVIEW_STATUSES:
                raise DatasetAuditError(
                    "Apenas submissões em análise podem ser revisadas."
                )
            self._assert_submission_not_reviewed(submission)
            previous_review = self._current_review(submission, for_update=True)
            if previous_review is not None:
                previous_review.is_current = False
                previous_review.current_unique_lock = None
                previous_review.save(
                    update_fields=["is_current", "current_unique_lock"]
                )
            revision_number = (
                (previous_review.revision_number if previous_review else 0) + 1
            )
            review = DatasetAuditReview.objects.create(
                submission=submission,
                reviewer=reviewer,
                outcome=outcome_enum.value,
                note=note,
                revision_number=revision_number,
                is_current=True,
                supersedes=previous_review,
                current_unique_lock=submission.pk,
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
                    "review_id": review.pk,
                    "revision_number": revision_number,
                    "outcome": outcome_enum.value,
                },
            )
        return review

    def correct_review(
        self,
        *,
        submission: DatasetAuditSubmission,
        reviewer: Any,
        outcome: str,
        note: str | None = None,
    ) -> DatasetAuditReview:
        """Cria revisão corretiva preservando a anterior e reabre a análise."""
        from users.models import User
        from users.permissions import assert_no_conflict_of_interest

        if not (
            getattr(reviewer, "is_superuser", False)
            or getattr(reviewer, "role", None)
            in {User.Role.SECRETARIAT, User.Role.ADMINISTRATOR}
        ):
            raise DatasetAuditError(
                "A correção de revisão é exclusiva da Secretaria ou Administrador."
            )
        outcome_enum = DatasetAuditReview.Outcome(outcome)
        cleaned_note = self._assert_review_note(note)

        now = timezone.now()
        with transaction.atomic():
            application = ServiceApplication.objects.select_for_update().get(
                pk=submission.application_id
            )
            submission = DatasetAuditSubmission.objects.select_for_update().get(
                pk=submission.pk
            )
            previous_review = self._current_review(submission, for_update=True)
            if previous_review is None:
                raise DatasetAuditError(
                    "Não há revisão vigente para corrigir."
                )
            if (
                previous_review.reviewer_id is not None
                and previous_review.reviewer_id == getattr(reviewer, "pk", None)
            ):
                raise DatasetAuditError(
                    "O revisor da revisão anterior não pode corrigi-la."
                )
            assert_no_conflict_of_interest(
                reviewer, application=application, submission=submission
            )
            if not submission.is_current:
                raise DatasetAuditError(
                    "Apenas a submissão vigente pode ter a revisão corrigida."
                )
            if (
                application.lifecycle_status
                != ServiceApplication.LifecycleStatus.AWAITING_FINAL_DECISION
            ):
                raise DatasetAuditError(
                    "A correção só é permitida após a auditoria e antes do "
                    "Parecer Final."
                )
            if (
                application.final_decision is not None
                or application.final_decision_recorded_at is not None
            ):
                raise DatasetAuditError(
                    "A revisão não pode ser corrigida após o Parecer Final."
                )

            previous_review.is_current = False
            previous_review.current_unique_lock = None
            previous_review.save(update_fields=["is_current", "current_unique_lock"])
            revision_number = previous_review.revision_number + 1
            new_review = DatasetAuditReview.objects.create(
                submission=submission,
                reviewer=reviewer,
                outcome=outcome_enum.value,
                note=cleaned_note,
                revision_number=revision_number,
                is_current=True,
                supersedes=previous_review,
                current_unique_lock=submission.pk,
                reviewed_at=now,
            )

            submission.state = DatasetAuditSubmission.State.SUBMITTED
            submission.is_current = True
            submission.current_unique_lock = submission.application_id
            submission.save(
                update_fields=[
                    "state",
                    "is_current",
                    "current_unique_lock",
                    "updated_at",
                ]
            )
            application.lifecycle_status = (
                ServiceApplication.LifecycleStatus.AWAITING_DATASET_REVIEW
            )
            application.dataset_audit_state = (
                ServiceApplication.DatasetAuditState.AWAITING_REVIEW
            )
            application.save(
                update_fields=[
                    "lifecycle_status",
                    "dataset_audit_state",
                    "updated_at",
                ]
            )
            record_application_event(
                application=application,
                event_code="audit.review_corrected",
                actor=reviewer,
                description=(
                    f"Revisão de auditoria corrigida para {outcome_enum.value}."
                ),
                metadata={
                    "previous_review_id": previous_review.pk,
                    "new_review_id": new_review.pk,
                    "revision_number": revision_number,
                    "reason": cleaned_note,
                    "outcome": outcome_enum.value,
                },
            )
        return new_review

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
            metadata={
                "submission_id": submission.pk,
                "channel": channel,
                "is_current": True,
            },
        )

    def _assert_submittable(self, application: ServiceApplication) -> None:
        if application.soft_deleted_at is not None:
            raise DatasetAuditError("Inscrições na Lixeira não entram em auditoria.")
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
        if application.origin != ServiceApplication.Origin.IMPORTED:
            app_fee = application.fee_requirements.filter(
                fee_type="application_fee"
            ).first()
            if app_fee is None or not (app_fee.is_paid or app_fee.is_waived):
                raise DatasetAuditError(
                    "A taxa de inscrição precisa estar paga ou isenta (RN-025)."
                )

    def _assert_submission_not_reviewed(self, submission: DatasetAuditSubmission) -> None:
        if submission.state != DatasetAuditSubmission.State.SUBMITTED:
            raise DatasetAuditError("Esta submissão já foi revisada.")

    @staticmethod
    def _assert_review_note(note: str | None) -> str:
        cleaned = (note or "").strip()
        if not cleaned:
            raise DatasetAuditError(
                "A revisão de auditoria exige justificativa registrada."
            )
        return cleaned

    @staticmethod
    def _current_review(
        submission: DatasetAuditSubmission, *, for_update: bool = False
    ) -> DatasetAuditReview | None:
        queryset = DatasetAuditReview.objects.filter(
            submission=submission, is_current=True
        )
        if for_update:
            queryset = queryset.select_for_update()
        return queryset.order_by("-revision_number", "-reviewed_at", "-pk").first()

    def _move_to_review(self, application: ServiceApplication) -> None:
        application.lifecycle_status = (
            ServiceApplication.LifecycleStatus.AWAITING_DATASET_REVIEW
        )
        application.dataset_audit_state = (
            ServiceApplication.DatasetAuditState.AWAITING_REVIEW
        )
        application.save(
            update_fields=["lifecycle_status", "dataset_audit_state", "updated_at"]
        )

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
            application.lifecycle_status = (
                ServiceApplication.LifecycleStatus.AWAITING_FINAL_DECISION
            )
            notification_service.notify_dataset_approved(application)
        else:  # rejected
            submission.state = DatasetAuditSubmission.State.REJECTED
            submission.save(update_fields=["state", "updated_at"])
            application.lifecycle_status = (
                ServiceApplication.LifecycleStatus.AWAITING_FINAL_DECISION
            )
            application.dataset_audit_state = (
                ServiceApplication.DatasetAuditState.REJECTED
            )
            notification_service.notify_dataset_rejected(application, note)
        application.save(
            update_fields=["lifecycle_status", "dataset_audit_state", "updated_at"]
        )
