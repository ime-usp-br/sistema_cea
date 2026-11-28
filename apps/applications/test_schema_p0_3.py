"""Garantias de schema canônico e dono único de estado (P0-3)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from unittest.mock import patch

from django.db import IntegrityError, transaction
from django.test import TestCase
from django.utils import timezone

from applications.models import (
    ApplicationEvent,
    ServiceApplication,
)
from applications.services import (
    ApplicationSubmissionService,
    ProtocolGenerationError,
    ProtocolGenerator,
)
from applications.state_machine import (
    ApplicationStateService,
    InvalidStateTransition,
)
from payments.models import FeeRequirement, PaymentInstrument
from terms.models import AcademicTerm
from users.models import User


class ProtocolAndAtomicityTests(TestCase):
    def setUp(self) -> None:
        self.candidate = User.objects.create_user(
            username="p03-cand",
            email="p03-cand@example.com",
            password="pass",
            is_email_verified=True,
        )
        self.term = AcademicTerm.objects.create(
            year=2032,
            period="first",
            submission_start_date=date(2020, 1, 1),
            submission_end_date=date(2099, 12, 31),
        )

    # TST-APP-101
    def test_TST_APP_101_protocolo_aammddxxx_e_esgota_1000_combinacoes(self) -> None:
        generator = ProtocolGenerator()
        protocol = generator.generate()
        self.assertRegex(protocol, r"^\d{6}\d{3}$")
        self.assertEqual(protocol[:6], timezone.localdate().strftime("%y%m%d"))

        prefix = timezone.localdate().strftime("%y%m%d")
        ServiceApplication.all_objects.bulk_create(
            [
                ServiceApplication(
                    term=self.term,
                    owner=self.candidate,
                    protocol=f"{prefix}{index:03d}",
                    modality=ServiceApplication.Modality.CONSULTATION,
                    researcher_name="Ocupa",
                    contact_email="ocupa@example.com",
                )
                for index in range(1000)
            ]
        )
        with self.assertRaises(ProtocolGenerationError):
            generator.generate()

    # TST-APP-102
    def test_TST_APP_102_falha_na_taxa_faz_rollback_completo(self) -> None:
        with patch(
            "payments.services.FeeCalculationService.create_application_fee",
            side_effect=RuntimeError("boom"),
        ), self.assertRaises(RuntimeError):
            ApplicationSubmissionService().create_application(
                term=self.term,
                owner=self.candidate,
                modality="consultation",
                researcher_name="Rollback",
                contact_email="rollback@example.com",
            )
        self.assertFalse(
            ServiceApplication.all_objects.filter(
                contact_email="rollback@example.com"
            ).exists()
        )
        self.assertFalse(
            ApplicationEvent.objects.filter(event_code="application.created").exists()
        )

    # TST-APP-103
    def test_TST_APP_103_consulta_nasce_not_required_e_projeto_nulo(self) -> None:
        consultation = ApplicationSubmissionService().create_application(
            term=self.term,
            owner=self.candidate,
            modality="consultation",
            researcher_name="Consulta",
            contact_email="consulta@example.com",
        )
        self.assertEqual(
            consultation.dataset_audit_state,
            ServiceApplication.DatasetAuditState.NOT_REQUIRED,
        )
        project = ApplicationSubmissionService().create_application(
            term=self.term,
            owner=self.candidate,
            modality="project",
            researcher_name="Projeto",
            contact_email="projeto@example.com",
        )
        self.assertIsNone(project.dataset_audit_state)
        self.assertTrue(project.dataset_audit_required)


class StateMachineTests(TestCase):
    def setUp(self) -> None:
        self.candidate = User.objects.create_user(
            username="p03-state",
            email="p03-state@example.com",
            password="pass",
        )
        self.term = AcademicTerm.objects.create(year=2033, period="first")
        self.application = ServiceApplication.objects.create(
            term=self.term,
            owner=self.candidate,
            protocol="333333333",
            modality=ServiceApplication.Modality.CONSULTATION,
            researcher_name="Estado",
            contact_email="estado@example.com",
        )

    # TST-APP-104
    def test_TST_APP_104_transicao_invalida_e_rejeitada(self) -> None:
        with self.assertRaises(InvalidStateTransition):
            ApplicationStateService().transition(
                self.application,
                lifecycle_status=ServiceApplication.LifecycleStatus.APPROVED_AS_PROJECT,
            )
        self.application.refresh_from_db()
        self.assertEqual(
            self.application.lifecycle_status,
            ServiceApplication.LifecycleStatus.AWAITING_PAYMENT,
        )

    # TST-APP-105
    def test_TST_APP_105_transicao_valida_registra_evento(self) -> None:
        ApplicationStateService().transition(
            self.application,
            lifecycle_status=ServiceApplication.LifecycleStatus.AWAITING_CONSULTATION_SCHEDULING,
            event_code="application.ready",
            actor=self.candidate,
        )
        self.application.refresh_from_db()
        self.assertEqual(
            self.application.lifecycle_status,
            ServiceApplication.LifecycleStatus.AWAITING_CONSULTATION_SCHEDULING,
        )
        self.assertTrue(
            self.application.events.filter(event_code="application.ready").exists()
        )


class SchemaConstraintTests(TestCase):
    # TST-APP-106
    def test_TST_APP_106_dois_semestres_vigentes_falham(self) -> None:
        AcademicTerm.objects.create(
            year=2034, period="first", is_current=True, current_unique_lock=1
        )
        with self.assertRaises(IntegrityError), transaction.atomic():
            AcademicTerm.objects.create(
                year=2034, period="second", is_current=True, current_unique_lock=1
            )

    # TST-APP-107
    def test_TST_APP_107_taxa_duplicada_por_inscricao_falha(self) -> None:
        candidate = User.objects.create_user(
            username="p03-schema",
            email="p03-schema@example.com",
            password="pass",
        )
        term = AcademicTerm.objects.create(year=2035, period="first")
        application = ServiceApplication.objects.create(
            term=term,
            owner=candidate,
            protocol="555555555",
            modality=ServiceApplication.Modality.CONSULTATION,
            researcher_name="Schema",
            contact_email="schema@example.com",
        )
        FeeRequirement.objects.create(
            application=application,
            fee_type=FeeRequirement.FeeType.APPLICATION_FEE,
            base_amount=Decimal("140.00"),
            amount=Decimal("140.00"),
            reason="Taxa",
        )
        with self.assertRaises(IntegrityError), transaction.atomic():
            FeeRequirement.objects.create(
                application=application,
                fee_type=FeeRequirement.FeeType.APPLICATION_FEE,
                base_amount=Decimal("140.00"),
                amount=Decimal("140.00"),
                reason="Duplicada",
            )

    # TST-APP-108
    def test_TST_APP_108_instrumento_pago_nao_pode_manter_token(self) -> None:
        candidate = User.objects.create_user(
            username="p03-token",
            email="p03-token@example.com",
            password="pass",
        )
        term = AcademicTerm.objects.create(year=2036, period="first")
        application = ServiceApplication.objects.create(
            term=term,
            owner=candidate,
            protocol="666666666",
            modality=ServiceApplication.Modality.CONSULTATION,
            researcher_name="Token",
            contact_email="token@example.com",
        )
        fee = FeeRequirement.objects.create(
            application=application,
            fee_type=FeeRequirement.FeeType.APPLICATION_FEE,
            base_amount=Decimal("140.00"),
            amount=Decimal("140.00"),
            reason="Taxa",
        )
        with self.assertRaises(IntegrityError), transaction.atomic():
            PaymentInstrument.objects.create(
                fee_requirement=fee,
                method=PaymentInstrument.Method.PIX,
                state=PaymentInstrument.State.PAID,
                amount=fee.amount,
                active_unique_fee_token=fee.pk,
            )
