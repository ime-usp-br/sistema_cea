"""Higiene de configuração, empacotamento e containers (DOS-037 / DTC-008).

O teste lê os arquivos de infraestrutura do repositório sem depender de Docker:
valida pinning de imagens, jobs de scan/SBOM no CI, hardening de runtime,
``STORAGES`` e o ``MEDIA_ROOT`` gravável da stack E2E.

Também cobre a eliminação de PII real do diretório ``tmp/`` (DOS-013 / DTC-002):
verifica a ausência dos artefatos eliminados e a presença das provas de
SHA-256/contagem no registro ``docs/privacidade/REGISTRO_ELIMINACAO.md``.

Por fim, valida a ausência de deriva documental (DOS-036 / DTC-007): os
documentos normativos/operacionais só podem citar apps, comandos, classes,
tabelas, índices, rotas e alvos ``make`` que existem no repositório.
"""

from __future__ import annotations

import importlib.util
import re
import shutil
import tempfile
from pathlib import Path
from types import ModuleType

from django.conf import settings
from django.test import SimpleTestCase

BASE_DIR = Path(settings.BASE_DIR)

FLOATING_TAGS = {
    "latest",
    "stable",
    "edge",
    "main",
    "master",
    "dev",
    "develop",
    "nightly",
    "canary",
    "rolling",
    "current",
}
VERSION_TAG_RE = re.compile(r"^v?\d+(?:\.\d+)*(?:[-_.][A-Za-z0-9]+)*$")

SERVICES_HEADER_RE = re.compile(r"^services:\s*$")
TOP_LEVEL_END_RE = re.compile(r"^(?:networks|volumes|secrets|configs):\s*$")
SERVICE_HEADER_RE = re.compile(r"^  (?P<name>[A-Za-z0-9_.-]+):\s*$")
BUILD_RE = re.compile(r"^    build:\s*$")
IMAGE_RE = re.compile(r"^    image:\s*(?P<value>.+?)\s*$")


def _compose_images(path: Path) -> dict[str, str]:
    """Mapeia serviço -> imagem, ignorando serviços com ``build`` local."""

    images: dict[str, str] = {}
    built: set[str] = set()
    current: str | None = None
    in_services = False

    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.rstrip()
        if SERVICES_HEADER_RE.match(line):
            in_services = True
            continue
        if not in_services:
            continue
        if TOP_LEVEL_END_RE.match(line):
            in_services = False
            continue
        header = SERVICE_HEADER_RE.match(line)
        if header is not None:
            current = header.group("name")
            continue
        if current is None:
            continue
        if BUILD_RE.match(line):
            built.add(current)
            continue
        match = IMAGE_RE.match(line)
        if match is not None:
            images[current] = match.group("value").strip().strip("\"'")

    return {
        service: image
        for service, image in images.items()
        if service not in built
    }


def _image_reference(image: str) -> tuple[str, str]:
    reference = image.split("@", 1)[0]
    name, separator, tag = reference.rpartition(":")
    if not separator or "/" in tag:
        return reference, ""
    return name, tag


