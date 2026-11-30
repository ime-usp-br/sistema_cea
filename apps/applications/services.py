import secrets
from typing import Any

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import UploadedFile
from django.db import IntegrityError, transaction
from django.utils import timezone

from files.models import FileAsset
from files.services import create_file_asset
from terms.models import AcademicTerm

from . import consent
from .events import record_application_event
from .models import (
    ApplicationAttachment,
    ApplicationCatalogSelection,
    CatalogOption,
    ServiceApplication,
)

MAX_PROTOCOL_ATTEMPTS = 10

User = get_user_model()


class TermTransferError(RuntimeError):
    """Erro de domínio da transferência de semestre."""


CLOSED_TRANSFER_STATUSES = {
    ServiceApplication.LifecycleStatus.APPROVED_AS_PROJECT,
    ServiceApplication.LifecycleStatus.APPROVED_AS_CONSULTATION,
    ServiceApplication.LifecycleStatus.NOT_APPROVED,
    ServiceApplication.LifecycleStatus.CANCELED,
}

PRESERVED_TRANSFER_STATUSES = {
    ServiceApplication.LifecycleStatus.AWAITING_AUDIT_SELECTION,
    ServiceApplication.LifecycleStatus.AWAITING_DATASET_SUBMISSION,
    ServiceApplication.LifecycleStatus.AWAITING_DATASET_REVIEW,
    ServiceApplication.LifecycleStatus.AWAITING_DATASET_CORRECTION,
    ServiceApplication.LifecycleStatus.AWAITING_FINAL_DECISION,
}


