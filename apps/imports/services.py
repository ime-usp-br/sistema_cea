import hashlib
import logging
import re
import secrets
from datetime import timedelta
from typing import Any, NoReturn

from django.conf import settings
from django.core.cache import cache
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from applications.models import ApplicationEvent, ServiceApplication
from payments.services import record_application_event
from users.models import User
from users.permissions import assert_no_conflict_of_interest

from .models import LegacyOwnershipClaim

CODE_LENGTH = 6
CODE_EXPIRATION = timedelta(minutes=10)
MAX_VERIFICATION_ATTEMPTS = 5
ATTEMPT_CACHE_TIMEOUT = 24 * 60 * 60
PROTOCOL_LENGTH = 9

logger = logging.getLogger(__name__)


class LegacyClaimError(ValueError):
    """Erro de domínio para o fluxo de resgate de inscrições legadas."""


class UnknownFeeTypeError(ValueError):
    """Taxa legada não mapeada; o registro deve ser isolado e reportado.

    ``RGN-010`` veda o mapeamento silencioso de taxa desconhecida para
    ``application_fee``. O conversor captura esta falha por registro, mantém a
    inscrição fora do lote e continua os registros posteriores.
    """

    def __init__(self, fee_type: Any) -> None:
        self.fee_type = fee_type
        super().__init__(f"taxa legada desconhecida: {fee_type!r}")


def format_conversion_error(error: dict[str, Any]) -> str:
    """Formata um erro de conversão para o relatório do comando."""
    protocol = error.get("protocol") or "?"
    fee_type = error.get("fee_type")
    detail = (
        f"taxa legada desconhecida {fee_type!r}"
        if fee_type is not None
        else str(error.get("error") or "registro legado inválido")
    )
    return f"{protocol}: {detail}; registro não importado (quarentena)."


def _hash_token(token: str) -> str:
    payload = f"{token}:{settings.SECRET_KEY}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _verify_token(claim: LegacyOwnershipClaim, token: str) -> bool:
    if not claim.verification_token_hash:
        return False
    return secrets.compare_digest(
        claim.verification_token_hash, _hash_token(token)
    )


def _attempt_key(application_id: int, ip: str) -> str:
    return f"legacy_claim:attempts:{ip or 'unknown'}:{application_id}"


def _count_failed_attempts(application_id: int | None, ip: str = "") -> int:
    if application_id is None:
        return 0
    since = timezone.now() - timedelta(seconds=ATTEMPT_CACHE_TIMEOUT)
    events = ApplicationEvent.objects.filter(
        application_id=application_id,
        event_code="claim.verification_failed",
        occurred_at__gte=since,
    )
    if ip:
        events = events.filter(metadata__ip=ip)
    return events.count()