class OpsConfigTests(SimpleTestCase):
    # TST-OPS-001
    def test_TST_OPS_001_pinning_hardening_scan_sbom_e_media_e2e(self) -> None:
        root = BASE_DIR
        compose_files = sorted(root.glob("docker-compose*.yml"))
        self.assertTrue(compose_files, "nenhum docker-compose*.yml encontrado")

        redis_or_mariadb: list[str] = []
        for path in compose_files:
            for service, image in _compose_images(path).items():
                if "${" in image:
                    # APP_IMAGE é interpolado e validado pelo deploy (prod-check).
                    continue
                name, tag = _image_reference(image)
                if "@sha256:" in image:
                    pinned = True
                else:
                    pinned = bool(tag) and tag.lower() not in FLOATING_TAGS and bool(
                        VERSION_TAG_RE.match(tag)
                    )
                self.assertTrue(
                    pinned,
                    f"{path.name}:{service} usa imagem não fixada: {image!r}",
                )
                if re.search(r"(?:^|/)redis(?::|$)", name) or re.search(
                    r"(?:^|/)mariadb(?::|$)", name
                ):
                    redis_or_mariadb.append(image)
                    self.assertIn(
                        "@sha256:",
                        image,
                        f"{path.name}:{service} deve fixar {name} por digest",
                    )

        self.assertTrue(
            any("redis" in image for image in redis_or_mariadb),
            "redis deve estar presente e fixado por digest",
        )
        self.assertTrue(
            any("mariadb" in image for image in redis_or_mariadb),
            "mariadb deve estar presente e fixado por digest",
        )

        main_compose = (root / "docker-compose.yml").read_text(encoding="utf-8")
        for required in (
            "pids_limit:",
            "cap_drop:",
            "no-new-privileges:true",
        ):
            self.assertIn(required, main_compose)

        # FIS-002: o limite do cgroup do redis deve exceder o --maxmemory com
        # headroom para o fork/COW do BGSAVE (senão o OOM-killer derruba o
        # broker/cache sob carga).
        mem_limit_match = re.search(
            r"REDIS_MEM_LIMIT:-(\d+)m", main_compose
        )
        maxmemory_match = re.search(
            r'"--maxmemory",\s*"(\d+)mb"', main_compose
        )
        self.assertIsNotNone(mem_limit_match, "REDIS_MEM_LIMIT default ausente")
        self.assertIsNotNone(maxmemory_match, "--maxmemory do redis ausente")
        assert mem_limit_match is not None and maxmemory_match is not None
        redis_mem_limit = int(mem_limit_match.group(1))
        redis_maxmemory = int(maxmemory_match.group(1))
        self.assertGreater(
            redis_mem_limit,
            redis_maxmemory + 64,
            "REDIS_MEM_LIMIT deve exceder --maxmemory + 64mb de headroom "
            f"(limite={redis_mem_limit}mb, maxmemory={redis_maxmemory}mb)",
        )
        self.assertRegex(main_compose, r"cap_drop:\s*\n\s*- ALL")
        self.assertGreaterEqual(
            main_compose.count("<<: *app-runtime"),
            3,
            "web, worker e beat devem herdar o hardening via âncora",
        )

        settings_source = (root / "core/settings.py").read_text(encoding="utf-8")
        self.assertIn("STORAGES", settings_source)
        self.assertNotRegex(settings_source, r"(?m)^\s*STATICFILES_STORAGE\s*=")
        self.assertIn(
            "whitenoise.storage.CompressedManifestStaticFilesStorage",
            settings_source,
        )
        self.assertIn("default", settings.STORAGES)
        self.assertIn("staticfiles", settings.STORAGES)

        e2e_compose = (root / "docker-compose.e2e.yml").read_text(encoding="utf-8")
        self.assertIn("MEDIA_ROOT: /tmp/cea-e2e-media", e2e_compose)
        self.assertRegex(
            e2e_compose,
            r"tmpfs:\s*\n\s*- /tmp/cea-e2e-media",
            "o MEDIA_ROOT do E2E deve ter tmpfs gravável",
        )

        workflow = (root / ".github/workflows/ci.yml").read_text(encoding="utf-8")
        self.assertIn("image-scan:", workflow)
        self.assertIn("sbom:", workflow)
        self.assertIn("trivy image", workflow)
        self.assertIn("syft", workflow)
        self.assertIn("cyclonedx", workflow)

        # FIS-001/FIS-003: o SBOM gerado deve ser retido como artefato do job,
        # com a action pinada por SHA completa, em vez de apenas ter o hash
        # impresso e o arquivo descartado ao fim do runner.
        sbom_job = workflow.split("sbom:", 1)[1]
        self.assertRegex(
            sbom_job,
            r"uses:\s*actions/upload-artifact@[0-9a-f]{40}\b",
            "o job sbom deve publicar o SBOM com actions/upload-artifact pinada por SHA",
        )
        self.assertIn("path: sbom.cdx.json", sbom_job)
        self.assertIn("retention-days:", sbom_job)


REGISTRY_PATH = Path("docs/privacidade/REGISTRO_ELIMINACAO.md")

REMOVED_PII_PATHS = (
    "tmp/legacy_converted.json",
    "tmp/cea_20260925_1000.sql",
    "tmp/ficha-real-teste.pdf",
    "tmp/legacy_failed.json",
    "tmp/import_output.txt",
    "tmp/full_import_output.txt",
    "tmp/import_test_migrate.txt",
    "tmp/import_test_output.txt",
    "tmp/resend_pdf_attachments.py",
    "tmp/send_all_emails_test.py",
    "tmp/email_alinhamentos_cea.md",
    "tmp/939310966.pdf",
    "tmp/939310966 (1).pdf",
    "tmp/ficha-gerada.pdf",
    "tmp/resumo-gerado.pdf",
)

LOCAL_COPY_PATHS = (
    "/home/ayrtondouglas/cea_20260925_1000.sql",
    "/home/ayrtondouglas/ime/dev/inscricoes-cea/tmp/cea_20260925_1000.sql",
    "/home/ayrtondouglas/Downloads/old1/939310966.pdf",
    "/home/ayrtondouglas/Downloads/old1/939310966 (1).pdf",
    "/home/ayrtondouglas/Downloads/old1/ficha-939310966.pdf",
    "/home/ayrtondouglas/Downloads/old1/ficha-939310966 (1).pdf",
    "/home/ayrtondouglas/Downloads/old1/resumo-939310966.pdf",
    "/home/ayrtondouglas/Downloads/old1/resumo-939310966 (1).pdf",
)

