"""Apresentação central de cobrança (rótulos de situação da taxa).

Fonte única do texto exibido em telas, PDFs e relatórios, evitando divergência
entre módulos (RN financeiro/P0-4).
"""

from __future__ import annotations

from .models import FeeRequirement, PaymentInstrument


def fee_status_label(fee: FeeRequirement) -> str:
    """Rótulo de situação da taxa no vocabulário do legado."""
    if fee.is_waived:
        return "Dispensada"
    if fee.is_paid:
        return "Pago"
    instruments = list(fee.payment_instruments.all())
    if any(
        item.state
        in (PaymentInstrument.State.PAID, PaymentInstrument.State.MANUAL_CONFIRMED)
        for item in instruments
    ):
        return "Pago"
    if any(
        item.state in (PaymentInstrument.State.ACTIVE, PaymentInstrument.State.CREATED)
        for item in instruments
    ):
        return "Emitido"
    if instruments:
        return "Cancelado"
    return "Não Emitido"
