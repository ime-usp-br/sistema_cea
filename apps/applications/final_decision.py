"""Parecer Final Soberano do fluxo acadêmico 09/11 (RN-030).

A decisão final de Projetos (incluindo Consultas promovidas a Projeto) é
registrada exclusivamente pela Secretaria/Administrador, com
``select_for_update()`` na inscrição, conflito de interesse e imutabilidade após
o registro. A auditoria não bloqueia o parecer: divergências geram alerta e
evento ``application.final_decision_divergence_alert``.

RGN-001 acrescenta a segregação de funções: o ator que revisou a submissão de
auditoria vigente não registra o Parecer Final da mesma inscrição. A exceção é
nominal, exige aprovador superior distinto e motivo, e é registrada em campos
próprios com o evento ``application.final_decision_segregation_exception``.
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


def current_audit_reviewer_id(application: ServiceApplication) -> int | None:
    """Retorna o revisor da submissão de auditoria vigente, se houver."""
    from audits.models import DatasetAuditReview

    return (
        DatasetAuditReview.objects.filter(
            submission__application=application,
            submission__is_current=True,
            is_current=True,
        )
        .order_by("-revision_number", "-reviewed_at", "-pk")
        .values_list("reviewer_id", flat=True)
        .first()
    )


def is_divergent(
    application: ServiceApplication,
    decision: str | ServiceApplication.FinalDecision,
) -> bool:
    """Indica se o Parecer pretendido diverge do resultado da auditoria."""
    decision_enum = ServiceApplication.FinalDecision(decision)
    audit_state = application.dataset_audit_state
    if decision_enum == ServiceApplication.FinalDecision.APPROVED_AS_PROJECT:
        return audit_state != ServiceApplication.DatasetAuditState.APPROVED
    if decision_enum == ServiceApplication.FinalDecision.NOT_APPROVED:
        return audit_state == ServiceApplication.DatasetAuditState.APPROVED
    return False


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
        acknowledge_divergence: bool = False,
        exception_approved_by: Any = None,
        exception_reason: str | None = None,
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

            reviewer_id = current_audit_reviewer_id(locked)
            exception_approver = self._validate_segregation(
                decided_by=decided_by,
                reviewer_id=reviewer_id,
                exception_approved_by=exception_approved_by,
                exception_reason=exception_reason,
            )

            divergence = self._is_divergent(locked, decision_enum)
            self._assert_divergence_acknowledged(
                divergence=divergence,
                acknowledge_divergence=acknowledge_divergence,
                note=note,
            )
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

            if exception_approver is not None:
                record_application_event(
                    application=locked,
                    event_code="application.final_decision_segregation_exception",
                    actor=decided_by,
                    description=(
                        "Exceção nominal de segregação do Parecer Final aprovada "
                        "por superior distinto."
                    ),
                    metadata={
                        "decided_by_id": getattr(decided_by, "pk", None),
                        "reviewer_id": reviewer_id,
                        "exception_approved_by_id": exception_approver.pk,
                        "exception_reason": exception_reason,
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
            locked.final_decision_exception_approved_by = exception_approver
            locked.final_decision_exception_reason = (
                (exception_reason or "").strip() if exception_approver else None
            )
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
                    "final_decision_exception_approved_by",
                    "final_decision_exception_reason",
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
        self._assert_reanalysis_completed(application)

    @staticmethod
    def _assert_reanalysis_completed(application: ServiceApplication) -> None:
        """Bloqueia o Parecer enquanto a submissão corrigida não for reanalisada.

        Uma revisão corretiva reabre a submissão vigente (``state=submitted``)
        preservando uma revisão ``is_current``; nesse intervalo o Parecer Final
        não pode ser registrado, independentemente de quem seja o decisor.
        """
        from audits.models import DatasetAuditReview, DatasetAuditSubmission

        submission = (
            DatasetAuditSubmission.objects.filter(
                application=application, is_current=True
            )
            .order_by("-submitted_at", "-pk")
            .first()
        )
        if (
            submission is None
            or submission.state != DatasetAuditSubmission.State.SUBMITTED
        ):
            return
        if DatasetAuditReview.objects.filter(
            submission=submission, is_current=True
        ).exists():
            raise FinalDecisionError(
                "O Parecer Final está bloqueado até a reanálise da submissão "
                "de auditoria corrigida."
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

    def _validate_segregation(
        self,
        *,
        decided_by: Any,
        reviewer_id: int | None,
        exception_approved_by: Any,
        exception_reason: str | None,
    ) -> Any:
        """Garante que o revisor da auditoria não decida sem exceção nominal."""
        decided_by_id = getattr(decided_by, "pk", None)
        if reviewer_id is None or reviewer_id != decided_by_id:
            return None

        approver = self._resolve_superior_approver(exception_approved_by)
        reason = (exception_reason or "").strip()
        if approver is None or not reason:
            raise FinalDecisionError(
                "Quem revisou a auditoria não pode registrar o Parecer Final. "
                "A exceção exige aprovador superior nominal e motivo registrado."
            )
        if approver.pk in {decided_by_id, reviewer_id}:
            raise FinalDecisionError(
                "O aprovador da exceção deve ser distinto do decisor e do revisor."
            )

        from users.models import User

        if not (
            getattr(approver, "is_superuser", False)
            or getattr(approver, "role", None) == User.Role.ADMINISTRATOR
        ):
            raise FinalDecisionError(
                "A exceção de segregação exige aprovador Administrador."
            )
        return approver

    @staticmethod
    def _resolve_superior_approver(value: Any) -> Any:
        if value is None or value == "":
            return None

        from users.models import User

        if isinstance(value, User):
            return value
        try:
            return User.objects.get(pk=value)
        except (User.DoesNotExist, TypeError, ValueError) as exc:
            raise FinalDecisionError(
                "Aprovador superior da exceção inválido."
            ) from exc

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
    def _assert_divergence_acknowledged(
        *,
        divergence: bool,
        acknowledge_divergence: bool,
        note: str | None,
    ) -> None:
        if not divergence:
            return
        if not acknowledge_divergence:
            raise FinalDecisionError(
                "O Parecer divergente da auditoria exige ciência registrada "
                "do alerta de divergência."
            )
        if not (note or "").strip():
            raise FinalDecisionError(
                "O Parecer divergente da auditoria exige fundamentação "
                "registrada."
            )

    @staticmethod
    def _is_divergent(
        application: ServiceApplication, decision: ServiceApplication.FinalDecision
    ) -> bool:
        return is_divergent(application, decision)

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
            total_paid = sum(
                (fee.paid_amount for fee in application.fee_requirements.all()),
                Decimal("0.00"),
            )
            if total_paid >= APPLICATION_FEE_CONSULTATION:
                # Já coberto pela modalidade de Consulta: nenhuma cobrança nova.
                pass
            elif total_paid > Decimal("0.00"):
                # Complemento calculado apenas sobre o valor efetivamente pago.
                self.fee_service.create_supplement_fee(
                    application,
                    amount=APPLICATION_FEE_CONSULTATION - total_paid,
                )
            else:
                # Nada pago: a taxa inicial única assume o valor da Consulta,
                # sem criar uma segunda taxa sobre valor não pago.
                self._align_application_fee(
                    app_fee,
                    amount=APPLICATION_FEE_CONSULTATION,
                    reason="Alinhada à modalidade Consulta.",
                )
        application.modality = ServiceApplication.Modality.CONSULTATION
        application.dataset_audit_required = False
        application.dataset_audit_state = (
            ServiceApplication.DatasetAuditState.NOT_REQUIRED
        )
        application.modality_credit_amount = Decimal("0.00")
        application.lifecycle_status = (
            ServiceApplication.LifecycleStatus.APPROVED_AS_CONSULTATION
        )

    @staticmethod
    def _align_application_fee(
        fee: FeeRequirement, *, amount: Decimal, reason: str
    ) -> None:
        """Alinha a taxa inicial única ao valor da modalidade atual."""
        from payments.modality import cancel_open_instruments

        cancel_open_instruments(fee, reason)
        fee.base_amount = amount
        fee.adjustment_amount = Decimal("0.00")
        fee.amount = amount
        fee.save(
            update_fields=[
                "base_amount",
                "adjustment_amount",
                "amount",
                "updated_at",
            ]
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
