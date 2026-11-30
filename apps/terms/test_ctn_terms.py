"""Casos normativos de semestre vigente, janela, leva e prorrogação (RGN-007)."""

from __future__ import annotations

from datetime import timedelta

from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from applications.models import ServiceApplication
from applications.services import (
    ApplicationOutsideWindowError,
    ApplicationSubmissionService,
)
from audits.services import DatasetAuditService
from terms.models import AcademicTerm, TermSelectionError, TermSelectionLog
from users.factories import SecretariatFactory, UserFactory


class TermWindowBatchTests(TestCase):
    def setUp(self) -> None:
        cache.clear()
        self.candidate = UserFactory.create()
        self.secretariat = SecretariatFactory.create()
        self.today = timezone.localdate()

    def _term(
        self,
        year: int,
        period: str,
        *,
        start=None,
        end=None,
    ) -> AcademicTerm:
        return AcademicTerm.objects.create(
            year=year,
            period=period,
            submission_start_date=start,
            submission_end_date=end,
        )

    def _project_payload(self) -> dict:
        return {
            "modality": ServiceApplication.Modality.PROJECT,
            "researcher_name": "Pesquisadora Teste",
            "contact_email": "pesquisadora@example.com",
        }

    def _create_project(self, term: AcademicTerm) -> ServiceApplication:
        return ApplicationSubmissionService().create_application(
            term=term,
            owner=self.candidate,
            **self._project_payload(),
        )

    def _prepare_for_audit(self, term: AcademicTerm) -> ServiceApplication:
        application = self._create_project(term)
        application.origin = ServiceApplication.Origin.IMPORTED
        application.lifecycle_status = (
            ServiceApplication.LifecycleStatus.AWAITING_AUDIT_SELECTION
        )
        application.dataset_audit_required = True
        application.save(
            update_fields=[
                "origin",
                "lifecycle_status",
                "dataset_audit_required",
                "updated_at",
            ]
        )
        return application

    def test_CTN_010_criacao_fora_da_janela_e_recusada_e_valida_usa_mais_recente(
        self,
    ) -> None:
        closed = self._term(
            2031,
            "first",
            start=self.today - timedelta(days=60),
            end=self.today - timedelta(days=30),
        )
        latest = self._term(
            2031,
            "second",
            start=self.today - timedelta(days=1),
            end=self.today + timedelta(days=30),
        )

        with self.assertRaises(ApplicationOutsideWindowError):
            self._create_project(closed)
        self.assertEqual(ServiceApplication.objects.count(), 0)

        application = ApplicationSubmissionService().create_application(
            owner=self.candidate,
            **self._project_payload(),
        )
        self.assertEqual(application.term, latest)

    def test_CTN_010_leva_reinicia_no_novo_semestre(self) -> None:
        first_term = self._term(
            2031,
            "first",
            start=self.today - timedelta(days=30),
            end=self.today + timedelta(days=30),
        )
        second_term = self._term(
            2031,
            "second",
            start=self.today - timedelta(days=30),
            end=self.today + timedelta(days=30),
        )
        first = self._prepare_for_audit(first_term)
        second = self._prepare_for_audit(second_term)

        service = DatasetAuditService()
        service.select_for_audit(
            applications=[first], selected_by=self.secretariat
        )
        service.select_for_audit(
            applications=[second], selected_by=self.secretariat
        )

        first.refresh_from_db()
        second.refresh_from_db()
        self.assertEqual(first.audit_selection_batch, 1)
        self.assertEqual(second.audit_selection_batch, 1)

    def test_TST_TERM_016_escolha_manual_exige_motivo_e_registra_alerta(
        self,
    ) -> None:
        latest = self._term(2031, "second")
        older = self._term(2031, "first")
        self.assertEqual(AcademicTerm.current(), latest)

        with self.assertRaises(TermSelectionError):
            AcademicTerm.set_current(
                older, actor=None, reason="Sem ator", manual=True
            )

        self.client.force_login(self.secretariat)
        response = self.client.post(
            reverse("terms:set_current", args=[older.pk]),
            {"reason": ""},
        )
        self.assertRedirects(response, reverse("terms:list"))
        self.assertFalse(TermSelectionLog.objects.filter(term=older).exists())
        self.assertEqual(AcademicTerm.current(), latest)

        response = self.client.post(
            reverse("terms:set_current", args=[older.pk]),
            {"reason": "Correção operacional"},
        )
        self.assertRedirects(response, reverse("terms:list"))
        older.refresh_from_db()
        self.assertTrue(older.is_current)
        log = TermSelectionLog.objects.get(term=older)
        self.assertEqual(log.actor, self.secretariat)
        self.assertEqual(log.reason, "Correção operacional")
        self.assertTrue(log.alert)
        self.assertFalse(log.was_latest)
        self.assertEqual(AcademicTerm.current(), older)

    def test_TST_TERM_017_prorrogacao_exige_motivo_e_registra_com_alerta(
        self,
    ) -> None:
        term = self._term(
            2031,
            "second",
            start=self.today - timedelta(days=30),
            end=self.today + timedelta(days=10),
        )

        with self.assertRaises(TermSelectionError):
            term.extend_submission_window(
                new_end_date=self.today + timedelta(days=30),
                actor=self.secretariat,
                reason="",
            )
        self.assertFalse(TermSelectionLog.objects.exists())
        term.refresh_from_db()
        self.assertEqual(term.submission_end_date, self.today + timedelta(days=10))

        term.extend_submission_window(
            new_end_date=self.today + timedelta(days=30),
            actor=self.secretariat,
            reason="Prorrogação aprovada",
        )
        term.refresh_from_db()
        self.assertEqual(term.submission_end_date, self.today + timedelta(days=30))
        log = TermSelectionLog.objects.get(term=term)
        self.assertEqual(log.action, TermSelectionLog.Action.EXTEND_WINDOW)
        self.assertTrue(log.alert)
        self.assertEqual(
            log.previous_submission_end_date, self.today + timedelta(days=10)
        )
        self.assertEqual(
            log.new_submission_end_date, self.today + timedelta(days=30)
        )

    def test_TST_TERM_018_prorrogacao_pela_tela_registra_motivo(self) -> None:
        term = self._term(
            2031,
            "second",
            start=self.today - timedelta(days=30),
            end=self.today + timedelta(days=10),
        )
        self.client.force_login(self.secretariat)

        response = self.client.post(
            reverse("terms:extend_window", args=[term.pk]),
            {
                "new_submission_end_date": (
                    self.today + timedelta(days=20)
                ).isoformat(),
                "reason": "",
            },
        )
        self.assertRedirects(response, reverse("terms:list"))
        self.assertFalse(TermSelectionLog.objects.exists())

        response = self.client.post(
            reverse("terms:extend_window", args=[term.pk]),
            {
                "new_submission_end_date": (
                    self.today + timedelta(days=20)
                ).isoformat(),
                "reason": "Pedido da coordenação",
            },
        )
        self.assertRedirects(response, reverse("terms:list"))
        term.refresh_from_db()
        self.assertEqual(term.submission_end_date, self.today + timedelta(days=20))
        log = TermSelectionLog.objects.get(term=term)
        self.assertEqual(log.actor, self.secretariat)
        self.assertEqual(log.reason, "Pedido da coordenação")
        self.assertEqual(log.action, TermSelectionLog.Action.EXTEND_WINDOW)

    def test_TST_TERM_020_prorrogacao_pela_edicao_exige_motivo(self) -> None:
        term = self._term(
            2031,
            "second",
            start=self.today - timedelta(days=30),
            end=self.today + timedelta(days=10),
        )
        self.client.force_login(self.secretariat)
        payload = {
            "year": term.year,
            "period": term.period,
            "teaching_start_date": "",
            "teaching_end_date": "",
            "submission_start_date": (self.today - timedelta(days=30)).isoformat(),
            "submission_end_date": (self.today + timedelta(days=20)).isoformat(),
        }

        response = self.client.post(
            reverse("terms:update", args=[term.pk]), payload
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("reason", response.context["form"].errors)
        term.refresh_from_db()
        self.assertEqual(term.submission_end_date, self.today + timedelta(days=10))
        self.assertFalse(TermSelectionLog.objects.exists())

        payload["reason"] = "Prorrogação justificada"
        response = self.client.post(
            reverse("terms:update", args=[term.pk]), payload
        )
        self.assertRedirects(response, reverse("terms:list"))
        term.refresh_from_db()
        self.assertEqual(term.submission_end_date, self.today + timedelta(days=20))
        log = TermSelectionLog.objects.get(term=term)
        self.assertEqual(log.action, TermSelectionLog.Action.EXTEND_WINDOW)
        self.assertEqual(log.reason, "Prorrogação justificada")
        self.assertTrue(log.alert)

    def test_TST_TERM_019_is_current_sem_registro_e_ignorado(self) -> None:
        first = self._term(2031, "first")
        second = self._term(2031, "second")
        AcademicTerm.objects.filter(pk=first.pk).update(
            is_current=True, current_unique_lock=1
        )
        cache.clear()

        self.assertEqual(AcademicTerm.current(), second)
