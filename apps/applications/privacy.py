"""LGPD/DSAR: edição cadastral mediada e anonimização irreversível (RN-040)."""

from __future__ import annotations

import contextlib
import uuid
from decimal import Decimal
from typing import Any

from django.core.files.storage import default_storage
from django.db import transaction
from django.db.models import Q

from files.models import FileAsset
from payments.models import PaymentInstrument

from .events import record_application_event
from .models import ServiceApplication

CONTACT_FIELDS = [
    "researcher_name",
    "contact_email",
    "contact_phone",
    "tax_id",
    "institution_name",
    "course_name",
    "mentor_name",
    "has_whatsapp",
]

TERMINAL_STATUSES = {
    ServiceApplication.LifecycleStatus.APPROVED_AS_PROJECT,
    ServiceApplication.LifecycleStatus.APPROVED_AS_CONSULTATION,
    ServiceApplication.LifecycleStatus.NOT_APPROVED,
    ServiceApplication.LifecycleStatus.TRANSFERRED,
    ServiceApplication.LifecycleStatus.CANCELED,
}

PAID_STATES = {
    PaymentInstrument.State.PAID,
    PaymentInstrument.State.MANUAL_CONFIRMED,
}

ANONYMIZED_NAME = "Titular anonimizado"
_ANONYMIZED_FILE = "arquivo-anonimizado.txt"


class PrivacyError(ValueError):
    """Erro de negócio em operações de privacidade/LGPD."""


def _normalize(value: Any) -> Any:
    if value is None:
        return ""
    if isinstance(value, bool):
        return value
    return str(value).strip()


class ContactUpdateService:
    """Edição cadastral/de contato pela Secretaria, com trilha de auditoria."""

    def update(
        self,
        *,
        application: ServiceApplication,
        actor: Any,
        reason: str,
        data: dict[str, Any],
    ) -> list[str]:
        reason = (reason or "").strip()
        if not reason:
            raise PrivacyError("Informe o motivo da alteração cadastral.")
        changed: list[str] = []
        with transaction.atomic():
            locked = ServiceApplication.objects.select_for_update().get(
                pk=application.pk
            )
            for field in CONTACT_FIELDS:
                if field not in data:
                    continue
                old = getattr(locked, field)
                new = data[field]
                if _normalize(old) == _normalize(new):
                    continue
                setattr(locked, field, new)
                changed.append(field)
            if not changed:
                raise PrivacyError("Nenhum dado cadastral foi alterado.")
            locked.save(update_fields=[*changed, "updated_at"])
            record_application_event(
                application=locked,
                event_code="privacy.contact_updated",
                actor=actor,
                description="Dados cadastrais/de contato atualizados pela Secretaria.",
                metadata={"changed_fields": changed, "reason": reason},
            )
        application.refresh_from_db()
        return changed