class TermTransferService:
    """Porta única da transferência de semestre (RN-033/Tabela 7.1.2).

    Bloqueia inscrições encerradas, aposenta ``transferred`` como destino e
    preserva o estágio acadêmico já alcançado (auditoria aprovada/rejeitada,
    triagem/reunião realizadas). Sem sucessor imediato, marca
    ``transfer_pending``; a migração dos pendentes é explícita na tela de
    semestres.
    """

    @staticmethod
    def _sort_key(term: Any) -> tuple[int, int]:
        period_rank = 0 if term.period == "first" else 1
        return (term.year, period_rank)

    def find_next_term(self, current_term: Any):
        """Retorna o semestre imediatamente posterior ao atual, ou ``None``."""
        from terms.models import AcademicTerm

        ordered = sorted(AcademicTerm.objects.all(), key=self._sort_key)
        for index, term in enumerate(ordered):
            if term.pk == current_term.pk:
                if index + 1 < len(ordered):
                    return ordered[index + 1]
                break
        return None

    def transfer_to_next_semester(
        self,
        application: ServiceApplication,
        decided_by: Any = None,
        note: str | None = None,
    ) -> ServiceApplication:
        if application.soft_deleted_at is not None:
            raise TermTransferError(
                "Inscrições na Lixeira não podem ser transferidas."
            )
        if application.lifecycle_status in CLOSED_TRANSFER_STATUSES:
            raise TermTransferError(
                "Inscrições encerradas não podem ser transferidas de semestre."
            )
        with transaction.atomic():
            locked = ServiceApplication.objects.select_for_update().get(
                pk=application.pk
            )
            next_term = self.find_next_term(locked.term)
            if next_term is None:
                locked.transfer_pending = True
                locked.transfer_reason = (
                    note
                    or "Não há próximo semestre disponível; transferência pendente."
                )
                locked.save(
                    update_fields=["transfer_pending", "transfer_reason", "updated_at"]
                )
                record_application_event(
                    application=locked,
                    event_code="term.transfer_pending",
                    actor=decided_by,
                    description=locked.transfer_reason,
                )
                return locked
            self._apply_transfer(locked, next_term, decided_by, note)
        return locked

    def migrate_pending_applications(self, new_term: Any, actor: Any = None) -> int:
        """Migra explicitamente as pendências cujo sucessor imediato é ``new_term``."""
        pending = ServiceApplication.objects.filter(transfer_pending=True)
        migrated = 0
        for application in pending:
            with transaction.atomic():
                locked = ServiceApplication.objects.select_for_update().get(
                    pk=application.pk
                )
                if self.find_next_term(locked.term) != new_term:
                    continue
                self._apply_transfer(
                    locked,
                    new_term,
                    actor,
                    f"Migração explícita para o semestre {new_term}.",
                    event_code="term.transfer_auto",
                )
                migrated += 1
        return migrated

    def _apply_transfer(
        self,
        application: ServiceApplication,
        next_term: Any,
        actor: Any,
        note: str | None,
        event_code: str = "term.transferred",
    ) -> None:
        previous_term_id = application.term_id
        target_status = self._target_status(application, actor)
        application.term = next_term
        application.transfer_pending = False
        application.transfer_reason = None
        application.lifecycle_status = target_status
        application.save(
            update_fields=[
                "term",
                "transfer_pending",
                "transfer_reason",
                "lifecycle_status",
                "updated_at",
            ]
        )
        record_application_event(
            application=application,
            event_code=event_code,
            actor=actor,
            description=note or f"Inscrição transferida para o semestre {next_term}.",
            metadata={
                "previous_term_id": previous_term_id,
                "next_term_id": next_term.pk,
                "target_status": target_status,
            },
        )

    def _target_status(
        self, application: ServiceApplication, actor: Any
    ) -> str:
        app_fee = application.fee_requirements.filter(
            fee_type="application_fee"
        ).first()
        settled = app_fee is not None and (app_fee.is_paid or app_fee.is_waived)
        if not settled and application.origin != ServiceApplication.Origin.IMPORTED:
            return ServiceApplication.LifecycleStatus.AWAITING_PAYMENT
        if (
            application.lifecycle_status
            == ServiceApplication.LifecycleStatus.AWAITING_PAYMENT
        ):
            return (
                ServiceApplication.LifecycleStatus.AWAITING_SCREENING_SCHEDULING
                if application.modality == ServiceApplication.Modality.PROJECT
                else ServiceApplication.LifecycleStatus.AWAITING_CONSULTATION_SCHEDULING
            )

        if application.modality == ServiceApplication.Modality.CONSULTATION:
            if application.lifecycle_status in {
                ServiceApplication.LifecycleStatus.AWAITING_CONSULTATION_SCHEDULING,
                ServiceApplication.LifecycleStatus.AWAITING_CONSULTATION_RESULT,
            }:
                meeting = getattr(application, "consultation_meeting", None)
                if (
                    meeting is not None
                    and meeting.teacher_feedback
                    == "consultation_completed"
                ):
                    return ServiceApplication.LifecycleStatus.AWAITING_CONSULTATION_RESULT
                self._cancel_open_consultation(application, actor)
                return (
                    ServiceApplication.LifecycleStatus.AWAITING_CONSULTATION_SCHEDULING
                )
            return application.lifecycle_status

        if application.lifecycle_status in PRESERVED_TRANSFER_STATUSES:
            return application.lifecycle_status
        if (
            application.lifecycle_status
            == ServiceApplication.LifecycleStatus.AWAITING_SCREENING_RESULT
        ):
            screening = getattr(application, "project_screening", None)
            if (
                screening is not None
                and screening.teacher_feedback == "screening_completed"
            ):
                return ServiceApplication.LifecycleStatus.AWAITING_AUDIT_SELECTION
            self._cancel_open_screening(application, actor)
            return ServiceApplication.LifecycleStatus.AWAITING_SCREENING_SCHEDULING
        if (
            application.lifecycle_status
            == ServiceApplication.LifecycleStatus.AWAITING_SCREENING_SCHEDULING
        ):
            self._cancel_open_screening(application, actor)
            return ServiceApplication.LifecycleStatus.AWAITING_SCREENING_SCHEDULING
        if (
            application.lifecycle_status
            == ServiceApplication.LifecycleStatus.AWAITING_PAYMENT
        ):
            return ServiceApplication.LifecycleStatus.AWAITING_PAYMENT
        return application.lifecycle_status

    @staticmethod
    def _cancel_open_screening(application: ServiceApplication, actor: Any) -> None:
        from meetings.models import ProjectScreening
        from meetings.services import ProjectScreeningService

        screening = ProjectScreening.objects.filter(application=application).first()
        if screening is not None and screening.state not in {
            ProjectScreening.State.CANCELED,
            ProjectScreening.State.COMPLETED,
        }:
            ProjectScreeningService().cancel_screening(
                screening=screening, canceled_by=actor
            )

    @staticmethod
    def _cancel_open_consultation(
        application: ServiceApplication, actor: Any
    ) -> None:
        from meetings.models import ConsultationMeeting
        from meetings.services import ConsultationMeetingService

        meeting = ConsultationMeeting.objects.filter(application=application).first()
        if meeting is not None and meeting.state not in {
            ConsultationMeeting.State.CANCELED,
            ConsultationMeeting.State.COMPLETED,
        }:
            ConsultationMeetingService().cancel_consultation(
                meeting=meeting, canceled_by=actor
            )


class ApplicationSubmissionError(RuntimeError):
    """Erro de domínio na criação da inscrição."""


class ApplicationOutsideWindowError(ApplicationSubmissionError):
    """A criação foi solicitada fora da janela de inscrição do semestre."""


class ProtocolGenerationError(RuntimeError):
    """Erro quando não é possível gerar um protocolo único."""


