"""Cancelamento formal (RN-012) e Lixeira isolada (RN-013)."""

from __future__ import annotations

from typing import Any

from django.db import transaction
from django.utils import timezone

from payments.charges import (
    ChargeCancelError,
    assert_open_bank_slips_cancellable,
    cancel_open_charges,
)
from payments.models import PaymentInstrument, RefundRequest

from .events import record_application_event
from .models import ServiceApplication

TERMINAL_STATUSES = {
    ServiceApplication.LifecycleStatus.NOT_APPROVED,
    ServiceApplication.LifecycleStatus.CANCELED,
    ServiceApplication.LifecycleStatus.TRANSFERRED,
}
CANCELLABLE_FOR_CANDIDATE = {
    ServiceApplication.LifecycleStatus.AWAITING_PAYMENT,
}
ACTIVE_REFUND_STATUSES = {
    RefundRequest.Status.REQUESTED,
    RefundRequest.Status.APPROVED,
    RefundRequest.Status.EXECUTED,
}


class CancellationError(ValueError):
    """Operação de cancelamento/Lixeira não permitida."""


def _confirmed_instruments(application: ServiceApplication):
    return PaymentInstrument.objects.filter(
        fee_requirement__application=application,
        state__in=[
            PaymentInstrument.State.PAID,
            PaymentInstrument.State.MANUAL_CONFIRMED,
        ],
    )


def _requires_review_instruments(application: ServiceApplication):
    return PaymentInstrument.objects.filter(
        fee_requirement__application=application,
        state=PaymentInstrument.State.REQUIRES_REVIEW,
    )


def _has_valid_active_pix(application: ServiceApplication) -> bool:
    from pix.models import PixPaymentInstrument

    now = timezone.now()
    return PixPaymentInstrument.objects.filter(
        payment_instrument__fee_requirement__application=application,
        payment_instrument__state=PaymentInstrument.State.ACTIVE,
        expires_at__gt=now,
    ).exists()


def _cancel_open_appointments(application: ServiceApplication, actor: Any) -> None:
    from meetings.models import ConsultationMeeting, ProjectScreening
    from meetings.services import ConsultationMeetingService, ProjectScreeningService

    for screening in ProjectScreening.objects.filter(application=application).exclude(
        state__in=[ProjectScreening.State.CANCELED, ProjectScreening.State.COMPLETED]
    ):
        ProjectScreeningService().cancel_screening(
            screening=screening, canceled_by=actor
        )
    for meeting in ConsultationMeeting.objects.filter(application=application).exclude(
        state__in=[
            ConsultationMeeting.State.CANCELED,
            ConsultationMeeting.State.COMPLETED,
        ]
    ):
        ConsultationMeetingService().cancel_consultation(
            meeting=meeting, canceled_by=actor
        )


class ApplicationCancellationService:
    """Encerra formalmente uma inscrição como ``canceled``."""

    def cancel(
        self,
        *,
        application: ServiceApplication,
        actor: Any,
        reason: str,
        by_candidate: bool = False,
    ) -> ServiceApplication:
        reason = (reason or "").strip()
        if not reason:
            raise CancellationError("O motivo do cancelamento é obrigatório.")
        if application.soft_deleted_at is not None:
            raise CancellationError("Inscrições na Lixeira não podem ser canceladas.")

        if by_candidate:
            if application.owner_id != getattr(actor, "pk", None):
                raise CancellationError("Você só pode cancelar a própria inscrição.")
            if application.lifecycle_status not in CANCELLABLE_FOR_CANDIDATE:
                raise CancellationError(
                    "O candidato só pode cancelar inscrições aguardando pagamento."
                )
            if _confirmed_instruments(application).exists():
                raise CancellationError(
                    "Inscrição com pagamento confirmado só pode ser cancelada pela Secretaria."
                )
            if _requires_review_instruments(application).exists():
                raise CancellationError(
                    "Há pagamento em revisão; procure a Secretaria para tratar o caso."
                )
        else:
            from users.models import User
            from users.permissions import assert_no_conflict_of_interest

            if not (
                getattr(actor, "is_superuser", False)
                or getattr(actor, "role", None)
                in {User.Role.SECRETARIAT, User.Role.ADMINISTRATOR}
            ):
                raise CancellationError(
                    "Apenas a Secretaria/Administrador pode cancelar inscrições pagas."
                )
            assert_no_conflict_of_interest(actor, application=application)
            if application.lifecycle_status in TERMINAL_STATUSES:
                raise CancellationError("Inscrições encerradas não podem ser canceladas.")

        # Validação fora da transação: um boleto pago é baixado/persistido mesmo
        # que o cancelamento seja abortado (RN-018).
        assert_open_bank_slips_cancellable(application)

        with transaction.atomic():
            locked = ServiceApplication.objects.select_for_update().get(
                pk=application.pk
            )
            cancel_open_charges(
                locked,
                actor=actor,
                reason=f"Cancelamento formal: {reason}",
            )
            _cancel_open_appointments(locked, actor)
            from audits.services import close_current_submissions

            close_current_submissions(locked)
            locked.lifecycle_status = ServiceApplication.LifecycleStatus.CANCELED
            locked.save(update_fields=["lifecycle_status", "updated_at"])
            record_application_event(
                application=locked,
                event_code="application.canceled",
                actor=actor,
                description=reason,
                metadata={"by_candidate": by_candidate},
            )
        return locked


class ApplicationSoftDeleteService:
    """Envia uma inscrição sem pagamento confirmado para a Lixeira."""

    def send_to_trash(
        self,
        *,
        application: ServiceApplication,
        actor: Any,
        reason: str,
    ) -> ServiceApplication:
        reason = (reason or "").strip()
        if not reason:
            raise CancellationError("O motivo do envio para a Lixeira é obrigatório.")
        if application.soft_deleted_at is not None:
            raise CancellationError("A inscrição já está na Lixeira.")
        if _confirmed_instruments(application).exists():
            raise CancellationError(
                "Inscrições com pagamento confirmado não podem ir para a Lixeira."
            )
        if _requires_review_instruments(application).exists():
            raise CancellationError(
                "Inscrições com instrumento em revisão não podem ir para a Lixeira."
            )
        if RefundRequest.objects.filter(
            application=application, status__in=ACTIVE_REFUND_STATUSES
        ).exists():
            raise CancellationError(
                "Inscrições com devolução ativa ou executada não podem ir para a Lixeira."
            )
        if _has_valid_active_pix(application):
            raise CancellationError(
                "Há Pix ativo dentro da validade; aguarde a expiração ou use o "
                "Cancelamento formal."
            )

        assert_open_bank_slips_cancellable(application)

        with transaction.atomic():
            locked = ServiceApplication.objects.select_for_update().get(
                pk=application.pk
            )
            cancel_open_charges(
                locked,
                actor=actor,
                reason=f"Envio para a Lixeira: {reason}",
            )
            _cancel_open_appointments(locked, actor)
            from audits.services import close_current_submissions

            close_current_submissions(locked)
            locked.soft_deleted_at = timezone.now()
            locked.save(update_fields=["soft_deleted_at", "updated_at"])
            record_application_event(
                application=locked,
                event_code="application.deleted",
                actor=actor,
                description=reason,
            )
        return locked


__all__ = [
    "ApplicationCancellationService",
    "ApplicationSoftDeleteService",
    "CancellationError",
    "ChargeCancelError",
]
