"""Negativos de segurança P0-2: IDOR, CSRF, auth local e comandos DEV.

Os cenários aqui cobrem as bordas pedidas pela Etapa P0-2 e complementam os
testes de fluxo positivos já existentes.
"""

from __future__ import annotations

from decimal import Decimal

from django.core.management import CommandError, call_command
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from applications.models import ApplicationAttachment
from applications.services import ApplicationSubmissionService
from bank_slips.models import BankSlipPaymentInstrument
from files.models import FileAsset
from payments.models import FeeRequirement, PaymentInstrument
from pix.models import PixPaymentInstrument
from terms.models import AcademicTerm
from users.backends import EmailVerifiedModelBackend
from users.models import User


class PaymentDownloadIdorTests(TestCase):
    def setUp(self) -> None:
        self.owner = User.objects.create_user(
            username="dono",
            email="dono@example.com",
            password="pass",
            is_email_verified=True,
        )
        self.other = User.objects.create_user(
            username="outro",
            email="outro@example.com",
            password="pass",
            is_email_verified=True,
        )
        self.teacher = User.objects.create_user(
            username="docente-idor",
            email="docente-idor@example.com",
            password="pass",
            role=User.Role.TEACHER,
        )
        self.term = AcademicTerm.objects.create(year=2031, period="first")
        self.application = ApplicationSubmissionService().create_application(
            term=self.term,
            owner=self.owner,
            modality="consultation",
            researcher_name="Titular",
            contact_email=self.owner.email,
        )
        self.fee = self.application.fee_requirements.get(
            fee_type=FeeRequirement.FeeType.APPLICATION_FEE
        )
        self.instrument = PaymentInstrument.objects.create(
            fee_requirement=self.fee,
            method=PaymentInstrument.Method.PIX,
            state=PaymentInstrument.State.ACTIVE,
            amount=Decimal("80.00"),
        )
        self.slip = BankSlipPaymentInstrument.objects.create(
            payment_instrument=PaymentInstrument.objects.create(
                fee_requirement=self.fee,
                method=PaymentInstrument.Method.BANK_SLIP,
                state=PaymentInstrument.State.ACTIVE,
                amount=Decimal("80.00"),
            ),
            bank_slip_reference="IDOR-SLIP-1",
        )
        self.pix = PixPaymentInstrument.objects.create(
            payment_instrument=self.instrument,
            pix_reference="IDOR-PIX-1",
            qr_code_payload="000201",
        )
        self.asset = FileAsset.objects.create(
            original_filename="anexo.pdf",
            storage_key="idor/anexo.pdf",
            content_type="application/pdf",
            purpose=FileAsset.Purpose.APPLICATION_ATTACHMENT,
            application=self.application,
        )
        self.attachment = ApplicationAttachment.objects.create(
            application=self.application, file_asset=self.asset
        )

    # TST-SEC-101
    def test_TST_SEC_101_candidato_nao_baixa_boleto_de_terceiro(self) -> None:
        self.client.force_login(self.other)
        response = self.client.get(
            reverse("bank_slips:download_pdf", args=[self.slip.pk])
        )
        self.assertEqual(response.status_code, 403)

    # TST-SEC-102
    def test_TST_SEC_102_candidato_nao_baixa_qrcode_de_terceiro(self) -> None:
        self.client.force_login(self.other)
        response = self.client.get(
            reverse("pix:qrcode_image", args=[self.pix.pk])
        )
        self.assertEqual(response.status_code, 403)

    # TST-SEC-103
    def test_TST_SEC_103_candidato_nao_baixa_anexo_de_terceiro(self) -> None:
        self.client.force_login(self.other)
        response = self.client.get(
            reverse("documents:application_attachment_download", args=[self.attachment.pk])
        )
        self.assertEqual(response.status_code, 403)

    # TST-SEC-104
    def test_TST_SEC_104_docente_nao_baixa_comprovante(self) -> None:
        self.client.force_login(self.teacher)
        response = self.client.get(
            reverse("documents:payment_receipt_pdf", args=[self.instrument.pk])
        )
        self.assertEqual(response.status_code, 403)


class CsrfAndMethodTests(TestCase):
    def setUp(self) -> None:
        self.staff = User.objects.create_user(
            username="sec-csrf",
            email="sec-csrf@example.com",
            password="pass",
            role=User.Role.SECRETARIAT,
        )

    # TST-SEC-105
    # Cobre: TS-SEC-010
    def test_TST_SEC_105_reembolso_exige_post_com_csrf(self) -> None:
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.staff)
        url = reverse("payments:refund_action", args=[999, "approve"])
        self.assertEqual(client.get(url).status_code, 405)
        self.assertEqual(client.post(url).status_code, 403)


class LocalLoginRestrictionTests(TestCase):
    def setUp(self) -> None:
        self.teacher = User.objects.create_user(
            username="prof-local",
            email="prof-local@example.com",
            password="senha-forte-123",
            role=User.Role.TEACHER,
            is_email_verified=True,
        )

    # TST-AUTH-101
    @override_settings(APP_ENV="homolog")
    def test_TST_AUTH_101_login_local_de_docente_negado_em_homolog(self) -> None:
        backend = EmailVerifiedModelBackend()
        user = backend.authenticate(
            None, username=self.teacher.username, password="senha-forte-123"
        )
        self.assertIsNone(user)

    # TST-AUTH-102
    def test_TST_AUTH_102_login_local_de_candidato_em_dev_permitido(self) -> None:
        candidate = User.objects.create_user(
            username="cand-local",
            email="cand-local@example.com",
            password="senha-forte-123",
            is_email_verified=True,
        )
        backend = EmailVerifiedModelBackend()
        user = backend.authenticate(
            None, username=candidate.username, password="senha-forte-123"
        )
        self.assertEqual(user, candidate)


class DevCommandGuardTests(TestCase):
    # TST-SEC-106
    @override_settings(APP_ENV="prod")
    # Cobre: TS-SEC-011
    def test_TST_SEC_106_comandos_dev_bloqueados_em_prod(self) -> None:
        for command in (
            "seed_demo",
            "seed_e2e",
            "simulate_journey",
            "inspect_application",
            "e2e_cleanup",
        ):
            with self.subTest(command=command), self.assertRaises(CommandError):
                call_command(command)
