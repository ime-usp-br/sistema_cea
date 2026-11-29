"""Cancelamento de cobranças em aberto (RN-012/RN-013/RN-018/RN-030).

Concentra a baixa segura de instrumentos ``created``/``active`` usada pelo
Cancelamento formal, pela Lixeira, pelo Parecer Final ``not_approved`` e pelas
conversões de modalidade. A verificação do boleto segue o ``RN-018``: quando o
gateway indica pagamento (``P``) ou dúvida (``E``/``V`` sem confirmação de
cancelamento), a operação é abortada e o caso vai para revisão.
"""

from __future__ import annotations

import contextlib
from typing import Any

from django.db import transaction
from django.utils import timezone

from applications.events import record_application_event
from applications.models import ServiceApplication

from .models import FeeRequirement, PaymentInstrument


class ChargeCancelError(ValueError):
    """Cancelamento de cobrança inseguro (pagamento ou dúvida no gateway)."""


def _bank_slip_for(instrument: PaymentInstrument) -> Any:
    from bank_slips.models import BankSlipPaymentInstrument

    return BankSlipPaymentInstrument.objects.filter(
        payment_instrument=instrument
    ).first()


def _assert_bank_slip_cancellable(slip: Any) -> None:
    """Confirma que o boleto pode ser cancelado com segurança (RN-018)."""
    from bank_slips.gateways import get_bank_slip_gateway
    from bank_slips.services import BankSlipPaymentService

    gateway = get_bank_slip_gateway()
    canceled = False
    try:
        canceled = bool(gateway.cancelar_boleto(slip.bank_slip_reference))
    except Exception:  # noqa: BLE001 - gateway indisponível: consultar situação
        canceled = False
    if canceled:
        return
    try:
        status = (gateway.obter_situacao(slip.bank_slip_reference) or "").upper()
    except Exception as exc:  # noqa: BLE001 - WS-Boleto totalmente indisponível
        raise ChargeCancelError(
            "Não foi possível confirmar o cancelamento do boleto no WS-Boleto. "
            "Tente novamente mais tarde ou trate o caso manualmente."
        ) from exc
    if status == "P":
        # Pagamento efetivado: baixa o boleto e aborta o cancelamento.
        with transaction.atomic():
            BankSlipPaymentService()._confirm_paid(slip)
        raise ChargeCancelError(
            "O boleto já foi pago no banco; a operação foi abortada e o pagamento baixado."
        )
    if status in {"E", "V"}:
        raise ChargeCancelError(
            "O boleto segue ativo no banco; o cancelamento foi bloqueado."
        )
    if status != "C":
        raise ChargeCancelError(
            "Situação do boleto indefinida; o cancelamento foi bloqueado."
        )


