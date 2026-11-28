"""Lock distribuído por tarefa periódica usando o cache/Redis (P1-1)."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager

from django.core.cache import cache

logger = logging.getLogger(__name__)


@contextmanager
def task_lock(name: str, *, timeout: int = 300) -> Iterator[bool]:
    """Executa a seção crítica apenas se adquirir o lock ``name``.

    ``yield`` recebe ``True`` quando o lock foi adquirido e ``False`` quando
    outra instância já está executando a tarefa.
    """
    key = f"tasklock:{name}"
    acquired = False
    try:
        acquired = bool(cache.add(key, "1", timeout=timeout))
    except Exception:  # noqa: BLE001 - cache indisponível não deve parar o beat
        logger.exception("Falha ao adquirir lock %s; executando sem lock.", name)
        yield True
        return
    try:
        yield acquired
    finally:
        if acquired:
            try:
                cache.delete(key)
            except Exception:  # noqa: BLE001
                logger.exception("Falha ao liberar lock %s.", name)
