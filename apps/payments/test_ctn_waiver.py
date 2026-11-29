"""Cenários normativos da isenção integral de taxa (CTN-001/CTN-006)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from unittest.mock import patch

from django.core.exceptions import PermissionDenied
from django.test import TestCase
from django.urls import reverse

from applications.models import ServiceApplication
from applications.services import ApplicationSubmissionService
from payments.models import FeeRequirement, FeeWaiver, PaymentInstrument
from payments.waiver import FeeWaiverService, WaiverError
from terms.models import AcademicTerm
from users.models import User


class FeeWaiverNormativeTests(TestCase):
    def setUp(self) -> None:
        self.candidate = User.objects.create_user(
            username="ctn-waiver-cand",
            email="ctn-waiver-cand@example.com",
            password="pass",
            role=User.Role.CANDIDATE,
        )
        self.other_candidate = User.objects.create_user(
            username="ctn-waiver-other",
            email="ctn-waiver-other@example.com",
            password="pass",
            role=User.Role.CANDIDATE,
        )
        self.secretariat = User.objects.create_user(
            username="ctn-waiver-sec",
            email="ctn-waiver-sec@example.com",
            password="pass",
            role=User.Role.SECRETARIAT,
        )
        self.teacher = User.objects.create_user(
            username="ctn-waiver-teacher",
            email="ctn-waiver-teacher@example.com",
            password="pass",
            role=User.Role.TEACHER,
        )
        self.term = AcademicTerm.objects.create(
            year=2041,
            period="first",
            submission_start_date=date(2020, 1, 1),
            submission_end_date=date(2099, 12, 31),
        )
        self.service = FeeWaiverService()
        self.application = self._create_application(self.candidate)
        self.fee = self.application.fee_requirements.get(
            fee_type=FeeRequirement.FeeType.APPLICATION_FEE
        )

    def _create_application(self, owner: User) -> ServiceApplication:
        return ApplicationSubmissionService().create_application(
            term=self.term,
            owner=owner,
            modality="consultation",
            researcher_name="Pesquisador",
            contact_email="pesquisador@example.com",
        )

    def _open_pix(self, fee: FeeRequirement) -> PaymentInstrument:
        return PaymentInstrument.objects.create(
            fee_requirement=fee,
            method=PaymentInstrument.Method.PIX,
            state=PaymentInstrument.State.ACTIVE,
            amount=fee.amount,
            active_unique_fee_token=fee.pk,
        )

    def _waiver_url(self, application: ServiceApplication) -> str:
        return reverse("payments:waiver", args=[application.protocol])

    # Cobre: CTN-001
    def test_CTN_001_isencao_parcial_recusada_e_integral_zera_taxa(self) -> None:
        instrument = self._open_pix(self.fee)
        other_fee = FeeRequirement.objects.create(
            application=self.application,
            fee_type=FeeRequirement.FeeType.SUPPLEMENT_FEE,
            base_amount=Decimal("60.00"),
            adjustment_amount=Decimal("0.00"),
            amount=Decimal("60.00"),
            reason="Taxa complementar de teste",
        )
        other_instrument = self._open_pix(other_fee)
        self.application.payment_state = ServiceApplication.PaymentState.PAID
        self.application.save(update_fields=["payment_state", "updated_at"])

        for partial in (
            {"percentage": Decimal("50.00")},
            {"amount": Decimal("70.00")},
        ):
            with self.assertRaises(WaiverError):
                self.service.apply_waiver(
                    fee=self.fee,
                    authority=FeeWaiver.Authority.CEA,
                    justification="Projeto social",
                    actor=self.secretariat,
                    **partial,
                )

        waiver = self.service.apply_waiver(
            fee=self.fee,
            authority=FeeWaiver.Authority.CEA,
            justification="Projeto social integral",
            actor=self.secretariat,
        )

        self.fee.refresh_from_db()
        instrument.refresh_from_db()
        other_instrument.refresh_from_db()
        self.application.refresh_from_db()
        self.assertTrue(self.fee.is_waived)
        self.assertEqual(self.fee.amount, Decimal("0.00"))
        self.assertEqual(self.fee.waiver_reason, "Projeto social integral")
        self.assertIsNone(waiver.percentage)
        self.assertEqual(waiver.amount, Decimal("140.00"))
        self.assertEqual(instrument.state, PaymentInstrument.State.CANCELED)
        self.assertIsNone(instrument.active_unique_fee_token)
        self.assertEqual(other_instrument.state, PaymentInstrument.State.ACTIVE)
        self.assertEqual(other_instrument.active_unique_fee_token, other_fee.pk)
        self.assertEqual(
            self.application.payment_state,
            ServiceApplication.PaymentState.PENDING,
        )
        self.assertTrue(
            self.application.events.filter(event_code="fee.waiver_applied").exists()
        )

    # Cobre: CTN-006
    def test_CTN_006_isencao_exige_autoridade_motivo_e_ausencia_de_conflito(self) -> None:
        instrument = self._open_pix(self.fee)

        self.client.force_login(self.candidate)
        response = self.client.post(
            self._waiver_url(self.application),
            {"fee_id": self.fee.pk, "justification": "Tentativa do candidato"},
        )
        self.assertEqual(response.status_code, 403)
        self.fee.refresh_from_db()
        self.assertFalse(self.fee.is_waived)
        self.assertEqual(instrument.state, PaymentInstrument.State.ACTIVE)

        with self.assertRaises(PermissionDenied):
            self.service.apply_waiver(
                fee=self.fee,
                authority=FeeWaiver.Authority.CEA,
                justification="Tentativa do candidato",
                actor=self.candidate,
            )

        self.client.force_login(self.secretariat)
        response = self.client.post(
            self._waiver_url(self.application),
            {"fee_id": self.fee.pk, "justification": ""},
        )
        self.assertEqual(response.status_code, 400)
        self.fee.refresh_from_db()
        self.assertFalse(self.fee.is_waived)

        owner_secretariat_application = self._create_application(self.secretariat)
        owner_secretariat_fee = owner_secretariat_application.fee_requirements.get(
            fee_type=FeeRequirement.FeeType.APPLICATION_FEE
        )
        response = self.client.post(
            self._waiver_url(owner_secretariat_application),
            {"fee_id": owner_secretariat_fee.pk, "justification": "Conflito"},
        )
        self.assertEqual(response.status_code, 403)
        with self.assertRaises(PermissionDenied):
            self.service.apply_waiver(
                fee=owner_secretariat_fee,
                authority=FeeWaiver.Authority.CEA,
                justification="Conflito",
                actor=self.secretariat,
            )

        self.client.force_login(self.teacher)
        response = self.client.post(
            self._waiver_url(self.application),
            {"fee_id": self.fee.pk, "justification": "Docente"},
        )
        self.assertEqual(response.status_code, 403)

        with patch("payments.waiver.assert_no_conflict_of_interest") as guard:
            self.service.apply_waiver(
                fee=self.fee,
                authority=FeeWaiver.Authority.CEA,
                justification="Isenção autorizada",
                actor=self.secretariat,
            )
            guard.assert_called_once()

        self.fee.refresh_from_db()
        instrument.refresh_from_db()
        self.assertTrue(self.fee.is_waived)
        self.assertEqual(self.fee.amount, Decimal("0.00"))
        self.assertEqual(instrument.state, PaymentInstrument.State.CANCELED)
        self.assertTrue(
            self.application.events.filter(event_code="fee.waiver_applied").exists()
        )

        success_application = self._create_application(self.other_candidate)
        success_fee = success_application.fee_requirements.get(
            fee_type=FeeRequirement.FeeType.APPLICATION_FEE
        )
        self.client.force_login(self.secretariat)
        response = self.client.post(
            self._waiver_url(success_application),
            {"fee_id": success_fee.pk, "justification": "Bolsa institucional"},
        )
        self.assertEqual(response.status_code, 302)
        success_fee.refresh_from_db()
        self.assertTrue(success_fee.is_waived)
        self.assertEqual(success_fee.amount, Decimal("0.00"))
