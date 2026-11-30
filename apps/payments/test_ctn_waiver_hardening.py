"""Hardening da isenção integral: quarentena, migração e concorrência.

Cobre os caminhos de erro do critério (d) da ETP-002 — comando
``audit_fee_waivers --strict --quarantine`` e ``RunPython`` da migração
``payments.0007`` — e a exclusão mútua contra confirmação concorrente de
pagamento (FIS-001/FIS-002).
"""

from __future__ import annotations

import importlib
import io
import json
import tempfile
from datetime import date
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import pymysql
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection
from django.test import SimpleTestCase, TestCase, TransactionTestCase
from django.utils import timezone

from applications.services import ApplicationSubmissionService
from payments.charges import cancel_open_charges
from payments.models import FeeRequirement, FeeWaiver, PaymentInstrument
from payments.waiver import FeeWaiverService, WaiverError
from terms.models import AcademicTerm
from users.models import User

MIGRATION_0007 = importlib.import_module(
    "payments.migrations.0007_remove_feerequirement_chk_fee_requirements_amount_and_more"
)


class _FakeFeeQuerySet:
    def __init__(self, fees: list[Any]) -> None:
        self._fees = fees

    def select_related(self, *fields: str) -> _FakeFeeQuerySet:
        return self

    def all(self) -> list[Any]:
        return list(self._fees)


class _FakeWaiverQuerySet:
    def __init__(self, fee_ids: list[int]) -> None:
        self._fee_ids = fee_ids

    def values_list(self, field_name: str, flat: bool = False) -> list[int]:
        return list(self._fee_ids)


class _FakeMigrationRegistry:
    """Registro ``apps`` mínimo para exercitar a função da migração."""

    def __init__(self, fees: list[Any], waiver_fee_ids: list[int]) -> None:
        self._fee_queryset = _FakeFeeQuerySet(fees)
        self._waiver_queryset = _FakeWaiverQuerySet(waiver_fee_ids)

    def get_model(self, app_label: str, model_name: str) -> Any:
        if model_name == "FeeRequirement":
            return SimpleNamespace(objects=self._fee_queryset)
        if model_name == "FeeWaiver":
            return SimpleNamespace(objects=self._waiver_queryset)
        raise LookupError(model_name)


class FeeWaiverAuditCommandTests(TestCase):
    def setUp(self) -> None:
        self.candidate = User.objects.create_user(
            username="audit-waiver-cand",
            email="audit-waiver-cand@example.com",
            password="pass",
            role=User.Role.CANDIDATE,
        )
        self.secretariat = User.objects.create_user(
            username="audit-waiver-sec",
            email="audit-waiver-sec@example.com",
            password="pass",
            role=User.Role.SECRETARIAT,
        )
        self.term = AcademicTerm.objects.create(
            year=2043,
            period="first",
            submission_start_date=date(2020, 1, 1),
            submission_end_date=date(2099, 12, 31),
        )
        self.application = ApplicationSubmissionService().create_application(
            term=self.term,
            owner=self.candidate,
            modality="consultation",
            researcher_name="Pesquisador",
            contact_email="pesquisador@example.com",
        )
        self.fee = self.application.fee_requirements.get(
            fee_type=FeeRequirement.FeeType.APPLICATION_FEE
        )

    # TST-PAY-110
    def test_TST_PAY_110_auditoria_estrita_aborta_e_grava_quarentena(self) -> None:
        FeeRequirement.objects.filter(pk=self.fee.pk).update(
            is_waived=True, amount=Decimal("0.00")
        )
        with tempfile.TemporaryDirectory() as directory:
            quarantine = Path(directory) / "waiver_quarantine.json"
            with self.assertRaises(CommandError):
                call_command(
                    "audit_fee_waivers",
                    strict=True,
                    quarantine=str(quarantine),
                    stdout=io.StringIO(),
                )
            payload = json.loads(quarantine.read_text(encoding="utf-8"))
        self.assertGreaterEqual(payload["inconsistency_count"], 1)
        entry = next(
            item
            for item in payload["entries"]
            if item["fee_requirement_id"] == self.fee.pk
        )
        self.assertIn("missing_fee_waiver", entry["issues"])
        self.assertEqual(entry["amount"], "0.00")

    # TST-PAY-111
    def test_TST_PAY_111_quarentena_flagra_waiver_sem_isencao(self) -> None:
        FeeWaiver.objects.create(
            fee_requirement=self.fee,
            authority=FeeWaiver.Authority.CEA,
            amount=Decimal("140.00"),
            justification="Registro órfão",
            granted_by=self.secretariat,
        )
        with tempfile.TemporaryDirectory() as directory:
            quarantine = Path(directory) / "waiver_quarantine.json"
            with self.assertRaises(CommandError):
                call_command(
                    "audit_fee_waivers",
                    strict=True,
                    quarantine=str(quarantine),
                    stdout=io.StringIO(),
                )
            payload = json.loads(quarantine.read_text(encoding="utf-8"))
        entry = next(
            item
            for item in payload["entries"]
            if item["fee_requirement_id"] == self.fee.pk
        )
        self.assertIn("waiver_without_is_waived", entry["issues"])


