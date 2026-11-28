"""Cobrança em massa exige seleção válida (P1-1/RN-035)."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from applications.services import ApplicationSubmissionService
from bank_slips.models import BankSlipPaymentInstrument
from notifications.models import NotificationDispatch
from payments.models import FeeRequirement, PaymentInstrument
from terms.models import AcademicTerm
from users.models import User


class OverdueBulkReminderTests(TestCase):
    def setUp(self) -> None:
        self.secretariat = User.objects.create_user(
            username="overdue_secretariat",
            email="overdue_secretariat@example.com",
            password="pass",
            role=User.Role.SECRETARIAT,
        )
        self.candidate = User.objects.create_user(
            username="overdue_candidate",
            email="overdue_candidate@example.com",
            password="pass",
        )
        self.term = AcademicTerm.objects.create(year=2042, period="first")
        self.application = ApplicationSubmissionService().create_application(
            term=self.term,
            owner=self.candidate,
            modality="consultation",
            researcher_name="Pesquisador",
            contact_email="overdue_candidate@example.com",
        )
        fee = self.application.fee_requirements.get(
            fee_type=FeeRequirement.FeeType.APPLICATION_FEE
        )
        instrument = PaymentInstrument.objects.create(
            fee_requirement=fee,
            method=PaymentInstrument.Method.BANK_SLIP,
            state=PaymentInstrument.State.ACTIVE,
            amount=Decimal("140.00"),
        )
        self.slip = BankSlipPaymentInstrument.objects.create(
            payment_instrument=instrument,
            bank_slip_reference="overdue-bulk-1",
            due_date=timezone.localdate() - timedelta(days=2),
            bank_status=BankSlipPaymentInstrument.BankStatus.EMITTED,
            document_amount=Decimal("140.00"),
        )
        self.client.force_login(self.secretariat)

    # TS-PAY-014
    def test_TS_PAY_014_lembrete_sem_selecao_bloqueia(self) -> None:
        response = self.client.post(
            reverse("payments:overdue_remind"), {}, follow=True
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Selecione ao menos um boleto")
        self.assertFalse(
            NotificationDispatch.objects.filter(
                template__code="overdue_payment_reminder"
            ).exists()
        )

    # TS-PAY-014
    def test_TS_PAY_014_lembrete_com_boleto_valido_envia(self) -> None:
        response = self.client.post(
            reverse("payments:overdue_remind"),
            {"slip_ids": [self.slip.pk]},
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "1 cobrança")
        self.assertTrue(
            NotificationDispatch.objects.filter(
                template__code="overdue_payment_reminder"
            ).exists()
        )

    # TS-PAY-014
    def test_TS_PAY_014_boleto_pago_nao_envia(self) -> None:
        self.slip.bank_status = BankSlipPaymentInstrument.BankStatus.PAID
        self.slip.save(update_fields=["bank_status", "updated_at"])
        response = self.client.post(
            reverse("payments:overdue_remind"),
            {"slip_ids": [self.slip.pk]},
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Nenhum boleto válido")
        self.assertFalse(
            NotificationDispatch.objects.filter(
                template__code="overdue_payment_reminder"
            ).exists()
        )
