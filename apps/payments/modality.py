"""Porta única de conversão manual de modalidade (RN-032/DEC-TEC-001).

Toda conversão Projeto ↔ Consulta passa por :class:`ModalityChangeService`.
A conversão é permitida apenas enquanto a inscrição está em andamento (antes do
Parecer Final) e aplica limpeza simétrica: agendamentos abertos, taxas opostas
não pagas, instrumentos em aberto, submissões de auditoria vigentes, crédito de
modalidade e complemento idempotente.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.db import transaction
from django.utils import timezone

from applications.events import record_application_event
from applications.models import ServiceApplication

from .models import FeeRequirement, PaymentInstrument
from .services import (
    APPLICATION_FEE_CONSULTATION,
    APPLICATION_FEE_PROJECT,
    CONSULTATION_TO_PROJECT_CREDIT,
    FeeCalculationService,
    cancel_external_charge,
)

CLOSED_LIFECYCLE_STATES = frozenset(
    {
        ServiceApplication.LifecycleStatus.APPROVED_AS_PROJECT,
        ServiceApplication.LifecycleStatus.APPROVED_AS_CONSULTATION,
        ServiceApplication.LifecycleStatus.NOT_APPROVED,
        ServiceApplication.LifecycleStatus.CANCELED,
        ServiceApplication.LifecycleStatus.TRANSFERRED,
    }
)


class ModalityChangeError(ValueError):
    """Conversão de modalidade não permitida no estado atual."""


def cancel_open_instruments(fee: FeeRequirement, reason: str) -> None:
    """Cancela instrumentos ``created``/``active`` de uma taxa (best-effort)."""
    for instrument in fee.payment_instruments.filter(
        state__in=[
            PaymentInstrument.State.CREATED,
            PaymentInstrument.State.ACTIVE,
        ]
    ):
        cancel_external_charge(instrument)
        if instrument.state != PaymentInstrument.State.CANCELED:
            instrument.state = PaymentInstrument.State.CANCELED
            instrument.active_unique_fee_token = None
            instrument.save(
                update_fields=["state", "active_unique_fee_token", "updated_at"]
            )


def cancel_fee(fee: FeeRequirement, *, reason: str) -> None:
    """Marca a taxa como cancelada sem apagá-la (retenção/auditoria)."""
    cancel_open_instruments(fee, reason)
    if not fee.is_canceled:
        fee.is_canceled = True
        fee.canceled_at = timezone.now()
        fee.cancel_reason = reason[:255]
        fee.save(
            update_fields=["is_canceled", "canceled_at", "cancel_reason", "updated_at"]
        )


def close_current_audit_submissions(application: ServiceApplication) -> None:
    """Encerra submissões vigentes preservando o histórico (3=A)."""
    from audits.models import DatasetAuditSubmission

    for submission in DatasetAuditSubmission.objects.filter(
        application=application, is_current=True
    ):
        submission.is_current = False
        submission.current_unique_lock = None
        submission.save(update_fields=["is_current", "current_unique_lock", "updated_at"])


class ModalityChangeService:
    """Converte Projeto <-> Consulta recalculando taxas e créditos."""

    def __init__(self, fee_service: FeeCalculationService | None = None) -> None:
        self.fee_service = fee_service or FeeCalculationService()

    def _assert_convertible(self, application: ServiceApplication) -> None:
        if application.soft_deleted_at is not None:
            raise ModalityChangeError(
                "Inscrições na Lixeira não podem mudar de modalidade."
            )
        if application.lifecycle_status in CLOSED_LIFECYCLE_STATES:
            raise ModalityChangeError(
                "A modalidade só pode ser convertida enquanto a inscrição está em andamento."
            )

    def _application_fee(self, application: ServiceApplication) -> FeeRequirement | None:
        return application.fee_requirements.filter(
            fee_type=FeeRequirement.FeeType.APPLICATION_FEE
        ).first()

    def _pending_fees(self, application: ServiceApplication) -> list[FeeRequirement]:
        return [
            fee
            for fee in application.fee_requirements.all()
            if not fee.is_waived and not fee.is_canceled and not fee.is_paid
        ]

    def convert_to_consultation(
        self,
        *,
        application: ServiceApplication,
        decided_by: Any = None,
        note: str | None = None,
    ) -> None:
        """Converte a inscrição para Consulta (RN-032)."""
        self._assert_convertible(application)
        with transaction.atomic():
            self._cancel_open_screenings(application, decided_by)
            close_current_audit_submissions(application)

            project_fee = application.fee_requirements.filter(
                fee_type=FeeRequirement.FeeType.PROJECT_FEE
            ).first()
            if project_fee is not None and not project_fee.is_paid:
                cancel_fee(project_fee, reason="Cancelada por conversão para Consulta.")

            app_fee = self._application_fee(application)
            if app_fee is not None and not app_fee.is_waived:
                total_paid = sum(
                    (fee.paid_amount for fee in application.fee_requirements.all()),
                    Decimal("0.00"),
                )
                if total_paid >= APPLICATION_FEE_CONSULTATION:
                    self._record_excess(application, total_paid, decided_by)
                elif total_paid > 0:
                    self.fee_service.create_supplement_fee(
                        application,
                        amount=APPLICATION_FEE_CONSULTATION - total_paid,
                    )
                else:
                    cancel_open_instruments(
                        app_fee, "Substituída por conversão para Consulta."
                    )
                    app_fee.base_amount = APPLICATION_FEE_CONSULTATION
                    app_fee.adjustment_amount = Decimal("0.00")
                    app_fee.amount = APPLICATION_FEE_CONSULTATION
                    app_fee.save(
                        update_fields=[
                            "base_amount",
                            "adjustment_amount",
                            "amount",
                            "updated_at",
                        ]
                    )
            elif app_fee is None:
                self.fee_service.create_application_fee(application)

            application.modality = ServiceApplication.Modality.CONSULTATION
            application.dataset_audit_required = False
            application.dataset_audit_state = (
                ServiceApplication.DatasetAuditState.NOT_REQUIRED
            )
            application.modality_credit_amount = Decimal("0.00")
            application.lifecycle_status = (
                ServiceApplication.LifecycleStatus.AWAITING_PAYMENT
                if self._pending_fees(application)
                else ServiceApplication.LifecycleStatus.AWAITING_CONSULTATION_SCHEDULING
            )
            application.save(
                update_fields=[
                    "modality",
                    "dataset_audit_required",
                    "dataset_audit_state",
                    "modality_credit_amount",
                    "lifecycle_status",
                    "updated_at",
                ]
            )
            record_application_event(
                application=application,
                event_code="modality.converted_to_consultation",
                actor=decided_by,
                description=note or "Inscrição convertida para Consulta.",
            )
            self._notify(application)

    def convert_to_project(
        self,
        *,
        application: ServiceApplication,
        decided_by: Any = None,
        note: str | None = None,
    ) -> None:
        """Converte a inscrição para Projeto (RN-032/RN-016)."""
        self._assert_convertible(application)
        with transaction.atomic():
            self._cancel_open_consultations(application, decided_by)

            supplement = application.fee_requirements.filter(
                fee_type=FeeRequirement.FeeType.SUPPLEMENT_FEE
            ).first()
            if supplement is not None and not supplement.is_paid:
                cancel_fee(supplement, reason="Cancelada por conversão para Projeto.")

            app_fee = self._application_fee(application)
            credit = Decimal("0.00")
            if app_fee is not None and not app_fee.is_waived:
                if app_fee.is_paid:
                    received = app_fee.paid_amount
                    if received >= APPLICATION_FEE_CONSULTATION:
                        credit = CONSULTATION_TO_PROJECT_CREDIT
                    elif received > APPLICATION_FEE_PROJECT:
                        self._record_excess(application, received, decided_by)
                else:
                    cancel_open_instruments(
                        app_fee, "Substituída por conversão para Projeto."
                    )
                    app_fee.base_amount = APPLICATION_FEE_PROJECT
                    app_fee.adjustment_amount = Decimal("0.00")
                    app_fee.amount = APPLICATION_FEE_PROJECT
                    app_fee.save(
                        update_fields=[
                            "base_amount",
                            "adjustment_amount",
                            "amount",
                            "updated_at",
                        ]
                    )
            elif app_fee is None:
                self.fee_service.create_application_fee(application)

            if application.owner_id is not None:
                application.dataset_audit_required = True
                application.dataset_audit_state = None
            else:
                application.dataset_audit_required = False
                application.dataset_audit_state = None
            application.modality = ServiceApplication.Modality.PROJECT
            application.modality_credit_amount = credit
            application.lifecycle_status = (
                ServiceApplication.LifecycleStatus.AWAITING_PAYMENT
                if self._pending_fees(application)
                else ServiceApplication.LifecycleStatus.AWAITING_SCREENING_SCHEDULING
            )
            application.save(
                update_fields=[
                    "modality",
                    "dataset_audit_required",
                    "dataset_audit_state",
                    "modality_credit_amount",
                    "lifecycle_status",
                    "updated_at",
                ]
            )
            record_application_event(
                application=application,
                event_code="modality.converted_to_project",
                actor=decided_by,
                description=note or "Inscrição convertida para Projeto.",
                metadata={"modality_credit_amount": str(credit)},
            )
            self._notify(application)

    @staticmethod
    def _record_excess(
        application: ServiceApplication, received: Decimal, actor: Any
    ) -> None:
        record_application_event(
            application=application,
            event_code="modality.excess_recorded",
            actor=actor,
            description="Conversão sem cobrança adicional: excesso registrado.",
            metadata={"paid_amount": str(received)},
        )

    @staticmethod
    def _cancel_open_screenings(
        application: ServiceApplication, canceled_by: Any
    ) -> None:
        from meetings.models import ProjectScreening
        from meetings.services import ProjectScreeningService

        screenings = ProjectScreening.objects.filter(application=application).exclude(
            state__in=[
                ProjectScreening.State.CANCELED,
                ProjectScreening.State.COMPLETED,
            ]
        )
        service = ProjectScreeningService()
        for screening in screenings:
            service.cancel_screening(screening=screening, canceled_by=canceled_by)

    @staticmethod
    def _cancel_open_consultations(
        application: ServiceApplication, canceled_by: Any
    ) -> None:
        from meetings.models import ConsultationMeeting
        from meetings.services import ConsultationMeetingService

        meetings = ConsultationMeeting.objects.filter(
            application=application
        ).exclude(
            state__in=[
                ConsultationMeeting.State.CANCELED,
                ConsultationMeeting.State.COMPLETED,
            ]
        )
        service = ConsultationMeetingService()
        for meeting in meetings:
            service.cancel_consultation(meeting=meeting, canceled_by=canceled_by)

    @staticmethod
    def _notify(application: ServiceApplication) -> None:
        from notifications.services import NotificationService

        NotificationService().notify_modality_changed(
            application, attachments=_modality_change_attachments(application)
        )


def _modality_change_attachments(
    application: ServiceApplication,
) -> list[dict[str, Any]] | None:
    """Anexa o PDF do boleto mais recente da inscrição (paridade legado)."""
    from django.core.files.storage import default_storage

    from bank_slips.models import BankSlipPaymentInstrument

    slip = (
        BankSlipPaymentInstrument.objects.select_related(
            "payment_instrument__fee_requirement", "pdf_asset"
        )
        .filter(
            payment_instrument__fee_requirement__application=application,
            pdf_asset__isnull=False,
        )
        .order_by("-payment_instrument__created_at")
        .first()
    )
    if slip is None or slip.pdf_asset is None:
        return None
    try:
        content = default_storage.open(slip.pdf_asset.storage_key, "rb").read()
    except FileNotFoundError:
        return None
    return [
        {
            "filename": slip.pdf_asset.original_filename,
            "content": content,
            "mimetype": "application/pdf",
        }
    ]
