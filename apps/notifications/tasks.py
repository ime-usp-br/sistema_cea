"""Tasks de notificação com Outbox, anexos por FileAsset e retry (P1-1)."""

from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any, cast

from celery import shared_task
from core.task_locks import task_lock
from django.conf import settings
from django.core.mail import EmailMessage
from django.db import transaction
from django.db.models import Q
from django.template import Context, Template
from django.utils import timezone

from . import catalog
from .models import NotificationDispatch, NotificationTemplate

logger = logging.getLogger(__name__)

Attachment = dict[str, Any]


class AttachmentError(RuntimeError):
    """FileAsset de anexo ausente: falha explícita, sem e-mail incompleto."""


def _load_file_assets(asset_ids: list[Any]) -> list[Attachment]:
    from django.core.files.storage import default_storage

    from files.models import FileAsset

    resolved: list[Attachment] = []
    for asset_id in asset_ids:
        asset = FileAsset.objects.filter(pk=asset_id).first()
        if asset is None:
            raise AttachmentError(f"FileAsset {asset_id} não encontrado.")
        try:
            content = default_storage.open(asset.storage_key, "rb").read()
        except FileNotFoundError as exc:
            raise AttachmentError(
                f"Arquivo do FileAsset {asset_id} ausente no storage."
            ) from exc
        resolved.append(
            {
                "filename": asset.original_filename,
                "content": content,
                "mimetype": asset.content_type or "application/octet-stream",
            }
        )
    return resolved


def _decode_legacy_attachments(attachments: list[Attachment] | None) -> list[Attachment]:
    import base64

    resolved: list[Attachment] = []
    for attachment in attachments or []:
        content = attachment.get("content")
        if attachment.get("encoding") == "base64" and isinstance(content, str):
            content = base64.b64decode(content)
        resolved.append(
            {
                "filename": attachment.get("filename"),
                "content": content,
                "mimetype": attachment.get("mimetype"),
            }
        )
    return resolved


def _build_attachments(
    *,
    application: Any,
    payload: dict[str, Any],
    attachments: list[Attachment] | None,
) -> list[Attachment]:
    result = _decode_legacy_attachments(
        attachments if attachments is not None else payload.get("attachments")
    )
    result.extend(_load_file_assets(payload.get("file_asset_ids") or []))
    if payload.get("render_ficha_pdf") and application is not None:
        from documents.services import DocumentRenderingService

        result.append(
            {
                "filename": f"ficha-{application.protocol}.pdf",
                "content": DocumentRenderingService().render_application_full_pdf(
                    application
                ),
                "mimetype": "application/pdf",
            }
        )
    return result


def _is_size_refusal(exc: Exception) -> bool:
    text = str(exc).lower()
    return any(token in text for token in ("too large", "size", "exceed", "tamanho"))


def _apply_failure_schedule(
    dispatch: NotificationDispatch,
) -> tuple[bool, bool, int | None]:
    """Classifica a falha: (obrigatória, deve_reagendar, backoff_segundos)."""
    mandatory = catalog.is_mandatory(dispatch.template.code)
    if mandatory and dispatch.attempts < catalog.MAX_ATTEMPTS:
        backoff = catalog.retry_backoff_seconds(dispatch.attempts)
        dispatch.next_retry_at = timezone.now() + timedelta(seconds=backoff)
        return mandatory, True, backoff
    dispatch.next_retry_at = None
    return mandatory, False, None


def _send_operational_alert(
    dispatch: NotificationDispatch,
    exc: Exception | None = None,
    *,
    reason: str | None = None,
) -> None:
    """Alerta a equipe CEA na falha definitiva, sem expor PII desnecessária."""
    center_email = getattr(settings, "NOTIFICATION_CENTER_EMAIL", "")
    if not center_email:
        logger.error(
            "Alerta operacional não enviado: NOTIFICATION_CENTER_EMAIL vazio "
            "(dispatch %s, template %s).",
            dispatch.pk,
            dispatch.template.code,
        )
        return
    error_kind = type(exc).__name__ if exc is not None else (reason or "desconhecido")
    body = (
        "Falha definitiva no envio de notificação obrigatória.\n\n"
        f"dispatch_id: {dispatch.pk}\n"
        f"template: {dispatch.template.code}\n"
        f"tentativas: {dispatch.attempts}\n"
        f"tipo_de_erro: {error_kind}\n"
    )
    message = EmailMessage(
        subject=(
            "[CEA] Falha definitiva de notificação obrigatória "
            f"({dispatch.template.code})"
        ),
        body=body,
        from_email=settings.DEFAULT_FROM_EMAIL,
        to=[center_email],
    )
    try:
        message.send(fail_silently=False)
    except Exception:  # noqa: BLE001 - alerta não pode derrubar o worker
        logger.exception(
            "Não foi possível enviar o alerta operacional do dispatch %s.",
            dispatch.pk,
        )


