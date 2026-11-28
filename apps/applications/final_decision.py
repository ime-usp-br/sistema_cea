"""Parecer Final Soberano do fluxo acadêmico 09/11 (RN-030).

A decisão final de Projetos (incluindo Consultas promovidas a Projeto) é
registrada exclusivamente pela Secretaria/Administrador, com
``select_for_update()`` na inscrição, conflito de interesse e imutabilidade após
o registro. A auditoria não bloqueia o parecer: divergências geram alerta e
evento ``application.final_decision_divergence_alert``.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.db import transaction
from django.utils import timezone

from payments.charges import cancel_fee_if_unpaid, cancel_open_charges
from payments.models import FeeRequirement
from payments.services import (
    APPLICATION_FEE_CONSULTATION,
    CONSULTATION_TO_PROJECT_CREDIT,
    FeeCalculationService,
    refresh_payment_state,
)

from .events import record_application_event
from .models import ServiceApplication

COMPLETED_FEEDBACKS = {"screening_completed", "consultation_completed"}
NOT_COMPLETED_FEEDBACKS = {"screening_not_completed", "consultation_not_completed"}

_ALLOWED_STATUSES = {
    ServiceApplication.LifecycleStatus.AWAITING_AUDIT_SELECTION,
    ServiceApplication.LifecycleStatus.AWAITING_DATASET_SUBMISSION,
    ServiceApplication.LifecycleStatus.AWAITING_DATASET_REVIEW,
    ServiceApplication.LifecycleStatus.AWAITING_DATASET_CORRECTION,
    ServiceApplication.LifecycleStatus.AWAITING_FINAL_DECISION,
    ServiceApplication.LifecycleStatus.AWAITING_SCREENING_RESULT,
}


class FinalDecisionError(ValueError):
    """Parecer Final não permitido no estado atual."""


class FinalDecisionService:
    """Registra o Parecer Final soberano e aplica a simetria financeira."""

    def __init__(self, fee_service: FeeCalculationService | None = None) -> None:
        self.fee_service = fee_service or FeeCalculationService()

    def record_final_decision(
        self,
        *,
        application: ServiceApplication,
        decided_by: Any,
        decision: str,
        note: str | None = None,
    ) -> ServiceApplication:
        from users.models import User
        from users.permissions import assert_no_conflict_of_interest

        decision_enum = ServiceApplication.FinalDecision(decision)
        if not (
            getattr(decided_by, "is_superuser", False)
            or getattr(decided_by, "role", None)
            in {User.Role.SECRETARIAT, User.Role.ADMINISTRATOR}
        ):
            raise FinalDecisionError(
                "O Parecer Final é exclusivo da Secretaria ou Administrador."
            )

        with transaction.atomic():
            locked = ServiceApplication.objects.select_for_update().get(
                pk=application.pk
            )
            assert_no_conflict_of_interest(decided_by, application=locked)
            self._assert_decidable(locked, decision_enum)
            self._assert_valid_evaluation(locked, decision_enum)

            divergence = self._is_divergent(locked, decision_enum)
            from audits.services import close_current_submissions

            close_current_submissions(locked)

            if divergence:
                record_application_event(
                    application=locked,
                    event_code="application.final_decision_divergence_alert",
                    actor=decided_by,
                    description=(
                        "Parecer Final divergente do resultado da auditoria de dados."
                    ),
                    metadata={
                        "final_decision": decision_enum.value,
                        "dataset_audit_state": locked.dataset_audit_state,
                    },
                )

            if decision_enum == ServiceApplication.FinalDecision.NOT_APPROVED:
                self._apply_not_approved(locked, decided_by)
            elif (
                decision_enum
                == ServiceApplication.FinalDecision.APPROVED_AS_CONSULTATION
            ):
                self._apply_approved_as_consultation(locked)
            else:
                self._apply_approved_as_project(locked)

            now = timezone.now()
            locked.final_decision = decision_enum.value
            locked.final_decision_note = note
            locked.final_decision_recorded_at = now
            locked.final_decision_recorded_by = decided_by
            locked.final_decision_divergence_alert = divergence
            refresh_payment_state(locked)
            locked.save(
                update_fields=[
                    "modality",
                    "modality_credit_amount",
                    "dataset_audit_required",
                    "dataset_audit_state",
                    "lifecycle_status",
                    "payment_state",
                    "final_decision",
                    "final_decision_note",
                    "final_decision_recorded_at",
                    "final_decision_recorded_by",
                    "final_decision_divergence_alert",
                    "updated_at",
                ]
            )
            record_application_event(
                application=locked,
                event_code="application.final_decision_recorded",
                actor=decided_by,
                description=f"Parecer Final registrado: {decision_enum.value}.",
                metadata={
                    "final_decision": decision_enum.value,
                    "divergence": divergence,
                },
            )

        from notifications.services import NotificationService

        NotificationService().notify_final_decision(locked)
        return locked

    # ------------------------------------------------------------------
    # Validações
    # ------------------------------------------------------------------

    def _assert_decidable(
        self, application: ServiceApplication, decision: ServiceApplication.FinalDecision
    ) -> None:
        if application.soft_deleted_at is not None:
            raise FinalDecisionError(
                "Inscrições na Lixeira não recebem Parecer Final."
            )
        if application.final_decision is not None:
            raise FinalDecisionError("O Parecer Final já foi registrado e é imutável.")
        if application.modality != ServiceApplication.Modality.PROJECT:
            raise FinalDecisionError(
                "O Parecer Final soberano se aplica a inscrições de Projeto."
            )
        allowed = set(_ALLOWED_STATUSES)
        if (
            decision == ServiceApplication.FinalDecision.NOT_APPROVED
            and application.lifecycle_status
            == ServiceApplication.LifecycleStatus.AWAITING_SCREENING_RESULT
        ):
            allowed.add(ServiceApplication.LifecycleStatus.AWAITING_SCREENING_RESULT)
        if application.lifecycle_status not in allowed:
            raise FinalDecisionError(
                "A inscrição não está em estado que permita o Parecer Final."
            )

    def _assert_valid_evaluation(
        self, application: ServiceApplication, decision: ServiceApplication.FinalDecision
    ) -> None:
        if application.origin == ServiceApplication.Origin.IMPORTED:
            return
        feedback = self._feedback(application)
        if decision == ServiceApplication.FinalDecision.NOT_APPROVED:
            if (
                application.lifecycle_status
                == ServiceApplication.LifecycleStatus.AWAITING_SCREENING_RESULT
                and feedback not in NOT_COMPLETED_FEEDBACKS
            ):
                raise FinalDecisionError(
                    "Encerrar como 'Não aprovado' antes do agendamento exige "
                    "feedback de encontro não realizado (RN-027)."
                )
            return
        if feedback not in COMPLETED_FEEDBACKS:
            raise FinalDecisionError(
                "O Parecer Final de aprovação exige encontro realizado."
            )

    @staticmethod
    def _feedback(application: ServiceApplication) -> str | None:
        screening = getattr(application, "project_screening", None)
        if screening is not None and screening.teacher_feedback:
            return screening.teacher_feedback
        meeting = getattr(application, "consultation_meeting", None)
        if meeting is not None and meeting.teacher_feedback:
            return meeting.teacher_feedback
        return None

    @staticmethod
    def _is_divergent(
        application: ServiceApplication, decision: ServiceApplication.FinalDecision
    ) -> bool:
        audit_state = application.dataset_audit_state
        if decision == ServiceApplication.FinalDecision.APPROVED_AS_PROJECT:
            return audit_state != ServiceApplication.DatasetAuditState.APPROVED
        if decision == ServiceApplication.FinalDecision.NOT_APPROVED:
            return audit_state == ServiceApplication.DatasetAuditState.APPROVED
        return False

    # ------------------------------------------------------------------
    # Aplicação dos resultados
    # ------------------------------------------------------------------

    def _apply_not_approved(
        self, application: ServiceApplication, decided_by: Any
    ) -> None:
        self._cancel_open_appointments(application, decided_by)
        cancel_open_charges(
            application,
            actor=decided_by,
            reason="Parecer Final não aprovado.",
        )
        for fee in application.fee_requirements.exclude(is_canceled=True):
            if not fee.is_paid and not fee.is_waived:
                cancel_fee_if_unpaid(
                    fee, actor=decided_by, reason="Parecer Final não aprovado."
                )
        application.lifecycle_status = ServiceApplication.LifecycleStatus.NOT_APPROVED

    def _apply_approved_as_consultation(
        self, application: ServiceApplication
    ) -> None:
        project_fee = application.fee_requirements.filter(
            fee_type=FeeRequirement.FeeType.PROJECT_FEE
        ).first()
        if project_fee is not None and not project_fee.is_paid:
            cancel_fee_if_unpaid(
                project_fee, reason="Aprovado como Consulta."
            )
        app_fee = application.fee_requirements.filter(
            fee_type=FeeRequirement.FeeType.APPLICATION_FEE
        ).first()
        if app_fee is not None and not app_fee.is_waived:
            needed = APPLICATION_FEE_CONSULTATION - app_fee.paid_amount
            if needed > Decimal("0.00"):
                self.fee_service.create_supplement_fee(application, amount=needed)
        application.modality = ServiceApplication.Modality.CONSULTATION
        application.dataset_audit_required = False
        application.dataset_audit_state = (
            ServiceApplication.DatasetAuditState.NOT_REQUIRED
        )
        application.modality_credit_amount = Decimal("0.00")
        application.lifecycle_status = (
            ServiceApplication.LifecycleStatus.APPROVED_AS_CONSULTATION
        )

    def _apply_approved_as_project(self, application: ServiceApplication) -> None:
        supplement = application.fee_requirements.filter(
            fee_type=FeeRequirement.FeeType.SUPPLEMENT_FEE
        ).first()
        if supplement is not None and not supplement.is_paid:
            cancel_fee_if_unpaid(supplement, reason="Aprovado como Projeto.")
        app_fee = application.fee_requirements.filter(
            fee_type=FeeRequirement.FeeType.APPLICATION_FEE
        ).first()
        credit = Decimal("0.00")
        if (
            app_fee is not None
            and not app_fee.is_waived
            and app_fee.paid_amount >= APPLICATION_FEE_CONSULTATION
        ):
            credit = CONSULTATION_TO_PROJECT_CREDIT
        application.modality = ServiceApplication.Modality.PROJECT
        application.modality_credit_amount = credit
        application.dataset_audit_required = True
        application.lifecycle_status = (
            ServiceApplication.LifecycleStatus.APPROVED_AS_PROJECT
        )
        # Emissão idempotente da Taxa de Projeto (R$ 250 ou R$ 190 com crédito).
        self.fee_service.create_project_fee(application)

    @staticmethod
    def _cancel_open_appointments(
        application: ServiceApplication, actor: Any
    ) -> None:
        from meetings.models import ConsultationMeeting, ProjectScreening
        from meetings.services import (
            ConsultationMeetingService,
            ProjectScreeningService,
        )

        for screening in ProjectScreening.objects.filter(
            application=application
        ).exclude(state__in=[ProjectScreening.State.CANCELED, ProjectScreening.State.COMPLETED]):
            ProjectScreeningService().cancel_screening(
                screening=screening, canceled_by=actor
            )
        for meeting in ConsultationMeeting.objects.filter(
            application=application
        ).exclude(state__in=[ConsultationMeeting.State.CANCELED, ConsultationMeeting.State.COMPLETED]):
            ConsultationMeetingService().cancel_consultation(
                meeting=meeting, canceled_by=actor
            )
