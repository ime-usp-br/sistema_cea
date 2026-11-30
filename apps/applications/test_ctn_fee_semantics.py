"""CTN-009 — Taxa de Projeto é emitida uma vez (RGN-006/DOS-018).

A decisão acadêmica vive em ``final_decision``, distinta de ``lifecycle_status``.
A aprovação como Projeto emite uma única Taxa de Projeto; a cobrança inicial
corresponde a uma única taxa no valor da modalidade atual, com complemento
calculado apenas sobre o valor efetivamente pago — nunca sobre valor não pago.
"""

from __future__ import annotations

import tempfile
from datetime import date, time, timedelta
from decimal import Decimal

from django.test import TestCase, override_settings

from applications.final_decision import FinalDecisionService
from applications.models import ServiceApplication
from applications.services import ApplicationSubmissionService
from audits.services import DatasetAuditService
from meetings.models import ProjectScreening
from payments.modality import ModalityChangeService
from payments.models import FeeRequirement
from payments.services import (
    APPLICATION_FEE_CONSULTATION,
    APPLICATION_FEE_PROJECT,
    ManualPaymentService,
    PaymentOrchestrationService,
)
from terms.models import AcademicTerm
from users.models import User

MEDIA_ROOT = tempfile.mkdtemp(prefix="cea-ctn-fee-semantics-")


