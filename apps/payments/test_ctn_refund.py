"""CTN-002/CTN-007: reembolso elegível, integral, idempotente e concorrente."""

from __future__ import annotations

import tempfile
from decimal import Decimal
from threading import Barrier, Thread
from unittest.mock import patch

from django.core.files.storage import default_storage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import close_old_connections
from django.test import TestCase, TransactionTestCase, override_settings
from django.urls import reverse

from applications.models import ApplicationEvent, ServiceApplication
from applications.services import ApplicationSubmissionService
from files.models import FileAsset
from payments.models import FeeRequirement, PaymentInstrument, RefundRequest
from payments.services import (
    ManualPaymentService,
    PaymentDomainError,
    PaymentOrchestrationService,
    RefundRequestService,
)
from terms.models import AcademicTerm
from users.models import User

MEDIA_ROOT = tempfile.mkdtemp(prefix="cea-refund-media-")


def _receipt(name: str = "comprovante.pdf") -> SimpleUploadedFile:
    return SimpleUploadedFile(
        name, b"comprovante de devolucao integral", content_type="application/pdf"
    )


def _list_temp_uploads() -> list[str]:
    prefix = "tmp/uploads/payment_receipt/"
    try:
        directories, files = default_storage.listdir(prefix)
    except FileNotFoundError:
        return []
    resolved = [f"{prefix}{name}" for name in files]
    for directory in directories:
        try:
            _dirs, nested = default_storage.listdir(f"{prefix}{directory}/")
        except FileNotFoundError:
            continue
        resolved.extend(f"{prefix}{directory}/{name}" for name in nested)
    return resolved


