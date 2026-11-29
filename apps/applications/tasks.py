"""Monitoramento de enumeração docente e retenção do log de leitura (RGN-002)."""

from __future__ import annotations

import logging
from datetime import timedelta

from celery import shared_task
from core.task_locks import task_lock
from django.conf import settings
from django.core.mail import send_mail
from django.db.models import Count, Q
from django.utils import timezone

from users.models import User

from .models import DataAccessLog

logger = logging.getLogger(__name__)

_RETENTION_MIN_DAYS = 90
_RETENTION_MAX_DAYS = 365


def clamp_retention_days(value: int) -> int:
    """Mantém a retenção dentro da faixa normativa de 90 a 365 dias."""
    return min(max(int(value), _RETENTION_MIN_DAYS), _RETENTION_MAX_DAYS)


@shared_task
def detect_teacher_enumeration_task() -> int:
    """Alerta a equipe CEA quando um docente lê além do limiar na janela.

    O corpo do alerta contém apenas ``actor_id``, janela, contagem e tipos de
    objeto. Nenhum nome ou e-mail é consultado ou enviado.
    """
    threshold = int(getattr(settings, "TEACHER_READ_ALERT_THRESHOLD", 100))
    window_hours = int(getattr(settings, "TEACHER_READ_ALERT_WINDOW_HOURS", 24))
    if threshold <= 0 or window_hours <= 0:
        return 0

    cutoff = timezone.now() - timedelta(hours=window_hours)
    center_email = settings.NOTIFICATION_CENTER_EMAIL
    alerts = 0

    with task_lock("applications:teacher-enumeration", timeout=600) as acquired:
        if not acquired:
            return 0
        groups = (
            DataAccessLog.objects.filter(
                created_at__gte=cutoff,
                actor__role=User.Role.TEACHER,
            )
            .values("actor_id")
            .annotate(total=Count("id"))
            .filter(total__gt=threshold)
            .order_by("actor_id")
        )
        for group in groups:
            object_types = list(
                DataAccessLog.objects.filter(
                    actor_id=group["actor_id"],
                    created_at__gte=cutoff,
                )
                .values_list("object_type", flat=True)
                .distinct()
                .order_by("object_type")
            )
            body = (
                "Alerta operacional de enumeração de leitura docente.\n"
                f"actor_id: {group['actor_id']}\n"
                f"janela_horas: {window_hours}\n"
                f"contagem: {group['total']}\n"
                f"tipos_objeto: {', '.join(object_types)}\n"
            )
            try:
                send_mail(
                    subject="[CEA] Alerta de enumeração de leitura docente",
                    message=body,
                    from_email=settings.DEFAULT_FROM_EMAIL,
                    recipient_list=[center_email],
                    fail_silently=False,
                )
            except Exception:  # noqa: BLE001 - alerta não pode derrubar o beat
                logger.exception(
                    "Falha ao enviar alerta de enumeração: actor_id=%s",
                    group["actor_id"],
                )
                continue
            alerts += 1
    return alerts


@shared_task
def purge_data_access_logs_task() -> dict[str, int]:
    """Anonimiza IP/user-agent antigos e exclui linhas fora da retenção.

    ``DATA_ACCESS_LOG_RETENTION_DAYS`` é aplicada entre 90 e 365 dias. As
    origens pseudonimizadas são zeradas após ``DATA_ACCESS_LOG_ANONYMIZE_DAYS``
    (padrão 30) e as linhas são excluídas depois do prazo de retenção.
    """
    now = timezone.now()
    retention_days = clamp_retention_days(
        getattr(settings, "DATA_ACCESS_LOG_RETENTION_DAYS", 180)
    )
    anonymize_days = max(
        int(getattr(settings, "DATA_ACCESS_LOG_ANONYMIZE_DAYS", 30)), 0
    )

    with task_lock("applications:purge-data-access-logs", timeout=600) as acquired:
        if not acquired:
            return {"anonymized": 0, "deleted": 0}

        anonymize_cutoff = now - timedelta(days=anonymize_days)
        anonymized = (
            DataAccessLog.objects.filter(created_at__lt=anonymize_cutoff)
            .filter(Q(ip_hash__isnull=False) | Q(user_agent_hash__isnull=False))
            .update(ip_hash=None, user_agent_hash=None, anonymized_at=now)
        )

        retention_cutoff = now - timedelta(days=retention_days)
        deleted, _ = DataAccessLog.objects.filter(
            created_at__lt=retention_cutoff
        ).delete()
        return {"anonymized": anonymized, "deleted": deleted}
