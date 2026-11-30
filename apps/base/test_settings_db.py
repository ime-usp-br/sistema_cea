"""Guardas de boot do banco de dados (P0-1 / MariaDB 10.5.21).

Garante que homologação/produção e a suíte de testes nunca caiam
silenciosamente em SQLite nem usem PostgreSQL. Os cenários de boot são
validados em subprocesso para reexecutar ``core.settings`` do zero.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

BASE_DIR = Path(settings.BASE_DIR)

# Variáveis que interferem na escolha do banco e devem ser neutralizadas
# antes de montar o ambiente do subprocesso.
_STRIP_PREFIXES = (
    "DB_",
    "DATABASE_URL",
    "PYTEST",
)
_STRIP_KEYS = {"APP_ENV", "DJANGO_ENV", "DEBUG", "SECRET_KEY", "ALLOWED_HOSTS"}

_BASE_ENV = {
    "SECRET_KEY": "settings-boot-test-secret",
    "DEBUG": "False",
    "ALLOWED_HOSTS": "*",
    "APP_ENV": "dev",
    "DJANGO_ENV": "development",
    "DATABASE_URL": "",
    "DB_HOST": "",
    "DB_CONNECTION": "mysql",
}

# Custódia de chave exigida pelo gate de boot em homolog/prod (RGN-015).
_PSEUDONYM_ENV = {
    "PSEUDONYMIZATION_KEYS": '{"1": "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA="}',
    "PSEUDONYMIZATION_ACTIVE_VERSION": "1",
}

_DEPLOY_ENV = {
    "APP_ENV": "homolog",
    "DJANGO_ENV": "production",
    "DEBUG": "False",
    "SECRET_KEY": "chave-de-deploy-suficientemente-longa-1234567890",
    "ALLOWED_HOSTS": "cea.sistemas.ime.usp.br",
    "DB_HOST": "db.example.org",
    "DB_CONNECTION": "mysql",
    "DB_NAME": "cea",
    "DB_USER": "cea",
    "DB_PASSWORD": "cea",
    "PIX_WEBHOOK_TOKEN": "token-webhook-producao-1234567890",
    "PIX_BASE_URL": "https://uspdigital.usp.br/wspix/api",
    "BANK_SLIP_WSDL_URL": "https://uspdigital.usp.br/wsboleto/wsdl/boleto.wsdl",
    "MAIL_DRIVER": "smtp",
    "ALLOW_PAYMENT_SIMULATION": "False",
    **_PSEUDONYM_ENV,
}


def _run_settings(extra_env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    env = {
        key: value
        for key, value in os.environ.items()
        if key not in _STRIP_KEYS and not key.startswith(_STRIP_PREFIXES)
    }
    env.update(_BASE_ENV)
    env.update(extra_env)
    return subprocess.run(
        [sys.executable, "-c", "import core.settings"],
        cwd=str(BASE_DIR),
        env=env,
        capture_output=True,
        text=True,
    )


class DatabaseSettingsBootTests(SimpleTestCase):
    # TST-DB-001
    def test_TST_DB_001_prod_sem_banco_nao_cai_em_sqlite(self) -> None:
        result = _run_settings({"APP_ENV": "prod", "DJANGO_ENV": "production"})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("ImproperlyConfigured", result.stderr)
        self.assertIn("SQLite", result.stderr)

    # TST-DB-002
    def test_TST_DB_002_prod_com_postgres_falha_no_boot(self) -> None:
        result = _run_settings(
            {
                "APP_ENV": "prod",
                "DJANGO_ENV": "production",
                "DB_HOST": "db.example.org",
                "DB_CONNECTION": "postgres",
                "DB_NAME": "cea",
                "DB_USER": "cea",
                "DB_PASSWORD": "cea",
            }
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("ImproperlyConfigured", result.stderr)
        self.assertIn("PostgreSQL", result.stderr)

    # TST-DB-003
    def test_TST_DB_003_homolog_com_postgres_falha_no_boot(self) -> None:
        result = _run_settings(
            {
                "APP_ENV": "homolog",
                "DJANGO_ENV": "production",
                "DATABASE_URL": "postgres://cea:cea@db.example.org:5432/cea",
            }
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("ImproperlyConfigured", result.stderr)

    # TST-DB-004
    def test_TST_DB_004_prod_com_mariadb_inicia(self) -> None:
        result = _run_settings(
            {
                "APP_ENV": "prod",
                "DJANGO_ENV": "production",
                "DEBUG": "False",
                "SECRET_KEY": "chave-de-producao-suficientemente-longa-1234567890",
                "ALLOWED_HOSTS": "cea.example.org",
                "DB_HOST": "db.example.org",
                "DB_CONNECTION": "mysql",
                "DB_NAME": "cea",
                "DB_USER": "cea",
                "DB_PASSWORD": "cea",
                "PIX_WEBHOOK_TOKEN": "token-webhook-producao-1234567890",
                "PIX_BASE_URL": "https://uspdigital.usp.br/wspix/api",
                "BANK_SLIP_WSDL_URL": "https://uspdigital.usp.br/wsboleto/wsdl/boleto.wsdl",
                "MAIL_DRIVER": "smtp",
                **_PSEUDONYM_ENV,
            }
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    # TST-DB-005
    def test_TST_DB_005_pytest_sem_banco_falha(self) -> None:
        result = _run_settings({"PYTEST_CURRENT_TEST": "imports"})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("ImproperlyConfigured", result.stderr)

    # TST-DB-006
    def test_TST_DB_006_dev_pode_usar_sqlite(self) -> None:
        result = _run_settings({})
        self.assertEqual(result.returncode, 0, result.stderr)

    # TST-DB-007
    def test_TST_DB_007_mariadb_recebe_options_canonicas(self) -> None:
        options = settings.DATABASES["default"].get("OPTIONS", {})
        self.assertEqual(options.get("charset"), "utf8mb4")
        self.assertIn("STRICT_TRANS_TABLES", options.get("init_command", ""))
        self.assertEqual(settings.DATABASES["default"]["CONN_MAX_AGE"], 60)
        self.assertTrue(settings.DATABASES["default"]["CONN_HEALTH_CHECKS"])


class DeployParitySettingsBootTests(SimpleTestCase):
    """Paridade homolog/prod e flag explícita de simulação (P1-4)."""

    # Cobre: TS-SEC-012
    # TST-DEPLOY-001
    def test_TST_DEPLOY_001_homolog_com_debug_true_falha_no_boot(self) -> None:
        result = _run_settings({**_DEPLOY_ENV, "DEBUG": "True"})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("ImproperlyConfigured", result.stderr)
        self.assertIn("DEBUG", result.stderr)

    # TST-DEPLOY-002
    def test_TST_DEPLOY_002_prod_com_simulacao_de_pagamento_falha_no_boot(
        self,
    ) -> None:
        result = _run_settings(
            {
                **_DEPLOY_ENV,
                "APP_ENV": "prod",
                "ALLOW_PAYMENT_SIMULATION": "True",
            }
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("ImproperlyConfigured", result.stderr)
        self.assertIn("ALLOW_PAYMENT_SIMULATION", result.stderr)

    # TST-DEPLOY-003
    def test_TST_DEPLOY_003_homolog_com_debug_false_permite_simulacao(
        self,
    ) -> None:
        result = _run_settings(
            {
                **_DEPLOY_ENV,
                "APP_ENV": "homolog",
                "DEBUG": "False",
                "ALLOW_PAYMENT_SIMULATION": "True",
            }
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    # TST-DEPLOY-004
    def test_TST_DEPLOY_004_ip_invalido_no_webhook_falha_no_boot(self) -> None:
        result = _run_settings(
            {
                **_DEPLOY_ENV,
                "APP_ENV": "dev",
                "DJANGO_ENV": "development",
                "PIX_WEBHOOK_ALLOWED_IPS": "203.0.113.10,nao-e-ip",
            }
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("ImproperlyConfigured", result.stderr)
        self.assertIn("PIX_WEBHOOK_ALLOWED_IPS", result.stderr)


@unittest.skipUnless(shutil.which("mysqldump"), "mariadb-client ausente")
class BackupRestoreScriptTests(SimpleTestCase):
    # TST-DB-008
    def test_TST_DB_008_backup_e_restore_contra_mariadb(self) -> None:
        db = settings.DATABASES["default"]
        if db.get("ENGINE") != "django.db.backends.mysql":
            self.skipTest("script de backup/restore exige MariaDB")

        env = {
            key: value
            for key, value in os.environ.items()
            if not key.startswith(("DB_", "DATABASE_URL"))
        }
        with tempfile.TemporaryDirectory() as backup_dir:
            env.update(
                {
                    "DB_CONNECTION": "mysql",
                    "DB_HOST": db["HOST"],
                    "DB_PORT": str(db["PORT"]),
                    "DB_NAME": db["NAME"],
                    "DB_USER": db["USER"],
                    "DB_PASSWORD": db["PASSWORD"] or "",
                    "DB_ALLOW_LOCAL_HOST": "true",
                    "APP_ENV": "test",
                    "PROJECT_NAME": "cea-test",
                    "BACKUP_DIR": backup_dir,
                    "BACKUP_RETENTION_DAYS": "0",
                }
            )
            backup = subprocess.run(
                ["bash", "scripts/backup-db.sh"],
                cwd=str(BASE_DIR),
                env=env,
                capture_output=True,
                text=True,
            )
            self.assertEqual(backup.returncode, 0, backup.stderr)
            dumps = sorted(Path(backup_dir).glob("*.sql.gz"))
            self.assertEqual(len(dumps), 1, backup.stdout)
            self.assertGreater(dumps[0].stat().st_size, 0)
            self.assertTrue(Path(f"{dumps[0]}.sha256").exists())

            restore = subprocess.run(
                ["bash", "scripts/restore-db.sh", str(dumps[0])],
                cwd=str(BASE_DIR),
                env={**env, "RESTORE_CONFIRM": "yes"},
                capture_output=True,
                text=True,
            )
            self.assertEqual(restore.returncode, 0, restore.stderr)
