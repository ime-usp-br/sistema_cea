from decimal import Decimal

from django.conf import settings
from django.db import models
from django.db.models import F, Q, Sum


class FeeRequirement(models.Model):
    """Taxa devida por uma inscrição (base do sistema financeiro)."""

    class FeeType(models.TextChoices):
        APPLICATION_FEE = "application_fee", "Taxa de Inscrição"
        PROJECT_FEE = "project_fee", "Taxa de Projeto"
        SUPPLEMENT_FEE = "supplement_fee", "Complemento de Taxa"

    application = models.ForeignKey(
        "applications.ServiceApplication",
        on_delete=models.RESTRICT,
        related_name="fee_requirements",
    )
    fee_type = models.CharField(max_length=30, choices=FeeType.choices)
    base_amount = models.DecimalField(max_digits=10, decimal_places=2)
    adjustment_amount = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("0.00"))
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    adjustment_reason = models.CharField(max_length=255, null=True, blank=True)
    reason = models.CharField(max_length=255)
    is_waived = models.BooleanField(default=False)
    waiver_reason = models.CharField(max_length=255, null=True, blank=True)
    is_canceled = models.BooleanField(default=False)
    canceled_at = models.DateTimeField(null=True, blank=True)
    cancel_reason = models.CharField(max_length=255, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "fee_requirements"
        ordering = ["created_at"]
        constraints = [
            models.CheckConstraint(
                condition=Q(fee_type__in=["application_fee", "project_fee", "supplement_fee"]),
                name="chk_fee_requirements_fee_type",
            ),
            models.CheckConstraint(
                condition=(
                    (Q(is_waived=False) & Q(amount=F("base_amount") + F("adjustment_amount")))
                    | (Q(is_waived=True) & Q(amount=Decimal("0.00")))
                ),
                name="chk_fee_requirements_amount",
            ),
            models.CheckConstraint(
                condition=Q(amount__gte=Decimal("0.00")),
                name="chk_fee_requirements_amount_non_negative",
            ),
            models.CheckConstraint(
                condition=Q(base_amount__gte=Decimal("0.00")),
                name="chk_fee_requirements_base_non_negative",
            ),
            models.UniqueConstraint(
                fields=["application", "fee_type"],
                name="uq_fee_requirements_application_fee_type",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.get_fee_type_display()} R$ {self.amount}"

    @property
    def is_paid(self) -> bool:
        if self.is_canceled:
            return False
        return self.payment_instruments.filter(
            state__in=[PaymentInstrument.State.PAID, PaymentInstrument.State.MANUAL_CONFIRMED]
        ).exists()

    @property
    def paid_amount(self) -> Decimal:
        total = (
            self.payment_instruments.filter(
                state__in=[PaymentInstrument.State.PAID, PaymentInstrument.State.MANUAL_CONFIRMED]
            ).aggregate(total=Sum("amount"))["total"]
            or Decimal("0.00")
        )
        return Decimal(str(total))


class PaymentInstrument(models.Model):
    """Instância/tentativa de pagamento atrelada a uma taxa."""

    class Method(models.TextChoices):
        PIX = "pix", "Pix"
        BANK_SLIP = "bank_slip", "Boleto"
        MANUAL = "manual", "Manual"

    class State(models.TextChoices):
        CREATED = "created", "Criado"
        ACTIVE = "active", "Ativo"
        PAID = "paid", "Pago"
        EXPIRED = "expired", "Expirado"
        CANCELED = "canceled", "Cancelado"
        SUPERSEDED = "superseded", "Substituído"
        FAILED = "failed", "Falhou"
        MANUAL_CONFIRMED = "manual_confirmed", "Confirmado manualmente"
        REQUIRES_REVIEW = "requires_review", "Exige revisão"

    fee_requirement = models.ForeignKey(
        FeeRequirement,
        on_delete=models.RESTRICT,
        related_name="payment_instruments",
    )
    method = models.CharField(max_length=20, choices=Method.choices)
    state = models.CharField(max_length=30, choices=State.choices, default=State.CREATED)
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    expires_at = models.DateTimeField(null=True, blank=True)
    paid_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="payment_instruments",
    )
    superseded_by = models.ForeignKey(
        "self",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="superseded_instruments",
    )
    active_unique_fee_token = models.BigIntegerField(null=True, blank=True, unique=True)
    # Trava de unicidade do instrumento quitado (INV-003). Como o MariaDB 10.5
    # não suporta índice parcial, o valor é ``fee_requirement_id`` apenas nos
    # estados quitados e ``NULL`` nos demais; o índice único do campo garante no
    # máximo um instrumento quitado por taxa.
    settled_unique_lock = models.BigIntegerField(null=True, blank=True, unique=True)
    requires_refund = models.BooleanField(default=False)
    idempotency_key = models.CharField(
        max_length=64, unique=True, null=True, blank=True
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    SETTLED_STATES = (State.PAID, State.MANUAL_CONFIRMED)

    class Meta:
        db_table = "payment_instruments"
        ordering = ["-created_at"]
        constraints = [
            models.CheckConstraint(
                condition=Q(method__in=["pix", "bank_slip", "manual"]),
                name="chk_payment_instruments_method",
            ),
            models.CheckConstraint(
                condition=Q(
                    state__in=[
                        "created",
                        "active",
                        "paid",
                        "expired",
                        "canceled",
                        "superseded",
                        "failed",
                        "manual_confirmed",
                        "requires_review",
                    ]
                ),
                name="chk_payment_instruments_state",
            ),
            models.UniqueConstraint(
                fields=["active_unique_fee_token"],
                name="uq_payment_instruments_active_token",
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        state__in=["created", "active"],
                        active_unique_fee_token=F("fee_requirement_id"),
                    )
                    | Q(
                        ~Q(state__in=["created", "active"]),
                        active_unique_fee_token__isnull=True,
                    )
                ),
                name="chk_payment_instruments_active_token",
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        state__in=["paid", "manual_confirmed"],
                        settled_unique_lock__isnull=False,
                        settled_unique_lock=F("fee_requirement_id"),
                    )
                    | Q(
                        ~Q(state__in=["paid", "manual_confirmed"]),
                        settled_unique_lock__isnull=True,
                    )
                ),
                name="chk_payment_instruments_settled_lock",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.get_method_display()} #{self.pk} ({self.state})"

    def save(self, *args, **kwargs):
        """Mantém ``settled_unique_lock`` coerente com o estado do instrumento.

        A atribuição centralizada evita que qualquer caminho de escrita (serviço,
        importação ou fixture) grave um instrumento quitado sem a trava de
        unicidade por taxa. O índice único e o ``CheckConstraint`` continuam
        sendo a garantia final no banco.
        """
        self.settled_unique_lock = (
            self.fee_requirement_id
            if self.state in self.SETTLED_STATES
            else None
        )
        update_fields = kwargs.get("update_fields")
        if update_fields is not None:
            kwargs["update_fields"] = {*update_fields, "settled_unique_lock"}
        super().save(*args, **kwargs)


