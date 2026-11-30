"""CTN-023 — semântica de formulários, erros associados e nomes acessíveis."""

from __future__ import annotations

import re
from unittest.mock import patch

from django.test import TestCase
from django.urls import reverse

from applications.factories import build_valid_form_payload
from applications.services import ApplicationSubmissionError
from audits.services import DatasetAuditError
from base.errors import public_domain_error
from imports.services import LegacyClaimError
from terms.factories import AcademicTermFactory
from users.factories import SecretariatFactory, UserFactory


class FormAccessibilityScenarioTests(TestCase):
    def test_CTN_023_campo_invalido_associa_erro_e_resumo(self) -> None:
        response = self.client.post(reverse("password_reset"), {"email": ""})
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()

        self.assertIn('id="form-error-summary"', html)
        self.assertIn('role="alert"', html)
        self.assertIn('tabindex="-1"', html)
        self.assertIn("campo(s) para corrigir", html)

        self.assertIn('aria-invalid="true"', html)
        self.assertIn('aria-describedby="id_email_error"', html)
        self.assertIn('id="id_email_error"', html)

    def test_CTN_023_grupo_de_opcoes_usa_fieldset_e_legend(self) -> None:
        AcademicTermFactory.create()
        user = UserFactory.create()
        self.client.force_login(user)

        response = self.client.post(reverse("applications:create"), {})
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()

        self.assertIn("<fieldset", html)
        self.assertIn("<legend>Modalidade do serviço solicitado</legend>", html)
        self.assertIn('aria-describedby="error-modality"', html)
        self.assertIn('id="error-modality"', html)
        self.assertIn('aria-invalid="true"', html)
        # Grupo de checkboxes do catálogo continua com fieldset/legend.
        self.assertIn('<legend class="catalog-group-title">', html)

    def test_CTN_023_filtro_de_semestre_tem_nome_acessivel(self) -> None:
        AcademicTermFactory.create()
        secretariat = SecretariatFactory.create()
        self.client.force_login(secretariat)

        response = self.client.get(reverse("applications:list"))
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()

        self.assertIn('for="filtro-term"', html)
        self.assertIn('id="filtro-term"', html)
        self.assertIn(">Semestre</label>", html)

    def test_CTN_023_mensagem_publica_remove_codigo_normativo(self) -> None:
        exc = ApplicationSubmissionError("Falha interna ao gravar (RN-011).")
        message = public_domain_error(exc)

        self.assertEqual(message, "Falha interna ao gravar.")
        self.assertNotIn("RN-", message)
        self.assertNotIn("str(exc)", message)

    def test_CTN_023_view_nao_renderiza_codigo_interno_do_erro(self) -> None:
        term = AcademicTermFactory.create()
        user = UserFactory.create()
        self.client.force_login(user)
        payload = build_valid_form_payload(
            modality="consultation", term_pk=term.pk
        )

        with patch(
            "applications.views.ApplicationSubmissionService.create_application",
            side_effect=ApplicationSubmissionError(
                "Detalhe interno da operação (RN-011)."
            ),
        ):
            response = self.client.post(reverse("applications:create"), payload)

        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertIn("Detalhe interno da operação.", html)
        self.assertNotIn("RN-011", html)

    def test_CTN_023_audits_nao_renderiza_codigo_normativo(self) -> None:
        secretariat = SecretariatFactory.create()
        self.client.force_login(secretariat)

        with patch(
            "audits.views._service.select_for_audit",
            side_effect=DatasetAuditError(
                "A taxa de inscrição precisa estar paga ou isenta (RN-025)."
            ),
        ):
            response = self.client.post(
                reverse("audits:selection_action"),
                {"application_ids": ["1"]},
                follow=True,
            )

        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertIn(
            "A taxa de inscrição precisa estar paga ou isenta.", html
        )
        self.assertIsNone(re.search(r"[A-Z]{2,5}-\d{3}", html))

    def test_CTN_023_imports_nao_renderiza_codigo_normativo(self) -> None:
        user = UserFactory.create()
        self.client.force_login(user)

        with patch(
            "imports.views._service.request_claim",
            side_effect=LegacyClaimError(
                "Inscrição já movimentada no novo portal; estado atual "
                "preservado (RN-039)."
            ),
        ):
            response = self.client.post(
                reverse("imports:claim_request"),
                {
                    "protocol": "123456789",
                    "contact_email_or_tax_id": "candidato@example.com",
                },
            )

        self.assertEqual(response.status_code, 400)
        html = response.content.decode()
        self.assertIn("estado atual preservado.", html)
        self.assertIsNone(re.search(r"[A-Z]{2,5}-\d{3}", html))
