from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from django.conf import settings


class PayerConfigurationError(RuntimeError):
    """Configuração institucional ausente ou inválida para o pagador."""


@dataclass(frozen=True)
class PayerData:
    """Dados do pagador enviados aos gateways de Pix e boleto."""

    person_type: str
    tax_id: str
    name: str
    is_institution: bool = False


def _only_digits(value: Any) -> str:
    return "".join(ch for ch in str(value or "") if ch.isdigit())


def _institution_payer() -> PayerData:
    tax_id = _only_digits(getattr(settings, "PAYMENT_FOREIGNER_CNPJ", ""))
    if len(tax_id) != 14:
        raise PayerConfigurationError(
            "CNPJ institucional para pagamento de estrangeiro não configurado."
        )
    name = str(getattr(settings, "PAYMENT_FOREIGNER_NAME", "") or "").strip()
    if not name:
        raise PayerConfigurationError(
            "Nome institucional para pagamento de estrangeiro não configurado."
        )
    return PayerData(
        person_type="PJ",
        tax_id=tax_id,
        name=name,
        is_institution=True,
    )


def resolve_payer(application: Any) -> PayerData:
    """Resolve o pagador da inscrição.

    Para candidatos estrangeiros sem CPF brasileiro (e sem documento em
    ``application.tax_id``/``owner.tax_id``), usa o CNPJ institucional do
    IME-USP como pagador PJ, permitindo gerar Pix e boleto.
    """
    tax_id = getattr(application, "tax_id", "") or ""
    if not tax_id and getattr(application, "owner_id", None) is not None:
        owner = getattr(application, "owner", None)
        tax_id = getattr(owner, "tax_id", "") or ""
    digits = _only_digits(tax_id)
    if (
        not digits
        and getattr(application, "is_foreigner_without_cpf", False)
    ):
        return _institution_payer()
    return PayerData(
        person_type="PJ" if len(digits) > 11 else "PF",
        tax_id=digits,
        name=str(getattr(application, "researcher_name", "") or ""),
    )
