"""CTN-014 — postura de segurança institucional (RGN-011 / RRS-002)."""

from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.admin.sites import AdminSite
from django.core import mail
from django.core.management import call_command
from django.core.management.base import CommandError
from django.http import HttpResponse
from django.test import RequestFactory, TestCase, override_settings
from django.utils import timezone

from users.admin import SecurityAccessLogAdmin
from users.backends import CustomSenhaUnicaBackend
from users.middleware import SecurityAccessLogMiddleware
from users.models import AdminCodpesApproval, SecurityAccessLog, User
from users.security import hash_token
from users.tasks import purge_security_access_logs_task

TARGET_CODPES = 555000
APPROVER_CODPES = 999000
TOKEN = "out-of-band-super-secret"


class _Request:
    def build_absolute_uri(self, url: str) -> str:
        return f"http://test/{url}"


@override_settings(
    SENHAUNICA_KEY="key",
    SENHAUNICA_SECRET="secret",
    SENHAUNICA_CALLBACK_ID="cb",
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    NOTIFICATION_CENTER_EMAIL="cea@example.com",
    ADMIN_CODPES_APPROVAL_TOKEN_HASH=hash_token(TOKEN),
)
class AdminPromotionSecurityTests(TestCase):
    def _create_approver(self, codpes: int = APPROVER_CODPES) -> User:
        return User.objects.create_user(
            username=f"admin-{codpes}",
            email=f"admin-{codpes}@example.com",
            codpes=codpes,
            role=User.Role.ADMINISTRATOR,
            is_staff=True,
            is_superuser=True,
            is_email_verified=True,
        )

    def _login(self, codpes: int = TARGET_CODPES, email: str = "alvo@example.com"):
        info = {
            "loginUsuario": str(codpes),
            "nomeUsuario": "Conta Alvo",
            "emailPrincipalUsuario": email,
        }
        with (
            patch(
                "users.senhaunica.SenhaUnicaClient.fetch_access_token",
                return_value={"oauth_token": "t", "oauth_token_secret": "s"},
            ),
            patch(
                "users.senhaunica.SenhaUnicaClient.get_user_info",
                return_value=info,
            ),
        ):
            return CustomSenhaUnicaBackend().authenticate(
                _Request(),
                oauth_token="tok",
                oauth_verifier="ver",
                oauth_token_secret="sec",
            )

    @override_settings(ADMIN_CODPES=frozenset({TARGET_CODPES}))
    def test_TST_SEC_001_login_com_codpes_na_env_sem_aprovacao_nao_promove(
        self,
    ) -> None:
        user = self._login()

        self.assertIsNotNone(user)
        assert user is not None
        user.refresh_from_db()
        self.assertEqual(user.role, User.Role.CANDIDATE)
        self.assertFalse(user.is_staff)
        self.assertFalse(user.is_superuser)
        denied = SecurityAccessLog.objects.get(
            event=SecurityAccessLog.Event.PROMOTION_DENIED,
            codpes=TARGET_CODPES,
        )
        self.assertEqual(denied.actor_id, user.pk)
        self.assertTrue(
            any("Promoção de administrador negada" in m.subject for m in mail.outbox)
        )

    @override_settings(ADMIN_CODPES=frozenset({TARGET_CODPES}))
    def test_TST_SEC_002_login_com_aprovacao_ativa_promove_e_registra(self) -> None:
        self._create_approver()
        call_command(
            "approve_admin_codpes_change",
            "--codpes",
            str(TARGET_CODPES),
            "--approver",
            f"admin-{APPROVER_CODPES}",
            "--second-factor-kind",
            "out_of_band",
            "--second-factor-token",
            TOKEN,
        )
        approval = AdminCodpesApproval.objects.get(codpes=TARGET_CODPES)
        self.assertEqual(approval.approver.codpes, APPROVER_CODPES)
        self.assertEqual(approval.second_factor_kind, "out_of_band")
        self.assertEqual(approval.second_factor_hash, hash_token(TOKEN))
        self.assertGreater(approval.expires_at, timezone.now())

        user = self._login()

        self.assertIsNotNone(user)
        assert user is not None
        user.refresh_from_db()
        self.assertEqual(user.role, User.Role.ADMINISTRATOR)
        self.assertTrue(user.is_staff)
        self.assertTrue(user.is_superuser)
        self.assertTrue(
            SecurityAccessLog.objects.filter(
                event=SecurityAccessLog.Event.PROMOTION_GRANTED,
                codpes=TARGET_CODPES,
                actor=user,
            ).exists()
        )
        self.assertTrue(
            SecurityAccessLog.objects.filter(
                event=SecurityAccessLog.Event.APPROVAL_CREATED,
                codpes=TARGET_CODPES,
            ).exists()
        )

    def test_TST_SEC_003_security_access_log_retencao_e_acesso(self) -> None:
        admin_user = self._create_approver()
        secretariat = User.objects.create_user(
            username="sec-log",
            email="sec-log@example.com",
            role=User.Role.SECRETARIAT,
            is_email_verified=True,
        )
        old = SecurityAccessLog.objects.create(
            actor=admin_user,
            event=SecurityAccessLog.Event.PRIVILEGED_ACCESS,
            codpes=APPROVER_CODPES,
            created_at=timezone.now() - timedelta(days=366),
        )
        recent = SecurityAccessLog.objects.create(
            actor=admin_user,
            event=SecurityAccessLog.Event.PRIVILEGED_ACCESS,
            codpes=APPROVER_CODPES,
        )

        purge_security_access_logs_task()

        self.assertFalse(SecurityAccessLog.objects.filter(pk=old.pk).exists())
        self.assertTrue(SecurityAccessLog.objects.filter(pk=recent.pk).exists())

        model_admin = SecurityAccessLogAdmin(SecurityAccessLog, AdminSite())
        admin_request = SimpleNamespace(user=admin_user)
        secretariat_request = SimpleNamespace(user=secretariat)
        self.assertTrue(model_admin.has_module_permission(admin_request))
        self.assertTrue(model_admin.has_view_permission(admin_request))
        self.assertFalse(model_admin.has_module_permission(secretariat_request))
        self.assertFalse(model_admin.has_view_permission(secretariat_request))
        self.assertFalse(model_admin.has_add_permission(admin_request))
        self.assertFalse(model_admin.has_change_permission(admin_request))
        self.assertFalse(model_admin.has_delete_permission(admin_request))

    # TST-SEC-004
    def test_TST_SEC_004_out_of_band_exige_token_configurado_e_valido(self) -> None:
        self._create_approver()
        with self.assertRaises(CommandError):
            call_command(
                "approve_admin_codpes_change",
                "--codpes",
                str(TARGET_CODPES),
                "--approver",
                f"admin-{APPROVER_CODPES}",
                "--second-factor-kind",
                "out_of_band",
                "--second-factor-token",
                "token-errado",
            )
        self.assertFalse(AdminCodpesApproval.objects.exists())

    # TST-SEC-005
    def test_TST_SEC_005_admin_token_e_de_uso_unico(self) -> None:
        self._create_approver()
        kwargs = {
            "codpes": str(TARGET_CODPES + 1),
            "approver": f"admin-{APPROVER_CODPES}",
            "second_factor_kind": "admin_token",
            "second_factor_token": "token-unico-123",
        }
        call_command(
            "approve_admin_codpes_change",
            f"--codpes={kwargs['codpes']}",
            f"--approver={kwargs['approver']}",
            f"--second-factor-kind={kwargs['second_factor_kind']}",
            f"--second-factor-token={kwargs['second_factor_token']}",
        )
        with self.assertRaises(CommandError):
            call_command(
                "approve_admin_codpes_change",
                f"--codpes={TARGET_CODPES + 2}",
                f"--approver={kwargs['approver']}",
                f"--second-factor-kind={kwargs['second_factor_kind']}",
                f"--second-factor-token={kwargs['second_factor_token']}",
            )

    # TST-SEC-006
    def test_TST_SEC_006_aprovador_deve_ser_distinto_do_promovido(self) -> None:
        approver = self._create_approver(codpes=TARGET_CODPES)
        with self.assertRaises(CommandError):
            call_command(
                "approve_admin_codpes_change",
                f"--codpes={TARGET_CODPES}",
                f"--approver={approver.username}",
                "--second-factor-kind=admin_signature",
                "--second-factor-token=assinatura",
            )