REGISTRY_ROW_RE = re.compile(
    r"^\|\s*\d+\s*\|\s*`(?P<path>[^`]+)`\s*\|\s*`(?P<sha256>[0-9a-f]{64})`\s*\|",
    re.MULTILINE,
)


class PrivacyEliminationTests(SimpleTestCase):
    # TST-PRV-001
    def test_TST_PRV_001_eliminacao_pii_tmp_com_prova_no_registro(self) -> None:
        root = BASE_DIR
        registry_file = root / REGISTRY_PATH
        self.assertTrue(
            registry_file.is_file(),
            f"registro de eliminação ausente: {REGISTRY_PATH}",
        )
        registry = registry_file.read_text(encoding="utf-8")

        rows = {
            match.group("path"): match.group("sha256")
            for match in REGISTRY_ROW_RE.finditer(registry)
        }

        for relative in REMOVED_PII_PATHS:
            self.assertFalse(
                (root / relative).exists(),
                f"{relative} ainda existe: PII não eliminada",
            )
            self.assertIn(
                relative,
                rows,
                f"{relative} sem linha de prova (SHA-256 antes) no registro",
            )
            self.assertRegex(rows[relative], r"^[0-9a-f]{64}$")

        self.assertIn("tmp/resend_pdf_attachments.py", REMOVED_PII_PATHS)
        self.assertIn("tmp/send_all_emails_test.py", REMOVED_PII_PATHS)

        for copy_path in LOCAL_COPY_PATHS:
            self.assertIn(
                copy_path,
                registry,
                f"cópia local {copy_path} não documentada no registro",
            )

        for marker in (
            "shred -u -z -n 3",
            "Cópias e backups locais eliminados",
            "Responsável",
            "SHA-256 antes",
            "SHA-256 depois",
        ):
            self.assertIn(marker, registry)


def _load_docs_drift_module() -> ModuleType:
    script = BASE_DIR / "scripts" / "check_docs_drift.py"
    spec = importlib.util.spec_from_file_location("check_docs_drift", script)
    if spec is None or spec.loader is None:  # pragma: no cover - defensivo
        raise AssertionError(f"não foi possível carregar {script}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class DocumentationDriftTests(SimpleTestCase):
    # TST-DOC-001
    def test_TST_DOC_001_documentos_citam_componentes_existentes(self) -> None:
        module = _load_docs_drift_module()
        errors = module.collect_errors(BASE_DIR)
        self.assertEqual(errors, [], "\n".join(errors))

    # TST-DOC-017
    def test_TST_DOC_017_detector_reporta_referencias_inexistentes(self) -> None:
        module = _load_docs_drift_module()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ("apps", "core", "scripts", "templates", "docker", "e2e"):
                source = BASE_DIR / name
                if source.is_dir():
                    shutil.copytree(
                        source,
                        root / name,
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
                    )
            makefile = BASE_DIR / "Makefile"
            if makefile.is_file():
                shutil.copy2(makefile, root / "Makefile")
            for relative in module.DOCUMENTS:
                source = BASE_DIR / relative
                destination = root / relative
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, destination)

            arch = root / "docs/ARCHITECTURE.md"
            with arch.open("a", encoding="utf-8") as handle:
                handle.write(
                    "\n\n## 99. Estado financeiro agregado (teste)\n\n"
                    "| Estado | Descrição |\n|---|---|\n"
                    "| `estado_fantasma` | inexistente |\n\n"
                    "```sql\n"
                    "CREATE TABLE tabela_fantasma (id BIGINT);\n"
                    "CREATE INDEX idx_fantasma ON tabela_fantasma (id);\n"
                    "```\n\n"
                    "```text\nClasseFantasmaService\n```\n\n"
                    "```text\nGET /rota-fantasma/\n```\n\n"
                    "make alvo-fantasma\n"
                )

            errors = module.collect_errors(root)

        joined = "\n".join(errors)
        self.assertIn("estado 'estado_fantasma' não existe em payment_state", joined)
        self.assertIn("tabela citada não existe: tabela_fantasma", joined)
        self.assertIn("índice citado não existe: idx_fantasma", joined)
        self.assertIn("classe/serviço citado não existe: ClasseFantasmaService", joined)
        self.assertIn("rota citada não existe: /rota-fantasma/", joined)
        self.assertIn("alvo make citado não existe: alvo-fantasma", joined)