def cancel_open_charges(
    application: ServiceApplication,
    *,
    actor: Any = None,
    strict_bank_slip: bool = False,
    reason: str = "Cancelamento de cobrança em aberto.",
    fees: list[FeeRequirement] | None = None,
    cancel_external: bool = True,
    expected_open_ids: list[int] | None = None,
) -> list[PaymentInstrument]:
    """Cancela instrumentos em aberto da inscrição.

    Com ``strict_bank_slip=True`` (Cancelamento/Lixeira), boletos pagos ou
    ambíguos abortam a operação via :class:`ChargeCancelError`.

    ``fees`` restringe a baixa às taxas informadas (usado pela isenção, que
    não pode afetar as demais cobranças da inscrição). ``cancel_external=False``
    assume que o I/O de gateway já foi feito fora da transação e apenas grava a
    baixa local — padrão adotado pelo :class:`FeeWaiverService`.

    ``expected_open_ids`` ativa a baixa por comparação-e-troca (CAS): os IDs são
    os instrumentos lidos como abertos antes da operação e cada linha só é
    cancelada se ainda estiver em ``created``/``active``. Se uma confirmação de
    pagamento concorrente mudou alguma linha, nenhuma baixa é aplicada e
    :class:`ChargeCancelError` aborta a transação do chamador. É o mecanismo que
    impede a isenção de sobrescrever pagamento confirmado (FIS-002).
    """
    canceled: list[PaymentInstrument] = []
    from bank_slips.models import BankSlipPaymentInstrument
    from bank_slips.services import BankSlipPaymentService

    if fees is None:
        fee_iterable = list(
            FeeRequirement.objects.filter(application=application).exclude(
                is_canceled=True
            )
        )
    else:
        fee_iterable = [fee for fee in fees if not fee.is_canceled]
    for fee in fee_iterable:
        if expected_open_ids is None:
            instruments = list(
                fee.payment_instruments.filter(
                    state__in=[
                        PaymentInstrument.State.CREATED,
                        PaymentInstrument.State.ACTIVE,
                    ]
                )
            )
        else:
            instruments = list(
                PaymentInstrument.objects.filter(
                    pk__in=expected_open_ids, fee_requirement=fee
                )
            )
        for instrument in instruments:
            if expected_open_ids is not None:
                now = timezone.now()
                updated = PaymentInstrument.objects.filter(
                    pk=instrument.pk,
                    state__in=[
                        PaymentInstrument.State.CREATED,
                        PaymentInstrument.State.ACTIVE,
                    ],
                ).update(
                    state=PaymentInstrument.State.CANCELED,
                    active_unique_fee_token=None,
                    updated_at=now,
                )
                if updated == 0:
                    raise ChargeCancelError(
                        "Confirmação de pagamento concorrente detectada durante "
                        "a baixa da taxa isenta; a isenção foi abortada."
                    )
                instrument.state = PaymentInstrument.State.CANCELED
                instrument.active_unique_fee_token = None
                if instrument.method == PaymentInstrument.Method.BANK_SLIP:
                    slip = _bank_slip_for(instrument)
                    if (
                        slip is not None
                        and slip.bank_status
                        != BankSlipPaymentInstrument.BankStatus.CANCELED
                    ):
                        slip.bank_status = BankSlipPaymentInstrument.BankStatus.CANCELED
                        slip.cancellation_date = now.date()
                        slip.save(
                            update_fields=[
                                "bank_status",
                                "cancellation_date",
                                "updated_at",
                            ]
                        )
                canceled.append(instrument)
                continue
            if instrument.method == PaymentInstrument.Method.BANK_SLIP:
                slip = _bank_slip_for(instrument)
                if slip is not None:
                    if strict_bank_slip:
                        _assert_bank_slip_cancellable(slip)
                        with contextlib.suppress(Exception):
                            BankSlipPaymentService().cancel_bank_slip(slip)
                    elif cancel_external:
                        from .services import cancel_external_charge

                        cancel_external_charge(instrument)
                    elif slip.bank_status != BankSlipPaymentInstrument.BankStatus.CANCELED:
                        slip.bank_status = BankSlipPaymentInstrument.BankStatus.CANCELED
                        slip.cancellation_date = timezone.now().date()
                        slip.save(
                            update_fields=[
                                "bank_status",
                                "cancellation_date",
                                "updated_at",
                            ]
                        )
            if instrument.state in (
                PaymentInstrument.State.CREATED,
                PaymentInstrument.State.ACTIVE,
            ):
                instrument.state = PaymentInstrument.State.CANCELED
                instrument.active_unique_fee_token = None
                instrument.save(
                    update_fields=["state", "active_unique_fee_token", "updated_at"]
                )
            canceled.append(instrument)
    if canceled:
        record_application_event(
            application=application,
            event_code="payment.charges_canceled",
            actor=actor,
            description=reason,
            metadata={"instrument_ids": [item.pk for item in canceled]},
        )
    return canceled


def cancel_fee_if_unpaid(
    fee: FeeRequirement, *, actor: Any = None, reason: str
) -> None:
    """Cancela uma taxa não paga e seus instrumentos em aberto."""
    from .modality import cancel_open_instruments

    if fee.is_paid:
        return
    cancel_open_instruments(fee, reason)
    if not fee.is_canceled:
        fee.is_canceled = True
        fee.canceled_at = timezone.now()
        fee.cancel_reason = reason[:255]
        fee.save(
            update_fields=["is_canceled", "canceled_at", "cancel_reason", "updated_at"]
        )


def assert_open_bank_slips_cancellable(application: ServiceApplication) -> None:
    """Valida, fora da transação de estado, os boletos em aberto (RN-018).

    Executado antes do Cancelamento/Lixeira para que uma descoberta de pagamento
    (``P``) seja baixada e persistida mesmo quando a operação principal aborta.
    """
    fees = FeeRequirement.objects.filter(application=application).exclude(
        is_canceled=True
    )
    for fee in fees:
        instruments = fee.payment_instruments.filter(
            state__in=[PaymentInstrument.State.CREATED, PaymentInstrument.State.ACTIVE],
            method=PaymentInstrument.Method.BANK_SLIP,
        )
        for instrument in instruments:
            slip = _bank_slip_for(instrument)
            if slip is not None and slip.bank_slip_reference:
                _assert_bank_slip_cancellable(slip)
