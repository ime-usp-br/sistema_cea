import os
import shutil
import tempfile
import threading
from datetime import timedelta
from pathlib import Path
from typing import Any
from unittest import mock

from django.core import mail
from django.core.cache import cache
from django.core.files.storage import default_storage
from django.core.management import call_command
from django.db import close_old_connections
from django.test import TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from applications.models import ApplicationEvent, ServiceApplication
from audits.models import DatasetAuditSubmission
from audits.services import DatasetAuditService
from files.models import FileAsset
from imports import storage_journal
from imports.importers import LegacyImporter, _safe_imported_link
from imports.models import LegacyOwnershipClaim
from imports.services import LegacyClaimError, LegacyClaimService
from notifications.models import NotificationDispatch
from payments.models import PaymentInstrument
from terms.models import AcademicTerm
from users.models import User

EAGER_EMAIL = override_settings(
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    CELERY_TASK_ALWAYS_EAGER=True,
    CELERY_TASK_EAGER_PROPAGATES=True,
)

LEGACY_RECORD: dict[str, Any] = {
    "protocol": "200000001",
    "modality": "project",
    "researcher_name": "Carla Importada",
    "contact_email": "carla@example.com",
    "tax_id": "33333333333",
    "legacy_contact_email": "carla@example.com",
    "legacy_contact_tax_id": "33333333333",
    "project_title": "Projeto legado B",
    "lifecycle_status": ServiceApplication.LifecycleStatus.AWAITING_PAYMENT,
    "term": {"year": 2025, "period": "first"},
}


class LegacyLinkNormalizationTests(TestCase):
    def test_TST_IMP_LINK_001_normaliza_link_sem_esquema(self):
        self.assertEqual(
            _safe_imported_link("meet.google.com/jko-qyvx-vfo"),
            "https://meet.google.com/jko-qyvx-vfo",
        )
        self.assertEqual(
            _safe_imported_link("//meet.google.com/jko-qyvx-vfo"),
            "https://meet.google.com/jko-qyvx-vfo",
        )
        self.assertEqual(
            _safe_imported_link("https://meet.google.com/jko-qyvx-vfo"),
            "https://meet.google.com/jko-qyvx-vfo",
        )
        self.assertEqual(
            _safe_imported_link("ttps://meet.google.com/jko-qyvx-vfo"),
            "https://meet.google.com/jko-qyvx-vfo",
        )

    def test_TST_IMP_LINK_002_rejeita_link_invalido_ou_perigoso(self):
        for value in (
            None,
            "",
            "javascript:alert(1)",
            "data:text/html,<b>x</b>",
            "ftp://example.com/file",
            "meet.google.com/sala com espaco",
        ):
            self.assertIsNone(_safe_imported_link(value))


