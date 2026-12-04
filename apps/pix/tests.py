import base64
import tempfile
from datetime import timedelta
from decimal import Decimal
from typing import Any, cast
from unittest.mock import patch

from django.test import TestCase, override_settings
from django.urls import reverse

from applications.models import ServiceApplication
from applications.services import ApplicationSubmissionService
from files.models import FileAsset
from payments.models import FeeRequirement, PaymentInstrument
from payments.services import ManualPaymentService
from pix.models import PixPaymentInstrument, PixWebhookEvent
from pix.services import PixPaymentDomainError, PixPaymentService
from terms.models import AcademicTerm
from users.models import User

PIX_RESULT = {
    "idfpix": "pix-abc-123",
    "qrCode": "00020126580014br.gov.bcb.pix0136a4bbf0-000000",
    "qrCodeImgBase64": base64.b64encode(b"qr-png").decode("ascii"),
    "status": "ativo",
    "expiracao": 3600,
}


@override_settings(
    MEDIA_ROOT=tempfile.mkdtemp(prefix="cea-pix-media-"),
    PIX_WEBHOOK_TOKEN="teste-token",
    PIX_EXPIRATION_SECONDS=3600,
)
class PixScenarioTests(TestCase):
    def setUp(self) -> None:
        self.candidate = User.objects.create_user(
            username="candidate_pix",
            email="candidate_pix@example.com",
            password="pass",
            tax_id="12345678901",
        )
        self.term = AcademicTerm.objects.create(year=2026, period="first")
        self.service = PixPaymentService()

    def create_consultation(self) -> ServiceApplication:
        return ApplicationSubmissionService().create_application(
            term=self.term,
            owner=self.candidate,
            modality="consultation",
            researcher_name="João Pix",
            contact_email="joao@example.com",
        )

    def get_fee(self, application: ServiceApplication) -> FeeRequirement:
        return application.fee_requirements.get(
            fee_type=FeeRequirement.FeeType.APPLICATION_FEE
        )

    def generate_pix(self, application: ServiceApplication) -> PixPaymentInstrument:
        with patch("pix.gateways.PixGateway.generate_pix", return_value=PIX_RESULT):
            return self.service.generate_pix_for_fee(
                fee_requirement=self.get_fee(application),
                created_by=self.candidate,
            )

    # ------------------------------------------------------------------
    # TS-PIX-001 — Geração com payload correto
    # ------------------------------------------------------------------

    def test_TS_PIX_001_geracao_com_payload_correto(self) -> None:
        application = self.create_consultation()
        captured: dict = {}

        def fake_generate(payload):
            captured.update(payload)
            return PIX_RESULT

        with patch("pix.gateways.PixGateway.generate_pix", side_effect=fake_generate):
            self.service.generate_pix_for_fee(
                fee_requirement=self.get_fee(application),
                created_by=self.candidate,
            )
        self.assertEqual(captured["valor"], "140,00")
        self.assertEqual(captured["expiracao"], 3600)
        self.assertEqual(captured["tipoPessoa"], "PF")
        self.assertEqual(captured["docPesOrg"], "12345678901")
        self.assertIn("infoCobranca", captured)
        self.assertEqual(
            captured["codigoUnidadeDespesa"], 1
        )

    # ------------------------------------------------------------------
    # TS-PIX-013 — Estrangeiro sem CPF usa o CNPJ institucional
    # ------------------------------------------------------------------

    @override_settings(
        PAYMENT_FOREIGNER_CNPJ="63025530000880",
        PAYMENT_FOREIGNER_NAME="IME-USP",
    )
    def test_TS_PIX_013_estrangeiro_sem_cpf_usa_cnpj_do_ime(self) -> None:
        foreigner = User.objects.create_user(
            username="foreigner_pix",
            email="foreigner_pix@example.com",
            password="pass",
        )
        application = ApplicationSubmissionService().create_application(
            term=self.term,
            owner=foreigner,
            modality="consultation",
            researcher_name="John Foreigner",
            contact_email="john@example.com",
            is_foreigner_without_cpf=True,
        )
        captured: dict = {}

        def fake_generate(payload):
            captured.update(payload)
            return PIX_RESULT

        with patch("pix.gateways.PixGateway.generate_pix", side_effect=fake_generate):
            pix = self.service.generate_pix_for_fee(
                fee_requirement=self.get_fee(application),
                created_by=foreigner,
            )
        self.assertEqual(captured["tipoPessoa"], "PJ")
        self.assertEqual(captured["docPesOrg"], "63025530000880")
        self.assertEqual(captured["nomePesOrg"], "IME-USP")
        self.assertEqual(pix.payer_tax_id, "63025530000880")
        self.assertTrue(
            application.events.filter(
                event_code="pix.generated",
                metadata__payer_document_source="institution_cnpj",
            ).exists()
        )

    # A autenticação do gateway é coberta por
    # ``PixGatewayContractTests.test_headers_autenticacao_enviados`` (valores reais).

    # ------------------------------------------------------------------
    # TS-PIX-002 — Armazenamento do Pix gerado
    # ------------------------------------------------------------------

    def test_TS_PIX_002_armazenamento_do_pix(self) -> None:
        application = self.create_consultation()
        pix = self.generate_pix(application)
        pix.refresh_from_db()
        self.assertEqual(pix.pix_reference, "pix-abc-123")
        self.assertEqual(pix.qr_code_payload, PIX_RESULT["qrCode"])
        asset = pix.qr_code_image_asset
        self.assertIsNotNone(asset)
        assert asset is not None
        self.assertEqual(asset.purpose, "pix_qrcode_image")
        self.assertIsNotNone(pix.generated_at)
        self.assertIsNotNone(pix.expires_at)
        assert pix.generated_at is not None
        assert pix.expires_at is not None
        self.assertEqual(
            pix.expires_at - pix.generated_at, timedelta(seconds=3600)
        )

    # Cobre: TS-INT-005
    def test_TS_PIX_001b_falha_de_storage_do_qr_nao_invalida_pix(self) -> None:
        application = self.create_consultation()
        with (
            patch("pix.gateways.PixGateway.generate_pix", return_value=PIX_RESULT),
            patch(
                "pix.services.create_file_asset_from_bytes",
                side_effect=PermissionError("media read-only"),
            ),
        ):
            pix = self.service.generate_pix_for_fee(
                fee_requirement=self.get_fee(application),
                created_by=self.candidate,
            )
        self.assertIsNone(pix.qr_code_image_asset_id)
        self.assertEqual(pix.qr_code_payload, PIX_RESULT["qrCode"])

    def test_TS_PIX_002_pix_ja_gerado_e_reutilizado(self) -> None:
        application = self.create_consultation()
        pix1 = self.generate_pix(application)
        pix2 = self.generate_pix(application)
        self.assertEqual(pix1.pk, pix2.pk)
        self.assertEqual(
            application.fee_requirements.get(
                fee_type=FeeRequirement.FeeType.APPLICATION_FEE
            )
            .payment_instruments.filter(state=PaymentInstrument.State.ACTIVE)
            .count(),
            1,
        )

    # ------------------------------------------------------------------
    # TS-PIX-003 — Consulta com parâmetro verificar
    # ------------------------------------------------------------------

    def test_TS_PIX_003_consulta_atualiza_pagamento(self) -> None:
        application = self.create_consultation()
        pix = self.generate_pix(application)
        with patch(
            "pix.gateways.PixGateway.check_pix_status",
            # docs/PIX.md usa "Concluído" na consulta (webhook usa "Pago").
            return_value={"status": "Concluído", "valor": "140,00"},
        ):
            self.service.check_pix_status(pix)
        pix.payment_instrument.refresh_from_db()
        self.assertEqual(pix.payment_instrument.state, PaymentInstrument.State.PAID)

    # TST-PIX-018
    def test_TST_PIX_018_segundo_pix_quitado_vai_para_revisao(self) -> None:
        application = self.create_consultation()
        fee = self.get_fee(application)
        first = self.generate_pix(application)
        self.service.process_webhook_payload(
            raw_payload={
                "idfpix": first.pix_reference,
                "status": "Pago",
                "valor": "140,00",
            },
            token="teste-token",
        )
        second_instrument = PaymentInstrument.objects.create(
            fee_requirement=fee,
            method=PaymentInstrument.Method.PIX,
            state=PaymentInstrument.State.CANCELED,
            amount=fee.amount,
        )
        PixPaymentInstrument.objects.create(
            payment_instrument=second_instrument,
            pix_reference="pix-duplicado-ctn",
            qr_code_payload="payload-duplicado",
            external_status="pago",
        )
        event = self.service.process_webhook_payload(
            raw_payload={
                "idfpix": "pix-duplicado-ctn",
                "status": "Pago",
                "valor": "140,00",
            },
            token="teste-token",
        )
        second_instrument.refresh_from_db()
        fee.refresh_from_db()
        self.assertTrue(event.processed)
        self.assertEqual(
            second_instrument.state, PaymentInstrument.State.REQUIRES_REVIEW
        )
        self.assertTrue(second_instrument.requires_refund)
        self.assertEqual(fee.paid_amount, fee.amount)
        self.assertTrue(
            application.events.filter(
                event_code="payment.requires_review",
                metadata__instrument_id=second_instrument.pk,
            ).exists()
        )

    # ------------------------------------------------------------------
    # TS-PIX-004 — Webhook válido
    # ------------------------------------------------------------------

    def test_TS_PIX_004_webhook_valido_confirma_pagamento(self) -> None:
        application = self.create_consultation()
        pix = self.generate_pix(application)
        payload = {"idfpix": pix.pix_reference, "status": "Pago", "valor": "140,00"}
        event = self.service.process_webhook_payload(
            raw_payload=payload, token="teste-token"
        )
        self.assertTrue(event.token_valid)
        self.assertTrue(event.processed)
        pix.payment_instrument.refresh_from_db()
        pix.refresh_from_db()
        self.assertEqual(pix.payment_instrument.state, PaymentInstrument.State.PAID)
        self.assertIsNotNone(pix.paid_at)
        application.refresh_from_db()
        self.assertEqual(
            application.payment_state, ServiceApplication.PaymentState.PAID
        )
        self.assertTrue(
            application.fee_requirements.get(
                fee_type=FeeRequirement.FeeType.APPLICATION_FEE
            ).is_paid
        )
        self.assertTrue(
            application.events.filter(event_code="pix.confirmed").exists()
        )

    # ------------------------------------------------------------------
    # TS-PIX-005 — Webhook com token inválido
    # ------------------------------------------------------------------

    def test_TS_PIX_005_token_invalido_rejeitado(self) -> None:
        application = self.create_consultation()
        pix = self.generate_pix(application)
        payload = {"idfpix": pix.pix_reference, "status": "Pago", "valor": "140,00"}
        event = self.service.process_webhook_payload(
            raw_payload=payload, token="token-errado"
        )
        self.assertFalse(event.token_valid)
        self.assertTrue(event.processed)
        self.assertIsNotNone(event.error_message)
        pix.payment_instrument.refresh_from_db()
        self.assertNotEqual(
            pix.payment_instrument.state, PaymentInstrument.State.PAID
        )
        self.assertNotEqual(application.payment_state, ServiceApplication.PaymentState.PAID)

    # ------------------------------------------------------------------
    # TS-PIX-006 — Webhook duplicado
    # ------------------------------------------------------------------

    def test_TS_PIX_006_webhook_duplicado_idempotente(self) -> None:
        application = self.create_consultation()
        pix = self.generate_pix(application)
        payload = {"idfpix": pix.pix_reference, "status": "Pago", "valor": "140,00"}
        self.service.process_webhook_payload(raw_payload=payload, token="teste-token")
        self.service.process_webhook_payload(raw_payload=payload, token="teste-token")
        pix.payment_instrument.refresh_from_db()
        self.assertEqual(pix.payment_instrument.state, PaymentInstrument.State.PAID)
        self.assertEqual(
            application.events.filter(event_code="pix.confirmed").count(),
            1,
        )

    # ------------------------------------------------------------------
    # TS-PIX-007 — Webhook com valor divergente
    # ------------------------------------------------------------------

    def test_TS_PIX_007_valor_divergente_requer_revisao(self) -> None:
        application = self.create_consultation()
        pix = self.generate_pix(application)
        payload = {"idfpix": pix.pix_reference, "status": "Pago", "valor": "100,00"}
        event = self.service.process_webhook_payload(
            raw_payload=payload, token="teste-token"
        )
        self.assertTrue(event.token_valid)
        self.assertIsNotNone(event.error_message)
        pix.payment_instrument.refresh_from_db()
        self.assertEqual(
            pix.payment_instrument.state, PaymentInstrument.State.REQUIRES_REVIEW
        )
        self.assertTrue(
            application.events.filter(event_code="pix.requires_review").exists()
        )

    # ------------------------------------------------------------------
    # TS-PIX-008 — Webhook de Pix desconhecido
    # ------------------------------------------------------------------

    def test_TS_PIX_008_pix_desconhecido(self) -> None:
        application = self.create_consultation()
        payload = {"idfpix": "nao-existe", "status": "Pago", "valor": "140,00"}
        event = self.service.process_webhook_payload(
            raw_payload=payload, token="teste-token"
        )
        self.assertTrue(event.processed)
        self.assertIsNotNone(event.error_message)
        self.assertNotEqual(application.payment_state, ServiceApplication.PaymentState.PAID)

    # ------------------------------------------------------------------
    # TS-PIX-009 — Reconciliação com listarConcluidos
    # ------------------------------------------------------------------

    def test_TS_PIX_009_reconciliacao_confirma_pagamentos(self) -> None:
        application = self.create_consultation()
        pix = self.generate_pix(application)
        completed = [
            {"idfpix": pix.pix_reference, "status": "Pago", "valor": "140,00"}
        ]
        with patch(
            "pix.gateways.PixGateway.list_completed_pix", return_value=completed
        ):
            count = self.service.reconcile_completed_pix("2026-01-01", "2026-01-10")
        self.assertEqual(count, 1)
        pix.payment_instrument.refresh_from_db()
        self.assertEqual(pix.payment_instrument.state, PaymentInstrument.State.PAID)

    def test_TS_PIX_009_periodo_maior_que_30_dias_rejeitado(self) -> None:
        with self.assertRaises(PixPaymentDomainError):
            self.service.reconcile_completed_pix("2026-01-01", "2026-03-15")

    def test_TS_PIX_009_listarconcluidos_usa_dtaini_dtafim(self) -> None:
        captured: dict[str, object] = {}

        class _Response:
            def json(self) -> list:
                return []

            def raise_for_status(self) -> None:
                return None

        def fake_request(
            method: str,
            path: str,
            *,
            json_body: dict | None = None,
            params: dict | None = None,
        ) -> _Response:
            captured["method"] = method
            captured["path"] = path
            captured["params"] = params or {}
            return _Response()

        with patch("pix.gateways.PixGateway._request", side_effect=fake_request):
            self.service.reconcile_completed_pix("2026-01-01", "2026-01-10")
        self.assertEqual(captured["method"], "GET")
        self.assertEqual(captured["path"], "pix/listarConcluidos")
        params = captured["params"]
        assert isinstance(params, dict)
        self.assertEqual(params["dtaini"], "01/01/2026 00:00:00")
        self.assertEqual(params["dtafim"], "10/01/2026 23:59:59")

    # ------------------------------------------------------------------
    # TS-PIX-010 — Simulação de pagamento em desenvolvimento
    # ------------------------------------------------------------------

    def test_TS_PIX_010_simulacao_apenas_em_dev(self) -> None:
        application = self.create_consultation()
        pix = self.generate_pix(application)
        with override_settings(ALLOW_PAYMENT_SIMULATION=False), self.assertRaises(PixPaymentDomainError):
            self.service.simulate_payment(pix)
        with override_settings(DEBUG=True):
            self.service.simulate_payment(pix)
        pix.payment_instrument.refresh_from_db()
        self.assertEqual(pix.payment_instrument.state, PaymentInstrument.State.PAID)

    # ------------------------------------------------------------------
    # TS-PIX-011 — PDF e QR Code
    # ------------------------------------------------------------------

    def test_TS_PIX_011_qrcode_asset_criado(self) -> None:
        application = self.create_consultation()
        pix = self.generate_pix(application)
        asset = FileAsset.objects.filter(purpose="pix_qrcode_image").first()
        self.assertIsNotNone(asset)
        assert asset is not None
        self.assertEqual(pix.qr_code_image_asset_id, asset.id)
        assert asset.size_bytes is not None
        self.assertGreater(asset.size_bytes, 0)

        self.client.force_login(self.candidate)
        response = self.client.get(reverse("pix:qrcode_image", args=[pix.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], asset.content_type)
        content = b"".join(cast(Any, response).streaming_content)
        self.assertTrue(content)

    # ------------------------------------------------------------------
    # TS-PIX-012 — Verificação Ativa de webhook pendente
    # ------------------------------------------------------------------

    def test_TS_PIX_012_verificacao_ativa_reprocessa_evento_pendente(self) -> None:
        from pix.tasks import reconcile_completed_pix_task

        application = self.create_consultation()
        pix = self.generate_pix(application)
        PixWebhookEvent.objects.create(
            pix_reference=pix.pix_reference,
            raw_payload={"idfpix": pix.pix_reference},
            token_valid=True,
            processed=False,
            processing_state=PixWebhookEvent.ProcessingState.VERIFICATION_PENDING,
        )
        with (
            patch.object(
                PixPaymentService, "reconcile_completed_pix", return_value=0
            ),
            patch.object(PixPaymentService, "check_pix_status") as check,
        ):
            result = reconcile_completed_pix_task.run()
        self.assertEqual(result, 0)
        check.assert_called_once()
        _pix, kwargs = check.call_args
        self.assertTrue(kwargs.get("verify"))


@override_settings(
    MEDIA_ROOT=tempfile.mkdtemp(prefix="cea-pix-media-"),
    PIX_WEBHOOK_TOKEN="teste-token",
)
class PixWebhookViewTests(TestCase):
    def setUp(self) -> None:
        self.candidate = User.objects.create_user(
            username="candidate_wh",
            email="candidate_wh@example.com",
            password="pass",
        )
        self.term = AcademicTerm.objects.create(year=2026, period="first")
        self.service = PixPaymentService()

    def create_paid_pix(self) -> PixPaymentInstrument:
        application = ApplicationSubmissionService().create_application(
            term=self.term,
            owner=self.candidate,
            modality="consultation",
            researcher_name="Maria Webhook",
            contact_email="maria@example.com",
        )
        with patch(
            "pix.gateways.PixGateway.generate_pix", return_value=PIX_RESULT
        ):
            pix = self.service.generate_pix_for_fee(
                fee_requirement=application.fee_requirements.get(
                    fee_type=FeeRequirement.FeeType.APPLICATION_FEE
                ),
                created_by=self.candidate,
            )
        return pix

    def test_TS_ACAD_009_pagamento_tardio_em_inscricao_cancelada(self) -> None:
        from applications.cancellation import ApplicationCancellationService

        pix = self.create_paid_pix()
        application = pix.payment_instrument.fee_requirement.application
        secretariat = User.objects.create_user(
            username="secretariat_late_pix",
            email="secretariat_late_pix@example.com",
            password="pass",
            role=User.Role.SECRETARIAT,
        )
        ApplicationCancellationService().cancel(
            application=application,
            actor=secretariat,
            reason="Cancelamento antes do webhook.",
        )
        response = self.client.post(
            "/webhooks/pix/",
            data={
                "idfpix": pix.pix_reference,
                "status": "Pago",
                "valor": "140,00",
            },
            content_type="application/json",
            HTTP_X_TOKEN="teste-token",
        )
        self.assertEqual(response.status_code, 200)
        application.refresh_from_db()
        pix.payment_instrument.refresh_from_db()
        self.assertEqual(
            application.lifecycle_status,
            ServiceApplication.LifecycleStatus.CANCELED,
        )
        self.assertEqual(
            pix.payment_instrument.state,
            PaymentInstrument.State.REQUIRES_REVIEW,
        )
        self.assertTrue(
            application.events.filter(
                event_code="payment.late_in_canceled_or_deleted"
            ).exists()
        )

    # TST-PIX-001
    def test_webhook_endpoint_confirma_pagamento(self) -> None:
        pix = self.create_paid_pix()
        response = self.client.post(
            "/webhooks/pix/",
            data={
                "idfpix": pix.pix_reference,
                "status": "Pago",
                "valor": "140,00",
            },
            content_type="application/json",
            HTTP_X_TOKEN="teste-token",
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(PixWebhookEvent.objects.filter(pix_reference=pix.pix_reference, token_valid=True).exists())

    # TST-PIX-002
    def test_webhook_endpoint_token_invalido_rejeitado(self) -> None:
        pix = self.create_paid_pix()
        response = self.client.post(
            "/webhooks/pix/",
            data={
                "idfpix": pix.pix_reference,
                "status": "Pago",
                "valor": "140,00",
            },
            content_type="application/json",
            HTTP_X_TOKEN="errado",
        )
        self.assertEqual(response.status_code, 401)
        # DTC-010: token inválido é recusado antes de persistir o payload.
        self.assertFalse(
            PixWebhookEvent.objects.filter(pix_reference=pix.pix_reference).exists()
        )

    @override_settings(PIX_WEBHOOK_ALLOWED_IPS=frozenset({"203.0.113.10"}))
    # TST-PIX-016
    def test_webhook_recusa_ip_fora_da_allowlist(self) -> None:
        pix = self.create_paid_pix()
        response = self.client.post(
            "/webhooks/pix/",
            data={"idfpix": pix.pix_reference, "status": "Pago"},
            content_type="application/json",
            HTTP_X_TOKEN="teste-token",
            REMOTE_ADDR="198.51.100.50",
        )
        self.assertEqual(response.status_code, 403)
        self.assertFalse(
            PixWebhookEvent.objects.filter(pix_reference=pix.pix_reference).exists()
        )

    @override_settings(PIX_WEBHOOK_ALLOWED_IPS=frozenset({"203.0.113.10"}))
    # TST-PIX-017
    def test_webhook_aceita_ip_da_allowlist(self) -> None:
        pix = self.create_paid_pix()
        response = self.client.post(
            "/webhooks/pix/",
            data={"idfpix": pix.pix_reference, "status": "Pago", "valor": "140,00"},
            content_type="application/json",
            HTTP_X_TOKEN="teste-token",
            REMOTE_ADDR="203.0.113.10",
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(
            PixWebhookEvent.objects.filter(
                pix_reference=pix.pix_reference, token_valid=True
            ).exists()
        )


@override_settings(
    MEDIA_ROOT=tempfile.mkdtemp(prefix="cea-pix-media-"),
    PIX_WEBHOOK_TOKEN="teste-token",
)
class PixDetailViewPermissionTests(TestCase):
    """Autorização da página de detalhe do Pix (pix:detail)."""

    def setUp(self) -> None:
        self.candidate = User.objects.create_user(
            username="candidate_pix_view",
            email="candidate_pix_view@example.com",
            password="pass",
            role=User.Role.CANDIDATE,
        )
        self.other_candidate = User.objects.create_user(
            username="other_candidate_pix_view",
            email="other_candidate_pix_view@example.com",
            password="pass",
            role=User.Role.CANDIDATE,
        )
        self.secretariat = User.objects.create_user(
            username="secretariat_pix_view",
            email="secretariat_pix_view@example.com",
            password="pass",
            role=User.Role.SECRETARIAT,
        )
        self.administrator = User.objects.create_user(
            username="admin_pix_view",
            email="admin_pix_view@example.com",
            password="pass",
            role=User.Role.ADMINISTRATOR,
        )
        self.term = AcademicTerm.objects.create(year=2026, period="first")
        self.application = ApplicationSubmissionService().create_application(
            term=self.term,
            owner=self.candidate,
            modality="consultation",
            researcher_name="Maria Pix Detail",
            contact_email="maria_detail@example.com",
        )

    def _detail_url(self) -> str:
        return reverse("pix:detail", kwargs={"protocol": self.application.protocol})

    # TST-PIX-003
    def test_owner_pode_ver_a_pagina(self) -> None:
        self.client.force_login(self.candidate)
        response = self.client.get(self._detail_url())
        self.assertEqual(response.status_code, 200)

    # TST-PIX-004
    def test_secretaria_e_administrador_podem_ver_a_pagina(self) -> None:
        for staff in (self.secretariat, self.administrator):
            self.client.force_login(staff)
            response = self.client.get(self._detail_url())
            self.assertEqual(response.status_code, 200)

    # TST-PIX-005
    def test_outro_candidato_nao_pode_ver_a_pagina(self) -> None:
        self.client.force_login(self.other_candidate)
        response = self.client.get(self._detail_url())
        self.assertEqual(response.status_code, 404)

    # TST-PIX-006
    def test_pix_expirado_permite_gerar_novo(self) -> None:
        fee = self.application.fee_requirements.get(
            fee_type=FeeRequirement.FeeType.APPLICATION_FEE
        )
        with patch("pix.gateways.PixGateway.generate_pix", return_value=PIX_RESULT):
            pix = PixPaymentService().generate_pix_for_fee(
                fee_requirement=fee,
                created_by=self.candidate,
            )
        instrument = pix.payment_instrument
        instrument.state = PaymentInstrument.State.EXPIRED
        instrument.active_unique_fee_token = None
        instrument.save(
            update_fields=["state", "active_unique_fee_token", "updated_at"]
        )
        self.client.force_login(self.candidate)
        response = self.client.get(self._detail_url())
        self.assertContains(response, "Gerar Pix")
        self.assertNotContains(response, str(PIX_RESULT["qrCode"]))

    # TST-PIX-007
    def test_pix_ativo_mais_recente_tem_prioridade_sobre_pix_pago_antigo(self) -> None:
        fee = self.application.fee_requirements.get(
            fee_type=FeeRequirement.FeeType.APPLICATION_FEE
        )
        service = PixPaymentService()
        with patch("pix.gateways.PixGateway.generate_pix", return_value=PIX_RESULT):
            first = service.generate_pix_for_fee(
                fee_requirement=fee,
                created_by=self.candidate,
            )
        ManualPaymentService().confirm_manual_payment(
            instrument=first.payment_instrument,
            confirmed_by=self.secretariat,
        )
        supplement = FeeRequirement.objects.create(
            application=self.application,
            fee_type=FeeRequirement.FeeType.SUPPLEMENT_FEE,
            base_amount=Decimal("50.00"),
            adjustment_amount=Decimal("0.00"),
            amount=Decimal("50.00"),
            reason="Taxa complementar",
        )
        new_result = {
            **PIX_RESULT,
            "idfpix": "pix-novo-456",
            "qrCode": "00020126580014br.gov.bcb.pix0136novo-payload",
        }
        with patch("pix.gateways.PixGateway.generate_pix", return_value=new_result):
            service.generate_pix_for_fee(
                fee_requirement=supplement,
                created_by=self.candidate,
            )
        self.client.force_login(self.candidate)
        response = self.client.get(self._detail_url())
        self.assertContains(response, str(new_result["qrCode"]))
        self.assertNotContains(response, str(PIX_RESULT["qrCode"]))


class _FakeResponse:
    """Stub mínimo de ``httpx.Response`` para exercitar o gateway real."""

    def __init__(self, payload: object, content: bytes = b"") -> None:
        self._payload = payload
        self.content = content

    def json(self) -> object:
        return self._payload

    def raise_for_status(self) -> None:
        return None


@override_settings(
    PIX_BASE_URL="https://wspix.test/api",
    PIX_USERNAME="consumerdi",
    PIX_PASSWORD="teste1",
)
class PixGatewayContractTests(TestCase):
    """Garante que o PixGateway conversa com o WSPIX no contrato da spec.

    Endpoints verificados (tmp/extracted/pix_spec.txt e docs/PIX.md):
    gerar, consultar, listarConcluidos, pdf, qrcode, simularPag e
    webhookConfig.
    """

    def setUp(self) -> None:
        from pix.gateways import PixGateway

        self.gateway = PixGateway()
        self.calls: list[tuple[Any, ...]] = []

    def _patch_request(self, payload: object, content: bytes = b"") -> Any:
        def fake_request(method: str, path: str, *, json_body: dict | None = None, params: dict | None = None):
            self.calls.append((method, path, json_body, params))
            return _FakeResponse(payload, content)

        return patch("pix.gateways.PixGateway._request", side_effect=fake_request)

    # TST-PIX-008
    def test_gerar_usa_post_pix_gerar_com_autenticacao(self) -> None:
        with self._patch_request({"idfpix": "pix-1", "qrCode": "000201"}):
            result = self.gateway.generate_pix({"tipoPessoa": "PF"})
        self.assertEqual(result["idfpix"], "pix-1")
        method, path, body, _params = self.calls[0]
        self.assertEqual(method, "POST")
        self.assertEqual(path, "pix/gerar")
        self.assertEqual(body, {"tipoPessoa": "PF"})

    # TST-PIX-009
    def test_headers_autenticacao_enviados(self) -> None:
        from pix.gateways import PixGateway

        headers = PixGateway()._headers()
        self.assertEqual(headers["X-Username"], "consumerdi")
        self.assertEqual(headers["X-Password"], "teste1")

    def test_TS_INT_001_timeout_do_pix_vira_erro_de_gateway(self) -> None:
        import httpx

        from pix.gateways import PixGatewayError

        with patch(
            "httpx.Client.request", side_effect=httpx.TimeoutException("timeout")
        ), self.assertRaises(PixGatewayError):
            self.gateway.check_pix_status("pix-timeout")

    # TST-PIX-010
    def test_consultar_usa_get_por_idfpix(self) -> None:
        with self._patch_request({"status": "Ativo"}):
            result = self.gateway.check_pix_status("pix-1")
        self.assertEqual(result["status"], "Ativo")
        method, path, _body, params = self.calls[0]
        self.assertEqual(method, "GET")
        self.assertEqual(path, "pix/pix-1")
        self.assertNotIn("verificar", params)

    # TST-PIX-011
    def test_consultar_com_verificar_envia_query_param(self) -> None:
        with self._patch_request({"status": "Concluído"}):
            self.gateway.check_pix_status("pix-1", verify=True)
        method, path, _body, params = self.calls[0]
        self.assertEqual(method, "GET")
        self.assertEqual(path, "pix/pix-1")
        self.assertEqual(params, {"verificar": "1"})

    # A formatação de ``dtaini``/``dtafim`` e o caminho ``pix/listarConcluidos``
    # são cobertos por ``PixScenarioTests.test_TS_PIX_009_listarconcluidos_usa_dtaini_dtafim``.

    # TST-PIX-012
    def test_pdf_qrcode_e_simular_pagamento(self) -> None:
        with self._patch_request(None, b"%PDF"):
            pdf = self.gateway.generate_pdf("pix-1")
        with self._patch_request(None, b"PNG"):
            qr = self.gateway.generate_qrcode("pix-1")
        with self._patch_request({"retorno": "ok"}):
            sim = self.gateway.simulate_payment("pix-1")
        self.assertEqual(pdf, b"%PDF")
        self.assertEqual(qr, b"PNG")
        self.assertEqual(sim["retorno"], "ok")
        methods = [call[0] for call in self.calls]
        paths = [call[1] for call in self.calls]
        self.assertEqual(methods, ["GET", "GET", "PATCH"])
        self.assertEqual(paths, ["pix/pix-1/pdf", "pix/pix-1/qrcode", "pix/pix-1/simularPag"])

    # TST-PIX-013
    def test_webhook_config_cadastro_e_remocao(self) -> None:
        with self._patch_request({"retorno": "ok", "mensagem": "cadastrado"}):
            result = self.gateway.configure_webhook("https://cea.test/webhooks/pix/", "token-1")
        with self._patch_request({"retorno": "ok"}):
            self.gateway.remove_webhook()
        self.assertIn("mensagem", result)
        first_method, first_path, first_body, _ = self.calls[0]
        self.assertEqual(first_method, "POST")
        self.assertEqual(first_path, "pix/webhookConfig")
        self.assertEqual(first_body, {"url": "https://cea.test/webhooks/pix/", "token": "token-1"})
        second_method, second_path, _body, _ = self.calls[1]
        self.assertEqual(second_method, "DELETE")
        self.assertEqual(second_path, "pix/webhookConfig")


@override_settings(PAYMENT_GATEWAY_FAKE=True)
class FakePixGatewayTests(TestCase):
    """Gateway simulado da stack E2E (sem rede)."""

    # TST-PIX-014
    def test_fake_gateway_cobre_geracao_consulta_listagem_e_arquivos(self) -> None:
        from pix.gateways import FakePixGateway, get_pix_gateway

        gateway = get_pix_gateway()
        self.assertIsInstance(gateway, FakePixGateway)
        result = gateway.generate_pix({"valor": "80,00"})
        reference = result["idfpix"]
        self.assertTrue(reference.startswith("fp-"))
        self.assertLessEqual(len(reference), 35)
        self.assertEqual(set(result), {"idfpix", "qrCode", "qrCodeImgBase64"})
        self.assertTrue(result["qrCode"])

        status = gateway.check_pix_status(reference, verify=True)
        self.assertEqual(status["status"], "Concluído")
        self.assertEqual(status["valor"], "80,00")
        for field in (
            "dataGeracao",
            "dataExpiracao",
            "dataPag",
            "tipoPessoa",
            "nomePesOrg",
            "docPesOrg",
            "nomePesOrgPag",
            "docPesOrgPag",
        ):
            self.assertIn(field, status)

        completed = gateway.list_completed_pix("01/01/2026 00:00:00", "02/01/2026 00:00:00")
        self.assertEqual(completed[0]["idfpix"], reference)
        self.assertTrue(gateway.generate_pdf(reference).startswith(b"%PDF"))
        self.assertTrue(gateway.generate_qrcode(reference).startswith(b"\x89PNG"))
        self.assertEqual(gateway.simulate_payment(reference)["status"], "Pago")
        self.assertTrue(gateway.configure_webhook("http://x", "token")["configured"])
        self.assertTrue(gateway.remove_webhook()["removed"])

    # TST-PIX-015
    def test_gateway_real_e_padrao_sem_modo_simulado(self) -> None:
        from pix.gateways import PixGateway, get_pix_gateway

        with override_settings(PAYMENT_GATEWAY_FAKE=False):
            self.assertIsInstance(get_pix_gateway(), PixGateway)
