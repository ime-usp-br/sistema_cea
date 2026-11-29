"""Isenção integral de taxas exclusiva do CEA (INV-001/RGN-003/CTN-001).

Regras:
- apenas autoridade ``CEA`` (Secretaria/Administrador);
- isenção sempre integral: ``amount = 0,00`` e ``is_waived = True``;
- percentual ou valor absoluto residual é recusado;
- opera apenas sobre a taxa isenta, sem afetar as demais cobranças;
- exige ausência de conflito de interesse (dono/submissor da inscrição);
- registro de auditoria com autoridade, responsável e justificativa.

Consistência transacional: o I/O de gateway (cancelamento de boleto) é
executado **fora** de ``transaction.atomic()`` e é *best-effort*, restrito aos
instrumentos ``created``/``active``. A baixa local usa comparação-e-troca
(CAS) sobre os IDs lidos na transação: se uma confirmação de pagamento
concorrente mudar o estado de qualquer instrumento, a baixa falha com
:class:`ChargeCancelError`, a isenção aborta com ``WaiverError`` e nenhum
pagamento confirmado é sobrescrito. A atualização da taxa, o registro
``FeeWaiver``, o recalculo do ``payment_state`` e o evento
``fee.waiver_applied`` ocorrem na mesma transação. Repetir a concessão na mesma
taxa é idempotente (atualiza o registro existente).
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.core.exceptions import PermissionDenied
from django.db import transaction

from applications.events import record_application_event
from users.models import User
from users.permissions import assert_no_conflict_of_interest

from .charges import ChargeCancelError, cancel_open_charges
from .models import FeeRequirement, FeeWaiver, PaymentInstrument
from .services import cancel_external_charge, refresh_payment_state


class WaiverError(ValueError):
    """Erro de domínio ao aplicar isenção."""


_ALLOWED_ROLES = frozenset({User.Role.SECRETARIAT, User.Role.ADMINISTRATOR})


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
        if percentage is not None:
            raise WaiverError(
                "A isenção de taxa é sempre integral; desconto percentual não é permitido."
            )

        full_amount = (
            Decimal(fee.base_amount) + Decimal(fee.adjustment_amount)
        ).quantize(Decimal("0.01"))
        if full_amount < 0:
            raise WaiverError("O valor integral da taxa não pode ser negativo.")
        if amount is not None:
            informed = Decimal(amount).quantize(Decimal("0.01"))
            if informed != full_amount:
                raise WaiverError(
                    "A isenção de taxa é sempre integral; valores parciais são recusados."
                )

        if actor is None:
            raise WaiverError("O responsável pela isenção é obrigatório.")
        if not getattr(actor, "is_authenticated", False):
            raise PermissionDenied("É necessário estar autenticado para conceder isenção.")
        assert_no_conflict_of_interest(actor, application=fee.application)
        if not getattr(actor, "is_superuser", False) and getattr(actor, "role", None) not in _ALLOWED_ROLES:
            raise PermissionDenied(
                "A isenção de taxa é exclusiva da Secretaria ou do Administrador."
            )

        if fee.is_paid:
            raise WaiverError("Taxa já paga não pode receber isenção.")
        if fee.is_canceled:
            raise WaiverError("Taxa cancelada não pode receber isenção.")

        # Fase 1 — I/O de gateway fora de transação (best-effort), restrito aos
        # instrumentos ainda abertos (mesmo recorte da baixa local).
        open_instrument_ids = list(
            fee.payment_instruments.filter(
                state__in=[
                    PaymentInstrument.State.CREATED,
                    PaymentInstrument.State.ACTIVE,
                ]
            ).values_list("pk", flat=True)
        )
        for instrument in fee.payment_instruments.filter(
            pk__in=open_instrument_ids
        ):
            cancel_external_charge(instrument, persist_local=False)

        # Fase 2 — gravação local atômica e restrita à taxa isenta.
        with transaction.atomic():
            locked = FeeRequirement.objects.select_for_update().get(pk=fee.pk)
            if locked.is_canceled:
                raise WaiverError("Taxa cancelada não pode receber isenção.")
            # Recheck de elegibilidade na transação. A baixa abaixo usa CAS
            # sobre os IDs lidos aqui: se uma confirmação de pagamento
            # concorrente mudar qualquer linha, a baixa falha e aborta tudo.
            expected_open_ids = list(
                PaymentInstrument.objects.filter(
                    fee_requirement=locked,
                    state__in=[
                        PaymentInstrument.State.CREATED,
                        PaymentInstrument.State.ACTIVE,
                    ],
                ).values_list("pk", flat=True)
            )
            if locked.is_paid:
                raise WaiverError("Taxa já paga não pode receber isenção.")
            try:
                cancel_open_charges(
                    locked.application,
                    actor=actor,
                    reason="Isenção CEA concede baixa das cobranças em aberto.",
                    fees=[locked],
                    cancel_external=False,
                    expected_open_ids=expected_open_ids,
                )
            except ChargeCancelError as exc:
                raise WaiverError(str(exc)) from exc
            # Recheck final com leitura de bloqueio: enxerga o estado mais
            # recente confirmado e aborta se um pagamento entrou na janela.
            if (
                PaymentInstrument.objects.select_for_update()
                .filter(
                    fee_requirement=locked,
                    state__in=[
                        PaymentInstrument.State.PAID,
                        PaymentInstrument.State.MANUAL_CONFIRMED,
                    ],
                )
                .exists()
            ):
                raise WaiverError(
                    "Uma confirmação de pagamento concorrente foi registrada; "
                    "a isenção foi abortada."
                )
            waiver, _created = FeeWaiver.objects.update_or_create(
                fee_requirement=locked,
                defaults={
                    "authority": FeeWaiver.Authority.CEA,
                    "percentage": None,
                    "amount": full_amount,
                    "justification": justification.strip(),
                    "granted_by": actor,
                },
            )
            locked.is_waived = True
            locked.waiver_reason = justification.strip()[:255]
            locked.amount = Decimal("0.00")
            locked.save(
                update_fields=["is_waived", "waiver_reason", "amount", "updated_at"]
            )
            application = locked.application
            previous_state = application.payment_state
            if refresh_payment_state(application) != previous_state:
                application.save(update_fields=["payment_state", "updated_at"])
            record_application_event(
                application=application,
                event_code="fee.waiver_applied",
                actor=actor,
                description=f"Isenção CEA integral aplicada à taxa {locked.get_fee_type_display()}.",
                metadata={
                    "fee_requirement_id": locked.pk,
                    "waiver_id": waiver.pk,
                    "amount": str(full_amount),
                    "new_amount": "0.00",
                },
            )
        return waiver
