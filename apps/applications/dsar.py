"""DSAR mediado e metadados de retenção (RGN-015/RRS-005).

O titular (ou a Secretaria em seu nome) abre um ``DataSubjectRequest``; a
Secretaria ou o Administrador registram a mediação humana. Nenhum atendimento
acontece de forma automática: a pseudonimização e a reidentificação continuam
sob o serviço de privacidade, com custódia de chave e trilha própria.

``RetainedDataSummaryService`` produz apenas metadados de retenção (contagens,
valores contábeis, estado do pseudônimo e categorias). Nunca devolve nome,
e-mail, CPF ou qualquer valor pessoal.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.conf import settings
from django.db import transaction

from payments.models import FeeRequirement, PaymentInstrument, RefundRequest
from users.models import User

from .events import record_application_event
from .models import (
    DataSubjectRequest,
    ServiceApplication,
    SubjectPseudonym,
)
from .privacy import SubjectAnonymizationService

MEDIATOR_ROLES = frozenset({User.Role.SECRETARIAT, User.Role.ADMINISTRATOR})

_PAID_STATES = {
    PaymentInstrument.State.PAID,
    PaymentInstrument.State.MANUAL_CONFIRMED,
}


class DataSubjectRequestError(ValueError):
    """Erro de negócio na abertura ou mediação de um DSAR."""


def _is_mediator(actor: Any) -> bool:
    return bool(
        actor is not None
        and getattr(actor, "is_active", False)
        and (
            getattr(actor, "is_superuser", False)
            or getattr(actor, "role", None) in MEDIATOR_ROLES
        )
    )


class DataSubjectRequestService:
    """Abertura e mediação registrada de pedidos de titular."""

    def create(
        self,
        *,
        application: ServiceApplication,
        requester: Any,
        request_type: str,
        description: str,
    ) -> DataSubjectRequest:
        description = (description or "").strip()
        valid_types = {choice.value for choice in DataSubjectRequest.RequestType}
        if request_type not in valid_types:
            raise DataSubjectRequestError("Tipo de pedido inválido.")
        if not description:
            raise DataSubjectRequestError("Descreva o pedido do titular.")
        if requester is None:
            raise DataSubjectRequestError("Informe o titular ou o mediador do pedido.")
        is_owner = application.owner_id == getattr(requester, "pk", None)
        if not is_owner and not _is_mediator(requester):
            raise DataSubjectRequestError(
                "Somente o titular da inscrição ou a Secretaria podem abrir o pedido."
            )
        with transaction.atomic():
            dsar = DataSubjectRequest.objects.create(
                application=application,
                requester=requester,
                request_type=request_type,
                description=description,
                status=DataSubjectRequest.Status.REQUESTED,
            )
            record_application_event(
                application=application,
                event_code="privacy.dsar_requested",
                actor=requester,
                description="Pedido de titular (DSAR) registrado para mediação.",
                metadata={
                    "dsar_id": dsar.pk,
                    "request_type": request_type,
                    "status": dsar.status,
                },
            )
        return dsar

    def mediate(
        self,
        *,
        dsar: DataSubjectRequest,
        actor: Any,
        status: str,
        note: str,
    ) -> DataSubjectRequest:
        note = (note or "").strip()
        if not _is_mediator(actor):
            raise DataSubjectRequestError(
                "A mediação do DSAR é restrita à Secretaria ou ao Administrador."
            )
        if status not in {choice.value for choice in DataSubjectRequest.Status}:
            raise DataSubjectRequestError("Situação de mediação inválida.")
        if status == DataSubjectRequest.Status.DENIED and not note:
            raise DataSubjectRequestError("Informe o fundamento da negativa.")
        with transaction.atomic():
            locked = DataSubjectRequest.objects.select_for_update().get(pk=dsar.pk)
            locked.status = status
            locked.mediated_by = actor
            locked.mediation_note = note or locked.mediation_note
            locked.save(
                update_fields=[
                    "status",
                    "mediated_by",
                    "mediation_note",
                    "updated_at",
                ]
            )
            record_application_event(
                application=locked.application,
                event_code="privacy.dsar_mediated",
                actor=actor,
                description="Pedido de titular (DSAR) mediado e registrado.",
                metadata={
                    "dsar_id": locked.pk,
                    "request_type": locked.request_type,
                    "status": locked.status,
                },
            )
        dsar.refresh_from_db()
        return dsar


class RetainedDataSummaryService:
    """Metadados de retenção expostos somente ao Administrador."""

    def summarize(self, application: ServiceApplication) -> dict[str, Any]:
        fees = list(
            FeeRequirement.objects.filter(application=application).values_list(
                "amount", "is_canceled", "is_waived"
            )
        )
        total_accounting = sum(
            (
                Decimal(str(amount))
                for amount, is_canceled, is_waived in fees
                if not is_canceled and not is_waived
            ),
            Decimal("0.00"),
        )
        instruments = PaymentInstrument.objects.filter(
            fee_requirement__application=application
        )
        paid_instruments = instruments.filter(
            state__in=_PAID_STATES
        ).count()
        review_instruments = instruments.filter(
            state=PaymentInstrument.State.REQUIRES_REVIEW
        ).count()
        refunds = RefundRequest.objects.filter(application=application)

        subject_hash = SubjectAnonymizationService().subject_hash_for(
            application
        )
        pseudonym = SubjectPseudonym.objects.filter(
            subject_hash=subject_hash
        ).first()

        categories = ["dados_cadastrais", "dados_financeiros", "trilha_auditoria"]
        if application.attachments.exists():
            categories.append("documentos")
        if application.notification_dispatches.exists():
            categories.append("comunicacoes")
        if application.data_subject_requests.exists():
            categories.append("solicitacoes_titular")

        return {
            "protocol": application.protocol,
            "categories": categories,
            "pii_pseudonymized": pseudonym is not None,
            "pii_key_version": pseudonym.key_version if pseudonym else None,
            "pii_pseudonymized_at": (
                pseudonym.updated_at if pseudonym else None
            ),
            "accounting_fee_count": len(fees),
            "accounting_total": total_accounting,
            "paid_instruments": paid_instruments,
            "review_instruments": review_instruments,
            "refund_count": refunds.count(),
            "events_count": application.events.count(),
            "dsar_count": application.data_subject_requests.count(),
            "pii_retention_days": int(
                getattr(settings, "PII_RETENTION_DAYS", 730)
            ),
            "accounting_retention_days": int(
                getattr(settings, "ACCOUNTING_RETENTION_DAYS", 1825)
            ),
        }
