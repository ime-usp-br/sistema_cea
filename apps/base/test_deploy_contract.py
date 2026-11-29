"""Contrato estático da entrega imutável (P1-4 / DEC-047..DEC-050).

Valida os arquivos de infraestrutura sem depender de Docker: a stack de deploy
não compila imagem, o beszel-agent vive em overlay parametrizado e o CI publica
a tag por SHA no GHCR com o label de revisão.
"""

from __future__ import annotations

from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

BASE_DIR = Path(settings.BASE_DIR)


class ImmutableDeployContractTests(SimpleTestCase):
    # TST-DEPLOY-005
    def test_TST_DEPLOY_005_stack_principal_nao_tem_build_nem_beszel(self) -> None:
        compose = (BASE_DIR / "docker-compose.yml").read_text(encoding="utf-8")
        self.assertNotRegex(compose, r"(?m)^\s+build:")
        self.assertNotRegex(compose, r"(?m)^\s{2}beszel-agent:")
        self.assertNotIn("ssh-ed25519", compose)
        self.assertNotIn("74dfa7b1-0270-4ac7-a48d-578396648e5f", compose)
        self.assertIn('image: "${APP_IMAGE:?', compose)

    # TST-DEPLOY-006
    def test_TST_DEPLOY_006_overlay_de_monitoramento_parametriza_segredos(
        self,
    ) -> None:
        overlay = (BASE_DIR / "docker-compose.monitoring.yml").read_text(
            encoding="utf-8"
        )
        self.assertIn('KEY: "${BESZEL_KEY:?', overlay)
        self.assertIn('TOKEN: "${BESZEL_TOKEN:?', overlay)
        self.assertIn("beszel-agent", overlay)
        self.assertNotIn("ssh-ed25519", overlay)

    # TST-DEPLOY-007
    def test_TST_DEPLOY_007_build_so_existe_no_overlay_local(self) -> None:
        local = (BASE_DIR / "docker-compose.local.yml").read_text(encoding="utf-8")
        self.assertIn("build:", local)
        self.assertIn("docker/Dockerfile", local)

    # TST-DEPLOY-008
    def test_TST_DEPLOY_008_ci_publica_imagem_imutavel_no_ghcr(self) -> None:
        workflow = (BASE_DIR / ".github/workflows/ci.yml").read_text(
            encoding="utf-8"
        )
        self.assertIn("needs: test", workflow)
        self.assertIn("ghcr.io/ime-usp-br/sistema_cea:", workflow)
        self.assertIn("${{ github.sha }}", workflow)
        self.assertIn("org.opencontainers.image.revision=${{ github.sha }}", workflow)
        self.assertIn("packages: write", workflow)