@override_settings(MEDIA_ROOT=MEDIA_ROOT)
class RefundEligibilityTests(TestCase):
    def setUp(self) -> None:
        self.candidate = User.objects.create_user(
            username="refund-candidate",
            email="refund-candidate@example.com",
            password="pass",
        )
        self.approver = User.objects.create_user(
            username="refund-approver",
            email="refund-approver@example.com",
            password="pass",
            role=User.Role.SECRETARIAT,
        )
        self.executor = User.objects.create_user(
            username="refund-executor",
            email="refund-executor@example.com",
            password="pass",
            role=User.Role.SECRETARIAT,
        )
        self.term = AcademicTerm.objects.create(year=2058, period="first")
        self.application = self._create_application()
        self.fee = self.application.fee_requirements.get(
            fee_type=FeeRequirement.FeeType.APPLICATION_FEE
        )
        self.service = RefundRequestService()
        self._pay()
        self._make_eligible()

    def _create_application(self) -> ServiceApplication:
        return ApplicationSubmissionService().create_application(
            term=self.term,
            owner=self.candidate,
            modality="consultation",
            researcher_name="Reembolso Teste",
            contact_email="reembolso@example.com",
        )

    def _pay(self) -> None:
        instrument = PaymentOrchestrationService().create_payment_instrument(
            fee_requirement=self.fee,
            method=PaymentInstrument.Method.PIX,
            created_by=self.candidate,
        )
        ManualPaymentService().confirm_manual_payment(
            instrument=instrument, confirmed_by=self.approver
        )
        self.application.refresh_from_db()

    def _make_eligible(self) -> None:
        self.application.lifecycle_status = (
            ServiceApplication.LifecycleStatus.NOT_APPROVED
        )
        self.application.save(update_fields=["lifecycle_status", "updated_at"])
        self.application.refresh_from_db()

    def _approved_request(self) -> RefundRequest:
        refund = self.service.create_refund_request(
            application=self.application,
            requested_by=self.candidate,
            amount=Decimal("140.00"),
        )
        return self.service.approve(
            refund_request=refund, approved_by=self.approver
        )

    def test_CTN_002_reembolso_parcial_recusado_e_execucao_idempotente(self) -> None:
        with self.assertRaisesMessage(PaymentDomainError, "integral"):
            self.service.create_refund_request(
                application=self.application,
                requested_by=self.candidate,
                amount=Decimal("70.00"),
            )
        refund = self._approved_request()

        with self.assertRaisesMessage(PaymentDomainError, "integral"):
            self.service.execute(
                refund_request=refund,
                executed_by=self.executor,
                amount=Decimal("70.00"),
                receipt_file=_receipt(),
            )
        self.assertEqual(
            RefundRequest.objects.get(pk=refund.pk).status,
            RefundRequest.Status.APPROVED,
        )

        with self.captureOnCommitCallbacks(execute=True):
            executed = self.service.execute(
                refund_request=refund,
                executed_by=self.executor,
                receipt_file=_receipt(),
            )
        self.assertEqual(executed.status, RefundRequest.Status.EXECUTED)
        self.assertIsNotNone(executed.executed_at)
        self.assertIsNotNone(executed.receipt_file_asset_id)
        asset = executed.receipt_file_asset
        assert asset is not None
        self.assertFalse(asset.storage_key.startswith("tmp/"))
        self.assertTrue(default_storage.exists(asset.storage_key))
        self.assertEqual(_list_temp_uploads(), [])

        self.application.refresh_from_db()
        self.assertEqual(
            self.application.payment_state,
            ServiceApplication.PaymentState.REFUNDED,
        )
        executed_events = ApplicationEvent.objects.filter(
            application=self.application, event_code="refund.executed"
        ).count()
        self.assertEqual(executed_events, 1)

        again = self.service.execute(
            refund_request=executed, executed_by=self.executor
        )
        self.assertEqual(again.status, RefundRequest.Status.EXECUTED)
        self.assertEqual(
            ApplicationEvent.objects.filter(
                application=self.application, event_code="refund.executed"
            ).count(),
            executed_events,
        )
        self.assertEqual(
            RefundRequest.objects.filter(
                application=self.application,
                status=RefundRequest.Status.EXECUTED,
            ).count(),
            1,
        )

    # TST-REF-UPLOAD-001
    def test_TST_REF_UPLOAD_001_falha_apaga_temporario(self) -> None:
        refund = self._approved_request()
        with (
            patch(
                "payments.services.record_application_event",
                side_effect=RuntimeError("falha simulada"),
            ),
            self.assertRaises(RuntimeError),
        ):
            self.service.execute(
                refund_request=refund,
                executed_by=self.executor,
                receipt_file=_receipt(),
            )
        refund.refresh_from_db()
        self.assertEqual(refund.status, RefundRequest.Status.APPROVED)
        self.assertIsNone(refund.receipt_file_asset_id)
        self.assertEqual(FileAsset.objects.filter(application=self.application).count(), 0)
        self.assertEqual(_list_temp_uploads(), [])

    def test_CTN_019_execucao_confirma_valor_e_protocolo_e_trata_erro(self) -> None:
        refund = self._approved_request()
        self.client.force_login(self.executor)

        response = self.client.get(reverse("payments:refund_list"))
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        confirm_start = html.index("confirm(")
        confirm_call = html[confirm_start : html.index(");", confirm_start)]
        self.assertIn("R$ 140,00", confirm_call)
        self.assertIn(refund.application.protocol, confirm_call)
        self.assertNotIn('name="amount"', html)
        self.assertNotIn('name="refund_amount"', html)
        self.assertIn('name="receipt_file"', html)

        with patch(
            "payments.views._refund_service.execute",
            side_effect=PaymentDomainError(
                "Falha simulada na execução do reembolso integral."
            ),
        ):
            response = self.client.post(
                reverse("payments:refund_action", args=[refund.pk, "execute"]),
                {"receipt_file": _receipt("comprovante-execucao.pdf")},
            )

        self.assertEqual(response.status_code, 400)
        self.assertContains(
            response, "Falha simulada na execução do reembolso integral.", status_code=400
        )
        self.assertContains(response, "confirm(", status_code=400)
        refund.refresh_from_db()
        self.assertEqual(refund.status, RefundRequest.Status.APPROVED)

    def test_CTN_007_reembolso_fora_de_estado_elegivel_e_recusado(self) -> None:
        self.application.lifecycle_status = (
            ServiceApplication.LifecycleStatus.AWAITING_FINAL_DECISION
        )
        self.application.save(update_fields=["lifecycle_status", "updated_at"])
        with self.assertRaisesMessage(PaymentDomainError, "não aprovadas"):
            self.service.create_refund_request(
                application=self.application,
                requested_by=self.candidate,
                amount=Decimal("140.00"),
            )
        self.assertFalse(
            RefundRequest.objects.filter(application=self.application).exists()
        )

        refund = RefundRequest.objects.create(
            application=self.application,
            status=RefundRequest.Status.REQUESTED,
            amount=Decimal("140.00"),
            reason="Pedido do candidato",
            requested_by=self.candidate,
        )
        with self.assertRaisesMessage(PaymentDomainError, "fundamento"):
            self.service.deny(
                refund_request=refund, denied_by=self.approver, reason="   "
            )
        denied = self.service.deny(
            refund_request=refund,
            denied_by=self.approver,
            reason="Fora da hipótese de devolução",
        )
        self.assertEqual(denied.status, RefundRequest.Status.DENIED)
        self.assertEqual(denied.denial_reason, "Fora da hipótese de devolução")
        self.assertEqual(denied.denied_by_id, self.approver.pk)
        self.assertIsNotNone(denied.denied_at)
        self.assertIsNone(denied.active_refund_lock)
        self.assertTrue(
            ApplicationEvent.objects.filter(
                application=self.application, event_code="refund.denied"
            ).exists()
        )

        self._make_eligible()
        approved = self._approved_request()
        with self.assertRaisesMessage(PaymentDomainError, "segundo aprovador"):
            self.service.execute(
                refund_request=approved,
                executed_by=self.approver,
                receipt_file=_receipt(),
            )
        with self.assertRaisesMessage(PaymentDomainError, "comprovante"):
            self.service.execute(
                refund_request=approved, executed_by=self.executor
            )


