"""LGPD/DSAR: edição cadastral mediada e pseudonimização reversível (RGN-015).

A pseudonimização substitui os valores pessoais de todas as tabelas
inventariadas por tokens estáveis e guarda o payload original cifrado em
``SubjectPseudonym``. A chave nunca é gravada no banco: a versão usada é
persistida no pseudônimo e resolvida em ``settings.PSEUDONYMIZATION_KEYS``.
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
from decimal import Decimal
from functools import partial
from typing import Any

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from django.conf import settings
from django.core.files.storage import default_storage
from django.core.serializers.json import DjangoJSONEncoder
from django.db import transaction
from django.db.models import Q

from audits.models import (
    DatasetAuditResolution,
    DatasetAuditReview,
    DatasetAuditSubmission,
)
from files.models import FileAsset
from files.services import (
    PSEUDONYM_CUSTODY_PREFIX,
    PSEUDONYM_FINAL_PREFIX,
    PSEUDONYM_TEMP_PREFIX,
    cleanup_pseudonymization_residues,
    delete_pseudonymization_temp,
    delete_pseudonymized_custody,
    delete_storage_key,
    finalize_pseudonymized_asset,
    iter_storage_keys,
    read_pseudonymized_custody,
    storage_key_exists,
    storage_key_is_older_than,
    store_pseudonymization_temp,
    store_pseudonymized_custody,
)
from imports.models import LegacyOwnershipClaim
from meetings.models import ConsultationMeeting, ProjectScreening
from notifications.models import NotificationDispatch
from payments.models import (
    FeeRequirement,
    FeeWaiver,
    ManualPaymentConfirmation,
    PaymentInstrument,
    RefundRequest,
)
from pix.models import PixPaymentInstrument, PixWebhookEvent
from users.models import IdentityProviderLink, User

from .events import record_application_event
from .models import (
    ApplicationEvent,
    DataSubjectRequest,
    PseudonymAccessLog,
    ServiceApplication,
    SubjectPseudonym,
)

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

PSEUDONYMIZED_NAME = "Titular pseudonimizado"
PSEUDONYMIZED_TEXT = "[pseudonimizado]"
PSEUDONYMIZED_EMAIL_DOMAIN = "pseudonimizado.invalid"
PSEUDONYM_ALGORITHM = "AES-256-GCM"
_GCM_NONCE_SIZE = 12

logger = logging.getLogger(__name__)


def _delete_custody_keys(custody_keys: list[str]) -> None:
    """Remove custódias antigas somente após o COMMIT.

    Um crash entre o commit e este callback deixa apenas custódias órfãs, que
    ``SubjectAnonymizationService.cleanup_storage_residues`` varre de forma
    idempotente. O payload vigente nunca aponta para uma custódia já removida.
    """
    for custody_key in custody_keys:
        try:
            delete_pseudonymized_custody(custody_key)
        except Exception:  # noqa: BLE001 - órfãs são varridas depois
            logger.exception("Falha ao remover custódia antiga %s.", custody_key)


_APPLICATION_TEXT_FIELDS = [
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
    "institution_name",
    "course_name",
    "mentor_name",
    "project_title",
    "context_summary",
    "general_objectives",
    "variables_and_measurements",
    "contextual_factors",
    "sampling_and_limitations",
    "data_management_plan",
    "expected_results",
    "expected_support",
    "final_decision_note",
    "final_decision_exception_reason",
    "transfer_reason",
]


class PrivacyError(ValueError):
    """Erro de negócio em operações de privacidade/LGPD."""


class PseudonymizationKeyError(PrivacyError):
    """Chave/versão de pseudonimização ausente ou inválida (fail-closed)."""


def _normalize(value: Any) -> Any:
    if value is None:
        return ""
    if isinstance(value, bool):
        return value
    return str(value).strip()


def _decode_key_material(raw: Any) -> bytes:
    """Decodifica base64/hex/texto e exige exatamente 32 bytes (AES-256)."""
    if isinstance(raw, (bytes, bytearray)):
        material = bytes(raw)
    else:
        text = str(raw).strip()
        if text.lower().startswith("base64:"):
            text = text.split(":", 1)[1]
        material = b""
        try:
            material = base64.b64decode(text, validate=True)
        except Exception:  # noqa: BLE001 - tenta o formato urlsafe
            try:
                material = base64.urlsafe_b64decode(text)
            except Exception:  # noqa: BLE001 - tenta hex/texto
                material = b""
        if len(material) != 32:
            try:
                material = bytes.fromhex(text)
            except ValueError:
                material = text.encode("utf-8")
    if len(material) != 32:
        raise PseudonymizationKeyError(
            "A chave de pseudonimização deve ter exatamente 32 bytes (AES-256)."
        )
    return material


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
    """Pseudonimização reversível de PII sob custódia de chave (RN-040/RGN-015)."""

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

    def subject_hash_for(self, application: ServiceApplication) -> str:
        """Identificador estável do titular, sem PII em claro."""
        if application.owner_id:
            return hashlib.sha256(
                f"user:{application.owner_id}".encode()
            ).hexdigest()
        return hashlib.sha256(
            f"application:{application.pk}".encode()
        ).hexdigest()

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
                f"(inscrições: {protocols}). Conclua ou cancele antes de pseudonimizar."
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

    def assert_pseudonymizable(self, application: ServiceApplication) -> None:
        """Alias normativo de ``assert_anonymizable`` (RGN-015)."""
        self.assert_anonymizable(application)

    # ------------------------------------------------------------------
    # Custódia de chave
    # ------------------------------------------------------------------
    def _active_key_version(self) -> str:
        version = str(
            getattr(settings, "PSEUDONYMIZATION_ACTIVE_VERSION", "") or ""
        ).strip()
        if version:
            return version
        if getattr(settings, "APP_ENV", "dev") in {"homolog", "prod"}:
            raise PseudonymizationKeyError(
                "PSEUDONYMIZATION_ACTIVE_VERSION ausente em homolog/prod."
            )
        return "dev"

    def _key_for_version(self, version: str) -> bytes:
        keys = getattr(settings, "PSEUDONYMIZATION_KEYS", {}) or {}
        if isinstance(keys, str):
            try:
                keys = json.loads(keys)
            except ValueError:
                keys = {}
        material = keys.get(str(version)) if isinstance(keys, dict) else None
        if material is None:
            if getattr(settings, "APP_ENV", "dev") in {"homolog", "prod"}:
                raise PseudonymizationKeyError(
                    f"Chave ausente para a versão {version} em homolog/prod."
                )
            material = hashlib.sha256(
                f"dev-pseudonymization:{settings.SECRET_KEY}:{version}".encode()
            ).hexdigest()
        return _decode_key_material(material)

    def _encrypt_payload(
        self, payload: dict[str, Any], subject_hash: str, version: str | None = None
    ) -> tuple[str, str]:
        resolved_version = version or self._active_key_version()
        key = self._key_for_version(resolved_version)
        nonce = os.urandom(_GCM_NONCE_SIZE)
        plaintext = json.dumps(
            payload, cls=DjangoJSONEncoder, ensure_ascii=False
        ).encode("utf-8")
        sealed = AESGCM(key).encrypt(
            nonce, plaintext, subject_hash.encode("utf-8")
        )
        ciphertext = base64.b64encode(nonce + sealed).decode("ascii")
        return resolved_version, ciphertext

    def _decrypt_payload(self, pseudonym: SubjectPseudonym) -> dict[str, Any]:
        key = self._key_for_version(pseudonym.key_version)
        raw = base64.b64decode(pseudonym.ciphertext)
        nonce, sealed = raw[:_GCM_NONCE_SIZE], raw[_GCM_NONCE_SIZE:]
        plaintext = AESGCM(key).decrypt(
            nonce, sealed, pseudonym.subject_hash.encode("utf-8")
        )
        return json.loads(plaintext.decode("utf-8"))

    def _encrypt_bytes(
        self, content: bytes, subject_hash: str, version: str | None = None
    ) -> bytes:
        key = self._key_for_version(version or self._active_key_version())
        nonce = os.urandom(_GCM_NONCE_SIZE)
        return nonce + AESGCM(key).encrypt(
            nonce, content, subject_hash.encode("utf-8")
        )

    def _decrypt_bytes(
        self, content: bytes, subject_hash: str, version: str
    ) -> bytes:
        key = self._key_for_version(version)
        nonce, sealed = content[:_GCM_NONCE_SIZE], content[_GCM_NONCE_SIZE:]
        return AESGCM(key).decrypt(
            nonce, sealed, subject_hash.encode("utf-8")
        )

    def _assert_admin(self, actor: Any) -> None:
        if actor is None:
            raise PrivacyError("Informe o Administrador responsável.")
        if not getattr(actor, "is_active", False):
            raise PrivacyError("O Administrador responsável está inativo.")
        is_admin = getattr(actor, "is_superuser", False) or (
            getattr(actor, "role", None) == User.Role.ADMINISTRATOR
        )
        if not is_admin:
            raise PrivacyError(
                "A pseudonimização e a reidentificação são restritas ao perfil "
                "Administrador."
            )

    # ------------------------------------------------------------------
    # Tokens e scrubbing
    # ------------------------------------------------------------------
    def _email_token(self, kind: str, pk: Any) -> str:
        return f"pseudonimo-{kind}-{pk}@{PSEUDONYMIZED_EMAIL_DOMAIN}"

    def _tax_token(self, pk: Any) -> str:
        return f"PSDO-{pk}"

    def _remember(
        self, originals: dict[str, Any], field: str, current: Any, token: Any
    ) -> None:
        if current is None or current == "":
            return
        if token is not None and current == token:
            return
        if isinstance(current, str) and current.strip() == PSEUDONYMIZED_TEXT:
            return
        if field not in originals:
            originals[field] = current

    def _scrub(
        self, instance: Any, field_tokens: dict[str, Any], originals: dict[str, Any]
    ) -> bool:
        changed: list[str] = []
        for field, token in field_tokens.items():
            current = getattr(instance, field)
            self._remember(originals, field, current, token)
            if current != token:
                setattr(instance, field, token)
                changed.append(field)
        if not changed:
            return False
        update_fields = list(changed)
        model_fields = {field.name for field in instance._meta.fields}
        if "updated_at" in model_fields and "updated_at" not in update_fields:
            update_fields.append("updated_at")
        instance.save(update_fields=update_fields)
        return True

    def _application_tokens(self, app: ServiceApplication) -> dict[str, Any]:
        tokens = {field: PSEUDONYMIZED_TEXT for field in _APPLICATION_TEXT_FIELDS}
        tokens["researcher_name"] = PSEUDONYMIZED_NAME
        tokens["refund_account_holder_name"] = PSEUDONYMIZED_NAME
        tokens["contact_email"] = self._email_token("application", app.pk)
        tokens["legacy_contact_email"] = self._email_token("legacy", app.pk)
        tokens["legacy_contact_email_norm"] = self._email_token("legacy-norm", app.pk)
        tokens["tax_id"] = self._tax_token(app.pk)
        tokens["legacy_contact_tax_id"] = self._tax_token(app.pk)
        tokens["legacy_tax_id_norm"] = self._tax_token(app.pk)
        tokens["refund_account_holder_tax_id"] = self._tax_token(app.pk)
        return tokens

    def _subject_records(
        self, application: ServiceApplication, applications: list[ServiceApplication]
    ) -> dict[str, list[Any]]:
        owner = application.owner
        protocols = [app.protocol for app in applications]
        emails = {app.contact_email for app in applications if app.contact_email}
        tax_ids = {app.tax_id for app in applications if app.tax_id}
        pii_values = {value for value in emails | tax_ids if value}
        if owner is not None:
            emails.add(owner.email)
            pii_values.add(owner.email)
            if owner.tax_id:
                tax_ids.add(owner.tax_id)
                pii_values.add(owner.tax_id)
            for value in (owner.full_name, owner.first_name, owner.last_name):
                if value:
                    pii_values.add(value)

        claim_filter = Q(application__in=applications) | Q(protocol__in=protocols)
        if owner is not None:
            claim_filter |= Q(user=owner)
        if emails:
            claim_filter |= Q(contact_email__in=emails)
        if tax_ids:
            claim_filter |= Q(contact_tax_id__in=tax_ids)
        claims = list(LegacyOwnershipClaim.objects.filter(claim_filter))

        events = list(ApplicationEvent.objects.filter(application__in=applications))
        submissions = list(
            DatasetAuditSubmission.objects.filter(application__in=applications)
        )
        reviews = list(
            DatasetAuditReview.objects.filter(submission__in=submissions)
        )
        resolutions = list(
            DatasetAuditResolution.objects.filter(
                Q(submission__in=submissions) | Q(application__in=applications)
            )
        )
        notifications = list(
            NotificationDispatch.objects.filter(application__in=applications)
        )
        fees = list(FeeRequirement.objects.filter(application__in=applications))
        waivers = list(FeeWaiver.objects.filter(fee_requirement__in=fees))
        instruments = list(
            PaymentInstrument.objects.filter(fee_requirement__in=fees)
        )
        pix_instruments = list(
            PixPaymentInstrument.objects.filter(
                payment_instrument__in=instruments
            )
        )
        pix_references = [item.pix_reference for item in pix_instruments]
        webhooks = list(
            PixWebhookEvent.objects.filter(pix_reference__in=pix_references)
        )
        if pii_values:
            for webhook in PixWebhookEvent.objects.exclude(
                pk__in=[item.pk for item in webhooks]
            ):
                serialized = json.dumps(webhook.raw_payload, cls=DjangoJSONEncoder)
                if any(value in serialized for value in pii_values):
                    webhooks.append(webhook)
        manual_confirmations = list(
            ManualPaymentConfirmation.objects.filter(
                payment_instrument__in=instruments
            )
        )
        refunds = list(RefundRequest.objects.filter(application__in=applications))
        screenings = list(
            ProjectScreening.objects.filter(application__in=applications)
        )
        meetings = list(
            ConsultationMeeting.objects.filter(application__in=applications)
        )
        identity_links = (
            list(IdentityProviderLink.objects.filter(user=owner))
            if owner is not None
            else []
        )
        data_subject_requests = list(
            DataSubjectRequest.objects.filter(application__in=applications)
        )
        assets = list(
            FileAsset.objects.filter(
                Q(application__in=applications)
                | Q(application_attachment__application__in=applications)
                | Q(audit_submissions__application__in=applications)
                | Q(refund_requests__application__in=applications)
            ).distinct()
        )
        return {
            "claims": claims,
            "events": events,
            "submissions": submissions,
            "reviews": reviews,
            "resolutions": resolutions,
            "notifications": notifications,
            "fees": fees,
            "waivers": waivers,
            "pix_instruments": pix_instruments,
            "webhooks": webhooks,
            "manual_confirmations": manual_confirmations,
            "refunds": refunds,
            "screenings": screenings,
            "meetings": meetings,
            "identity_links": identity_links,
            "assets": assets,
            "data_subject_requests": data_subject_requests,
        }

    def _payload_bucket(
        self, payload: dict[str, Any], label: str, pk: Any
    ) -> dict[str, Any]:
        models = payload.setdefault("models", {})
        return models.setdefault(f"{label}:{pk}", {})

    def _scrub_models(
        self,
        *,
        application: ServiceApplication,
        applications: list[ServiceApplication],
        payload: dict[str, Any],
        records: dict[str, list[Any]],
    ) -> bool:
        owner = application.owner
        for app in applications:
            originals = self._payload_bucket(payload, "ServiceApplication", app.pk)
            self._scrub(app, self._application_tokens(app), originals)

        if owner is not None:
            originals = self._payload_bucket(payload, "User", owner.pk)
            self._scrub(
                owner,
                {
                    "username": f"pseudonimo-{owner.pk}",
                    "email": self._email_token("user", owner.pk),
                    "first_name": "",
                    "last_name": "",
                    "full_name": PSEUDONYMIZED_NAME,
                    "tax_id": self._tax_token(owner.pk),
                },
                originals,
            )
            if owner.is_active or owner.has_usable_password():
                owner.is_active = False
                owner.set_unusable_password()
                owner.save(
                    update_fields=["is_active", "password", "updated_at"]
                )

        for link in records["identity_links"]:
            originals = self._payload_bucket(payload, "IdentityProviderLink", link.pk)
            self._scrub(
                link,
                {"external_email": self._email_token("idp", link.pk)},
                originals,
            )

        for claim in records["claims"]:
            originals = self._payload_bucket(payload, "LegacyOwnershipClaim", claim.pk)
            self._scrub(
                claim,
                {
                    "contact_email": self._email_token("claim", claim.pk),
                    "contact_tax_id": self._tax_token(claim.pk),
                    "review_note": PSEUDONYMIZED_TEXT,
                },
                originals,
            )

        for dsar in records["data_subject_requests"]:
            originals = self._payload_bucket(payload, "DataSubjectRequest", dsar.pk)
            self._scrub(
                dsar,
                {
                    "description": PSEUDONYMIZED_TEXT,
                    "mediation_note": PSEUDONYMIZED_TEXT,
                },
                originals,
            )

        for event in records["events"]:
            originals = self._payload_bucket(payload, "ApplicationEvent", event.pk)
            self._scrub(
                event,
                {
                    "description": PSEUDONYMIZED_TEXT,
                    "metadata": {"pseudonimizado": True},
                },
                originals,
            )

        for submission in records["submissions"]:
            originals = self._payload_bucket(
                payload, "DatasetAuditSubmission", submission.pk
            )
            tokens: dict[str, Any] = {"note": PSEUDONYMIZED_TEXT}
            if submission.external_url is not None:
                tokens["external_url"] = (
                    f"https://pseudonimizado.invalid/submissao/{submission.pk}"
                )
            self._scrub(submission, tokens, originals)

        for review in records["reviews"]:
            originals = self._payload_bucket(payload, "DatasetAuditReview", review.pk)
            self._scrub(review, {"note": PSEUDONYMIZED_TEXT}, originals)

        for resolution in records["resolutions"]:
            originals = self._payload_bucket(
                payload, "DatasetAuditResolution", resolution.pk
            )
            self._scrub(resolution, {"note": PSEUDONYMIZED_TEXT}, originals)

        for dispatch in records["notifications"]:
            originals = self._payload_bucket(
                payload, "NotificationDispatch", dispatch.pk
            )
            bcc_token = [
                self._email_token("bcc", f"{dispatch.pk}-{index}")
                for index, _ in enumerate(dispatch.bcc_recipients or [])
            ]
            self._scrub(
                dispatch,
                {
                    "recipient_email": self._email_token("dispatch", dispatch.pk),
                    "bcc_recipients": bcc_token,
                    "rendered_subject": PSEUDONYMIZED_TEXT,
                    "rendered_body": PSEUDONYMIZED_TEXT,
                    "payload": {"pseudonimizado": True},
                },
                originals,
            )

        for fee in records["fees"]:
            originals = self._payload_bucket(payload, "FeeRequirement", fee.pk)
            self._scrub(
                fee,
                {
                    "reason": PSEUDONYMIZED_TEXT,
                    "adjustment_reason": PSEUDONYMIZED_TEXT,
                    "waiver_reason": PSEUDONYMIZED_TEXT,
                    "cancel_reason": PSEUDONYMIZED_TEXT,
                },
                originals,
            )

        for waiver in records["waivers"]:
            originals = self._payload_bucket(payload, "FeeWaiver", waiver.pk)
            self._scrub(
                waiver, {"justification": PSEUDONYMIZED_TEXT}, originals
            )

        for pix in records["pix_instruments"]:
            originals = self._payload_bucket(
                payload, "PixPaymentInstrument", pix.pk
            )
            self._scrub(
                pix,
                {
                    "payer_name": PSEUDONYMIZED_NAME,
                    "payer_tax_id": self._tax_token(pix.pk),
                    "qr_code_payload": PSEUDONYMIZED_TEXT,
                },
                originals,
            )

        for webhook in records["webhooks"]:
            originals = self._payload_bucket(payload, "PixWebhookEvent", webhook.pk)
            self._scrub(
                webhook,
                {
                    "raw_payload": {"pseudonimizado": True},
                    "error_message": PSEUDONYMIZED_TEXT,
                },
                originals,
            )

        for confirmation in records["manual_confirmations"]:
            originals = self._payload_bucket(
                payload, "ManualPaymentConfirmation", confirmation.pk
            )
            self._scrub(
                confirmation, {"note": PSEUDONYMIZED_TEXT}, originals
            )

        for refund in records["refunds"]:
            originals = self._payload_bucket(payload, "RefundRequest", refund.pk)
            self._scrub(
                refund,
                {
                    "reason": PSEUDONYMIZED_TEXT,
                    "note": PSEUDONYMIZED_TEXT,
                    "denial_reason": PSEUDONYMIZED_TEXT,
                },
                originals,
            )

        for screening in records["screenings"]:
            originals = self._payload_bucket(
                payload, "ProjectScreening", screening.pk
            )
            tokens = {"decision_note": PSEUDONYMIZED_TEXT}
            if screening.virtual_link is not None:
                tokens["virtual_link"] = (
                    f"https://pseudonimizado.invalid/triagem/{screening.pk}"
                )
            self._scrub(screening, tokens, originals)

        for meeting in records["meetings"]:
            originals = self._payload_bucket(
                payload, "ConsultationMeeting", meeting.pk
            )
            tokens = {"decision_note": PSEUDONYMIZED_TEXT}
            if meeting.virtual_link is not None:
                tokens["virtual_link"] = (
                    f"https://pseudonimizado.invalid/consulta/{meeting.pk}"
                )
            self._scrub(meeting, tokens, originals)

        return True

    def _pseudonymize_files(
        self,
        *,
        assets: list[FileAsset],
        subject_hash: str,
        payload: dict[str, Any],
        temp_keys: list[str],
        custody_keys: list[str],
        key_version: str,
    ) -> int:
        files_payload = payload.setdefault("files", {})
        pseudonymized = 0
        for asset in assets:
            if asset.storage_key.startswith(
                (PSEUDONYM_FINAL_PREFIX, PSEUDONYM_TEMP_PREFIX)
            ):
                continue
            record = files_payload.get(str(asset.pk))
            if record is None:
                try:
                    with default_storage.open(asset.storage_key, "rb") as handle:
                        original_content = handle.read()
                except Exception:  # noqa: BLE001 - metadados continuam válidos
                    original_content = b""
                custody_version = key_version
                custody_key = store_pseudonymized_custody(
                    subject_hash=subject_hash,
                    asset_id=asset.pk,
                    content=self._encrypt_bytes(
                        original_content, subject_hash, custody_version
                    ),
                )
                custody_keys.append(custody_key)
                files_payload[str(asset.pk)] = {
                    "asset_id": str(asset.pk),
                    "custody_key": custody_key,
                    "key_version": custody_version,
                    "original_storage_key": asset.storage_key,
                    "original_filename": asset.original_filename,
                    "content_type": asset.content_type,
                    "size_bytes": asset.size_bytes,
                }
            replacement = (
                "Conteudo pseudonimizado sob custodia de chave. "
                f"asset={asset.pk}\n"
            ).encode()
            temp_key = store_pseudonymization_temp(
                asset_id=asset.pk, content=replacement
            )
            temp_keys.append(temp_key)
            original_key = asset.storage_key
            asset.storage_key = temp_key
            asset.original_filename = f"arquivo-pseudonimizado-{asset.pk}.txt"
            asset.content_type = "text/plain"
            asset.size_bytes = len(replacement)
            asset.sha256_checksum = hashlib.sha256(replacement).hexdigest()
            asset.save(
                update_fields=[
                    "storage_key",
                    "original_filename",
                    "content_type",
                    "size_bytes",
                    "sha256_checksum",
                    "updated_at",
                ]
            )
            transaction.on_commit(
                partial(
                    finalize_pseudonymized_asset,
                    asset_id=asset.pk,
                    temp_key=temp_key,
                    original_key=original_key,
                )
            )
            pseudonymized += 1
        return pseudonymized

    # ------------------------------------------------------------------
    # Operações de domínio
    # ------------------------------------------------------------------
    def pseudonymize(
        self,
        *,
        application: ServiceApplication,
        actor: Any = None,
        reason: str,
        confirm: bool = False,
        system: bool = False,
    ) -> dict[str, Any]:
        reason = (reason or "").strip()
        if not confirm:
            raise PrivacyError(
                "Confirmação explícita é obrigatória para pseudonimizar."
            )
        if not reason:
            raise PrivacyError("Informe a fundamentação jurídica/institucional.")
        if system:
            # Somente a rotina agendada de retenção (task do beat) usa o modo
            # de sistema; não há endpoint que o exponha.
            if actor is not None:
                raise PrivacyError(
                    "O modo de sistema não admite ator humano."
                )
        else:
            self._assert_admin(actor)
            if (
                application.owner_id
                and getattr(actor, "pk", None) == application.owner_id
            ):
                raise PrivacyError(
                    "O Administrador responsável não pode ser o próprio titular."
                )
        self.assert_anonymizable(application)

        applications = self._subject_applications(application)
        records = self._subject_records(application, applications)
        subject_hash = self.subject_hash_for(application)
        temp_keys: list[str] = []
        custody_keys: list[str] = []
        version = ""
        files_pseudonymized = 0
        created = False
        pseudonym: SubjectPseudonym | None = None
        try:
            with transaction.atomic():
                # Serializa pseudonimização e rotação de chave: a linha do
                # titular é travada (ou criada) dentro da transação, de modo que
                # uma rotação concorrente nunca é revertida por uma leitura
                # obsoleta do payload.
                pseudonym, created = (
                    SubjectPseudonym.objects.select_for_update().get_or_create(
                        subject_hash=subject_hash,
                        defaults={
                            "algorithm": PSEUDONYM_ALGORITHM,
                            "key_version": "",
                            "ciphertext": "",
                        },
                    )
                )
                if created or not pseudonym.ciphertext:
                    payload: dict[str, Any] = {"models": {}, "files": {}}
                    target_version = self._active_key_version()
                else:
                    payload = self._decrypt_payload(pseudonym)
                    # Preserva a versão já rotacionada em vez de reverter para
                    # a versão ativa antiga.
                    target_version = pseudonym.key_version
                self._scrub_models(
                    application=application,
                    applications=applications,
                    payload=payload,
                    records=records,
                )
                files_pseudonymized = self._pseudonymize_files(
                    assets=records["assets"],
                    subject_hash=subject_hash,
                    payload=payload,
                    temp_keys=temp_keys,
                    custody_keys=custody_keys,
                    key_version=target_version,
                )
                version, ciphertext = self._encrypt_payload(
                    payload, subject_hash, version=target_version
                )
                pseudonym.algorithm = PSEUDONYM_ALGORITHM
                pseudonym.key_version = version
                pseudonym.ciphertext = ciphertext
                pseudonym.save(
                    update_fields=[
                        "algorithm",
                        "key_version",
                        "ciphertext",
                        "updated_at",
                    ]
                )
                for app in applications:
                    record_application_event(
                        application=app,
                        event_code="privacy.data_pseudonymized",
                        actor=actor,
                        description=(
                            "PII do titular pseudonimizada sob custódia de chave."
                        ),
                        metadata={
                            "reason": reason,
                            "key_version": version,
                            "subject_hash": subject_hash,
                            "pseudonym_id": pseudonym.pk,
                        },
                    )
        except Exception:
            for temp_key in temp_keys:
                delete_pseudonymization_temp(temp_key)
            for custody_key in custody_keys:
                delete_pseudonymized_custody(custody_key)
            raise

        if pseudonym is None:  # pragma: no cover - guarda defensiva
            raise PrivacyError("Falha ao persistir o pseudônimo do titular.")
        owner = application.owner
        total_preserved = sum(
            (
                Decimal(str(fee.amount))
                for app in applications
                for fee in app.fee_requirements.all()
            ),
            Decimal("0.00"),
        )
        return {
            "applications": len(applications),
            "files_removed": files_pseudonymized,
            "files_pseudonymized": files_pseudonymized,
            "user_anonymized": owner is not None,
            "user_pseudonymized": owner is not None,
            "key_version": version,
            "subject_hash": subject_hash,
            "pseudonym_id": pseudonym.pk,
            "pseudonym_created": created,
            "total_preserved": total_preserved,
        }

    def anonymize(self, **kwargs: Any) -> dict[str, Any]:
        """Compatibilidade: a operação canônica agora é ``pseudonymize``."""
        return self.pseudonymize(**kwargs)

    def reidentify(
        self,
        *,
        application: ServiceApplication,
        actor: Any,
        reason: str,
        dsar_id: str,
        approval_id: str,
    ) -> dict[str, Any]:
        """Recupera o payload original sob autorização e trilha auditada."""
        reason = (reason or "").strip()
        dsar_id = (dsar_id or "").strip()
        approval_id = (approval_id or "").strip()
        if not reason:
            raise PrivacyError("Informe a fundamentação da reidentificação.")
        if not dsar_id:
            raise PrivacyError("Informe o identificador do DSAR.")
        if not approval_id:
            raise PrivacyError("Informe o identificador da aprovação do DSAR.")
        self._assert_admin(actor)

        subject_hash = self.subject_hash_for(application)
        pseudonym = SubjectPseudonym.objects.filter(
            subject_hash=subject_hash
        ).first()
        if pseudonym is None:
            raise PrivacyError("Não há payload pseudonimizado para o titular.")
        payload = self._decrypt_payload(pseudonym)
        with transaction.atomic():
            PseudonymAccessLog.objects.create(
                subject_pseudonym=pseudonym,
                actor=actor,
                action=PseudonymAccessLog.Action.REIDENTIFY,
                reason=reason,
                dsar_id=dsar_id,
                approval_id=approval_id,
            )
            for app in self._subject_applications(application):
                record_application_event(
                    application=app,
                    event_code="privacy.data_reidentified",
                    actor=actor,
                    description="Payload pseudonimizado reidentificado sob DSAR.",
                    metadata={
                        "reason": reason,
                        "dsar_id": dsar_id,
                        "approval_id": approval_id,
                        "key_version": pseudonym.key_version,
                    },
                )
        return payload

    def rotate_keys(
        self,
        *,
        actor: Any,
        reason: str,
        to_version: str | None = None,
        confirm: bool = False,
    ) -> int:
        """Re-cifra os payloads com a versão de chave informada/ativa."""
        reason = (reason or "").strip()
        if not confirm:
            raise PrivacyError("Confirmação explícita é obrigatória para rotacionar.")
        if not reason:
            raise PrivacyError("Informe a fundamentação da rotação de chave.")
        self._assert_admin(actor)
        target_version = (to_version or self._active_key_version()).strip()
        self._key_for_version(target_version)
        rotated = 0
        pseudonym_pks = list(
            SubjectPseudonym.objects.order_by("pk").values_list("pk", flat=True)
        )
        for pseudonym_pk in pseudonym_pks:
            with transaction.atomic():
                pseudonym = SubjectPseudonym.objects.select_for_update().get(
                    pk=pseudonym_pk
                )
                if pseudonym.key_version == target_version:
                    continue
                previous_version = pseudonym.key_version
                payload = self._decrypt_payload(pseudonym)
                old_custody_keys: list[str] = []
                new_custody_keys: list[str] = []
                try:
                    for record in payload.get("files", {}).values():
                        custody_key = record.get("custody_key")
                        if not custody_key:
                            continue
                        record_version = record.get("key_version", previous_version)
                        if record_version == target_version:
                            continue
                        encrypted = read_pseudonymized_custody(custody_key)
                        plaintext = self._decrypt_bytes(
                            encrypted, pseudonym.subject_hash, record_version
                        )
                        new_custody_key = store_pseudonymized_custody(
                            subject_hash=pseudonym.subject_hash,
                            asset_id=record.get("asset_id", "arquivo"),
                            content=self._encrypt_bytes(
                                plaintext, pseudonym.subject_hash, target_version
                            ),
                        )
                        new_custody_keys.append(new_custody_key)
                        record["custody_key"] = new_custody_key
                        record["key_version"] = target_version
                        old_custody_keys.append(custody_key)
                    version, ciphertext = self._encrypt_payload(
                        payload,
                        pseudonym.subject_hash,
                        version=target_version,
                    )
                    pseudonym.key_version = version
                    pseudonym.ciphertext = ciphertext
                    pseudonym.save(
                        update_fields=["key_version", "ciphertext", "updated_at"]
                    )
                    PseudonymAccessLog.objects.create(
                        subject_pseudonym=pseudonym,
                        actor=actor,
                        action=PseudonymAccessLog.Action.KEY_ROTATION,
                        reason=(
                            f"{reason} (v{previous_version} -> v{target_version})"
                        ),
                    )
                except Exception:
                    for new_custody_key in new_custody_keys:
                        delete_pseudonymized_custody(new_custody_key)
                    raise
                # A custódia antiga só pode ser apagada depois do COMMIT: se a
                # transação reverter, o payload vigente continuaria apontando
                # para ela e o conteúdo original ficaria irrecuperável. Um
                # crash antes do callback deixa apenas órfãs, removidas por
                # ``cleanup_storage_residues``.
                if old_custody_keys:
                    transaction.on_commit(
                        partial(_delete_custody_keys, old_custody_keys)
                    )
                rotated += 1
        return rotated

    def cleanup_storage_residues(self, *, min_age_seconds: int = 3600) -> int:
        """Limpeza idempotente de temporários, originais e custódias residuais.

        Reprocessa a troca de chaves após falha parcial (inclusive queda entre o
        commit e o ``on_commit``), removendo o arquivo original com PII e as
        custódias órfãs de rotações interrompidas. Tudo é reprocessável: falhas
        são logadas e uma nova execução volta a tentar.
        """
        cleaned = 0
        referenced_custody: set[str] = set()
        decryption_failed = False
        for pseudonym in SubjectPseudonym.objects.all().iterator():
            try:
                payload = self._decrypt_payload(pseudonym)
            except Exception:  # noqa: BLE001 - não arrisca apagar custódia válida
                decryption_failed = True
                logger.exception(
                    "Não foi possível abrir a custódia %s na limpeza.",
                    pseudonym.pk,
                )
                continue
            for record in (payload.get("files") or {}).values():
                custody_key = record.get("custody_key")
                if custody_key:
                    referenced_custody.add(custody_key)
                asset_id = record.get("asset_id")
                if not asset_id:
                    continue
                asset = FileAsset.objects.filter(pk=asset_id).first()
                if asset is None:
                    continue
                original_key = record.get("original_storage_key")
                # Queda entre o commit e o on_commit: o FileAsset ainda aponta
                # para a chave temporária e o original com PII segue no storage.
                if asset.storage_key.startswith(PSEUDONYM_TEMP_PREFIX):
                    try:
                        if finalize_pseudonymized_asset(
                            asset_id=asset.pk,
                            temp_key=asset.storage_key,
                            original_key=original_key,
                        ):
                            cleaned += 1
                    except Exception:  # noqa: BLE001 - nova execução reprocessa
                        logger.exception(
                            "Falha ao finalizar resíduo do arquivo %s.", asset.pk
                        )
                    continue
                if (
                    original_key
                    and original_key != asset.storage_key
                    and not original_key.startswith(PSEUDONYM_FINAL_PREFIX)
                    and storage_key_exists(original_key)
                    and delete_storage_key(original_key)
                ):
                    cleaned += 1
        if not decryption_failed:
            for storage_key in list(iter_storage_keys(PSEUDONYM_CUSTODY_PREFIX)):
                if storage_key in referenced_custody:
                    continue
                if not storage_key_is_older_than(storage_key, min_age_seconds):
                    continue
                if delete_storage_key(storage_key):
                    cleaned += 1
        cleaned += cleanup_pseudonymization_residues(
            min_age_seconds=min_age_seconds
        )
        return cleaned