class SubjectAnonymizationService:
    """Anonimização irreversível de PII de um titular (RN-040)."""

    def _subject_applications(
        self, application: ServiceApplication
    ) -> list[ServiceApplication]:
        queryset = ServiceApplication.all_objects.filter(pk=application.pk)
        if application.owner_id:
            queryset = ServiceApplication.all_objects.filter(
                Q(pk=application.pk) | Q(owner_id=application.owner_id)
            )
        return list(
            queryset.select_related("owner").prefetch_related(
                "fee_requirements__payment_instruments",
                "refund_requests",
            )
        )

    def assert_anonymizable(self, application: ServiceApplication) -> None:
        applications = self._subject_applications(application)
        active = [
            app
            for app in applications
            if app.soft_deleted_at is None
            and app.lifecycle_status not in TERMINAL_STATUSES
        ]
        if active:
            protocols = ", ".join(app.protocol for app in active)
            raise PrivacyError(
                "Existe fluxo em andamento para o titular "
                f"(inscrições: {protocols}). Conclua ou cancele antes de anonimizar."
            )
        for app in applications:
            if app.soft_deleted_at is not None:
                continue
            for fee in app.fee_requirements.all():
                if fee.is_canceled or fee.is_waived:
                    continue
                paid = any(
                    instrument.state in PAID_STATES
                    for instrument in fee.payment_instruments.all()
                )
                if not paid:
                    raise PrivacyError(
                        "Há pendência financeira em aberto (taxa não quitada)."
                    )
                if any(
                    instrument.state == PaymentInstrument.State.REQUIRES_REVIEW
                    for instrument in fee.payment_instruments.all()
                ):
                    raise PrivacyError(
                        "Há pagamento em revisão; resolva a conciliação antes."
                    )
            if app.refund_requests.filter(
                status__in=[
                    app.refund_requests.model.Status.REQUESTED,
                    app.refund_requests.model.Status.APPROVED,
                ]
            ).exists():
                raise PrivacyError(
                    "Há solicitação de devolução pendente para o titular."
                )

    def _purge_personal_files(
        self, applications: list[ServiceApplication]
    ) -> int:
        assets = FileAsset.objects.filter(
            Q(application__in=applications)
            | Q(application_attachment__application__in=applications)
            | Q(audit_submissions__application__in=applications),
            purpose__in=[
                FileAsset.Purpose.APPLICATION_ATTACHMENT,
                FileAsset.Purpose.DATASET_SUBMISSION,
            ],
        ).distinct()
        removed = 0
        for asset in assets:
            with contextlib.suppress(Exception):
                default_storage.delete(asset.storage_key)
            asset.storage_key = f"anonimizado/{uuid.uuid4().hex}"
            asset.original_filename = _ANONYMIZED_FILE
            asset.content_type = "text/plain"
            asset.sha256_checksum = None
            asset.save(
                update_fields=[
                    "storage_key",
                    "original_filename",
                    "content_type",
                    "sha256_checksum",
                    "updated_at",
                ]
            )
            removed += 1
        return removed

    def _anonymize_user(self, user: Any) -> bool:
        if user is None:
            return False
        user.username = f"anonimizado-{user.pk}"
        user.email = f"anonimizado-{user.pk}@example.invalid"
        user.first_name = ""
        user.last_name = ""
        user.full_name = ""
        user.tax_id = None
        user.is_active = False
        user.set_unusable_password()
        user.save(
            update_fields=[
                "username",
                "email",
                "first_name",
                "last_name",
                "full_name",
                "tax_id",
                "is_active",
                "password",
                "updated_at",
            ]
        )
        return True

    def anonymize(
        self,
        *,
        application: ServiceApplication,
        actor: Any = None,
        reason: str,
        confirm: bool = False,
    ) -> dict[str, Any]:
        reason = (reason or "").strip()
        if not confirm:
            raise PrivacyError("Confirmação explícita é obrigatória para anonimizar.")
        if not reason:
            raise PrivacyError("Informe a fundamentação jurídica/institucional.")
        from users.models import User

        if actor is not None and not (
            getattr(actor, "is_superuser", False)
            or getattr(actor, "role", None) == User.Role.ADMINISTRATOR
        ):
            raise PrivacyError(
                "A anonimização é restrita ao perfil Administrador."
            )
        self.assert_anonymizable(application)

        applications = self._subject_applications(application)
        with transaction.atomic():
            for app in applications:
                app.researcher_name = ANONYMIZED_NAME
                app.contact_email = f"anonimizado-{app.pk}@example.invalid"
                app.contact_phone = None
                app.tax_id = None
                app.legacy_contact_email = None
                app.legacy_contact_tax_id = None
                app.legacy_contact_email_norm = None
                app.legacy_tax_id_norm = None
                app.refund_account_holder_name = None
                app.refund_account_holder_tax_id = None
                app.refund_bank_name = None
                app.refund_branch_number = None
                app.refund_bank_account_number = None
                app.refund_receipt_details = None
                app.is_foreigner_without_cpf = False
                app.save(
                    update_fields=[
                        "researcher_name",
                        "contact_email",
                        "contact_phone",
                        "tax_id",
                        "legacy_contact_email",
                        "legacy_contact_tax_id",
                        "legacy_contact_email_norm",
                        "legacy_tax_id_norm",
                        "refund_account_holder_name",
                        "refund_account_holder_tax_id",
                        "refund_bank_name",
                        "refund_branch_number",
                        "refund_bank_account_number",
                        "refund_receipt_details",
                        "is_foreigner_without_cpf",
                        "updated_at",
                    ]
                )
                record_application_event(
                    application=app,
                    event_code="privacy.data_anonymized",
                    actor=actor,
                    description="PII do titular anonimizada irreversivelmente.",
                    metadata={
                        "reason": reason,
                        "fields": [
                            "researcher_name",
                            "contact_email",
                            "contact_phone",
                            "tax_id",
                            "legacy_contact",
                            "refund_bank_data",
                        ],
                    },
                )
            files_removed = self._purge_personal_files(applications)
            owner = application.owner
            user_anonymized = self._anonymize_user(owner) if owner else False
        return {
            "applications": len(applications),
            "files_removed": files_removed,
            "user_anonymized": user_anonymized,
            "total_preserved": sum(
                (
                    Decimal(str(fee.amount))
                    for app in applications
                    for fee in app.fee_requirements.all()
                ),
                Decimal("0.00"),
            ),
        }
