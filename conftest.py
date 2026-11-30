"""Configuração comum dos testes de unidade/integração."""

from __future__ import annotations

import socket

import pytest
from django.conf import settings


@pytest.fixture(autouse=True)
def _dataset_allowlist_environment(settings, monkeypatch) -> None:
    """Fixa hosts de dataset sintéticos e DNS público para a suíte.

    O envio por link externo passou a exigir allowlist exata com DPA e resolução
    DNS pública (RGN-013). Os testes usam hosts sintéticos; testes específicos
    sobrescrevem este ambiente para validar recusas (CTN-016).
    """
    settings.DATASET_ALLOWED_HOSTS = {
        "example.com:443": {
            "dpa_reference": "DPA-TEST-EXAMPLE",
            "dpa_valid_until": "2099-12-31",
            "approver": "CEA",
            "approved_at": "2026-11-30",
        },
        "drive.example.com:443": {
            "dpa_reference": "DPA-TEST-DRIVE",
            "dpa_valid_until": "2099-12-31",
            "approver": "CEA",
            "approved_at": "2026-11-30",
        },
        "offline.example.com:443": {
            "dpa_reference": "DPA-TEST-OFFLINE",
            "dpa_valid_until": "2099-12-31",
            "approver": "CEA",
            "approved_at": "2026-11-30",
        },
    }
    settings.DATASET_EGRESS_PROXY = "http://egress.test:3128"

    def fake_getaddrinfo(host, port, *args, **kwargs):
        return [
            (
                socket.AF_INET,
                socket.SOCK_STREAM,
                socket.IPPROTO_TCP,
                "",
                ("93.184.216.34", port or 443),
            )
        ]

    from audits import services as audit_services

    monkeypatch.setattr(audit_services, "_getaddrinfo", fake_getaddrinfo)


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
