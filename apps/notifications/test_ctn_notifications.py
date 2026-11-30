"""CTN-012 — Notificação obrigatória falha e é reenviada (RGN-009/DOS-024)."""

from __future__ import annotations

import tempfile
from contextlib import ExitStack
from datetime import timedelta
from unittest.mock import patch

from django.conf import settings
from django.core import mail
from django.core.mail import EmailMessage
from django.db import transaction as db_transaction
from django.test import TestCase, override_settings
from django.utils import timezone

from notifications import catalog
from notifications.models import NotificationDispatch, NotificationTemplate
from notifications.services import NotificationService
from notifications.tasks import (
    retry_pending_notification_dispatches_task,
    send_notification_task,
)


class RetryScheduled(Exception):
    """Marcador para interromper o teste quando o retry é agendado."""


def _template(code: str, *, mandatory: bool = True) -> NotificationTemplate:
    template, _ = NotificationTemplate.objects.update_or_create(
        code=code,
        defaults={
            "name": code,
            "audience": "candidate",
            "subject": "Assunto {{ protocol }}",
            "body": "Corpo {{ protocol }}",
            "is_active": True,
            "is_mandatory": mandatory,
            "catalog_version": catalog.CATALOG_VERSION,
        },
    )
    return template


@override_settings(
    CELERY_TASK_ALWAYS_EAGER=True,
    MEDIA_ROOT=tempfile.mkdtemp(prefix="cea-ctn-not-"),
)
class MandatoryNotificationTests(TestCase):
    def setUp(self) -> None:
        self.dispatch = NotificationDispatch.objects.create(
            template=_template("payment_confirmed"),
            recipient_email="candidate@example.com",
            status=NotificationDispatch.Status.PENDING,
            payload={"schema_version": 1, "context": {}},
        )

    # Cobre: CTN-012
    def test_CTN_012_catalogo_versionado_classifica_obrigatorias(self) -> None:
        self.assertEqual(catalog.CATALOG_VERSION, 1)
        self.assertTrue(catalog.is_mandatory("payment_confirmed"))
        self.assertFalse(catalog.is_mandatory("application_submitted_candidate"))
        self.assertFalse(catalog.is_mandatory("codigo_inexistente"))
        decision = NotificationTemplate.objects.get(code="dataset_approved")
        self.assertTrue(decision.is_mandatory)
        self.assertEqual(decision.catalog_version, catalog.CATALOG_VERSION)
        informative = NotificationTemplate.objects.get(
            code="application_submitted_candidate"
        )
        self.assertFalse(informative.is_mandatory)
        self.assertEqual(informative.catalog_version, catalog.CATALOG_VERSION)

    # Cobre: CTN-012
    def test_CTN_012_falha_transitoria_agenda_um_unico_retry_com_backoff(self) -> None:
        with patch.object(
            EmailMessage, "send", side_effect=RuntimeError("SMTP down")
        ), patch.object(
            send_notification_task, "retry", side_effect=RetryScheduled
        ) as retry, self.assertRaises(RetryScheduled):
            send_notification_task(dispatch_id=self.dispatch.pk)

        retry.assert_called_once()
        kwargs = retry.call_args.kwargs
        self.assertEqual(kwargs["countdown"], catalog.retry_backoff_seconds(1))
        self.assertEqual(kwargs["max_retries"], catalog.MAX_ATTEMPTS)
        self.assertIsInstance(kwargs["exc"], RuntimeError)

        self.dispatch.refresh_from_db()
        self.assertEqual(self.dispatch.status, NotificationDispatch.Status.FAILED)
        self.assertEqual(self.dispatch.attempts, 1)
        self.assertIsNotNone(self.dispatch.next_retry_at)

    # Cobre: CTN-012
    def test_TST_NOT_001_max_tentativas_e_alerta_final(self) -> None:
        self.dispatch.attempts = catalog.MAX_ATTEMPTS - 1
        self.dispatch.save(update_fields=["attempts"])
        real_send = EmailMessage.send

        def conditional_send(message, *args, **kwargs):
            if message.to == [self.dispatch.recipient_email]:
                raise RuntimeError("SMTP down")
            return real_send(message, *args, **kwargs)

        with patch.object(
            EmailMessage, "send", autospec=True, side_effect=conditional_send
        ), patch.object(send_notification_task, "retry") as retry:
            result = send_notification_task(dispatch_id=self.dispatch.pk)

        retry.assert_not_called()
        self.assertEqual(catalog.MAX_ATTEMPTS, 5)
        self.assertIsNotNone(result)
        self.dispatch.refresh_from_db()
        self.assertEqual(self.dispatch.attempts, catalog.MAX_ATTEMPTS)
        self.assertEqual(self.dispatch.status, NotificationDispatch.Status.FAILED)
        self.assertIsNone(self.dispatch.next_retry_at)
        self.assertTrue(self.dispatch.final_alert_sent)

        alerts = [
            message
            for message in mail.outbox
            if message.to == [settings.NOTIFICATION_CENTER_EMAIL]
        ]
        self.assertEqual(len(alerts), 1)
        body = alerts[0].body
        self.assertIn(str(self.dispatch.pk), body)
        self.assertIn("payment_confirmed", body)
        self.assertIn(str(catalog.MAX_ATTEMPTS), body)
        self.assertNotIn(self.dispatch.recipient_email, body)

    def test_TST_NOT_002_reenvio_do_mesmo_dispatch_nao_duplica_envio(self) -> None:
        with patch.object(
            EmailMessage, "send", autospec=True, return_value=1
        ) as send_mock:
            first = send_notification_task(dispatch_id=self.dispatch.pk)
            second = send_notification_task(dispatch_id=self.dispatch.pk)

        self.assertEqual(send_mock.call_count, 1)
        self.assertIsNotNone(first)
        self.assertIsNotNone(second)
        self.assertEqual(first.pk, second.pk)
        self.dispatch.refresh_from_db()
        self.assertEqual(self.dispatch.status, NotificationDispatch.Status.SENT)
        self.assertEqual(self.dispatch.attempts, 1)

    def test_TST_NOT_003_enqueue_ocorre_apenas_apos_commit(self) -> None:
        with ExitStack() as stack:
            stack.enter_context(
                patch(
                    "notifications.services._run_after_commit",
                    side_effect=db_transaction.on_commit,
                )
            )
            delay = stack.enter_context(
                patch("notifications.services.send_notification_task.delay")
            )
            callbacks = stack.enter_context(
                self.captureOnCommitCallbacks(execute=True)
            )
            NotificationService()._enqueue(
                "dataset_approved",
                "candidate@example.com",
                {"protocol": "123"},
            )
            dispatch = NotificationDispatch.objects.get(
                template__code="dataset_approved"
            )
            self.assertEqual(dispatch.status, NotificationDispatch.Status.PENDING)
            delay.assert_not_called()
        self.assertEqual(len(callbacks), 1)
        delay.assert_called_once()

    def test_TST_NOT_004_falha_do_broker_marca_failed_para_varredura(self) -> None:
        with patch(
            "notifications.services.send_notification_task.delay",
            side_effect=ConnectionError("broker down"),
        ):
            NotificationService()._enqueue(
                "dataset_approved",
                "candidate@example.com",
                {"protocol": "123"},
            )
        dispatch = NotificationDispatch.objects.get(template__code="dataset_approved")
        self.assertEqual(dispatch.status, NotificationDispatch.Status.FAILED)
        self.assertIn("broker down", dispatch.error_message or "")
        self.assertIsNotNone(dispatch.next_retry_at)

    def test_TST_NOT_005_varredura_reprocessa_failed_devida_e_pending_obsoleta(
        self,
    ) -> None:
        now = timezone.now()
        stale_pending = NotificationDispatch.objects.create(
            template=_template("dataset_approved"),
            recipient_email="stale@example.com",
            status=NotificationDispatch.Status.PENDING,
            payload={"schema_version": 1, "context": {}},
        )
        NotificationDispatch.objects.filter(pk=stale_pending.pk).update(
            created_at=now - timedelta(minutes=10)
        )
        fresh_pending = NotificationDispatch.objects.create(
            template=_template("dataset_approved"),
            recipient_email="pending@example.com",
            status=NotificationDispatch.Status.PENDING,
            payload={"schema_version": 1, "context": {}},
        )
        informative_stale = NotificationDispatch.objects.create(
            template=_template("application_submitted_candidate", mandatory=False),
            recipient_email="info@example.com",
            status=NotificationDispatch.Status.PENDING,
            payload={"schema_version": 1, "context": {}},
        )
        NotificationDispatch.objects.filter(pk=informative_stale.pk).update(
            created_at=now - timedelta(minutes=10)
        )
        future = NotificationDispatch.objects.create(
            template=_template("final_decision_not_approved"),
            recipient_email="future@example.com",
            status=NotificationDispatch.Status.FAILED,
            attempts=1,
            next_retry_at=now + timedelta(minutes=10),
            payload={"schema_version": 1, "context": {}},
        )
        due = NotificationDispatch.objects.create(
            template=_template("payment_confirmed"),
            recipient_email="due@example.com",
            status=NotificationDispatch.Status.FAILED,
            attempts=1,
            next_retry_at=now - timedelta(minutes=1),
            payload={"schema_version": 1, "context": {}},
        )

        with patch(
            "notifications.tasks.send_notification_task.delay"
        ) as mocked_delay:
            count = retry_pending_notification_dispatches_task()

        self.assertEqual(count, 2)
        self.assertEqual(
            sorted(
                call.kwargs["dispatch_id"]
                for call in mocked_delay.call_args_list
            ),
            sorted([stale_pending.pk, due.pk]),
        )
        for untouched in (fresh_pending, informative_stale, future):
            untouched.refresh_from_db()
            self.assertNotEqual(untouched.status, NotificationDispatch.Status.SENT)

    def test_TST_NOT_006_informativa_falha_sem_alerta_nem_retry(self) -> None:
        informative = NotificationDispatch.objects.create(
            template=_template("application_submitted_candidate", mandatory=False),
            recipient_email="candidate@example.com",
            status=NotificationDispatch.Status.PENDING,
            attempts=catalog.MAX_ATTEMPTS - 1,
            payload={"schema_version": 1, "context": {}},
        )
        with patch.object(
            EmailMessage, "send", side_effect=RuntimeError("SMTP down")
        ), patch.object(send_notification_task, "retry") as retry:
            send_notification_task(dispatch_id=informative.pk)

        retry.assert_not_called()
        informative.refresh_from_db()
        self.assertEqual(informative.status, NotificationDispatch.Status.FAILED)
        self.assertIsNone(informative.next_retry_at)
        self.assertEqual(
            [message for message in mail.outbox],
            [],
        )

    def test_TST_NOT_007_backoff_exponencial_respeita_teto(self) -> None:
        self.assertEqual(catalog.retry_backoff_seconds(1), 30)
        self.assertEqual(catalog.retry_backoff_seconds(2), 60)
        self.assertEqual(catalog.retry_backoff_seconds(3), 120)
        self.assertEqual(catalog.retry_backoff_seconds(4), 240)
        self.assertEqual(
            catalog.retry_backoff_seconds(20), catalog.BACKOFF_CAP_SECONDS
        )

    def test_TST_NOT_008_varredura_alerta_no_teto_sem_reenfileirar(self) -> None:
        now = timezone.now()
        exhausted = NotificationDispatch.objects.create(
            template=_template("payment_confirmed"),
            recipient_email="exhausted@example.com",
            status=NotificationDispatch.Status.PENDING,
            attempts=catalog.MAX_ATTEMPTS,
            payload={"schema_version": 1, "context": {}},
        )
        NotificationDispatch.objects.filter(pk=exhausted.pk).update(
            created_at=now - timedelta(minutes=10)
        )

        with patch(
            "notifications.tasks.send_notification_task.delay"
        ) as mocked_delay:
            first = retry_pending_notification_dispatches_task()
            second = retry_pending_notification_dispatches_task()

        mocked_delay.assert_not_called()
        self.assertEqual(first, 1)
        self.assertEqual(second, 0)
        exhausted.refresh_from_db()
        self.assertEqual(exhausted.status, NotificationDispatch.Status.FAILED)
        self.assertIsNone(exhausted.next_retry_at)
        self.assertTrue(exhausted.final_alert_sent)

        alerts = [
            message
            for message in mail.outbox
            if message.to == [settings.NOTIFICATION_CENTER_EMAIL]
        ]
        self.assertEqual(len(alerts), 1)
        body = alerts[0].body
        self.assertIn(str(exhausted.pk), body)
        self.assertIn("payment_confirmed", body)
        self.assertIn(str(catalog.MAX_ATTEMPTS), body)
        self.assertNotIn(exhausted.recipient_email, body)
