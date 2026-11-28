"""Tasks de notificação com Outbox, anexos por FileAsset e retry (P1-1)."""

from __future__ import annotations

import logging
from typing import Any

from celery import shared_task
from core.task_locks import task_lock
from django.conf import settings
from django.core.mail import EmailMessage
from django.template import Context, Template
from django.utils import timezone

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


@shared_task(
    autoretry_for=(Exception,),
    retry_backoff=True,
    retry_jitter=True,
    max_retries=5,
    acks_late=True,
    reject_on_worker_lost=True,
    time_limit=180,
    soft_time_limit=150,
)
def send_notification_task(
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
    """
    application = None
    dispatch: NotificationDispatch | None = None
    payload: dict[str, Any] = {"schema_version": schema_version}

    template: NotificationTemplate | None = None
    if dispatch_id is not None:
        dispatch = NotificationDispatch.objects.select_related("template").filter(
            pk=dispatch_id
        ).first()
        if dispatch is None:
            logger.error("NotificationDispatch %s não encontrado.", dispatch_id)
            return None
        if dispatch.status == NotificationDispatch.Status.SENT:
            return dispatch
        payload = dispatch.payload or payload
        template_code = dispatch.template.code
        recipient_email = dispatch.recipient_email
        application_id = dispatch.application_id
        bcc = dispatch.bcc_recipients
        template = dispatch.template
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

    assert template is not None
    if application_id is not None:
        from applications.models import ServiceApplication

        application = ServiceApplication.objects.filter(pk=application_id).first()

    if dispatch is None:
        assert template is not None
        dispatch = NotificationDispatch.objects.create(
            template=template,
            application=application,
            recipient_email=recipient_email or "",
            bcc_recipients=bcc or [],
            status=NotificationDispatch.Status.PENDING,
            payload=payload,
        )

    dispatch.attempts += 1
    try:
        context = Context({**(payload.get("context") or context_data or {})})
        subject = Template(template.subject).render(context)
        body = Template(template.body).render(context)
        dispatch.rendered_subject = subject
        dispatch.rendered_body = body
        dispatch.save(
            update_fields=[
                "rendered_subject",
                "rendered_body",
                "attempts",
                "updated_at",
            ]
        )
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
            logger.warning(
                "SMTP recusou anexos (%s); reenviando sem anexos.", exc
            )
            fallback = EmailMessage(
                subject=subject,
                body=(
                    f"{body}\n\nOs anexos excederam o limite do servidor de e-mail. "
                    "Acesse o sistema autenticado para baixá-los."
                ),
                from_email=settings.DEFAULT_FROM_EMAIL,
                to=[dispatch.recipient_email],
                bcc=dispatch.bcc_recipients or [],
            )
            fallback.send(fail_silently=False)
    except Exception as exc:  # noqa: BLE001 - registra qualquer falha de envio
        dispatch.status = NotificationDispatch.Status.FAILED
        dispatch.error_message = str(exc)
        dispatch.save(update_fields=["status", "error_message", "updated_at"])
        logger.exception("Falha no dispatch %s", dispatch.pk)
        return dispatch

    dispatch.status = NotificationDispatch.Status.SENT
    dispatch.sent_at = timezone.now()
    dispatch.error_message = None
    dispatch.save(
        update_fields=["status", "sent_at", "error_message", "updated_at"]
    )
    return dispatch


@shared_task
def retry_pending_notification_dispatches_task() -> int:
    """Varre o Outbox e reenfileira PENDING antigos (queda do Redis/SMTP)."""
    from datetime import timedelta

    with task_lock("notifications:outbox", timeout=600) as acquired:
        if not acquired:
            return 0
        cutoff = timezone.now() - timedelta(minutes=5)
        pending = NotificationDispatch.objects.filter(
            status=NotificationDispatch.Status.PENDING,
            created_at__lt=cutoff,
            attempts__lt=5,
        )
        count = 0
        for dispatch in pending:
            send_notification_task.delay(
                dispatch_id=dispatch.pk,
                schema_version=int(
                    (dispatch.payload or {}).get("schema_version", 1)
                ),
            )
            count += 1
        return count
