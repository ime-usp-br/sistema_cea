import tempfile
from datetime import date, timedelta
from typing import Any
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from applications.factories import build_valid_form_payload
from applications.models import ServiceApplication
from terms.factories import AcademicTermFactory
from terms.models import AcademicTerm
from users.factories import UserFactory
from users.models import User


@override_settings(MEDIA_ROOT=tempfile.mkdtemp(prefix="cea-appform-media-"))
class ApplicationFormFakerTest(TestCase):
    """Simula o preenchimento literal do formulário de inscrição.

    Usa Client.post com payload 100% válido gerado por Faker. O objetivo é
    provar que uma ficha completa e realista passa pela validação do
    ApplicationForm e gera a inscrição no estado correto.
    """

    def setUp(self) -> None:
        self.term: AcademicTerm = AcademicTermFactory.create()
        self.user: User = UserFactory.create()
        self.client.force_login(self.user)

    def _post(self, payload) -> Any:
        return self.client.post(reverse("applications:create"), payload)

    # TST-APP-001
    def test_payload_completo_cria_projeto(self) -> None:
        payload = build_valid_form_payload(modality="project", term_pk=self.term.pk)
        response = self._post(payload)
        self.assertEqual(response.status_code, 302)
        application = ServiceApplication.objects.get()
        self.assertEqual(application.owner, self.user)
        self.assertEqual(application.modality, ServiceApplication.Modality.PROJECT)
        self.assertEqual(
            application.lifecycle_status,
            ServiceApplication.LifecycleStatus.AWAITING_PAYMENT,
        )
        self.assertTrue(application.dataset_audit_required)
        self.assertTrue(application.catalog_selections.exists())

    # TST-APP-002
    def test_payload_completo_cria_consulta_com_taxa(self) -> None:
        payload = build_valid_form_payload(modality="consultation", term_pk=self.term.pk)
        response = self._post(payload)
        self.assertEqual(response.status_code, 302)
        application = ServiceApplication.objects.get()
        self.assertEqual(application.modality, ServiceApplication.Modality.CONSULTATION)
        self.assertEqual(
            application.lifecycle_status,
            ServiceApplication.LifecycleStatus.AWAITING_PAYMENT,
        )
        self.assertFalse(application.dataset_audit_required)
        self.assertTrue(application.fee_requirements.exists())

    # TST-APP-003
    def test_payload_cpf_invalido_rejeitado(self) -> None:
        payload = build_valid_form_payload(
            modality="consultation",
            term_pk=self.term.pk,
            tax_id="111.111.111-11",
        )
        response = self._post(payload)
        self.assertEqual(response.status_code, 200)
        self.assertIn("tax_id", response.context["form"].errors)
        self.assertEqual(ServiceApplication.objects.count(), 0)

    # TST-APP-004
    def test_payload_campos_obrigatorios_ausentes_rejeitado(self) -> None:
        payload = build_valid_form_payload(
            modality="project",
            term_pk=self.term.pk,
            researcher_name="",
            contact_email="",
        )
        response = self._post(payload)
        self.assertEqual(response.status_code, 200)
        self.assertIn("researcher_name", response.context["form"].errors)
        self.assertIn("contact_email", response.context["form"].errors)
        self.assertEqual(ServiceApplication.objects.count(), 0)

    # TST-APP-005
    def test_payload_catalogo_duplicado_por_secao_rejeitado(self) -> None:
        from applications.models import CatalogOption

        student = CatalogOption.objects.get(category="institutional_tie", code="student")
        other = CatalogOption.objects.get(category="institutional_tie", code="other")
        payload = build_valid_form_payload(
            modality="project",
            term_pk=self.term.pk,
            catalog_options=[str(student.pk), str(other.pk)],
        )
        response = self._post(payload)
        self.assertEqual(response.status_code, 200)
        self.assertIn("catalog_options", response.context["form"].errors)
        self.assertEqual(ServiceApplication.objects.count(), 0)

    # TS-APP-024
    def test_TS_APP_024_bloqueio_inscricao_projeto_fora_do_periodo(self) -> None:
        """Rejeita Projeto quando o termo está fora da janela de submissão (Gap 1)."""
        past_date = timezone.localdate() - timedelta(days=1)
        self.term.submission_start_date = past_date - timedelta(days=30)
        self.term.submission_end_date = past_date
        self.term.save()

        payload = build_valid_form_payload(
            modality="project", term_pk=self.term.pk
        )
        response = self._post(payload)
        self.assertEqual(response.status_code, 200)
        self.assertIn("term", response.context["form"].errors)
        self.assertTrue(
            any(
                "fora do período" in str(err).lower()
                for err in response.context["form"].errors["term"]
            )
        )
        self.assertEqual(ServiceApplication.objects.count(), 0)

    # TS-APP-024 (fronteira) — o período usa a data local do app, não UTC.
    def test_TS_APP_024_abertura_do_periodo_respeita_fuso_do_app(self) -> None:
        self.term.submission_start_date = date(2026, 11, 25)
        self.term.submission_end_date = date(2026, 12, 31)
        self.term.save()

        with patch(
            "applications.views.timezone.localdate",
            return_value=date(2026, 11, 24),
        ):
            before = self.client.get(reverse("applications:create"))
        self.assertFalse(before.context["project_submission_open"])

        with patch(
            "applications.views.timezone.localdate",
            return_value=date(2026, 11, 25),
        ):
            opening_day = self.client.get(reverse("applications:create"))
        self.assertTrue(opening_day.context["project_submission_open"])

    # TS-APP-024 (variação) — Consulta em fluxo contínuo não é bloqueada
    def test_TS_APP_024_consulta_nao_e_bloqueada_fora_do_periodo(self) -> None:
        past_date = timezone.localdate() - timedelta(days=1)
        self.term.submission_start_date = past_date - timedelta(days=30)
        self.term.submission_end_date = past_date
        self.term.save()

        payload = build_valid_form_payload(
            modality="consultation", term_pk=self.term.pk
        )
        response = self._post(payload)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(ServiceApplication.objects.count(), 1)

    # TS-FILE-GAP-001 — Segurança: rejeita extensões/MIME types executáveis.
    def test_TST_APP_006_GAP_001_rejeita_arquivos_com_mime_types_nao_permitidos(self) -> None:
        payload = build_valid_form_payload(
            modality="consultation", term_pk=self.term.pk
        )
        bad_file = SimpleUploadedFile(
            "script.sh",
            b"#!/bin/bash\nrm -rf /",
            content_type="application/x-sh",
        )
        payload["attachments"] = [bad_file]
        response = self._post(payload)
        self.assertEqual(response.status_code, 200)
        self.assertIn("attachments", response.context["form"].errors)
        self.assertIn(
            "tipo de arquivo não permitido",
            str(response.context["form"].errors["attachments"]).lower(),
        )
        self.assertEqual(ServiceApplication.objects.count(), 0)

    def test_TST_APP_007_GAP_001b_rejeita_extensao_perigosa_mesmo_sem_mime(self) -> None:
        payload = build_valid_form_payload(
            modality="consultation", term_pk=self.term.pk
        )
        bad_file = SimpleUploadedFile(
            "malware.exe",
            b"MZ\x90\x00\x03",
            content_type="application/octet-stream",
        )
        payload["attachments"] = [bad_file]
        response = self._post(payload)
        self.assertEqual(response.status_code, 200)
        self.assertIn("attachments", response.context["form"].errors)
        self.assertEqual(ServiceApplication.objects.count(), 0)

    def test_TST_APP_008_GAP_001c_aceita_pdf_valido(self) -> None:
        payload = build_valid_form_payload(
            modality="consultation", term_pk=self.term.pk
        )
        good_file = SimpleUploadedFile(
            "documento.pdf",
            b"%PDF-1.4 conteudo",
            content_type="application/pdf",
        )
        payload["attachments"] = [good_file]
        response = self._post(payload)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(ServiceApplication.objects.count(), 1)

    # TS-APP-009b — soma de MÚLTIPLOS anexos acima do limite de 8 MB
    def test_TS_APP_009b_soma_de_multiplos_anexos_excede_limite(self) -> None:
        """Garante que a soma total de arquivos (e não só um arquivo) não passe de 8MB."""
        payload = build_valid_form_payload(
            modality="consultation", term_pk=self.term.pk
        )
        file1 = SimpleUploadedFile(
            "arq1.pdf",
            b"x" * (int(4.5 * 1024 * 1024)),
            content_type="application/pdf",
        )
        file2 = SimpleUploadedFile(
            "arq2.pdf",
            b"x" * (int(4.5 * 1024 * 1024)),
            content_type="application/pdf",
        )
        payload["attachments"] = [file1, file2]
        response = self._post(payload)
        self.assertEqual(response.status_code, 200)
        self.assertIn("attachments", response.context["form"].errors)
        self.assertIn(
            "excede o limite de 8 MB",
            str(response.context["form"].errors["attachments"]),
        )
        self.assertEqual(ServiceApplication.objects.count(), 0)

    # TS-APP-009c — soma de MÚLTIPLOS anexos dentro do limite é aceita
    def test_TS_APP_009c_soma_de_multiplos_anexos_dentro_do_limite(self) -> None:
        payload = build_valid_form_payload(
            modality="consultation", term_pk=self.term.pk
        )
        file1 = SimpleUploadedFile(
            "arq1.pdf",
            b"x" * (3 * 1024 * 1024),
            content_type="application/pdf",
        )
        file2 = SimpleUploadedFile(
            "arq2.pdf",
            b"x" * (3 * 1024 * 1024),
            content_type="application/pdf",
        )
        payload["attachments"] = [file1, file2]
        response = self._post(payload)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(ServiceApplication.objects.count(), 1)

    # TS-APP-009d — arquivo com EXATAMENTE 8388608 bytes (8MB) deve ser aceito
    def test_TS_APP_009d_anexo_exatamente_no_limite_e_aceito(self) -> None:
        """Boundary test: a validação usa `>` (não `>=`), logo 8MB exatos passam."""
        payload = build_valid_form_payload(
            modality="consultation", term_pk=self.term.pk
        )
        boundary_file = SimpleUploadedFile(
            "limite.pdf",
            b"x" * (8 * 1024 * 1024),
            content_type="application/pdf",
        )
        payload["attachments"] = [boundary_file]
        response = self._post(payload)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(ServiceApplication.objects.count(), 1)

    # TS-APP-GAP-001 — paridade Laravel: instituição é um campo obrigatório
    def test_TST_APP_009_GAP_001_institution_name_e_obrigatorio(self) -> None:
        payload = build_valid_form_payload(
            modality="consultation", term_pk=self.term.pk
        )
        payload["institution_name"] = ""
        response = self._post(payload)
        self.assertEqual(response.status_code, 200)
        self.assertIn("institution_name", response.context["form"].errors)
        self.assertEqual(ServiceApplication.objects.count(), 0)

    # TS-APP-VAL-001 — telefones precisam de DDD + 8/9 dígitos.
    def test_TS_VAL_001_telefone_invalido_rejeitado(self) -> None:
        for phone in (
            "56552",
            "256635454555156445845645454541",
            "11912345",
            "0091234567",
            "11812345678",
        ):
            with self.subTest(phone=phone):
                payload = build_valid_form_payload(
                    modality="consultation",
                    term_pk=self.term.pk,
                    contact_phone=phone,
                    has_whatsapp="",
                )
                response = self._post(payload)
                self.assertEqual(response.status_code, 200)
                self.assertIn("contact_phone", response.context["form"].errors)
                self.assertEqual(ServiceApplication.objects.count(), 0)

    def test_TS_VAL_002_whatsapp_exige_celular(self) -> None:
        payload = build_valid_form_payload(
            modality="consultation",
            term_pk=self.term.pk,
            contact_phone="(11) 3091-6133",
            has_whatsapp="on",
        )
        response = self._post(payload)
        self.assertEqual(response.status_code, 200)
        self.assertIn("contact_phone", response.context["form"].errors)

    def test_TS_VAL_003_nome_com_numero_ou_incompleto_rejeitado(self) -> None:
        for name in ("João 123", "João"):
            with self.subTest(name=name):
                payload = build_valid_form_payload(
                    modality="consultation",
                    term_pk=self.term.pk,
                    researcher_name=name,
                )
                response = self._post(payload)
                self.assertEqual(response.status_code, 200)
                self.assertIn("researcher_name", response.context["form"].errors)

    def test_TS_VAL_004_confirmacao_de_email_obrigatoria(self) -> None:
        payload = build_valid_form_payload(
            modality="consultation", term_pk=self.term.pk
        )
        payload.pop("contact_email_confirmation", None)
        response = self._post(payload)
        self.assertEqual(response.status_code, 200)
        self.assertIn(
            "contact_email_confirmation", response.context["form"].errors
        )

        payload = build_valid_form_payload(
            modality="consultation", term_pk=self.term.pk
        )
        payload["contact_email_confirmation"] = "outro@example.com"
        response = self._post(payload)
        self.assertEqual(response.status_code, 200)
        self.assertIn(
            "contact_email_confirmation", response.context["form"].errors
        )
        self.assertEqual(ServiceApplication.objects.count(), 0)

    def test_TS_VAL_005_agencia_e_conta_somente_numeros(self) -> None:
        payload = build_valid_form_payload(
            modality="consultation",
            term_pk=self.term.pk,
            wants_refund_receipt="true",
            refund_receipt_details="Recibo",
            refund_account_holder_name="Maria da Silva",
            refund_account_holder_tax_id="529.982.247-25",
            refund_bank_name="Banco do Brasil",
            refund_branch_number="abc",
            refund_bank_account_number="#$%",
            refund_bank_account_type="checking",
        )
        response = self._post(payload)
        self.assertEqual(response.status_code, 200)
        self.assertIn("refund_branch_number", response.context["form"].errors)
        self.assertIn("refund_bank_account_number", response.context["form"].errors)
        self.assertEqual(ServiceApplication.objects.count(), 0)

    def test_TS_VAL_006_recibo_e_banco_com_conteudo_invalido(self) -> None:
        payload = build_valid_form_payload(
            modality="consultation",
            term_pk=self.term.pk,
            wants_refund_receipt="true",
            refund_receipt_details="@#$%¨&(.+-/",
            refund_account_holder_name="Maria da Silva",
            refund_account_holder_tax_id="529.982.247-25",
            refund_bank_name="12345",
            refund_branch_number="1234",
            refund_bank_account_number="56789",
            refund_bank_account_type="checking",
        )
        response = self._post(payload)
        self.assertEqual(response.status_code, 200)
        self.assertIn("refund_receipt_details", response.context["form"].errors)
        self.assertIn("refund_bank_name", response.context["form"].errors)

    def test_TS_VAL_007_erro_de_periodo_de_projeto_aparece_na_tela(self) -> None:
        self.term.submission_start_date = timezone.localdate() - timedelta(days=30)
        self.term.submission_end_date = timezone.localdate() - timedelta(days=1)
        self.term.save()

        payload = build_valid_form_payload(
            modality="project", term_pk=self.term.pk
        )
        response = self._post(payload)
        self.assertEqual(response.status_code, 200)
        self.assertIn("term", response.context["form"].errors)
        self.assertContains(response, "fora do período")
        self.assertContains(response, "Inscrições para Projetos indisponíveis")
        self.assertFalse(response.context["project_submission_open"])

    def test_TS_VAL_008_mensagem_de_sucesso_apos_submeter(self) -> None:
        payload = build_valid_form_payload(
            modality="consultation", term_pk=self.term.pk
        )
        response = self._post(payload)
        application = ServiceApplication.objects.get()
        self.assertRedirects(
            response,
            reverse("applications:detail", args=[application.protocol]),
            fetch_redirect_response=False,
        )
        follow = self.client.get(response.url)
        self.assertContains(follow, "Inscrição enviada com sucesso")
        self.assertContains(follow, application.protocol)


class ApplicationUploadSecurityTests(TestCase):
    def setUp(self) -> None:
        self.term = AcademicTerm.objects.create(
            year=2028,
            period="first",
            submission_start_date=date(2020, 1, 1),
            submission_end_date=date(2099, 12, 31),
        )
        self.user = User.objects.create_user(
            username="upload-sec",
            email="upload-sec@example.com",
            password="pass",
        )

    def test_TS_SEC_007_rejeita_html_e_conteudo_executavel(self) -> None:
        self.client.force_login(self.user)
        for name, content, content_type in (
            ("pagina.html", b"<script>alert(1)</script>", "text/html"),
            ("script.js", b"alert(1)", "application/javascript"),
            ("payload.exe", b"MZ\x90\x00", "application/octet-stream"),
        ):
            payload = build_valid_form_payload(
                modality="consultation", term_pk=self.term.pk
            )
            payload["attachments"] = [
                SimpleUploadedFile(name, content, content_type=content_type)
            ]
            response = self.client.post("/inscricoes/nova/", payload)
            self.assertEqual(response.status_code, 200)
            self.assertIn("attachments", response.context["form"].errors)
