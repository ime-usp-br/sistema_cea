from datetime import date, time
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.test import TestCase
from django.urls import reverse

from applications.final_decision import FinalDecisionError, FinalDecisionService
from applications.models import ServiceApplication
from meetings.models import ConsultationMeeting, ProjectScreening
from meetings.services import (
    ConsultationMeetingService,
    MeetingDomainError,
    ProjectScreeningService,
)
from payments.models import FeeRequirement, PaymentInstrument
from terms.models import AcademicTerm
from users.models import User

FUTURE_DATE = date(2099, 1, 1)
FUTURE_TIME = time(10, 0)
PAST_DATE = date(2000, 1, 1)
PAST_TIME = time(0, 0)


class MeetingScenarioTests(TestCase):
    def setUp(self) -> None:
        self.teacher = User.objects.create_user(
            username="teacher1",
            email="teacher1@example.com",
            password="pass",
            role=User.Role.TEACHER,
        )
        self.secretariat = User.objects.create_user(
            username="secretariat1",
            email="secretariat1@example.com",
            password="pass",
            role=User.Role.SECRETARIAT,
        )
        self.term = AcademicTerm.objects.create(year=2026, period="first")
        self.screening_service = ProjectScreeningService()
        self.consultation_service = ConsultationMeetingService()

    def _application(
        self,
        *,
        modality: str,
        lifecycle_status: str,
        protocol: str,
        owner: User | None = None,
        credit: Decimal | None = None,
        with_fee: bool = True,
    ) -> ServiceApplication:
        application = ServiceApplication.objects.create(
            term=self.term,
            owner=owner or self.teacher,
            protocol=protocol,
            modality=modality,
            lifecycle_status=lifecycle_status,
            modality_credit_amount=credit or Decimal("0.00"),
            researcher_name="Maria Pesquisadora",
            contact_email="maria@example.com",
        )
        if with_fee:
            amount = (
                Decimal("80.00")
                if modality == "project"
                else Decimal("140.00")
            )
            self.make_paid_app_fee(application, amount)
        return application

    def project_awaiting_scheduling(self, **kwargs) -> ServiceApplication:
        return self._application(
            modality="project",
            lifecycle_status=ServiceApplication.LifecycleStatus.AWAITING_SCREENING_SCHEDULING,
            protocol="111000111",
            **kwargs,
        )

    def consultation_awaiting_scheduling(self, **kwargs) -> ServiceApplication:
        return self._application(
            modality="consultation",
            lifecycle_status=ServiceApplication.LifecycleStatus.AWAITING_CONSULTATION_SCHEDULING,
            protocol="222000222",
            **kwargs,
        )

    def make_paid_app_fee(self, application: ServiceApplication, amount: Decimal) -> FeeRequirement:
        fee = application.fee_requirements.filter(
            fee_type=FeeRequirement.FeeType.APPLICATION_FEE
        ).first()
        if fee is None:
            fee = FeeRequirement.objects.create(
                application=application,
                fee_type=FeeRequirement.FeeType.APPLICATION_FEE,
                base_amount=amount,
                adjustment_amount=Decimal("0.00"),
                amount=amount,
                reason="Taxa de inscrição",
            )
        if not fee.payment_instruments.filter(
            state=PaymentInstrument.State.PAID
        ).exists():
            PaymentInstrument.objects.create(
                fee_requirement=fee,
                method=PaymentInstrument.Method.MANUAL,
                state=PaymentInstrument.State.PAID,
                amount=amount,
                paid_at=self.term.created_at,
            )
        return fee

    def schedule_project(self, application: ServiceApplication, **kwargs) -> ProjectScreening:
        return self.screening_service.schedule_screening(
            application=application,
            scheduled_by=self.secretariat,
            scheduled_date=kwargs.get("scheduled_date", FUTURE_DATE),
            scheduled_time=kwargs.get("scheduled_time", FUTURE_TIME),
            meeting_mode=kwargs.get("meeting_mode", "online"),
            virtual_link=kwargs.get("virtual_link", "https://meet.example.com/sala"),
            place=kwargs.get("place"),
        )

    def schedule_consultation(self, application: ServiceApplication, **kwargs) -> ConsultationMeeting:
        return self.consultation_service.schedule_consultation(
            application=application,
            scheduled_by=self.secretariat,
            scheduled_date=kwargs.get("scheduled_date", FUTURE_DATE),
            scheduled_time=kwargs.get("scheduled_time", FUTURE_TIME),
            meeting_mode=kwargs.get("meeting_mode", "online"),
            virtual_link=kwargs.get("virtual_link", "https://meet.example.com/sala"),
            place=kwargs.get("place"),
        )

    # TS-MEET-001
    def test_TS_MEET_001_agendar_triagem_para_projeto(self) -> None:
        application = self.project_awaiting_scheduling()
        screening = self.schedule_project(application)
        self.assertEqual(ProjectScreening.objects.count(), 1)
        self.assertEqual(screening.application_id, application.pk)
        self.assertEqual(screening.state, ProjectScreening.State.SCHEDULED)
        application.refresh_from_db()
        self.assertEqual(
            application.lifecycle_status,
            ServiceApplication.LifecycleStatus.AWAITING_SCREENING_RESULT,
        )
        self.assertTrue(
            application.events.filter(event_code="meeting.screening_scheduled").exists()
        )

    # TS-MEET-013
    def test_TS_MEET_013_reagendamento_trocando_modo_limpa_campos_corretamente(self) -> None:
        """Trocar Online -> Presencial limpa o link antigo sem disparar erro (Gap 2)."""
        application = self.project_awaiting_scheduling()
        screening = self.schedule_project(
            application,
            meeting_mode="online",
            virtual_link="https://meet.google.com/abc",
            place=None,
        )

        rescheduled = self.screening_service.reschedule_screening(
            screening=screening,
            rescheduled_by=self.secretariat,
            scheduled_date=FUTURE_DATE,
            scheduled_time=FUTURE_TIME,
            meeting_mode="in_person",
            virtual_link=None,
            place="Sala 1 - IME",
        )

        rescheduled.refresh_from_db()
        self.assertEqual(rescheduled.meeting_mode, "in_person")
        self.assertEqual(rescheduled.place, "Sala 1 - IME")
        self.assertIsNone(rescheduled.virtual_link)

    # TS-MEET-013 (consulta) — mesma transição no fluxo de reuniões
    def test_TS_MEET_013_reagendamento_consulta_troca_para_online_limpa_local(self) -> None:
        application = self.consultation_awaiting_scheduling()
        meeting = self.schedule_consultation(
            application,
            meeting_mode="in_person",
            virtual_link=None,
            place="Sala 1 - IME",
        )

        rescheduled = self.consultation_service.reschedule_consultation(
            meeting=meeting,
            rescheduled_by=self.secretariat,
            scheduled_date=FUTURE_DATE,
            scheduled_time=FUTURE_TIME,
            meeting_mode="online",
            virtual_link="https://meet.google.com/xyz",
            place=None,
        )

        rescheduled.refresh_from_db()
        self.assertEqual(rescheduled.meeting_mode, "online")
        self.assertEqual(rescheduled.virtual_link, "https://meet.google.com/xyz")
        self.assertIsNone(rescheduled.place)

    # TS-MEET-002
    def test_TS_MEET_002_bloquear_triagem_para_consulta(self) -> None:
        application = self.consultation_awaiting_scheduling()
        with self.assertRaises(MeetingDomainError):
            self.schedule_project(application)
        self.assertEqual(ProjectScreening.objects.count(), 0)
        application.refresh_from_db()
        self.assertEqual(
            application.lifecycle_status,
            ServiceApplication.LifecycleStatus.AWAITING_CONSULTATION_SCHEDULING,
        )

    # TS-MEET-003
    def test_TS_MEET_003_agendar_reuniao_para_consulta(self) -> None:
        application = self.consultation_awaiting_scheduling()
        meeting = self.schedule_consultation(application)
        self.assertEqual(ConsultationMeeting.objects.count(), 1)
        self.assertEqual(meeting.application_id, application.pk)
        application.refresh_from_db()
        self.assertEqual(
            application.lifecycle_status,
            ServiceApplication.LifecycleStatus.AWAITING_CONSULTATION_RESULT,
        )
        self.assertTrue(
            application.events.filter(
                event_code="meeting.consultation_scheduled"
            ).exists()
        )

    # TS-MEET-004
    def test_TS_MEET_004_bloquear_reuniao_para_projeto(self) -> None:
        application = self.project_awaiting_scheduling()
        with self.assertRaises(MeetingDomainError):
            self.schedule_consultation(application)
        self.assertEqual(ConsultationMeeting.objects.count(), 0)

    # TS-MEET-005
    def test_TS_MEET_005_reuniao_online_exige_link(self) -> None:
        application = self.project_awaiting_scheduling()
        with self.assertRaises(MeetingDomainError):
            self.schedule_project(application, meeting_mode="online", virtual_link=None)
        self.assertEqual(ProjectScreening.objects.count(), 0)

        # Verifica a constraint no banco.
        with self.assertRaises(IntegrityError), transaction.atomic():
            ProjectScreening.objects.create(
                application=application,
                scheduled_date=FUTURE_DATE,
                scheduled_time=FUTURE_TIME,
                meeting_mode="online",
                virtual_link=None,
                place=None,
            )

    # TS-MEET-006
    def test_TS_MEET_006_reuniao_presencial_exige_local(self) -> None:
        application = self.consultation_awaiting_scheduling()
        with self.assertRaises(MeetingDomainError):
            self.schedule_consultation(application, meeting_mode="in_person", place=None)
        self.assertEqual(ConsultationMeeting.objects.count(), 0)

        with self.assertRaises(IntegrityError), transaction.atomic():
            ConsultationMeeting.objects.create(
                application=application,
                scheduled_date=FUTURE_DATE,
                scheduled_time=FUTURE_TIME,
                meeting_mode="in_person",
                virtual_link=None,
                place=None,
            )

    # TS-MEET-007
    def test_TS_MEET_007_reagendar(self) -> None:
        application = self.project_awaiting_scheduling()
        screening = self.schedule_project(application)
        rescheduled = self.screening_service.reschedule_screening(
            screening=screening,
            rescheduled_by=self.secretariat,
            scheduled_date=date(2099, 2, 1),
            scheduled_time=time(14, 30),
        )
        rescheduled.refresh_from_db()
        self.assertEqual(rescheduled.scheduled_date, date(2099, 2, 1))
        self.assertEqual(rescheduled.scheduled_time, time(14, 30))
        self.assertEqual(rescheduled.state, ProjectScreening.State.RESCHEDULED)
        self.assertTrue(
            application.events.filter(
                event_code="meeting.screening_rescheduled"
            ).exists()
        )

    # TS-MEET-008
    def test_TS_MEET_008_cancelar(self) -> None:
        application = self.project_awaiting_scheduling()
        screening = self.schedule_project(application)
        self.screening_service.cancel_screening(
            screening=screening,
            canceled_by=self.secretariat,
        )
        screening.refresh_from_db()
        self.assertEqual(screening.state, ProjectScreening.State.CANCELED)
        application.refresh_from_db()
        self.assertEqual(
            application.lifecycle_status,
            ServiceApplication.LifecycleStatus.AWAITING_SCREENING_SCHEDULING,
        )
        self.assertTrue(
            application.events.filter(event_code="meeting.screening_canceled").exists()
        )

    # TS-MEET-GAP-002 — triagem CONCLUÍDA não pode ser cancelada (taxa órfã)
    def test_TST_MEET_005_GAP_002_nao_cancela_triagem_concluida(self) -> None:
        """Paridade Laravel: decisão final (COMPLETED) protege contra cancelamento."""
        application = self.project_awaiting_scheduling()
        screening = self.schedule_project(
            application, scheduled_date=PAST_DATE, scheduled_time=PAST_TIME
        )
        screening = self.screening_service.record_feedback(
            screening=screening,
            recorded_by=self.teacher,
            teacher_feedback="screening_completed",
        )
        self.assertEqual(screening.state, ProjectScreening.State.COMPLETED)

        with self.assertRaisesMessage(
            MeetingDomainError, "Triagens concluídas não podem ser canceladas."
        ):
            self.screening_service.cancel_screening(
                screening=screening, canceled_by=self.secretariat
            )

        application.refresh_from_db()
        # Feedback "realizada" encerra a triagem e encaminha para a seleção.
        self.assertEqual(
            application.lifecycle_status,
            ServiceApplication.LifecycleStatus.AWAITING_AUDIT_SELECTION,
        )
        self.assertFalse(
            application.fee_requirements.filter(
                fee_type=FeeRequirement.FeeType.PROJECT_FEE
            ).exists()
        )

    # TS-MEET-GAP-003 — reunião CONCLUÍDA não pode ser cancelada
    def test_TST_MEET_006_GAP_003_nao_cancela_reuniao_concluida(self) -> None:
        application = self.consultation_awaiting_scheduling()
        meeting = self.schedule_consultation(
            application, scheduled_date=PAST_DATE, scheduled_time=PAST_TIME
        )
        meeting = self.consultation_service.record_feedback(
            meeting=meeting,
            recorded_by=self.teacher,
            teacher_feedback="consultation_completed",
        )
        meeting = self.consultation_service.record_decision(
            meeting=meeting,
            decided_by=self.secretariat,
            decision="approved_as_consultation",
        )
        self.assertEqual(meeting.state, ConsultationMeeting.State.COMPLETED)

        with self.assertRaisesMessage(
            MeetingDomainError, "Reuniões concluídas não podem ser canceladas."
        ):
            self.consultation_service.cancel_consultation(
                meeting=meeting, canceled_by=self.secretariat
            )

        application.refresh_from_db()
        self.assertEqual(
            application.lifecycle_status,
            ServiceApplication.LifecycleStatus.APPROVED_AS_CONSULTATION,
        )

    def test_TS_MEET_009_decisao_aprovado_como_projeto(self) -> None:
        application = self.project_awaiting_scheduling()
        screening = self.schedule_project(
            application, scheduled_date=PAST_DATE, scheduled_time=PAST_TIME
        )
        self.screening_service.record_feedback(
            screening=screening,
            recorded_by=self.teacher,
            teacher_feedback="screening_completed",
        )
        FinalDecisionService().record_final_decision(
            application=application,
            decided_by=self.secretariat,
            decision="approved_as_project",
            note="Aprovado",
            acknowledge_divergence=True,
        )
        screening.refresh_from_db()
        self.assertEqual(screening.state, ProjectScreening.State.COMPLETED)
        application.refresh_from_db()
        self.assertEqual(
            application.lifecycle_status,
            ServiceApplication.LifecycleStatus.APPROVED_AS_PROJECT,
        )
        self.assertEqual(application.final_decision, "approved_as_project")
        project_fee = application.fee_requirements.get(
            fee_type=FeeRequirement.FeeType.PROJECT_FEE
        )
        self.assertEqual(project_fee.amount, Decimal("250.00"))

    def test_TS_MEET_009b_decisao_aprovado_como_projeto_com_credito(self) -> None:
        application = self.project_awaiting_scheduling(with_fee=False)
        self.make_paid_app_fee(application, Decimal("140.00"))
        screening = self.schedule_project(
            application, scheduled_date=PAST_DATE, scheduled_time=PAST_TIME
        )
        self.screening_service.record_feedback(
            screening=screening,
            recorded_by=self.teacher,
            teacher_feedback="screening_completed",
        )
        FinalDecisionService().record_final_decision(
            application=application,
            decided_by=self.secretariat,
            decision="approved_as_project",
            note="Aprovado com crédito.",
            acknowledge_divergence=True,
        )
        application.refresh_from_db()
        self.assertEqual(application.modality_credit_amount, Decimal("60.00"))
        project_fee = application.fee_requirements.get(
            fee_type=FeeRequirement.FeeType.PROJECT_FEE
        )
        self.assertEqual(project_fee.base_amount, Decimal("250.00"))
        self.assertEqual(project_fee.amount, Decimal("190.00"))

    # TS-MEET-010
    def test_TS_MEET_010_decisao_aprovado_como_consulta(self) -> None:
        application = self.project_awaiting_scheduling()
        screening = self.schedule_project(
            application, scheduled_date=PAST_DATE, scheduled_time=PAST_TIME
        )
        self.screening_service.record_feedback(
            screening=screening,
            recorded_by=self.teacher,
            teacher_feedback="screening_completed",
        )
        FinalDecisionService().record_final_decision(
            application=application,
            decided_by=self.secretariat,
            decision="approved_as_consultation",
        )
        application.refresh_from_db()
        self.assertEqual(
            application.lifecycle_status,
            ServiceApplication.LifecycleStatus.APPROVED_AS_CONSULTATION,
        )
        self.assertEqual(application.modality, ServiceApplication.Modality.CONSULTATION)
        supplement = application.fee_requirements.get(
            fee_type=FeeRequirement.FeeType.SUPPLEMENT_FEE
        )
        self.assertEqual(supplement.amount, Decimal("60.00"))
        self.assertFalse(
            application.fee_requirements.filter(
                fee_type=FeeRequirement.FeeType.PROJECT_FEE
            ).exists()
        )

    # TS-MEET-011
    def test_TS_MEET_011_decisao_nao_aprovado(self) -> None:
        application = self.project_awaiting_scheduling()
        screening = self.schedule_project(
            application, scheduled_date=PAST_DATE, scheduled_time=PAST_TIME
        )
        self.screening_service.record_feedback(
            screening=screening,
            recorded_by=self.teacher,
            teacher_feedback="screening_completed",
        )
        FinalDecisionService().record_final_decision(
            application=application,
            decided_by=self.secretariat,
            decision="not_approved",
        )
        screening.refresh_from_db()
        self.assertIsNone(screening.decision)
        application.refresh_from_db()
        self.assertEqual(
            application.lifecycle_status,
            ServiceApplication.LifecycleStatus.NOT_APPROVED,
        )
        self.assertEqual(application.final_decision, "not_approved")
        self.assertFalse(
            application.fee_requirements.filter(
                fee_type=FeeRequirement.FeeType.PROJECT_FEE
            ).exists()
        )

    def test_TS_MEET_011b_reuniao_decisao_nao_aprovado(self) -> None:
        application = self.consultation_awaiting_scheduling()
        meeting = self.schedule_consultation(
            application, scheduled_date=PAST_DATE, scheduled_time=PAST_TIME
        )
        self.consultation_service.record_feedback(
            meeting=meeting,
            recorded_by=self.teacher,
            teacher_feedback="consultation_completed",
        )
        self.consultation_service.record_decision(
            meeting=meeting,
            decided_by=self.secretariat,
            decision="not_approved",
        )
        application.refresh_from_db()
        self.assertEqual(
            application.lifecycle_status,
            ServiceApplication.LifecycleStatus.NOT_APPROVED,
        )

    def test_TS_MEET_011c_parecer_final_exige_feedback_do_docente(self) -> None:
        """O Parecer Final de aprovação só é permitido após o feedback docente."""
        application = self.project_awaiting_scheduling()
        self.schedule_project(application)
        with self.assertRaises(FinalDecisionError):
            FinalDecisionService().record_final_decision(
                application=application,
                decided_by=self.secretariat,
                decision="approved_as_project",
            )
        application.refresh_from_db()
        self.assertEqual(
            application.lifecycle_status,
            ServiceApplication.LifecycleStatus.AWAITING_SCREENING_RESULT,
        )
        self.assertIsNone(application.final_decision)

    # TS-MEET-012
    def test_TS_MEET_012_feedback_docente_apos_evento(self) -> None:
        application = self.project_awaiting_scheduling()
        screening = self.screening_service.schedule_screening(
            application=application,
            scheduled_by=self.secretariat,
            scheduled_date=PAST_DATE,
            scheduled_time=PAST_TIME,
            meeting_mode="online",
            virtual_link="https://meet.example.com/passado",
        )
        screening = self.screening_service.record_feedback(
            screening=screening,
            recorded_by=self.teacher,
            teacher_feedback="screening_completed",
        )
        screening.refresh_from_db()
        self.assertEqual(
            screening.teacher_feedback,
            ProjectScreening.TeacherFeedback.SCREENING_COMPLETED,
        )

    def test_TS_MEET_012b_feedback_bloqueado_antes_do_evento(self) -> None:
        application = self.project_awaiting_scheduling()
        screening = self.schedule_project(application)
        with self.assertRaises(MeetingDomainError):
            self.screening_service.record_feedback(
                screening=screening,
                recorded_by=self.teacher,
                teacher_feedback="screening_completed",
            )
        screening.refresh_from_db()
        self.assertIsNone(screening.teacher_feedback)

    def test_TS_MEET_012c_feedback_bloqueado_antes_do_evento_consulta(self) -> None:
        application = self.consultation_awaiting_scheduling()
        meeting = self.schedule_consultation(application)
        with self.assertRaises(MeetingDomainError):
            self.consultation_service.record_feedback(
                meeting=meeting,
                recorded_by=self.teacher,
                teacher_feedback="consultation_completed",
            )
        meeting.refresh_from_db()
        self.assertIsNone(meeting.teacher_feedback)

    # TS-MEET-GAP-001 — Docente não pode decidir/feedbackar triagem CANCELADA.
    def test_TST_MEET_007_GAP_001_decisao_bloqueada_em_triagem_cancelada(self) -> None:
        application = self.project_awaiting_scheduling()
        screening = self.schedule_project(application)
        self.screening_service.cancel_screening(
            screening=screening, canceled_by=self.secretariat
        )
        screening.refresh_from_db()
        self.assertEqual(screening.state, ProjectScreening.State.CANCELED)

        with self.assertRaises(FinalDecisionError):
            FinalDecisionService().record_final_decision(
                application=application,
                decided_by=self.secretariat,
                decision="approved_as_project",
            )
        screening.refresh_from_db()
        self.assertIsNone(screening.decision)
        self.assertEqual(screening.state, ProjectScreening.State.CANCELED)

    def test_TST_MEET_008_GAP_001b_feedback_bloqueado_em_triagem_cancelada(self) -> None:
        application = self.project_awaiting_scheduling()
        screening = self.screening_service.schedule_screening(
            application=application,
            scheduled_by=self.secretariat,
            scheduled_date=PAST_DATE,
            scheduled_time=PAST_TIME,
            meeting_mode="online",
            virtual_link="https://meet.example.com/sala",
        )
        self.screening_service.cancel_screening(
            screening=screening, canceled_by=self.secretariat
        )
        screening.refresh_from_db()
        self.assertEqual(screening.state, ProjectScreening.State.CANCELED)

        with self.assertRaises(MeetingDomainError):
            self.screening_service.record_feedback(
                screening=screening,
                recorded_by=self.teacher,
                teacher_feedback="screening_completed",
            )
        screening.refresh_from_db()
        self.assertIsNone(screening.teacher_feedback)
        self.assertEqual(screening.state, ProjectScreening.State.CANCELED)

    # TS-MEET-GAP-001 (consulta) — mesmo bloqueio para reuniões de Consulta.
    def test_TST_MEET_009_GAP_001c_decisao_bloqueada_em_reuniao_cancelada(self) -> None:
        application = self.consultation_awaiting_scheduling()
        meeting = self.schedule_consultation(application)
        self.consultation_service.cancel_consultation(
            meeting=meeting, canceled_by=self.secretariat
        )
        meeting.refresh_from_db()
        self.assertEqual(meeting.state, ConsultationMeeting.State.CANCELED)

        with self.assertRaises(MeetingDomainError):
            self.consultation_service.record_decision(
                meeting=meeting,
                decided_by=self.secretariat,
                decision="approved_as_consultation",
            )
        meeting.refresh_from_db()
        self.assertIsNone(meeting.decision)
        self.assertEqual(meeting.state, ConsultationMeeting.State.CANCELED)

    def test_TST_MEET_010_GAP_001d_feedback_bloqueado_em_reuniao_cancelada(self) -> None:
        application = self.consultation_awaiting_scheduling()
        meeting = self.consultation_service.schedule_consultation(
            application=application,
            scheduled_by=self.secretariat,
            scheduled_date=PAST_DATE,
            scheduled_time=PAST_TIME,
            meeting_mode="online",
            virtual_link="https://meet.example.com/sala",
        )
        self.consultation_service.cancel_consultation(
            meeting=meeting, canceled_by=self.secretariat
        )
        meeting.refresh_from_db()
        self.assertEqual(meeting.state, ConsultationMeeting.State.CANCELED)

        with self.assertRaises(MeetingDomainError):
            self.consultation_service.record_feedback(
                meeting=meeting,
                recorded_by=self.teacher,
                teacher_feedback="consultation_completed",
            )
        meeting.refresh_from_db()
        self.assertIsNone(meeting.teacher_feedback)
        self.assertEqual(meeting.state, ConsultationMeeting.State.CANCELED)

    # TS-MEET-014 — Consulta aprovada como Projeto gera Taxa de Projeto (Gap 2)
    def test_TS_MEET_014_consulta_aprovada_como_projeto_gera_taxa_de_projeto(self) -> None:
        """
        No Laravel, na reunião de Consulta, o Docente pode decidir promovê-la a
        Projeto. Isso cria automaticamente o bankSlip de 250 (R$ 250,00).
        """
        application = self.consultation_awaiting_scheduling()
        meeting = self.schedule_consultation(
            application, scheduled_date=PAST_DATE, scheduled_time=PAST_TIME
        )
        self.consultation_service.record_feedback(
            meeting=meeting,
            recorded_by=self.teacher,
            teacher_feedback="consultation_completed",
        )
        self.consultation_service.record_decision(
            meeting=meeting,
            decided_by=self.secretariat,
            decision="approved_as_project",
        )

        application.refresh_from_db()
        self.assertEqual(application.modality, ServiceApplication.Modality.PROJECT)
        # Novo fluxo 09/11: a promoção encaminha para seleção/auditoria/parecer,
        # sem emitir a Taxa de Projeto imediatamente.
        self.assertEqual(
            application.lifecycle_status,
            ServiceApplication.LifecycleStatus.AWAITING_AUDIT_SELECTION,
        )
        self.assertEqual(application.modality_credit_amount, Decimal("60.00"))
        self.assertFalse(
            application.fee_requirements.filter(
                fee_type=FeeRequirement.FeeType.PROJECT_FEE
            ).exists()
        )
        self.assertTrue(
            application.events.filter(
                event_code="meeting.consultation_decided"
            ).exists()
        )

    # TS-MOD-GAP-003 — triagem agendada é cancelada ao converter Projeto -> Consulta
    def test_TST_MEET_011_MOD_GAP_003_mudanca_de_modalidade_cancela_triagem_agendada(self) -> None:
        """Paridade com o Laravel: mudar Projeto para Consulta não deixa a triagem
        agendada órfã no banco — ela deve ser cancelada via ProjectScreeningService."""
        from payments.services import ModalityChangeService

        application = self.project_awaiting_scheduling()
        screening = self.schedule_project(application)
        self.assertEqual(
            screening.state, ProjectScreening.State.SCHEDULED
        )
        application.refresh_from_db()
        self.assertEqual(
            application.lifecycle_status,
            ServiceApplication.LifecycleStatus.AWAITING_SCREENING_RESULT,
        )

        ModalityChangeService().convert_to_consultation(
            application=application, decided_by=self.secretariat
        )

        screening.refresh_from_db()
        application.refresh_from_db()
        self.assertEqual(
            screening.state,
            ProjectScreening.State.CANCELED,
            "A triagem agendada deveria ter sido cancelada na conversão para Consulta.",
        )
        self.assertEqual(application.modality, ServiceApplication.Modality.CONSULTATION)
        self.assertEqual(
            application.lifecycle_status,
            ServiceApplication.LifecycleStatus.AWAITING_PAYMENT,
        )
        self.assertTrue(
            application.events.filter(event_code="meeting.screening_canceled").exists()
        )


