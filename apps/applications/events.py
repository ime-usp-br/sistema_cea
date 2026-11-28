"""Porta única para gravar eventos da trilha de auditoria (P0-3/T-01.2).

Nenhum app deve criar ``ApplicationEvent`` diretamente: toda a trilha passa por
aqui, garantindo campos consistentes (ator, descrição, metadados).
"""

from __future__ import annotations

from typing import Any

from .models import ApplicationEvent, ServiceApplication


def record_application_event(
    *,
    application: ServiceApplication,
    event_code: str,
    actor: Any = None,
    description: str | None = None,
    metadata: dict[str, Any] | None = None,
) -> ApplicationEvent:
    """Registra um evento na trilha de auditoria da inscrição."""
    return ApplicationEvent.objects.create(
        application=application,
        event_code=event_code,
        actor=actor,
        description=description,
        metadata=metadata,
    )