class ManualPaymentConfirmation(models.Model):
    """Confirmação administrativa de pagamento manual."""

    payment_instrument = models.OneToOneField(
        PaymentInstrument,
        on_delete=models.CASCADE,
        related_name="manual_confirmation",
    )
    confirmed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="manual_payment_confirmations",
    )
    confirmed_at = models.DateTimeField()
    received_amount = models.DecimalField(
        max_digits=10, decimal_places=2, default=Decimal("0.00")
    )
    note = models.TextField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "manual_payment_confirmations"

    def __str__(self) -> str:
        return f"Confirmação #{self.pk} (instrumento {self.payment_instrument_id})"


class RefundRequest(models.Model):
    """Solicitação de reembolso administrativo."""

    class Status(models.TextChoices):
        REQUESTED = "requested", "Solicitado"
        APPROVED = "approved", "Aprovado"
        EXECUTED = "executed", "Executado"
        DENIED = "denied", "Negado"

    application = models.ForeignKey(
        "applications.ServiceApplication",
        on_delete=models.RESTRICT,
        related_name="refund_requests",
    )
    payment_instrument = models.ForeignKey(
        PaymentInstrument,
        on_delete=models.RESTRICT,
        null=True,
        blank=True,
        related_name="refund_requests",
    )
    status = models.CharField(max_length=30, choices=Status.choices, default=Status.REQUESTED)
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    reason = models.TextField(null=True, blank=True)
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="refund_requests_requested",
    )
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="refund_requests_approved",
    )
    executed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="refund_requests_executed",
    )
    receipt_file_asset = models.ForeignKey(
        "files.FileAsset",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="refund_requests",
    )
    denial_reason = models.TextField(null=True, blank=True)
    denied_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="refund_requests_denied",
    )
    denied_at = models.DateTimeField(null=True, blank=True)
    # Trava de unicidade da solicitação ativa (INV-002/RGN-004). O MariaDB 10.5
    # não suporta índice parcial: o valor é ``application_id`` apenas enquanto a
    # solicitação está ativa (requested/approved) e ``NULL`` quando encerrada.
    active_refund_lock = models.BigIntegerField(null=True, blank=True, unique=True)
    approved_at = models.DateTimeField(null=True, blank=True)
    executed_at = models.DateTimeField(null=True, blank=True)
    note = models.TextField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    ACTIVE_STATES = (Status.REQUESTED, Status.APPROVED)

    class Meta:
        db_table = "refund_requests"
        ordering = ["-created_at"]
        constraints = [
            models.CheckConstraint(
                condition=Q(status__in=["requested", "approved", "executed", "denied"]),
                name="chk_refund_requests_status",
            ),
            models.CheckConstraint(
                condition=Q(amount__gte=Decimal("0.00")),
                name="chk_refund_requests_amount",
            ),
            models.CheckConstraint(
                condition=(
                    Q(status="requested")
                    | Q(status="approved", approved_at__isnull=False)
                    | Q(
                        status="executed",
                        approved_at__isnull=False,
                        executed_at__isnull=False,
                        receipt_file_asset__isnull=False,
                    )
                    | Q(
                        status="denied",
                        denial_reason__isnull=False,
                        denied_at__isnull=False,
                    )
                ),
                name="chk_refund_requests_status_fields",
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        status__in=["requested", "approved"],
                        active_refund_lock=F("application_id"),
                    )
                    | (
                        ~Q(status__in=["requested", "approved"])
                        & Q(active_refund_lock__isnull=True)
                    )
                ),
                name="chk_refund_requests_active_lock",
            ),
        ]

    def __str__(self) -> str:
        return f"Reembolso #{self.pk} ({self.status})"

    def save(self, *args, **kwargs):
        """Mantém ``active_refund_lock`` coerente com o estado da solicitação.

        A atribuição centralizada garante que qualquer caminho de escrita grave
        a trava apenas enquanto a solicitação estiver ativa; o índice único e o
        ``CheckConstraint`` são a garantia final no banco.
        """
        self.active_refund_lock = (
            self.application_id if self.status in self.ACTIVE_STATES else None
        )
        update_fields = kwargs.get("update_fields")
        if update_fields is not None:
            kwargs["update_fields"] = {*update_fields, "active_refund_lock"}
        super().save(*args, **kwargs)