@shared_task(
    bind=True,
    acks_late=True,
    reject_on_worker_lost=True,
    time_limit=180,
    soft_time_limit=150,
)
def send_notification_task(
    self,
    template_code: str | None = None,
    recipient_email: str | None = None,
    context_data: dict[str, Any] | None = None,
    application_id: int | None = None,
    attachments: list[Attachment] | None = None,
    bcc: list[str] | None = None,
    *,
    dispatch_id: int | None = None,
    schema_version: int = 1,
) -> NotificationDispatch | None:
    """Renderiza e envia um despacho do Outbox (ou payload legado).

    O payload versionado carrega apenas ``file_asset_ids``; o worker lê os
    arquivos do volume ``media`` e gera a ficha do CEA. Template ausente/inativo
    falha explicitamente; recusa por tamanho faz fallback sem anexos.

    Entrega de obrigatórias: ``select_for_update`` + ``status=SENT`` deduplica
    ``dispatch_id`` e há **um único** mecanismo de retry (``self.retry`` com
    backoff e teto). A varredura de segurança não disputa retries ativos.
    """
    dispatch: NotificationDispatch | None = None
    template: NotificationTemplate | None = None
    application = None
    payload: dict[str, Any] = {"schema_version": schema_version}

    # Fase curta e transacional: claim da linha e registro da tentativa. Nenhum
    # I/O externo (SMTP, storage, renderização de PDF) ocorre aqui, para não
    # reter o lock de linha durante a latência de rede.
    with transaction.atomic():
        if dispatch_id is not None:
            dispatch = (
                NotificationDispatch.objects.select_for_update()
                .select_related("template")
                .filter(pk=dispatch_id)
                .first()
            )
            if dispatch is None:
                logger.error("NotificationDispatch %s não encontrado.", dispatch_id)
                return None
            # Deduplicação: reenvio do mesmo dispatch já entregue sai sem enviar.
            if dispatch.status == NotificationDispatch.Status.SENT:
                return dispatch
            payload = dispatch.payload or payload
            template = dispatch.template
            template_code = template.code
            recipient_email = dispatch.recipient_email
            application_id = dispatch.application_id
            bcc = dispatch.bcc_recipients
        else:
            template = (
                NotificationTemplate.objects.filter(
                    code=template_code, is_active=True
                ).first()
                if template_code
                else None
            )
            if template is None:
                if template_code and NotificationTemplate.objects.filter(
                    code=template_code
                ).exists():
                    logger.error("Template inativo: %s", template_code)
                return None

        template = cast(NotificationTemplate, template)
        if application_id is not None:
            from applications.models import ServiceApplication

            application = ServiceApplication.objects.filter(
                pk=application_id
            ).first()

        if dispatch is None:
            dispatch = NotificationDispatch.objects.create(
                template=template,
                application=application,
                recipient_email=recipient_email or "",
                bcc_recipients=bcc or [],
                status=NotificationDispatch.Status.PENDING,
                payload=payload,
            )

        dispatch.attempts += 1
        dispatch.save(update_fields=["attempts", "updated_at"])

    dispatch = cast(NotificationDispatch, dispatch)
    template = cast(NotificationTemplate, template)
    subject = dispatch.rendered_subject or ""
    body = dispatch.rendered_body or ""

    # Fora da transação: renderização de anexos (storage/PDF) e envio SMTP.
    try:
        context = Context({**(payload.get("context") or context_data or {})})
        subject = Template(template.subject).render(context)
        body = Template(template.body).render(context)
        message = EmailMessage(
            subject=subject,
            body=body,
            from_email=settings.DEFAULT_FROM_EMAIL,
            to=[dispatch.recipient_email],
            bcc=dispatch.bcc_recipients or [],
        )
        resolved = _build_attachments(
            application=application,
            payload=payload,
            attachments=attachments,
        )
        for attachment in resolved:
            message.attach(
                filename=attachment.get("filename"),
                content=attachment.get("content"),
                mimetype=attachment.get("mimetype"),
            )
        try:
            message.send(fail_silently=False)
        except Exception as exc:  # noqa: BLE001 - recusa de tamanho tem fallback
            if not (resolved and _is_size_refusal(exc)):
                raise
            logger.warning("SMTP recusou anexos (%s); reenviando sem anexos.", exc)
            fallback = EmailMessage(
                subject=subject,
                body=(
                    f"{body}\n\nOs anexos excederam o limite do servidor de "
                    "e-mail. Acesse o sistema autenticado para baixá-los."
                ),
                from_email=settings.DEFAULT_FROM_EMAIL,
                to=[dispatch.recipient_email],
                bcc=dispatch.bcc_recipients or [],
            )
            fallback.send(fail_silently=False)
    except Exception as exc:  # noqa: BLE001 - registra qualquer falha de envio
        now = timezone.now()
        _, should_retry, backoff = _apply_failure_schedule(dispatch)
        final_failure = catalog.is_mandatory(template.code) and not should_retry
        # Guarda condicional: nunca sobrescreve um SENT concorrente.
        NotificationDispatch.objects.filter(pk=dispatch.pk).exclude(
            status=NotificationDispatch.Status.SENT
        ).update(
            status=NotificationDispatch.Status.FAILED,
            error_message=str(exc),
            attempts=dispatch.attempts,
            next_retry_at=dispatch.next_retry_at,
            rendered_subject=subject,
            rendered_body=body,
            final_alert_sent=final_failure or dispatch.final_alert_sent,
            updated_at=now,
        )
        dispatch.refresh_from_db()
        logger.exception("Falha no dispatch %s", dispatch.pk)
        if dispatch.status == NotificationDispatch.Status.SENT:
            return dispatch
        if should_retry and dispatch_id is not None:
            self.retry(
                exc=exc,
                countdown=backoff,
                max_retries=catalog.MAX_ATTEMPTS,
            )
        elif final_failure:
            _send_operational_alert(dispatch, exc)
        return dispatch

    now = timezone.now()
    # Guarda condicional: preserva a deduplicação por ``dispatch_id`` mesmo se
    # outra execução concorrente já tiver marcado o dispatch como SENT.
    NotificationDispatch.objects.filter(pk=dispatch.pk).exclude(
        status=NotificationDispatch.Status.SENT
    ).update(
        status=NotificationDispatch.Status.SENT,
        sent_at=now,
        error_message=None,
        next_retry_at=None,
        attempts=dispatch.attempts,
        rendered_subject=subject,
        rendered_body=body,
        updated_at=now,
    )
    dispatch.refresh_from_db()
    return dispatch


