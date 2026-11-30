"""CTN-024 — tabelas com caption, cabeçalhos com scope e rolagem focável."""

from __future__ import annotations

import re
from pathlib import Path

from django.conf import settings
from django.test import TestCase
from django.urls import reverse

from applications.factories import ApplicationFactory
from users.factories import SecretariatFactory

CAPTION_RE = re.compile(r"<caption[\s>]")
TH_WITHOUT_SCOPE_RE = re.compile(r"<th(?=[\s>])(?![^>]*\bscope=)")
RESPONSIVE_TAG_RE = re.compile(r'<div class="table-responsive"[^>]*>')


def _templates_with_tables() -> list[Path]:
    templates_dir = Path(settings.BASE_DIR) / "templates"
    return [
        path
        for path in sorted(templates_dir.rglob("*.html"))
        if "<table" in path.read_text(encoding="utf-8")
    ]


class TableAccessibilityScenarioTests(TestCase):
    def test_CTN_024_todas_as_tabelas_tem_caption_e_scope_col(self) -> None:
        offenders: list[str] = []
        for path in _templates_with_tables():
            text = path.read_text(encoding="utf-8")
            relative = path.relative_to(settings.BASE_DIR)
            tables = text.count("<table")
            captions = len(CAPTION_RE.findall(text))
            if tables != captions:
                offenders.append(
                    f"{relative}: {tables} tabela(s) para {captions} caption(s)"
                )
            if TH_WITHOUT_SCOPE_RE.search(text):
                offenders.append(f"{relative}: cabeçalho <th> sem atributo scope")
        self.assertEqual(offenders, [])

    def test_CTN_024_conteiner_de_rolagem_e_focavel_e_rotulado(self) -> None:
        offenders: list[str] = []
        for path in _templates_with_tables():
            text = path.read_text(encoding="utf-8")
            relative = path.relative_to(settings.BASE_DIR)
            for tag in RESPONSIVE_TAG_RE.findall(text):
                if (
                    'tabindex="0"' not in tag
                    or 'role="region"' not in tag
                    or "aria-label=" not in tag
                ):
                    offenders.append(f"{relative}: {tag}")
        self.assertEqual(offenders, [])

    def test_CTN_024_css_define_foco_visivel_para_o_conteiner(self) -> None:
        css = (
            Path(settings.BASE_DIR)
            / "apps"
            / "base"
            / "static"
            / "base"
            / "css"
            / "base.css"
        ).read_text(encoding="utf-8")
        self.assertIn(".table-responsive:focus", css)
        self.assertIn(".table-responsive:focus-visible", css)

    def test_CTN_024_listagem_renderizada_tem_rolagem_focavel(self) -> None:
        ApplicationFactory.create()
        secretariat = SecretariatFactory.create()
        self.client.force_login(secretariat)

        response = self.client.get(reverse("applications:list"))
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()

        self.assertIn(
            '<div class="table-responsive" tabindex="0" role="region" '
            'aria-label="Fichas de inscrição">',
            html,
        )
        self.assertIn("<caption", html)
        self.assertIn('scope="col"', html)
