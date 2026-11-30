"""CTN-004 — Docente não registra Parecer e revisor não decide (RGN-001).

A autoridade do Parecer Final é exclusiva da Secretaria/Administração e a
segregação de funções impede que o revisor da auditoria vigente registre a
decisão da mesma inscrição, salvo exceção nominal aprovada por superior
distinto e com motivo registrado.
"""

from __future__ import annotations

import tempfile
from datetime import date, time, timedelta

from django.test import TestCase, override_settings
from django.urls import reverse

from applications.final_decision import FinalDecisionError, FinalDecisionService
from applications.models import ServiceApplication
from applications.services import ApplicationSubmissionService
from audits.services import DatasetAuditService
from meetings.models import ProjectScreening
from payments.models import FeeRequirement
from payments.services import ManualPaymentService, PaymentOrchestrationService
from terms.models import AcademicTerm
from users.models import User

MEDIA_ROOT = tempfile.mkdtemp(prefix="cea-ctn-final-decision-")


@override_settings(MEDIA_ROOT=MEDIA_ROOT)
class FinalDecisionSegregationTests(TestCase):
    def setUp(self) -> None:
        self.candidate = User.objects.create_user(
            username="ctn-final-candidate",
            email="ctn-final-candidate@example.com",
            password="pass",
        )
        self.teacher = User.objects.create_user(
            username="ctn-final-teacher",
            email="ctn-final-teacher@example.com",
            password="pass",
            role=User.Role.TEACHER,
        )
        self.secretariat = User.objects.create_user(
            username="ctn-final-secretariat",
            email="ctn-final-secretariat@example.com",
            password="pass",
            role=User.Role.SECRETARIAT,
        )
        self.other_secretariat = User.objects.create_user(
            username="ctn-final-secretariat-2",
            email="ctn-final-secretariat-2@example.com",
            password="pass",
            role=User.Role.SECRETARIAT,
        )
        self.administrator = User.objects.create_user(
            username="ctn-final-administrator",
            email="ctn-final-administrator@example.com",
            password="pass",
            role=User.Role.ADMINISTRATOR,
        )
        self.term = AcademicTerm.objects.create(year=2032, period="first")
        self.audit_service = DatasetAuditService()
        self.decision_service = FinalDecisionService()

    def _project(self) -> ServiceApplication:
        return ApplicationSubmissionService().create_application(
            term=self.term,
            owner=self.candidate,
            modality="project",
            researcher_name="Pesquisadora Segregação",
            contact_email="segregacao@example.com",
        )

    def _to_final_decision(self, outcome: str = "approved") -> ServiceApplication:
        application = self._project()
        fee = application.fee_requirements.get(
            fee_type=FeeRequirement.FeeType.APPLICATION_FEE
        )
        instrument = PaymentOrchestrationService().create_payment_instrument(
            fee_requirement=fee, method="pix", created_by=self.candidate
        )
        ManualPaymentService().confirm_manual_payment(
            instrument=instrument, confirmed_by=self.secretariat
        )
        application.refresh_from_db()
        ProjectScreening.objects.create(
            application=application,
            scheduled_date=date.today() - timedelta(days=1),
            scheduled_time=time(10, 0),
            meeting_mode="online",
            virtual_link="https://meet.example.com/screening",
            state=ProjectScreening.State.COMPLETED,
            teacher_feedback=ProjectScreening.TeacherFeedback.SCREENING_COMPLETED,
        )
        application.lifecycle_status = (
            ServiceApplication.LifecycleStatus.AWAITING_AUDIT_SELECTION
        )
        application.dataset_audit_required = True
        application.save(
            update_fields=["lifecycle_status", "dataset_audit_required", "updated_at"]
        )
        self.audit_service.select_for_audit(
            applications=[application], selected_by=self.secretariat
        )
        application.refresh_from_db()
        submission = self.audit_service.submit_dataset(
            application=application,
            submitted_by=self.candidate,
            channel="external_link",
            external_url="https://example.com/dataset",
            external_link_declaration=True,
            desidentification_declared=True,
        )
        self.audit_service.review_submission(
            submission=submission,
            reviewer=self.secretariat,
            outcome=outcome,
            note="Revisão de auditoria para o teste de Parecer Final.",
        )
        application.refresh_from_db()
        return application

    def test_CTN_004_docente_nao_registra_parecer_final(self) -> None:
        application = self._to_final_decision()

        with self.assertRaisesMessage(
            FinalDecisionError, "exclusivo da Secretaria ou Administrador"
        ):
            self.decision_service.record_final_decision(
                application=application,
                decided_by=self.teacher,
                decision="approved_as_project",
            )

        application.refresh_from_db()
        self.assertIsNone(application.final_decision)

    def test_CTN_004_revisor_nao_decide_sem_excecao(self) -> None:
        application = self._to_final_decision()

        with self.assertRaisesMessage(FinalDecisionError, "revisou a auditoria"):
            self.decision_service.record_final_decision(
                application=application,
                decided_by=self.secretariat,
                decision="approved_as_project",
            )

        application.refresh_from_db()
        self.assertIsNone(application.final_decision)
        self.assertFalse(
            application.events.filter(
                event_code="application.final_decision_segregation_exception"
            ).exists()
        )

    def test_CTN_004_outro_usuario_da_secretaria_decide(self) -> None:
        application = self._to_final_decision()

        with self.assertRaises(FinalDecisionError):
            self.decision_service.record_final_decision(
                application=application,
                decided_by=self.secretariat,
                decision="approved_as_project",
            )

        decided = self.decision_service.record_final_decision(
            application=application,
            decided_by=self.other_secretariat,
            decision="approved_as_project",
        )

        decided.refresh_from_db()
        self.assertEqual(decided.final_decision, "approved_as_project")
        self.assertEqual(decided.final_decision_recorded_by_id, self.other_secretariat.pk)
        self.assertIsNone(decided.final_decision_exception_approved_by_id)
        self.assertIsNone(decided.final_decision_exception_reason)

    def test_CTN_004_excecao_exige_aprovador_distinto(self) -> None:
        application = self._to_final_decision()

        with self.assertRaisesMessage(FinalDecisionError, "distinto do decisor"):
            self.decision_service.record_final_decision(
                application=application,
                decided_by=self.secretariat,
                decision="approved_as_project",
                exception_approved_by=self.secretariat,
                exception_reason="Exceção solicitada pela chefia.",
            )

        with self.assertRaisesMessage(FinalDecisionError, "aprovador Administrador"):
            self.decision_service.record_final_decision(
                application=application,
                decided_by=self.secretariat,
                decision="approved_as_project",
                exception_approved_by=self.other_secretariat,
                exception_reason="Exceção solicitada pela chefia.",
            )

        application.refresh_from_db()
        self.assertIsNone(application.final_decision)

    def test_CTN_004_excecao_nominal_registra_campos_e_evento(self) -> None:
        application = self._to_final_decision()

        decided = self.decision_service.record_final_decision(
            application=application,
            decided_by=self.secretariat,
            decision="approved_as_project",
            exception_approved_by=self.administrator,
            exception_reason="Ausência do par disponível no período.",
        )

        decided.refresh_from_db()
        self.assertEqual(decided.final_decision, "approved_as_project")
        self.assertEqual(
            decided.final_decision_exception_approved_by_id, self.administrator.pk
        )
        self.assertEqual(
            decided.final_decision_exception_reason,
            "Ausência do par disponível no período.",
        )
        event = decided.events.get(
            event_code="application.final_decision_segregation_exception"
        )
        assert event.metadata is not None
        self.assertEqual(event.actor_id, self.secretariat.pk)
        self.assertEqual(event.metadata["reviewer_id"], self.secretariat.pk)
        self.assertEqual(
            event.metadata["exception_approved_by_id"], self.administrator.pk
        )

    def test_CTN_004_view_recusa_revisor_e_aceita_excecao_nominal(self) -> None:
        application = self._to_final_decision()
        self.client.force_login(self.secretariat)
        url = reverse("applications:final_decision", args=[application.protocol])

        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Exceção nominal de segregação")

        response = self.client.post(
            url,
            {"decision": "approved_as_project", "note": "Tentativa sem exceção."},
        )
        self.assertEqual(response.status_code, 400)
        application.refresh_from_db()
        self.assertIsNone(application.final_decision)

        response = self.client.post(
            url,
            {
                "decision": "approved_as_project",
                "note": "Decisão com exceção nominal.",
                "exception_approved_by": self.administrator.pk,
                "exception_reason": "Ausência do par disponível no período.",
            },
        )
        self.assertEqual(response.status_code, 302)
        application.refresh_from_db()
        self.assertEqual(application.final_decision, "approved_as_project")
        self.assertEqual(
            application.final_decision_exception_approved_by_id,
            self.administrator.pk,
        )
        self.assertTrue(
            application.events.filter(
                event_code="application.final_decision_segregation_exception"
            ).exists()
        )

    def test_CTN_011_divergencia_sem_justificativa_e_sem_ciencia_e_bloqueada(
        self,
    ) -> None:
        application = self._to_final_decision(outcome="needs_correction")
        self.client.force_login(self.other_secretariat)
        url = reverse("applications:final_decision", args=[application.protocol])

        response = self.client.post(url, {"decision": "approved_as_project"})

        self.assertEqual(response.status_code, 400)
        self.assertContains(
            response,
            "O Parecer divergente da auditoria exige fundamentação.",
            status_code=400,
        )
        self.assertContains(
            response,
            "Confirme a ciência do alerta de divergência",
            status_code=400,
        )
        application.refresh_from_db()
        self.assertIsNone(application.final_decision)
        self.assertFalse(
            application.events.filter(
                event_code="application.final_decision_divergence_alert"
            ).exists()
        )

    def test_CTN_021_divergencia_sem_ciencia_e_bloqueada_no_servidor(self) -> None:
        application = self._to_final_decision(outcome="needs_correction")
        self.client.force_login(self.other_secretariat)
        url = reverse("applications:final_decision", args=[application.protocol])

        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "alerta de divergência")

        response = self.client.post(
            url,
            {
                "decision": "approved_as_project",
                "note": "Aprovação soberana fundamentada.",
            },
        )

        self.assertEqual(response.status_code, 400)
        self.assertContains(response, "alerta de divergência", status_code=400)
        self.assertContains(
            response,
            "Confirme a ciência do alerta de divergência",
            status_code=400,
        )
        application.refresh_from_db()
        self.assertIsNone(application.final_decision)
        self.assertFalse(
            application.events.filter(
                event_code="application.final_decision_divergence_alert"
            ).exists()
        )

        with self.assertRaisesMessage(FinalDecisionError, "ciência registrada"):
            self.decision_service.record_final_decision(
                application=application,
                decided_by=self.other_secretariat,
                decision="approved_as_project",
                note="Aprovação soberana fundamentada.",
            )
        application.refresh_from_db()
        self.assertIsNone(application.final_decision)

        response = self.client.post(
            url,
            {
                "decision": "approved_as_project",
                "note": "Aprovação soberana fundamentada.",
                "acknowledge_divergence": "on",
            },
        )

        self.assertEqual(response.status_code, 302)
        application.refresh_from_db()
        self.assertEqual(application.final_decision, "approved_as_project")
        self.assertTrue(application.final_decision_divergence_alert)
        self.assertTrue(
            application.events.filter(
                event_code="application.final_decision_divergence_alert"
            ).exists()
        )