@override_settings(MEDIA_ROOT=MEDIA_ROOT)
class RefundConcurrencyTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self) -> None:
        self.candidate = User.objects.create_user(
            username="refund-conc-candidate",
            email="refund-conc-candidate@example.com",
            password="pass",
        )
        self.approver = User.objects.create_user(
            username="refund-conc-approver",
            email="refund-conc-approver@example.com",
            password="pass",
            role=User.Role.SECRETARIAT,
        )
        self.executor = User.objects.create_user(
            username="refund-conc-executor",
            email="refund-conc-executor@example.com",
            password="pass",
            role=User.Role.SECRETARIAT,
        )
        self.term = AcademicTerm.objects.create(year=2059, period="first")
        self.application = ApplicationSubmissionService().create_application(
            term=self.term,
            owner=self.candidate,
            modality="consultation",
            researcher_name="Reembolso Concorrente",
            contact_email="conc@example.com",
        )
        self.fee = self.application.fee_requirements.get(
            fee_type=FeeRequirement.FeeType.APPLICATION_FEE
        )
        instrument = PaymentOrchestrationService().create_payment_instrument(
            fee_requirement=self.fee,
            method=PaymentInstrument.Method.PIX,
            created_by=self.candidate,
        )
        ManualPaymentService().confirm_manual_payment(
            instrument=instrument, confirmed_by=self.approver
        )
        self.application.refresh_from_db()
        self.application.lifecycle_status = (
            ServiceApplication.LifecycleStatus.NOT_APPROVED
        )
        self.application.save(update_fields=["lifecycle_status", "updated_at"])
        self.application.refresh_from_db()

    def tearDown(self) -> None:
        close_old_connections()
        super().tearDown()

    def test_TST_REF_CONC_001_duas_solicitacoes_integrais_concorrentes(self) -> None:
        barrier = Barrier(2, timeout=30)
        created: list[int] = []
        errors: list[Exception] = []

        def request_refund() -> None:
            close_old_connections()
            try:
                barrier.wait()
                application = ServiceApplication.objects.get(pk=self.application.pk)
                refund = RefundRequestService().create_refund_request(
                    application=application,
                    requested_by=User.objects.get(pk=self.candidate.pk),
                    amount=Decimal("140.00"),
                )
                created.append(refund.pk)
            except Exception as exc:  # noqa: BLE001 - reportado no teste
                errors.append(exc)
            finally:
                close_old_connections()

        threads = [Thread(target=request_refund) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=60)

        self.assertEqual(len(created), 1)
        self.assertEqual(len(errors), 1)
        self.assertIsInstance(errors[0], PaymentDomainError)
        self.assertEqual(
            RefundRequest.objects.filter(application=self.application).count(), 1
        )
        active = RefundRequest.objects.filter(
            application=self.application,
            status__in=RefundRequest.ACTIVE_STATES,
        )
        self.assertEqual(active.count(), 1)
        self.assertEqual(active.first().active_refund_lock, self.application.pk)

    def test_TST_REF_CONC_002_duas_execucoes_intercaladas_sem_reler_estado(
        self,
    ) -> None:
        service = RefundRequestService()
        refund = service.create_refund_request(
            application=self.application,
            requested_by=self.candidate,
            amount=Decimal("140.00"),
        )
        service.approve(refund_request=refund, approved_by=self.approver)
        stale_a = RefundRequest.objects.get(pk=refund.pk)
        stale_b = RefundRequest.objects.get(pk=refund.pk)
        barrier = Barrier(2, timeout=30)
        results: list[RefundRequest] = []
        errors: list[Exception] = []

        def execute_refund(stale: RefundRequest) -> None:
            close_old_connections()
            try:
                barrier.wait()
                results.append(
                    RefundRequestService().execute(
                        refund_request=stale,
                        executed_by=User.objects.get(pk=self.executor.pk),
                        receipt_file=_receipt(),
                    )
                )
            except Exception as exc:  # noqa: BLE001 - reportado no teste
                errors.append(exc)
            finally:
                close_old_connections()

        threads = [
            Thread(target=execute_refund, args=(stale_a,)),
            Thread(target=execute_refund, args=(stale_b,)),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=60)

        self.assertEqual(errors, [])
        self.assertEqual(len(results), 2)
        self.assertTrue(
            all(result.status == RefundRequest.Status.EXECUTED for result in results)
        )
        self.assertEqual(
            RefundRequest.objects.filter(
                application=self.application,
                status=RefundRequest.Status.EXECUTED,
            ).count(),
            1,
        )
        self.assertEqual(
            ApplicationEvent.objects.filter(
                application=self.application, event_code="refund.executed"
            ).count(),
            1,
        )
        self.assertEqual(
            FileAsset.objects.filter(
                application=self.application,
                purpose=FileAsset.Purpose.PAYMENT_RECEIPT,
            ).count(),
            1,
        )
        self.application.refresh_from_db()
        self.assertEqual(
            self.application.payment_state,
            ServiceApplication.PaymentState.REFUNDED,
        )
