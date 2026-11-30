"""Monitoramento de acesso privilegiado (RGN-011 / RRS-002).

Registra em ``SecurityAccessLog`` cada requisição de conta Administrador (ou
equivalente) e alerta o CEA quando o volume de acessos indica enumeração ou
abuso. O corpo do log não contém nome nem e-mail completo.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import timedelta

from django.conf import settings
from django.http import HttpRequest, HttpResponse
from django.utils import timezone

from users.models import SecurityAccessLog, User
from users.security import log_security_event

logger = logging.getLogger(__name__)

EXEMPT_PREFIXES = ("/static/", "/media/", "/health/", "/favicon.ico")


def _privileged(user: object) -> bool:
    return bool(
        getattr(user, "is_authenticated", False)
        and (
            getattr(user, "is_superuser", False)
            or getattr(user, "is_staff", False)
            or getattr(user, "role", None) == User.Role.ADMINISTRATOR
        )
    )


class SecurityAccessLogMiddleware:
    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        response = self.get_response(request)
        try:
            self._record(request)
        except Exception:  # noqa: BLE001 - telemetria não derruba a requisição
            logger.exception("Falha ao registrar acesso privilegiado.")
        return response

    def _record(self, request: HttpRequest) -> None:
        user = getattr(request, "user", None)
        if not isinstance(user, User) or not _privileged(user):
            return
        path = request.path
        if path.startswith(EXEMPT_PREFIXES):
            return
        log = log_security_event(
            SecurityAccessLog.Event.PRIVILEGED_ACCESS,
            actor=user,
            codpes=user.codpes,
            path=path,
            method=request.method or "",
            ip_address=request.META.get("REMOTE_ADDR", ""),
        )
        self._check_anomaly(actor=user, path=path, current=log)

    def _check_anomaly(
        self, *, actor: User, path: str, current: SecurityAccessLog
    ) -> None:
        window_seconds = int(
            getattr(settings, "SECURITY_PRIVILEGED_ACCESS_WINDOW_SECONDS", 300)
        )
        threshold = int(
            getattr(settings, "SECURITY_PRIVILEGED_ACCESS_ALERT_THRESHOLD", 60)
        )
        if threshold <= 0:
            return
        since = timezone.now() - timedelta(seconds=window_seconds)
        recent = SecurityAccessLog.objects.filter(
            actor=actor,
            event=SecurityAccessLog.Event.PRIVILEGED_ACCESS,
            created_at__gte=since,
        ).count()
        if recent < threshold:
            return
        already_alerted = SecurityAccessLog.objects.filter(
            actor=actor,
            event=SecurityAccessLog.Event.ANOMALOUS_ACCESS,
            created_at__gte=since,
        ).exists()
        if already_alerted:
            return
        log_security_event(
            SecurityAccessLog.Event.ANOMALOUS_ACCESS,
            actor=actor,
            codpes=actor.codpes,
            path=path,
            method=current.method,
            ip_address=current.ip_address,
            detail=f"{recent} acessos privilegiados em {window_seconds}s",
            alert=True,
            alert_subject="Acesso privilegiado anômalo",
        )
