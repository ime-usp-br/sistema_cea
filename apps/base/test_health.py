"""Testes de healthchecks e observabilidade (P1-1)."""

from __future__ import annotations

import json
import logging
import tempfile
from unittest.mock import patch

from core.logging import JsonFormatter, mask_personal_data
from django.test import TestCase, override_settings
from django.urls import reverse


# TS-NFR-007
class HealthEndpointTests(TestCase):
    @override_settings(MEDIA_ROOT=tempfile.mkdtemp(prefix="cea-health-"))
    def test_TS_NFR_007_live_e_ready_retornam_200(self) -> None:
        live = self.client.get(reverse("health_live"))
        self.assertEqual(live.status_code, 200)
        self.assertEqual(live.json()["status"], "ok")
        ready = self.client.get(reverse("health_ready"))
        self.assertEqual(ready.status_code, 200)
        payload = ready.json()
        self.assertEqual(payload["checks"]["database"], "ok")
        self.assertEqual(payload["checks"]["cache"], "ok")
        self.assertEqual(payload["checks"]["media"], "ok")

    @override_settings(MEDIA_ROOT=tempfile.mkdtemp(prefix="cea-health-"))
    def test_TS_NFR_008_ready_retorna_503_sem_cache(self) -> None:
        with patch("base.health.cache.set", side_effect=RuntimeError("redis down")):
            response = self.client.get(reverse("health_ready"))
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["status"], "degraded")
        self.assertIn("cache", response.json()["checks"])


# TS-NFR-009
class RequestIDAndMaskingTests(TestCase):
    def test_TS_NFR_009_request_id_header_propagado_e_gerado(self) -> None:
        response = self.client.get(reverse("health_live"), HTTP_X_REQUEST_ID="abc123")
        self.assertEqual(response["X-Request-ID"], "abc123")
        response = self.client.get(reverse("health_live"))
        self.assertTrue(response["X-Request-ID"])

    def test_TS_NFR_010_logs_mascaram_cpf_email_e_incluem_request_id(self) -> None:
        masked = mask_personal_data("Fulano fulano@example.com CPF 123.456.789-00")
        self.assertNotIn("fulano@example.com", masked)
        self.assertNotIn("123.456.789-00", masked)
        self.assertIn("***.***.***-**", masked)

        record = logging.LogRecord(
            name="test",
            level=logging.INFO,
            pathname=__file__,
            lineno=1,
            msg="contato ana@example.com CPF 12345678900",
            args=(),
            exc_info=None,
        )
        record.request_id = "req-1"
        payload = json.loads(JsonFormatter().format(record))
        self.assertEqual(payload["request_id"], "req-1")
        self.assertNotIn("ana@example.com", payload["message"])
        self.assertNotIn("12345678900", payload["message"])
