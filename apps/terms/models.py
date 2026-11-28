from django.core.cache import cache
from django.db import models, transaction

CURRENT_TERM_CACHE_KEY = "cea:academic_term:current"
TERMS_LIST_CACHE_KEY = "cea:academic_term:list"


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
        """Semestre vigente explícito (``is_current``) com fallback cronológico.

        O fallback (maior ``year`` e, dentro do ano, ``second`` > ``first``)
        mantém a operação caso nenhum período tenha sido marcado como vigente.
        """
        cached = cache.get(CURRENT_TERM_CACHE_KEY)
        if cached is not None:
            return cached
        term = cls.objects.filter(is_current=True).first()
        if term is None:
            term = cls.objects.order_by("-year", "-period").first()
        cache.set(CURRENT_TERM_CACHE_KEY, term, timeout=300)
        return term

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
        terms: list[AcademicTerm] = list(cls.objects.all())
        cache.set(TERMS_LIST_CACHE_KEY, terms, timeout=300)
        return terms

    @classmethod
    def latest(cls) -> AcademicTerm | None:
        """Sinônimo de :meth:`current`, usado como default do formulário."""
        return cls.current()

    @classmethod
    def set_current(cls, term: AcademicTerm) -> AcademicTerm:
        """Marca ``term`` como vigente de forma atômica e invalida o cache."""
        with transaction.atomic():
            cls.objects.exclude(pk=term.pk).filter(is_current=True).update(
                is_current=False, current_unique_lock=None
            )
            term.is_current = True
            term.current_unique_lock = 1
            term.save(update_fields=["is_current", "current_unique_lock", "updated_at"])
        cache.delete(CURRENT_TERM_CACHE_KEY)
        return term
