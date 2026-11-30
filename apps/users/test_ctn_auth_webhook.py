"""CTN-025 — autenticação, webhook e link de redefinição (DTC-010).

Cobre o redirecionamento aberto via ``next``, o webhook recusado antes de
ler/persistir o payload, o limite de corpo e o link de reset montado a partir
de ``APP_URL``.
"""

from __future__ import annotations

from unittest.mock import patch

from core.urls import _admin_login_redirect
from django.contrib.sessions.backends.db import SessionStore
from django.core import mail
from django.test import RequestFactory, TestCase, override_settings
from django.urls import reverse

from pix.models import PixWebhookEvent
from users.senhaunica import safe_next_url

_SENHAUNICA_TEST_SETTINGS = {
    "SENHAUNICA_KEY": "key",
    "SENHAUNICA_SECRET": "secret",
    "SENHAUNICA_OAUTH_BASE_URL": "http://senhaunica-faker:3141/wsusuario/oauth",
}


class SafeNextUrlTests(TestCase):
    def setUp(self) -> None:
        self.request = RequestFactory().get("/")
        self.request.session = SessionStore()

    def test_CTN_025_rejeita_next_absoluto_e_esquema_relativo(self) -> None:
        for dangerous in (
            "//host-externo.example",
            "\\\\host-externo.example",
            "https://host-externo.example/painel",
            "http://host-externo.example/painel",
        ):
            with self.subTest(next=dangerous):
                self.assertEqual(safe_next_url(self.request, dangerous), "")

    def test_CTN_025_aceita_caminho_local(self) -> None:
        self.assertEqual(safe_next_url(self.request, "/painel/"), "/painel/")

    @override_settings(**_SENHAUNICA_TEST_SETTINGS)
    def test_CTN_025_login_nao_guarda_next_externo_na_sessao(self) -> None:
        with patch(
            "users.senhaunica.SenhaUnicaClient.fetch_request_token",
            return_value={
                "oauth_token": "request-token",
                "oauth_token_secret": "request-secret",
            },
        ):
            response = self.client.get(
                reverse("users:senhaunica_login"),
                {"next": "//host-externo.example"},
            )
        self.assertEqual(response.status_code, 302)
        self.assertNotIn("post_login_redirect", self.client.session)

    @override_settings(**_SENHAUNICA_TEST_SETTINGS)
    def test_CTN_025_login_guarda_next_local_na_sessao(self) -> None:
        with patch(
            "users.senhaunica.SenhaUnicaClient.fetch_request_token",
            return_value={
                "oauth_token": "request-token",
                "oauth_token_secret": "request-secret",
            },
        ):
            response = self.client.get(
                reverse("users:senhaunica_login"), {"next": "/painel/"}
            )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.client.session["post_login_redirect"], "/painel/")

    def test_CTN_025_admin_login_nao_guarda_next_externo(self) -> None:
        request = RequestFactory().get(
            "/admin/login/", {"next": "\\\\host-externo.example"}
        )
        request.session = SessionStore()
        response = _admin_login_redirect(request)
        self.assertEqual(response.status_code, 302)
        self.assertNotIn("post_login_redirect", request.session)


@override_settings(PIX_WEBHOOK_TOKEN="teste-token")
class PixWebhookAuthTests(TestCase):
    def test_CTN_025_webhook_sem_token_recusado_sem_persistir(self) -> None:
        response = self.client.post(
            "/webhooks/pix/",
            data={"idfpix": "pix-sem-token", "status": "Pago", "valor": "140,00"},
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 401)
        self.assertEqual(PixWebhookEvent.objects.count(), 0)

    @override_settings(PIX_WEBHOOK_MAX_BODY_BYTES=16)
    def test_CTN_025_webhook_corpo_acima_do_limite_recusado(self) -> None:
        response = self.client.post(
            "/webhooks/pix/",
            data={"idfpix": "pix-grande", "status": "Pago", "valor": "140,00"},
            content_type="application/json",
            HTTP_X_TOKEN="teste-token",
        )
        self.assertEqual(response.status_code, 413)
        self.assertEqual(PixWebhookEvent.objects.count(), 0)


@override_settings(
    APP_URL="https://cea.example.org",
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
)
class PasswordResetAppUrlTests(TestCase):
    def test_CTN_025_reset_usa_app_url(self) -> None:
        from users.models import User

        user = User.objects.create_user(
            username="reset_app_url@example.com",
            email="reset_app_url@example.com",
            password="senha-forte-123",
        )
        response = self.client.post(
            reverse("password_reset"), {"email": user.email}
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(len(mail.outbox), 1)
        body = mail.outbox[0].body
        self.assertIn("https://cea.example.org/auth/reset/", body)
        self.assertNotIn("://testserver/auth/reset/", body)
