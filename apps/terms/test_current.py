"""Testes da resolução de semestre atual (Fase 0, T0.1/T0.2)."""

from __future__ import annotations

from django.test import RequestFactory, TestCase

from terms.models import AcademicTerm
from terms.utils import resolve_term, term_filter_id


class CurrentTermTests(TestCase):
    def test_TST_TERM_001_CURRENT_ordena_por_ano_desc_segundo_dentro_do_ano(self) -> None:
        AcademicTerm.objects.create(year=2025, period="second")
        AcademicTerm.objects.create(year=2026, period="first")
        expected = AcademicTerm.objects.create(year=2026, period="second")
        self.assertEqual(AcademicTerm.current(), expected)
        self.assertEqual(AcademicTerm.latest(), expected)

    def test_TST_TERM_002_LISTA_ordem_cronologica_decrescente(self) -> None:
        from django.core.cache import cache

        cache.clear()
        older = AcademicTerm.objects.create(year=2025, period="second")
        first = AcademicTerm.objects.create(year=2026, period="first")
        second = AcademicTerm.objects.create(year=2026, period="second")
        # A lista usada nos dropdowns força ``-year, -period``, mantendo a
        # ordem cronológica decrescente: o 2º semestre vem antes do 1º.
        self.assertEqual(AcademicTerm.cached_list(), [second, first, older])
        self.assertEqual(AcademicTerm.current(), second)

    def test_TST_TERM_003_RESOLVE_lhe_term_e_semester_id(self) -> None:
        term = AcademicTerm.objects.create(year=2024, period="first")
        factory = RequestFactory()
        request = factory.get("/", {"term": str(term.pk)})
        self.assertEqual(resolve_term(request), term)
        legacy_request = factory.get("/", {"semester_id": str(term.pk)})
        self.assertEqual(resolve_term(legacy_request), term)

    def test_TST_TERM_004_RESOLVE_fallback_ao_atual(self) -> None:
        AcademicTerm.objects.create(year=2026, period="first")
        expected = AcademicTerm.objects.create(year=2026, period="second")
        factory = RequestFactory()
        self.assertEqual(resolve_term(factory.get("/")), expected)

    def test_TST_TERM_005_FILTER_ID_retorna_bruto(self) -> None:
        factory = RequestFactory()
        self.assertEqual(term_filter_id(factory.get("/", {"term": "5"})), "5")
        self.assertEqual(term_filter_id(factory.get("/", {"term": "all"})), "all")
        self.assertIsNone(term_filter_id(factory.get("/")))

    # TST-TERM-015
    def test_cache_de_lista_e_vigente_invalidado_por_post_save(self) -> None:
        from django.core.cache import cache

        cache.clear()
        first = AcademicTerm.objects.create(year=2026, period="first")
        self.assertEqual(AcademicTerm.cached_list(), [first])
        self.assertEqual(AcademicTerm.current(), first)

        second = AcademicTerm.objects.create(year=2026, period="second")
        self.assertEqual(set(AcademicTerm.cached_list()), {first, second})
        self.assertEqual(AcademicTerm.current(), second)

        first.year = 2025
        first.save(update_fields=["year", "updated_at"])
        cached = {term.pk: term.year for term in AcademicTerm.cached_list()}
        self.assertEqual(cached[first.pk], 2025)
