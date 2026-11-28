"""Tarefas periódicas do Pix (P1-1/RN-020)."""

from __future__ import annotations

import logging
from datetime import timedelta

from celery import shared_task
from core.task_locks import task_lock
from django.db import transaction
from django.utils import timezone

logger = logging.getLogger(__name__)


@shared_task(autoretry_for=(Exception,), retry_backoff=True, max_retries=3)
def expire_stale_pix_task() -> int:
    """Expira Pix ativos vencidos, com lock por item (sem ``skip_locked``)."""
    from payments.models import PaymentInstrument
    from pix.models import PixPaymentInstrument
    from pix.services import PixPaymentService

    with task_lock("pix:expire", timeout=600) as acquired:
        if not acquired:
            return 0
        now = timezone.now()
        pks = list(
            PixPaymentInstrument.objects.filter(
                expires_at__lt=now,
                payment_instrument__state=PaymentInstrument.State.ACTIVE,
            ).values_list("pk", flat=True)
        )
        service = PixPaymentService()
        count = 0
        for pk in pks:
            with transaction.atomic():
                pix = (
                    PixPaymentInstrument.objects.select_for_update()
                    .filter(pk=pk)
                    .first()
                )
                if pix is None:
                    continue
                count += service.expire_stale_pix()
        return count


@shared_task(autoretry_for=(Exception,), retry_backoff=True, max_retries=3)
def reconcile_completed_pix_task() -> int:
    """Reconcilia Pix concluídos e reprocessa eventos pivados (diária)."""
    from pix.models import PixPaymentInstrument, PixWebhookEvent
    from pix.services import PixPaymentService

    with task_lock("pix:reconcile", timeout=1800) as acquired:
        if not acquired:
            return 0
        today = timezone.localdate()
        start = (today - timedelta(days=7)).isoformat()
        end = today.isoformat()
        service = PixPaymentService()
        reconciled = service.reconcile_completed_pix(start, end)
        pending = PixWebhookEvent.objects.filter(
            processed=False,
            processing_state__in=[
                PixWebhookEvent.ProcessingState.RECEIVED,
                PixWebhookEvent.ProcessingState.VERIFICATION_PENDING,
                PixWebhookEvent.ProcessingState.FAILED,
            ],
        )
        for event in pending:
            try:
                pix = (
                    PixPaymentInstrument.objects.filter(
                        pix_reference=event.pix_reference
                    ).first()
                )
                if pix is not None:
                    service.check_pix_status(pix, verify=True)
            except Exception:  # noqa: BLE001 - um evento não bloqueia os demais
                logger.exception(
                    "Falha ao reprocessar evento Pix %s", event.pix_reference
                )
        return reconciled


@shared_task(
    autoretry_for=(Exception,),
    retry_backoff=True,
    retry_jitter=True,
    max_retries=5,
    time_limit=120,
    soft_time_limit=90,
)
def verify_pix_webhook_task(event_id: int) -> bool:
    """Verifica no gateway um webhook pendente (DLQ após retries)."""
    from pix.models import PixPaymentInstrument, PixWebhookEvent
    from pix.services import PixPaymentService

    event = PixWebhookEvent.objects.filter(pk=event_id).first()
    if event is None or event.processed:
        return True
    pix = (
        PixPaymentInstrument.objects.filter(pix_reference=event.pix_reference).first()
    )
    if pix is not None:
        PixPaymentService().check_pix_status(pix, verify=True)
    return True