class FeeWaiverMigrationIntegrityTests(SimpleTestCase):
    # TST-PAY-112
    def test_TST_PAY_112_migracao_rejeita_isencao_com_valor_residual(self) -> None:
        fee = SimpleNamespace(
            pk=901,
            is_waived=True,
            amount=Decimal("140.00"),
            base_amount=Decimal("140.00"),
            adjustment_amount=Decimal("0.00"),
        )
        registry = _FakeMigrationRegistry([fee], [fee.pk])

        with self.assertRaises(RuntimeError) as caught:
            MIGRATION_0007.validate_fee_waiver_integrity(registry, None)

        message = str(caught.exception)
        self.assertIn("fee_requirement_id=901", message)
        self.assertIn("amount=140.00", message)

    # TST-PAY-113
    def test_TST_PAY_113_migracao_rejeita_isencao_sem_registro(self) -> None:
        fee = SimpleNamespace(
            pk=902,
            is_waived=True,
            amount=Decimal("0.00"),
            base_amount=Decimal("140.00"),
            adjustment_amount=Decimal("0.00"),
        )
        registry = _FakeMigrationRegistry([fee], [])

        with self.assertRaises(RuntimeError) as caught:
            MIGRATION_0007.validate_fee_waiver_integrity(registry, None)

        message = str(caught.exception)
        self.assertIn("fee_requirement_id=902", message)
        self.assertIn("sem FeeWaiver", message)

    # TST-PAY-114
    def test_TST_PAY_114_migracao_aceita_dados_consistentes(self) -> None:
        fee = SimpleNamespace(
            pk=903,
            is_waived=False,
            amount=Decimal("140.00"),
            base_amount=Decimal("140.00"),
            adjustment_amount=Decimal("0.00"),
        )
        registry = _FakeMigrationRegistry([fee], [])

        self.assertIsNone(
            MIGRATION_0007.validate_fee_waiver_integrity(registry, None)
        )


class FeeWaiverConcurrencyTests(TransactionTestCase):
    """Simula confirmação de pagamento concorrente entre recheck e baixa."""

    def setUp(self) -> None:
        self.candidate = User.objects.create_user(
            username="race-waiver-cand",
            email="race-waiver-cand@example.com",
            password="pass",
            role=User.Role.CANDIDATE,
        )
        self.secretariat = User.objects.create_user(
            username="race-waiver-sec",
            email="race-waiver-sec@example.com",
            password="pass",
            role=User.Role.SECRETARIAT,
        )
        self.term = AcademicTerm.objects.create(
            year=2044,
            period="first",
            submission_start_date=date(2020, 1, 1),
            submission_end_date=date(2099, 12, 31),
        )
        self.application = ApplicationSubmissionService().create_application(
            term=self.term,
            owner=self.candidate,
            modality="consultation",
            researcher_name="Pesquisador",
            contact_email="pesquisador@example.com",
        )
        self.fee = self.application.fee_requirements.get(
            fee_type=FeeRequirement.FeeType.APPLICATION_FEE
        )
        self.instrument = PaymentInstrument.objects.create(
            fee_requirement=self.fee,
            method=PaymentInstrument.Method.PIX,
            state=PaymentInstrument.State.ACTIVE,
            amount=self.fee.amount,
            active_unique_fee_token=self.fee.pk,
        )
        self.service = FeeWaiverService()

    def _commit_concurrent_payment(self) -> None:
        """Confirma o pagamento por outra conexão, fora da transação da isenção."""
        if connection.vendor != "mysql":
            self.skipTest("Simulação de concorrência requer MariaDB/MySQL.")
        config = connection.settings_dict
        options = config.get("OPTIONS") or {}
        kwargs: dict[str, Any] = {}
        if options.get("unix_socket"):
            kwargs["unix_socket"] = options["unix_socket"]
        else:
            kwargs["host"] = config.get("HOST") or "127.0.0.1"
            kwargs["port"] = int(config.get("PORT") or 3306)
        now = timezone.now()
        raw = pymysql.connect(
            user=config["USER"],
            password=config["PASSWORD"],
            database=config["NAME"],
            autocommit=True,
            **kwargs,
        )
        try:
            with raw.cursor() as cursor:
                cursor.execute(
                    "UPDATE payment_instruments "
                    "SET state=%s, active_unique_fee_token=NULL, "
                    "settled_unique_lock=%s, paid_at=%s, "
                    "updated_at=%s WHERE id=%s",
                    [
                        PaymentInstrument.State.PAID,
                        self.instrument.fee_requirement_id,
                        now,
                        now,
                        self.instrument.pk,
                    ],
                )
        finally:
            raw.close()

    # TST-PAY-115
    def test_TST_PAY_115_isencao_aborta_em_confirmacao_concorrente(self) -> None:
        def racing_cancel(*args: Any, **kwargs: Any) -> list[PaymentInstrument]:
            # Pagamento persistido entre o recheck de elegibilidade e a baixa.
            self._commit_concurrent_payment()
            return cancel_open_charges(*args, **kwargs)

        with (
            patch("payments.waiver.cancel_open_charges", side_effect=racing_cancel),
            self.assertRaises(WaiverError),
        ):
            self.service.apply_waiver(
                fee=self.fee,
                authority=FeeWaiver.Authority.CEA,
                justification="Bolsa institucional",
                actor=self.secretariat,
            )

        self.fee.refresh_from_db()
        self.instrument.refresh_from_db()
        self.assertFalse(self.fee.is_waived)
        self.assertEqual(self.fee.amount, Decimal("140.00"))
        self.assertIsNone(self.fee.waiver_reason)
        self.assertEqual(self.instrument.state, PaymentInstrument.State.PAID)
        self.assertFalse(FeeWaiver.objects.filter(fee_requirement=self.fee).exists())
        self.assertFalse(
            self.application.events.filter(event_code="fee.waiver_applied").exists()
        )