@override_settings(
    SENHAUNICA_KEY="key",
    SENHAUNICA_SECRET="secret",
    SENHAUNICA_CALLBACK_ID="cb",
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    NOTIFICATION_CENTER_EMAIL="cea@example.com",
    ADMIN_CODPES_APPROVAL_TOKEN_HASH=hash_token(TOKEN),
)
class InstitutionalSecurityCommandTests(TestCase):
    def _admin(self, codpes: int = APPROVER_CODPES) -> User:
        return User.objects.create_user(
            username=f"aprovador-{codpes}",
            email=f"aprovador-{codpes}@example.com",
            codpes=codpes,
            role=User.Role.ADMINISTRATOR,
            is_staff=True,
            is_superuser=True,
            is_email_verified=True,
        )

    def _approve(self, codpes: int = TARGET_CODPES) -> AdminCodpesApproval:
        call_command(
            "approve_admin_codpes_change",
            f"--codpes={codpes}",
            f"--approver={self._admin().username}",
            "--second-factor-kind=out_of_band",
            f"--second-factor-token={TOKEN}",
        )
        return AdminCodpesApproval.objects.get(codpes=codpes)

    @override_settings(
        APP_ENV="dev",
        ADMIN_CODPES=frozenset(),
        SYNTHETIC_USER_EMAIL_ALLOWLIST=frozenset({"example.com"}),
        ALLOW_REAL_DATA_IN_PUBLIC_ENV=False,
    )
    def test_CTN_014_ambiente_publico_apenas_dados_sinteticos(self) -> None:
        User.objects.create_user(
            username="sintetico",
            email="sintetico@example.com",
            is_email_verified=True,
        )
        call_command("verify_institutional_security")

        User.objects.create_user(
            username="real",
            email="pessoa@usp.br",
            is_email_verified=True,
        )
        with self.assertRaises(CommandError) as caught:
            call_command("verify_institutional_security")
        self.assertIn("allowlist sintética", str(caught.exception))

    # TST-SEC-007
    @override_settings(
        APP_ENV="dev",
        ADMIN_CODPES=frozenset(),
        SYNTHETIC_USER_EMAIL_ALLOWLIST=frozenset({"example.com"}),
        SYNTHETIC_USER_CODPES=frozenset(),
        ALLOW_REAL_DATA_IN_PUBLIC_ENV=False,
    )
    def test_TST_SEC_007_usuario_sem_email_nao_escapa_da_allowlist_sintetica(
        self,
    ) -> None:
        # FIS-001: e-mail vazio não pode ser excluído da checagem sintética.
        # ``email=None`` não é persistível (campo NOT NULL); o caso vazio é o
        # alcançável no schema e precisa falhar em ambiente público.
        User.objects.create_user(
            username="sem-email",
            email="",
            codpes=123456,
            is_email_verified=True,
        )
        with self.assertRaises(CommandError) as caught:
            call_command("verify_institutional_security")
        self.assertIn("allowlist sintética", str(caught.exception))

        # Usuário com e-mail vazio explicitamente allowlisted por codpes passa.
        call_command(
            "verify_institutional_security",
            "--no-synthetic-check",
        )
        with override_settings(
            SYNTHETIC_USER_CODPES=frozenset({123456})
        ):
            call_command("verify_institutional_security")

    @override_settings(
        APP_ENV="dev",
        ADMIN_CODPES=frozenset({TARGET_CODPES}),
        SYNTHETIC_USER_EMAIL_ALLOWLIST=frozenset({"example.com"}),
    )
    def test_CTN_014_mudanca_admin_codpes_sem_aprovacao_falha_e_com_aprovacao_passa(
        self,
    ) -> None:
        with self.assertRaises(CommandError) as caught:
            call_command(
                "verify_institutional_security", "--no-synthetic-check"
            )
        self.assertIn("AdminCodpesApproval", str(caught.exception))

        self._approve()

        call_command("verify_institutional_security", "--no-synthetic-check")
        self.assertTrue(
            SecurityAccessLog.objects.filter(
                event=SecurityAccessLog.Event.BOOT_VERIFIED
            ).exists()
        )

    @override_settings(
        APP_ENV="test",
        ADMIN_CODPES=frozenset(),
        SECURITY_PRIVILEGED_ACCESS_ALERT_THRESHOLD=2,
        SECURITY_PRIVILEGED_ACCESS_WINDOW_SECONDS=300,
    )
    def test_CTN_014_acesso_privilegiado_gera_log_e_alerta_anomalo(self) -> None:
        admin_user = self._admin()
        middleware = SecurityAccessLogMiddleware(lambda request: HttpResponse("ok"))
        factory = RequestFactory()

        for _ in range(2):
            request = factory.get("/inscricoes/")
            request.user = admin_user
            middleware(request)

        self.assertEqual(
            SecurityAccessLog.objects.filter(
                actor=admin_user,
                event=SecurityAccessLog.Event.PRIVILEGED_ACCESS,
            ).count(),
            2,
        )
        self.assertTrue(
            SecurityAccessLog.objects.filter(
                actor=admin_user,
                event=SecurityAccessLog.Event.ANOMALOUS_ACCESS,
            ).exists()
        )
        self.assertTrue(
            any("Acesso privilegiado anômalo" in m.subject for m in mail.outbox)
        )