def _finalize_exhausted(dispatch: NotificationDispatch) -> bool:
    """Marca o dispatch no teto como ``FAILED`` e alerta uma única vez."""
    claimed = (
        NotificationDispatch.objects.filter(
            pk=dispatch.pk,
            final_alert_sent=False,
        )
        .exclude(status=NotificationDispatch.Status.SENT)
        .update(
            status=NotificationDispatch.Status.FAILED,
            error_message=(
                dispatch.error_message
                or "Teto de tentativas atingido sem confirmação de envio."
            ),
            next_retry_at=None,
            final_alert_sent=True,
            updated_at=timezone.now(),
        )
    )
    if not claimed:
        return False
    dispatch.refresh_from_db()
    _send_operational_alert(dispatch, reason="teto_de_tentativas")
    return True


@shared_task
def retry_pending_notification_dispatches_task() -> int:
    """Rede de segurança do Outbox para notificações obrigatórias.

    Reprocessa ``FAILED`` obrigatórias devidas e ``PENDING`` obrigatórias
    antigas (mensagem perdida no broker). A classificação vem exclusivamente do
    catálogo versionado, nunca do campo sincronizado no banco. Não disputa o
    retry ativo do ``send_notification_task`` (``next_retry_at`` no futuro) e,
    no teto de tentativas, finaliza com ``FAILED`` e alerta o CEA.
    """
    with task_lock("notifications:outbox", timeout=600) as acquired:
        if not acquired:
            return 0
        now = timezone.now()
        cutoff = now - timedelta(minutes=5)
        failed_due = Q(status=NotificationDispatch.Status.FAILED) & (
            Q(next_retry_at__lte=now)
            | Q(next_retry_at__isnull=True, updated_at__lt=cutoff)
        )
        pending_stale = Q(
            status=NotificationDispatch.Status.PENDING,
            created_at__lt=cutoff,
        ) & (Q(next_retry_at__isnull=True) | Q(next_retry_at__lte=now))
        due = (
            NotificationDispatch.objects.filter(
                template__code__in=catalog.MANDATORY_TEMPLATE_CODES,
                final_alert_sent=False,
            )
            .filter(failed_due | pending_stale)
            .select_related("template")
        )
        count = 0
        for dispatch in due.iterator():
            if dispatch.attempts >= catalog.MAX_ATTEMPTS:
                if _finalize_exhausted(dispatch):
                    count += 1
                continue
            backoff = catalog.retry_backoff_seconds(max(dispatch.attempts, 1))
            claimed = NotificationDispatch.objects.filter(
                pk=dispatch.pk,
                status=dispatch.status,
                final_alert_sent=False,
            ).update(
                next_retry_at=now + timedelta(seconds=backoff),
                updated_at=now,
            )
            if not claimed:
                continue
            try:
                send_notification_task.delay(
                    dispatch_id=dispatch.pk,
                    schema_version=int(
                        (dispatch.payload or {}).get("schema_version", 1)
                    ),
                )
            except Exception as exc:  # noqa: BLE001 - broker caiu de novo
                NotificationDispatch.objects.filter(pk=dispatch.pk).update(
                    status=NotificationDispatch.Status.FAILED,
                    error_message=str(exc),
                    next_retry_at=now + timedelta(seconds=backoff),
                    updated_at=timezone.now(),
                )
                logger.exception(
                    "Falha ao reenfileirar o dispatch obrigatório %s.", dispatch.pk
                )
                continue
            count += 1
        return count
