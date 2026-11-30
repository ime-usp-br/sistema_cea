"""Testes do fluxo acadêmico 09/11 (P0-5: seleção, Parecer Final, Lixeira)."""

from __future__ import annotations

import tempfile
from datetime import date, time, timedelta
from decimal import Decimal

from django.test import TestCase, override_settings

from applications.cancellation import (
    ApplicationCancellationService,
    ApplicationSoftDeleteService,
    CancellationError,
)
from applications.final_decision import FinalDecisionError, FinalDecisionService
from applications.models import ServiceApplication
from applications.services import ApplicationSubmissionService, TermTransferService
from audits.models import DatasetAuditReview, DatasetAuditSubmission
from audits.services import DatasetAuditError, DatasetAuditService
from meetings.models import ProjectScreening
from payments.modality import ModalityChangeService
from payments.models import FeeRequirement, PaymentInstrument
from payments.services import ManualPaymentService, PaymentOrchestrationService
from terms.models import AcademicTerm
from users.models import User


@override_settings(MEDIA_ROOT=tempfile.mkdtemp(prefix="cea-academic-flow-"))
class AcademicFlowTests(TestCase):
    def setUp(self) -> None:
        self.candidate = User.objects.create_user(
            username="academic_candidate",
            email="academic_candidate@example.com",
            password="pass",
        )
        self.teacher = User.objects.create_user(
            username="academic_teacher",
            email="academic_teacher@example.com",
            password="pass",
            role=User.Role.TEACHER,
        )
        self.secretariat = User.objects.create_user(
            username="academic_secretariat",
            email="academic_secretariat@example.com",
            password="pass",
            role=User.Role.SECRETARIAT,
        )
        self.term = AcademicTerm.objects.create(year=2031, period="first")
        self.audit_service = DatasetAuditService()

    def _project(self) -> ServiceApplication:
        return ApplicationSubmissionService().create_application(
            term=self.term,
            owner=self.candidate,
            modality="project",
            researcher_name="Pesquisadora",
            contact_email="pesquisadora@example.com",
        )

    def _pay_app_fee(self, application: ServiceApplication) -> None:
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

    def _to_audit_selection(self, application: ServiceApplication) -> ServiceApplication:
        self._pay_app_fee(application)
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
        return application

    def _to_final_decision(self, application: ServiceApplication) -> ServiceApplication:
        self._to_audit_selection(application)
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
            reviewer=self.teacher,
            outcome="approved",
            note="Auditoria aprovada no fluxo acadêmico.",
        )
        application.refresh_from_db()
        return application

    # TST-ACAD-001
    def test_TS_ACAD_001_selecao_em_levas_incrementa_batch_por_semestre(self) -> None:
        first = self._project()
        second = self._project()
        self._to_audit_selection(first)
        self._to_audit_selection(second)
        self.audit_service.select_for_audit(
            applications=[first], selected_by=self.secretariat
        )
        self.audit_service.select_for_audit(
            applications=[second], selected_by=self.secretariat
        )
        first.refresh_from_db()
        second.refresh_from_db()
        self.assertEqual(first.audit_selection_batch, 1)
        self.assertEqual(second.audit_selection_batch, 2)
        self.assertEqual(
            first.lifecycle_status,
            ServiceApplication.LifecycleStatus.AWAITING_DATASET_SUBMISSION,
        )

    # TST-ACAD-002
    def test_TST_ACAD_002_selecao_exige_taxa_paga(self) -> None:
        application = self._project()
        application.lifecycle_status = (
            ServiceApplication.LifecycleStatus.AWAITING_AUDIT_SELECTION
        )
        application.dataset_audit_required = True
        application.save(
            update_fields=["lifecycle_status", "dataset_audit_required", "updated_at"]
        )
        with self.assertRaises(DatasetAuditError):
            self.audit_service.select_for_audit(
                applications=[application], selected_by=self.secretariat
            )

    # TST-ACAD-003
    def test_TS_ACAD_002_parecer_divergente_gera_alerta_e_taxa(self) -> None:
        application = self._to_audit_selection(self._project())
        FinalDecisionService().record_final_decision(
            application=application,
            decided_by=self.secretariat,
            decision="approved_as_project",
            note="Aprovação soberana fundamentada.",
            acknowledge_divergence=True,
        )
        application.refresh_from_db()
        self.assertEqual(
            application.lifecycle_status,
            ServiceApplication.LifecycleStatus.APPROVED_AS_PROJECT,
        )
        self.assertTrue(application.final_decision_divergence_alert)
        self.assertTrue(
            application.events.filter(
                event_code="application.final_decision_divergence_alert"
            ).exists()
        )
        project_fee = application.fee_requirements.get(
            fee_type=FeeRequirement.FeeType.PROJECT_FEE
        )
        self.assertEqual(project_fee.amount, Decimal("250.00"))

    # TST-ACAD-004
    def test_TS_ACAD_003_parecer_nao_aprovado_encerra_submissao_vigente(self) -> None:
        application = self._to_final_decision(self._project())
        submission = application.audit_submissions.get(is_current=True)
        FinalDecisionService().record_final_decision(
            application=application,
            decided_by=self.secretariat,
            decision="not_approved",
            note="Encerramento soberano fundamentado.",
            acknowledge_divergence=True,
        )
        application.refresh_from_db()
        submission.refresh_from_db()
        self.assertFalse(submission.is_current)
        self.assertIsNone(submission.current_unique_lock)
        self.assertEqual(application.final_decision, "not_approved")
        self.assertTrue(application.final_decision_divergence_alert)
        self.assertEqual(
            application.lifecycle_status, ServiceApplication.LifecycleStatus.NOT_APPROVED
        )

    # TST-ACAD-005
    def test_TST_ACAD_005_parecer_imutavel_e_exclusivo_secretaria(self) -> None:
        application = self._to_final_decision(self._project())
        with self.assertRaises(FinalDecisionError):
            FinalDecisionService().record_final_decision(
                application=application,
                decided_by=self.teacher,
                decision="approved_as_project",
            )
        FinalDecisionService().record_final_decision(
            application=application,
            decided_by=self.secretariat,
            decision="approved_as_project",
        )
        with self.assertRaises(FinalDecisionError):
            FinalDecisionService().record_final_decision(
                application=application,
                decided_by=self.secretariat,
                decision="not_approved",
            )

    # TST-ACAD-006
    def test_TST_ACAD_006_aprovado_como_consulta_isento_nao_gera_complemento(self) -> None:
        application = self._to_final_decision(self._project())
        app_fee = application.fee_requirements.get(
            fee_type=FeeRequirement.FeeType.APPLICATION_FEE
        )
        app_fee.is_waived = True
        app_fee.amount = Decimal("0.00")
        app_fee.save(update_fields=["is_waived", "amount", "updated_at"])
        FinalDecisionService().record_final_decision(
            application=application,
            decided_by=self.secretariat,
            decision="approved_as_consultation",
        )
        application.refresh_from_db()
        self.assertFalse(
            application.fee_requirements.filter(
                fee_type=FeeRequirement.FeeType.SUPPLEMENT_FEE
            ).exists()
        )
        self.assertEqual(
            application.lifecycle_status,
            ServiceApplication.LifecycleStatus.APPROVED_AS_CONSULTATION,
        )

    # TST-ACAD-007
    def test_TS_ACAD_004_cancelamento_fecha_cobrancas_e_evento(self) -> None:
        application = self._project()
        instrument = (
            application.fee_requirements.get(
                fee_type=FeeRequirement.FeeType.APPLICATION_FEE
            )
            .payment_instruments.create(
                method=PaymentInstrument.Method.PIX,
                state=PaymentInstrument.State.ACTIVE,
                amount=Decimal("80.00"),
            )
        )
        ApplicationCancellationService().cancel(
            application=application,
            actor=self.secretariat,
            reason="Cancelamento solicitado pelo candidato.",
        )
        application.refresh_from_db()
        instrument.refresh_from_db()
        self.assertEqual(
            application.lifecycle_status, ServiceApplication.LifecycleStatus.CANCELED
        )
        self.assertEqual(instrument.state, PaymentInstrument.State.CANCELED)
        self.assertTrue(
            application.events.filter(event_code="application.canceled").exists()
        )

    # TS-ACAD-007
    def test_TS_ACAD_007_taxa_cancelada_nao_entra_no_payment_state(self) -> None:
        from payments.modality import cancel_fee
        from payments.services import FeeSelectionService, refresh_payment_state

        application = self._project()
        self._pay_app_fee(application)
        project_fee = FeeRequirement.objects.create(
            application=application,
            fee_type=FeeRequirement.FeeType.PROJECT_FEE,
            base_amount=Decimal("250.00"),
            amount=Decimal("250.00"),
            reason="Taxa de projeto.",
        )
        cancel_fee(project_fee, reason="Teste de cancelamento.")
        refresh_payment_state(application)
        application.refresh_from_db()
        project_fee.refresh_from_db()
        self.assertTrue(project_fee.is_canceled)
        self.assertFalse(project_fee.is_paid)
        self.assertEqual(application.payment_state, "paid")
        self.assertNotIn(
            project_fee,
            FeeSelectionService().ordered_fees(application),
        )

    # TST-ACAD-008
    def test_TS_ACAD_005_lixeira_bloqueia_pagamento_confirmado(self) -> None:
        application = self._project()
        self._pay_app_fee(application)
        with self.assertRaises(CancellationError):
            ApplicationSoftDeleteService().send_to_trash(
                application=application,
                actor=self.secretariat,
                reason="Tentativa indevida.",
            )
        application.refresh_from_db()
        self.assertIsNone(application.soft_deleted_at)

    # TST-ACAD-009
    def test_TST_ACAD_009_lixeira_sem_pagamento_oculta_da_lista(self) -> None:
        application = self._project()
        ApplicationSoftDeleteService().send_to_trash(
            application=application,
            actor=self.secretariat,
            reason="Duplicidade.",
        )
        application.refresh_from_db()
        self.assertIsNotNone(application.soft_deleted_at)
        self.assertFalse(ServiceApplication.objects.filter(pk=application.pk).exists())
        self.assertTrue(
            ServiceApplication.all_objects.filter(pk=application.pk).exists()
        )
        self.assertTrue(
            application.events.filter(event_code="application.deleted").exists()
        )

    # TST-ACAD-010
    def test_TS_ACAD_006_conversao_cancela_taxa_de_projeto_nao_paga(self) -> None:
        application = self._project()
        project_fee = FeeRequirement.objects.create(
            application=application,
            fee_type=FeeRequirement.FeeType.PROJECT_FEE,
            base_amount=Decimal("250.00"),
            amount=Decimal("250.00"),
            reason="Taxa de projeto legada.",
        )
        ModalityChangeService().convert_to_consultation(
            application=application, decided_by=self.secretariat
        )
        project_fee.refresh_from_db()
        application.refresh_from_db()
        self.assertTrue(project_fee.is_canceled)
        self.assertEqual(
            application.lifecycle_status, ServiceApplication.LifecycleStatus.AWAITING_PAYMENT
        )
        app_fee = application.fee_requirements.get(
            fee_type=FeeRequirement.FeeType.APPLICATION_FEE
        )
        self.assertEqual(app_fee.amount, Decimal("140.00"))

    # TST-ACAD-011
    def test_TS_ACAD_008_transferencia_preserva_auditoria_e_nao_usa_transferred(self) -> None:
        next_term = AcademicTerm.objects.create(year=2031, period="second")
        application = self._to_final_decision(self._project())
        submission = application.audit_submissions.get(is_current=True)
        TermTransferService().transfer_to_next_semester(
            application, decided_by=self.secretariat
        )
        application.refresh_from_db()
        submission.refresh_from_db()
        self.assertEqual(application.term_id, next_term.pk)
        self.assertEqual(
            application.lifecycle_status,
            ServiceApplication.LifecycleStatus.AWAITING_FINAL_DECISION,
        )
        self.assertNotEqual(
            application.lifecycle_status, ServiceApplication.LifecycleStatus.TRANSFERRED
        )
        self.assertEqual(application.dataset_audit_state, "approved")
        self.assertTrue(
            DatasetAuditSubmission.objects.filter(pk=submission.pk).exists()
        )
        self.assertTrue(DatasetAuditReview.objects.filter(submission=submission).exists())