class LegacyImportScenarioTests(TestCase):
    def setUp(self) -> None:
        self.candidate = User.objects.create_user(
            username="candidate1",
            email="carla@example.com",
            password="pass",
            role=User.Role.CANDIDATE,
        )
        self.secretariat = User.objects.create_user(
            username="secretaria1",
            email="secretaria@example.com",
            password="pass",
            role=User.Role.SECRETARIAT,
        )
        self.term = AcademicTerm.objects.create(year=2025, period="first")
        self.importer = LegacyImporter()

    def import_record(self, record: dict) -> ServiceApplication:
        report = self.importer.import_records([record])
        self.assertEqual(report.errors, [])
        return report.created[0]

    def test_TS_IMP_001_inscricao_importada_sem_dono_preserva_contatos(self):
        app = self.import_record(LEGACY_RECORD)
        self.assertEqual(app.origin, ServiceApplication.Origin.IMPORTED)
        self.assertIsNone(app.owner_id)
        self.assertEqual(app.legacy_contact_email, "carla@example.com")
        self.assertEqual(app.legacy_contact_tax_id, "33333333333")

    def test_TS_IMP_002_importada_nao_aparece_no_painel_do_candidato(self):
        app = self.import_record(LEGACY_RECORD)
        apps = ServiceApplication.objects.filter(owner=self.candidate)
        self.assertNotIn(app, list(apps))
        self.assertEqual(apps.count(), 0)

    @override_settings(MEDIA_ROOT=tempfile.mkdtemp(prefix="cea-import-media-"))
    def test_TS_IMP_003_anexos_importados_criam_file_asset(self):
        import hashlib

        with tempfile.TemporaryDirectory() as root:
            content = b"%PDF-1.4 exemplo"
            legacy_path = os.path.join(root, "documento.pdf")
            with open(legacy_path, "wb") as handle:
                handle.write(content)
            record = dict(LEGACY_RECORD)
            record["attachments"] = [
                {
                    "legacy_path": "documento.pdf",
                    "content_type": "application/pdf",
                }
            ]
            importer = LegacyImporter(attachments_root=root)
            report = importer.import_records([record])
            self.assertEqual(report.errors, [])
            app = report.created[0]
            file_asset = FileAsset.objects.filter(application=app).first()
            self.assertIsNotNone(file_asset)
            assert file_asset is not None
            self.assertEqual(
                file_asset.sha256_checksum, hashlib.sha256(content).hexdigest()
            )
            self.assertTrue(app.attachments.filter(file_asset=file_asset).exists())

    def test_TS_IMP_004_pagamentos_preservados(self):
        record = dict(LEGACY_RECORD)
        record["payments"] = [
            {
                "method": "bank_slip",
                "state": "paid",
                "amount": "80.00",
                "reason": "Taxa importada",
            },
            {
                "method": "manual",
                "state": "manual_confirmed",
                "amount": "60.00",
                "reason": "Pagamento manual importado",
            },
        ]
        app = self.import_record(record)
        states = set(
            PaymentInstrument.objects.filter(
                fee_requirement__application=app
            ).values_list("state", flat=True)
        )
        self.assertIn(PaymentInstrument.State.PAID, states)
        self.assertIn(PaymentInstrument.State.REQUIRES_REVIEW, states)
        self.assertEqual(
            PaymentInstrument.objects.filter(
                fee_requirement__application=app
            ).count(),
            2,
        )
        review = PaymentInstrument.objects.get(
            fee_requirement__application=app,
            state=PaymentInstrument.State.REQUIRES_REVIEW,
        )
        self.assertTrue(review.requires_refund)
        self.assertEqual(app.payment_state, ServiceApplication.PaymentState.PAID)

    # TST-IMP-021
    def test_TST_IMP_021_legado_requires_review_preserva_devolucao(self):
        record = dict(LEGACY_RECORD)
        record["payments"] = [
            {
                "method": "bank_slip",
                "state": "requires_review",
                "amount": "80.00",
                "reason": "Boleto em revisão importado",
            }
        ]
        app = self.import_record(record)
        instrument = PaymentInstrument.objects.get(fee_requirement__application=app)
        self.assertEqual(instrument.state, PaymentInstrument.State.REQUIRES_REVIEW)
        self.assertTrue(instrument.requires_refund)
        self.assertTrue(
            app.events.filter(
                event_code="payment.requires_review",
                metadata__instrument_id=instrument.pk,
            ).exists()
        )

    # TST-IMP-007
    def test_import_agrupa_boletos_substituidos_em_uma_taxa(self):
        record = dict(LEGACY_RECORD)
        record["payments"] = [
            {
                "fee_type": "application_fee",
                "method": "bank_slip",
                "state": "canceled",
                "amount": "80.00",
                "reason": "Taxa de Inscrição (Substituído)",
            },
            {
                "fee_type": "application_fee",
                "method": "bank_slip",
                "state": "created",
                "amount": "80.00",
                "reason": "Taxa de Inscrição",
            },
            {
                "fee_type": "project_fee",
                "method": "bank_slip",
                "state": "paid",
                "amount": "200.00",
                "reason": "Taxa de Projeto",
            },
        ]
        app = self.import_record(record)
        application_fees = app.fee_requirements.filter(fee_type="application_fee")
        self.assertEqual(application_fees.count(), 1)
        self.assertEqual(application_fees.get().payment_instruments.count(), 2)
        self.assertEqual(
            app.payment_state, ServiceApplication.PaymentState.PARTIALLY_PAID
        )

    def test_TS_IMP_005_projeto_importado_sem_auditoria_automatica(self):
        app = self.import_record(LEGACY_RECORD)
        self.assertFalse(app.dataset_audit_required)
        self.assertIsNone(app.dataset_audit_state)
        self.assertEqual(DatasetAuditSubmission.objects.filter(application=app).count(), 0)

    # TST-IMP-001
    def test_TST_IMP_001_historico_de_auditoria_e_decisao_final_legada(self):
        approved = dict(LEGACY_RECORD)
        approved["protocol"] = "200000101"
        approved["lifecycle_status"] = (
            ServiceApplication.LifecycleStatus.APPROVED_AS_PROJECT
        )
        approved["triages"] = [
            {
                "legacy_id": 11,
                "scheduled_date": "2025-05-01",
                "scheduled_time": "10:00",
                "meeting_mode": "online",
                "virtual_link": "https://meet.example/aprovado",
                "decision": "approved_as_project",
                "decision_note": "Parecer favorável da triagem.",
                "teacher_feedback": "screening_completed",
                "state": "completed",
                "created_at": "2025-05-01 09:00:00",
                "updated_at": "2025-05-01 11:00:00",
            }
        ]

        rejected = dict(LEGACY_RECORD)
        rejected["protocol"] = "200000102"
        rejected["lifecycle_status"] = ServiceApplication.LifecycleStatus.NOT_APPROVED
        rejected["triages"] = [
            {
                "legacy_id": 12,
                "scheduled_date": "2025-05-02",
                "scheduled_time": "14:00",
                "meeting_mode": "online",
                "virtual_link": "https://meet.example/rejeitado",
                "decision": "not_approved",
                "decision_note": "Parecer desfavorável da triagem.",
                "teacher_feedback": "screening_completed",
                "state": "completed",
                "created_at": "2025-05-02 13:00:00",
                "updated_at": "2025-05-02 15:00:00",
            }
        ]

        report = self.importer.import_records([approved, rejected])
        self.assertEqual(report.errors, [])

        approved_app = ServiceApplication.all_objects.get(protocol="200000101")
        self.assertEqual(approved_app.lifecycle_status, "approved_as_project")
        self.assertEqual(approved_app.final_decision, "approved_as_project")
        self.assertEqual(
            approved_app.final_decision_note, "Parecer favorável da triagem."
        )
        self.assertIsNotNone(approved_app.final_decision_recorded_at)
        self.assertEqual(approved_app.dataset_audit_state, "approved")
        self.assertTrue(approved_app.dataset_audit_required)
        self.assertEqual(
            approved_app.project_screening.decision, "approved_as_project"
        )
        review_event = approved_app.events.get(
            event_code="legacy.audit_review"
        )
        assert review_event.metadata is not None
        self.assertEqual(
            review_event.metadata["decision"], "approved_as_project"
        )
        self.assertEqual(
            review_event.metadata["note"], "Parecer favorável da triagem."
        )
        decision_event = approved_app.events.get(
            event_code="legacy.final_decision"
        )
        assert decision_event.metadata is not None
        self.assertEqual(
            decision_event.metadata["final_decision"], "approved_as_project"
        )

        rejected_app = ServiceApplication.all_objects.get(protocol="200000102")
        self.assertEqual(rejected_app.final_decision, "not_approved")
        self.assertEqual(
            rejected_app.final_decision_note, "Parecer desfavorável da triagem."
        )
        self.assertEqual(rejected_app.dataset_audit_state, "rejected")
        self.assertTrue(
            rejected_app.events.filter(
                event_code="legacy.final_decision",
                metadata__final_decision="not_approved",
            ).exists()
        )
        self.assertEqual(DatasetAuditSubmission.objects.count(), 0)

    # TST-IMP-103
    def test_TST_IMP_103_falha_apos_gravar_anexo_e_primeiro_registro_invalido(self):
        media_root = tempfile.mkdtemp(prefix="cea-import-103-")
        self.addCleanup(shutil.rmtree, media_root, True)

        invalid = dict(LEGACY_RECORD)
        invalid["protocol"] = "200000201"
        invalid["lifecycle_status"] = "status_inexistente"

        valid_after = dict(LEGACY_RECORD)
        valid_after["protocol"] = "200000203"

        with tempfile.TemporaryDirectory() as storage_root, override_settings(
            MEDIA_ROOT=media_root
        ):
            with open(os.path.join(storage_root, "anexo.pdf"), "wb") as handle:
                handle.write(b"%PDF-1.4 falha simulada")

            failing = dict(LEGACY_RECORD)
            failing["protocol"] = "200000202"
            failing["attachments"] = [
                {
                    "legacy_path": "anexo.pdf",
                    "original_filename": "anexo.pdf",
                }
            ]

            original_save = default_storage.save

            def _save_then_fail(name, content, *args, **kwargs):
                if name == storage_journal.JOURNAL_KEY:
                    return original_save(name, content, *args, **kwargs)
                original_save(name, content, *args, **kwargs)
                raise RuntimeError("falha simulada após gravar anexo")

            with mock.patch.object(
                default_storage, "save", side_effect=_save_then_fail
            ):
                report = LegacyImporter(
                    attachments_root=storage_root
                ).import_records([invalid, failing, valid_after])

            self.assertEqual(report.created_count, 1)
            self.assertEqual(
                list(
                    ServiceApplication.all_objects.values_list(
                        "protocol", flat=True
                    )
                ),
                ["200000203"],
            )
            self.assertFalse(FileAsset.objects.exists())
            self.assertEqual(storage_journal.list_entries(), [])
            self.assertEqual(list(Path(media_root).rglob("anexo.pdf")), [])
            errors = "\n".join(report.errors)
            self.assertIn("status_inexistente", errors)
            self.assertIn("falha simulada", errors)

    def test_TS_IMP_006_transferencia_preserva_ausencia_de_dono(self):
        app = self.import_record(LEGACY_RECORD)
        app.term = self.term
        app.save(update_fields=["term", "updated_at"])
        app.refresh_from_db()
        self.assertIsNone(app.owner_id)
        self.assertFalse(app.dataset_audit_required)

    def test_TS_IMP_007_protocolos_duplicados_detectados(self):
        self.import_record(LEGACY_RECORD)
        report = self.importer.import_records([LEGACY_RECORD])
        self.assertEqual(report.created, [])
        self.assertTrue(any("duplicado" in error for error in report.errors))

    def test_TS_IMP_008_arquivos_ausentes_relatados(self):
        with tempfile.TemporaryDirectory() as root:
            importer = LegacyImporter(attachments_root=root)
            record = dict(LEGACY_RECORD)
            record["attachments"] = [{"legacy_path": "nao_existe.pdf"}]
            report = importer.import_records([record])
            self.assertTrue(report.created)
            self.assertIn("nao_existe.pdf", report.missing_files)

    @override_settings(MEDIA_ROOT=tempfile.mkdtemp(prefix="cea-import-traversal-"))
    def test_TS_IMP_011_anexo_com_path_traversal_e_rejeitado(self):
        with tempfile.TemporaryDirectory() as root:
            importer = LegacyImporter(attachments_root=root)
            record = dict(LEGACY_RECORD)
            record["attachments"] = [{"legacy_path": "../../etc/passwd"}]
            report = importer.import_records([record])
            self.assertTrue(
                any("fora de attachments_root" in error for error in report.errors)
            )
            self.assertEqual(FileAsset.objects.count(), 0)

    def test_TS_IMP_013_pagamentos_de_inscricoes_distintas_nao_colidem(self):
        first = dict(LEGACY_RECORD)
        first["payments"] = [
            {
                "method": "bank_slip",
                "state": "paid",
                "amount": "80.00",
                "reason": "Taxa importada",
            }
        ]
        second = dict(LEGACY_RECORD)
        second["protocol"] = "200000013"
        second["contact_email"] = "segunda@example.com"
        second["legacy_contact_email"] = "segunda@example.com"
        second["tax_id"] = "66666666666"
        second["legacy_contact_tax_id"] = "66666666666"
        second["payments"] = [
            {
                "method": "bank_slip",
                "state": "paid",
                "amount": "80.00",
                "reason": "Taxa importada",
            }
        ]
        report = LegacyImporter().import_records([first, second])
        self.assertEqual(report.errors, [])

        app_1, app_2 = report.created
        instruments_1 = PaymentInstrument.objects.filter(
            fee_requirement__application=app_1
        )
        instruments_2 = PaymentInstrument.objects.filter(
            fee_requirement__application=app_2
        )
        self.assertEqual(instruments_1.count(), 1)
        self.assertEqual(instruments_2.count(), 1)
        self.assertNotEqual(instruments_1.get().pk, instruments_2.get().pk)

    # TST-IMP-008
    def test_management_command_importa_dados_de_exemplo(self):
        call_command("import_legacy_data")
        self.assertEqual(
            ServiceApplication.objects.filter(
                origin=ServiceApplication.Origin.IMPORTED
            ).count(),
            2,
        )


