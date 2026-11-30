from django.conf import settings
from django.contrib.auth.models import AbstractUser
from django.db import models
from django.utils import timezone


class User(AbstractUser):
    """Custom user model for the USP Starter Kit.

    Starting a project with a custom user model is a Django best practice:
    it allows future fields (e.g. numero_usp) to be added without the
    painful migration required to swap the default user model later.
    """

    class Role(models.TextChoices):
        CANDIDATE = "candidate", "Candidato"
        TEACHER = "teacher", "Docente"
        SECRETARIAT = "secretariat", "Secretaria"
        ADMINISTRATOR = "administrator", "Administrador"

    full_name = models.CharField(max_length=255, blank=True, default="")
    tax_id = models.CharField(max_length=20, unique=True, null=True, blank=True)
    codpes = models.IntegerField(unique=True, null=True, blank=True)
    is_email_verified = models.BooleanField(default=False)
    email_verified_at = models.DateTimeField(null=True, blank=True)
    role = models.CharField(
        max_length=20,
        choices=Role.choices,
        default=Role.CANDIDATE,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    email = models.EmailField(max_length=255, unique=True)

    class Meta:
        db_table = "users"


class EmailVerificationToken(models.Model):
    """Token de confirmação de e-mail do cadastro de candidato externo (D8).

    Guarda apenas o hash do token (nunca o valor puro), seguindo o padrão do
    fluxo de resgate de inscrições (``apps/imports/services.py``).
    """

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="email_verification_tokens",
    )
    token_hash = models.CharField(max_length=255, unique=True)
    expires_at = models.DateTimeField()
    used_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "email_verification_tokens"
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["user"], name="idx_email_verif_tokens_user"),
        ]

    def __str__(self) -> str:
        return f"Token de verificação do usuário {self.user_id}"


class IdentityProviderLink(models.Model):
    """Vínculo de métodos de autenticação ao usuário (Login Híbrido)."""

    class Provider(models.TextChoices):
        LOCAL = "local", "Local"
        USP_SENHA_UNICA = "usp_senha_unica", "Senha Única USP"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="identity_provider_links",
    )
    provider = models.CharField(max_length=50, choices=Provider.choices)
    external_id = models.CharField(max_length=255)
    external_email = models.EmailField(max_length=255, null=True, blank=True)
    linked_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "identity_provider_links"
        constraints = [
            models.UniqueConstraint(
                fields=["provider", "external_id"],
                name="uq_identity_provider_links_external",
            ),
            models.UniqueConstraint(
                fields=["user", "provider"],
                name="uq_identity_provider_links_user_provider",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.user_id} - {self.provider} ({self.external_id})"


class AdminCodpesApproval(models.Model):
    """Aprovação com segundo fator para promoção de um ``codpes`` a Administrador.

    Nenhuma promoção por ``ADMIN_CODPES`` ocorre no login sem um registro
    ativo aqui (RGN-011). O segundo fator não é MFA global: é uma aprovação
    verificável emitida fora da sessão do candidato à promoção, assinada por
    outro Administrador ou lastreada em token administrativo de uso único.
    """

    class SecondFactorKind(models.TextChoices):
        OUT_OF_BAND = "out_of_band", "Aprovação fora de banda"
        ADMIN_SIGNATURE = "admin_signature", "Assinatura de Administrador"
        ADMIN_TOKEN = "admin_token", "Token administrativo de uso único"

    codpes = models.IntegerField()
    approver = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="admin_codpes_approvals",
    )
    second_factor_kind = models.CharField(
        max_length=32, choices=SecondFactorKind.choices
    )
    second_factor_hash = models.CharField(max_length=128)
    payload_hash = models.CharField(max_length=64, blank=True, default="")
    reason = models.CharField(max_length=255, blank=True, default="")
    approved_at = models.DateTimeField(default=timezone.now)
    expires_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "admin_codpes_approvals"
        ordering = ["-approved_at"]
        indexes = [
            models.Index(
                fields=["codpes", "expires_at"],
                name="idx_admin_approval_codpes_exp",
            ),
        ]

    def __str__(self) -> str:
        return f"Aprovação {self.codpes} por {self.approver_id}"

    @property
    def is_active(self) -> bool:
        now = timezone.now()
        return self.approved_at <= now < self.expires_at


class SecurityAccessLog(models.Model):
    """Trilha de segurança de promoções, aprovações e acessos privilegiados.

    Retenção de 365 dias (``SECURITY_ACCESS_LOG_RETENTION_DAYS``), acesso
    restrito a Administrador. O corpo dos eventos nunca inclui nome ou e-mail
    completo do titular (RGN-011).
    """

    class Event(models.TextChoices):
        PROMOTION_DENIED = "promotion_denied", "Promoção negada"
        PROMOTION_GRANTED = "promotion_granted", "Promoção concedida"
        APPROVAL_CREATED = "approval_created", "Aprovação criada"
        PRIVILEGED_ACCESS = "privileged_access", "Acesso privilegiado"
        ANOMALOUS_ACCESS = "anomalous_access", "Acesso privilegiado anômalo"
        BOOT_VERIFIED = "boot_verified", "Verificação de boot"

    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name="security_access_logs",
        null=True,
        blank=True,
    )
    event = models.CharField(max_length=32, choices=Event.choices)
    codpes = models.IntegerField(null=True, blank=True)
    path = models.CharField(max_length=255, blank=True, default="")
    method = models.CharField(max_length=10, blank=True, default="")
    ip_address = models.CharField(max_length=64, blank=True, default="")
    detail = models.CharField(max_length=255, blank=True, default="")
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = "security_access_logs"
        ordering = ["-created_at"]
        indexes = [
            models.Index(
                fields=["actor", "created_at"],
                name="idx_sec_access_actor_created",
            ),
            models.Index(
                fields=["event", "created_at"],
                name="idx_sec_access_event_created",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.event} ({self.actor_id})"
