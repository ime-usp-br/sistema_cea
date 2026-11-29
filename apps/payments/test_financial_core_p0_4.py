"""Regras do núcleo financeiro P0-4 (isenção, reembolso e idempotência)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.test import TestCase

from applications.models import ServiceApplication
from applications.services import ApplicationSubmissionService
from files.models import FileAsset
from payments.models import FeeRequirement, FeeWaiver, PaymentInstrument
from payments.services import (
    ManualPaymentService,
    PaymentDomainError,
    PaymentOrchestrationService,
    RefundRequestService,
)
from payments.waiver import FeeWaiverService, WaiverError
from terms.models import AcademicTerm
from users.models import User


class FinancialCoreTests(TestCase):
    def setUp(self) -> None:
        self.candidate = User.objects.create_user(
            username="p04-cand",
            email="p04-cand@example.com",
            password="pass",
        )
        self.secretariat = User.objects.create_user(
            username="p04-sec",
            email="p04-sec@example.com",
            password="pass",
            role=User.Role.SECRETARIAT,
        )
        self.refund_executor = User.objects.create_user(
            username="p04-refund-exec",
            email="p04-refund-exec@example.com",
            password="pass",
            role=User.Role.SECRETARIAT,
        )
        self.term = AcademicTerm.objects.create(
            year=2040,
            period="first",
            submission_start_date=date(2020, 1, 1),
            submission_end_date=date(2099, 12, 31),
        )
        self.application = ApplicationSubmissionService().create_application(
            term=self.term,
            owner=self.candidate,
            modality="consultation",
            researcher_name="Financeiro",
            contact_email="financeiro@example.com",
        )
        self.fee = self.application.fee_requirements.get(
            fee_type=FeeRequirement.FeeType.APPLICATION_FEE
        )
        self.waiver_service = FeeWaiverService()

    def _make_eligible_for_refund(self) -> None:
        self.application.lifecycle_status = (
            ServiceApplication.LifecycleStatus.NOT_APPROVED
        )
        self.application.save(update_fields=["lifecycle_status", "updated_at"])
        self.application.refresh_from_db()

    def _receipt_asset(self) -> FileAsset:
        return FileAsset.objects.create(
            original_filename="comprovante.pdf",
            storage_key=f"payment_receipt/{self.application.pk}/comprovante.pdf",
            purpose=FileAsset.Purpose.PAYMENT_RECEIPT,
            application=self.application,
            uploaded_by=self.secretariat,
        )

    # TST-PAY-101
    # Cobre: TS-FEE-010, CTN-001
    def test_TST_PAY_101_isencao_e_sempre_integral(self) -> None:
        self.fee.base_amount = Decimal("140.00")
        self.fee.adjustment_amount = Decimal("10.00")
        self.fee.amount = Decimal("150.00")
        self.fee.save()
        instrument = PaymentInstrument.objects.create(
            fee_requirement=self.fee,
            method=PaymentInstrument.Method.PIX,
            state=PaymentInstrument.State.ACTIVE,
            amount=self.fee.amount,
            active_unique_fee_token=self.fee.pk,
        )
        with self.assertRaises(WaiverError):
            self.waiver_service.apply_waiver(
                fee=self.fee,
                authority="cea",
                justification="Projeto social",
                actor=self.secretariat,
                percentage=Decimal("50.00"),
            )
        with self.assertRaises(WaiverError):
            self.waiver_service.apply_waiver(
                fee=self.fee,
                authority="cea",
                justification="Projeto social",
                actor=self.secretariat,
                amount=Decimal("70.00"),
            )
        waiver = self.waiver_service.apply_waiver(
            fee=self.fee,
            authority="cea",
            justification="Projeto social",
            actor=self.secretariat,
        )
        self.fee.refresh_from_db()
        instrument.refresh_from_db()
        self.assertEqual(waiver.authority, FeeWaiver.Authority.CEA)
        self.assertIsNone(waiver.percentage)
        self.assertEqual(waiver.amount, Decimal("150.00"))
        self.assertEqual(self.fee.amount, Decimal("0.00"))
        self.assertTrue(self.fee.is_waived)
        self.assertEqual(instrument.state, PaymentInstrument.State.CANCELED)
        self.assertIsNone(instrument.active_unique_fee_token)
        self.assertTrue(
            self.application.events.filter(event_code="fee.waiver_applied").exists()
        )

    # TST-PAY-102
    def test_TST_PAY_102_isencao_fora_do_cea_rejeitada(self) -> None:
        with self.assertRaises(WaiverError):
            self.waiver_service.apply_waiver(
                fee=self.fee,
                authority="docente",
                justification="x",
                actor=self.secretariat,
                percentage=Decimal("10"),
            )

    # TST-PAY-103
    def test_TST_PAY_103_isencao_maior_que_base_rejeitada(self) -> None:
        with self.assertRaises(WaiverError):
            self.waiver_service.apply_waiver(
                fee=self.fee,
                authority="cea",
                justification="x",
                actor=self.secretariat,
                amount=Decimal("999.00"),
            )

    # TST-PAY-104
    # Cobre: TS-FEE-011
    def test_TST_PAY_104_isencao_reaplicada_atualiza_registro(self) -> None:
        self.waiver_service.apply_waiver(
            fee=self.fee,
            authority="cea",
            justification="Primeira",
            actor=self.secretariat,
        )
        self.waiver_service.apply_waiver(
            fee=self.fee,
            authority="cea",
            justification="Segunda",
            actor=self.secretariat,
        )
        self.fee.refresh_from_db()
        waiver = FeeWaiver.objects.get(fee_requirement=self.fee)
        self.assertEqual(FeeWaiver.objects.filter(fee_requirement=self.fee).count(), 1)
        self.assertEqual(waiver.justification, "Segunda")
        self.assertIsNone(waiver.percentage)
        self.assertEqual(waiver.amount, Decimal("140.00"))
        self.assertEqual(self.fee.amount, Decimal("0.00"))
        self.assertTrue(self.fee.is_waived)

    # TST-PAY-105
    def test_TST_PAY_105_reembolso_parcial_rejeitado(self) -> None:
        service = RefundRequestService()
        instrument = PaymentOrchestrationService().create_payment_instrument(
            fee_requirement=self.fee, method="pix", created_by=self.candidate
        )
        ManualPaymentService().confirm_manual_payment(
            instrument=instrument, confirmed_by=self.secretariat
        )
        self._make_eligible_for_refund()
        with self.assertRaises(PaymentDomainError):
            service.create_refund_request(
                application=self.application,
                requested_by=self.secretariat,
                amount=Decimal("10.00"),
            )

    # TST-PAY-106
    # Cobre: TS-REF-010
    def test_TST_PAY_106_reembolso_integral_executa_e_muda_estado(self) -> None:
        service = RefundRequestService()
        instrument = PaymentOrchestrationService().create_payment_instrument(
            fee_requirement=self.fee, method="pix", created_by=self.candidate
        )
        ManualPaymentService().confirm_manual_payment(
            instrument=instrument, confirmed_by=self.secretariat
        )
        self._make_eligible_for_refund()
        refund = service.create_refund_request(
            application=self.application,
            requested_by=self.secretariat,
            amount=Decimal("140.00"),
        )
        service.approve(refund_request=refund, approved_by=self.secretariat)
        service.execute(
            refund_request=refund,
            executed_by=self.refund_executor,
            receipt_file_asset=self._receipt_asset(),
        )
        refund.refresh_from_db()
        self.application.refresh_from_db()
        self.assertEqual(refund.status, "executed")
        self.assertEqual(self.application.payment_state, "refunded")

    # TST-PAY-107
    # Cobre: TS-MAN-010
    def test_TST_PAY_107_confirmacao_manual_com_valor_divergente_rejeitada(self) -> None:
        instrument = PaymentOrchestrationService().create_payment_instrument(
            fee_requirement=self.fee, method="pix", created_by=self.candidate
        )
        with self.assertRaises(PaymentDomainError):
            ManualPaymentService().confirm_manual_payment(
                instrument=instrument,
                confirmed_by=self.secretariat,
                received_amount=Decimal("10.00"),
            )

    # TST-PAY-108
    def test_TST_PAY_108_idempotencia_por_chave_de_intencao(self) -> None:
        service = PaymentOrchestrationService()
        first = service.create_payment_instrument(
            fee_requirement=self.fee,
            method="pix",
            created_by=self.candidate,
            idempotency_key="intent-1",
        )
        second = service.create_payment_instrument(
            fee_requirement=self.fee,
            method="pix",
            created_by=self.candidate,
            idempotency_key="intent-1",
        )
        self.assertEqual(first.pk, second.pk)
        self.assertEqual(
            PaymentInstrument.objects.filter(
                fee_requirement=self.fee, idempotency_key="intent-1"
            ).count(),
            1,
        )
