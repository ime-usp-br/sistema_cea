"""Guardas de ambiente para comandos de desenvolvimento/E2E (P0-2).

Comandos que criam dados fictícios, simulam pagamentos ou inspecionam trilhas
não podem rodar em homologação/produção. A checagem usa ``APP_ENV`` (nunca
``DEBUG``), que é o rótulo de ambiente do deploy.
"""

from __future__ import annotations

from django.conf import settings
from django.core.management.base import CommandError

_ALLOWED_ENVS = frozenset({"dev", "test"})


def require_dev_or_test_env(command_name: str) -> None:
    """Aborta o comando fora de ``APP_ENV=dev|test``."""
    app_env = getattr(settings, "APP_ENV", "dev")
    if app_env not in _ALLOWED_ENVS:
        raise CommandError(
            f"{command_name} só pode rodar em APP_ENV=dev ou test "
            f"(APP_ENV atual: {app_env})."
        )
