"""Integra os logs do Gunicorn ao LOGGING do Django (TS-NFR-003)."""

from __future__ import annotations

import logging

from gunicorn.glogging import Logger


class DjangoLogger(Logger):
    """Deixa ``gunicorn.error``/``gunicorn.access`` propagarem para o root.

    Assim os logs de acesso e de erro usam os handlers do Django (console +
    arquivo rotativo persistente no volume de logs), com a mesma proteção
    multiprocesso do ``MultiProcessRotatingFileHandler``.
    """

    def setup(self, cfg: object) -> None:
        self.loglevel = self.LOG_LEVELS.get(
            getattr(cfg, 'loglevel', 'info').lower(), logging.INFO
        )
        self.error_log.setLevel(self.loglevel)
        self.access_log.setLevel(logging.INFO)
        self.error_log.propagate = True
        self.access_log.propagate = True
