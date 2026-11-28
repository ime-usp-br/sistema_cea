"""Agendamentos e feedbacks do fluxo acadêmico 09/11 (RN-025/026/027/031).

A Triagem de Projeto e a Reunião de Consulta são agendadas pela Secretaria
somente após a taxa inicial paga/isenta (RN-025). O docente registra apenas o
feedback; na Triagem, ``screening_completed`` encaminha a inscrição para a
seleção manual de auditoria. A decisão final de Projeto é soberana e vive em
``FinalDecisionService`` — não na triagem. Na Consulta, a Secretaria decide se
``approved_as_project`` (promoção ao fluxo de Projeto), ``approved_as_consultation``
ou ``not_approved``.
"""

from __future__ import annotations

from datetime import date, datetime
from datetime import time as time_type
from decimal import Decimal
from typing import Any

from django.db import transaction
from django.utils import timezone

from applications.models import ServiceApplication
from payments.models import FeeRequirement

from .models import ConsultationMeeting, ProjectScreening

MEETING_MODE_ONLINE = "online"
MEETING_MODE_IN_PERSON = "in_person"


class MeetingDomainError(ValueError):
    """Erro de domínio para o módulo de agendamentos e decisões."""


def _validate_meeting_mode_fields(
    *,
    meeting_mode: str,
    virtual_link: str | None,
    place: str | None,
) -> None:
    if meeting_mode == MEETING_MODE_ONLINE:
        if not virtual_link:
            raise MeetingDomainError(
                "Reuniões online exigem um link de vídeo (virtual_link)."
            )
        if place:
            raise MeetingDomainError(
                "Reuniões online não devem informar um local presencial."
            )
    elif meeting_mode == MEETING_MODE_IN_PERSON:
        if not place:
            raise MeetingDomainError(
                "Reuniões presenciais exigem um local (place)."
            )
        if virtual_link:
            raise MeetingDomainError(
                "Reuniões presenciais não devem informar um link de vídeo."
            )
    else:
        raise MeetingDomainError(f"Modo de reunião inválido: {meeting_mode}.")


def _assert_initial_fee_settled(application: ServiceApplication) -> None:
    """RN-025: a taxa inicial precisa estar paga ou isenta (legado preservado)."""
    if application.origin == ServiceApplication.Origin.IMPORTED:
        return
    app_fee = application.fee_requirements.filter(
        fee_type=FeeRequirement.FeeType.APPLICATION_FEE
    ).first()
    if app_fee is None or not (app_fee.is_paid or app_fee.is_waived):
        raise MeetingDomainError(
            "A taxa de inscrição precisa estar paga ou isenta antes do agendamento (RN-025)."
        )


