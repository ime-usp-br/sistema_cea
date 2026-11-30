"""Testes de WCAG 2.1/2.2 AA, higiene pt-BR e páginas de erro (P2-1)."""

from __future__ import annotations

from pathlib import Path

from django.conf import settings
from django.test import RequestFactory, TestCase, override_settings
from django.urls import reverse
from django.views.defaults import server_error

from applications.factories import ApplicationFactory, build_valid_form_payload
from applications.models import ServiceApplication
from applications.validators import validate_person_name
from terms.factories import AcademicTermFactory
from users.factories import SecretariatFactory, UserFactory


def _static(relative: str) -> str:
    return (Path(settings.BASE_DIR) / "apps" / "base" / "static" / relative).read_text(
        encoding="utf-8"
    )


class WcagUiTests(TestCase):
    # Cobre: TS-NFR-001
    def test_TS_NFR_001_skip_link_primeiro_focavel_e_sem_fontes_externas(self) -> None:
        response = self.client.get(reverse("index"))
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()

        body = html.split("<body", 1)[1]
        self.assertLess(
            body.index('<a class="skip-link"'),
            body.index("<header"),
            "O skip link deve ser o primeiro elemento focável do body.",
        )
        self.assertNotIn("fonts.googleapis.com", html)
        self.assertNotIn("fonts.gstatic.com", html)
        self.assertNotIn("Python USP Starter Kit", html)

    # Cobre: TS-NFR-001
    def test_TS_NFR_001_base_tem_messages_aria_live_e_fontes_locais(self) -> None:
        base = (
            Path(settings.BASE_DIR) / "templates" / "base" / "base.html"
        ).read_text(encoding="utf-8")
        self.assertIn('role="status"', base)
        self.assertIn('aria-live="polite"', base)

        css = _static("base/css/base.css")
        self.assertIn("@font-face", css)
        self.assertIn("figtree-latin.woff2", css)
        self.assertNotIn("fonts.googleapis.com", css)
        self.assertNotIn("fonts.gstatic.com", css)
        # Tokens de contraste e classes utilitárias exigidas pela etapa.
        self.assertIn(".btn-success", css)
        self.assertIn(".btn-outline-success", css)
        self.assertIn(".btn-outline-info", css)
        self.assertIn(".text-muted", css)
        self.assertIn("#content-main:focus", css)
        self.assertIn("min-width: 24px", css)

    # Cobre: TS-NFR-001
    def test_TS_NFR_001_login_tem_h1(self) -> None:
        response = self.client.get(reverse("login"))
        html = response.content.decode()
        self.assertIn("<h1", html)
        self.assertIn("Entrar no Sistema", html)
        self.assertNotIn("Python USP Starter Kit", html)

    # Cobre: TS-NFR-001
    def test_TS_NFR_001_catalogo_usa_legend_e_rotulo_outro(self) -> None:
        term = AcademicTermFactory.create()
        user = UserFactory.create()
        self.client.force_login(user)

        response = self.client.get(reverse("applications:create"))
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertIn('<legend class="catalog-group-title">', html)
        self.assertIn('for="id_catalog_other_text_institutional_tie"', html)
        self.assertIn('id="id_catalog_other_text_institutional_tie"', html)
        self.assertIn('for="id_catalog_other_text_funding_agency"', html)
        self.assertIn('id="id_catalog_other_text_funding_agency"', html)
        self.assertIn("data-requires-tax-id", html)
        self.assertIn('name="is_foreigner_without_cpf"', html)
        self.assertIn(f'value="{term.pk}"', html)

    # Cobre: TS-NFR-001
    def test_TS_NFR_001_erro_servidor_marca_aria_e_resumo(self) -> None:
        AcademicTermFactory.create()
        user = UserFactory.create()
        self.client.force_login(user)

        response = self.client.post(reverse("applications:create"), {})
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertIn('aria-invalid="true"', html)
        self.assertIn('aria-describedby="error-', html)
        self.assertIn('id="form-error-summary"', html)
        self.assertIn('tabindex="-1"', html)
        self.assertIn("campo(s) para corrigir", html)

    # Cobre: TS-NFR-001
    @override_settings(DEBUG=False)
    def test_TS_NFR_001_paginas_404_403_500_sao_html_proprio(self) -> None:
        not_found = self.client.get("/rota-que-nao-existe/")
        self.assertEqual(not_found.status_code, 404)
        self.assertIn("text/html", not_found.headers["Content-Type"])
        self.assertIn("Página não encontrada", not_found.content.decode())

        candidate = UserFactory.create()
        self.client.force_login(candidate)
        forbidden = self.client.get(reverse("applications:list"))
        self.assertEqual(forbidden.status_code, 403)
        self.assertIn("text/html", forbidden.headers["Content-Type"])
        self.assertIn("Acesso negado", forbidden.content.decode())

        response = server_error(RequestFactory().get("/"))
        self.assertEqual(response.status_code, 500)
        self.assertIn("text/html", response.headers["Content-Type"])
        self.assertIn("Erro interno do sistema", response.content.decode())
        self.assertNotIn("Python USP Starter Kit", response.content.decode())

    # Cobre: TS-NFR-001
    def test_TS_NFR_001_acoes_repetidas_tem_aria_label_com_protocolo(self) -> None:
        application = ApplicationFactory.create()
        secretariat = SecretariatFactory.create()
        self.client.force_login(secretariat)

        response = self.client.get(reverse("applications:list"))
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertIn(
            f'aria-label="Visualizar inscrição {application.protocol}"', html
        )
        self.assertIn(f'aria-label="PDF completo da inscrição {application.protocol}"', html)

    # Cobre: TS-VAL-003
    def test_TS_VAL_003_nome_unicode_aceito_no_backend(self) -> None:
        self.assertEqual(
            validate_person_name("Łukasz Żółć", require_full_name=True),
            "Łukasz Żółć",
        )

        term = AcademicTermFactory.create()
        user = UserFactory.create()
        self.client.force_login(user)
        payload = build_valid_form_payload(
            modality="consultation",
            term_pk=term.pk,
            researcher_name="Łukasz Żółć",
        )
        response = self.client.post(reverse("applications:create"), payload)
        self.assertEqual(response.status_code, 302)
        application = ServiceApplication.objects.get()
        self.assertEqual(application.researcher_name, "Łukasz Żółć")
