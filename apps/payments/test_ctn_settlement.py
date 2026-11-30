"""Cenários normativos da classificação uniforme de recebimentos (INV-003/RGN-005).

Cobre ``CTN-003`` (segundo pagamento quitado isolado em revisão) e ``CTN-008``
(pagamento de taxa cancelada em revisão) nos três canais de confirmação, além
do teste de concorrência que garante um único instrumento quitado por taxa.
"""

from __future__ import annotations

import base64
import tempfile
from decimal import Decimal
from threading import Barrier, Thread
from unittest.mock import patch

from django.db import IntegrityError, close_old_connections, transaction
from django.test import TestCase, TransactionTestCase, override_settings

from applications.models import ServiceApplication
from applications.services import ApplicationSubmissionService
from bank_slips.models import BankSlipPaymentInstrument
from bank_slips.services import BankSlipDomainError, BankSlipPaymentService
from payments.charges import cancel_fee_if_unpaid
from payments.models import FeeRequirement, PaymentInstrument
from payments.services import (
    ManualPaymentService,
    PaymentDomainError,
    PaymentOrchestrationService,
)
from pix.services import PixPaymentDomainError, PixPaymentService
from terms.models import AcademicTerm
from users.models import User

PIX_RESULT = {
    "idfpix": "pix-ctn-settlement",
    "qrCode": "00020126580014br.gov.bcb.pix0136a4bbf0-ctn",
    "qrCodeImgBase64": base64.b64encode(b"qr-png").decode("ascii"),
    "status": "ativo",
}

SLIP_RESULT = {
    "codigoIDBoleto": "boleto-ctn-settlement",
    "valorDesconto": None,
}

PIX_MEDIA = tempfile.mkdtemp(prefix="cea-ctn-settlement-pix-")