class ProjectScreeningService:
    """Triagem de Projeto: apenas feedback (sem decisão final)."""

    def _reopen_or_reject_existing(self, application: ServiceApplication) -> ProjectScreening | None:
        existing = ProjectScreening.objects.filter(application=application).first()
        if existing is None:
            return None
        if existing.state != ProjectScreening.State.CANCELED:
            raise MeetingDomainError("Esta inscrição já possui uma triagem agendada.")
        return existing

    def schedule_screening(
        self,
        *,
        application: ServiceApplication,
        scheduled_by: Any,
        scheduled_date: date,
        scheduled_time: time_type,
        meeting_mode: str,
        virtual_link: str | None = None,
        place: str | None = None,
    ) -> ProjectScreening:
        if application.soft_deleted_at is not None:
            raise MeetingDomainError("Inscrições na Lixeira não podem ser agendadas.")
        if application.modality != ServiceApplication.Modality.PROJECT:
            raise MeetingDomainError("Triagens são exclusivas de inscrições de Projeto.")
        if (
            application.lifecycle_status
            != ServiceApplication.LifecycleStatus.AWAITING_SCREENING_SCHEDULING
        ):
            raise MeetingDomainError(
                "A inscrição não está aguardando o agendamento da triagem."
            )
        _assert_initial_fee_settled(application)
        existing = self._reopen_or_reject_existing(application)
        _validate_meeting_mode_fields(
            meeting_mode=meeting_mode,
            virtual_link=virtual_link,
            place=place,
        )
        with transaction.atomic():
            if existing is None:
                screening = ProjectScreening.objects.create(
                    application=application,
                    scheduled_date=scheduled_date,
                    scheduled_time=scheduled_time,
                    meeting_mode=meeting_mode,
                    virtual_link=virtual_link,
                    place=place,
                    state=ProjectScreening.State.SCHEDULED,
                )
                event_code = "meeting.screening_scheduled"
            else:
                # Reabre a triagem cancelada sem apagar histórico (RN-026).
                screening = existing
                screening.scheduled_date = scheduled_date
                screening.scheduled_time = scheduled_time
                screening.meeting_mode = meeting_mode
                screening.virtual_link = virtual_link
                screening.place = place
                screening.state = ProjectScreening.State.SCHEDULED
                screening.decision = None
                screening.decision_note = None
                screening.teacher_feedback = None
                screening.save(
                    update_fields=[
                        "scheduled_date",
                        "scheduled_time",
                        "meeting_mode",
                        "virtual_link",
                        "place",
                        "state",
                        "decision",
                        "decision_note",
                        "teacher_feedback",
                        "updated_at",
                    ]
                )
                event_code = "meeting.screening_rescheduled"
            application.lifecycle_status = (
                ServiceApplication.LifecycleStatus.AWAITING_SCREENING_RESULT
            )
            application.save(update_fields=["lifecycle_status", "updated_at"])
            record_event = _record_event()
            record_event(
                application=application,
                event_code=event_code,
                actor=scheduled_by,
                description=f"Triagem agendada para {scheduled_date} às {scheduled_time}.",
                metadata={"screening_id": screening.pk, "mode": meeting_mode},
            )
        from notifications.services import NotificationService

        NotificationService().notify_screening_scheduled(application, screening)
        return screening

    def reschedule_screening(
        self,
        *,
        screening: ProjectScreening,
        rescheduled_by: Any,
        scheduled_date: date,
        scheduled_time: time_type,
        meeting_mode: str | None = None,
        virtual_link: str | None = None,
        place: str | None = None,
    ) -> ProjectScreening:
        application = screening.application
        if screening.state == ProjectScreening.State.CANCELED:
            raise MeetingDomainError("Triagens canceladas não podem ser reagendadas.")
        if screening.state == ProjectScreening.State.COMPLETED:
            raise MeetingDomainError(
                "Triagens concluídas são imutáveis e não podem ser reagendadas."
            )
        if (
            application.lifecycle_status
            != ServiceApplication.LifecycleStatus.AWAITING_SCREENING_RESULT
        ):
            raise MeetingDomainError(
                "A triagem não pode ser reagendada após o avanço da inscrição."
            )
        mode = meeting_mode or screening.meeting_mode
        link = virtual_link if virtual_link is not None else screening.virtual_link
        local = place if place is not None else screening.place
        if mode == MEETING_MODE_ONLINE:
            local = None
        elif mode == MEETING_MODE_IN_PERSON:
            link = None
        _validate_meeting_mode_fields(meeting_mode=mode, virtual_link=link, place=local)
        with transaction.atomic():
            screening.scheduled_date = scheduled_date
            screening.scheduled_time = scheduled_time
            screening.meeting_mode = mode
            screening.virtual_link = link
            screening.place = local
            screening.state = ProjectScreening.State.RESCHEDULED
            # Reagendamento de "não realizada" inicia novo ciclo de feedback.
            screening.teacher_feedback = None
            screening.save(
                update_fields=[
                    "scheduled_date",
                    "scheduled_time",
                    "meeting_mode",
                    "virtual_link",
                    "place",
                    "state",
                    "teacher_feedback",
                    "updated_at",
                ]
            )
            _record_event()(
                application=application,
                event_code="meeting.screening_rescheduled",
                actor=rescheduled_by,
                description=f"Triagem reagendada para {scheduled_date} às {scheduled_time}.",
                metadata={"screening_id": screening.pk},
            )
        from notifications.services import NotificationService

        NotificationService().notify_screening_scheduled(application, screening)
        return screening

    def cancel_screening(
        self,
        *,
        screening: ProjectScreening,
        canceled_by: Any,
    ) -> ProjectScreening:
        application = screening.application
        if screening.state == ProjectScreening.State.CANCELED:
            raise MeetingDomainError("Esta triagem já foi cancelada.")
        if screening.state == ProjectScreening.State.COMPLETED:
            raise MeetingDomainError("Triagens concluídas não podem ser canceladas.")
        with transaction.atomic():
            screening.state = ProjectScreening.State.CANCELED
            screening.save(update_fields=["state", "updated_at"])
            application.lifecycle_status = (
                ServiceApplication.LifecycleStatus.AWAITING_SCREENING_SCHEDULING
            )
            application.save(update_fields=["lifecycle_status", "updated_at"])
            _record_event()(
                application=application,
                event_code="meeting.screening_canceled",
                actor=canceled_by,
                description="Triagem cancelada.",
                metadata={"screening_id": screening.pk},
            )
        from notifications.services import NotificationService

        NotificationService().notify_screening_canceled(application, screening)
        return screening

    def record_feedback(
        self,
        *,
        screening: ProjectScreening,
        recorded_by: Any,
        teacher_feedback: str,
    ) -> ProjectScreening:
        application = screening.application
        if screening.state == ProjectScreening.State.CANCELED:
            raise MeetingDomainError(
                "Triagens canceladas não podem receber feedback."
            )
        if screening.state == ProjectScreening.State.COMPLETED:
            raise MeetingDomainError(
                "Triagens concluídas são imutáveis e não aceitam novo feedback."
            )
        if (
            application.lifecycle_status
            != ServiceApplication.LifecycleStatus.AWAITING_SCREENING_RESULT
        ):
            raise MeetingDomainError(
                "O feedback não pode ser alterado após o avanço da inscrição."
            )
        now = timezone.now()
        scheduled_dt = _combine_aware(screening.scheduled_date, screening.scheduled_time)
        if now <= scheduled_dt:
            raise MeetingDomainError(
                "O feedback do docente só pode ser registrado após a data e hora do evento."
            )
        feedback_enum = ProjectScreening.TeacherFeedback(teacher_feedback)
        with transaction.atomic():
            screening.teacher_feedback = feedback_enum.value
            update_fields = ["teacher_feedback", "updated_at"]
            if feedback_enum == ProjectScreening.TeacherFeedback.SCREENING_COMPLETED:
                screening.state = ProjectScreening.State.COMPLETED
                update_fields.append("state")
                application.lifecycle_status = (
                    ServiceApplication.LifecycleStatus.AWAITING_AUDIT_SELECTION
                )
                application.save(
                    update_fields=["lifecycle_status", "updated_at"]
                )
            screening.save(update_fields=update_fields)
            _record_event()(
                application=application,
                event_code="meeting.screening_feedback_recorded",
                actor=recorded_by,
                description=f"Feedback da triagem: {feedback_enum.value}.",
                metadata={"screening_id": screening.pk},
            )
        return screening

    def close_not_completed_screening(
        self,
        *,
        screening: ProjectScreening,
        decided_by: Any,
    ) -> ProjectScreening:
        """Encerra faltoso como "Não aprovado" (RN-027)."""
        if screening.state == ProjectScreening.State.CANCELED:
            raise MeetingDomainError("Triagens canceladas não podem ser encerradas.")
        if screening.teacher_feedback != (
            ProjectScreening.TeacherFeedback.SCREENING_NOT_COMPLETED.value
        ):
            raise MeetingDomainError(
                "Só é possível encerrar como 'Não aprovado' após feedback de "
                "triagem não realizada."
            )
        application = screening.application
        with transaction.atomic():
            application.lifecycle_status = (
                ServiceApplication.LifecycleStatus.NOT_APPROVED
            )
            application.save(update_fields=["lifecycle_status", "updated_at"])
            _record_event()(
                application=application,
                event_code="meeting.screening_not_completed_closed",
                actor=decided_by,
                description="Inscrição encerrada como Não aprovado (faltoso).",
                metadata={"screening_id": screening.pk},
            )
        return screening