class LegacyClaimService:
    """Serviço de domínio responsável pelo resgate de inscrições legadas."""

    def request_claim(
        self,
        *,
        user: Any,
        protocol: str,
        contact_email_or_tax_id: str,
        ip: str = "",
    ) -> tuple[LegacyOwnershipClaim, str]:
        """Localiza a inscrição importada e envia código de confirmação (RN-037)."""
        protocol_digits = re.sub(r"\D", "", protocol or "")
        identifier = (contact_email_or_tax_id or "").strip()
        if len(protocol_digits) != PROTOCOL_LENGTH:
            raise LegacyClaimError("Informe um protocolo com 9 dígitos.")
        if not identifier:
            raise LegacyClaimError("Informe o e-mail ou CPF/CNPJ cadastrado.")

        with transaction.atomic():
            application = self._find_imported_application(
                protocol_digits, identifier
            )
            if application is None:
                self._raise_not_found(protocol_digits)
            application = ServiceApplication.all_objects.select_for_update().get(
                pk=application.pk
            )
            if application.owner_id is not None:
                raise LegacyClaimError("Esta inscrição já possui um dono vinculado.")
            if self._current_attempts(application.pk, ip) >= MAX_VERIFICATION_ATTEMPTS:
                raise LegacyClaimError(
                    "Limite de tentativas excedido para esta inscrição e origem. "
                    "Procure a secretaria."
                )

            recipient = (
                application.legacy_contact_email or application.contact_email or ""
            ).strip()
            if not recipient:
                raise LegacyClaimError(
                    "Não há e-mail de contato cadastrado para enviar o código."
                )

            self._invalidate_previous_claims(application)

            token = self._generate_code()
            now = timezone.now()
            claim = LegacyOwnershipClaim.objects.create(
                user=user,
                application=application,
                protocol=application.protocol,
                contact_email=recipient,
                contact_tax_id=application.legacy_contact_tax_id,
                status=LegacyOwnershipClaim.Status.CODE_SENT,
                verification_token_hash=_hash_token(token),
                code_expires_at=now + CODE_EXPIRATION,
            )

        self._send_code_email(claim, token)
        return claim, token

    def confirm_claim(
        self,
        *,
        user: Any,
        claim_id: int,
        code: str,
        ip: str = "",
    ) -> LegacyOwnershipClaim:
        """Confirma o código e vincula a inscrição ao usuário (RN-037)."""
        error: str | None = None
        with transaction.atomic():
            try:
                claim = (
                    LegacyOwnershipClaim.objects.select_for_update()
                    .select_related("application")
                    .get(pk=claim_id, user_id=user.pk)
                )
            except LegacyOwnershipClaim.DoesNotExist as exc:
                raise LegacyClaimError(
                    "Solicitação de resgate não encontrada."
                ) from exc

            if claim.status not in {
                LegacyOwnershipClaim.Status.PENDING,
                LegacyOwnershipClaim.Status.CODE_SENT,
            }:
                raise LegacyClaimError(
                    "Esta solicitação de resgate não está ativa."
                )
            if claim.application_id is None:
                raise LegacyClaimError(
                    "A reivindicação não possui inscrição vinculada."
                )

            application = ServiceApplication.all_objects.select_for_update().get(
                pk=claim.application_id
            )
            claim.application = application
            now = timezone.now()

            if application.owner_id is not None:
                error = "Esta inscrição já possui um dono vinculado."
            elif self._current_attempts(application.pk, ip) >= MAX_VERIFICATION_ATTEMPTS:
                self._reject_claim(claim)
                error = (
                    "Limite de tentativas excedido. Solicite atendimento à "
                    "secretaria."
                )
            elif claim.code_expires_at is None or now > claim.code_expires_at:
                claim.status = LegacyOwnershipClaim.Status.REJECTED
                claim.verification_token_hash = None
                claim.code_expires_at = None
                claim.save(
                    update_fields=[
                        "status",
                        "verification_token_hash",
                        "code_expires_at",
                        "updated_at",
                    ]
                )
                error = "O código de verificação expirou."
            elif not _verify_token(claim, (code or "").strip()):
                attempts = self._increment_attempts(application.pk, ip)
                self._record_failed_attempt(claim, ip)
                if attempts >= MAX_VERIFICATION_ATTEMPTS:
                    self._reject_claim(claim)
                    error = (
                        "Limite de tentativas excedido. Solicite atendimento à "
                        "secretaria."
                    )
                else:
                    error = "O código informado está incorreto."
            else:
                application.owner = user
                application.save(update_fields=["owner", "updated_at"])
                claim.status = LegacyOwnershipClaim.Status.VERIFIED
                claim.verified_at = now
                claim.verification_token_hash = None
                claim.code_expires_at = None
                claim.save(
                    update_fields=[
                        "status",
                        "verified_at",
                        "verification_token_hash",
                        "code_expires_at",
                        "updated_at",
                    ]
                )
                record_application_event(
                    application=application,
                    event_code="claim.verified",
                    actor=user,
                    description="Inscrição legada resgatada pelo candidato.",
                    metadata={"claim_id": claim.pk},
                )

        if error is not None:
            raise LegacyClaimError(error)
        return claim

    def manually_approve_claim(
        self,
        *,
        claim: LegacyOwnershipClaim,
        secretariat_user: Any,
        note: str | None = None,
    ) -> LegacyOwnershipClaim:
        """Aprovação manual de resgate pela secretaria (RN-038)."""
        justification = (note or "").strip()
        if not justification:
            raise LegacyClaimError(
                "Informe a justificativa obrigatória para aprovar manualmente."
            )
        with transaction.atomic():
            locked = (
                LegacyOwnershipClaim.objects.select_for_update()
                .select_related("application", "user")
                .get(pk=claim.pk)
            )
            if locked.status not in {
                LegacyOwnershipClaim.Status.PENDING,
                LegacyOwnershipClaim.Status.CODE_SENT,
            }:
                raise LegacyClaimError("Esta solicitação não está pendente de análise.")
            if locked.application_id is None or locked.user_id is None:
                raise LegacyClaimError(
                    "A reivindicação não possui inscrição ou titular vinculado."
                )
            application = ServiceApplication.all_objects.select_for_update().get(
                pk=locked.application_id
            )
            if application.owner_id is not None:
                raise LegacyClaimError("Esta inscrição já possui um dono vinculado.")
            assert_no_conflict_of_interest(
                secretariat_user, application=application, target_user=locked.user
            )

            application.owner = locked.user
            application.save(update_fields=["owner", "updated_at"])
            now = timezone.now()
            locked.status = LegacyOwnershipClaim.Status.MANUALLY_APPROVED
            locked.verified_at = now
            locked.reviewed_by = secretariat_user
            locked.review_note = justification
            locked.verification_token_hash = None
            locked.code_expires_at = None
            locked.save(
                update_fields=[
                    "status",
                    "verified_at",
                    "reviewed_by",
                    "review_note",
                    "verification_token_hash",
                    "code_expires_at",
                    "updated_at",
                ]
            )
            record_application_event(
                application=application,
                event_code="claim.manually_approved",
                actor=secretariat_user,
                description=justification,
                metadata={"claim_id": locked.pk, "target_user_id": locked.user_id},
            )
        return locked

    def reject_claim(
        self,
        *,
        claim: LegacyOwnershipClaim,
        secretariat_user: Any,
        reason: str,
    ) -> LegacyOwnershipClaim:
        """Rejeita uma solicitação de resgate com motivo obrigatório (RN-038)."""
        justification = (reason or "").strip()
        if not justification:
            raise LegacyClaimError("Informe o motivo da rejeição.")
        with transaction.atomic():
            locked = (
                LegacyOwnershipClaim.objects.select_for_update()
                .select_related("application")
                .get(pk=claim.pk)
            )
            if locked.status not in {
                LegacyOwnershipClaim.Status.PENDING,
                LegacyOwnershipClaim.Status.CODE_SENT,
            }:
                raise LegacyClaimError("Esta solicitação não está pendente de análise.")
            locked.status = LegacyOwnershipClaim.Status.REJECTED
            locked.reviewed_by = secretariat_user
            locked.review_note = justification
            locked.verification_token_hash = None
            locked.code_expires_at = None
            locked.save(
                update_fields=[
                    "status",
                    "reviewed_by",
                    "review_note",
                    "verification_token_hash",
                    "code_expires_at",
                    "updated_at",
                ]
            )
            if locked.application_id is not None:
                application = ServiceApplication.all_objects.get(
                    pk=locked.application_id
                )
                record_application_event(
                    application=application,
                    event_code="claim.rejected",
                    actor=secretariat_user,
                    description=justification,
                    metadata={"claim_id": locked.pk},
                )
        return locked

    def link_owner_manually(
        self,
        *,
        application: ServiceApplication,
        actor: Any,
        identifier: str,
        justification: str,
    ) -> ServiceApplication:
        """Vincula manualmente o titular de uma inscrição importada (RN-038)."""
        note = (justification or "").strip()
        lookup = (identifier or "").strip()
        if not lookup:
            raise LegacyClaimError("Informe o e-mail ou Número USP do titular.")
        if not note:
            raise LegacyClaimError("Informe a justificativa da vinculação manual.")

        target = self._resolve_target_user(lookup)
        if target is None:
            raise LegacyClaimError(
                "Titular não encontrado para o e-mail/Número USP informado."
            )

        with transaction.atomic():
            locked = ServiceApplication.all_objects.select_for_update().get(
                pk=application.pk
            )
            if locked.origin != ServiceApplication.Origin.IMPORTED:
                raise LegacyClaimError(
                    "A vinculação manual é exclusiva de inscrições importadas."
                )
            if locked.owner_id is not None:
                raise LegacyClaimError("Esta inscrição já possui um dono vinculado.")
            assert_no_conflict_of_interest(
                actor, application=locked, target_user=target
            )
            locked.owner = target
            locked.save(update_fields=["owner", "updated_at"])
            record_application_event(
                application=locked,
                event_code="claim.manually_linked",
                actor=actor,
                description=note,
                metadata={
                    "target_user_id": target.pk,
                    "identifier": lookup,
                },
            )
        return locked

    # ---- helpers ----

    def _raise_not_found(self, protocol_digits: str) -> NoReturn:
        existing = (
            ServiceApplication.all_objects.filter(protocol=protocol_digits).first()
            if protocol_digits
            else None
        )
        if existing is not None:
            if existing.origin != ServiceApplication.Origin.IMPORTED:
                raise LegacyClaimError(
                    "Esta inscrição foi criada no novo portal e já está "
                    "vinculada a uma conta. Acesse o painel para consultá-la."
                )
            if existing.owner_id is not None:
                raise LegacyClaimError("Esta inscrição já possui um dono vinculado.")
        raise LegacyClaimError(
            "Nenhuma inscrição importada foi encontrada com o protocolo e o "
            "e-mail ou CPF/CNPJ informados. Confira os dados (com ou sem máscara)."
        )

    def _find_imported_application(
        self, protocol_digits: str, identifier: str
    ) -> ServiceApplication | None:
        """Busca indexada exigindo protocolo E (e-mail OU CPF/CNPJ) na mesma inscrição."""
        email_norm = identifier.strip().lower()
        tax_norm = "" if "@" in identifier else re.sub(r"\D", "", identifier)
        if not email_norm and not tax_norm:
            return None

        match = Q(legacy_contact_email_norm=email_norm)
        if tax_norm:
            match |= Q(legacy_tax_id_norm=tax_norm)
        return (
            ServiceApplication.all_objects.filter(
                origin=ServiceApplication.Origin.IMPORTED,
                owner__isnull=True,
                soft_deleted_at__isnull=True,
                protocol=protocol_digits,
            )
            .filter(match)
            .select_related("term")
            .first()
        )

    def _generate_code(self) -> str:
        return f"{secrets.randbelow(10 ** CODE_LENGTH):0{CODE_LENGTH}d}"

    def _invalidate_previous_claims(self, application: ServiceApplication) -> None:
        """Rejeita pedidos de resgate anteriores ainda ativos da mesma inscrição."""
        LegacyOwnershipClaim.objects.filter(
            application=application,
            status__in=[
                LegacyOwnershipClaim.Status.PENDING,
                LegacyOwnershipClaim.Status.CODE_SENT,
            ],
        ).update(
            status=LegacyOwnershipClaim.Status.REJECTED,
            verification_token_hash=None,
            code_expires_at=None,
            updated_at=timezone.now(),
        )

    def _send_code_email(self, claim: LegacyOwnershipClaim, token: str) -> None:
        recipient = (claim.contact_email or "").strip()
        if not recipient:
            raise LegacyClaimError(
                "Não há e-mail de contato cadastrado para enviar o código."
            )
        from notifications.services import NotificationService

        NotificationService().notify_legacy_claim_code(claim=claim, code=token)

    def _resolve_target_user(self, identifier: str) -> User | None:
        user = User.objects.filter(email__iexact=identifier).first()
        if user is not None:
            return user
        digits = re.sub(r"\D", "", identifier)
        if digits:
            return User.objects.filter(codpes=int(digits)).first()
        return None

    def _current_attempts(self, application_id: int, ip: str) -> int:
        key = _attempt_key(application_id, ip)
        try:
            cached = cache.get(key)
        except Exception:  # pragma: no cover - cache indisponível é fail-safe
            logger.exception("Falha ao ler contador de resgate no cache.")
            return _count_failed_attempts(application_id, ip)
        if cached is None:
            return _count_failed_attempts(application_id, ip)
        return int(cached)

    def _increment_attempts(self, application_id: int, ip: str) -> int:
        key = _attempt_key(application_id, ip)
        try:
            cache.add(key, 0, timeout=ATTEMPT_CACHE_TIMEOUT)
            return int(cache.incr(key))
        except Exception:  # pragma: no cover - fallback persistente no banco
            logger.exception("Falha ao incrementar contador de resgate no cache.")
            return _count_failed_attempts(application_id, ip)

    def _reject_claim(self, claim: LegacyOwnershipClaim) -> None:
        claim.status = LegacyOwnershipClaim.Status.REJECTED
        claim.verification_token_hash = None
        claim.code_expires_at = None
        claim.save(
            update_fields=[
                "status",
                "verification_token_hash",
                "code_expires_at",
                "updated_at",
            ]
        )

    def _record_failed_attempt(
        self, claim: LegacyOwnershipClaim, ip: str = ""
    ) -> None:
        if claim.application_id is not None:
            ApplicationEvent.objects.create(
                application_id=claim.application_id,
                event_code="claim.verification_failed",
                actor=claim.user,
                description="Tentativa de verificação de código incorreta.",
                metadata={"claim_id": claim.pk, "ip": ip},
            )
