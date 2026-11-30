"""Mensagens de erro amigáveis para a UI (sem vazar ``str(exc)``)."""

from __future__ import annotations

import logging
import re
from typing import NoReturn

logger = logging.getLogger(__name__)

GENERIC_ERROR = (
    "Não foi possível concluir a operação. Tente novamente ou contate a "
    "Secretaria do CEA."
)

# Códigos normativos internos (RN-025, RGN-001, DTC-003, CTN-023...) nunca
# devem aparecer na interface do usuário.
_NORMATIVE_CODE_RE = re.compile(r"\b[A-Z]{2,5}-\d{3}\b")
_EMPTY_PARENS_RE = re.compile(r"\(\s*(?:[,;/]\s*)*\)")


def public_domain_error(exc: BaseException, fallback: str = GENERIC_ERROR) -> str:
    """Devolve uma mensagem de domínio pública, sem códigos internos.

    Erros de domínio carregam texto útil ao operador (por exemplo, "taxa já
    paga não pode receber isenção"), mas podem vir acompanhados de códigos
    normativos internos (``RN-*``). A mensagem é mantida, porém higienizada:
    códigos são removidos e, se nada restar, usa-se ``fallback``. A exceção
    completa continua rastreável nos logs.
    """
    logger.info(
        "Erro de domínio exibido ao usuário: %s",
        type(exc).__name__,
        exc_info=exc,
    )
    message = " ".join(str(exc).split())
    cleaned = _NORMATIVE_CODE_RE.sub("", message)
    cleaned = _EMPTY_PARENS_RE.sub("", cleaned)
    cleaned = re.sub(r"\s+([,.;:])", r"\1", cleaned)
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned).strip(" -;,")
    return cleaned or fallback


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
