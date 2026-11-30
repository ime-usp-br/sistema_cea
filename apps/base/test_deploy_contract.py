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

    # TST-DEPLOY-010
    def test_TST_DEPLOY_010_imagem_runtime_exclui_docs_e2e_e_testes(self) -> None:
        dockerfile = (BASE_DIR / "docker/Dockerfile").read_text(encoding="utf-8")
        dockerignore = (BASE_DIR / ".dockerignore").read_text(encoding="utf-8")
        test_dockerfile = (BASE_DIR / "docker/Dockerfile.test").read_text(
            encoding="utf-8"
        )
        test_dockerignore = (
            BASE_DIR / "docker/Dockerfile.test.dockerignore"
        ).read_text(encoding="utf-8")
        for pattern in ("docs", "e2e", "**/tests/", "**/test_*.py", "**/factories.py"):
            self.assertIn(pattern, dockerignore)
        self.assertRegex(
            dockerfile,
            r"FROM python:3\.14\.10-slim-bookworm(?:@sha256:[0-9a-f]{64})? AS builder",
        )
        self.assertRegex(
            dockerfile,
            r"FROM python:3\.14\.10-slim-bookworm(?:@sha256:[0-9a-f]{64})? AS runtime",
        )
        self.assertIn("AS test", test_dockerfile)
        # A imagem de testes precisa de docs/ e e2e/: os meta-testes leem
        # docs/TEST_SCENARIOS.md, docs/TEST_INVENTORY.md, o registro de
        # eliminação e fixtures do diretório e2e. Apenas o runtime os exclui.
        self.assertNotIn("docs", test_dockerignore.splitlines())
        self.assertNotIn("e2e", test_dockerignore.splitlines())
        self.assertNotIn("**/tests/", test_dockerignore)
        self.assertNotIn("**/test_*.py", test_dockerignore)

    # TST-DEPLOY-011
    def test_TST_DEPLOY_011_tags_de_imagem_base_estao_pinadas(self) -> None:
        compose_files = sorted(BASE_DIR.glob("docker-compose*.yml"))
        self.assertTrue(compose_files)
        for path in compose_files:
            content = path.read_text(encoding="utf-8")
            self.assertNotIn("redis:7-alpine", content, path.name)
            self.assertNotIn("image: henrygd/beszel-agent\n", content, path.name)
            self.assertNotRegex(content, r"image:\s*[^\s:]+:latest\s*$", path.name)
        root_dockerfile = (BASE_DIR / "docker/Dockerfile").read_text(encoding="utf-8")
        e2e_dockerfile = (BASE_DIR / "e2e/Dockerfile").read_text(encoding="utf-8")
        self.assertNotIn("FROM python:3.14-slim", root_dockerfile)
        self.assertNotIn("FROM python:3.12-slim", e2e_dockerfile)

    # TST-DEPLOY-012
    def test_TST_DEPLOY_012_ci_tem_auditoria_coverage_gate_e_deploy_check(self) -> None:
        workflow = (BASE_DIR / ".github/workflows/ci.yml").read_text(
            encoding="utf-8"
        )
        self.assertIn("pip-audit", workflow)
        self.assertIn("python manage.py check --deploy", workflow)
        self.assertIn("scripts/check_coverage_gate.py", workflow)
        self.assertIn("COVERAGE_CRITICAL_MIN", workflow)
        self.assertIn("COVERAGE_DIFF_BASE", workflow)
        # Actions pinadas por SHA (40 hex) em vez de tags móveis.
        self.assertRegex(
            workflow,
            r"actions/checkout@[0-9a-f]{40}",
        )
        self.assertNotRegex(workflow, r"actions/checkout@v\d")

    # TST-DEPLOY-013
    def test_TST_DEPLOY_013_e2e_roda_em_push_main_sem_socket_no_pr(self) -> None:
        workflow = (BASE_DIR / ".github/workflows/e2e.yml").read_text(
            encoding="utf-8"
        )
        self.assertIn("branches: [\"main\"]", workflow)
        self.assertIn("github.event_name == 'push'", workflow)
        self.assertIn("docker-compose.e2e.host.yml", workflow)
        pr_job = workflow.split("nightly:", 1)[0]
        self.assertNotIn("docker.sock", pr_job)
        requirements = (BASE_DIR / "e2e/requirements.txt").read_text(
            encoding="utf-8"
        )
        for line in requirements.splitlines():
            if line.strip():
                self.assertRegex(line, r"^[a-zA-Z0-9_.-]+==[0-9][^\s]*$")
