"""Tarefas de manutenção do módulo de pagamentos."""

from __future__ import annotations

from celery import shared_task
from core.task_locks import task_lock


@shared_task
def cleanup_refund_receipt_uploads_task() -> dict[str, int]:
    """Finaliza comprovantes pendentes e remove resíduos temporários."""
    from applications.privacy import SubjectAnonymizationService
    from files.services import (
        delete_orphan_temp_uploads,
        finalize_pending_refund_receipts,
    )

    with task_lock("payments:cleanup_refund_receipts", timeout=1800) as acquired:
        if not acquired:
            return {"finalized": 0, "removed": 0, "pseudonym_cleaned": 0}
        finalized = finalize_pending_refund_receipts()
        removed = delete_orphan_temp_uploads()
        pseudonym_cleaned = SubjectAnonymizationService().cleanup_storage_residues()
    return {
        "finalized": finalized,
        "removed": removed,
        "pseudonym_cleaned": pseudonym_cleaned,
    }
