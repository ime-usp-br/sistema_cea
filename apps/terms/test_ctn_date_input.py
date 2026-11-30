"""Formato canônico de DateInput(type=date) na edição de semestre (CTN-020)."""

from __future__ import annotations

from datetime import date

from django.test import TestCase
from django.urls import reverse

from terms.models import AcademicTerm
from users.factories import SecretariatFactory


class TermDateInputFormatTests(TestCase):
    def setUp(self) -> None:
        self.term = AcademicTerm.objects.create(
            year=2026,
            period=AcademicTerm.Period.FIRST,
            teaching_start_date=date(2026, 2, 2),
            teaching_end_date=date(2026, 6, 30),
            submission_start_date=date(2026, 1, 5),
            submission_end_date=date(2026, 1, 31),
        )
        self.secretariat = SecretariatFactory.create()
        self.client.force_login(self.secretariat)

    def test_CTN_020_edicao_renderiza_data_iso_e_preserva_valor(self) -> None:
        response = self.client.get(reverse("terms:update", args=[self.term.pk]))
        self.assertEqual(response.status_code, 200)
        for rendered in (
            'value="2026-02-02"',
            'value="2026-06-30"',
            'value="2026-01-05"',
            'value="2026-01-31"',
        ):
            with self.subTest(rendered=rendered):
                self.assertContains(response, rendered)

    def test_CTN_020_data_existente_permanece_apos_salvar(self) -> None:
        payload = {
            "year": 2026,
            "period": AcademicTerm.Period.FIRST,
            "teaching_start_date": "2026-02-02",
            "teaching_end_date": "2026-06-30",
            "submission_start_date": "2026-01-05",
            "submission_end_date": "2026-01-31",
        }
        response = self.client.post(
            reverse("terms:update", args=[self.term.pk]),
            payload,
        )
        self.assertRedirects(response, reverse("terms:list"))
        self.term.refresh_from_db()
        self.assertEqual(self.term.teaching_start_date, date(2026, 2, 2))
        self.assertEqual(self.term.teaching_end_date, date(2026, 6, 30))
        self.assertEqual(self.term.submission_start_date, date(2026, 1, 5))
        self.assertEqual(self.term.submission_end_date, date(2026, 1, 31))