class ConsultationMeetingService:
    """Reunião de Consulta e promoção a Projeto (RN-031)."""

    def _reopen_or_reject_existing(self, application: ServiceApplication) -> ConsultationMeeting | None:
        existing = ConsultationMeeting.objects.filter(application=application).first()
        if existing is None:
            return None
        if existing.state != ConsultationMeeting.State.CANCELED:
            raise MeetingDomainError("Esta inscrição já possui uma reunião agendada.")
        return existing

    def schedule_consultation(
        self,
        *,
        application: ServiceApplication,
        scheduled_by: Any,
        scheduled_date: date,
        scheduled_time: time_type,
        meeting_mode: str,
        virtual_link: str | None = None,
        place: str | None = None,
    ) -> ConsultationMeeting:
        if application.soft_deleted_at is not None:
            raise MeetingDomainError("Inscrições na Lixeira não podem ser agendadas.")
        if application.modality != ServiceApplication.Modality.CONSULTATION:
            raise MeetingDomainError(
                "Reuniões são exclusivas de inscrições de Consulta."
            )
        if (
            application.lifecycle_status
            != ServiceApplication.LifecycleStatus.AWAITING_CONSULTATION_SCHEDULING
        ):
            raise MeetingDomainError(
                "A inscrição não está aguardando o agendamento da reunião."
            )
        _assert_initial_fee_settled(application)
        existing = self._reopen_or_reject_existing(application)
        _validate_meeting_mode_fields(
            meeting_mode=meeting_mode,
            virtual_link=virtual_link,
            place=place,
        )
        with transaction.atomic():
            if existing is None:
                meeting = ConsultationMeeting.objects.create(
                    application=application,
                    scheduled_date=scheduled_date,
                    scheduled_time=scheduled_time,
                    meeting_mode=meeting_mode,
                    virtual_link=virtual_link,
                    place=place,
                    state=ConsultationMeeting.State.SCHEDULED,
                )
                event_code = "meeting.consultation_scheduled"
            else:
                meeting = existing
                meeting.scheduled_date = scheduled_date
                meeting.scheduled_time = scheduled_time
                meeting.meeting_mode = meeting_mode
                meeting.virtual_link = virtual_link
                meeting.place = place
                meeting.state = ConsultationMeeting.State.SCHEDULED
                meeting.decision = None
                meeting.decision_note = None
                meeting.teacher_feedback = None
                meeting.save(
                    update_fields=[
                        "scheduled_date",
                        "scheduled_time",
                        "meeting_mode",
                        "virtual_link",
                        "place",
                        "state",
                        "decision",
                        "decision_note",
                        "teacher_feedback",
                        "updated_at",
                    ]
                )
                event_code = "meeting.consultation_rescheduled"
            application.lifecycle_status = (
                ServiceApplication.LifecycleStatus.AWAITING_CONSULTATION_RESULT
            )
            application.save(update_fields=["lifecycle_status", "updated_at"])
            _record_event()(
                application=application,
                event_code=event_code,
                actor=scheduled_by,
                description=f"Reunião agendada para {scheduled_date} às {scheduled_time}.",
                metadata={"meeting_id": meeting.pk, "mode": meeting_mode},
            )
        from notifications.services import NotificationService

        NotificationService().notify_consultation_scheduled(application, meeting)
        return meeting

    def reschedule_consultation(
        self,
        *,
        meeting: ConsultationMeeting,
        rescheduled_by: Any,
        scheduled_date: date,
        scheduled_time: time_type,
        meeting_mode: str | None = None,
        virtual_link: str | None = None,
        place: str | None = None,
    ) -> ConsultationMeeting:
        application = meeting.application
        if meeting.state == ConsultationMeeting.State.CANCELED:
            raise MeetingDomainError("Reuniões canceladas não podem ser reagendadas.")
        if meeting.state == ConsultationMeeting.State.COMPLETED:
            raise MeetingDomainError(
                "Reuniões concluídas são imutáveis e não podem ser reagendadas."
            )
        if (
            application.lifecycle_status
            != ServiceApplication.LifecycleStatus.AWAITING_CONSULTATION_RESULT
        ):
            raise MeetingDomainError(
                "A reunião não pode ser reagendada após o avanço da inscrição."
            )
        mode = meeting_mode or meeting.meeting_mode
        link = virtual_link if virtual_link is not None else meeting.virtual_link
        local = place if place is not None else meeting.place
        if mode == MEETING_MODE_ONLINE:
            local = None
        elif mode == MEETING_MODE_IN_PERSON:
            link = None
        _validate_meeting_mode_fields(meeting_mode=mode, virtual_link=link, place=local)
        with transaction.atomic():
            meeting.scheduled_date = scheduled_date
            meeting.scheduled_time = scheduled_time
            meeting.meeting_mode = mode
            meeting.virtual_link = link
            meeting.place = local
            meeting.state = ConsultationMeeting.State.RESCHEDULED
            meeting.teacher_feedback = None
            meeting.save(
                update_fields=[
                    "scheduled_date",
                    "scheduled_time",
                    "meeting_mode",
                    "virtual_link",
                    "place",
                    "state",
                    "teacher_feedback",
                    "updated_at",
                ]
            )
            _record_event()(
                application=application,
                event_code="meeting.consultation_rescheduled",
                actor=rescheduled_by,
                description=f"Reunião reagendada para {scheduled_date} às {scheduled_time}.",
                metadata={"meeting_id": meeting.pk},
            )
        from notifications.services import NotificationService

        NotificationService().notify_consultation_scheduled(application, meeting)
        return meeting

    def cancel_consultation(
        self,
        *,
        meeting: ConsultationMeeting,
        canceled_by: Any,
    ) -> ConsultationMeeting:
        application = meeting.application
        if meeting.state == ConsultationMeeting.State.CANCELED:
            raise MeetingDomainError("Esta reunião já foi cancelada.")
        if meeting.state == ConsultationMeeting.State.COMPLETED:
            raise MeetingDomainError("Reuniões concluídas não podem ser canceladas.")
        with transaction.atomic():
            meeting.state = ConsultationMeeting.State.CANCELED
            meeting.save(update_fields=["state", "updated_at"])
            application.lifecycle_status = (
                ServiceApplication.LifecycleStatus.AWAITING_CONSULTATION_SCHEDULING
            )
            application.save(update_fields=["lifecycle_status", "updated_at"])
            _record_event()(
                application=application,
                event_code="meeting.consultation_canceled",
                actor=canceled_by,
                description="Reunião cancelada.",
                metadata={"meeting_id": meeting.pk},
            )
        from notifications.services import NotificationService

        NotificationService().notify_consultation_canceled(application, meeting)
        return meeting

    def record_feedback(
        self,
        *,
        meeting: ConsultationMeeting,
        recorded_by: Any,
        teacher_feedback: str,
    ) -> ConsultationMeeting:
        application = meeting.application
        if meeting.state == ConsultationMeeting.State.CANCELED:
            raise MeetingDomainError(
                "Reuniões canceladas não podem receber feedback."
            )
        if meeting.state == ConsultationMeeting.State.COMPLETED:
            raise MeetingDomainError(
                "Reuniões concluídas são imutáveis e não aceitam novo feedback."
            )
        if (
            application.lifecycle_status
            != ServiceApplication.LifecycleStatus.AWAITING_CONSULTATION_RESULT
        ):
            raise MeetingDomainError(
                "O feedback não pode ser alterado após o avanço da inscrição."
            )
        now = timezone.now()
        scheduled_dt = _combine_aware(meeting.scheduled_date, meeting.scheduled_time)
        if now <= scheduled_dt:
            raise MeetingDomainError(
                "O feedback do docente só pode ser registrado após a data e hora do evento."
            )
        feedback_enum = ConsultationMeeting.TeacherFeedback(teacher_feedback)
        with transaction.atomic():
            meeting.teacher_feedback = feedback_enum.value
            update_fields = ["teacher_feedback", "updated_at"]
            if (
                feedback_enum
                == ConsultationMeeting.TeacherFeedback.CONSULTATION_COMPLETED
            ):
                meeting.state = ConsultationMeeting.State.COMPLETED
                update_fields.append("state")
            meeting.save(update_fields=update_fields)
            _record_event()(
                application=application,
                event_code="meeting.consultation_feedback_recorded",
                actor=recorded_by,
                description=f"Feedback da reunião: {feedback_enum.value}.",
                metadata={"meeting_id": meeting.pk},
            )
        return meeting

    def record_decision(
        self,
        *,
        meeting: ConsultationMeeting,
        decided_by: Any,
        decision: str,
        decision_note: str | None = None,
    ) -> ConsultationMeeting:
        application = meeting.application
        from users.permissions import assert_no_conflict_of_interest

        assert_no_conflict_of_interest(decided_by, application=application)
        if meeting.state == ConsultationMeeting.State.CANCELED:
            raise MeetingDomainError(
                "Reuniões canceladas não podem receber decisão."
            )
        if meeting.decision is not None:
            raise MeetingDomainError("A decisão desta reunião é imutável.")
        if (
            application.lifecycle_status
            != ServiceApplication.LifecycleStatus.AWAITING_CONSULTATION_RESULT
        ):
            raise MeetingDomainError(
                "A inscrição não está aguardando o resultado da reunião."
            )
        if meeting.teacher_feedback is None:
            raise MeetingDomainError(
                "O feedback do docente deve ser registrado antes da decisão da reunião."
            )
        decision_enum = ConsultationMeeting.Decision(decision)
        if meeting.teacher_feedback in {
            ConsultationMeeting.TeacherFeedback.CONSULTATION_NOT_COMPLETED.value
        } and decision_enum != ConsultationMeeting.Decision.NOT_APPROVED:
            raise MeetingDomainError(
                "Reunião não realizada só pode ser encerrada como Não aprovado "
                "ou reagendada (RN-027)."
            )
        with transaction.atomic():
            meeting.decision = decision_enum.value
            meeting.decision_note = decision_note
            meeting.state = ConsultationMeeting.State.COMPLETED
            meeting.save(
                update_fields=["decision", "decision_note", "state", "updated_at"]
            )
            if decision_enum == ConsultationMeeting.Decision.APPROVED_AS_PROJECT:
                self._promote_to_project(application, decided_by)
            elif decision_enum == ConsultationMeeting.Decision.APPROVED_AS_CONSULTATION:
                application.modality = ServiceApplication.Modality.CONSULTATION
                application.dataset_audit_required = False
                application.dataset_audit_state = (
                    ServiceApplication.DatasetAuditState.NOT_REQUIRED
                )
                application.modality_credit_amount = Decimal("0.00")
                application.lifecycle_status = (
                    ServiceApplication.LifecycleStatus.APPROVED_AS_CONSULTATION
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
            else:
                self._apply_not_approved(application, decided_by)
            _record_event()(
                application=application,
                event_code="meeting.consultation_decided",
                actor=decided_by,
                description=f"Decisão da reunião: {decision_enum.value}.",
                metadata={"meeting_id": meeting.pk, "decision": decision_enum.value},
            )
        from notifications.services import NotificationService

        NotificationService().notify_consultation_decided(application, meeting)
        return meeting

    def _promote_to_project(
        self, application: ServiceApplication, decided_by: Any
    ) -> None:
        """Encaminha Consulta aprovada como Projeto ao fluxo unificado (RN-031)."""
        from payments.modality import ModalityChangeService

        ModalityChangeService().convert_to_project(
            application=application,
            decided_by=decided_by,
            note="Consulta promovida a Projeto na reunião.",
        )
        application.refresh_from_db()
        application.lifecycle_status = (
            ServiceApplication.LifecycleStatus.AWAITING_AUDIT_SELECTION
        )
        application.dataset_audit_required = application.owner_id is not None
        application.dataset_audit_state = None
        application.save(
            update_fields=[
                "lifecycle_status",
                "dataset_audit_required",
                "dataset_audit_state",
                "updated_at",
            ]
        )

    @staticmethod
    def _apply_not_approved(
        application: ServiceApplication, decided_by: Any
    ) -> None:
        from payments.charges import cancel_fee_if_unpaid, cancel_open_charges
        from payments.models import FeeRequirement

        cancel_open_charges(
            application, actor=decided_by, reason="Reunião de consulta não aprovada."
        )
        for fee_type in (
            FeeRequirement.FeeType.PROJECT_FEE,
            FeeRequirement.FeeType.SUPPLEMENT_FEE,
        ):
            future = application.fee_requirements.filter(fee_type=fee_type).first()
            if future is not None and not future.is_paid:
                cancel_fee_if_unpaid(
                    future,
                    actor=decided_by,
                    reason="Reunião de consulta não aprovada.",
                )
        application.lifecycle_status = ServiceApplication.LifecycleStatus.NOT_APPROVED
        application.save(update_fields=["lifecycle_status", "updated_at"])


def _record_event():
    from applications.events import record_application_event

    return record_application_event


def _combine_aware(scheduled_date: date, scheduled_time: time_type) -> datetime:
    """Combina data e hora agendadas em um datetime timezone-aware."""
    naive = datetime.combine(scheduled_date, scheduled_time)
    if timezone.is_aware(naive):
        return naive
    return timezone.make_aware(naive)
