"""CTN-005 — Leitura docente registrada, monitorada e retida (RGN-002).

Cobre o registro de leitura na inscrição e no PDF, o alerta de enumeração sem
PII, o acesso restrito à listagem do log e a política de retenção/anonimização.
"""

from __future__ import annotations

from datetime import timedelta
from typing import cast
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth.models import Permission
from django.core import mail
from django.test import RequestFactory, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from applications.access_log import record_access, record_read_access
from applications.models import DataAccessLog, ServiceApplication
from applications.tasks import (
    clamp_retention_days,
    detect_teacher_enumeration_task,
    purge_data_access_logs_task,
)
from terms.models import AcademicTerm
from users.models import User


class TeacherReadLogTests(TestCase):
    def setUp(self) -> None:
        self.candidate = User.objects.create_user(
            username="ctn005-candidate",
            email="ctn005-candidate@example.com",
            password="pass",
        )
        self.teacher = User.objects.create_user(
            username="ctn005-teacher",
            email="ctn005-teacher@example.com",
            password="pass",
            role=User.Role.TEACHER,
        )
        self.administrator = User.objects.create_user(
            username="ctn005-admin",
            email="ctn005-admin@example.com",
            password="pass",
            role=User.Role.ADMINISTRATOR,
        )
        self.term = AcademicTerm.objects.create(year=2033, period="first")
        self.application = ServiceApplication.objects.create(
            term=self.term,
            owner=self.candidate,
            protocol="900000001",
            modality=ServiceApplication.Modality.PROJECT,
            researcher_name="Pesquisadora Leitura",
            contact_email="leitura@example.com",
        )

    def _request(self, user: User, path: str = "/inscricoes/900000001/"):
        request = RequestFactory().get(path, HTTP_USER_AGENT="test-agent/1.0")
        request.user = user
        return request

    def test_CTN_005_leitura_docente_registrada_em_inscricao_e_pdf(self) -> None:
        self.client.force_login(self.teacher)

        response = self.client.get(
            reverse("applications:detail", args=[self.application.protocol]),
            HTTP_USER_AGENT="ctn005-browser/1.0",
        )
        self.assertEqual(response.status_code, 200)
        detail_log = DataAccessLog.objects.get(
            actor=self.teacher, object_type="service_application"
        )
        self.assertEqual(detail_log.object_id, str(self.application.pk))
        self.assertIn(self.application.protocol, detail_log.path)
        self.assertIsNotNone(detail_log.ip_hash)
        self.assertIsNotNone(detail_log.user_agent_hash)
        self.assertNotIn("127.0.0.1", detail_log.ip_hash or "")
        self.assertNotIn("test-agent", detail_log.user_agent_hash or "")

        with patch(
            "documents.services.DocumentRenderingService.render_application_full_pdf",
            return_value=b"%PDF-1.4",
        ):
            pdf_response = self.client.get(
                reverse(
                    "documents:application_full_pdf",
                    args=[self.application.protocol],
                ),
                HTTP_USER_AGENT="ctn005-browser/1.0",
            )
        self.assertEqual(pdf_response.status_code, 200)
        self.assertTrue(
            DataAccessLog.objects.filter(
                actor=self.teacher,
                object_type="service_application_pdf",
                object_id=str(self.application.pk),
            ).exists()
        )

        scheduled_tasks = {
            item["task"] for item in settings.CELERY_BEAT_SCHEDULE.values()
        }
        self.assertIn(
            "applications.tasks.detect_teacher_enumeration_task", scheduled_tasks
        )
        self.assertIn(
            "applications.tasks.purge_data_access_logs_task", scheduled_tasks
        )

    @override_settings(
        TEACHER_READ_ALERT_THRESHOLD=2,
        TEACHER_READ_ALERT_WINDOW_HOURS=24,
        NOTIFICATION_CENTER_EMAIL="centro-cea@example.com",
    )
    def test_TST_PRV_005_alerta_de_enumeracao_sem_dados_pessoais(self) -> None:
        request = self._request(self.teacher)
        for index in range(3):
            record_read_access(
                actor=self.teacher,
                request=request,
                object_type="service_application",
                object_id=index,
                path=f"/inscricoes/{index}/",
            )

        alerts = detect_teacher_enumeration_task()

        self.assertEqual(alerts, 1)
        self.assertEqual(len(mail.outbox), 1)
        message = mail.outbox[0]
        self.assertEqual(message.to, ["centro-cea@example.com"])
        self.assertIn(f"actor_id: {self.teacher.pk}", message.body)
        self.assertIn("janela_horas: 24", message.body)
        self.assertIn("contagem: 3", message.body)
        self.assertIn("tipos_objeto: service_application", message.body)
        self.assertNotIn(self.teacher.email, message.body)
        self.assertNotIn(self.teacher.email, message.subject)
        self.assertNotIn(self.application.researcher_name, message.body)

    def test_TST_PRV_002_listagem_restrita_e_registra_consulta(self) -> None:
        permission = Permission.objects.get(
            content_type__app_label="applications",
            codename="view_dataaccesslog",
        )
        staff_auditor = User.objects.create_user(
            username="ctn005-auditor",
            email="ctn005-auditor@example.com",
            password="pass",
            is_staff=True,
        )
        staff_auditor.user_permissions.add(permission)
        staff_without_permission = User.objects.create_user(
            username="ctn005-staff-no-perm",
            email="ctn005-staff-no-perm@example.com",
            password="pass",
            is_staff=True,
        )
        url = reverse("applications:read_log_list")

        self.client.force_login(self.candidate)
        self.assertEqual(self.client.get(url).status_code, 403)

        self.client.force_login(staff_without_permission)
        self.assertEqual(self.client.get(url).status_code, 403)

        self.client.force_login(self.administrator)
        self.assertEqual(self.client.get(url).status_code, 200)
        self.assertTrue(
            DataAccessLog.objects.filter(
                actor=self.administrator, object_type="data_access_log"
            ).exists()
        )

        self.client.force_login(staff_auditor)
        self.assertEqual(self.client.get(url).status_code, 200)
        self.assertTrue(
            DataAccessLog.objects.filter(
                actor=staff_auditor, object_type="data_access_log"
            ).exists()
        )

    @override_settings(
        DATA_ACCESS_LOG_RETENTION_DAYS=180,
        DATA_ACCESS_LOG_ANONYMIZE_DAYS=30,
    )
    def test_TST_PRV_003_retencao_e_anonimizacao_do_log(self) -> None:
        request = self._request(self.teacher)
        recent = cast(
            DataAccessLog,
            record_access(
                actor=self.teacher,
                request=request,
                object_type="service_application",
                object_id="recent",
                force=True,
            ),
        )
        old_origin = cast(
            DataAccessLog,
            record_access(
                actor=self.teacher,
                request=request,
                object_type="service_application",
                object_id="old-origin",
                force=True,
            ),
        )
        expired = cast(
            DataAccessLog,
            record_access(
                actor=self.teacher,
                request=request,
                object_type="service_application",
                object_id="expired",
                force=True,
            ),
        )
        now = timezone.now()
        DataAccessLog.objects.filter(pk=old_origin.pk).update(
            created_at=now - timedelta(days=31)
        )
        DataAccessLog.objects.filter(pk=expired.pk).update(
            created_at=now - timedelta(days=181)
        )

        result = purge_data_access_logs_task()

        self.assertEqual(result["deleted"], 1)
        self.assertFalse(DataAccessLog.objects.filter(pk=expired.pk).exists())
        recent.refresh_from_db()
        old_origin.refresh_from_db()
        self.assertIsNotNone(recent.ip_hash)
        self.assertIsNone(old_origin.ip_hash)
        self.assertIsNone(old_origin.user_agent_hash)
        self.assertIsNotNone(old_origin.anonymized_at)

    def test_TST_PRV_004_retencao_respeita_limites_90_365(self) -> None:
        self.assertEqual(clamp_retention_days(10), 90)
        self.assertEqual(clamp_retention_days(180), 180)
        self.assertEqual(clamp_retention_days(999), 365)
        self.assertGreaterEqual(settings.DATA_ACCESS_LOG_RETENTION_DAYS, 90)
        self.assertLessEqual(settings.DATA_ACCESS_LOG_RETENTION_DAYS, 365)
