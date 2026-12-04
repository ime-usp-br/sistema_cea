"""Testes do resolvedor de pagador (Pix/boleto, incluindo estrangeiro)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from django.test import SimpleTestCase, override_settings

from payments.payer import (
    PayerConfigurationError,
    PayerData,
    resolve_payer,
)


def _application(**overrides: Any) -> SimpleNamespace:
    data: dict[str, Any] = {
        "tax_id": "",
        "owner_id": None,
        "owner": None,
        "is_foreigner_without_cpf": False,
        "researcher_name": "Pesquisador Exemplo",
    }
    data.update(overrides)
    return SimpleNamespace(**data)


class ResolvePayerTests(SimpleTestCase):
    # TST-PAYER-001
    def test_TST_PAYER_001_usa_cpf_do_candidato_como_pf(self) -> None:
        payer = resolve_payer(_application(tax_id="123.456.789-09"))

        self.assertEqual(
            payer,
            PayerData(
                person_type="PF",
                tax_id="12345678909",
                name="Pesquisador Exemplo",
            ),
        )
        self.assertFalse(payer.is_institution)

    # TST-PAYER-002
    def test_TST_PAYER_002_usa_cnpj_do_candidato_como_pj(self) -> None:
        payer = resolve_payer(_application(tax_id="12.345.678/0001-90"))

        self.assertEqual(payer.person_type, "PJ")
        self.assertEqual(payer.tax_id, "12345678000190")
        self.assertFalse(payer.is_institution)

    # TST-PAYER-003
    def test_TST_PAYER_003_cai_para_documento_do_owner(self) -> None:
        owner = SimpleNamespace(tax_id="987.654.321-00")

        payer = resolve_payer(_application(owner_id=1, owner=owner))

        self.assertEqual(payer.tax_id, "98765432100")
        self.assertEqual(payer.person_type, "PF")

    # TST-PAYER-004
    def test_TST_PAYER_004_sem_documento_nao_estrangeiro(self) -> None:
        payer = resolve_payer(_application(tax_id=None))

        self.assertEqual(
            payer,
            PayerData(
                person_type="PF",
                tax_id="",
                name="Pesquisador Exemplo",
            ),
        )

    @override_settings(
        PAYMENT_FOREIGNER_CNPJ="63.025.530/0008-80",
        PAYMENT_FOREIGNER_NAME="IME-USP",
    )
    # TST-PAYER-005
    def test_TST_PAYER_005_estrangeiro_sem_cpf_usa_cnpj_institucional(
        self,
    ) -> None:
        payer = resolve_payer(_application(is_foreigner_without_cpf=True))

        self.assertEqual(
            payer,
            PayerData(
                person_type="PJ",
                tax_id="63025530000880",
                name="IME-USP",
                is_institution=True,
            ),
        )

    @override_settings(
        PAYMENT_FOREIGNER_CNPJ="123",
        PAYMENT_FOREIGNER_NAME="IME-USP",
    )
    # TST-PAYER-006
    def test_TST_PAYER_006_cnpj_institucional_invalido_falha(self) -> None:
        with self.assertRaises(PayerConfigurationError):
            resolve_payer(_application(is_foreigner_without_cpf=True))

    @override_settings(
        PAYMENT_FOREIGNER_CNPJ="63025530000880",
        PAYMENT_FOREIGNER_NAME="   ",
    )
    # TST-PAYER-007
    def test_TST_PAYER_007_nome_institucional_ausente_falha(self) -> None:
        with self.assertRaises(PayerConfigurationError):
            resolve_payer(_application(is_foreigner_without_cpf=True))

    @override_settings(
        PAYMENT_FOREIGNER_CNPJ="63025530000880",
        PAYMENT_FOREIGNER_NAME="IME-USP",
    )
    # TST-PAYER-008
    def test_TST_PAYER_008_estrangeiro_com_cpf_nao_usa_institucional(
        self,
    ) -> None:
        payer = resolve_payer(
            _application(tax_id="12345678909", is_foreigner_without_cpf=True)
        )

        self.assertFalse(payer.is_institution)
        self.assertEqual(payer.person_type, "PF")
        self.assertEqual(payer.tax_id, "12345678909")