@override_settings(MEDIA_ROOT=MEDIA_ROOT)
class FeeSemanticTests(TestCase):
    def setUp(self) -> None:
        self.candidate = User.objects.create_user(
            username="ctn-fee-candidate",
            email="ctn-fee-candidate@example.com",
            password="pass",
        )
        self.teacher = User.objects.create_user(
            username="ctn-fee-teacher",
            email="ctn-fee-teacher@example.com",
            password="pass",
            role=User.Role.TEACHER,
        )
        self.secretariat = User.objects.create_user(
            username="ctn-fee-secretariat",
            email="ctn-fee-secretariat@example.com",
            password="pass",
            role=User.Role.SECRETARIAT,
        )
        self.term = AcademicTerm.objects.create(year=2032, period="first")
        self.audit_service = DatasetAuditService()
        self.decision_service = FinalDecisionService()

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _create(self, modality: str) -> ServiceApplication:
        return ApplicationSubmissionService().create_application(
            term=self.term,
            owner=self.candidate,
            modality=modality,
            researcher_name="Pesquisadora Taxa",
            contact_email="taxa@example.com",
        )

    def _pay_application_fee(self, application: ServiceApplication) -> None:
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

    def _submit_to_final_decision(self, application: ServiceApplication) -> None:
        """Leva a inscrição (Projeto, taxa paga/isenta) até o Parecer Final."""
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
            reviewer=self.teacher,
            outcome="approved",
            note="Auditoria aprovada no teste de semântica financeira.",
        )

    # ------------------------------------------------------------------
    # CTN-009
    # ------------------------------------------------------------------

    def test_CTN_009_aprovacao_como_projeto_emite_uma_unica_taxa_de_projeto(
        self,
    ) -> None:
        application = self._create("consultation")
        app_fee = application.fee_requirements.get(
            fee_type=FeeRequirement.FeeType.APPLICATION_FEE
        )
        self.assertEqual(app_fee.amount, APPLICATION_FEE_CONSULTATION)
        self._pay_application_fee(application)

        # Secretaria registra a aprovação como Projeto (promoção Consulta→Projeto).
        ModalityChangeService().convert_to_project(
            application=application, decided_by=self.secretariat
        )
        application.refresh_from_db()
        self.assertEqual(application.modality, ServiceApplication.Modality.PROJECT)
        self.assertEqual(
            application.modality_credit_amount, Decimal("60.00")
        )

        self._submit_to_final_decision(application)
        application.refresh_from_db()
        self.decision_service.record_final_decision(
            application=application,
            decided_by=self.secretariat,
            decision="approved_as_project",
        )
        application.refresh_from_db()

        # Decisão acadêmica separada do estado do ciclo de vida.
        self.assertEqual(application.final_decision, "approved_as_project")
        self.assertEqual(
            application.lifecycle_status,
            ServiceApplication.LifecycleStatus.APPROVED_AS_PROJECT,
        )
        self.assertEqual(
            application.final_decision_recorded_by_id, self.secretariat.pk
        )

        # Uma única Taxa de Projeto, com o crédito de Consulta aplicado.
        project_fees = application.fee_requirements.filter(
            fee_type=FeeRequirement.FeeType.PROJECT_FEE
        )
        self.assertEqual(project_fees.count(), 1)
        project_fee = project_fees.get()
        self.assertEqual(project_fee.amount, Decimal("190.00"))

        # Nenhuma segunda taxa inicial foi criada.
        self.assertEqual(
            application.fee_requirements.filter(
                fee_type=FeeRequirement.FeeType.APPLICATION_FEE
            ).count(),
            1,
        )

    def test_CTN_009_aprovacao_como_consulta_sem_pagamento_nao_cria_complemento(
        self,
    ) -> None:
        application = self._create("project")
        application.origin = ServiceApplication.Origin.IMPORTED
        application.save(update_fields=["origin", "updated_at"])
        app_fee = application.fee_requirements.get(
            fee_type=FeeRequirement.FeeType.APPLICATION_FEE
        )
        self.assertEqual(app_fee.amount, APPLICATION_FEE_PROJECT)
        self.assertFalse(app_fee.is_paid)

        self._submit_to_final_decision(application)
        application.refresh_from_db()
        self.decision_service.record_final_decision(
            application=application,
            decided_by=self.secretariat,
            decision="approved_as_consultation",
        )
        application.refresh_from_db()

        app_fee.refresh_from_db()
        # A taxa inicial única assume o valor da Consulta...
        self.assertEqual(app_fee.amount, APPLICATION_FEE_CONSULTATION)
        # ...sem criar uma segunda taxa sobre valor não pago.
        self.assertFalse(
            application.fee_requirements.filter(
                fee_type=FeeRequirement.FeeType.SUPPLEMENT_FEE
            ).exists()
        )
        self.assertEqual(
            application.fee_requirements.filter(
                fee_type=FeeRequirement.FeeType.APPLICATION_FEE
            ).count(),
            1,
        )
        self.assertEqual(application.final_decision, "approved_as_consultation")

    def test_CTN_009_conversao_para_consulta_nao_cria_segunda_taxa_inicial(
        self,
    ) -> None:
        application = self._create("project")
        ModalityChangeService().convert_to_consultation(
            application=application, decided_by=self.secretariat
        )
        application.refresh_from_db()

        app_fees = application.fee_requirements.filter(
            fee_type=FeeRequirement.FeeType.APPLICATION_FEE
        )
        self.assertEqual(app_fees.count(), 1)
        self.assertEqual(app_fees.get().amount, APPLICATION_FEE_CONSULTATION)
        self.assertFalse(
            application.fee_requirements.filter(
                fee_type=FeeRequirement.FeeType.SUPPLEMENT_FEE
            ).exists()
        )
        self.assertEqual(
            application.modality, ServiceApplication.Modality.CONSULTATION
        )

    def test_CTN_009_complemento_apenas_sobre_valor_efetivamente_pago(
        self,
    ) -> None:
        application = self._create("project")
        self._pay_application_fee(application)
        ModalityChangeService().convert_to_consultation(
            application=application, decided_by=self.secretariat
        )
        application.refresh_from_db()

        app_fees = application.fee_requirements.filter(
            fee_type=FeeRequirement.FeeType.APPLICATION_FEE
        )
        self.assertEqual(app_fees.count(), 1)
        self.assertEqual(app_fees.get().amount, APPLICATION_FEE_PROJECT)

        supplement = application.fee_requirements.get(
            fee_type=FeeRequirement.FeeType.SUPPLEMENT_FEE
        )
        # Complemento = 140,00 (Consulta) − 80,00 (efetivamente pago).
        self.assertEqual(supplement.amount, Decimal("60.00"))
        total = sum(
            (fee.amount for fee in application.fee_requirements.filter(
                is_canceled=False
            )),
            Decimal("0.00"),
        )
        self.assertEqual(total, APPLICATION_FEE_CONSULTATION)
