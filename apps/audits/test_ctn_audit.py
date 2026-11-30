"""CTN-011 — Divergência sem ciência impede o Parecer (RGN-008).

Cobre também a revisão corretiva autorizada: preserva a revisão anterior,
versiona a revisão vigente e bloqueia o Parecer Final até nova reanálise.
"""

from __future__ import annotations

import tempfile

from django.test import TestCase, override_settings

from applications.final_decision import FinalDecisionError, FinalDecisionService
from applications.models import ServiceApplication
from applications.services import ApplicationSubmissionService
from audits.models import DatasetAuditReview, DatasetAuditSubmission
from audits.services import DatasetAuditService
from payments.models import FeeRequirement
from payments.services import ManualPaymentService, PaymentOrchestrationService
from terms.models import AcademicTerm
from users.models import User

MEDIA_ROOT = tempfile.mkdtemp(prefix="cea-ctn-audit-")


@override_settings(MEDIA_ROOT=MEDIA_ROOT)
class AuditCorrectiveReviewTests(TestCase):
    def setUp(self) -> None:
        self.candidate = User.objects.create_user(
            username="ctn-audit-candidate",
            email="ctn-audit-candidate@example.com",
            password="pass",
        )
        self.teacher = User.objects.create_user(
            username="ctn-audit-teacher",
            email="ctn-audit-teacher@example.com",
            password="pass",
            role=User.Role.TEACHER,
        )
        self.secretariat = User.objects.create_user(
            username="ctn-audit-secretariat",
            email="ctn-audit-secretariat@example.com",
            password="pass",
            role=User.Role.SECRETARIAT,
        )
        self.other_secretariat = User.objects.create_user(
            username="ctn-audit-secretariat-2",
            email="ctn-audit-secretariat-2@example.com",
            password="pass",
            role=User.Role.SECRETARIAT,
        )
        self.decider = User.objects.create_user(
            username="ctn-audit-decider",
            email="ctn-audit-decider@example.com",
            password="pass",
            role=User.Role.SECRETARIAT,
        )
        self.term = AcademicTerm.objects.create(year=2034, period="first")
        self.audit_service = DatasetAuditService()
        self.decision_service = FinalDecisionService()

    def _project(self) -> ServiceApplication:
        return ApplicationSubmissionService().create_application(
            term=self.term,
            owner=self.candidate,
            modality="project",
            researcher_name="Pesquisadora Auditoria",
            contact_email="auditoria@example.com",
        )

    def _after_audit_review(
        self,
    ) -> tuple[ServiceApplication, DatasetAuditSubmission, DatasetAuditReview]:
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
        review = self.audit_service.review_submission(
            submission=submission,
            reviewer=self.teacher,
            outcome="approved",
            note="Submissão aprovada na revisão original.",
        )
        application.refresh_from_db()
        return application, submission, review

    def test_CTN_011_divergencia_sem_ciencia_impede_parecer(self) -> None:
        application, *_ = self._after_audit_review()

        with self.assertRaises(FinalDecisionError):
            self.decision_service.record_final_decision(
                application=application,
                decided_by=self.other_secretariat,
                decision="not_approved",
            )
        application.refresh_from_db()
        self.assertIsNone(application.final_decision)
        self.assertIsNone(application.final_decision_recorded_at)

        with self.assertRaises(FinalDecisionError):
            self.decision_service.record_final_decision(
                application=application,
                decided_by=self.other_secretariat,
                decision="not_approved",
                acknowledge_divergence=True,
            )
        application.refresh_from_db()
        self.assertIsNone(application.final_decision)

        self.decision_service.record_final_decision(
            application=application,
            decided_by=self.other_secretariat,
            decision="not_approved",
            note="Divergência fundamentada e ciente do alerta.",
            acknowledge_divergence=True,
        )
        application.refresh_from_db()
        self.assertEqual(application.final_decision, "not_approved")
        self.assertTrue(application.final_decision_divergence_alert)

    # TST-AUD-001
    def test_TST_AUD_001_correcao_apos_aprovacao_sem_apagar_revisao(self) -> None:
        application, submission, previous = self._after_audit_review()

        corrected = self.audit_service.correct_review(
            submission=submission,
            reviewer=self.other_secretariat,
            outcome="rejected",
            note="Correção da revisão original por erro de parecer.",
        )

        previous.refresh_from_db()
        self.assertFalse(previous.is_current)
        self.assertIsNone(previous.current_unique_lock)
        self.assertTrue(corrected.is_current)
        self.assertEqual(corrected.current_unique_lock, submission.pk)
        self.assertEqual(corrected.revision_number, previous.revision_number + 1)
        self.assertEqual(corrected.supersedes_id, previous.pk)
        self.assertEqual(DatasetAuditReview.objects.filter(submission=submission).count(), 2)

        submission.refresh_from_db()
        self.assertEqual(submission.state, DatasetAuditSubmission.State.SUBMITTED)
        self.assertTrue(submission.is_current)
        application.refresh_from_db()
        self.assertEqual(
            application.lifecycle_status,
            ServiceApplication.LifecycleStatus.AWAITING_DATASET_REVIEW,
        )
        self.assertEqual(
            application.dataset_audit_state,
            ServiceApplication.DatasetAuditState.AWAITING_REVIEW,
        )

        event = application.events.get(event_code="audit.review_corrected")
        assert event.metadata is not None
        self.assertEqual(event.metadata["previous_review_id"], previous.pk)
        self.assertEqual(event.metadata["new_review_id"], corrected.pk)
        self.assertEqual(event.metadata["revision_number"], corrected.revision_number)
        self.assertEqual(
            event.metadata["reason"],
            "Correção da revisão original por erro de parecer.",
        )

        final_review = self.audit_service.review_submission(
            submission=submission,
            reviewer=self.teacher,
            outcome="approved",
            note="Reanálise após correção.",
        )
        corrected.refresh_from_db()
        self.assertFalse(corrected.is_current)
        self.assertTrue(final_review.is_current)
        self.assertEqual(
            final_review.revision_number, corrected.revision_number + 1
        )
        self.assertEqual(final_review.supersedes_id, corrected.pk)
        self.assertEqual(
            DatasetAuditReview.objects.filter(submission=submission).count(), 3
        )

    # TST-AUD-002
    def test_TST_AUD_002_parecer_bloqueado_ate_reanalise(self) -> None:
        application, submission, _ = self._after_audit_review()
        self.audit_service.correct_review(
            submission=submission,
            reviewer=self.other_secretariat,
            outcome="rejected",
            note="Correção para reabrir a reanálise.",
        )

        # O decisor é distinto do corretor e do revisor vigente, de modo que o
        # bloqueio vem do estado de reanálise pendente e não da segregação.
        with self.assertRaisesMessage(FinalDecisionError, "até a reanálise"):
            self.decision_service.record_final_decision(
                application=application,
                decided_by=self.decider,
                decision="not_approved",
                note="Tentativa antes da reanálise.",
                acknowledge_divergence=True,
            )
        application.refresh_from_db()
        self.assertIsNone(application.final_decision)
        self.assertIsNone(application.final_decision_recorded_at)
        self.assertIsNone(application.final_decision_recorded_by_id)

        self.audit_service.review_submission(
            submission=submission,
            reviewer=self.teacher,
            outcome="approved",
            note="Reanálise concluída.",
        )
        application.refresh_from_db()
        self.assertEqual(
            application.lifecycle_status,
            ServiceApplication.LifecycleStatus.AWAITING_FINAL_DECISION,
        )

        self.decision_service.record_final_decision(
            application=application,
            decided_by=self.decider,
            decision="not_approved",
            note="Parecer após reanálise, ciente da divergência.",
            acknowledge_divergence=True,
        )
        application.refresh_from_db()
        self.assertEqual(application.final_decision, "not_approved")
        self.assertEqual(application.final_decision_recorded_by_id, self.decider.pk)
