"""Configuração comum dos testes de unidade/integração."""

from __future__ import annotations

import pytest
from django.conf import settings


@pytest.fixture(autouse=True)
def _disable_rate_limiting() -> None:
    """Evita que contadores de rate limit vazem entre testes de unidade.

    Os testes específicos de D-03 reativam o limitador com
    ``override_settings(RATE_LIMIT_ENABLED=True, ...)``. A suíte E2E tem
    configuração e contêiner próprios e não carrega este conftest.
    """
    settings.RATE_LIMIT_ENABLED = False


@pytest.fixture(autouse=True)
def _execute_notification_enqueue_callbacks(monkeypatch) -> None:
    """Executa o enfileiramento de notificações imediatamente nos testes.

    Em produção o enqueue é agendado com ``transaction.on_commit``. Os testes
    de unidade rodam dentro da transação do ``TestCase`` e, portanto, o commit
    nunca acontece antes das asserções. Este hook troca apenas o callback do
    serviço de notificações (não o ``transaction`` global) para preservar o
    determinismo; ``test_ctn_notifications`` restaura o hook real para validar
    a semântica pós-commit.
    """
    from notifications import services

    monkeypatch.setattr(
        services, "_run_after_commit", lambda callback: callback()
    )
