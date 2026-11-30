"""Tarefas periódicas de usuários/sessões (RN-040 / P1-1)."""

from __future__ import annotations

from datetime import timedelta

from celery import shared_task
from core.task_locks import task_lock
from django.conf import settings
from django.core.management import call_command
from django.utils import timezone


@shared_task
def cleanup_expired_auth_data_task() -> dict[str, int]:
    """Remove tokens expirados e sessões expiradas do banco."""
    from users.models import EmailVerificationToken

    with task_lock("users:cleanup_auth", timeout=1800) as acquired:
        if not acquired:
            return {"tokens": 0, "sessions": 0}
        tokens, _ = EmailVerificationToken.objects.filter(
            expires_at__lt=timezone.now()
        ).delete()
        call_command("clearsessions", verbosity=0)
    return {"tokens": int(tokens or 0), "sessions": 1}


@shared_task
def purge_security_access_logs_task() -> dict[str, int]:
    """Aplica a retenção de 365 dias aos logs de acesso privilegiado."""
    from users.models import SecurityAccessLog

    retention_days = int(
        getattr(settings, "SECURITY_ACCESS_LOG_RETENTION_DAYS", 365)
    )
    cutoff = timezone.now() - timedelta(days=retention_days)
    with task_lock("users:purge_security_logs", timeout=1800) as acquired:
        if not acquired:
            return {"deleted": 0}
        deleted, _ = SecurityAccessLog.objects.filter(
            created_at__lt=cutoff
        ).delete()
    return {"deleted": int(deleted or 0)}
