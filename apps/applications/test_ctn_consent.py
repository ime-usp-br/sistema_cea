"""CTN-015: uso didático com base legal distinta e transparência (RGN-012)."""

from __future__ import annotations

import hashlib

from django.test import TestCase
from django.urls import reverse

from applications.consent import (
    DATA_USE_AUTHORIZATION_HASH,
    DATA_USE_AUTHORIZATION_TEXT,
    DATA_USE_AUTHORIZATION_VERSION,
    DATA_USE_LEGAL_BASIS,
)
from applications.factories import build_valid_form_payload
from applications.models import ServiceApplication
from terms.factories import AcademicTermFactory
from users.factories import UserFactory


class ConsentTransparencyTests(TestCase):
    def setUp(self) -> None:
        self.term = AcademicTermFactory.create()
        self.user = UserFactory.create()
        self.client.force_login(self.user)

    def test_CTN_015_uso_didatico_com_base_legal_distinta_e_transparencia(
        self,
    ) -> None:
        # 1) A autorização continua obrigatória para concluir a inscrição.
        payload = build_valid_form_payload(
            modality="consultation", term_pk=self.term.pk
        )
        payload.pop("data_use_authorization_accepted")
        response = self.client.post(reverse("applications:create"), payload)
        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response, "A autorização de uso dos dados é obrigatória."
        )
        self.assertFalse(ServiceApplication.objects.exists())

        # 2) O formulário declara a finalidade didática e a base legal distinta.
        form_page = self.client.get(reverse("applications:create"))
        self.assertContains(form_page, DATA_USE_LEGAL_BASIS)
        self.assertContains(form_page, DATA_USE_AUTHORIZATION_VERSION)
        self.assertContains(form_page, "distinta do consentimento")

        # 3) Inscrição concluída persiste versão, hash e base legal.
        payload = build_valid_form_payload(
            modality="consultation", term_pk=self.term.pk
        )
        response = self.client.post(reverse("applications:create"), payload)
        self.assertEqual(response.status_code, 302)

        application = ServiceApplication.objects.get()
        self.assertTrue(application.data_use_authorization_accepted)
        self.assertIsNotNone(application.data_use_authorization_accepted_at)
        self.assertEqual(
            application.data_use_authorization_version,
            DATA_USE_AUTHORIZATION_VERSION,
        )
        expected_hash = hashlib.sha256(
            DATA_USE_AUTHORIZATION_TEXT.encode("utf-8")
        ).hexdigest()
        self.assertEqual(
            application.data_use_authorization_hash, expected_hash
        )
        self.assertEqual(
            application.data_use_authorization_hash,
            DATA_USE_AUTHORIZATION_HASH,
        )
        self.assertEqual(
            application.data_use_legal_basis, DATA_USE_LEGAL_BASIS
        )
        self.assertIn("LGPD", application.data_use_legal_basis or "")
        self.assertNotEqual(
            application.data_use_legal_basis, DATA_USE_AUTHORIZATION_TEXT
        )

        # 4) O Aviso de Privacidade declara finalidade e base legal distinta.
        privacy = self.client.get(reverse("privacy"))
        self.assertEqual(privacy.status_code, 200)
        self.assertContains(privacy, "Uso didático e científico")
        self.assertContains(
            privacy,
            "§ 3º, da Lei nº 13.709/2018 (LGPD)",
        )
        self.assertContains(privacy, "não se apoia em consentimento")
        self.assertContains(privacy, "citação explícita da fonte")
