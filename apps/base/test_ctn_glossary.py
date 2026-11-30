"""CTN-017 — glossário único de ações destrutivas, pt-BR e WCAG 2.1/2.2 AA."""

from __future__ import annotations

import re
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from applications.factories import ApplicationFactory
from users.factories import SecretariatFactory

GLOSSARY_LABELS = (
    "Cancelar inscrição",
    "Cancelar formalmente",
    "Enviar para a Lixeira",
    "Restaurar",
    "Executar reembolso integral",
)

FORBIDDEN_LABELS = (
    "Excluir",
    "Apagar",
    "Remover",
    "Deletar",
    "Executar",
    "Cancelar",
    "Enviar para Lixeira",
)

DESTRUCTIVE_TEMPLATES = {
    "applications/application_detail.html": {
        "Cancelar inscrição",
        "Cancelar formalmente",
        "Enviar para a Lixeira",
    },
    "applications/application_list.html": {"Enviar para a Lixeira"},
    "applications/application_deleted_list.html": {"Restaurar"},
    "payments/refund_request_list.html": {"Executar reembolso integral"},
    "payments/refund_receipt_form.html": {"Executar reembolso integral"},
}

BUTTON_RE = re.compile(r"<button\b[^>]*>(.*?)</button>", re.IGNORECASE | re.DOTALL)
TAG_RE = re.compile(r"<[^>]+>")


def _read(relative: str) -> str:
    return (Path(settings.BASE_DIR) / relative).read_text(encoding="utf-8")


def _button_labels(markup: str) -> set[str]:
    labels: set[str] = set()
    for raw in BUTTON_RE.findall(markup):
        label = " ".join(TAG_RE.sub(" ", raw).split())
        if label:
            labels.add(label)
    return labels


class DestructiveGlossaryTests(SimpleTestCase):
    def test_CTN_017_glossario_documenta_rotulos_canonicos(self) -> None:
        glossary = _read("docs/GLOSSARIO_INTERFACE.md")
        for label in GLOSSARY_LABELS:
            self.assertIn(label, glossary)
        self.assertIn("pt-BR", glossary)
        for variant in ("Excluir", "Apagar", "Remover", "Deletar"):
            self.assertIn(variant, glossary, "Variante proibida deve estar listada.")

    def test_CTN_017_acessibilidade_declara_wcag_aa_e_pt_br_unico(self) -> None:
        doc = _read("docs/ACESSIBILIDADE.md")
        self.assertIn("WCAG 2.1/2.2 AA", doc)
        self.assertIn("pt-BR único", doc)
        self.assertIn("GLOSSARIO_INTERFACE.md", doc)

    def test_CTN_017_base_declara_idioma_pt_br(self) -> None:
        base = _read("templates/base/base.html")
        self.assertIn('<html lang="pt-br">', base)

    def test_CTN_017_templates_usam_apenas_rotulos_do_glossario(self) -> None:
        for relative, expected in DESTRUCTIVE_TEMPLATES.items():
            with self.subTest(template=relative):
                labels = _button_labels(_read("templates/" + relative))
                for label in expected:
                    self.assertIn(
                        label,
                        labels,
                        f"{relative} deve usar o rótulo canônico '{label}'.",
                    )
                for label in labels:
                    self.assertNotIn(
                        label,
                        FORBIDDEN_LABELS,
                        f"{relative} usa variante proibida '{label}'.",
                    )


class DestructiveGlossaryRenderingTests(TestCase):
    def test_CTN_017_listagem_renderiza_lixeira_canonica(self) -> None:
        ApplicationFactory.create()
        self.client.force_login(SecretariatFactory.create())

        response = self.client.get(reverse("applications:list"))
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertIn("Enviar para a Lixeira", html)
        self.assertIsNone(re.search(r">\s*Excluir\s*</button>", html))

    def test_CTN_017_ficha_renderiza_cancelamento_formal_e_lixeira(self) -> None:
        application = ApplicationFactory.create()
        self.client.force_login(SecretariatFactory.create())

        response = self.client.get(
            reverse("applications:detail", args=[application.protocol])
        )
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertIn("Cancelar formalmente", html)
        self.assertIn("Enviar para a Lixeira", html)