class LegacyClaimScenarioTests(TestCase):
    def setUp(self) -> None:
        self.candidate = User.objects.create_user(
            username="candidate1",
            email="carla@example.com",
            password="pass",
            role=User.Role.CANDIDATE,
        )
        self.secretariat = User.objects.create_user(
            username="secretaria1",
            email="secretaria@example.com",
            password="pass",
            role=User.Role.SECRETARIAT,
        )
        self.term = AcademicTerm.objects.create(year=2025, period="first")
        self.service = LegacyClaimService()
        cache.clear()
        report = LegacyImporter().import_records([LEGACY_RECORD])
        self.application = report.created[0]

    @EAGER_EMAIL
    def test_TS_CLAIM_001_solicitacao_cria_claim(self):
        claim, _token = self.service.request_claim(
            user=self.candidate,
            protocol=self.application.protocol,
            contact_email_or_tax_id="carla@example.com",
        )
        self.assertIsNotNone(claim.pk)
        self.assertIn(
            claim.status,
            {LegacyOwnershipClaim.Status.PENDING, LegacyOwnershipClaim.Status.CODE_SENT},
        )

    @EAGER_EMAIL
    def test_TS_CLAIM_001b_protocolo_e_documento_com_mascara_funcionam(self):
        claim, _token = self.service.request_claim(
            user=self.candidate,
            protocol="200.000.001",
            contact_email_or_tax_id="333.333.333-33",
        )
        self.assertIsNotNone(claim.pk)
        self.assertEqual(claim.application_id, self.application.pk)

    @EAGER_EMAIL
    def test_TS_CLAIM_001c_email_do_cadastro_atual_nao_localiza_e_vai_para_manual(self):
        self.application.legacy_contact_email = None
        self.application.legacy_contact_tax_id = None
        self.application.legacy_contact_email_norm = None
        self.application.legacy_tax_id_norm = None
        self.application.save(
            update_fields=[
                "legacy_contact_email",
                "legacy_contact_tax_id",
                "legacy_contact_email_norm",
                "legacy_tax_id_norm",
                "updated_at",
            ]
        )
        with self.assertRaises(LegacyClaimError):
            self.service.request_claim(
                user=self.candidate,
                protocol=self.application.protocol,
                contact_email_or_tax_id="carla@example.com",
            )
        self.application.refresh_from_db()
        self.assertIsNone(self.application.owner_id)

        linked = self.service.link_owner_manually(
            application=self.application,
            actor=self.secretariat,
            identifier=self.candidate.email,
            justification="Candidato perdeu acesso ao e-mail legado.",
        )
        self.assertEqual(linked.owner, self.candidate)
        self.assertTrue(
            ApplicationEvent.objects.filter(
                application=self.application, event_code="claim.manually_linked"
            ).exists()
        )

    def test_TS_CLAIM_001d_inscricao_do_portal_recebe_mensagem_clara(self):
        portal = ServiceApplication.all_objects.create(
            term=self.term,
            owner=self.candidate,
            protocol="999999999",
            modality=ServiceApplication.Modality.CONSULTATION,
            origin=ServiceApplication.Origin.CREATED_PORTAL,
            researcher_name="Carla Portal",
            contact_email="portal@example.com",
        )
        with self.assertRaisesMessage(LegacyClaimError, "criada no novo portal"):
            self.service.request_claim(
                user=self.candidate,
                protocol=portal.protocol,
                contact_email_or_tax_id="portal@example.com",
            )

    @EAGER_EMAIL
    def test_TS_CLAIM_002_codigo_enviado_como_hash_com_expiracao(self):
        claim, token = self.service.request_claim(
            user=self.candidate,
            protocol=self.application.protocol,
            contact_email_or_tax_id="carla@example.com",
        )
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn(token, mail.outbox[0].body)
        self.assertEqual(mail.outbox[0].to, ["carla@example.com"])
        self.assertIsNotNone(claim.verification_token_hash)
        self.assertNotEqual(claim.verification_token_hash, token)
        self.assertIsNotNone(claim.code_expires_at)

    @EAGER_EMAIL
    def test_TS_CLAIM_003_codigo_correto_vincula_inscricao(self):
        claim, token = self.service.request_claim(
            user=self.candidate,
            protocol=self.application.protocol,
            contact_email_or_tax_id="carla@example.com",
        )
        verified = self.service.confirm_claim(
            user=self.candidate, claim_id=claim.pk, code=token
        )
        self.application.refresh_from_db()
        self.assertEqual(verified.status, LegacyOwnershipClaim.Status.VERIFIED)
        self.assertEqual(self.application.owner, self.candidate)
        self.assertIsNotNone(verified.verified_at)
        self.assertTrue(
            ApplicationEvent.objects.filter(
                application=self.application, event_code="claim.verified"
            ).exists()
        )

    @EAGER_EMAIL
    def test_TS_CLAIM_004_codigo_incorreto_nao_vincula_e_limita(self):
        claim, _token = self.service.request_claim(
            user=self.candidate,
            protocol=self.application.protocol,
            contact_email_or_tax_id="carla@example.com",
        )
        for _ in range(5):
            with self.assertRaises(LegacyClaimError):
                self.service.confirm_claim(
                    user=self.candidate, claim_id=claim.pk, code="000000"
                )
        claim.refresh_from_db()
        self.application.refresh_from_db()
        self.assertEqual(claim.status, LegacyOwnershipClaim.Status.REJECTED)
        self.assertIsNone(self.application.owner_id)

    @EAGER_EMAIL
    def test_TS_CLAIM_005_codigo_expirado_rejeitado(self):
        claim, token = self.service.request_claim(
            user=self.candidate,
            protocol=self.application.protocol,
            contact_email_or_tax_id="carla@example.com",
        )
        claim.code_expires_at = timezone.now() - timedelta(minutes=1)
        claim.save(update_fields=["code_expires_at", "updated_at"])
        with self.assertRaises(LegacyClaimError):
            self.service.confirm_claim(
                user=self.candidate, claim_id=claim.pk, code=token
            )
        self.application.refresh_from_db()
        self.assertIsNone(self.application.owner_id)

    @EAGER_EMAIL
    def test_TS_CLAIM_006_sem_vinculacao_automatica_silenciosa(self):
        # E-mail da conta é idêntico ao e-mail legado; mesmo assim, sem confirmação
        # a inscrição não é vinculada.
        claim, _token = self.service.request_claim(
            user=self.candidate,
            protocol=self.application.protocol,
            contact_email_or_tax_id="carla@example.com",
        )
        self.application.refresh_from_db()
        self.assertIsNone(self.application.owner_id)
        self.assertIn(
            claim.status,
            {LegacyOwnershipClaim.Status.PENDING, LegacyOwnershipClaim.Status.CODE_SENT},
        )

    @EAGER_EMAIL
    def test_TS_CLAIM_007_aprovacao_manual_pela_secretaria(self):
        claim, _token = self.service.request_claim(
            user=self.candidate,
            protocol=self.application.protocol,
            contact_email_or_tax_id="carla@example.com",
        )
        approved = self.service.manually_approve_claim(
            claim=claim,
            secretariat_user=self.secretariat,
            note="Documento validado pela secretaria.",
        )
        self.application.refresh_from_db()
        self.assertEqual(approved.status, LegacyOwnershipClaim.Status.MANUALLY_APPROVED)
        self.assertEqual(approved.reviewed_by, self.secretariat)
        self.assertEqual(approved.review_note, "Documento validado pela secretaria.")
        self.assertEqual(self.application.owner, self.candidate)

    @EAGER_EMAIL
    def test_TS_CLAIM_008_inscricao_resgatada_pode_entrar_em_auditoria(self):
        claim, token = self.service.request_claim(
            user=self.candidate,
            protocol=self.application.protocol,
            contact_email_or_tax_id="carla@example.com",
        )
        self.service.confirm_claim(
            user=self.candidate, claim_id=claim.pk, code=token
        )
        self.application.refresh_from_db()
        self.application.lifecycle_status = (
            ServiceApplication.LifecycleStatus.AWAITING_AUDIT_SELECTION
        )
        self.application.dataset_audit_required = True
        self.application.save(
            update_fields=[
                "lifecycle_status",
                "dataset_audit_required",
                "updated_at",
            ]
        )
        DatasetAuditService().select_for_audit(
            applications=[self.application], selected_by=self.secretariat
        )
        self.application.refresh_from_db()
        self.assertTrue(self.application.dataset_audit_required)
        self.assertEqual(
            self.application.dataset_audit_state,
            ServiceApplication.DatasetAuditState.AWAITING_SUBMISSION,
        )

    @EAGER_EMAIL
    def test_TS_CLAIM_009_protocolo_de_uma_inscricao_com_email_de_outra_nao_localiza(self):
        other = dict(LEGACY_RECORD)
        other["protocol"] = "200000002"
        other["contact_email"] = "outra@example.com"
        other["legacy_contact_email"] = "outra@example.com"
        other["tax_id"] = "44444444444"
        other["legacy_contact_tax_id"] = "44444444444"
        report = LegacyImporter().import_records([other])
        self.assertEqual(report.errors, [])

        with self.assertRaises(LegacyClaimError):
            self.service.request_claim(
                user=self.candidate,
                protocol=self.application.protocol,
                contact_email_or_tax_id="outra@example.com",
                ip="198.51.100.10",
            )
        self.assertEqual(LegacyOwnershipClaim.objects.count(), 0)
        self.assertEqual(len(mail.outbox), 0)
        self.assertEqual(NotificationDispatch.objects.count(), 0)

    @EAGER_EMAIL
    def test_TS_CLAIM_010_contador_global_nao_reinicia_ao_pedir_novo_codigo(self):
        ip = "198.51.100.20"
        claim_1, _token_1 = self.service.request_claim(
            user=self.candidate,
            protocol=self.application.protocol,
            contact_email_or_tax_id="carla@example.com",
            ip=ip,
        )
        for _ in range(4):
            with self.assertRaises(LegacyClaimError):
                self.service.confirm_claim(
                    user=self.candidate,
                    claim_id=claim_1.pk,
                    code="000000",
                    ip=ip,
                )

        claim_2, _token_2 = self.service.request_claim(
            user=self.candidate,
            protocol=self.application.protocol,
            contact_email_or_tax_id="carla@example.com",
            ip=ip,
        )
        with self.assertRaisesMessage(LegacyClaimError, "Limite de tentativas"):
            self.service.confirm_claim(
                user=self.candidate,
                claim_id=claim_2.pk,
                code="000000",
                ip=ip,
            )

        claim_2.refresh_from_db()
        self.application.refresh_from_db()
        self.assertEqual(claim_2.status, LegacyOwnershipClaim.Status.REJECTED)
        self.assertIsNone(self.application.owner_id)

    @EAGER_EMAIL
    def test_TS_CLAIM_012_aprovacao_manual_exige_review_note(self):
        claim, _token = self.service.request_claim(
            user=self.candidate,
            protocol=self.application.protocol,
            contact_email_or_tax_id="carla@example.com",
        )
        with self.assertRaisesMessage(LegacyClaimError, "justificativa"):
            self.service.manually_approve_claim(
                claim=claim,
                secretariat_user=self.secretariat,
                note="   ",
            )
        self.application.refresh_from_db()
        claim.refresh_from_db()
        self.assertIsNone(self.application.owner_id)
        self.assertEqual(claim.status, LegacyOwnershipClaim.Status.CODE_SENT)

    @EAGER_EMAIL
    def test_TS_CLAIM_014_vinculacao_manual_por_numero_usp_exige_justificativa(self):
        self.candidate.codpes = 12345678
        self.candidate.save(update_fields=["codpes", "updated_at"])
        with self.assertRaisesMessage(LegacyClaimError, "justificativa"):
            self.service.link_owner_manually(
                application=self.application,
                actor=self.secretariat,
                identifier="12345678",
                justification="",
            )
        linked = self.service.link_owner_manually(
            application=self.application,
            actor=self.secretariat,
            identifier="12345678",
            justification="Atendimento presencial com documento.",
        )
        self.assertEqual(linked.owner, self.candidate)

    @EAGER_EMAIL
    def test_TS_CLAIM_015_auto_vinculacao_bloqueia_conflito_de_interesse(self):
        from django.core.exceptions import PermissionDenied

        with self.assertRaises(PermissionDenied):
            self.service.link_owner_manually(
                application=self.application,
                actor=self.secretariat,
                identifier=self.secretariat.email,
                justification="Tentativa de auto-vinculação.",
            )
        self.application.refresh_from_db()
        self.assertIsNone(self.application.owner_id)

    @EAGER_EMAIL
    def test_TST_IMP_009_CLAIM_GAP_001_novo_pedido_de_resgate_invalida_tokens_anteriores(self):
        """Novo pedido não acumula códigos válidos: o anterior é invalidado."""
        claim_1, token_1 = self.service.request_claim(
            user=self.candidate,
            protocol=self.application.protocol,
            contact_email_or_tax_id="carla@example.com",
        )
        claim_2, token_2 = self.service.request_claim(
            user=self.candidate,
            protocol=self.application.protocol,
            contact_email_or_tax_id="carla@example.com",
        )

        claim_1.refresh_from_db()
        self.assertEqual(claim_1.status, LegacyOwnershipClaim.Status.REJECTED)
        self.assertIsNone(claim_1.verification_token_hash)
        self.assertIsNone(claim_1.code_expires_at)

        claim_2.refresh_from_db()
        self.assertIn(
            claim_2.status,
            {LegacyOwnershipClaim.Status.PENDING, LegacyOwnershipClaim.Status.CODE_SENT},
        )

        # Usar o token antigo deve falhar.
        with self.assertRaises(LegacyClaimError):
            self.service.confirm_claim(
                user=self.candidate, claim_id=claim_1.pk, code=token_1
            )
        self.application.refresh_from_db()
        self.assertIsNone(self.application.owner_id)

        # O token novo continua válido.
        self.service.confirm_claim(
            user=self.candidate, claim_id=claim_2.pk, code=token_2
        )
        self.application.refresh_from_db()
        self.assertEqual(self.application.owner, self.candidate)


