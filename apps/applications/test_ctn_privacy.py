"""CTN-018: retenção contábil separada da PII pseudonimizada (RGN-015)."""

from __future__ import annotations

import base64
import hashlib
import json
import shutil
import tempfile
from datetime import date, time, timedelta
from decimal import Decimal
from io import StringIO
from unittest import mock

from core import settings as core_settings
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from applications.dsar import (
    DataSubjectRequestError,
    DataSubjectRequestService,
)
from applications.models import (
    ApplicationEvent,
    DataSubjectRequest,
    PseudonymAccessLog,
    RetentionExecutionLog,
    ServiceApplication,
    SubjectPseudonym,
)
from applications.privacy import (
    PrivacyError,
    PseudonymizationKeyError,
    SubjectAnonymizationService,
)
from applications.services import ApplicationSubmissionService
from applications.tasks import apply_retention_policy_task
from audits.models import (
    DatasetAuditResolution,
    DatasetAuditReview,
    DatasetAuditSubmission,
)
from files.models import FileAsset
from files.services import (
    PSEUDONYM_CUSTODY_PREFIX,
    PSEUDONYM_FINAL_PREFIX,
    PSEUDONYM_TEMP_PREFIX,
    cleanup_pseudonymization_residues,
    create_file_asset_from_bytes,
    iter_storage_keys,
    read_pseudonymized_custody,
)
from imports.models import LegacyOwnershipClaim
from meetings.models import ConsultationMeeting, ProjectScreening
from notifications.models import NotificationDispatch, NotificationTemplate
from payments.models import (
    FeeRequirement,
    FeeWaiver,
    ManualPaymentConfirmation,
    PaymentInstrument,
    RefundRequest,
)
from payments.services import FeeCalculationService
from pix.models import PixPaymentInstrument, PixWebhookEvent
from terms.models import AcademicTerm
from users.models import IdentityProviderLink, User

ORIGINAL_NAME = "Maria Original da Silva"
ORIGINAL_EMAIL = "maria.original@example.com"
ORIGINAL_CPF = "987.654.321-00"
ORIGINAL_PHONE = "(11) 91234-5678"
DEV_KEY = base64.b64encode(b"a" * 32).decode()
V2_KEY = base64.b64encode(b"b" * 32).decode()


