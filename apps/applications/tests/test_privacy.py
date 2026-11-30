"""Testes de Privacidade/LGPD e DSAR mediado (RN-040)."""

from __future__ import annotations

import shutil
import tempfile
from decimal import Decimal
from io import StringIO
from typing import Any

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings
from django.urls import reverse

from applications.models import (
    ApplicationEvent,
    ServiceApplication,
    SubjectPseudonym,
)
from applications.privacy import PrivacyError, SubjectAnonymizationService
from applications.services import ApplicationSubmissionService
from files.models import FileAsset
from payments.models import PaymentInstrument, RefundRequest
from payments.services import FeeCalculationService
from terms.models import AcademicTerm
from users.models import User


class PrivacyTests(TestCase):
    def setUp(self) -> None:
        self.media_root = tempfile.mkdtemp()
        self._media_override = override_settings(MEDIA_ROOT=self.media_root)
        self._media_override.enable()
        self.term = AcademicTerm.objects.create(year=2026, period="first")
        self.owner = User.objects.create_user(
            username="titular",
            email="titular@example.com",
            password="pass",
            role=User.Role.CANDIDATE,
            full_name="Titular da Silva",
            tax_id="123.456.789-01",
        )
        self.secretariat = User.objects.create_user(
            username="sec",
            email="sec@example.com",
            password="pass",
            role=User.Role.SECRETARIAT,
        )
        self.admin = User.objects.create_user(
            username="admin",
            email="admin@example.com",
            password="pass",
            role=User.Role.ADMINISTRATOR,
        )

    def tearDown(self) -> None:
        self._media_override.disable()
        shutil.rmtree(self.media_root, ignore_errors=True)

    def _create(self, **overrides) -> ServiceApplication:
        payload: dict[str, Any] = {
            "term": self.term,
            "owner": self.owner,
            "modality": "project",
            "researcher_name": "Titular da Silva",
            "contact_email": "titular@example.com",
            "contact_phone": "(11) 99999-0000",
            "tax_id": "123.456.789-01",
            "refund_account_holder_name": "Titular da Silva",
            "refund_account_holder_tax_id": "123.456.789-01",
            "refund_bank_name": "Banco Teste",
            "refund_branch_number": "0001",
            "refund_bank_account_number": "12345-6",
            "refund_bank_account_type": "checking",
        }
        payload.update(overrides)
        return ApplicationSubmissionService().create_application(**payload)

    def _pay(self, application: ServiceApplication) -> None:
        for fee in application.fee_requirements.all():
            PaymentInstrument.objects.create(
                fee_requirement=fee,
                method=PaymentInstrument.Method.PIX,
                state=PaymentInstrument.State.PAID,
                amount=fee.amount,
            )
        application.payment_state = ServiceApplication.PaymentState.PAID
        application.save(update_fields=["payment_state", "updated_at"])

    def _close(self, application: ServiceApplication) -> None:
        application.lifecycle_status = (
            ServiceApplication.LifecycleStatus.APPROVED_AS_PROJECT
        )
        application.save(update_fields=["lifecycle_status", "updated_at"])

    def test_TS_PRV_001_aviso_de_privacidade_publico_e_links(self) -> None:
        response = self.client.get(reverse("privacy"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Aviso de Privacidade")
        self.assertContains(response, "Centro de Estatística Aplicada")
        self.assertContains(response, "cea@ime.usp.br")
        self.assertContains(response, "Senha Única USP")
        self.assertContains(response, "WSPIX")
        self.assertContains(response, "WS-Boleto")

        index = self.client.get(reverse("index"))
        self.assertContains(index, reverse("privacy"))

        application = self._create()
        self.client.force_login(self.owner)
        form_page = self.client.get(reverse("applications:create"))
        self.assertContains(form_page, reverse("privacy"))
        detail = self.client.get(
            reverse("applications:detail", args=[application.protocol])
        )
        self.assertContains(detail, reverse("privacy"))

    def test_TS_PRV_002_secretaria_corrige_cadastro_com_evento(self) -> None:
        application = self._create()
        self.client.force_login(self.secretariat)
        response = self.client.post(
            reverse("applications:contact_update", args=[application.protocol]),
            {
                "researcher_name": "Titular Corrigido",
                "contact_email": "novo@example.com",
                "contact_phone": "(11) 98888-1111",
                "tax_id": "123.456.789-01",
                "institution_name": "IME-USP",
                "course_name": "Estatística",
                "mentor_name": "Orientador",
                "reason": "Pedido de correção do titular (DSAR).",
            },
        )
        self.assertEqual(response.status_code, 302)
        application.refresh_from_db()
        self.assertEqual(application.researcher_name, "Titular Corrigido")
        self.assertEqual(application.contact_email, "novo@example.com")
        event = ApplicationEvent.objects.get(
            application=application, event_code="privacy.contact_updated"
        )
        self.assertEqual(event.actor, self.secretariat)
        self.assertIsNotNone(event.metadata)
        assert event.metadata is not None
        self.assertIn("contact_email", event.metadata["changed_fields"])
        self.assertEqual(
            event.metadata["reason"], "Pedido de correção do titular (DSAR)."
        )

        self.client.force_login(self.owner)
        forbidden = self.client.post(
            reverse("applications:contact_update", args=[application.protocol]),
            {"researcher_name": "Hack", "reason": "x"},
        )
        self.assertEqual(forbidden.status_code, 403)

    def test_TS_PRV_003_anonimizacao_bloqueada_com_fluxo_ou_pendencia(self) -> None:
        application = self._create()
        with self.assertRaisesMessage(PrivacyError, "fluxo em andamento"):
            SubjectAnonymizationService().anonymize(
                application=application,
                actor=self.admin,
                reason="Pedido LGPD",
                confirm=True,
            )

        self._close(application)
        with self.assertRaisesMessage(PrivacyError, "pendência financeira"):
            SubjectAnonymizationService().anonymize(
                application=application,
                actor=self.admin,
                reason="Pedido LGPD",
                confirm=True,
            )

        self._pay(application)
        RefundRequest.objects.create(
            application=application,
            status=RefundRequest.Status.REQUESTED,
            amount=Decimal("10.00"),
            reason="Devolução em análise",
        )
        with self.assertRaisesMessage(PrivacyError, "devolução pendente"):
            SubjectAnonymizationService().anonymize(
                application=application,
                actor=self.admin,
                reason="Pedido LGPD",
                confirm=True,
            )

        self.client.force_login(self.secretariat)
        forbidden = self.client.post(
            reverse("applications:anonymize", args=[application.protocol]),
            {"reason": "x", "confirm": "on"},
        )
        self.assertEqual(forbidden.status_code, 403)

    def test_TS_PRV_004_anonimizacao_encerrada_limpa_pii_e_preserva_contabilidade(
        self,
    ) -> None:
        application = self._create()
        original_protocol = application.protocol
        FeeCalculationService().create_project_fee(application)
        self._pay(application)
        self._close(application)
        asset = FileAsset.objects.create(
            original_filename="documento-pessoal.pdf",
            storage_key="anexos/documento-pessoal.pdf",
            purpose=FileAsset.Purpose.APPLICATION_ATTACHMENT,
            application=application,
        )
        fee_amounts = list(
            application.fee_requirements.values_list("amount", flat=True)
        )

        self.client.force_login(self.admin)
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(
                reverse("applications:anonymize", args=[application.protocol]),
                {
                    "reason": "Decisão institucional com base legal validada pelo DPO.",
                    "confirm": "on",
                },
            )
        self.assertEqual(response.status_code, 302)
        application.refresh_from_db()
        self.owner.refresh_from_db()
        asset.refresh_from_db()

        self.assertEqual(application.researcher_name, "Titular pseudonimizado")
        self.assertEqual(
            application.contact_email,
            f"pseudonimo-application-{application.pk}@pseudonimizado.invalid",
        )
        self.assertEqual(application.contact_phone, "[pseudonimizado]")
        self.assertEqual(application.tax_id, f"PSDO-{application.pk}")
        self.assertEqual(
            application.refund_account_holder_name, "Titular pseudonimizado"
        )
        self.assertEqual(
            application.refund_account_holder_tax_id, f"PSDO-{application.pk}"
        )
        self.assertEqual(
            application.refund_bank_account_number, "[pseudonimizado]"
        )
        self.assertEqual(application.protocol, original_protocol)
        self.assertTrue(asset.storage_key.startswith("pseudonimizado/"))
        self.assertEqual(
            asset.original_filename, f"arquivo-pseudonimizado-{asset.pk}.txt"
        )
        self.assertNotIn("documento-pessoal", asset.original_filename)

        self.owner.refresh_from_db()
        self.assertEqual(self.owner.tax_id, f"PSDO-{self.owner.pk}")
        self.assertEqual(
            self.owner.email,
            f"pseudonimo-user-{self.owner.pk}@pseudonimizado.invalid",
        )
        self.assertFalse(self.owner.is_active)
        pseudonym = SubjectPseudonym.objects.get(
            subject_hash=SubjectAnonymizationService().subject_hash_for(application)
        )
        self.assertEqual(pseudonym.algorithm, "AES-256-GCM")
        self.assertTrue(pseudonym.key_version)
        self.assertNotIn("titular@example.com", pseudonym.ciphertext)

        self.assertEqual(
            list(application.fee_requirements.values_list("amount", flat=True)),
            fee_amounts,
        )
        self.assertTrue(
            PaymentInstrument.objects.filter(
                fee_requirement__application=application,
                state=PaymentInstrument.State.PAID,
            ).exists()
        )
        self.assertTrue(
            ApplicationEvent.objects.filter(
                application=application, event_code="privacy.data_pseudonymized"
            ).exists()
        )

        from io import BytesIO

        import openpyxl

        from reports.services import ReportService

        report = ReportService().build_financial_report_data(term=self.term)
        self.assertEqual(report[0]["fees"]["application_fee"]["amount"], fee_amounts[0])
        xlsx = ReportService().export_financial_xlsx(term=self.term, user=self.admin)
        workbook = openpyxl.load_workbook(BytesIO(xlsx.content))
        header = [cell.value for cell in workbook.active[1]]
        self.assertIn("Saldo Líquido", header)

    def test_TS_PRV_005_comando_de_anonimizacao_exige_confirmacao(self) -> None:
        application = self._create()
        self._pay(application)
        self._close(application)
        with self.assertRaises(CommandError):
            call_command(
                "anonymize_subject",
                "--protocol",
                application.protocol,
                "--reason",
                "Pedido LGPD",
                "--actor",
                self.admin.username,
            )
        with self.assertRaises(CommandError):
            call_command(
                "anonymize_subject",
                "--protocol",
                application.protocol,
                "--reason",
                "Pedido LGPD",
                "--confirm",
            )
        out = StringIO()
        with self.captureOnCommitCallbacks(execute=True):
            call_command(
                "anonymize_subject",
                "--protocol",
                application.protocol,
                "--reason",
                "Pedido LGPD validado.",
                "--actor",
                self.admin.username,
                "--confirm",
                stdout=out,
            )
        application.refresh_from_db()
        self.assertEqual(application.researcher_name, "Titular pseudonimizado")
        self.assertIn("Pseudonimização concluída", out.getvalue())