class MeetingViewTests(TestCase):
    """Testes das telas de agendamento, decisão e feedback (apps/meetings/views.py)."""

    def setUp(self) -> None:
        self.teacher = User.objects.create_user(
            username="teacher_view",
            email="teacher_view@example.com",
            password="pass",
            role=User.Role.TEACHER,
        )
        self.secretariat = User.objects.create_user(
            username="secretariat_view",
            email="secretariat_view@example.com",
            password="pass",
            role=User.Role.SECRETARIAT,
        )
        self.term = AcademicTerm.objects.create(year=2026, period="first")
        self.screening_service = ProjectScreeningService()
        self.consultation_service = ConsultationMeetingService()

    def _application(
        self,
        *,
        modality: str,
        lifecycle_status: str,
        protocol: str,
        owner: User | None = None,
    ) -> ServiceApplication:
        application = ServiceApplication.objects.create(
            term=self.term,
            owner=owner or self.teacher,
            protocol=protocol,
            modality=modality,
            lifecycle_status=lifecycle_status,
            modality_credit_amount=Decimal("0.00"),
            researcher_name="Maria Pesquisadora",
            contact_email="maria@example.com",
        )
        amount = Decimal("80.00") if modality == "project" else Decimal("140.00")
        fee = FeeRequirement.objects.create(
            application=application,
            fee_type=FeeRequirement.FeeType.APPLICATION_FEE,
            base_amount=amount,
            adjustment_amount=Decimal("0.00"),
            amount=amount,
            reason="Taxa de inscrição",
        )
        PaymentInstrument.objects.create(
            fee_requirement=fee,
            method=PaymentInstrument.Method.MANUAL,
            state=PaymentInstrument.State.PAID,
            amount=amount,
            paid_at=self.term.created_at,
        )
        return application

    def project_awaiting(self) -> ServiceApplication:
        return self._application(
            modality="project",
            lifecycle_status=ServiceApplication.LifecycleStatus.AWAITING_SCREENING_SCHEDULING,
            protocol="333000333",
        )

    def consultation_awaiting(self) -> ServiceApplication:
        return self._application(
            modality="consultation",
            lifecycle_status=ServiceApplication.LifecycleStatus.AWAITING_CONSULTATION_SCHEDULING,
            protocol="444000444",
        )

    def schedule_project(
        self, application: ServiceApplication, scheduled_date: date = FUTURE_DATE
    ) -> ProjectScreening:
        return self.screening_service.schedule_screening(
            application=application,
            scheduled_by=self.secretariat,
            scheduled_date=scheduled_date,
            scheduled_time=FUTURE_TIME,
            meeting_mode="online",
            virtual_link="https://meet.example.com/sala",
        )

    # Fila de agendamentos (/agendamentos/)
    # TST-MEET-012
    def test_view_fila_para_docente_mostra_apenas_aguardando_resultado(self) -> None:
        """O docente enxerga apenas os itens onde registra feedback, sem as
        seções de agendamento (operacionais da secretaria)."""
        self.client.force_login(self.teacher)
        proj = self.project_awaiting()
        cons = self.consultation_awaiting()
        screening = self.schedule_project(proj, scheduled_date=PAST_DATE)
        meeting = self.consultation_service.schedule_consultation(
            application=cons,
            scheduled_by=self.secretariat,
            scheduled_date=PAST_DATE,
            scheduled_time=PAST_TIME,
            meeting_mode="online",
            virtual_link="https://meet.example.com/sala",
        )
        response = self.client.get(reverse("meetings:queue"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Triagens aguardando resultado")
        self.assertContains(response, "Reuniões aguardando resultado")
        self.assertNotContains(response, "Triagens de Projetos</h2>")
        self.assertNotContains(response, "Reuniões de Consulta</h2>")
        self._assert_feedback_link(response, screening.pk, meeting.pk)

    def _assert_feedback_link(self, response, screening_id: int, meeting_id: int) -> None:
        self.assertContains(
            response, reverse("meetings:screening_decision", args=[screening_id])
        )
        self.assertContains(
            response, reverse("meetings:consultation_decision", args=[meeting_id])
        )

    # TST-MEET-013
    def test_view_fila_requer_autenticacao(self) -> None:
        response = self.client.get(reverse("meetings:queue"))
        self.assertEqual(response.status_code, 302)

    # TST-MEET-014
    def test_view_fila_exibe_projetos_e_consultas_aguardando(self) -> None:
        self.client.force_login(self.secretariat)
        proj = self.project_awaiting()
        cons = self.consultation_awaiting()
        response = self.client.get(reverse("meetings:queue"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, proj.protocol)
        self.assertContains(response, cons.protocol)

    # TST-MEET-015
    def test_view_fila_exibe_aguardando_resultado_com_link_de_decisao(self) -> None:
        self.client.force_login(self.teacher)
        proj = self.project_awaiting()
        screening = self.schedule_project(proj)
        cons = self.consultation_awaiting()
        meeting = self.consultation_service.schedule_consultation(
            application=cons,
            scheduled_by=self.secretariat,
            scheduled_date=FUTURE_DATE,
            scheduled_time=FUTURE_TIME,
            meeting_mode="online",
            virtual_link="https://meet.example.com/sala",
        )
        response = self.client.get(reverse("meetings:queue"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, proj.protocol)
        self.assertContains(
            response, reverse("meetings:screening_decision", args=[screening.pk])
        )
        self.assertContains(response, cons.protocol)
        self.assertContains(
            response, reverse("meetings:consultation_decision", args=[meeting.pk])
        )

    # TST-MEET-016
    def test_view_fila_bloqueia_candidato(self) -> None:
        candidate = User.objects.create_user(
            username="candidate_view",
            email="candidate_view@example.com",
            password="pass",
            role=User.Role.CANDIDATE,
        )
        self.client.force_login(candidate)
        response = self.client.get(reverse("meetings:queue"))
        self.assertEqual(response.status_code, 403)

    # Agendamento de triagem (/agendamentos/triagem/<protocol>/)
    # TST-MEET-017
    def test_view_screening_schedule_get(self) -> None:
        self.client.force_login(self.secretariat)
        proj = self.project_awaiting()
        response = self.client.get(
            reverse("meetings:screening_schedule", args=[proj.protocol])
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["application"], proj)

    # TST-MEET-018
    def test_view_screening_schedule_post_online(self) -> None:
        self.client.force_login(self.secretariat)
        proj = self.project_awaiting()
        response = self.client.post(
            reverse("meetings:screening_schedule", args=[proj.protocol]),
            {
                "scheduled_date": "2099-01-01",
                "scheduled_time": "10:00",
                "meeting_mode": "online",
                "virtual_link": "https://meet.example.com/sala",
            },
        )
        self.assertRedirects(response, reverse("meetings:screening_list"))
        proj.refresh_from_db()
        self.assertEqual(
            proj.lifecycle_status,
            ServiceApplication.LifecycleStatus.AWAITING_SCREENING_RESULT,
        )
        self.assertEqual(ProjectScreening.objects.filter(application=proj).count(), 1)

    # TST-MEET-019
    def test_view_screening_schedule_post_presencial_exige_local(self) -> None:
        self.client.force_login(self.secretariat)
        proj = self.project_awaiting()
        response = self.client.post(
            reverse("meetings:screening_schedule", args=[proj.protocol]),
            {
                "scheduled_date": "2099-01-01",
                "scheduled_time": "10:00",
                "meeting_mode": "in_person",
                "place": "",
            },
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(ProjectScreening.objects.filter(application=proj).count(), 0)

    # TST-MEET-020
    def test_view_screening_schedule_cancel(self) -> None:
        self.client.force_login(self.secretariat)
        proj = self.project_awaiting()
        screening = self.schedule_project(proj)
        response = self.client.post(
            reverse("meetings:screening_schedule", args=[proj.protocol]),
            {"action": "cancel"},
        )
        self.assertRedirects(response, reverse("meetings:screening_list"))
        screening.refresh_from_db()
        self.assertEqual(screening.state, ProjectScreening.State.CANCELED)

    # Agendamento de reunião de consulta (/agendamentos/reuniao/<protocol>/)
    # TST-MEET-021
    def test_view_consultation_schedule_post_online(self) -> None:
        self.client.force_login(self.secretariat)
        cons = self.consultation_awaiting()
        response = self.client.post(
            reverse("meetings:consultation_schedule", args=[cons.protocol]),
            {
                "scheduled_date": "2099-01-01",
                "scheduled_time": "10:00",
                "meeting_mode": "online",
                "virtual_link": "https://meet.example.com/sala",
            },
        )
        self.assertRedirects(response, reverse("meetings:consultation_list"))
        cons.refresh_from_db()
        self.assertEqual(
            cons.lifecycle_status,
            ServiceApplication.LifecycleStatus.AWAITING_CONSULTATION_RESULT,
        )
        self.assertEqual(ConsultationMeeting.objects.filter(application=cons).count(), 1)

    # TST-MEET-022
    def test_view_consultation_schedule_cancel(self) -> None:
        self.client.force_login(self.secretariat)
        cons = self.consultation_awaiting()
        meeting = self.consultation_service.schedule_consultation(
            application=cons,
            scheduled_by=self.secretariat,
            scheduled_date=FUTURE_DATE,
            scheduled_time=FUTURE_TIME,
            meeting_mode="online",
            virtual_link="https://meet.example.com/sala",
        )
        response = self.client.post(
            reverse("meetings:consultation_schedule", args=[cons.protocol]),
            {"action": "cancel"},
        )
        self.assertRedirects(response, reverse("meetings:consultation_list"))
        meeting.refresh_from_db()
        self.assertEqual(meeting.state, ConsultationMeeting.State.CANCELED)

    # Parecer Final soberano (/parecer/<protocol>/)
    # TST-MEET-023
    def test_view_final_decision_aprovado_como_projeto(self) -> None:
        self.client.force_login(self.secretariat)
        proj = self.project_awaiting()
        screening = self.schedule_project(proj, scheduled_date=PAST_DATE)
        self.screening_service.record_feedback(
            screening=screening,
            recorded_by=self.teacher,
            teacher_feedback="screening_completed",
        )
        response = self.client.post(
            reverse("applications:final_decision", args=[proj.protocol]),
            {
                "decision": "approved_as_project",
                "note": "Aprovado",
                "acknowledge_divergence": "on",
            },
        )
        self.assertRedirects(response, reverse("applications:final_decision_list"))
        proj.refresh_from_db()
        self.assertEqual(
            proj.lifecycle_status,
            ServiceApplication.LifecycleStatus.APPROVED_AS_PROJECT,
        )
        fee = proj.fee_requirements.get(fee_type=FeeRequirement.FeeType.PROJECT_FEE)
        self.assertEqual(fee.amount, Decimal("250.00"))

    # TST-MEET-024
    def test_view_final_decision_nao_aprovado(self) -> None:
        self.client.force_login(self.secretariat)
        proj = self.project_awaiting()
        screening = self.schedule_project(proj, scheduled_date=PAST_DATE)
        self.screening_service.record_feedback(
            screening=screening,
            recorded_by=self.teacher,
            teacher_feedback="screening_completed",
        )
        response = self.client.post(
            reverse("applications:final_decision", args=[proj.protocol]),
            {"decision": "not_approved", "note": "Recusado"},
        )
        self.assertRedirects(response, reverse("applications:final_decision_list"))
        proj.refresh_from_db()
        self.assertEqual(
            proj.lifecycle_status, ServiceApplication.LifecycleStatus.NOT_APPROVED
        )

    # TST-MEET-025
    def test_view_final_decision_docente_nao_pode_registrar(self) -> None:
        self.client.force_login(self.teacher)
        proj = self.project_awaiting()
        screening = self.schedule_project(proj, scheduled_date=PAST_DATE)
        self.screening_service.record_feedback(
            screening=screening,
            recorded_by=self.teacher,
            teacher_feedback="screening_completed",
        )
        response = self.client.post(
            reverse("applications:final_decision", args=[proj.protocol]),
            {"decision": "approved_as_project"},
        )
        self.assertEqual(response.status_code, 403)
        screening.refresh_from_db()
        self.assertIsNone(screening.decision)
        proj.refresh_from_db()
        self.assertIsNone(proj.final_decision)

    # TST-MEET-026
    def test_view_screening_secretaria_nao_pode_registrar_feedback(self) -> None:
        self.client.force_login(self.secretariat)
        proj = self.project_awaiting()
        screening = self.schedule_project(proj, scheduled_date=PAST_DATE)
        response = self.client.post(
            reverse("meetings:screening_decision", args=[screening.pk]),
            {"submit_feedback": "1", "teacher_feedback": "screening_completed"},
        )
        self.assertEqual(response.status_code, 403)
        screening.refresh_from_db()
        self.assertIsNone(screening.teacher_feedback)

    # TST-MEET-027
    def test_view_screening_pagina_segmentationa_formularios_por_perfil(self) -> None:
        proj = self.project_awaiting()
        screening = self.schedule_project(proj, scheduled_date=PAST_DATE)
        # Docente vê apenas o formulário de feedback (sem o de decisão).
        self.client.force_login(self.teacher)
        response = self.client.get(
            reverse("meetings:screening_decision", args=[screening.pk])
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Registrar feedback do docente")
        self.assertNotContains(response, "Registrar decisão</h3>")
        # Secretaria não registra feedback nem decisão na triagem.
        self.client.logout()
        self.client.force_login(self.secretariat)
        response = self.client.get(
            reverse("meetings:screening_decision", args=[screening.pk])
        )
        self.assertNotContains(response, "Registrar decisão")
        self.assertNotContains(response, "Registrar feedback do docente")
        self.assertContains(response, "Parecer Final")

    # TST-MEET-028
    def test_view_screening_feedback_bloqueado_antes_do_evento(self) -> None:
        self.client.force_login(self.teacher)
        proj = self.project_awaiting()
        screening = self.schedule_project(proj)
        response = self.client.post(
            reverse("meetings:screening_decision", args=[screening.pk]),
            {"submit_feedback": "1", "teacher_feedback": "screening_completed"},
        )
        self.assertEqual(response.status_code, 400)
        screening.refresh_from_db()
        self.assertIsNone(screening.teacher_feedback)

    # TST-MEET-029
    def test_view_screening_feedback_registrado_apos_evento(self) -> None:
        self.client.force_login(self.teacher)
        proj = self.project_awaiting()
        screening = self.schedule_project(proj, scheduled_date=PAST_DATE)
        response = self.client.post(
            reverse("meetings:screening_decision", args=[screening.pk]),
            {"submit_feedback": "1", "teacher_feedback": "screening_completed"},
        )
        self.assertRedirects(response, reverse("meetings:screening_list"))
        screening.refresh_from_db()
        self.assertEqual(
            screening.teacher_feedback,
            ProjectScreening.TeacherFeedback.SCREENING_COMPLETED,
        )

    # TST-MEET-030
    def test_view_screening_feedback_botao_sem_valor_nao_vira_decisao(self) -> None:
        """Botão 'Registrar feedback' envia submit_feedback vazio (""), o que não
        deve recair na validação do formulário de decisão."""
        self.client.force_login(self.teacher)
        proj = self.project_awaiting()
        screening = self.schedule_project(proj, scheduled_date=PAST_DATE)
        response = self.client.post(
            reverse("meetings:screening_decision", args=[screening.pk]),
            {"submit_feedback": "", "teacher_feedback": "screening_completed"},
        )
        self.assertRedirects(response, reverse("meetings:screening_list"))
        screening.refresh_from_db()
        self.assertEqual(
            screening.teacher_feedback,
            ProjectScreening.TeacherFeedback.SCREENING_COMPLETED,
        )

    # TST-MEET-031
    def test_view_screening_feedback_payload_navegador_form_action(self) -> None:
        """Paridade com o navegador: o JS global desabilita o botão de submit e
        ele não envia name/value; o despacho usa o campo hidden ``form_action``."""
        self.client.force_login(self.teacher)
        proj = self.project_awaiting()
        screening = self.schedule_project(proj, scheduled_date=PAST_DATE)
        response = self.client.post(
            reverse("meetings:screening_decision", args=[screening.pk]),
            {"form_action": "feedback", "teacher_feedback": "screening_completed"},
        )
        self.assertRedirects(response, reverse("meetings:screening_list"))
        screening.refresh_from_db()
        self.assertEqual(
            screening.teacher_feedback,
            ProjectScreening.TeacherFeedback.SCREENING_COMPLETED,
        )

    # TST-MEET-032
    def test_view_consultation_feedback_payload_navegador_form_action(self) -> None:
        self.client.force_login(self.teacher)
        cons = self.consultation_awaiting()
        meeting = self.consultation_service.schedule_consultation(
            application=cons,
            scheduled_by=self.secretariat,
            scheduled_date=PAST_DATE,
            scheduled_time=PAST_TIME,
            meeting_mode="online",
            virtual_link="https://meet.example.com/sala",
        )
        response = self.client.post(
            reverse("meetings:consultation_decision", args=[meeting.pk]),
            {"form_action": "feedback", "teacher_feedback": "consultation_completed"},
        )
        self.assertRedirects(response, reverse("meetings:consultation_list"))
        meeting.refresh_from_db()
        self.assertEqual(
            meeting.teacher_feedback,
            ConsultationMeeting.TeacherFeedback.CONSULTATION_COMPLETED,
        )

    # Decisão de reunião de consulta (/agendamentos/reuniao/<id>/decisao/)
    # TST-MEET-033
    def test_view_consultation_decision_aprovado(self) -> None:
        self.client.force_login(self.secretariat)
        cons = self.consultation_awaiting()
        meeting = self.consultation_service.schedule_consultation(
            application=cons,
            scheduled_by=self.secretariat,
            scheduled_date=PAST_DATE,
            scheduled_time=PAST_TIME,
            meeting_mode="online",
            virtual_link="https://meet.example.com/sala",
        )
        self.consultation_service.record_feedback(
            meeting=meeting,
            recorded_by=self.teacher,
            teacher_feedback="consultation_completed",
        )
        response = self.client.post(
            reverse("meetings:consultation_decision", args=[meeting.pk]),
            {"decision": "approved_as_consultation", "decision_note": "Aprovado"},
        )
        self.assertRedirects(response, reverse("meetings:consultation_list"))
        cons.refresh_from_db()
        self.assertEqual(
            cons.lifecycle_status,
            ServiceApplication.LifecycleStatus.APPROVED_AS_CONSULTATION,
        )

    # TST-MEET-034
    def test_view_consultation_docente_nao_pode_registrar_decisao(self) -> None:
        self.client.force_login(self.teacher)
        cons = self.consultation_awaiting()
        meeting = self.consultation_service.schedule_consultation(
            application=cons,
            scheduled_by=self.secretariat,
            scheduled_date=PAST_DATE,
            scheduled_time=PAST_TIME,
            meeting_mode="online",
            virtual_link="https://meet.example.com/sala",
        )
        self.consultation_service.record_feedback(
            meeting=meeting,
            recorded_by=self.teacher,
            teacher_feedback="consultation_completed",
        )
        response = self.client.post(
            reverse("meetings:consultation_decision", args=[meeting.pk]),
            {"decision": "approved_as_consultation"},
        )
        self.assertEqual(response.status_code, 403)
        meeting.refresh_from_db()
        self.assertIsNone(meeting.decision)

    # TST-MEET-035
    def test_view_consultation_secretaria_nao_pode_registrar_feedback(self) -> None:
        self.client.force_login(self.secretariat)
        cons = self.consultation_awaiting()
        meeting = self.consultation_service.schedule_consultation(
            application=cons,
            scheduled_by=self.secretariat,
            scheduled_date=PAST_DATE,
            scheduled_time=PAST_TIME,
            meeting_mode="online",
            virtual_link="https://meet.example.com/sala",
        )
        response = self.client.post(
            reverse("meetings:consultation_decision", args=[meeting.pk]),
            {"submit_feedback": "1", "teacher_feedback": "consultation_completed"},
        )
        self.assertEqual(response.status_code, 403)
        meeting.refresh_from_db()
        self.assertIsNone(meeting.teacher_feedback)

    # TST-MEET-036
    def test_view_consultation_pagina_segmentationa_formularios_por_perfil(self) -> None:
        cons = self.consultation_awaiting()
        meeting = self.consultation_service.schedule_consultation(
            application=cons,
            scheduled_by=self.secretariat,
            scheduled_date=PAST_DATE,
            scheduled_time=PAST_TIME,
            meeting_mode="online",
            virtual_link="https://meet.example.com/sala",
        )
        self.client.force_login(self.teacher)
        response = self.client.get(
            reverse("meetings:consultation_decision", args=[meeting.pk])
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Registrar feedback do docente")
        self.assertNotContains(response, "Registrar decisão</h3>")
        self.client.logout()
        self.client.force_login(self.secretariat)
        response = self.client.get(
            reverse("meetings:consultation_decision", args=[meeting.pk])
        )
        self.assertContains(response, "Registrar decisão")
        self.assertNotContains(response, "Registrar feedback do docente")

    # TST-MEET-037
    def test_triagens_paginam_e_buscam_por_protocolo_nome_email(self) -> None:
        for index in range(30):
            application = self._application(
                modality="project",
                lifecycle_status=ServiceApplication.LifecycleStatus.AWAITING_SCREENING_RESULT,
                protocol=f"70000{index:04d}",
            )
            application.researcher_name = f"Triagem {index}"
            application.contact_email = f"triagem{index}@example.com"
            application.save(update_fields=["researcher_name", "contact_email"])
            ProjectScreening.objects.create(
                application=application,
                scheduled_date=FUTURE_DATE,
                scheduled_time=FUTURE_TIME,
                meeting_mode="online",
                virtual_link="https://meet.example.com/sala",
            )
        self.client.force_login(self.secretariat)
        first = self.client.get(
            reverse("meetings:screening_list"), {"term": "all", "page_size": "25"}
        )
        self.assertEqual(len(first.context["rows"]), 25)
        searched = self.client.get(
            reverse("meetings:screening_list"),
            {"term": "all", "q": "700000021"},
        )
        self.assertEqual(len(searched.context["rows"]), 1)
        self.assertEqual(
            searched.context["rows"][0]["application"].protocol, "700000021"
        )

    # TST-MEET-038
    def test_reunioes_paginam_e_buscam_por_protocolo_nome_email(self) -> None:
        for index in range(30):
            application = self._application(
                modality="consultation",
                lifecycle_status=ServiceApplication.LifecycleStatus.AWAITING_CONSULTATION_RESULT,
                protocol=f"71000{index:04d}",
            )
            application.researcher_name = f"Reunião {index}"
            application.contact_email = f"reuniao{index}@example.com"
            application.save(update_fields=["researcher_name", "contact_email"])
            ConsultationMeeting.objects.create(
                application=application,
                scheduled_date=FUTURE_DATE,
                scheduled_time=FUTURE_TIME,
                meeting_mode="online",
                virtual_link="https://meet.example.com/sala",
            )
        self.client.force_login(self.secretariat)
        first = self.client.get(
            reverse("meetings:consultation_list"), {"term": "all", "page_size": "25"}
        )
        self.assertEqual(len(first.context["rows"]), 25)
        searched = self.client.get(
            reverse("meetings:consultation_list"),
            {"term": "all", "q": "reuniao21@example.com"},
        )
        self.assertEqual(len(searched.context["rows"]), 1)
        self.assertEqual(
            searched.context["rows"][0]["application"].protocol, "710000021"
        )

    # TST-MEET-039
    def test_triagens_sem_regressao_n_mais_1(self) -> None:
        from django.core.cache import cache
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        first = self._application(
            modality="project",
            lifecycle_status=ServiceApplication.LifecycleStatus.AWAITING_SCREENING_RESULT,
            protocol="720000001",
        )
        ProjectScreening.objects.create(
            application=first,
            scheduled_date=FUTURE_DATE,
            scheduled_time=FUTURE_TIME,
            meeting_mode="online",
            virtual_link="https://meet.example.com/sala",
        )
        self.client.force_login(self.secretariat)
        cache.clear()
        AcademicTerm.current()
        AcademicTerm.cached_list()

        def count_queries() -> int:
            with CaptureQueriesContext(connection) as ctx:
                response = self.client.get(
                    reverse("meetings:screening_list"),
                    {"term": "all", "page_size": "50"},
                )
                self.assertEqual(response.status_code, 200)
            return len(ctx)

        baseline = count_queries()
        for index in range(2, 8):
            application = self._application(
                modality="project",
                lifecycle_status=(
                    ServiceApplication.LifecycleStatus.AWAITING_SCREENING_RESULT
                ),
                protocol=f"72000000{index}",
            )
            ProjectScreening.objects.create(
                application=application,
                scheduled_date=FUTURE_DATE,
                scheduled_time=FUTURE_TIME,
                meeting_mode="online",
                virtual_link="https://meet.example.com/sala",
            )
        after = count_queries()
        self.assertEqual(
            baseline,
            after,
            f"Triagens dispararam N+1 ({baseline} -> {after}).",
        )
