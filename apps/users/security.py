"""Postura de segurança institucional (RGN-011 / RRS-002).

Concentra a verificação de aprovação de ``ADMIN_CODPES``, o registro de
segurança e os alertas ao centro de notificações. Usado pelo backend de login,
pelo middleware de acesso privilegiado, pelos comandos de aprovação/boot e pela
task de expurgo.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
from typing import Any

from django.conf import settings
from django.core.mail import EmailMessage

from users.models import AdminCodpesApproval, SecurityAccessLog

logger = logging.getLogger(__name__)


def hash_token(token: str) -> str:
    """SHA-256 hexadecimal de um token/segredo (nunca persistimos o valor puro)."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def verify_second_factor(approval: AdminCodpesApproval) -> bool:
    """Valida o segundo fator de uma aprovação (sem MFA/step-up global)."""
    if not approval.second_factor_hash:
        return False
    if not approval.is_active:
        return False
    if approval.second_factor_kind == AdminCodpesApproval.SecondFactorKind.OUT_OF_BAND:
        expected = str(
            getattr(settings, "ADMIN_CODPES_APPROVAL_TOKEN_HASH", "") or ""
        ).strip()
        if not expected:
            return False
        return hmac.compare_digest(approval.second_factor_hash, expected)
    if approval.second_factor_kind in {
        AdminCodpesApproval.SecondFactorKind.ADMIN_SIGNATURE,
        AdminCodpesApproval.SecondFactorKind.ADMIN_TOKEN,
    }:
        return len(approval.second_factor_hash) >= 64
    return False


def get_active_admin_approval(
    codpes: int, *, candidate_user_id: int | None = None
) -> AdminCodpesApproval | None:
    """Retorna a aprovação ativa para ``codpes`` com aprovador distinto.

    O aprovador não pode ser o próprio candidato à promoção (nem pelo ``User``
    existente, nem pelo mesmo número USP).
    """
    approvals = (
        AdminCodpesApproval.objects.filter(codpes=codpes)
        .select_related("approver")
        .order_by("-approved_at")
    )
    for approval in approvals:
        if approval.approver_id is None:
            continue
        if candidate_user_id is not None and approval.approver_id == candidate_user_id:
            continue
        if approval.approver.codpes == codpes:
            continue
        if verify_second_factor(approval):
            return approval
    return None


def send_security_alert(subject: str, lines: list[str]) -> None:
    """Alerta o centro de notificações sem nome/e-mail completo no corpo."""
    center_email = str(getattr(settings, "NOTIFICATION_CENTER_EMAIL", "") or "").strip()
    if not center_email:
        logger.error(
            "Alerta de segurança não enviado: NOTIFICATION_CENTER_EMAIL vazio (%s).",
            subject,
        )
        return
    body = "\n".join(lines) + "\n"
    message = EmailMessage(
        subject=f"[CEA] {subject}",
        body=body,
        from_email=settings.DEFAULT_FROM_EMAIL,
        to=[center_email],
    )
    try:
        message.send(fail_silently=False)
    except Exception:  # noqa: BLE001 - alerta não pode derrubar login/boot
        logger.exception("Não foi possível enviar alerta de segurança.")


def log_security_event(
    event: str,
    *,
    actor: Any | None = None,
    codpes: int | None = None,
    path: str = "",
    method: str = "",
    ip_address: str = "",
    detail: str = "",
    alert: bool = False,
    alert_subject: str | None = None,
) -> SecurityAccessLog:
    """Grava um evento de segurança e, opcionalmente, alerta o CEA."""
    log = SecurityAccessLog.objects.create(
        actor=actor if getattr(actor, "pk", None) else None,
        event=event,
        codpes=codpes,
        path=(path or "")[:255],
        method=(method or "")[:10],
        ip_address=(ip_address or "")[:64],
        detail=(detail or "")[:255],
    )
    if alert:
        send_security_alert(
            alert_subject or "Evento de segurança institucional",
            [
                f"evento: {event}",
                f"codpes: {codpes if codpes is not None else '-'}",
                f"detail: {detail or '-'}",
                f"path: {(path or '-')[:255]}",
            ],
        )
    return log