class SettlementNormativeTests(TestCase):
    def setUp(self) -> None:
        self.candidate = User.objects.create_user(
            username="ctn-settlement-candidate",
            email="ctn-settlement-candidate@example.com",
            password="pass",
            tax_id="12345678901",
        )
        self.secretariat = User.objects.create_user(
            username="ctn-settlement-secretariat",
            email="ctn-settlement-secretariat@example.com",
            password="pass",
            role=User.Role.SECRETARIAT,
        )
        self.term = AcademicTerm.objects.create(year=2051, period="first")
        self.orchestration = PaymentOrchestrationService()

    def _create_application(self, owner: User) -> ServiceApplication:
        return ApplicationSubmissionService().create_application(
            term=self.term,
            owner=owner,
            modality="consultation",
            researcher_name="Pesquisador Recebimento",
            contact_email="recebimento@example.com",
        )

    def _application_fee(self, application: ServiceApplication) -> FeeRequirement:
        return application.fee_requirements.get(
            fee_type=FeeRequirement.FeeType.APPLICATION_FEE
        )

    def _create_manual_instrument(
        self, fee: FeeRequirement, state: str = PaymentInstrument.State.ACTIVE
    ) -> PaymentInstrument:
        if state == PaymentInstrument.State.ACTIVE:
            return self.orchestration.create_payment_instrument(
                fee_requirement=fee,
                method=PaymentInstrument.Method.MANUAL.value,
                created_by=self.secretariat,
            )
        return PaymentInstrument.objects.create(
            fee_requirement=fee,
            method=PaymentInstrument.Method.MANUAL,
            state=state,
            amount=fee.amount,
        )

    # Cobre: CTN-003
    def test_CTN_003_segundo_pagamento_quitado_e_isolado_em_revisao(self) -> None:
        application = self._create_application(self.candidate)
        fee = self._application_fee(application)
        first = self._create_manual_instrument(fee)
        ManualPaymentService().confirm_manual_payment(
            instrument=first, confirmed_by=self.secretariat
        )
        fee.refresh_from_db()
        self.assertTrue(fee.is_paid)
        paid_before = fee.paid_amount
        self.assertEqual(paid_before, fee.amount)

        # Instrumento criado antes da quitação (fora do bloqueio de criação).
        second = self._create_manual_instrument(
            fee, state=PaymentInstrument.State.FAILED
        )
        ManualPaymentService().confirm_manual_payment(
            instrument=second, confirmed_by=self.secretariat
        )

        second.refresh_from_db()
        first.refresh_from_db()
        fee.refresh_from_db()
        self.assertEqual(first.state, PaymentInstrument.State.MANUAL_CONFIRMED)
        self.assertEqual(second.state, PaymentInstrument.State.REQUIRES_REVIEW)
        self.assertTrue(second.requires_refund)
        self.assertIsNotNone(second.paid_at)
        self.assertEqual(fee.paid_amount, paid_before)
        self.assertTrue(
            application.events.filter(
                event_code="payment.requires_review",
                metadata__instrument_id=second.pk,
            ).exists()
        )
        with self.assertRaises(PaymentDomainError):
            self.orchestration.create_payment_instrument(
                fee_requirement=fee,
                method=PaymentInstrument.Method.PIX.value,
                created_by=self.secretariat,
            )

    # Cobre: CTN-008
    @override_settings(
        MEDIA_ROOT=PIX_MEDIA,
        ALLOW_PAYMENT_SIMULATION=True,
    )
    def test_CTN_008_pagamento_de_taxa_cancelada_vai_para_revisao(self) -> None:
        # 1) Confirmação manual de taxa cancelada.
        manual_application = self._create_application(self.candidate)
        manual_fee = self._application_fee(manual_application)
        manual_instrument = self._create_manual_instrument(manual_fee)
        cancel_fee_if_unpaid(
            manual_fee, actor=self.secretariat, reason="Taxa cancelada no teste."
        )
        with self.assertRaises(PaymentDomainError):
            self.orchestration.create_payment_instrument(
                fee_requirement=manual_fee,
                method=PaymentInstrument.Method.MANUAL.value,
                created_by=self.secretariat,
            )
        ManualPaymentService().confirm_manual_payment(
            instrument=manual_instrument, confirmed_by=self.secretariat
        )
        manual_instrument.refresh_from_db()
        self.assertEqual(
            manual_instrument.state,
            PaymentInstrument.State.REQUIRES_REVIEW,
        )
        self.assertTrue(manual_instrument.requires_refund)
        self.assertTrue(
            manual_application.events.filter(
                event_code="payment.requires_review",
                metadata__reason_code="fee_canceled",
            ).exists()
        )

        # 2) Pix de taxa cancelada.
        pix_application = self._create_application(
            User.objects.create_user(
                username="ctn-settlement-pix",
                email="ctn-settlement-pix@example.com",
                password="pass",
            )
        )
        pix_fee = self._application_fee(pix_application)
        pix_service = PixPaymentService()
        with patch(
            "pix.gateways.PixGateway.generate_pix", return_value=PIX_RESULT
        ):
            pix = pix_service.generate_pix_for_fee(
                fee_requirement=pix_fee, created_by=self.candidate
            )
        cancel_fee_if_unpaid(
            pix_fee, actor=self.secretariat, reason="Taxa cancelada no teste."
        )
        with self.assertRaises(PixPaymentDomainError), patch(
            "pix.gateways.PixGateway.generate_pix", return_value=PIX_RESULT
        ):
            pix_service.generate_pix_for_fee(
                fee_requirement=pix_fee, created_by=self.candidate
            )
        pix_service.simulate_payment(pix)
        pix.payment_instrument.refresh_from_db()
        self.assertEqual(
            pix.payment_instrument.state,
            PaymentInstrument.State.REQUIRES_REVIEW,
        )
        self.assertTrue(pix.payment_instrument.requires_refund)

        # 3) Boleto de taxa cancelada.
        slip_application = self._create_application(
            User.objects.create_user(
                username="ctn-settlement-slip",
                email="ctn-settlement-slip@example.com",
                password="pass",
            )
        )
        slip_fee = self._application_fee(slip_application)
        slip_service = BankSlipPaymentService()
        with patch(
            "bank_slips.gateways.BankSlipGateway.gerar_boleto",
            return_value=SLIP_RESULT,
        ):
            slip = slip_service.generate_bank_slip_for_fee(
                fee_requirement=slip_fee, created_by=self.candidate
            )
        with patch(
            "bank_slips.gateways.BankSlipGateway.cancelar_boleto",
            return_value=True,
        ):
            cancel_fee_if_unpaid(
                slip_fee, actor=self.secretariat, reason="Taxa cancelada no teste."
            )
        with self.assertRaises(BankSlipDomainError), patch(
            "bank_slips.gateways.BankSlipGateway.gerar_boleto",
            return_value=SLIP_RESULT,
        ):
            slip_service.generate_bank_slip_for_fee(
                fee_requirement=slip_fee, created_by=self.candidate
            )
        slip_service.simulate_payment(slip)
        slip.payment_instrument.refresh_from_db()
        slip.refresh_from_db()
        self.assertEqual(
            slip.payment_instrument.state,
            PaymentInstrument.State.REQUIRES_REVIEW,
        )
        self.assertTrue(slip.payment_instrument.requires_refund)
        self.assertEqual(
            slip.bank_status, BankSlipPaymentInstrument.BankStatus.PAID
        )
        assert slip.paid_amount is not None
        self.assertEqual(Decimal(slip.paid_amount), slip_fee.amount)


