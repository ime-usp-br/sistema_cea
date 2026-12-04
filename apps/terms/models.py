from datetime import date
from typing import Any

from django.conf import settings
from django.core.cache import cache
from django.db import models, transaction

CURRENT_TERM_CACHE_KEY = "cea:academic_term:current"
TERMS_LIST_CACHE_KEY = "cea:academic_term:list:v2"


class TermSelectionError(ValueError):
    """Erro de domínio da escolha e da prorrogação de semestre (RGN-007)."""


class AcademicTerm(models.Model):
    """Representa períodos letivos."""

    class Period(models.TextChoices):
        FIRST = "first", "Primeiro Semestre"
        SECOND = "second", "Segundo Semestre"

    year = models.SmallIntegerField()
    period = models.CharField(max_length=10, choices=Period.choices)
    is_current = models.BooleanField(default=False)
    current_unique_lock = models.SmallIntegerField(null=True, blank=True, unique=True)
    teaching_start_date = models.DateField(null=True, blank=True)
    teaching_end_date = models.DateField(null=True, blank=True)
    submission_start_date = models.DateField(null=True, blank=True)
    submission_end_date = models.DateField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "academic_terms"
        ordering = ["-year", "period"]
        constraints = [
            models.UniqueConstraint(
                fields=["year", "period"],
                name="uq_academic_terms_year_period",
            ),
            models.CheckConstraint(
                condition=models.Q(period__in=["first", "second"]),
                name="chk_academic_terms_period",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(is_current=True, current_unique_lock=1)
                    | models.Q(is_current=False, current_unique_lock__isnull=True)
                ),
                name="chk_academic_terms_current_lock",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(teaching_start_date__isnull=True)
                    | models.Q(teaching_end_date__isnull=True)
                    | models.Q(teaching_end_date__gte=models.F("teaching_start_date"))
                ),
                name="chk_academic_terms_teaching_interval",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(submission_start_date__isnull=True)
                    | models.Q(submission_end_date__isnull=True)
                    | models.Q(
                        submission_end_date__gte=models.F("submission_start_date")
                    )
                ),
                name="chk_academic_terms_submission_interval",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.year} - {self.get_period_display()}"

    @classmethod
    def current(cls) -> AcademicTerm | None:
        """Semestre vigente: o mais recente, salvo escolha registrada (RGN-007).

        ``is_current`` só prevalece quando existe um ``TermSelectionLog`` com
        motivo e, se manual, com ator identificado. Sem esse registro, vale o
        período cronologicamente mais recente (maior ``year`` e, no ano,
        ``second`` > ``first``).
        """
        cached = cache.get(CURRENT_TERM_CACHE_KEY)
        if cached is not None:
            return cached
        latest = cls.objects.order_by("-year", "-period").first()
        selected = cls.objects.filter(is_current=True).first()
        term = latest
        if selected is not None and cls._has_registered_selection(selected):
            term = selected
        cache.set(CURRENT_TERM_CACHE_KEY, term, timeout=300)
        return term

    @staticmethod
    def _has_registered_selection(term: AcademicTerm) -> bool:
        log = (
            TermSelectionLog.objects.filter(
                term=term, action=TermSelectionLog.Action.SET_CURRENT
            )
            .order_by("-created_at")
            .first()
        )
        if log is None or not log.reason.strip():
            return False
        return not log.manual or log.actor_id is not None

    @classmethod
    def cached_list(cls) -> list[AcademicTerm]:
        """Lista de períodos em cache (RN-036/PERF-008).

        A invalidação ocorre no ``post_save``/``post_delete`` de
        ``AcademicTerm`` (``apps/terms/signals.py``); não há hard delete em
        operação normal, mas o sinal cobre testes e importações.
        """
        cached = cache.get(TERMS_LIST_CACHE_KEY)
        if cached is not None:
            return list(cached)
        terms: list[AcademicTerm] = list(
            cls.objects.order_by("-year", "-period")
        )
        cache.set(TERMS_LIST_CACHE_KEY, terms, timeout=300)
        return terms

    @classmethod
    def latest(cls) -> AcademicTerm | None:
        """Sinônimo de :meth:`current`, usado como default do formulário."""
        return cls.current()

    @classmethod
    def set_current(
        cls,
        term: AcademicTerm,
        *,
        actor: Any = None,
        reason: str = "",
        manual: bool = False,
    ) -> AcademicTerm:
        """Marca ``term`` como vigente e registra ator, motivo e alerta.

        A escolha manual exige ator e motivo. Escolher um período que não seja
        o cronologicamente mais recente sempre gera alerta no registro.
        """
        reason = (reason or "").strip()
        if not reason:
            raise TermSelectionError(
                "Informe o motivo da escolha do semestre vigente."
            )
        if manual and actor is None:
            raise TermSelectionError(
                "A escolha manual de semestre exige um ator identificado."
            )
        latest = cls.objects.order_by("-year", "-period").first()
        was_latest = latest is not None and latest.pk == term.pk
        with transaction.atomic():
            cls.objects.exclude(pk=term.pk).filter(is_current=True).update(
                is_current=False, current_unique_lock=None
            )
            term.is_current = True
            term.current_unique_lock = 1
            term.save(update_fields=["is_current", "current_unique_lock", "updated_at"])
            TermSelectionLog.objects.create(
                term=term,
                actor=actor,
                reason=reason,
                manual=manual,
                action=TermSelectionLog.Action.SET_CURRENT,
                was_latest=was_latest,
                alert=not was_latest,
                previous_submission_end_date=term.submission_end_date,
                new_submission_end_date=term.submission_end_date,
            )
        cache.delete(CURRENT_TERM_CACHE_KEY)
        return term

    def extend_submission_window(
        self,
        *,
        new_end_date: date | None,
        actor: Any,
        reason: str,
    ) -> AcademicTerm:
        """Prorroga a janela de inscrições com motivo e alerta registrados."""
        reason = (reason or "").strip()
        if not reason:
            raise TermSelectionError("Informe o motivo da prorrogação.")
        if actor is None:
            raise TermSelectionError(
                "A prorrogação da janela exige um ator identificado."
            )
        if new_end_date is None:
            raise TermSelectionError("Informe a nova data final das inscrições.")
        if (
            self.submission_end_date is not None
            and new_end_date <= self.submission_end_date
        ):
            raise TermSelectionError(
                "A prorrogação deve estender a data final atual das inscrições."
            )
        if (
            self.submission_start_date is not None
            and new_end_date < self.submission_start_date
        ):
            raise TermSelectionError(
                "A data final da prorrogação não pode ser anterior à data inicial."
            )
        previous_end = self.submission_end_date
        latest = type(self).objects.order_by("-year", "-period").first()
        was_latest = latest is not None and latest.pk == self.pk
        with transaction.atomic():
            self.submission_end_date = new_end_date
            self.save(update_fields=["submission_end_date", "updated_at"])
            TermSelectionLog.objects.create(
                term=self,
                actor=actor,
                reason=reason,
                manual=True,
                action=TermSelectionLog.Action.EXTEND_WINDOW,
                was_latest=was_latest,
                alert=True,
                previous_submission_end_date=previous_end,
                new_submission_end_date=new_end_date,
            )
        cache.delete(CURRENT_TERM_CACHE_KEY)
        return self


class TermSelectionLog(models.Model):
    """Trilha das escolhas manuais de vigência e das prorrogações de janela."""

    class Action(models.TextChoices):
        SET_CURRENT = "set_current", "Definição do semestre vigente"
        EXTEND_WINDOW = "extend_window", "Prorrogação da janela de inscrições"

    term = models.ForeignKey(
        "AcademicTerm",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="selection_logs",
    )
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="term_selection_logs",
    )
    action = models.CharField(max_length=30, choices=Action.choices)
    reason = models.TextField()
    manual = models.BooleanField(default=False)
    was_latest = models.BooleanField(default=True)
    alert = models.BooleanField(default=False)
    previous_submission_end_date = models.DateField(null=True, blank=True)
    new_submission_end_date = models.DateField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "term_selection_logs"
        ordering = ["-created_at"]
        indexes = [
            models.Index(
                fields=["term", "created_at"],
                name="idx_term_sel_term_created",
            ),
            models.Index(
                fields=["action", "created_at"],
                name="idx_term_sel_action_created",
            ),
        ]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(action__in=["set_current", "extend_window"]),
                name="chk_term_selection_logs_action",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.get_action_display()} — {self.term}"
