"""Endpoints de saúde live/ready (P1-1 / SRE)."""

from __future__ import annotations

import tempfile
import uuid

from django.conf import settings
from django.core.cache import cache
from django.db import connection
from django.http import HttpRequest, JsonResponse


def health_live(request: HttpRequest) -> JsonResponse:
    """Processo web vivo; não toca dependências externas."""
    return JsonResponse({"status": "ok"})


def health_ready(request: HttpRequest) -> JsonResponse:
    """Verifica banco, cache Redis e escrita/leitura em ``MEDIA_ROOT``."""
    checks: dict[str, str] = {}
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            cursor.fetchone()
        checks["database"] = "ok"
    except Exception as exc:  # noqa: BLE001 - saúde deve responder, não explodir
        checks["database"] = f"error: {exc.__class__.__name__}"

    try:
        key = f"health:{uuid.uuid4().hex}"
        cache.set(key, "1", timeout=10)
        checks["cache"] = "ok" if cache.get(key) == "1" else "error: read_mismatch"
        cache.delete(key)
    except Exception as exc:  # noqa: BLE001
        checks["cache"] = f"error: {exc.__class__.__name__}"

    try:
        with tempfile.NamedTemporaryFile(
            mode="w", dir=settings.MEDIA_ROOT, prefix=".health-", delete=True
        ) as handle:
            handle.write("ok")
            handle.flush()
        checks["media"] = "ok"
    except Exception as exc:  # noqa: BLE001
        checks["media"] = f"error: {exc.__class__.__name__}"

    healthy = all(value == "ok" for value in checks.values())
    return JsonResponse(
        {"status": "ok" if healthy else "degraded", "checks": checks},
        status=200 if healthy else 503,
    )