class PseudonymizationTests(TestCase):
    def setUp(self) -> None:
        self.media_root = tempfile.mkdtemp()
        self._media_override = override_settings(MEDIA_ROOT=self.media_root)
        self._media_override.enable()
        self.term = AcademicTerm.objects.create(year=2026, period="first")
        self.owner = User.objects.create_user(
            username="maria-original",
            email=ORIGINAL_EMAIL,
            password="pass",
            role=User.Role.CANDIDATE,
            full_name=ORIGINAL_NAME,
            tax_id=ORIGINAL_CPF,
        )
        self.secretariat = User.objects.create_user(
            username="sec-prv",
            email="sec-prv@example.com",
            password="pass",
            role=User.Role.SECRETARIAT,
        )
        self.admin = User.objects.create_user(
            username="admin-prv",
            email="admin-prv@example.com",
            password="pass",
            role=User.Role.ADMINISTRATOR,
        )

    def tearDown(self) -> None:
        self._media_override.disable()
        shutil.rmtree(self.media_root, ignore_errors=True)

    def _closed_application(
        self, owner: User | None = None
    ) -> ServiceApplication:
        owner = owner or self.owner
        application = ApplicationSubmissionService().create_application(
            term=self.term,
            owner=owner,
            modality="project",
            researcher_name=ORIGINAL_NAME,
            contact_email=ORIGINAL_EMAIL,
            contact_phone=ORIGINAL_PHONE,
            tax_id=ORIGINAL_CPF,
            institution_name="IME-USP",
            course_name="Estatística",
            mentor_name="Orientador Original",
            project_title="Projeto confidencial de Maria",
            context_summary=f"Contato {ORIGINAL_EMAIL} / {ORIGINAL_CPF}",
            refund_account_holder_name=ORIGINAL_NAME,
            refund_account_holder_tax_id=ORIGINAL_CPF,
            refund_bank_name="Banco Original",
            refund_branch_number="0001",
            refund_bank_account_number="12345-6",
            refund_bank_account_type="checking",
        )
        FeeCalculationService().create_project_fee(application)
        self._pay(application)
        application.lifecycle_status = (
            ServiceApplication.LifecycleStatus.APPROVED_AS_PROJECT
        )
        application.final_decision_note = f"Parecer com CPF {ORIGINAL_CPF}"
        application.save(
            update_fields=["lifecycle_status", "final_decision_note", "updated_at"]
        )
        return application

    def _pay(self, application: ServiceApplication) -> list[PaymentInstrument]:
        instruments: list[PaymentInstrument] = []
        for fee in application.fee_requirements.all():
            instruments.append(
                PaymentInstrument.objects.create(
                    fee_requirement=fee,
                    method=PaymentInstrument.Method.PIX,
                    state=PaymentInstrument.State.PAID,
                    amount=fee.amount,
                )
            )
        application.payment_state = ServiceApplication.PaymentState.PAID
        application.save(update_fields=["payment_state", "updated_at"])
        return instruments

    def _seed_inventory(
        self, application: ServiceApplication
    ) -> dict[str, object]:
        fee = application.fee_requirements.first()
        assert fee is not None
        instrument = fee.payment_instruments.filter(
            state=PaymentInstrument.State.PAID
        ).first()
        assert instrument is not None

        IdentityProviderLink.objects.create(
            user=self.owner,
            provider=IdentityProviderLink.Provider.LOCAL,
            external_id="idp-maria",
            external_email=ORIGINAL_EMAIL,
        )
        LegacyOwnershipClaim.objects.create(
            user=self.owner,
            application=application,
            protocol=application.protocol,
            contact_email=ORIGINAL_EMAIL,
            contact_tax_id=ORIGINAL_CPF,
            review_note=f"Conferido com {ORIGINAL_NAME}",
            status=LegacyOwnershipClaim.Status.VERIFIED,
        )
        ApplicationEvent.objects.create(
            application=application,
            event_code="seed.pii",
            description=f"Contato {ORIGINAL_EMAIL}",
            metadata={"email": ORIGINAL_EMAIL, "tax_id": ORIGINAL_CPF},
        )

        submission = DatasetAuditSubmission.objects.create(
            application=application,
            submitted_by=self.owner,
            submission_channel=DatasetAuditSubmission.Channel.EXTERNAL_LINK,
            external_url=f"https://drive.example.com/{ORIGINAL_EMAIL}",
            external_link_declaration=True,
            note=f"Nota de {ORIGINAL_NAME}",
            state=DatasetAuditSubmission.State.SUBMITTED,
        )
        DatasetAuditReview.objects.create(
            submission=submission,
            reviewer=self.owner,
            outcome=DatasetAuditReview.Outcome.APPROVED,
            note=f"Revisão de {ORIGINAL_EMAIL}",
            revision_number=1,
            is_current=True,
            current_unique_lock=submission.pk,
            reviewed_at=timezone.now(),
        )
        DatasetAuditResolution.objects.create(
            submission=submission,
            application=application,
            decided_by=self.owner,
            resolution=DatasetAuditResolution.Resolution.REJECT_APPLICATION,
            note=f"Resolução com {ORIGINAL_CPF}",
            decided_at=timezone.now(),
        )

        template = NotificationTemplate.objects.create(
            code="seed_pii",
            name="Seed PII",
            audience=NotificationTemplate.Audience.CANDIDATE,
            subject="Contato",
            body="Corpo",
        )
        NotificationDispatch.objects.create(
            template=template,
            application=application,
            recipient_email=ORIGINAL_EMAIL,
            bcc_recipients=[ORIGINAL_EMAIL, "bcc-original@example.com"],
            rendered_subject=f"Olá {ORIGINAL_NAME}",
            rendered_body=f"Seu CPF é {ORIGINAL_CPF}",
            payload={"email": ORIGINAL_EMAIL, "tax_id": ORIGINAL_CPF},
        )

        FeeWaiver.objects.create(
            fee_requirement=fee,
            amount=fee.amount,
            justification=f"Isenção solicitada por {ORIGINAL_NAME}",
            granted_by=self.admin,
        )
        pix = PixPaymentInstrument.objects.create(
            payment_instrument=instrument,
            pix_reference="PIX-PRV-010",
            qr_code_payload=f"pix://{ORIGINAL_EMAIL}/{ORIGINAL_CPF}",
            payer_name=ORIGINAL_NAME,
            payer_tax_id=ORIGINAL_CPF,
        )
        PixWebhookEvent.objects.create(
            pix_reference=pix.pix_reference,
            raw_payload={
                "payer": {"name": ORIGINAL_NAME, "email": ORIGINAL_EMAIL},
                "tax_id": ORIGINAL_CPF,
            },
            token_valid=True,
            error_message=f"Falha para {ORIGINAL_EMAIL}",
        )
        ManualPaymentConfirmation.objects.create(
            payment_instrument=instrument,
            confirmed_by=self.admin,
            confirmed_at=timezone.now(),
            received_amount=fee.amount,
            note=f"Confirmado para {ORIGINAL_NAME}",
        )
        RefundRequest.objects.create(
            application=application,
            payment_instrument=instrument,
            status=RefundRequest.Status.DENIED,
            amount=Decimal("10.00"),
            reason=f"Motivo de {ORIGINAL_NAME}",
            note=f"Nota com {ORIGINAL_CPF}",
            denial_reason=f"Negado para {ORIGINAL_EMAIL}",
            denied_by=self.admin,
            denied_at=timezone.now(),
        )
        ProjectScreening.objects.create(
            application=application,
            scheduled_date=date(2026, 12, 1),
            scheduled_time=time(10, 0),
            meeting_mode=ProjectScreening.MeetingMode.ONLINE,
            virtual_link=f"https://meet.example.com/{ORIGINAL_EMAIL}",
            decision=ProjectScreening.Decision.APPROVED_AS_PROJECT,
            decision_note=f"Triagem de {ORIGINAL_NAME}",
            teacher_feedback=ProjectScreening.TeacherFeedback.SCREENING_COMPLETED,
            state=ProjectScreening.State.COMPLETED,
        )
        ConsultationMeeting.objects.create(
            application=application,
            scheduled_date=date(2026, 12, 2),
            scheduled_time=time(11, 0),
            meeting_mode=ConsultationMeeting.MeetingMode.ONLINE,
            virtual_link=f"https://meet.example.com/{ORIGINAL_CPF}",
            decision=ConsultationMeeting.Decision.APPROVED_AS_PROJECT,
            decision_note=f"Consulta de {ORIGINAL_EMAIL}",
            teacher_feedback=(
                ConsultationMeeting.TeacherFeedback.CONSULTATION_COMPLETED
            ),
            state=ConsultationMeeting.State.COMPLETED,
        )
        asset = create_file_asset_from_bytes(
            application=application,
            uploaded_by=self.owner,
            content=f"PDF com {ORIGINAL_NAME} {ORIGINAL_EMAIL} {ORIGINAL_CPF}".encode(),
            filename="documento-maria.pdf",
            content_type="application/pdf",
            purpose=FileAsset.Purpose.APPLICATION_ATTACHMENT,
        )
        return {"fee": fee, "instrument": instrument, "asset": asset}

    def _pseudonymize(self, application: ServiceApplication) -> dict[str, object]:
        with self.captureOnCommitCallbacks(execute=True):
            return SubjectAnonymizationService().pseudonymize(
                application=application,
                actor=self.admin,
                reason="DSAR mediado com base legal validada pelo DPO.",
                confirm=True,
            )

    def _assert_no_original_pii(self, application: ServiceApplication) -> None:
        needles = [ORIGINAL_NAME, ORIGINAL_EMAIL, ORIGINAL_CPF, ORIGINAL_PHONE]
        checks = [
            (
                ServiceApplication,
                [
                    "researcher_name",
                    "contact_email",
                    "contact_phone",
                    "tax_id",
                    "legacy_contact_email",
                    "legacy_contact_tax_id",
                    "legacy_contact_email_norm",
                    "legacy_tax_id_norm",
                    "refund_account_holder_name",
                    "refund_account_holder_tax_id",
                    "refund_bank_name",
                    "refund_branch_number",
                    "refund_bank_account_number",
                    "refund_receipt_details",
                    "institution_name",
                    "course_name",
                    "mentor_name",
                    "project_title",
                    "context_summary",
                    "general_objectives",
                    "variables_and_measurements",
                    "contextual_factors",
                    "sampling_and_limitations",
                    "data_management_plan",
                    "expected_results",
                    "expected_support",
                    "final_decision_note",
                    "final_decision_exception_reason",
                    "transfer_reason",
                ],
            ),
            (User, ["username", "email", "first_name", "last_name", "full_name", "tax_id"]),
            (IdentityProviderLink, ["external_email"]),
            (
                LegacyOwnershipClaim,
                ["contact_email", "contact_tax_id", "review_note"],
            ),
            (ApplicationEvent, ["description", "metadata"]),
            (DatasetAuditSubmission, ["note", "external_url"]),
            (DatasetAuditReview, ["note"]),
            (DatasetAuditResolution, ["note"]),
            (
                NotificationDispatch,
                [
                    "recipient_email",
                    "bcc_recipients",
                    "rendered_subject",
                    "rendered_body",
                    "payload",
                ],
            ),
            (
                FeeRequirement,
                [
                    "reason",
                    "adjustment_reason",
                    "waiver_reason",
                    "cancel_reason",
                ],
            ),
            (FeeWaiver, ["justification"]),
            (PixPaymentInstrument, ["payer_name", "payer_tax_id", "qr_code_payload"]),
            (PixWebhookEvent, ["raw_payload", "error_message"]),
            (ManualPaymentConfirmation, ["note"]),
            (RefundRequest, ["reason", "note", "denial_reason"]),
            (ProjectScreening, ["decision_note", "virtual_link"]),
            (ConsultationMeeting, ["decision_note", "virtual_link"]),
            (DataSubjectRequest, ["description", "mediation_note"]),
            (FileAsset, ["original_filename", "storage_key"]),
        ]
        for model, fields in checks:
            for row in model._default_manager.all():
                for field in fields:
                    serialized = json.dumps(getattr(row, field), default=str)
                    for needle in needles:
                        self.assertNotIn(
                            needle,
                            serialized,
                            f"{model.__name__}.{field} ainda contém PII original",
                        )
        for asset in FileAsset.objects.filter(application=application):
            self.assertTrue(default_storage.exists(asset.storage_key))
            with default_storage.open(asset.storage_key, "rb") as handle:
                content = handle.read()
            for needle in needles:
                self.assertNotIn(needle.encode(), content)

    def test_CTN_018_retencao_contabil_separada_da_pii_pseudonimizada(self) -> None:
        application = self._closed_application()
        seeded = self._seed_inventory(application)
        fee = seeded["fee"]
        assert isinstance(fee, FeeRequirement)
        fee_amounts = list(
            application.fee_requirements.values_list("amount", flat=True)
        )

        self.client.force_login(self.owner)
        response = self.client.post(
            reverse(
                "applications:dsar_create", args=[application.protocol]
            ),
            {
                "request_type": DataSubjectRequest.RequestType.ACCESS,
                "description": "Solicito acesso aos meus dados pessoais.",
            },
        )
        self.assertEqual(response.status_code, 302)
        dsar = DataSubjectRequest.objects.get(application=application)
        self.assertEqual(dsar.status, DataSubjectRequest.Status.REQUESTED)
        self.assertTrue(
            ApplicationEvent.objects.filter(
                application=application,
                event_code="privacy.dsar_requested",
                actor=self.owner,
            ).exists()
        )
        with self.assertRaises(DataSubjectRequestError):
            DataSubjectRequestService().mediate(
                dsar=dsar,
                actor=self.owner,
                status=DataSubjectRequest.Status.FULFILLED,
                note="Tentativa do titular.",
            )
        self.client.force_login(self.secretariat)
        response = self.client.post(
            reverse(
                "applications:dsar_mediate",
                args=[application.protocol, dsar.pk],
            ),
            {
                "status": DataSubjectRequest.Status.FULFILLED,
                "note": "Pedido atendido pela Secretaria.",
            },
        )
        self.assertEqual(response.status_code, 302)
        dsar.refresh_from_db()
        self.assertEqual(dsar.status, DataSubjectRequest.Status.FULFILLED)
        self.assertEqual(dsar.mediated_by, self.secretariat)
        self.assertTrue(
            ApplicationEvent.objects.filter(
                application=application,
                event_code="privacy.dsar_mediated",
                actor=self.secretariat,
            ).exists()
        )

        result = self._pseudonymize(application)
        application.refresh_from_db()

        self.assertEqual(result["key_version"], "dev")
        pseudonym = SubjectPseudonym.objects.get(
            subject_hash=SubjectAnonymizationService().subject_hash_for(application)
        )
        self.assertEqual(pseudonym.algorithm, "AES-256-GCM")
        self.assertTrue(pseudonym.ciphertext)
        for needle in (ORIGINAL_NAME, ORIGINAL_EMAIL, ORIGINAL_CPF):
            self.assertNotIn(needle, pseudonym.ciphertext)

        self._assert_no_original_pii(application)
        self.assertEqual(
            list(application.fee_requirements.values_list("amount", flat=True)),
            fee_amounts,
        )
        self.assertTrue(
            PaymentInstrument.objects.filter(
                fee_requirement__application=application,
                state=PaymentInstrument.State.PAID,
            ).exists()
        )
        self.assertTrue(
            ApplicationEvent.objects.filter(
                application=application,
                event_code="privacy.data_pseudonymized",
            ).exists()
        )

        payload = SubjectAnonymizationService().reidentify(
            application=application,
            actor=self.admin,
            reason="Atendimento ao DSAR aprovado.",
            dsar_id="DSAR-2026-001",
            approval_id="APROV-2026-001",
        )
        serialized = json.dumps(payload, ensure_ascii=False)
        self.assertIn(ORIGINAL_EMAIL, serialized)
        self.assertIn(ORIGINAL_CPF, serialized)
        log = PseudonymAccessLog.objects.get(
            subject_pseudonym=pseudonym,
            action=PseudonymAccessLog.Action.REIDENTIFY,
        )
        self.assertEqual(log.actor, self.admin)
        self.assertEqual(log.dsar_id, "DSAR-2026-001")
        self.assertEqual(log.approval_id, "APROV-2026-001")
        self.assertTrue(
            ApplicationEvent.objects.filter(
                application=application,
                event_code="privacy.data_reidentified",
            ).exists()
        )

        with self.assertRaises(PrivacyError):
            SubjectAnonymizationService().reidentify(
                application=application,
                actor=self.secretariat,
                reason="Tentativa da Secretaria.",
                dsar_id="DSAR-2026-002",
                approval_id="APROV-2026-002",
            )

        # Rotina agendada: apenas PII vencida é pseudonimizada e o lastro
        # contábil (taxa, instrumento e devolução) é preservado.
        expired_owner = User.objects.create_user(
            username="titular-vencido",
            email="titular-vencido@example.com",
            password="pass",
            role=User.Role.CANDIDATE,
            full_name=ORIGINAL_NAME,
            tax_id="111.111.111-11",
        )
        fresh_owner = User.objects.create_user(
            username="titular-recente",
            email="titular-recente@example.com",
            password="pass",
            role=User.Role.CANDIDATE,
            full_name=ORIGINAL_NAME,
            tax_id="222.222.222-22",
        )
        expired_app = self._closed_application(owner=expired_owner)
        fresh_app = self._closed_application(owner=fresh_owner)
        expired_fee = expired_app.fee_requirements.first()
        assert expired_fee is not None
        expired_amount = expired_fee.amount
        expired_instrument = expired_fee.payment_instruments.first()
        assert expired_instrument is not None
        RefundRequest.objects.create(
            application=expired_app,
            payment_instrument=expired_instrument,
            status=RefundRequest.Status.DENIED,
            amount=Decimal("10.00"),
            reason="Solicitação negada.",
            denial_reason="Fora do prazo.",
            denied_by=self.admin,
            denied_at=timezone.now(),
        )
        old = timezone.now() - timedelta(days=10)
        ServiceApplication.all_objects.filter(pk=expired_app.pk).update(
            updated_at=old
        )

        with override_settings(
            PII_RETENTION_DAYS=1,
            ACCOUNTING_RETENTION_DAYS=1825,
        ):
            retention = apply_retention_policy_task()

        expired_app.refresh_from_db()
        fresh_app.refresh_from_db()
        expired_fee.refresh_from_db()
        self.assertEqual(expired_app.researcher_name, "Titular pseudonimizado")
        self.assertNotEqual(expired_app.contact_email, ORIGINAL_EMAIL)
        self.assertEqual(fresh_app.researcher_name, ORIGINAL_NAME)
        self.assertEqual(fresh_app.contact_email, ORIGINAL_EMAIL)
        self.assertEqual(expired_fee.amount, expired_amount)
        self.assertTrue(
            PaymentInstrument.objects.filter(
                fee_requirement=expired_fee,
                state=PaymentInstrument.State.PAID,
            ).exists()
        )
        self.assertTrue(
            RefundRequest.objects.filter(
                application=expired_app,
                status=RefundRequest.Status.DENIED,
                amount=Decimal("10.00"),
            ).exists()
        )
        self.assertEqual(retention["pseudonymized"], 1)
        self.assertGreaterEqual(retention["preserved_accounting"], 3)
        retention_log = RetentionExecutionLog.objects.latest("executed_at")
        self.assertEqual(
            retention_log.category, RetentionExecutionLog.Category.PII
        )
        self.assertEqual(retention_log.pseudonymized_applications, 1)
        self.assertGreaterEqual(retention_log.preserved_accounting_records, 3)
        assert retention_log.details is not None
        self.assertEqual(retention_log.details["pii_retention_days"], 1)

    # TST-PRV-010
    def test_TST_PRV_010_ausencia_de_pii_em_todos_os_modelos_inventariados(
        self,
    ) -> None:
        application = self._closed_application()
        self._seed_inventory(application)

        self._pseudonymize(application)
        self._assert_no_original_pii(application)
        self.assertTrue(SubjectPseudonym.objects.exists())

    # TST-PRV-011
    def test_TST_PRV_011_comando_exige_actor_administrador(self) -> None:
        application = self._closed_application()
        inactive = User.objects.create_user(
            username="admin-inativo",
            email="admin-inativo@example.com",
            password="pass",
            role=User.Role.ADMINISTRATOR,
            is_active=False,
        )
        base_args = {
            "protocol": application.protocol,
            "reason": "Pedido LGPD validado.",
            "confirm": True,
        }
        with self.assertRaises(CommandError):
            call_command("anonymize_subject", **base_args)
        with self.assertRaises(CommandError):
            call_command(
                "anonymize_subject", actor=inactive.username, **base_args
            )
        with self.assertRaises(CommandError):
            call_command(
                "anonymize_subject", actor=self.secretariat.username, **base_args
            )
        with self.assertRaises(CommandError):
            call_command("anonymize_subject", actor="nao-existe", **base_args)

        out = StringIO()
        with self.captureOnCommitCallbacks(execute=True):
            call_command(
                "anonymize_subject",
                actor=self.admin.username,
                stdout=out,
                **base_args,
            )
        application.refresh_from_db()
        self.assertEqual(application.researcher_name, "Titular pseudonimizado")
        self.assertIn("Pseudonimização concluída", out.getvalue())
        self.assertEqual(SubjectPseudonym.objects.count(), 1)

    # TST-PRV-012
    def test_TST_PRV_012_reexecucao_idempotente_e_limpeza_de_storage(
        self,
    ) -> None:
        application = self._closed_application()
        asset = create_file_asset_from_bytes(
            application=application,
            uploaded_by=self.owner,
            content=f"Original {ORIGINAL_EMAIL}".encode(),
            filename="documento-maria.pdf",
            content_type="application/pdf",
            purpose=FileAsset.Purpose.APPLICATION_ATTACHMENT,
        )
        original_key = asset.storage_key

        first = self._pseudonymize(application)
        self.assertEqual(first["files_pseudonymized"], 1)
        asset.refresh_from_db()
        self.assertTrue(asset.storage_key.startswith("pseudonimizado/"))
        self.assertFalse(default_storage.exists(original_key))
        self.assertEqual(SubjectPseudonym.objects.count(), 1)

        second = self._pseudonymize(application)
        self.assertEqual(second["files_pseudonymized"], 0)
        self.assertEqual(SubjectPseudonym.objects.count(), 1)
        self.assertFalse(second["pseudonym_created"])

        orphan_key = f"{PSEUDONYM_TEMP_PREFIX}residuo/orfao.bin"
        stored_orphan = default_storage.save(
            orphan_key, ContentFile(b"residuo")
        )
        cleaned = cleanup_pseudonymization_residues(min_age_seconds=0)
        self.assertGreaterEqual(cleaned, 1)
        self.assertFalse(default_storage.exists(stored_orphan))

    # TST-PRV-013
    def test_TST_PRV_013_rotacao_de_chave_recriptografa_payload(self) -> None:
        application = self._closed_application()
        create_file_asset_from_bytes(
            application=application,
            uploaded_by=self.owner,
            content=f"Original {ORIGINAL_EMAIL}".encode(),
            filename="documento-rotacao.pdf",
            content_type="application/pdf",
            purpose=FileAsset.Purpose.APPLICATION_ATTACHMENT,
        )
        keys = {"dev": DEV_KEY, "2": V2_KEY}
        service = SubjectAnonymizationService()
        with override_settings(
            PSEUDONYMIZATION_KEYS=keys,
            PSEUDONYMIZATION_ACTIVE_VERSION="dev",
        ):
            self._pseudonymize(application)
            pseudonym = SubjectPseudonym.objects.get(
                subject_hash=service.subject_hash_for(application)
            )
            previous_ciphertext = pseudonym.ciphertext
            self.assertEqual(pseudonym.key_version, "dev")
            payload_before = service._decrypt_payload(pseudonym)
            old_custody_key = next(
                iter(payload_before["files"].values())
            )["custody_key"]
            self.assertTrue(default_storage.exists(old_custody_key))

        out = StringIO()
        with override_settings(
            PSEUDONYMIZATION_KEYS=keys,
            PSEUDONYMIZATION_ACTIVE_VERSION="2",
        ):
            with self.captureOnCommitCallbacks(execute=True):
                call_command(
                    "rotate_pseudonymization_key",
                    actor=self.admin.username,
                    reason="Rotação anual da custódia de chave.",
                    to_version="2",
                    confirm=True,
                    stdout=out,
                )
            pseudonym.refresh_from_db()
            self.assertEqual(pseudonym.key_version, "2")
            self.assertNotEqual(pseudonym.ciphertext, previous_ciphertext)
            self.assertIn("Rotação de chave concluída", out.getvalue())
            self.assertTrue(
                PseudonymAccessLog.objects.filter(
                    subject_pseudonym=pseudonym,
                    action=PseudonymAccessLog.Action.KEY_ROTATION,
                ).exists()
            )
            payload = service.reidentify(
                application=application,
                actor=self.admin,
                reason="Conferência pós-rotação.",
                dsar_id="DSAR-2026-003",
                approval_id="APROV-2026-003",
            )
            rotated_custody_key = next(
                iter(payload["files"].values())
            )["custody_key"]
            self.assertNotEqual(rotated_custody_key, old_custody_key)
            self.assertFalse(default_storage.exists(old_custody_key))
            self.assertTrue(default_storage.exists(rotated_custody_key))
        self.assertIn(ORIGINAL_EMAIL, json.dumps(payload, ensure_ascii=False))

    # TST-PRV-014
    def test_TST_PRV_014_falha_fechada_em_homolog_sem_chave(self) -> None:
        application = self._closed_application()
        with (
            override_settings(
                APP_ENV="homolog",
                PSEUDONYMIZATION_KEYS={},
                PSEUDONYMIZATION_ACTIVE_VERSION="",
            ),
            self.assertRaises(PseudonymizationKeyError),
        ):
            SubjectAnonymizationService().pseudonymize(
                application=application,
                actor=self.admin,
                reason="Sem chave configurada.",
                confirm=True,
            )
        application.refresh_from_db()
        self.assertEqual(application.researcher_name, ORIGINAL_NAME)
        self.assertFalse(SubjectPseudonym.objects.exists())

    # TST-PRV-015
    def test_TST_PRV_015_falha_na_transacao_reverte_e_limpa_storage(
        self,
    ) -> None:
        application = self._closed_application()
        seeded = self._seed_inventory(application)
        asset = seeded["asset"]
        assert isinstance(asset, FileAsset)
        original_key = asset.storage_key
        with default_storage.open(original_key, "rb") as handle:
            original_bytes = handle.read()
        keys_before = set(iter_storage_keys(""))

        with (
            mock.patch(
                "applications.privacy.record_application_event",
                side_effect=RuntimeError("falha simulada no commit"),
            ),
            self.assertRaises(RuntimeError),
        ):
            SubjectAnonymizationService().pseudonymize(
                application=application,
                actor=self.admin,
                reason="Falha parcial simulada.",
                confirm=True,
            )

        application.refresh_from_db()
        self.owner.refresh_from_db()
        asset.refresh_from_db()
        self.assertEqual(application.researcher_name, ORIGINAL_NAME)
        self.assertEqual(application.contact_email, ORIGINAL_EMAIL)
        self.assertEqual(self.owner.email, ORIGINAL_EMAIL)
        self.assertEqual(asset.storage_key, original_key)
        self.assertFalse(SubjectPseudonym.objects.exists())
        self.assertEqual(set(iter_storage_keys("")), keys_before)
        with default_storage.open(original_key, "rb") as handle:
            self.assertEqual(handle.read(), original_bytes)

    # TST-PRV-016
    def test_TST_PRV_016_custodia_de_arquivo_e_reversivel(self) -> None:
        application = self._closed_application()
        seeded = self._seed_inventory(application)
        asset = seeded["asset"]
        assert isinstance(asset, FileAsset)
        original_filename = asset.original_filename
        original_size = asset.size_bytes
        original_checksum = asset.sha256_checksum
        with default_storage.open(asset.storage_key, "rb") as handle:
            original_content = handle.read()
        self.assertTrue(original_content)

        self._pseudonymize(application)

        service = SubjectAnonymizationService()
        pseudonym = SubjectPseudonym.objects.get(
            subject_hash=service.subject_hash_for(application)
        )
        payload = service._decrypt_payload(pseudonym)
        record = payload["files"][str(asset.pk)]
        self.assertEqual(record["original_filename"], original_filename)
        self.assertEqual(record["size_bytes"], original_size)
        encrypted = read_pseudonymized_custody(record["custody_key"])
        restored = service._decrypt_bytes(
            encrypted, pseudonym.subject_hash, record["key_version"]
        )
        self.assertEqual(restored, original_content)
        self.assertEqual(
            hashlib.sha256(restored).hexdigest(), original_checksum
        )

    # TST-PRV-017
    def test_TST_PRV_017_comando_reidentify_exige_flags_e_administrador(
        self,
    ) -> None:
        application = self._closed_application()
        self._seed_inventory(application)
        self._pseudonymize(application)

        base = {
            "protocol": application.protocol,
            "actor": self.admin.username,
            "reason": "Atendimento ao DSAR aprovado.",
            "dsar_id": "DSAR-2026-101",
            "approval_id": "APROV-2026-101",
            "confirm": True,
        }

        without_confirm = dict(base)
        without_confirm.pop("confirm")
        with self.assertRaises(CommandError):
            call_command("reidentify_subject", **without_confirm)
        for flag in ("protocol", "actor", "reason", "dsar_id", "approval_id"):
            missing = dict(base)
            missing.pop(flag)
            with self.assertRaises(CommandError):
                call_command("reidentify_subject", **missing)
        with self.assertRaises(CommandError):
            call_command(
                "reidentify_subject",
                **{**base, "actor": self.secretariat.username},
            )
        with self.assertRaises(CommandError):
            call_command(
                "reidentify_subject", **{**base, "actor": "nao-existe"}
            )

        out = StringIO()
        call_command("reidentify_subject", stdout=out, **base)
        output = out.getvalue()
        self.assertIn(ORIGINAL_EMAIL, output)
        self.assertIn(ORIGINAL_CPF, output)
        log = PseudonymAccessLog.objects.get(
            action=PseudonymAccessLog.Action.REIDENTIFY
        )
        self.assertEqual(log.actor, self.admin)
        self.assertEqual(log.dsar_id, "DSAR-2026-101")
        self.assertEqual(log.approval_id, "APROV-2026-101")
        self.assertTrue(
            ApplicationEvent.objects.filter(
                application=application,
                event_code="privacy.data_reidentified",
            ).exists()
        )

    # TST-PRV-018
    def test_TST_PRV_018_limpeza_remove_original_e_custodia_orfa(self) -> None:
        application = self._closed_application()
        seeded = self._seed_inventory(application)
        asset = seeded["asset"]
        assert isinstance(asset, FileAsset)
        original_key = asset.storage_key

        with self.captureOnCommitCallbacks(execute=False):
            SubjectAnonymizationService().pseudonymize(
                application=application,
                actor=self.admin,
                reason="Queda simulada antes do on_commit.",
                confirm=True,
            )
        asset.refresh_from_db()
        self.assertTrue(asset.storage_key.startswith(PSEUDONYM_TEMP_PREFIX))
        self.assertTrue(default_storage.exists(original_key))

        service = SubjectAnonymizationService()
        pseudonym = SubjectPseudonym.objects.get(
            subject_hash=service.subject_hash_for(application)
        )
        payload = service._decrypt_payload(pseudonym)
        record = payload["files"][str(asset.pk)]
        referenced_custody = record["custody_key"]
        orphan_key = f"{PSEUDONYM_CUSTODY_PREFIX}orfaos/rotacao-falha.bin"
        stored_orphan = default_storage.save(
            orphan_key, ContentFile(b"custodia orfa")
        )

        cleaned = service.cleanup_storage_residues(min_age_seconds=0)

        asset.refresh_from_db()
        self.assertGreaterEqual(cleaned, 1)
        self.assertTrue(asset.storage_key.startswith(PSEUDONYM_FINAL_PREFIX))
        self.assertFalse(default_storage.exists(original_key))
        self.assertFalse(default_storage.exists(stored_orphan))
        self.assertTrue(default_storage.exists(referenced_custody))

    # TST-PRV-019
    def test_TST_PRV_019_boot_gate_exige_custodia_de_chave(self) -> None:
        with (
            mock.patch.object(
                core_settings, "PSEUDONYMIZATION_ACTIVE_VERSION", ""
            ),
            mock.patch.object(core_settings, "PSEUDONYMIZATION_KEYS", {}),
        ):
            problems = core_settings._boot_problems()
        self.assertTrue(
            any(
                "PSEUDONYMIZATION_ACTIVE_VERSION ausente" in problem
                for problem in problems
            )
        )
        with (
            mock.patch.object(
                core_settings, "PSEUDONYMIZATION_ACTIVE_VERSION", "9"
            ),
            mock.patch.object(
                core_settings, "PSEUDONYMIZATION_KEYS", {"1": "x"}
            ),
        ):
            problems = core_settings._boot_problems()
        self.assertTrue(
            any(
                "não existe em PSEUDONYMIZATION_KEYS" in problem
                for problem in problems
            )
        )

    # TST-PRV-020
    def test_TST_PRV_023_pseudonimizacao_nao_reverte_rotacao(self) -> None:
        application = self._closed_application()
        create_file_asset_from_bytes(
            application=application,
            uploaded_by=self.owner,
            content=f"Original {ORIGINAL_EMAIL}".encode(),
            filename="documento-rotacao-concorrente.pdf",
            content_type="application/pdf",
            purpose=FileAsset.Purpose.APPLICATION_ATTACHMENT,
        )
        keys = {"dev": DEV_KEY, "2": V2_KEY}
        service = SubjectAnonymizationService()
        with override_settings(
            PSEUDONYMIZATION_KEYS=keys,
            PSEUDONYMIZATION_ACTIVE_VERSION="dev",
        ):
            self._pseudonymize(application)
            pseudonym = SubjectPseudonym.objects.get(
                subject_hash=service.subject_hash_for(application)
            )
            with self.captureOnCommitCallbacks(execute=True):
                call_command(
                    "rotate_pseudonymization_key",
                    actor=self.admin.username,
                    reason="Rotação anual.",
                    to_version="2",
                    confirm=True,
                )
            pseudonym.refresh_from_db()
            self.assertEqual(pseudonym.key_version, "2")

            # A versão ativa continua "dev"; reexecutar a pseudonimização não
            # pode reverter o payload já rotacionado para a versão anterior.
            result = self._pseudonymize(application)
            pseudonym.refresh_from_db()
            self.assertEqual(result["key_version"], "2")
            self.assertEqual(pseudonym.key_version, "2")

    # TST-PRV-021
    def test_TST_PRV_024_falha_ao_apagar_original_e_reprocessada(self) -> None:
        from files import services as files_services

        application = self._closed_application()
        seeded = self._seed_inventory(application)
        asset = seeded["asset"]
        assert isinstance(asset, FileAsset)
        original_key = asset.storage_key

        with self.captureOnCommitCallbacks(execute=False):
            SubjectAnonymizationService().pseudonymize(
                application=application,
                actor=self.admin,
                reason="Queda simulada antes do on_commit.",
                confirm=True,
            )
        asset.refresh_from_db()
        self.assertTrue(default_storage.exists(original_key))

        real_delete = files_services.delete_storage_key

        def flaky_delete(storage_key: str | None) -> bool:
            if storage_key == original_key:
                return False
            return real_delete(storage_key)

        with mock.patch(
            "files.services.delete_storage_key", side_effect=flaky_delete
        ):
            SubjectAnonymizationService().cleanup_storage_residues(
                min_age_seconds=0
            )
        self.assertTrue(default_storage.exists(original_key))

        SubjectAnonymizationService().cleanup_storage_residues(
            min_age_seconds=0
        )
        self.assertFalse(default_storage.exists(original_key))

    # TST-PRV-022
    def test_TST_PRV_022_rotacao_remove_custodia_antiga_apenas_pos_commit(
        self,
    ) -> None:
        from applications import privacy as privacy_module

        application = self._closed_application()
        create_file_asset_from_bytes(
            application=application,
            uploaded_by=self.owner,
            content=f"Original {ORIGINAL_EMAIL}".encode(),
            filename="documento-custodia-commit.pdf",
            content_type="application/pdf",
            purpose=FileAsset.Purpose.APPLICATION_ATTACHMENT,
        )
        keys = {"dev": DEV_KEY, "2": V2_KEY}
        service = SubjectAnonymizationService()
        with override_settings(
            PSEUDONYMIZATION_KEYS=keys,
            PSEUDONYMIZATION_ACTIVE_VERSION="dev",
        ):
            self._pseudonymize(application)
            pseudonym = SubjectPseudonym.objects.get(
                subject_hash=service.subject_hash_for(application)
            )
            old_custody_key = next(
                iter(service._decrypt_payload(pseudonym)["files"].values())
            )["custody_key"]
            self.assertTrue(default_storage.exists(old_custody_key))

        real_delete = privacy_module.delete_pseudonymized_custody
        deleted_keys: list[str] = []

        def record_delete(storage_key: str | None) -> None:
            deleted_keys.append(storage_key or "")
            real_delete(storage_key)

        # Falha/queda antes do COMMIT: o callback é capturado e descartado, de
        # modo que a custódia antiga continua legível junto do novo payload.
        with (
            override_settings(
                PSEUDONYMIZATION_KEYS=keys,
                PSEUDONYMIZATION_ACTIVE_VERSION="2",
            ),
            mock.patch(
                "applications.privacy.delete_pseudonymized_custody",
                side_effect=record_delete,
            ),
            self.captureOnCommitCallbacks(execute=False),
        ):
            call_command(
                "rotate_pseudonymization_key",
                actor=self.admin.username,
                reason="Rotação com queda antes do commit.",
                to_version="2",
                confirm=True,
            )
            pseudonym.refresh_from_db()
            self.assertEqual(pseudonym.key_version, "2")
            self.assertNotIn(old_custody_key, deleted_keys)
            self.assertTrue(default_storage.exists(old_custody_key))
            new_custody_key = next(
                iter(service._decrypt_payload(pseudonym)["files"].values())
            )["custody_key"]
            self.assertNotEqual(new_custody_key, old_custody_key)
            self.assertTrue(default_storage.exists(new_custody_key))

        # Execução com COMMIT: a remoção da custódia antiga ocorre no callback
        # pós-commit e o payload vigente permanece legível.
        with (
            override_settings(
                PSEUDONYMIZATION_KEYS=keys,
                PSEUDONYMIZATION_ACTIVE_VERSION="dev",
            ),
            mock.patch(
                "applications.privacy.delete_pseudonymized_custody",
                side_effect=record_delete,
            ),
            self.captureOnCommitCallbacks(execute=True),
        ):
            call_command(
                "rotate_pseudonymization_key",
                actor=self.admin.username,
                reason="Rotação com commit confirmado.",
                to_version="dev",
                confirm=True,
            )
        self.assertIn(new_custody_key, deleted_keys)
        self.assertFalse(default_storage.exists(new_custody_key))
        self.assertTrue(default_storage.exists(old_custody_key))

    # TST-PRV-020
    def test_TST_PRV_020_recusa_de_papel_nao_autorizado_em_dados_retidos(
        self,
    ) -> None:
        application = self._closed_application()
        teacher = User.objects.create_user(
            username="teacher-prv",
            email="teacher-prv@example.com",
            password="pass",
            role=User.Role.TEACHER,
        )
        url = reverse(
            "applications:retained_data", args=[application.protocol]
        )
        for user in (self.secretariat, teacher, self.owner):
            self.client.force_login(user)
            with mock.patch(
                "applications.views.RetainedDataSummaryService.summarize"
            ) as summarize:
                response = self.client.get(url)
            self.assertEqual(response.status_code, 403)
            summarize.assert_not_called()
        self.assertFalse(
            ApplicationEvent.objects.filter(
                event_code="privacy.retained_data_accessed"
            ).exists()
        )

    # TST-PRV-021
    def test_TST_PRV_021_acesso_administrador_registra_evento(self) -> None:
        application = self._closed_application()
        url = reverse(
            "applications:retained_data", args=[application.protocol]
        )
        self.client.force_login(self.admin)

        response = self.client.get(url)

        self.assertEqual(response.status_code, 200)
        event = ApplicationEvent.objects.get(
            application=application,
            event_code="privacy.retained_data_accessed",
        )
        assert event.metadata is not None
        self.assertEqual(event.actor, self.admin)
        self.assertEqual(event.metadata["protocol"], application.protocol)
        self.assertEqual(event.metadata["actor_id"], self.admin.pk)
        self.assertIn("dados_financeiros", event.metadata["categories"])
        self.assertTrue(event.metadata["accessed_at"])
        for needle in (ORIGINAL_NAME, ORIGINAL_EMAIL, ORIGINAL_CPF):
            self.assertNotContains(response, needle)
        self.assertContains(response, application.protocol)
        self.assertContains(response, "dados_financeiros")