class FeeWaiver(models.Model):
    """Isenção formal e integral de taxa, exclusiva do CEA (INV-001/RGN-003).

    Registra autoridade, valor integral dispensado, justificativa e responsável.
    A mesma isenção reaplicada à mesma taxa atualiza este registro (idempotente),
    em vez de criar duplicatas. Os campos ``percentage``/``amount`` permanecem
    por compatibilidade histórica, mas novas concessões gravam exclusivamente
    ``amount`` igual ao valor integral da taxa e ``percentage`` nulo.
    """

    class Authority(models.TextChoices):
        CEA = "cea", "CEA"

    fee_requirement = models.OneToOneField(
        FeeRequirement,
        on_delete=models.PROTECT,
        related_name="waiver",
    )
    authority = models.CharField(
        max_length=20, choices=Authority.choices, default=Authority.CEA
    )
    percentage = models.DecimalField(
        max_digits=5, decimal_places=2, null=True, blank=True
    )
    amount = models.DecimalField(
        max_digits=10, decimal_places=2, null=True, blank=True
    )
    justification = models.TextField()
    granted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="fee_waivers_granted",
    )
    granted_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "fee_waivers"
        ordering = ["-granted_at"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(authority="cea"),
                name="chk_fee_waivers_authority_cea",
            ),
            models.CheckConstraint(
                condition=models.Q(percentage__isnull=True)
                | models.Q(percentage__gte=0, percentage__lte=100),
                name="chk_fee_waivers_percentage",
            ),
            models.CheckConstraint(
                condition=models.Q(amount__isnull=True) | models.Q(amount__gte=0),
                name="chk_fee_waivers_amount",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(percentage__isnull=False, amount__isnull=True)
                    | models.Q(percentage__isnull=True, amount__isnull=False)
                ),
                name="chk_fee_waivers_single_modality",
            ),
        ]

    def __str__(self) -> str:
        return f"Isenção taxa {self.fee_requirement_id}"