class ManualOverpaymentTests(TestCase):
    def setUp(self) -> None:
        self.candidate = User.objects.create_user(
            username="ctn-over-candidate",
            email="ctn-over-candidate@example.com",
            password="pass",
            tax_id="12345678901",
        )
        self.secretariat = User.objects.create_user(
            username="ctn-over-secretariat",
            email="ctn-over-secretariat@example.com",
            password="pass",
            role=User.Role.SECRETARIAT,
        )
        self.term = AcademicTerm.objects.create(year=2053, period="first")
        self.application = ApplicationSubmissionService().create_application(
            term=self.term,
            owner=self.candidate,
            modality="consultation",
            researcher_name="Pesquisador Excedente",
            contact_email="excedente@example.com",
        )
        self.fee = self.application.fee_requirements.get(
            fee_type=FeeRequirement.FeeType.APPLICATION_FEE
        )

    # TST-SET-002
    def test_TST_SET_002_pagamento_manual_acima_do_valor_vai_para_revisao(
        self,
    ) -> None:
        instrument = PaymentOrchestrationService().create_payment_instrument(
            fee_requirement=self.fee,
            method=PaymentInstrument.Method.MANUAL.value,
            created_by=self.secretariat,
        )
        confirmation = ManualPaymentService().confirm_manual_payment(
            instrument=instrument,
            confirmed_by=self.secretariat,
            received_amount=self.fee.amount + Decimal("10.00"),
        )
        instrument.refresh_from_db()
        self.assertEqual(confirmation.received_amount, self.fee.amount + Decimal("10.00"))
        self.assertEqual(
            instrument.state, PaymentInstrument.State.REQUIRES_REVIEW
        )
        self.assertTrue(instrument.requires_refund)


class SettlementConcurrencyTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self) -> None:
        self.candidate = User.objects.create_user(
            username="ctn-conc-candidate",
            email="ctn-conc-candidate@example.com",
            password="pass",
            tax_id="12345678901",
        )
        self.secretariat = User.objects.create_user(
            username="ctn-conc-secretariat",
            email="ctn-conc-secretariat@example.com",
            password="pass",
            role=User.Role.SECRETARIAT,
        )
        self.term = AcademicTerm.objects.create(year=2052, period="first")
        self.application = ApplicationSubmissionService().create_application(
            term=self.term,
            owner=self.candidate,
            modality="consultation",
            researcher_name="Pesquisador Concorrente",
            contact_email="concorrente@example.com",
        )
        self.fee = self.application.fee_requirements.get(
            fee_type=FeeRequirement.FeeType.APPLICATION_FEE
        )

    def tearDown(self) -> None:
        close_old_connections()
        super().tearDown()

    # TST-PAY-CONC-001
    def test_TST_PAY_CONC_001_dois_pagamentos_simultaneos_preservam_paid_amount(
        self,
    ) -> None:
        first = PaymentInstrument.objects.create(
            fee_requirement=self.fee,
            method=PaymentInstrument.Method.MANUAL,
            state=PaymentInstrument.State.FAILED,
            amount=self.fee.amount,
        )
        second = PaymentInstrument.objects.create(
            fee_requirement=self.fee,
            method=PaymentInstrument.Method.MANUAL,
            state=PaymentInstrument.State.FAILED,
            amount=self.fee.amount,
        )
        barrier = Barrier(2, timeout=30)
        errors: list[Exception] = []

        def confirm(instrument_id: int) -> None:
            close_old_connections()
            try:
                barrier.wait()
                instrument = PaymentInstrument.objects.get(pk=instrument_id)
                ManualPaymentService().confirm_manual_payment(
                    instrument=instrument,
                    confirmed_by=User.objects.get(pk=self.secretariat.pk),
                )
            except Exception as exc:  # noqa: BLE001 - reportado no teste
                errors.append(exc)
            finally:
                close_old_connections()

        threads = [
            Thread(target=confirm, args=(first.pk,)),
            Thread(target=confirm, args=(second.pk,)),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=60)

        self.assertEqual(errors, [])
        self.fee.refresh_from_db()
        self.assertEqual(self.fee.paid_amount, self.fee.amount)
        settled = self.fee.payment_instruments.filter(
            state__in=PaymentInstrument.SETTLED_STATES
        )
        review = self.fee.payment_instruments.filter(
            state=PaymentInstrument.State.REQUIRES_REVIEW
        )
        self.assertEqual(settled.count(), 1)
        self.assertEqual(review.count(), 1)
        review_instrument = review.first()
        assert review_instrument is not None
        self.assertTrue(review_instrument.requires_refund)


class SettledLockConstraintTests(TestCase):
    def setUp(self) -> None:
        self.candidate = User.objects.create_user(
            username="ctn-lock-candidate",
            email="ctn-lock-candidate@example.com",
            password="pass",
            tax_id="12345678901",
        )
        self.term = AcademicTerm.objects.create(year=2054, period="first")
        self.application = ApplicationSubmissionService().create_application(
            term=self.term,
            owner=self.candidate,
            modality="consultation",
            researcher_name="Pesquisador Trava",
            contact_email="trava@example.com",
        )
        self.fee = self.application.fee_requirements.get(
            fee_type=FeeRequirement.FeeType.APPLICATION_FEE
        )

    # TST-PAY-CONC-002
    def test_TST_PAY_CONC_002_quitado_sem_lock_e_rejeitado_pelo_banco(
        self,
    ) -> None:
        instrument = PaymentInstrument.objects.create(
            fee_requirement=self.fee,
            method=PaymentInstrument.Method.MANUAL,
            state=PaymentInstrument.State.FAILED,
            amount=self.fee.amount,
        )
        self.assertIsNone(instrument.settled_unique_lock)
        with self.assertRaises(IntegrityError), transaction.atomic():
            PaymentInstrument.objects.filter(pk=instrument.pk).update(
                state=PaymentInstrument.State.PAID
            )
