"""Testes de logs estruturados (TS-NFR-003)."""

from __future__ import annotations

import json
import logging
import os
from tempfile import TemporaryDirectory
from typing import Any, cast

from core.logging import JsonFormatter, MultiProcessRotatingFileHandler
from django.conf import settings
from django.test import SimpleTestCase


class StructuredLoggingTests(SimpleTestCase):
    def test_TS_NFR_003_formatter_emite_json_com_contexto(self) -> None:
        record = logging.LogRecord(
            name="applications.services",
            level=logging.ERROR,
            pathname=__file__,
            lineno=1,
            msg="Falha ao processar",
            args=(),
            exc_info=None,
        )
        record.application_id = 42
        record.protocol = "123456789"
        payload = cast(dict[str, Any], json.loads(JsonFormatter().format(record)))
        self.assertEqual(payload["level"], "ERROR")
        self.assertEqual(payload["logger"], "applications.services")
        self.assertEqual(payload["message"], "Falha ao processar")
        self.assertEqual(payload["application_id"], 42)
        self.assertEqual(payload["protocol"], "123456789")
        self.assertIn("timestamp", payload)

    def test_TS_NFR_003_logging_configurado_com_formatter_json(self) -> None:
        logging_config = cast(dict[str, Any], settings.LOGGING)
        self.assertEqual(
            logging_config["formatters"]["json"]["()"],
            "core.logging.JsonFormatter",
        )
        self.assertEqual(
            logging_config["handlers"]["console"]["formatter"], "json"
        )

    def test_TST_LOG_001_rotacao_de_arquivo_multiprocesso(self) -> None:
        """TST-LOG-001: handler de arquivo rotaciona com limite de tamanho."""
        with TemporaryDirectory() as tmp:
            log_path = os.path.join(tmp, "app.log")
            handler = MultiProcessRotatingFileHandler(
                log_path, maxBytes=1024, backupCount=2, delay=True
            )
            handler.setFormatter(JsonFormatter())
            logger = logging.getLogger("tst.log.rotation")
            logger.setLevel(logging.INFO)
            logger.addHandler(handler)
            logger.propagate = False
            try:
                for index in range(100):
                    logger.info("linha %s", index)
            finally:
                logger.removeHandler(handler)
                handler.close()

            self.assertTrue(os.path.exists(log_path))
            self.assertTrue(os.path.exists(f"{log_path}.lock"))
            self.assertTrue(os.path.exists(f"{log_path}.1"))
            for name in os.listdir(tmp):
                self.assertLessEqual(os.path.getsize(os.path.join(tmp, name)), 2048)

    def test_TS_INT_006_segredos_nao_aparecem_em_logs(self) -> None:
        record = logging.LogRecord(
            name="payments.services",
            level=logging.ERROR,
            pathname=__file__,
            lineno=1,
            msg=(
                "falha password=segredo123 token: abc456 "
                "authorization=Bearer xyz X-Password: senha-forte"
            ),
            args=(),
            exc_info=None,
        )
        record.password = "segredo-campo"
        record.token = "token-campo"
        payload = cast(dict[str, Any], json.loads(JsonFormatter().format(record)))
        text = str(payload)
        for secret in (
            "segredo123",
            "abc456",
            "Bearer xyz",
            "senha-forte",
            "segredo-campo",
            "token-campo",
        ):
            self.assertNotIn(secret, text)
        self.assertIn("***", text)
