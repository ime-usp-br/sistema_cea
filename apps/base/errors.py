"""Mensagens de erro amigáveis para a UI (sem vazar ``str(exc)``)."""

from __future__ import annotations

import logging
from typing import NoReturn

logger = logging.getLogger(__name__)

GENERIC_ERROR = (
    "Não foi possível concluir a operação. Tente novamente ou contate a "
    "Secretaria do CEA."
)


def user_facing_error(exc: BaseException, fallback: str = GENERIC_ERROR) -> str:
    """Registra a exceção completa nos logs e devolve apenas texto amigável.

    O objetivo é impedir que detalhes internos (SQL, caminhos, IDs de gateway)
    apareçam na interface do usuário, mantendo a rastreabilidade no log.
    """
    logger.warning(
        "Erro de domínio apresentado ao usuário: %s",
        type(exc).__name__,
        exc_info=exc,
    )
    return fallback


def raise_safe(exc: BaseException, fallback: str = GENERIC_ERROR) -> NoReturn:
    """Atalho para reerguer uma exceção de domínio com mensagem amigável."""
    from django.core.exceptions import ValidationError

    raise ValidationError(user_facing_error(exc, fallback))
