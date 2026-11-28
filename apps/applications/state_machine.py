"""Dono único das transições de estado da inscrição (T-01.2/DEC-002).

Centraliza ``lifecycle_status``, ``payment_state`` e ``dataset_audit_state``.
Qualquer transição inválida levanta ``InvalidStateTransition`` e não altera o
registro. A trilha é gravada por ``record_application_event``.
"""

from __future__ import annotations

from typing import Any

from django.db import transaction

from .events import record_application_event
from .models import ServiceApplication

_UNSET: Any = object()


class InvalidStateTransition(ValueError):
    """Transição de estado não permitida pela máquina de estados."""


LIFECYCLE_TRANSITIONS: dict[str, set[str]] = {
    "awaiting_payment": {
        "awaiting_payment",
        "awaiting_screening_scheduling",
        "awaiting_consultation_scheduling",
        # Estados preservados por importação legada (RN-039).
        "awaiting_audit_selection",
        "awaiting_dataset_submission",
        "awaiting_dataset_review",
        "awaiting_dataset_correction",
        "awaiting_final_decision",
        "canceled",
        "not_approved",
    },
    "awaiting_screening_scheduling": {
        "awaiting_screening_result",
        "awaiting_audit_selection",
        "awaiting_consultation_scheduling",
        "canceled",
    },
    "awaiting_screening_result": {
        "awaiting_screening_scheduling",
        "awaiting_audit_selection",
        "not_approved",
        "canceled",
    },
    "awaiting_consultation_scheduling": {
        "awaiting_consultation_result",
        "awaiting_screening_scheduling",
        "canceled",
    },
    "awaiting_consultation_result": {
        "awaiting_consultation_scheduling",
        "awaiting_audit_selection",
        "approved_as_consultation",
        "not_approved",
        "canceled",
    },
    "awaiting_audit_selection": {
        "awaiting_dataset_submission",
        "awaiting_final_decision",
        "approved_as_project",
        "approved_as_consultation",
        "not_approved",
        "awaiting_screening_scheduling",
        "awaiting_consultation_scheduling",
        "canceled",
    },
    "awaiting_dataset_submission": {
        "awaiting_dataset_review",
        "awaiting_final_decision",
        "approved_as_project",
        "approved_as_consultation",
        "not_approved",
        "canceled",
        "awaiting_consultation_scheduling",
    },
    "awaiting_dataset_review": {
        "awaiting_dataset_correction",
        "awaiting_final_decision",
        "approved_as_project",
        "approved_as_consultation",
        "not_approved",
        "canceled",
        "awaiting_consultation_scheduling",
    },
    "awaiting_dataset_correction": {
        "awaiting_dataset_review",
        "awaiting_final_decision",
        "approved_as_project",
        "approved_as_consultation",
        "not_approved",
        "canceled",
        "awaiting_consultation_scheduling",
    },
    "awaiting_final_decision": {
        "approved_as_project",
        "approved_as_consultation",
        "not_approved",
        "canceled",
    },
    "approved_as_project": {"canceled"},
    "approved_as_consultation": {"canceled"},
    "not_approved": set(),
    "canceled": set(),
    "transferred": set(),
}

PAYMENT_STATES = frozenset(
    {"pending", "partially_paid", "paid", "partially_refunded", "refunded"}
)
AUDIT_STATES = frozenset(
    {
        "not_required",
        "awaiting_submission",
        "awaiting_review",
        "needs_correction",
        "rejected",
        "approved",
    }
)


class ApplicationStateService:
    """Aplica transições validadas e registra o evento correspondente."""

    def transition(
        self,
        application: ServiceApplication,
        *,
        lifecycle_status: str | None = None,
        payment_state: Any = _UNSET,
        dataset_audit_state: Any = _UNSET,
        actor: Any = None,
        event_code: str | None = None,
        description: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> ServiceApplication:
        updates: list[str] = []

        if lifecycle_status is not None and lifecycle_status != application.lifecycle_status:
            allowed = LIFECYCLE_TRANSITIONS.get(application.lifecycle_status, set())
            if lifecycle_status not in allowed:
                raise InvalidStateTransition(
                    f"Transição {application.lifecycle_status} -> "
                    f"{lifecycle_status} não permitida."
                )
            application.lifecycle_status = lifecycle_status
            updates.append("lifecycle_status")

        if payment_state is not _UNSET:
            if payment_state is not None and payment_state not in PAYMENT_STATES:
                raise InvalidStateTransition(
                    f"payment_state inválido: {payment_state}."
                )
            if application.payment_state != payment_state:
                application.payment_state = payment_state
                updates.append("payment_state")

        if dataset_audit_state is not _UNSET:
            if dataset_audit_state is not None and dataset_audit_state not in AUDIT_STATES:
                raise InvalidStateTransition(
                    f"dataset_audit_state inválido: {dataset_audit_state}."
                )
            if application.dataset_audit_state != dataset_audit_state:
                application.dataset_audit_state = dataset_audit_state
                updates.append("dataset_audit_state")

        if not updates:
            return application

        with transaction.atomic():
            application.save(update_fields=[*updates, "updated_at"])
            if event_code:
                record_application_event(
                    application=application,
                    event_code=event_code,
                    actor=actor,
                    description=description,
                    metadata=metadata,
                )
        return application
