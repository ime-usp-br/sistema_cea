"""Isenção de taxas exclusiva do CEA (RN-028/AUD-SPEC-076).

Regras:
- apenas autoridade ``CEA`` (Secretaria/Administrador);
- percentual entre 0 e 100 OU valor absoluto positivo limitado ao valor base;
- incide sobre ``base_amount`` e preserva ``adjustment_amount``;
- reaplicar na mesma taxa atualiza o registro (idempotente);
- registro de auditoria com autoridade, responsável e justificativa.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.db import transaction

from applications.events import record_application_event

from .charges import cancel_open_charges
from .models import FeeRequirement, FeeWaiver


class WaiverError(ValueError):
    """Erro de domínio ao aplicar isenção."""


class FeeWaiverService:
    def apply_waiver(
        self,
        *,
        fee: FeeRequirement,
        authority: str,
        justification: str,
        actor: Any = None,
        percentage: Decimal | None = None,
        amount: Decimal | None = None,
    ) -> FeeWaiver:
        if authority != FeeWaiver.Authority.CEA:
            raise WaiverError("A isenção de taxa é exclusiva do CEA.")
        if not (justification or "").strip():
            raise WaiverError("A justificativa da isenção é obrigatória.")
        if (percentage is None) == (amount is None):
            raise WaiverError("Informe percentual OU valor absoluto (exclusivo).")
        if fee.is_paid:
            raise WaiverError("Taxa já paga não pode receber isenção.")

        base_amount = Decimal(fee.base_amount)
        adjustment = Decimal(fee.adjustment_amount)
        if percentage is not None:
            percentage = Decimal(percentage)
            if percentage < 0 or percentage > 100:
                raise WaiverError("O percentual deve estar entre 0 e 100.")
            waiver_value = (base_amount * percentage / Decimal("100")).quantize(
                Decimal("0.01")
            )
        else:
            if amount is None:
                raise WaiverError("Informe o valor absoluto da isenção.")
            amount = Decimal(amount)
            if amount < 0:
                raise WaiverError("O valor da isenção não pode ser negativo.")
            if amount > base_amount:
                raise WaiverError(
                    "O valor da isenção não pode exceder o valor base da taxa."
                )
            waiver_value = amount.quantize(Decimal("0.01"))

        new_amount = (base_amount - waiver_value + adjustment).quantize(
            Decimal("0.01")
        )
        if new_amount < 0:
            new_amount = Decimal("0.00")

        with transaction.atomic():
            cancel_open_charges(
                fee.application,
                actor=actor,
                reason="Isenção CEA concede baixa das cobranças em aberto.",
            )
            waiver, _created = FeeWaiver.objects.update_or_create(
                fee_requirement=fee,
                defaults={
                    "authority": FeeWaiver.Authority.CEA,
                    "percentage": percentage,
                    "amount": amount,
                    "justification": justification.strip(),
                    "granted_by": actor,
                },
            )
            fee.is_waived = True
            fee.waiver_reason = justification.strip()[:255]
            fee.amount = new_amount
            fee.save(
                update_fields=["is_waived", "waiver_reason", "amount", "updated_at"]
            )
            record_application_event(
                application=fee.application,
                event_code="fee.waiver_applied",
                actor=actor,
                description=f"Isenção CEA aplicada à taxa {fee.get_fee_type_display()}.",
                metadata={
                    "fee_requirement_id": fee.pk,
                    "waiver_id": waiver.pk,
                    "percentage": str(percentage) if percentage is not None else None,
                    "amount": str(amount) if amount is not None else None,
                    "new_amount": str(new_amount),
                },
            )
        return waiver
