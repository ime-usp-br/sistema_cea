"""Formatação de logs estruturados em JSON (TS-NFR-003)."""

from __future__ import annotations

import contextvars
import json
import logging
import os
import re
from datetime import UTC, datetime
from logging.handlers import RotatingFileHandler
from typing import Any

try:
    import fcntl
except ImportError:  # pragma: no cover - POSIX é o alvo de deploy.
    fcntl = None  # type: ignore[assignment]

SENSITIVE_KEY_RE = re.compile(
    r"(?i)\b(password|senha|token|secret|authorization|api[_-]?key|x-password)\b"
    r"(\s*[:=]\s*)([^\s,;\"']+)"
)
SENSITIVE_FIELDS = {
    "password",
    "senha",
    "token",
    "secret",
    "authorization",
    "api_key",
    "apikey",
    "x-password",
}


def redact_sensitive(value: str) -> str:
    """Mascara credenciais em mensagens e exceções antes de ir para o log."""
    return SENSITIVE_KEY_RE.sub(r"\1\2***", value)


class JsonFormatter(logging.Formatter):
    """Serializa registros de log com contexto suficiente para rastreio."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.now(UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": mask_personal_data(redact_sensitive(record.getMessage())),
        }
        for key in ("application_id", "protocol", "event", "request_id", "user_id"):
            value = getattr(record, key, None)
            if value is not None:
                payload[key] = value
        if "request_id" not in payload:
            request_id = REQUEST_ID_CTX.get()
            if request_id:
                payload["request_id"] = request_id
        for key in record.__dict__:
            if key.lower() in SENSITIVE_FIELDS:
                payload[key] = "***"
        if record.exc_info:
            payload["exception"] = mask_personal_data(
                redact_sensitive(self.formatException(record.exc_info))
            )
        return json.dumps(payload, ensure_ascii=False, default=str)


class MultiProcessRotatingFileHandler(RotatingFileHandler):
    """RotatingFileHandler seguro entre processos (Gunicorn/Celery).

    O ``RotatingFileHandler`` padrão não é seguro para múltiplos processos:
    enquanto um rotaciona, os demais seguem escrevendo no descritor antigo.
    Aqui a escrita e a rotação são serializadas por ``flock`` em um arquivo
    ``.lock`` ao lado do log, mantendo o volume de logs limitado.
    """

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        filename = kwargs.get("filename") or (args[0] if args else "")
        self._lock_path = f"{filename}.lock"
        kwargs.setdefault("delay", True)
        super().__init__(*args, **kwargs)
        self._lock_fd: int | None = None
        if fcntl is not None and filename:
            try:
                self._lock_fd = os.open(
                    self._lock_path, os.O_CREAT | os.O_RDWR, 0o600
                )
            except OSError:
                self._lock_fd = None

    def emit(self, record: logging.LogRecord) -> None:
        if fcntl is None or self._lock_fd is None:
            super().emit(record)
            return
        fcntl.flock(self._lock_fd, fcntl.LOCK_EX)
        try:
            super().emit(record)
        finally:
            fcntl.flock(self._lock_fd, fcntl.LOCK_UN)

    def close(self) -> None:
        try:
            super().close()
        finally:
            if self._lock_fd is not None:
                os.close(self._lock_fd)
                self._lock_fd = None


REQUEST_ID_CTX: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "request_id", default=None
)
CPF_RE = re.compile(r"\b\d{3}\.?\d{3}\.?\d{3}-?\d{2}\b")
EMAIL_RE = re.compile(r"\b([A-Za-z0-9._%+-])[A-Za-z0-9._%+-]*(@[A-Za-z0-9.-]+\.[A-Za-z]{2,})\b")


def mask_personal_data(value: str) -> str:
    """Mascara CPF e e-mail em mensagens de log (LGPD/T-03.8)."""
    value = CPF_RE.sub("***.***.***-**", value)
    return EMAIL_RE.sub(r"\1***\2", value)
