"""Testes do comando de simulação da jornada (``manage.py simulate_journey``).

O comando percorre a máquina de estados usando os Services reais e mockando
apenas os gateways externos (Pix/Boleto). Estes testes validam que cada etapa
avança o fluxo e produz os eventos de auditoria esperados.
"""

from __future__ import annotations

from decimal import Decimal

from django.core.management import call_command
from django.test import TestCase, override_settings

from applications.models import ServiceApplication
from users.models import User


def _latest_application(modality: str) -> ServiceApplication:
    application = (
        ServiceApplication.objects.filter(owner__username="sim_candidate", modality=modality)
        .order_by("-created_at")
        .first()
    )
    assert application is not None
    return application


class SimulateJourneyCommandProjectTests(TestCase):
    # TST-APP-041
    def test_sim_project_pagamento_manual_avanca_para_envio_de_dados(self) -> None:
        call_command("simulate_journey", "--modality", "project", "--submit")
        call_command("simulate_journey", "--modality", "project", "--pay", "--method", "manual")

        app = _latest_application("project")
        self.assertEqual(
            app.lifecycle_status,
            ServiceApplication.LifecycleStatus.AWAITING_SCREENING_SCHEDULING,
        )
        self.assertEqual(app.payment_state, ServiceApplication.PaymentState.PAID)
        self.assertTrue(app.events.filter(event_code="payment.manual_confirmed").exists())

    # TST-APP-053
    def test_sim_project_jornada_completa_até_aprovado_como_projeto(self) -> None:
        call_command("simulate_journey", "--modality", "project", "--all", "--method", "pix")

        app = _latest_application("project")
        self.assertEqual(
            app.lifecycle_status,
            ServiceApplication.LifecycleStatus.APPROVED_AS_PROJECT,
        )
        self.assertEqual(app.payment_state, ServiceApplication.PaymentState.PAID)
        fees = {fee.fee_type: fee for fee in app.fee_requirements.all()}
        self.assertTrue(fees["application_fee"].is_paid)
        self.assertTrue(fees["project_fee"].is_paid)
        self.assertTrue(app.events.filter(event_code="pix.confirmed").exists())
        self.assertTrue(
            app.events.filter(event_code="application.final_decision_recorded").exists()
        )
        # Feedback do docente e Parecer Final são operações separadas.
        self.assertTrue(
            app.events.filter(event_code="meeting.screening_feedback_recorded").exists()
        )
        self.assertEqual(app.project_screening.teacher_feedback, "screening_completed")
        decided_by = app.events.get(
            event_code="application.final_decision_recorded"
        ).actor_id
        self.assertEqual(decided_by, User.objects.get(username="sim_secretariat").pk)

    # TST-APP-042
    def test_sim_project_auditoria_rejeitada_e_inscricao_reprovada(self) -> None:
        call_command("simulate_journey", "--modality", "project", "--submit")
        call_command("simulate_journey", "--modality", "project", "--pay", "--method", "manual")
        call_command("simulate_journey", "--modality", "project", "--schedule-screening")
        call_command(
            "simulate_journey",
            "--modality",
            "project",
            "--screening-feedback",
            "screening_completed",
        )
        call_command("simulate_journey", "--modality", "project", "--select-audit")
        call_command("simulate_journey", "--modality", "project", "--submit-dataset")
        call_command("simulate_journey", "--modality", "project", "--review", "rejected")
        call_command(
            "simulate_journey",
            "--modality",
            "project",
            "--final-decision",
            "not_approved",
        )

        app = _latest_application("project")
        self.assertEqual(app.lifecycle_status, ServiceApplication.LifecycleStatus.NOT_APPROVED)
        submission = app.audit_submissions.get()
        self.assertEqual(submission.state, "rejected")
        self.assertEqual(app.final_decision, "not_approved")

    # TST-APP-043
    def test_sim_project_step_1_apenas_cria_inscricao(self) -> None:
        call_command("simulate_journey", "--modality", "project", "--step", "1")

        app = _latest_application("project")
        self.assertEqual(app.lifecycle_status, ServiceApplication.LifecycleStatus.AWAITING_PAYMENT)
        self.assertEqual(app.fee_requirements.count(), 1)


class SimulateJourneyCommandConsultationTests(TestCase):
    # TST-APP-054
    def test_sim_consulta_jornada_completa_até_aprovado_como_consulta(self) -> None:
        with override_settings(DEBUG=True):
            call_command(
                "simulate_journey",
                "--modality",
                "consultation",
                "--all",
                "--method",
                "boleto",
            )

        app = _latest_application("consultation")
        self.assertEqual(
            app.lifecycle_status,
            ServiceApplication.LifecycleStatus.APPROVED_AS_CONSULTATION,
        )
        self.assertTrue(app.events.filter(event_code="bank_slip.paid").exists())
        self.assertTrue(app.events.filter(event_code="meeting.consultation_decided").exists())
        # Feedback do docente e decisão da secretaria são operações separadas.
        self.assertTrue(
            app.events.filter(event_code="meeting.consultation_feedback_recorded").exists()
        )
        self.assertEqual(
            app.consultation_meeting.teacher_feedback, "consultation_completed"
        )
        decided_by = app.events.get(event_code="meeting.consultation_decided").actor_id
        self.assertEqual(decided_by, User.objects.get(username="sim_secretariat").pk)

    # TST-APP-044
    def test_sim_consulta_reuniao_aprova_como_projeto(self) -> None:
        call_command("simulate_journey", "--modality", "consultation", "--submit")
        call_command("simulate_journey", "--modality", "consultation", "--pay", "--method", "manual")
        call_command("simulate_journey", "--modality", "consultation", "--schedule-consultation")
        app_before = _latest_application("consultation")
        protocol = app_before.protocol
        call_command(
            "simulate_journey",
            "--modality",
            "consultation",
            "--consultation-feedback",
            "consultation_completed",
        )
        call_command(
            "simulate_journey",
            "--modality",
            "consultation",
            "--consultation-decision",
            "approved_as_project",
        )

        # A reunião converte para Projeto e encaminha à seleção/auditoria/parecer.
        app = ServiceApplication.all_objects.get(protocol=protocol)
        self.assertEqual(app.modality, ServiceApplication.Modality.PROJECT)
        self.assertEqual(
            app.lifecycle_status,
            ServiceApplication.LifecycleStatus.AWAITING_AUDIT_SELECTION,
        )
        self.assertEqual(app.modality_credit_amount, Decimal("60.00"))
        self.assertFalse(app.fee_requirements.filter(fee_type="project_fee").exists())


class SimulateJourneyCommandMiscTests(TestCase):
    # TST-APP-045
    def test_sim_refund_marca_payment_state_refunded(self) -> None:
        call_command("simulate_journey", "--modality", "project", "--submit")
        call_command("simulate_journey", "--modality", "project", "--pay", "--method", "manual")
        call_command("simulate_journey", "--modality", "project", "--refund")

        app = _latest_application("project")
        self.assertEqual(app.payment_state, ServiceApplication.PaymentState.REFUNDED)
        request = app.refund_requests.get()
        self.assertEqual(request.status, "executed")