@EAGER_EMAIL
class LegacyClaimViewTests(TestCase):
    """Testes das telas de resgate e gestão de resgates (apps/imports/views.py)."""

    def setUp(self) -> None:
        self.candidate = User.objects.create_user(
            username="candidate_view",
            email="carla@example.com",
            password="pass",
            role=User.Role.CANDIDATE,
        )
        self.secretariat = User.objects.create_user(
            username="secretaria_view",
            email="secretaria@example.com",
            password="pass",
            role=User.Role.SECRETARIAT,
        )
        self.term = AcademicTerm.objects.create(year=2025, period="first")
        self.service = LegacyClaimService()
        cache.clear()
        report = LegacyImporter().import_records([LEGACY_RECORD])
        self.application = report.created[0]

    # /vincular-inscricao/
    # TST-IMP-010
    def test_view_claim_request_get(self) -> None:
        self.client.force_login(self.candidate)
        response = self.client.get(reverse("imports:claim_request"))
        self.assertEqual(response.status_code, 200)

    # TST-IMP-011
    def test_view_claim_request_post_cria_claim_e_redireciona(self) -> None:
        self.client.force_login(self.candidate)
        response = self.client.post(
            reverse("imports:claim_request"),
            {"protocol": self.application.protocol, "contact_email_or_tax_id": "carla@example.com"},
        )
        self.assertRedirects(response, reverse("imports:claim_confirm"))
        claim = LegacyOwnershipClaim.objects.get(application=self.application)
        self.assertIsNotNone(claim.pk)
        self.assertEqual(len(mail.outbox), 1)

    # TST-IMP-012
    def test_view_claim_request_post_aceita_protocolo_com_mascara(self) -> None:
        self.client.force_login(self.candidate)
        masked = f"{self.application.protocol[:3]}.{self.application.protocol[3:6]}.{self.application.protocol[6:]}"
        response = self.client.post(
            reverse("imports:claim_request"),
            {"protocol": masked, "contact_email_or_tax_id": "333.333.333-33"},
        )
        self.assertRedirects(response, reverse("imports:claim_confirm"))
        claim = LegacyOwnershipClaim.objects.get(application=self.application)
        self.assertEqual(claim.protocol, self.application.protocol)

    # /vincular-inscricao/confirmar/
    # TST-IMP-013
    def test_view_claim_confirm_get_sem_sessao_redireciona(self) -> None:
        self.client.force_login(self.candidate)
        response = self.client.get(reverse("imports:claim_confirm"))
        self.assertRedirects(response, reverse("imports:claim_request"))

    # TST-IMP-014
    def test_view_claim_confirm_post_codigo_correto_vincula(self) -> None:
        self.client.force_login(self.candidate)
        claim, token = self.service.request_claim(
            user=self.candidate,
            protocol=self.application.protocol,
            contact_email_or_tax_id="carla@example.com",
        )
        session = self.client.session
        session["pending_claim_id"] = claim.pk
        session.save()
        response = self.client.post(
            reverse("imports:claim_confirm"),
            {"code": token},
        )
        self.assertEqual(response.status_code, 302)
        self.application.refresh_from_db()
        self.assertEqual(self.application.owner, self.candidate)
        claim.refresh_from_db()
        self.assertEqual(claim.status, LegacyOwnershipClaim.Status.VERIFIED)

    # TST-IMP-015
    def test_view_claim_confirm_post_codigo_incorreto(self) -> None:
        self.client.force_login(self.candidate)
        claim, _token = self.service.request_claim(
            user=self.candidate,
            protocol=self.application.protocol,
            contact_email_or_tax_id="carla@example.com",
        )
        session = self.client.session
        session["pending_claim_id"] = claim.pk
        session.save()
        response = self.client.post(
            reverse("imports:claim_confirm"),
            {"code": "000000"},
        )
        self.assertEqual(response.status_code, 400)
        self.application.refresh_from_db()
        self.assertIsNone(self.application.owner_id)

    # /gestao/resgates/
    # TST-IMP-016
    def test_view_claim_queue_exibe_solicitacoes(self) -> None:
        self.client.force_login(self.secretariat)
        claim, _token = self.service.request_claim(
            user=self.candidate,
            protocol=self.application.protocol,
            contact_email_or_tax_id="carla@example.com",
        )
        response = self.client.get(reverse("imports:claim_queue"))
        self.assertEqual(response.status_code, 200)
        assert claim.protocol is not None
        self.assertContains(response, claim.protocol)

    # TST-IMP-017
    def test_view_claim_queue_requer_secretaria(self) -> None:
        self.client.force_login(self.candidate)
        response = self.client.get(reverse("imports:claim_queue"))
        self.assertEqual(response.status_code, 403)

    # /gestao/resgates/<id>/aprovar/
    # TST-IMP-018
    def test_view_claim_approve_manual(self) -> None:
        self.client.force_login(self.secretariat)
        claim, _token = self.service.request_claim(
            user=self.candidate,
            protocol=self.application.protocol,
            contact_email_or_tax_id="carla@example.com",
        )
        response = self.client.post(
            reverse("imports:claim_approve", args=[claim.pk]),
            {"review_note": "Documento validado."},
        )
        self.assertRedirects(response, reverse("imports:claim_queue"))
        claim.refresh_from_db()
        self.application.refresh_from_db()
        self.assertEqual(claim.status, LegacyOwnershipClaim.Status.MANUALLY_APPROVED)
        self.assertEqual(self.application.owner, self.candidate)

    # TST-IMP-020
    def test_view_claim_request_exige_protocolo_de_nove_digitos(self) -> None:
        self.client.force_login(self.candidate)
        response = self.client.post(
            reverse("imports:claim_request"),
            {"protocol": "", "contact_email_or_tax_id": "carla@example.com"},
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(LegacyOwnershipClaim.objects.count(), 0)

    # TST-IMP-019
    def test_view_claim_queue_exibe_somente_pendentes(self) -> None:
        self.client.force_login(self.secretariat)
        pending, _token = self.service.request_claim(
            user=self.candidate,
            protocol=self.application.protocol,
            contact_email_or_tax_id="carla@example.com",
        )
        LegacyOwnershipClaim.objects.create(
            user=self.candidate,
            application=self.application,
            protocol=self.application.protocol,
            status=LegacyOwnershipClaim.Status.REJECTED,
        )
        response = self.client.get(reverse("imports:claim_queue"))
        assert response.context is not None
        statuses = {claim.status for claim in response.context["claims"]}
        self.assertEqual(statuses, {LegacyOwnershipClaim.Status.CODE_SENT})
        self.assertIn(pending, list(response.context["claims"]))

    # TS-CLAIM-012b
    def test_TS_CLAIM_012b_aprovacao_sem_review_note_rejeitada(self) -> None:
        self.client.force_login(self.secretariat)
        claim, _token = self.service.request_claim(
            user=self.candidate,
            protocol=self.application.protocol,
            contact_email_or_tax_id="carla@example.com",
        )
        response = self.client.post(
            reverse("imports:claim_approve", args=[claim.pk]),
            {"review_note": ""},
        )
        self.assertEqual(response.status_code, 400)
        claim.refresh_from_db()
        self.application.refresh_from_db()
        self.assertEqual(claim.status, LegacyOwnershipClaim.Status.CODE_SENT)
        self.assertIsNone(self.application.owner_id)

    # TS-CLAIM-013
    def test_TS_CLAIM_013_rejeicao_manual_com_motivo(self) -> None:
        self.client.force_login(self.secretariat)
        claim, _token = self.service.request_claim(
            user=self.candidate,
            protocol=self.application.protocol,
            contact_email_or_tax_id="carla@example.com",
        )
        response = self.client.post(
            reverse("imports:claim_reject", args=[claim.pk]),
            {"reason": "Documento não confere."},
        )
        self.assertRedirects(response, reverse("imports:claim_queue"))
        claim.refresh_from_db()
        self.assertEqual(claim.status, LegacyOwnershipClaim.Status.REJECTED)
        self.assertEqual(claim.review_note, "Documento não confere.")
        self.assertTrue(
            ApplicationEvent.objects.filter(
                application=self.application, event_code="claim.rejected"
            ).exists()
        )

    # TS-CLAIM-014b
    def test_TS_CLAIM_014b_vinculacao_manual_na_ficha(self) -> None:
        self.client.force_login(self.secretariat)
        response = self.client.post(
            reverse("imports:link_owner", args=[self.application.protocol]),
            {
                "identifier": self.candidate.email,
                "justification": "Atendimento mediado com documento.",
            },
        )
        self.assertRedirects(
            response,
            reverse("applications:detail", args=[self.application.protocol]),
        )
        self.application.refresh_from_db()
        self.assertEqual(self.application.owner, self.candidate)

    # TS-CLAIM-015b
    def test_TS_CLAIM_015b_auto_vinculacao_retorna_403(self) -> None:
        self.client.force_login(self.secretariat)
        response = self.client.post(
            reverse("imports:link_owner", args=[self.application.protocol]),
            {
                "identifier": self.secretariat.email,
                "justification": "Tentativa indevida.",
            },
        )
        self.assertEqual(response.status_code, 403)
        self.application.refresh_from_db()
        self.assertIsNone(self.application.owner_id)


class LegacyClaimConcurrencyTests(TransactionTestCase):
    """Garante vinculação única sob duas confirmações simultâneas (RN-037)."""

    reset_sequences = True

    def setUp(self) -> None:
        cache.clear()
        self.term = AcademicTerm.objects.create(year=2025, period="first")
        self.candidate = User.objects.create_user(
            username="candidate_concurrent",
            email="concurrent@example.com",
            password="pass",
            role=User.Role.CANDIDATE,
        )
        record = dict(LEGACY_RECORD)
        record["protocol"] = "200000099"
        record["contact_email"] = "concurrent@example.com"
        record["legacy_contact_email"] = "concurrent@example.com"
        record["tax_id"] = "55555555555"
        record["legacy_contact_tax_id"] = "55555555555"
        self.application = LegacyImporter().import_records([record]).created[0]

    @override_settings(
        EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
        CELERY_TASK_ALWAYS_EAGER=True,
    )
    def test_TS_CLAIM_011_duas_confirmacoes_simultaneas_vinculam_uma_vez(self) -> None:
        service = LegacyClaimService()
        claim, token = service.request_claim(
            user=self.candidate,
            protocol=self.application.protocol,
            contact_email_or_tax_id="concurrent@example.com",
            ip="198.51.100.30",
        )
        barrier = threading.Barrier(2)
        results: list[str] = []

        def _confirm() -> None:
            close_old_connections()
            try:
                barrier.wait(timeout=10)
                LegacyClaimService().confirm_claim(
                    user=self.candidate,
                    claim_id=claim.pk,
                    code=token,
                    ip="198.51.100.30",
                )
                results.append("ok")
            except LegacyClaimError:
                results.append("erro")
            finally:
                close_old_connections()

        threads = [threading.Thread(target=_confirm) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)

        self.application.refresh_from_db()
        claim.refresh_from_db()
        self.assertEqual(results.count("ok"), 1)
        self.assertEqual(results.count("erro"), 1)
        self.assertEqual(self.application.owner, self.candidate)
        self.assertEqual(claim.status, LegacyOwnershipClaim.Status.VERIFIED)
