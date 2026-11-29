"""Trilha de leitura docente e pseudonimização de origem (RGN-002/RGN-015).

O docente mantém leitura global de inscrições, filas e PDFs (risco aceito em
``RRS-001``), mas toda leitura autorizada precisa gerar um ``DataAccessLog``.
O IP e o user-agent são gravados apenas como hash salgado pela ``SECRET_KEY``;
nomes, e-mails e o valor bruto nunca entram nesta tabela.
"""

from __future__ import annotations

import hashlib
import logging
from typing import Any

from core.middleware import client_ip
from django.conf import settings

from users.models import User

from .models import DataAccessLog

logger = logging.getLogger(__name__)


def _hash_value(value: str | None) -> str | None:
    """Gera o hash pseudonimizado de um identificador de origem."""
    if not value:
        return None
    salted = f"{settings.SECRET_KEY}:{value}"
    return hashlib.sha256(salted.encode("utf-8")).hexdigest()


def record_access(
    *,
    actor: Any,
    request: Any,
    object_type: str,
    object_id: Any,
    path: str | None = None,
    force: bool = False,
) -> DataAccessLog | None:
    """Grava uma leitura autorizada.

    Por padrão registra somente atores ``TEACHER`` (RGN-002). A listagem do
    próprio log usa ``force=True`` para registrar a consulta administrativa.
    Falha de gravação nunca deve derrubar a leitura do usuário.
    """
    if actor is None or not getattr(actor, "is_authenticated", False):
        return None
    if not force and getattr(actor, "role", None) != User.Role.TEACHER:
        return None
    try:
        resolved_path = path or str(getattr(request, "path", "") or "")
        return DataAccessLog.objects.create(
            actor=actor,
            object_type=object_type,
            object_id=str(object_id),
            path=resolved_path,
            ip_hash=_hash_value(client_ip(request)),
            user_agent_hash=_hash_value(
                request.META.get("HTTP_USER_AGENT", "") if request else None
            ),
        )
    except Exception:  # noqa: BLE001 - a leitura não pode falhar por auditoria
        logger.exception(
            "Falha ao registrar leitura: actor=%s object=%s:%s",
            getattr(actor, "pk", None),
            object_type,
            object_id,
        )
        return None


def record_read_access(
    *,
    actor: Any,
    request: Any,
    object_type: str,
    object_id: Any,
    path: str | None = None,
) -> DataAccessLog | None:
    """Registra leitura quando o ator é docente; ignora os demais papéis."""
    return record_access(
        actor=actor,
        request=request,
        object_type=object_type,
        object_id=object_id,
        path=path,
        force=False,
    )
