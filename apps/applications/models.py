from django.conf import settings
from django.db import models
from django.utils import timezone


class ServiceApplicationQuerySet(models.QuerySet):
    def alive(self) -> ServiceApplicationQuerySet:
        return self.filter(soft_deleted_at__isnull=True)


class ServiceApplicationManager(models.Manager["ServiceApplication"]):
    def get_queryset(self) -> ServiceApplicationQuerySet:
        return ServiceApplicationQuerySet(self.model, using=self._db).alive()

    def all_with_deleted(self) -> ServiceApplicationQuerySet:
        return ServiceApplicationQuerySet(self.model, using=self._db)


class CatalogOption(models.Model):
    """Opções de catálogo para campos de múltipla escolha."""

    class Category(models.TextChoices):
        INSTITUTIONAL_TIE = "institutional_tie", "Vínculo com a Instituição"
        PROJECT_PURPOSE = "project_purpose", "Finalidade do projeto"
        KNOWLEDGE_AREA = "knowledge_area", "Área de conhecimento"
        FUNDING_AGENCY = "funding_agency", "Agência financiadora do projeto"

    id = models.SmallAutoField(primary_key=True)
    category = models.CharField(max_length=50, choices=Category.choices)
    code = models.CharField(max_length=50)
    label = models.CharField(max_length=100)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "catalog_options"
        ordering = ["category", "code"]
        constraints = [
            models.UniqueConstraint(
                fields=["category", "code"],
                name="uq_catalog_options_category_code",
            ),
            models.CheckConstraint(
                condition=models.Q(
                    category__in=[
                        "institutional_tie",
                        "project_purpose",
                        "knowledge_area",
                        "funding_agency",
                    ]
                ),
                name="chk_catalog_options_category",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.label} ({self.category})"


class ServiceApplication(models.Model):
    """Tabela central de inscrições."""

    class Modality(models.TextChoices):
        PROJECT = "project", "Projeto"
        CONSULTATION = "consultation", "Consulta"

    class LifecycleStatus(models.TextChoices):
        AWAITING_PAYMENT = "awaiting_payment", "Aguardando pagamento"
        AWAITING_SCREENING_SCHEDULING = "awaiting_screening_scheduling", "Aguardando agendamento da triagem"
        AWAITING_SCREENING_RESULT = "awaiting_screening_result", "Aguardando resultado da triagem"
        AWAITING_CONSULTATION_SCHEDULING = (
            "awaiting_consultation_scheduling",
            "Aguardando agendamento da reunião de consulta",
        )
        AWAITING_CONSULTATION_RESULT = (
            "awaiting_consultation_result",
            "Aguardando resultado da reunião de consulta",
        )
        AWAITING_AUDIT_SELECTION = "awaiting_audit_selection", "Aguardando seleção para auditoria"
        AWAITING_DATASET_SUBMISSION = "awaiting_dataset_submission", "Aguardando envio de dados"
        AWAITING_DATASET_REVIEW = "awaiting_dataset_review", "Aguardando análise de dados"
        AWAITING_DATASET_CORRECTION = "awaiting_dataset_correction", "Aguardando correção de dados"
        AWAITING_FINAL_DECISION = "awaiting_final_decision", "Aguardando parecer final"
        APPROVED_AS_PROJECT = "approved_as_project", "Aprovado como Projeto"
        APPROVED_AS_CONSULTATION = "approved_as_consultation", "Aprovado como Consulta"
        NOT_APPROVED = "not_approved", "Não aprovado"
        TRANSFERRED = "transferred", "Transferida"
        CANCELED = "canceled", "Cancelada"

    class PaymentState(models.TextChoices):
        PENDING = "pending", "Pendente"
        PARTIALLY_PAID = "partially_paid", "Parcialmente pago"
        PAID = "paid", "Pago"
        PARTIALLY_REFUNDED = "partially_refunded", "Parcialmente reembolsado"
        REFUNDED = "refunded", "Reembolsado"

    class DatasetAuditState(models.TextChoices):
        NOT_REQUIRED = "not_required", "Não exigida"
        AWAITING_SUBMISSION = "awaiting_submission", "Aguardando envio"
        AWAITING_REVIEW = "awaiting_review", "Aguardando análise"
        NEEDS_CORRECTION = "needs_correction", "Correção necessária"
        REJECTED = "rejected", "Rejeitada"
        APPROVED = "approved", "Aprovada"

    class Origin(models.TextChoices):
        CREATED_PORTAL = "created_portal", "Criada no portal"
        IMPORTED = "imported", "Importada"

    class FinalDecision(models.TextChoices):
        APPROVED_AS_PROJECT = "approved_as_project", "Aprovado como Projeto"
        APPROVED_AS_CONSULTATION = "approved_as_consultation", "Aprovado como Consulta"
        NOT_APPROVED = "not_approved", "Não aprovado"

    class RefundAccountType(models.TextChoices):
        CHECKING = "checking", "Conta corrente"
        SAVINGS = "savings", "Conta poupança"

    term = models.ForeignKey(
        "terms.AcademicTerm",
        on_delete=models.RESTRICT,
        related_name="applications",
    )
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.RESTRICT,
        null=True,
        blank=True,
        related_name="applications",
    )

    protocol = models.CharField(max_length=9)
    modality = models.CharField(max_length=20, choices=Modality.choices)
    lifecycle_status = models.CharField(
        max_length=60,
        choices=LifecycleStatus.choices,
        default=LifecycleStatus.AWAITING_PAYMENT,
    )
    payment_state = models.CharField(
        max_length=30,
        choices=PaymentState.choices,
        null=True,
        blank=True,
    )

    dataset_audit_required = models.BooleanField(default=False)
    dataset_audit_state = models.CharField(
        max_length=40,
        choices=DatasetAuditState.choices,
        null=True,
        blank=True,
    )

    origin = models.CharField(
        max_length=20,
        choices=Origin.choices,
        default=Origin.CREATED_PORTAL,
    )
    modality_credit_amount = models.DecimalField(max_digits=10, decimal_places=2, default=0)

    transfer_pending = models.BooleanField(default=False)
    transfer_reason = models.TextField(null=True, blank=True)

    researcher_name = models.CharField(max_length=255)
    contact_email = models.EmailField(max_length=255)
    contact_phone = models.CharField(max_length=255, null=True, blank=True)
    has_whatsapp = models.BooleanField(default=False)
    tax_id = models.CharField(max_length=20, null=True, blank=True)

    institution_name = models.CharField(max_length=255, null=True, blank=True)
    course_name = models.CharField(max_length=255, null=True, blank=True)
    mentor_name = models.CharField(max_length=255, null=True, blank=True)

    wants_refund_receipt = models.BooleanField(default=False)
    refund_receipt_details = models.TextField(null=True, blank=True)

    refund_account_holder_name = models.CharField(max_length=255, null=True, blank=True)
    refund_account_holder_tax_id = models.CharField(max_length=20, null=True, blank=True)
    refund_bank_name = models.CharField(max_length=255, null=True, blank=True)
    refund_branch_number = models.CharField(max_length=50, null=True, blank=True)
    refund_bank_account_number = models.CharField(max_length=50, null=True, blank=True)
    refund_bank_account_type = models.CharField(
        max_length=20,
        choices=RefundAccountType.choices,
        null=True,
        blank=True,
    )

    project_title = models.TextField(null=True, blank=True)
    context_summary = models.TextField(null=True, blank=True)
    general_objectives = models.TextField(null=True, blank=True)
    variables_and_measurements = models.TextField(null=True, blank=True)
    contextual_factors = models.TextField(null=True, blank=True)
    sampling_and_limitations = models.TextField(null=True, blank=True)
    data_management_plan = models.TextField(null=True, blank=True)
    expected_results = models.TextField(null=True, blank=True)
    expected_support = models.TextField(null=True, blank=True)
    data_already_collected = models.BooleanField(null=True, blank=True)

    data_use_authorization_accepted = models.BooleanField(null=True, blank=True)
    data_use_authorization_accepted_at = models.DateTimeField(null=True, blank=True)
    data_use_authorization_version = models.CharField(max_length=20, null=True, blank=True)
    data_use_authorization_hash = models.CharField(max_length=64, null=True, blank=True)
    data_use_legal_basis = models.CharField(max_length=255, null=True, blank=True)
    mentor_declaration_accepted = models.BooleanField(null=True, blank=True)

    is_foreigner_without_cpf = models.BooleanField(default=False)
    audit_selection_batch = models.PositiveIntegerField(null=True, blank=True)
    selected_for_audit_at = models.DateTimeField(null=True, blank=True)

    final_decision = models.CharField(
        max_length=40, choices=FinalDecision.choices, null=True, blank=True
    )
    final_decision_note = models.TextField(null=True, blank=True)
    final_decision_recorded_at = models.DateTimeField(null=True, blank=True)
    final_decision_recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="final_decisions_recorded",
    )
    final_decision_divergence_alert = models.BooleanField(default=False)
    final_decision_exception_approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="final_decision_exceptions_approved",
    )
    final_decision_exception_reason = models.TextField(null=True, blank=True)

    legacy_contact_email = models.CharField(max_length=255, null=True, blank=True)
    legacy_contact_tax_id = models.CharField(max_length=20, null=True, blank=True)
    legacy_contact_email_norm = models.CharField(
        max_length=255, null=True, blank=True, db_index=True
    )
    legacy_tax_id_norm = models.CharField(
        max_length=20, null=True, blank=True, db_index=True
    )

    soft_deleted_at = models.DateTimeField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = ServiceApplicationManager()
    all_objects = models.Manager()  # noqa: DJ012 - `objects` deve ser o manager padrão

    class Meta:
        db_table = "service_applications"
        ordering = ["-created_at"]
        base_manager_name = "all_objects"
        indexes = [
            models.Index(fields=["term"], name="idx_svc_applications_term"),
            models.Index(fields=["owner"], name="idx_svc_applications_owner"),
            models.Index(fields=["protocol"], name="idx_svc_applications_protocol"),
            models.Index(
                fields=["term", "lifecycle_status", "created_at"],
                name="idx_svc_apps_term_stat_created",
            ),
            models.Index(
                fields=["soft_deleted_at"], name="idx_svc_apps_soft_deleted"
            ),
        ]
        constraints = [
            models.UniqueConstraint(fields=["protocol"], name="uq_service_applications_protocol"),
            models.CheckConstraint(
                condition=models.Q(modality__in=["project", "consultation"]),
                name="chk_service_applications_modality",
            ),
            models.CheckConstraint(
                condition=models.Q(origin__in=["created_portal", "imported"]),
                name="chk_service_applications_origin",
            ),
            models.CheckConstraint(
                condition=models.Q(modality_credit_amount__gte=0),
                name="chk_service_applications_modality_credit",
            ),
            models.CheckConstraint(
                condition=models.Q(
                    lifecycle_status__in=[
                        "awaiting_payment",
                        "awaiting_screening_scheduling",
                        "awaiting_screening_result",
                        "awaiting_consultation_scheduling",
                        "awaiting_consultation_result",
                        "awaiting_audit_selection",
                        "awaiting_dataset_submission",
                        "awaiting_dataset_review",
                        "awaiting_dataset_correction",
                        "awaiting_final_decision",
                        "approved_as_project",
                        "approved_as_consultation",
                        "not_approved",
                        "transferred",
                        "canceled",
                    ]
                ),
                name="chk_service_applications_lifecycle",
            ),
            models.CheckConstraint(
                condition=models.Q(payment_state__isnull=True)
                | models.Q(
                    payment_state__in=[
                        "pending",
                        "partially_paid",
                        "paid",
                        "partially_refunded",
                        "refunded",
                    ]
                ),
                name="chk_service_applications_payment_state",
            ),
            models.CheckConstraint(
                condition=models.Q(dataset_audit_state__isnull=True)
                | models.Q(
                    dataset_audit_state__in=[
                        "not_required",
                        "awaiting_submission",
                        "awaiting_review",
                        "needs_correction",
                        "rejected",
                        "approved",
                    ]
                ),
                name="chk_service_applications_audit_state",
            ),
            models.CheckConstraint(
                condition=models.Q(final_decision__isnull=True)
                | models.Q(
                    final_decision__in=[
                        "approved_as_project",
                        "approved_as_consultation",
                        "not_approved",
                    ]
                ),
                name="chk_service_applications_final_decision",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.protocol} - {self.get_modality_display()}"

    def soft_delete(self) -> None:
        self.soft_deleted_at = timezone.now()
        self.save(update_fields=["soft_deleted_at", "updated_at"])

    def restore(self) -> None:
        self.soft_deleted_at = None
        self.save(update_fields=["soft_deleted_at", "updated_at"])


class ApplicationCatalogSelection(models.Model):
    """Relaciona inscrições com opções de catálogo."""

    application = models.ForeignKey(
        ServiceApplication,
        on_delete=models.CASCADE,
        related_name="catalog_selections",
    )
    option = models.ForeignKey(
        CatalogOption,
        on_delete=models.RESTRICT,
        related_name="application_selections",
    )
    other_text = models.CharField(max_length=255, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "application_catalog_selections"
        constraints = [
            models.UniqueConstraint(
                fields=["application", "option"],
                name="uq_application_catalog_selections",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.application_id} - {self.option}"


class ApplicationAttachment(models.Model):
    """Anexos manuais de inscrição."""

    application = models.ForeignKey(
        ServiceApplication,
        on_delete=models.CASCADE,
        related_name="attachments",
    )
    file_asset = models.ForeignKey(
        "files.FileAsset",
        on_delete=models.CASCADE,
        related_name="application_attachment",
    )
    description = models.CharField(max_length=255, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "application_attachments"
        constraints = [
            models.UniqueConstraint(
                fields=["file_asset"],
                name="uq_application_attachments_file",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.application_id} - {self.file_asset_id}"


class ApplicationEvent(models.Model):
    """Trilha de auditoria de eventos de uma inscrição."""

    application = models.ForeignKey(
        ServiceApplication,
        on_delete=models.PROTECT,
        related_name="events",
    )
    event_code = models.CharField(max_length=100)
    description = models.TextField(null=True, blank=True)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="application_events",
    )
    metadata = models.JSONField(null=True, blank=True)
    occurred_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "application_events"
        ordering = ["-occurred_at"]
        indexes = [
            models.Index(
                fields=["application", "occurred_at"],
                name="idx_app_events_app_occurred",
            ),
            models.Index(
                fields=["event_code", "occurred_at"],
                name="idx_app_events_code_occurred",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.application_id} - {self.event_code}"


class SubjectPseudonym(models.Model):
    """Payload original de PII cifrado sob custódia de chave (RGN-015).

    A chave nunca é persistida no banco: ``key_version`` referencia uma entrada
    de ``settings.PSEUDONYMIZATION_KEYS`` (env/secret manager). O
    ``subject_hash`` é o identificador estável do titular e garante a
    idempotência da pseudonimização.
    """

    class Algorithm(models.TextChoices):
        AES_256_GCM = "AES-256-GCM", "AES-256-GCM"

    subject_hash = models.CharField(max_length=64, unique=True)
    algorithm = models.CharField(
        max_length=30,
        choices=Algorithm.choices,
        default=Algorithm.AES_256_GCM,
    )
    key_version = models.CharField(max_length=50)
    ciphertext = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "subject_pseudonyms"
        ordering = ["-created_at"]
        indexes = [
            models.Index(
                fields=["key_version"], name="idx_subject_pseudonyms_version"
            ),
        ]

    def __str__(self) -> str:
        return f"Pseudônimo {self.subject_hash[:12]} (v{self.key_version})"


class PseudonymAccessLog(models.Model):
    """Trilha de acesso ao payload pseudonimizado (RGN-015/DSAR)."""

    class Action(models.TextChoices):
        REIDENTIFY = "reidentify", "Reidentificação"
        KEY_ROTATION = "key_rotation", "Rotação de chave"

    subject_pseudonym = models.ForeignKey(
        SubjectPseudonym,
        on_delete=models.PROTECT,
        related_name="access_logs",
    )
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="pseudonym_access_logs",
    )
    action = models.CharField(max_length=30, choices=Action.choices)
    reason = models.TextField()
    dsar_id = models.CharField(max_length=100, null=True, blank=True)
    approval_id = models.CharField(max_length=100, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "pseudonym_access_logs"
        ordering = ["-created_at"]
        indexes = [
            models.Index(
                fields=["subject_pseudonym", "created_at"],
                name="idx_pseudo_logs_subj_created",
            ),
            models.Index(
                fields=["actor", "created_at"],
                name="idx_pseudo_logs_actor_created",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.action} {self.subject_pseudonym_id}"


class DataAccessLog(models.Model):
    """Registro de leitura docente para monitoramento de enumeração (RGN-002).

    Guarda apenas identificadores pseudonimizados (hash) de IP e user-agent;
    nomes e e-mails nunca são copiados para esta trilha. A retenção e a
    anonimização são aplicadas por ``purge_data_access_logs_task``.
    """

    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="data_access_logs",
    )
    object_type = models.CharField(max_length=100)
    object_id = models.CharField(max_length=64)
    path = models.CharField(max_length=500)
    ip_hash = models.CharField(max_length=64, null=True, blank=True)
    user_agent_hash = models.CharField(max_length=64, null=True, blank=True)
    anonymized_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "data_access_logs"
        ordering = ["-created_at"]
        indexes = [
            models.Index(
                fields=["actor", "created_at"],
                name="idx_access_logs_actor_created",
            ),
            models.Index(
                fields=["object_type", "object_id"],
                name="idx_access_logs_object",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.actor_id} - {self.object_type}:{self.object_id}"


class DataSubjectRequest(models.Model):
    """Pedido de titular (DSAR) mediado por pessoa designada (RGN-015).

    O pedido é aberto pelo próprio titular ou pela Secretaria e somente é
    atendido após mediação humana registrada em ``privacy.dsar_mediated``.
    A descrição e a nota de mediação podem conter PII e por isso entram no
    inventário de pseudonimização.
    """

    class RequestType(models.TextChoices):
        CONFIRMATION = "confirmation", "Confirmação de tratamento"
        ACCESS = "access", "Acesso aos dados"
        CORRECTION = "correction", "Correção de dados"
        ANONYMIZATION = "anonymization", "Pseudonimização/anonimização"
        DELETION = "deletion", "Eliminação"
        PORTABILITY = "portability", "Portabilidade"
        INFORMATION = "information", "Informação sobre compartilhamento"

    class Status(models.TextChoices):
        REQUESTED = "requested", "Solicitado"
        UNDER_REVIEW = "under_review", "Em análise"
        FULFILLED = "fulfilled", "Atendido"
        DENIED = "denied", "Negado"

    application = models.ForeignKey(
        ServiceApplication,
        on_delete=models.PROTECT,
        related_name="data_subject_requests",
    )
    requester = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="data_subject_requests",
    )
    request_type = models.CharField(max_length=30, choices=RequestType.choices)
    description = models.TextField()
    status = models.CharField(
        max_length=30, choices=Status.choices, default=Status.REQUESTED
    )
    mediated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="mediated_data_subject_requests",
    )
    mediation_note = models.TextField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "data_subject_requests"
        ordering = ["-created_at"]
        indexes = [
            models.Index(
                fields=["application", "status", "created_at"],
                name="idx_dsar_app_status_created",
            ),
            models.Index(
                fields=["requester", "created_at"],
                name="idx_dsar_requester_created",
            ),
        ]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(
                    request_type__in=[
                        "confirmation",
                        "access",
                        "correction",
                        "anonymization",
                        "deletion",
                        "portability",
                        "information",
                    ]
                ),
                name="chk_dsar_request_type",
            ),
            models.CheckConstraint(
                condition=models.Q(
                    status__in=[
                        "requested",
                        "under_review",
                        "fulfilled",
                        "denied",
                    ]
                ),
                name="chk_dsar_status",
            ),
        ]

    def __str__(self) -> str:
        return f"DSAR {self.pk} - {self.application_id} ({self.status})"


class RetentionExecutionLog(models.Model):
    """Registro de execução da política de retenção (RGN-015/RRS-005).

    Comprova que a PII vencida foi pseudonimizada sem eliminar o lastro
    contábil. Não guarda PII: apenas contagens, categorias e protocolos.
    """

    class Category(models.TextChoices):
        PII = "pii", "Dados pessoais"
        ACCOUNTING = "accounting", "Contábil"

    category = models.CharField(
        max_length=20, choices=Category.choices, default=Category.PII
    )
    task_name = models.CharField(
        max_length=100, default="applications.tasks.apply_retention_policy_task"
    )
    evaluated_applications = models.PositiveIntegerField(default=0)
    pseudonymized_applications = models.PositiveIntegerField(default=0)
    preserved_accounting_records = models.PositiveIntegerField(default=0)
    details = models.JSONField(null=True, blank=True)
    executed_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "retention_execution_logs"
        ordering = ["-executed_at"]
        indexes = [
            models.Index(
                fields=["category", "executed_at"],
                name="idx_retention_logs_category",
            ),
        ]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(category__in=["pii", "accounting"]),
                name="chk_retention_logs_category",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.category} {self.executed_at:%Y-%m-%d %H:%M}"
