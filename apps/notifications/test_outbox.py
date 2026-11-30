"""Testes do Outbox de notificações e anexos no worker (P1-1)."""

from __future__ import annotations

import tempfile
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, TransactionTestCase, override_settings

from applications.services import ApplicationSubmissionService
from files.models import FileAsset
from files.services import create_file_asset
from notifications.models import NotificationDispatch, NotificationTemplate
from notifications.services import NotificationService
from notifications.tasks import (
    retry_pending_notification_dispatches_task,
    send_notification_task,
)
from terms.models import AcademicTerm
from users.models import User


def _seed_templates() -> None:
    from notifications.models import NotificationTemplate

    for code in (
        "application_submitted_candidate",
        "application_submitted_center",
    ):
        NotificationTemplate.objects.get_or_create(
            code=code,
            defaults={
                "name": code,
                "audience": "candidate",
                "subject": "Assunto {{ protocol }}",
                "body": "Corpo {{ protocol }}",
            },
        )


@override_settings(
    MEDIA_ROOT=tempfile.mkdtemp(prefix="cea-outbox-"),
    CELERY_TASK_ALWAYS_EAGER=True,
)
class NotificationOutboxTests(TestCase):
    def setUp(self) -> None:
        self.candidate = User.objects.create_user(
            username="outbox_candidate",
            email="outbox@example.com",
            password="pass",
        )
        from django.core.files.storage import default_storage
        from django.utils.functional import empty

        default_storage._wrapped = empty  # type: ignore[attr-defined]
        self.term = AcademicTerm.objects.create(year=2040, period="first")
        _seed_templates()
        self.application = ApplicationSubmissionService().create_application(
            term=self.term,
            owner=self.candidate,
            modality="project",
            researcher_name="Pesquisador",
            contact_email="outbox@example.com",
        )

    def _attachment(self) -> FileAsset:
        return create_file_asset(
            application=self.application,
            uploaded_by=self.candidate,
            uploaded_file=SimpleUploadedFile(
                "dados.csv", b"a,b\n1,2\n", content_type="text/csv"
            ),
            purpose=FileAsset.Purpose.APPLICATION_ATTACHMENT,
        )

    # TS-NOT-016
    def test_TS_NOT_016_payload_versionado_usa_file_asset_ids(self) -> None:
        attachment = self._attachment()
        NotificationService().notify_application_submitted(self.application)
        dispatch = (
            NotificationDispatch.objects.filter(
                application=self.application,
                template__code="application_submitted_center",
            )
            .order_by("-pk")
            .first()
        )
        assert dispatch is not None
        self.assertEqual(dispatch.status, NotificationDispatch.Status.SENT)
        self.assertEqual(dispatch.payload["schema_version"], 1)
        self.assertIn(str(attachment.pk), dispatch.payload["file_asset_ids"])
        self.assertNotIn("content", str(dispatch.payload))
        self.assertEqual(dispatch.rendered_subject, dispatch.rendered_subject)
        self.assertTrue(dispatch.rendered_body)

    # TS-NOT-017
    def test_TS_NOT_017_anexo_ausente_falha_sem_enviar(self) -> None:
        dispatch = NotificationDispatch.objects.create(
            template=NotificationTemplate.objects.get(
                code="application_submitted_candidate"
            ),
            application=self.application,
            recipient_email="outbox@example.com",
            status=NotificationDispatch.Status.PENDING,
            payload={
                "schema_version": 1,
                "context": {},
                "file_asset_ids": ["00000000-0000-0000-0000-000000000000"],
            },
        )
        result = send_notification_task(dispatch_id=dispatch.pk)
        assert result is not None
        self.assertEqual(result.status, NotificationDispatch.Status.FAILED)
        self.assertIn("FileAsset", result.error_message or "")




@override_settings(
    MEDIA_ROOT=tempfile.mkdtemp(prefix="cea-outbox-"),
    CELERY_TASK_ALWAYS_EAGER=False,
)
class NotificationOutboxBrokerDownTests(TransactionTestCase):
    def setUp(self) -> None:
        self.candidate = User.objects.create_user(
            username="outbox_down",
            email="outbox_down@example.com",
            password="pass",
        )
        from django.core.files.storage import default_storage
        from django.utils.functional import empty

        default_storage._wrapped = empty  # type: ignore[attr-defined]
        self.term = AcademicTerm.objects.create(year=2041, period="first")
        _seed_templates()
        self.application = ApplicationSubmissionService().create_application(
            term=self.term,
            owner=self.candidate,
            modality="project",
            researcher_name="Pesquisador",
            contact_email="outbox_down@example.com",
        )

    # TS-NOT-018
    def test_TS_NOT_018_redis_indisponivel_marca_dispatch_failed(self) -> None:
        from django.db import transaction

        with patch(
            "notifications.services.send_notification_task.delay",
            side_effect=ConnectionError("redis down"),
        ), transaction.atomic():
            NotificationService().notify_application_submitted(self.application)
        dispatch = NotificationDispatch.objects.filter(
            template__code="application_submitted_candidate"
        ).first()
        assert dispatch is not None
        # Obrigatória? Não: informativa fica FAILED sem retry, mas registrada.
        self.assertEqual(dispatch.status, NotificationDispatch.Status.FAILED)
        self.assertIn("redis down", dispatch.error_message or "")

    # TS-NOT-019
    def test_TS_NOT_019_varredura_reenfileira_failed_obrigatoria(self) -> None:
        from datetime import timedelta

        from django.utils import timezone

        from notifications.models import NotificationTemplate

        template = NotificationTemplate.objects.create(
            code="payment_confirmed",
            name="Pagamento confirmado",
            audience="candidate",
            subject="Pagamento confirmado {{ protocol }}",
            body="Corpo {{ protocol }}",
            is_mandatory=True,
            catalog_version=1,
        )
        dispatch = NotificationDispatch.objects.create(
            template=template,
            application=self.application,
            recipient_email="outbox_down@example.com",
            status=NotificationDispatch.Status.FAILED,
            attempts=1,
            next_retry_at=timezone.now() - timedelta(minutes=1),
            payload={"schema_version": 1, "context": {}},
        )
        with patch(
            "notifications.tasks.send_notification_task.delay"
        ) as mocked_delay:
            count = retry_pending_notification_dispatches_task()
        self.assertEqual(count, 1)
        mocked_delay.assert_called_once()
        dispatch.refresh_from_db()
        self.assertIsNotNone(dispatch.next_retry_at)
        assert dispatch.next_retry_at is not None
        self.assertGreater(dispatch.next_retry_at, timezone.now())