class ProtocolGenerator:
    """Gera protocolos AAMMDDXXX (data local + 3 dígitos), esgotando 1.000/dia.

    Percorre todas as 1.000 combinações do dia em ordem aleatória e lança
    ``ProtocolGenerationError`` apenas quando todas estiverem ocupadas.
    """

    def __init__(self, model: type[ServiceApplication] = ServiceApplication) -> None:
        self.model = model

    def generate(self) -> str:
        prefix = timezone.localdate().strftime("%y%m%d")
        candidates = list(range(1000))
        secrets.SystemRandom().shuffle(candidates)
        taken = set(
            self.model.objects.all_with_deleted()
            .filter(protocol__startswith=prefix)
            .values_list("protocol", flat=True)
        )
        for candidate in candidates:
            protocol = f"{prefix}{candidate:03d}"
            if protocol not in taken:
                return protocol
        raise ProtocolGenerationError(
            f"Esgotadas as 1.000 combinações de protocolo do dia {prefix}."
        )


class ApplicationSubmissionService:
    """Serviço de domínio responsável por criar inscrições."""

    def __init__(self, protocol_generator: ProtocolGenerator | None = None) -> None:
        self.protocol_generator = protocol_generator or ProtocolGenerator()

    def create_application(
        self,
        *,
        term: Any = None,
        owner: Any,
        modality: str,
        researcher_name: str,
        contact_email: str,
        contact_phone: str | None = None,
        has_whatsapp: bool = False,
        tax_id: str | None = None,
        institution_name: str | None = None,
        course_name: str | None = None,
        mentor_name: str | None = None,
        project_title: str | None = None,
        context_summary: str | None = None,
        general_objectives: str | None = None,
        variables_and_measurements: str | None = None,
        contextual_factors: str | None = None,
        sampling_and_limitations: str | None = None,
        data_management_plan: str | None = None,
        expected_results: str | None = None,
        expected_support: str | None = None,
        data_already_collected: bool | None = None,
        data_use_authorization_accepted: bool = False,
        data_use_authorization_version: str | None = None,
        data_use_authorization_hash: str | None = None,
        data_use_legal_basis: str | None = None,
        is_foreigner_without_cpf: bool = False,
        mentor_declaration_accepted: bool = False,
        wants_refund_receipt: bool = False,
        refund_receipt_details: str | None = None,
        refund_account_holder_name: str | None = None,
        refund_account_holder_tax_id: str | None = None,
        refund_bank_name: str | None = None,
        refund_branch_number: str | None = None,
        refund_bank_account_number: str | None = None,
        refund_bank_account_type: str | None = None,
        catalog_option_ids: list[int] | None = None,
        catalog_other_text: str | None = None,
        catalog_other_texts: dict[str, str] | None = None,
        attachments: list[UploadedFile] | None = None,
    ) -> ServiceApplication:
        term = self._resolve_term(term)
        self._assert_submission_window(term, modality)
        dataset_audit_required = (
            modality == ServiceApplication.Modality.PROJECT and owner is not None
        )
        # Consulta nasce com auditoria "não exigida"; Projeto fica NULL até a
        # seleção explícita para auditoria (AUD-SPEC-065).
        dataset_audit_state = (
            ServiceApplication.DatasetAuditState.NOT_REQUIRED
            if modality == ServiceApplication.Modality.CONSULTATION
            else None
        )
        accepted_at = timezone.now() if data_use_authorization_accepted else None
        base_values: dict[str, Any] = {
            "term": term,
            "owner": owner,
            "modality": modality,
            "origin": ServiceApplication.Origin.CREATED_PORTAL,
            "lifecycle_status": ServiceApplication.LifecycleStatus.AWAITING_PAYMENT,
            "dataset_audit_required": dataset_audit_required,
            "dataset_audit_state": dataset_audit_state,
            "researcher_name": researcher_name,
            "contact_email": contact_email,
            "has_whatsapp": has_whatsapp,
            "data_use_authorization_accepted": data_use_authorization_accepted,
            "data_use_authorization_accepted_at": accepted_at,
            "data_use_authorization_version": (
                (
                    data_use_authorization_version
                    or consent.DATA_USE_AUTHORIZATION_VERSION
                )
                if data_use_authorization_accepted
                else None
            ),
            "data_use_authorization_hash": (
                (data_use_authorization_hash or consent.DATA_USE_AUTHORIZATION_HASH)
                if data_use_authorization_accepted
                else None
            ),
            "data_use_legal_basis": (
                (data_use_legal_basis or consent.DATA_USE_LEGAL_BASIS)
                if data_use_authorization_accepted
                else None
            ),
            "is_foreigner_without_cpf": is_foreigner_without_cpf,
            "mentor_declaration_accepted": mentor_declaration_accepted,
            "wants_refund_receipt": wants_refund_receipt,
        }
        optional_values: dict[str, Any] = {
            "contact_phone": contact_phone,
            "tax_id": tax_id,
            "institution_name": institution_name,
            "course_name": course_name,
            "mentor_name": mentor_name,
            "project_title": project_title,
            "context_summary": context_summary,
            "general_objectives": general_objectives,
            "variables_and_measurements": variables_and_measurements,
            "contextual_factors": contextual_factors,
            "sampling_and_limitations": sampling_and_limitations,
            "data_management_plan": data_management_plan,
            "expected_results": expected_results,
            "expected_support": expected_support,
            "data_already_collected": data_already_collected,
            "refund_receipt_details": refund_receipt_details,
            "refund_account_holder_name": refund_account_holder_name,
            "refund_account_holder_tax_id": refund_account_holder_tax_id,
            "refund_bank_name": refund_bank_name,
            "refund_branch_number": refund_branch_number,
            "refund_bank_account_number": refund_bank_account_number,
            "refund_bank_account_type": refund_bank_account_type,
        }
        values = {**base_values, **{k: v for k, v in optional_values.items() if v is not None}}

        application: ServiceApplication | None = None
        for _ in range(MAX_PROTOCOL_ATTEMPTS):
            protocol = self.protocol_generator.generate()
            try:
                # Inscrição, catálogo, anexos, taxa inicial e evento em UMA
                # transação: qualquer falha faz rollback completo (RN-011).
                with transaction.atomic():
                    application = ServiceApplication.objects.create(
                        protocol=protocol, **values
                    )
                    self._add_catalog_selections(
                        application,
                        catalog_option_ids or [],
                        catalog_other_text,
                        catalog_other_texts,
                    )
                    for uploaded_file in attachments or []:
                        self._add_attachment(application, owner, uploaded_file)
                    from payments.services import FeeCalculationService

                    FeeCalculationService().create_application_fee(application)
                    record_application_event(
                        application=application,
                        event_code="application.created",
                        actor=owner,
                        description=(
                            f"Inscrição criada "
                            f"({application.get_modality_display()})."
                        ),
                        metadata={
                            "modality": application.modality,
                            "term_id": application.term_id,
                        },
                    )
            except IntegrityError:
                application = None
                continue
            break
        if application is None:
            raise ProtocolGenerationError("Não foi possível gerar um protocolo único.")

        # Gatilho do legado ``NotifyInscribedAboutApplication``/``NotifyCEAAboutApplication``
        # (D6): confirma a submissão para o candidato e avisa a equipe CEA.
        # (Outbox/on_commit entra na etapa P1-1.)
        from notifications.services import NotificationService

        NotificationService().notify_application_submitted(application)
        return application

    @staticmethod
    def _resolve_term(term: Any) -> AcademicTerm:
        resolved = term if term is not None else AcademicTerm.current()
        if resolved is None:
            raise ApplicationSubmissionError(
                "Nenhum semestre vigente está cadastrado para receber inscrições."
            )
        return resolved

    @staticmethod
    def _assert_submission_window(term: AcademicTerm, modality: str) -> None:
        if modality != ServiceApplication.Modality.PROJECT:
            return
        start = term.submission_start_date
        end = term.submission_end_date
        if start is None or end is None:
            return
        today = timezone.localdate()
        if not (start <= today <= end):
            raise ApplicationOutsideWindowError(
                "A inscrição está fora do período de inscrições de Projetos "
                f"({start:%d/%m/%Y} a {end:%d/%m/%Y})."
            )

    def _add_catalog_selections(
        self,
        application: ServiceApplication,
        option_ids: list[int],
        other_text: str | None,
        other_texts: dict[str, str] | None = None,
    ) -> None:
        other_options = {
            option.id: option
            for option in CatalogOption.objects.filter(
                id__in=option_ids, code="other"
            )
        }
        for option_id in option_ids:
            option = other_options.get(option_id)
            selection_text = None
            if option is not None:
                selection_text = (other_texts or {}).get(option.category) or other_text
            ApplicationCatalogSelection.objects.create(
                application=application,
                option_id=option_id,
                other_text=selection_text,
            )

    def _add_attachment(
        self,
        application: ServiceApplication,
        uploaded_by: Any,
        uploaded_file: UploadedFile,
    ) -> None:
        file_asset = create_file_asset(
            application=application,
            uploaded_by=uploaded_by,
            uploaded_file=uploaded_file,
            purpose=FileAsset.Purpose.APPLICATION_ATTACHMENT,
        )
        ApplicationAttachment.objects.create(application=application, file_asset=file_asset)
