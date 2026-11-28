"""Tarefas periódicas de usuários/sessões (RN-040 / P1-1)."""

from __future__ import annotations

from celery import shared_task
from core.task_locks import task_lock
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
