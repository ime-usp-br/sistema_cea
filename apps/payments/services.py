import contextlib
from dataclasses import dataclass
from decimal import Decimal
from functools import partial
from typing import Any

from django.db import IntegrityError, transaction
from django.db.models import Sum
from django.utils import timezone

from applications.events import record_application_event
from applications.models import ServiceApplication
from files.models import FileAsset
from files.services import (
    create_temporary_file_asset,
    delete_temp_upload,
    finalize_pending_file_asset,
)

from .models import (
    FeeRequirement,
    ManualPaymentConfirmation,
    PaymentInstrument,
    RefundRequest,
)

APPLICATION_FEE_PROJECT = Decimal("80.00")
APPLICATION_FEE_CONSULTATION = Decimal("140.00")
PROJECT_FEE = Decimal("250.00")
SUPPLEMENT_FEE = Decimal("60.00")
CONSULTATION_TO_PROJECT_CREDIT = Decimal("60.00")


class PaymentDomainError(ValueError):
    """Erro de domínio para o módulo financeiro."""


def cancel_external_charge(
    instrument: PaymentInstrument, *, persist_local: bool = True
) -> None:
    """Cancela (best-effort) a cobrança externa ativa no gateway.

    Paridade com o legado: quando um instrumento deixa de ser o ativo
    (mudança de modalidade ou confirmação manual de pagamento), a cobrança
    antiga — em especial o boleto registrado — deve ser baixada no banco para
    evitar que o candidato pague em duplicidade (DDA do banco).

    O cancelamento é *best-effort* (``try/except``), seguindo o padrão do
    Laravel ``try { $fee->cancelarBoleto(); } catch (...)``: se o gateway estiver
    indisponível, o fluxo local não deve ser bloqueado. O estado local também é
    atualizado para ``CANCELED`` mantendo a consistência interna. Pix é ignorado
    aqui pois expira por validade no gateway.

    ``persist_local=False`` executa apenas o I/O de gateway, sem tocar no banco:
    é o padrão usado pela isenção para manter o I/O fora de
    ``transaction.atomic()`` e gravar a baixa local na mesma transação da taxa.
    """
    from bank_slips.gateways import get_bank_slip_gateway
    from bank_slips.models import BankSlipPaymentInstrument

    if instrument.method != PaymentInstrument.Method.BANK_SLIP:
        return
    slip = BankSlipPaymentInstrument.objects.filter(
        payment_instrument=instrument
    ).first()
    if slip is None or not slip.bank_slip_reference:
        return
    if instrument.state in (
        PaymentInstrument.State.PAID,
        PaymentInstrument.State.MANUAL_CONFIRMED,
    ):
        return
    with contextlib.suppress(Exception):  # noqa: BLE001 - cancelamento best-effort
        get_bank_slip_gateway().cancelar_boleto(slip.bank_slip_reference)
    if not persist_local:
        return
    if instrument.state != PaymentInstrument.State.CANCELED:
        instrument.state = PaymentInstrument.State.CANCELED
        instrument.active_unique_fee_token = None
        instrument.save(update_fields=["state", "active_unique_fee_token", "updated_at"])
    if slip.bank_status != BankSlipPaymentInstrument.BankStatus.CANCELED:
        slip.bank_status = BankSlipPaymentInstrument.BankStatus.CANCELED
        slip.cancellation_date = timezone.now().date()
        slip.save(update_fields=["bank_status", "cancellation_date", "updated_at"])


def refresh_payment_state(application: ServiceApplication) -> str | None:
    """Recomputa o payment_state da inscrição com base nas taxas pagas."""
    fees = list(application.fee_requirements.all())
    non_waived = [
        fee for fee in fees if not fee.is_waived and not fee.is_canceled
    ]
    unpaid = [fee for fee in non_waived if not fee.is_paid]
    if not non_waived:
        application.payment_state = None
    elif not unpaid:
        application.payment_state = ServiceApplication.PaymentState.PAID
    elif any(fee.is_paid for fee in non_waived):
        application.payment_state = ServiceApplication.PaymentState.PARTIALLY_PAID
    else:
        application.payment_state = ServiceApplication.PaymentState.PENDING
    return application.payment_state


def advance_lifecycle_after_application_fee(application: ServiceApplication) -> None:
    """Avança o fluxo após a quitação/isenção da taxa inicial (RN-025).

    Fluxo 09/11:
      - Projeto: taxa de inscrição paga/isenta -> ``awaiting_screening_scheduling``
        (a Taxa de Projeto só é emitida no Parecer Final).
      - Consulta: sem taxas pendentes -> ``awaiting_consultation_scheduling``.

    A Taxa de Projeto paga (fluxo legado/importado) mantém o comportamento de
    aprovação imediata para não regredir registros históricos.
    """
    if application.lifecycle_status != ServiceApplication.LifecycleStatus.AWAITING_PAYMENT:
        return
    if application.modality == ServiceApplication.Modality.PROJECT:
        project_fee = application.fee_requirements.filter(
            fee_type=FeeRequirement.FeeType.PROJECT_FEE, is_canceled=False
        ).first()
        if project_fee is not None and project_fee.is_paid:
            application.lifecycle_status = (
                ServiceApplication.LifecycleStatus.APPROVED_AS_PROJECT
            )
            return
        if project_fee is not None and not project_fee.is_waived:
            # Taxa de projeto criada e ainda pendente (fluxo legado).
            return
        application.lifecycle_status = (
            ServiceApplication.LifecycleStatus.AWAITING_SCREENING_SCHEDULING
        )
    else:
        pending_fees = [
            fee
            for fee in application.fee_requirements.all()
            if not fee.is_waived and not fee.is_canceled and not fee.is_paid
        ]
        if pending_fees:
            return
        application.lifecycle_status = (
            ServiceApplication.LifecycleStatus.AWAITING_CONSULTATION_SCHEDULING
        )


class FeeSelectionService:
    """Seleciona a taxa a pagar na área do candidato (D3).

    Ordem canônica do legado: inscrição → projeto → complemento. Sem taxa
    explícita, devolve a próxima pendente; se todas estiverem pagas, a
    primeira taxa existente (para exibição de status).
    """

    FEE_ORDER: tuple[str, ...] = (
        FeeRequirement.FeeType.APPLICATION_FEE.value,
        FeeRequirement.FeeType.PROJECT_FEE.value,
        FeeRequirement.FeeType.SUPPLEMENT_FEE.value,
    )

    def ordered_fees(self, application: ServiceApplication) -> list[FeeRequirement]:
        fees = [
            fee
            for fee in application.fee_requirements.all()
            if not fee.is_canceled
        ]
        return sorted(fees, key=self._sort_key)

    def _sort_key(self, fee: FeeRequirement) -> tuple[int, int]:
        try:
            rank = self.FEE_ORDER.index(fee.fee_type)
        except ValueError:  # pragma: no cover - protegido pela enum do model
            rank = len(self.FEE_ORDER)
        return (rank, fee.pk or 0)

    def select_fee(
        self, application: ServiceApplication, fee_id: int | None = None
    ) -> FeeRequirement | None:
        fees = self.ordered_fees(application)
        if not fees:
            return None
        if fee_id is not None:
            for fee in fees:
                if fee.pk == fee_id:
                    return fee
        for fee in fees:
            if not fee.is_waived and not fee.is_paid:
                return fee
        return fees[0]


class FeeCalculationService:
    """Responsável pela criação e cálculo de taxas."""

    def create_application_fee(
        self,
        application: ServiceApplication,
        *,
        adjustment_reason: str | None = None,
    ) -> FeeRequirement | None:
        existing = application.fee_requirements.filter(
            fee_type=FeeRequirement.FeeType.APPLICATION_FEE
        ).first()
        if application.modality == ServiceApplication.Modality.PROJECT:
            base = APPLICATION_FEE_PROJECT
        else:
            base = APPLICATION_FEE_CONSULTATION
        if existing is not None:
            if not existing.is_canceled:
                return None
            existing.is_canceled = False
            existing.canceled_at = None
            existing.cancel_reason = None
            existing.base_amount = base
            existing.adjustment_amount = Decimal("0.00")
            existing.amount = base
            existing.adjustment_reason = adjustment_reason
            existing.save(
                update_fields=[
                    "is_canceled",
                    "canceled_at",
                    "cancel_reason",
                    "base_amount",
                    "adjustment_amount",
                    "amount",
                    "adjustment_reason",
                    "updated_at",
                ]
            )
            return existing
        return FeeRequirement.objects.create(
            application=application,
            fee_type=FeeRequirement.FeeType.APPLICATION_FEE,
            base_amount=base,
            adjustment_amount=Decimal("0.00"),
            amount=base,
            adjustment_reason=adjustment_reason,
            reason="Taxa de inscrição",
        )

    def create_project_fee(
        self,
        application: ServiceApplication,
        *,
        adjustment_reason: str | None = None,
    ) -> FeeRequirement | None:
        existing = application.fee_requirements.filter(
            fee_type=FeeRequirement.FeeType.PROJECT_FEE
        ).first()
        adjustment = Decimal("0.00")
        credit = application.modality_credit_amount or Decimal("0.00")
        if credit > 0:
            adjustment = -credit
        amount = PROJECT_FEE + adjustment
        if existing is not None:
            if not existing.is_canceled:
                return None
            existing.is_canceled = False
            existing.canceled_at = None
            existing.cancel_reason = None
            existing.base_amount = PROJECT_FEE
            existing.adjustment_amount = adjustment
            existing.amount = amount
            existing.adjustment_reason = adjustment_reason or (
                "Crédito de modalidade aplicado" if credit > 0 else None
            )
            existing.save(
                update_fields=[
                    "is_canceled",
                    "canceled_at",
                    "cancel_reason",
                    "base_amount",
                    "adjustment_amount",
                    "amount",
                    "adjustment_reason",
                    "updated_at",
                ]
            )
            return existing
        return FeeRequirement.objects.create(
            application=application,
            fee_type=FeeRequirement.FeeType.PROJECT_FEE,
            base_amount=PROJECT_FEE,
            adjustment_amount=adjustment,
            amount=amount,
            adjustment_reason=adjustment_reason or (
                "Crédito de modalidade aplicado" if credit > 0 else None
            ),
            reason="Taxa de projeto",
        )

    def create_supplement_fee(
        self,
        application: ServiceApplication,
        amount: Decimal = SUPPLEMENT_FEE,
        *,
        adjustment_reason: str | None = None,
    ) -> FeeRequirement | None:
        existing = application.fee_requirements.filter(
            fee_type=FeeRequirement.FeeType.SUPPLEMENT_FEE
        ).first()
        if existing is not None:
            if not existing.is_canceled:
                return None
            existing.is_canceled = False
            existing.canceled_at = None
            existing.cancel_reason = None
            existing.base_amount = amount
            existing.adjustment_amount = Decimal("0.00")
            existing.amount = amount
            existing.adjustment_reason = adjustment_reason
            existing.save(
                update_fields=[
                    "is_canceled",
                    "canceled_at",
                    "cancel_reason",
                    "base_amount",
                    "adjustment_amount",
                    "amount",
                    "adjustment_reason",
                    "updated_at",
                ]
            )
            return existing
        return FeeRequirement.objects.create(
            application=application,
            fee_type=FeeRequirement.FeeType.SUPPLEMENT_FEE,
            base_amount=amount,
            adjustment_amount=Decimal("0.00"),
            amount=amount,
            adjustment_reason=adjustment_reason,
            reason="Taxa complementar de modalidade",
        )


@dataclass(frozen=True)
class SettlementClassification:
    """Resultado da classificação uniforme de um recebimento (INV-003/RGN-005)."""

    requires_review: bool
    reason_code: str | None
    reason: str | None
    fee: FeeRequirement
    instrument: PaymentInstrument


_SETTLEMENT_REVIEW_REASONS: dict[str, str] = {
    "fee_canceled": "Pagamento recebido para uma taxa cancelada — avaliar devolução.",
    "fee_waived": "Pagamento recebido para uma taxa isenta — avaliar devolução.",
    "application_deleted": "Pagamento recebido após exclusão da inscrição — avaliar devolução.",
    "application_closed": "Pagamento tardio em inscrição encerrada — avaliar devolução.",
    "duplicate": "A taxa já possuía instrumento quitado — pagamento em duplicidade exige devolução.",
    "amount_mismatch": "Valor recebido diverge do valor da taxa — avaliar devolução.",
}


class PaymentOrchestrationService:
    """Orquestra a criação e a classificação de instrumentos de pagamento.

    Garante a regra de ouro: apenas UM instrumento ativo por taxa e, agora,
    apenas UM instrumento quitado por taxa (INV-003).
    """

    def create_payment_instrument(
        self,
        *,
        fee_requirement: FeeRequirement,
        method: str,
        created_by: Any = None,
        idempotency_key: str | None = None,
    ) -> PaymentInstrument:
        if idempotency_key:
            existing = PaymentInstrument.objects.filter(
                idempotency_key=idempotency_key,
                fee_requirement=fee_requirement,
            ).first()
            if existing is not None:
                return existing
        method_enum = PaymentInstrument.Method(method)
        with transaction.atomic():
            # O lock da taxa serializa a criação com a classificação de
            # recebimentos concorrentes (Pix, boleto e manual).
            locked_fee = FeeRequirement.objects.select_for_update().get(
                pk=fee_requirement.pk
            )
            locked_instruments = list(
                locked_fee.payment_instruments.select_for_update().order_by("pk")
            )
            if locked_fee.is_canceled:
                raise PaymentDomainError(
                    "A taxa está cancelada e não pode receber nova cobrança."
                )
            if locked_fee.is_waived:
                raise PaymentDomainError(
                    "A taxa está isenta e não pode receber nova cobrança."
                )
            if any(
                item.state == PaymentInstrument.State.REQUIRES_REVIEW
                for item in locked_instruments
            ):
                raise PaymentDomainError(
                    "Há pagamento em revisão para esta taxa; nova cobrança está "
                    "bloqueada até a conclusão da revisão."
                )
            if any(
                item.state in PaymentInstrument.SETTLED_STATES
                for item in locked_instruments
            ):
                raise PaymentDomainError(
                    "A taxa já foi paga e não pode ter novos instrumentos de pagamento."
                )  # TS-PAY-006
            # Libera o token de instrumentos não pagos não ativos (TS-PAY-007).
            self._release_stale_tokens(locked_instruments)
            active = next(
                (
                    item
                    for item in locked_instruments
                    if item.state == PaymentInstrument.State.ACTIVE
                ),
                None,
            )
            token = active.active_unique_fee_token if active else locked_fee.pk
            if active is not None:
                # Libera o token antes de criar o novo instrumento (TS-PAY-003/004).
                active.active_unique_fee_token = None
                active.save(update_fields=["active_unique_fee_token", "updated_at"])
            instrument = PaymentInstrument.objects.create(
                fee_requirement=fee_requirement,
                method=method_enum.value,
                state=PaymentInstrument.State.ACTIVE,
                amount=locked_fee.amount,
                created_by=created_by,
                active_unique_fee_token=token,
                idempotency_key=idempotency_key,
            )
            if active is not None:
                active.state = PaymentInstrument.State.SUPERSEDED
                active.superseded_by = instrument
                active.save(update_fields=["state", "superseded_by", "updated_at"])
            record_application_event(
                application=fee_requirement.application,
                event_code="payment.instrument_created",
                actor=created_by,
                description=f"Instrumento {method_enum.value} criado.",
                metadata={"instrument_id": instrument.pk, "method": method_enum.value},
            )
        from notifications.services import NotificationService

        NotificationService().notify_payment_created(
            fee_requirement.application, instrument
        )
        return instrument

    def classify_settlement(
        self,
        fee: FeeRequirement,
        instrument: PaymentInstrument,
        received_amount: Decimal,
    ) -> SettlementClassification:
        """Classifica um recebimento confirmado de forma uniforme.

        Executa dentro de ``transaction.atomic()`` com lock da taxa e de todos
        os instrumentos existentes. Quando o recebimento é tardio, de taxa
        cancelada ou em duplicidade, o instrumento é isolado em
        ``requires_review`` com ``requires_refund=True``; o chamador nunca deve
        gravá-lo como quitado nesse caso.
        """
        received = Decimal(str(received_amount))
        with transaction.atomic():
            locked_fee = FeeRequirement.objects.select_for_update().get(pk=fee.pk)
            locked_instruments = list(
                locked_fee.payment_instruments.select_for_update().order_by("pk")
            )
            locked_instrument = next(
                (item for item in locked_instruments if item.pk == instrument.pk),
                None,
            )
            if locked_instrument is None:
                raise PaymentDomainError(
                    "O instrumento não pertence à taxa informada."
                )
            application = ServiceApplication.objects.get(
                pk=locked_fee.application_id
            )
            settled_others = [
                item
                for item in locked_instruments
                if item.pk != locked_instrument.pk
                and item.state in PaymentInstrument.SETTLED_STATES
            ]
            reason_code = self._settlement_review_reason(
                locked_fee, application, settled_others, received
            )
            if reason_code is None:
                locked_instrument.requires_refund = False
                return SettlementClassification(
                    requires_review=False,
                    reason_code=None,
                    reason=None,
                    fee=locked_fee,
                    instrument=locked_instrument,
                )
            reason = _SETTLEMENT_REVIEW_REASONS[reason_code]
            locked_instrument.state = PaymentInstrument.State.REQUIRES_REVIEW
            locked_instrument.active_unique_fee_token = None
            locked_instrument.requires_refund = True
            locked_instrument.paid_at = timezone.now()
            locked_instrument.save(
                update_fields=[
                    "state",
                    "active_unique_fee_token",
                    "requires_refund",
                    "paid_at",
                    "updated_at",
                ]
            )
            record_application_event(
                application=application,
                event_code="payment.requires_review",
                description=reason,
                metadata={
                    "reason_code": reason_code,
                    "instrument_id": locked_instrument.pk,
                    "fee_requirement_id": locked_fee.pk,
                    "received_amount": str(received),
                    "requires_refund": True,
                },
            )
            # Mantém a instância do chamador coerente com o estado persistido.
            instrument.state = locked_instrument.state
            instrument.active_unique_fee_token = None
            instrument.requires_refund = True
            instrument.paid_at = locked_instrument.paid_at
            return SettlementClassification(
                requires_review=True,
                reason_code=reason_code,
                reason=reason,
                fee=locked_fee,
                instrument=locked_instrument,
            )

    @staticmethod
    def _settlement_review_reason(
        fee: FeeRequirement,
        application: ServiceApplication,
        settled_others: list[PaymentInstrument],
        received: Decimal,
    ) -> str | None:
        if fee.is_canceled:
            return "fee_canceled"
        if fee.is_waived:
            return "fee_waived"
        if application.soft_deleted_at is not None:
            return "application_deleted"
        if application.lifecycle_status in (
            ServiceApplication.LifecycleStatus.CANCELED,
            ServiceApplication.LifecycleStatus.NOT_APPROVED,
        ):
            return "application_closed"
        if settled_others:
            return "duplicate"
        if received != Decimal(fee.amount):
            return "amount_mismatch"
        return None

    @staticmethod
    def _release_stale_tokens(instruments: list[PaymentInstrument]) -> None:
        stale_states = (
            PaymentInstrument.State.EXPIRED,
            PaymentInstrument.State.CANCELED,
            PaymentInstrument.State.SUPERSEDED,
            PaymentInstrument.State.FAILED,
            PaymentInstrument.State.REQUIRES_REVIEW,
        )
        for item in instruments:
            if (
                item.state in stale_states
                and item.active_unique_fee_token is not None
            ):
                item.active_unique_fee_token = None
                item.save(update_fields=["active_unique_fee_token", "updated_at"])


class ManualPaymentService:
    """Confirmação administrativa de pagamento manual."""

    def __init__(
        self, orchestration: PaymentOrchestrationService | None = None
    ) -> None:
        self.orchestration = orchestration or PaymentOrchestrationService()

    def _record_manual_confirmation(
        self,
        *,
        instrument: PaymentInstrument,
        confirmed_by: Any,
        received: Decimal,
        note: str | None,
        now: Any,
    ) -> ManualPaymentConfirmation:
        confirmation, _created = ManualPaymentConfirmation.objects.update_or_create(
            payment_instrument=instrument,
            defaults={
                "confirmed_by": confirmed_by,
                "confirmed_at": now,
                "received_amount": received,
                "note": note,
            },
        )
        return confirmation

    def confirm_manual_payment(
        self,
        *,
        instrument: PaymentInstrument,
        confirmed_by: Any,
        note: str | None = None,
        received_amount: Decimal | None = None,
    ) -> ManualPaymentConfirmation:
        if instrument.state in PaymentInstrument.SETTLED_STATES:
            raise PaymentDomainError(
                "O instrumento já consta como pago e não pode ser confirmado novamente."
            )  # TS-MAN-004
        fee = instrument.fee_requirement
        application = fee.application
        now = timezone.now()
        received = (
            Decimal(instrument.amount)
            if received_amount is None
            else Decimal(received_amount)
        )
        if received < Decimal(instrument.amount):
            raise PaymentDomainError(
                "O valor recebido é menor que o total da taxa; confirmação "
                "parcial não é permitida."
            )
        # Paridade com o Laravel (ApplicationController@confirmManualPayment):
        # a secretaria só pode confirmar o depósito de um boleto já vencido
        # (hoje ou no passado). Confirmar antes do vencimento pode gerar
        # conflito de DDA se o aluno pagar no banco no mesmo dia (Gap C).
        from bank_slips.models import BankSlipPaymentInstrument

        slip = BankSlipPaymentInstrument.objects.filter(
            payment_instrument=instrument
        ).first()
        if slip is not None and slip.due_date is not None and slip.due_date > timezone.localdate():
            raise PaymentDomainError("Este boleto ainda não está vencido")
        with transaction.atomic():
            # Classificação uniforme: taxa cancelada, pagamento tardio ou
            # duplicidade (inclusive valor acima da taxa) vai para revisão com
            # devolução obrigatória, sem gravar quitação.
            classification = self.orchestration.classify_settlement(
                fee, instrument, received
            )
            if classification.requires_review:
                confirmation = self._record_manual_confirmation(
                    instrument=instrument,
                    confirmed_by=confirmed_by,
                    received=received,
                    note=note,
                    now=now,
                )
                refresh_payment_state(application)
                application.save(update_fields=["payment_state", "updated_at"])
                return confirmation
            # Paridade com o legado: ao confirmar pagamento manual, boleto/Pix
            # ativo na mesma taxa deve ser baixado no gateway para evitar
            # pagamento em duplicidade (Gap C). Inclui boletos SUPERSEDED, pois
            # continuam válidos no DDA mesmo após a troca de forma de pagamento.
            for slip_instrument in fee.payment_instruments.filter(
                method=PaymentInstrument.Method.BANK_SLIP,
                state__in=[
                    PaymentInstrument.State.ACTIVE,
                    PaymentInstrument.State.CREATED,
                    PaymentInstrument.State.SUPERSEDED,
                    PaymentInstrument.State.FAILED,
                    PaymentInstrument.State.REQUIRES_REVIEW,
                ],
            ).exclude(pk=instrument.pk):
                cancel_external_charge(slip_instrument)
            confirmation = self._record_manual_confirmation(
                instrument=instrument,
                confirmed_by=confirmed_by,
                received=received,
                note=note,
                now=now,
            )
            instrument.state = PaymentInstrument.State.MANUAL_CONFIRMED
            instrument.paid_at = now
            instrument.active_unique_fee_token = None
            instrument.requires_refund = False
            instrument.save(
                update_fields=[
                    "state",
                    "paid_at",
                    "active_unique_fee_token",
                    "requires_refund",
                    "updated_at",
                ]
            )
            refresh_payment_state(application)
            advance_lifecycle_after_application_fee(application)
            application.save(
                update_fields=[
                    "payment_state",
                    "lifecycle_status",
                    "dataset_audit_state",
                    "updated_at",
                ]
            )
            record_application_event(
                application=application,
                event_code="payment.manual_confirmed",
                actor=confirmed_by,
                description=f"Pagamento manual confirmado para {fee.get_fee_type_display()}.",
                metadata={
                    "instrument_id": instrument.pk,
                    "fee_requirement_id": fee.pk,
                    "confirmed_at": now.isoformat(),
                },
            )
        # TS-NOT-008/TS-MAN-003: confirmação manual é operação interna e não
        # dispara e-mail ao candidato.
        return confirmation


class RefundRequestService:
    """Gerencia a criação e transição de solicitações de reembolso."""

    ACTIVE_REFUND_STATUSES = (
        RefundRequest.Status.REQUESTED,
        RefundRequest.Status.APPROVED,
        RefundRequest.Status.EXECUTED,
    )
    ELIGIBLE_LIFECYCLE_STATUSES = (
        ServiceApplication.LifecycleStatus.NOT_APPROVED,
        ServiceApplication.LifecycleStatus.CANCELED,
    )

    def is_eligible(self, application: ServiceApplication) -> bool:
        """Elegibilidade de RGN-004: não aprovado, cancelado ou excesso pago."""
        if application.lifecycle_status in self.ELIGIBLE_LIFECYCLE_STATUSES:
            return True
        return application.fee_requirements.filter(
            payment_instruments__requires_refund=True
        ).exists()

    def _assert_eligible(self, application: ServiceApplication) -> None:
        if self.is_eligible(application):
            return
        raise PaymentDomainError(
            "O reembolso só é permitido para inscrições não aprovadas, "
            "canceladas ou com pagamento em excesso comprovado."
        )

    def available_for_refund(self, application: ServiceApplication) -> Decimal:
        """Valor ainda reembolsável (pago menos reembolsos já solicitados)."""
        total_paid = self._total_paid(application)
        committed = (
            RefundRequest.objects.filter(
                application=application,
                status__in=self.ACTIVE_REFUND_STATUSES,
            ).aggregate(total=Sum("amount"))["total"]
            or Decimal("0.00")
        )
        available = total_paid - Decimal(str(committed))
        return available if available > 0 else Decimal("0.00")

    def create_refund_request(
        self,
        *,
        application: ServiceApplication,
        requested_by: Any,
        amount: Decimal,
        reason: str | None = None,
        payment_instrument: PaymentInstrument | None = None,
    ) -> RefundRequest:
        with transaction.atomic():
            locked_application = ServiceApplication.objects.select_for_update().get(
                pk=application.pk
            )
            self._assert_eligible(locked_application)
            if RefundRequest.objects.filter(
                application=locked_application,
                status__in=RefundRequest.ACTIVE_STATES,
            ).exists():
                raise PaymentDomainError(
                    "Já existe uma solicitação de reembolso ativa para esta inscrição."
                )
            available = self.available_for_refund(locked_application)
            if available <= 0:
                raise PaymentDomainError(
                    "Não há valor pago disponível para reembolso nesta inscrição."
                )
            amount = Decimal(amount)
            if amount != available:
                raise PaymentDomainError(
                    "O reembolso deve ser integral: o valor disponível é "
                    f"R$ {available:.2f} e reembolsos parciais não são permitidos "
                    "(RN-028)."
                )
            try:
                with transaction.atomic():
                    refund = RefundRequest.objects.create(
                        application=locked_application,
                        payment_instrument=payment_instrument,
                        status=RefundRequest.Status.REQUESTED,
                        amount=amount,
                        reason=reason,
                        requested_by=requested_by,
                    )
            except IntegrityError as exc:
                raise PaymentDomainError(
                    "Já existe uma solicitação de reembolso ativa para esta inscrição."
                ) from exc
            record_application_event(
                application=locked_application,
                event_code="refund.requested",
                actor=requested_by,
                description=f"Solicitação de reembolso de R$ {amount:.2f}.",
                metadata={"refund_request_id": refund.pk, "amount": str(amount)},
            )
        refund.refresh_from_db()
        return refund

    def approve(
        self,
        *,
        refund_request: RefundRequest,
        approved_by: Any,
        note: str | None = None,
    ) -> RefundRequest:
        with transaction.atomic():
            locked = RefundRequest.objects.select_for_update().get(
                pk=refund_request.pk
            )
            if locked.status != RefundRequest.Status.REQUESTED:
                raise PaymentDomainError(
                    "Apenas reembolsos solicitados podem ser aprovados."
                )
            locked.status = RefundRequest.Status.APPROVED
            locked.approved_by = approved_by
            locked.approved_at = timezone.now()
            locked.note = note or locked.note
            locked.save(
                update_fields=[
                    "status",
                    "approved_by",
                    "approved_at",
                    "note",
                    "updated_at",
                ]
            )
            record_application_event(
                application=locked.application,
                event_code="refund.approved",
                actor=approved_by,
                description=f"Reembolso de R$ {locked.amount:.2f} aprovado.",
                metadata={"refund_request_id": locked.pk, "amount": str(locked.amount)},
            )
        refund_request.refresh_from_db()
        return refund_request

    def deny(
        self,
        *,
        refund_request: RefundRequest,
        denied_by: Any,
        reason: str,
        note: str | None = None,
    ) -> RefundRequest:
        reason = (reason or "").strip()
        if not reason:
            raise PaymentDomainError(
                "O fundamento da negativa de reembolso é obrigatório."
            )
        with transaction.atomic():
            locked = RefundRequest.objects.select_for_update().get(
                pk=refund_request.pk
            )
            if locked.status == RefundRequest.Status.DENIED:
                refund_request.refresh_from_db()
                return refund_request
            if locked.status == RefundRequest.Status.EXECUTED:
                raise PaymentDomainError(
                    "Reembolsos já executados não podem ser negados."
                )
            locked.status = RefundRequest.Status.DENIED
            locked.denial_reason = reason
            locked.denied_by = denied_by
            locked.denied_at = timezone.now()
            locked.note = note or locked.note
            locked.save(
                update_fields=[
                    "status",
                    "denial_reason",
                    "denied_by",
                    "denied_at",
                    "note",
                    "updated_at",
                ]
            )
            record_application_event(
                application=locked.application,
                event_code="refund.denied",
                actor=denied_by,
                description=f"Reembolso de R$ {locked.amount:.2f} negado: {reason}",
                metadata={
                    "refund_request_id": locked.pk,
                    "amount": str(locked.amount),
                    "denial_reason": reason,
                },
            )
        refund_request.refresh_from_db()
        return refund_request

    def execute(
        self,
        *,
        refund_request: RefundRequest,
        executed_by: Any,
        note: str | None = None,
        amount: Decimal | None = None,
        receipt_file: Any | None = None,
        receipt_file_asset: FileAsset | None = None,
    ) -> RefundRequest:
        temp_key: str | None = None
        try:
            with transaction.atomic():
                # A inscrição é relida sob trava antes de qualquer decisão: a
                # solicitação pode ter sido executada por outra conexão desde
                # que o chamador carregou a instância.
                application = ServiceApplication.objects.select_for_update().get(
                    pk=refund_request.application_id
                )
                locked = RefundRequest.objects.select_for_update().get(
                    pk=refund_request.pk
                )
                if locked.status == RefundRequest.Status.EXECUTED:
                    refund_request.refresh_from_db()
                    return refund_request
                if locked.status != RefundRequest.Status.APPROVED:
                    raise PaymentDomainError(
                        "Apenas reembolsos aprovados podem ser executados."
                    )
                if amount is not None and Decimal(amount) != Decimal(locked.amount):
                    raise PaymentDomainError(
                        "O reembolso deve ser integral: devoluções parciais não "
                        "são permitidas."
                    )
                executed_by_id = getattr(executed_by, "pk", None)
                if locked.approved_by_id is None:
                    raise PaymentDomainError(
                        "A execução exige aprovação prévia registrada."
                    )
                if locked.approved_by_id == executed_by_id:
                    raise PaymentDomainError(
                        "A execução exige um segundo aprovador distinto do "
                        "aprovador da solicitação."
                    )
                if (
                    locked.requested_by_id is not None
                    and locked.requested_by_id == executed_by_id
                ):
                    raise PaymentDomainError(
                        "O solicitante do reembolso não pode executar a própria "
                        "devolução."
                    )
                if receipt_file is None and receipt_file_asset is None:
                    raise PaymentDomainError(
                        "O comprovante de devolução é obrigatório para executar "
                        "o reembolso."
                    )
                other = RefundRequest.objects.filter(
                    application=application,
                    status__in=self.ACTIVE_REFUND_STATUSES,
                ).exclude(pk=locked.pk)
                if other.exists():
                    raise PaymentDomainError(
                        "Há outra solicitação de reembolso ativa ou executada "
                        "que consome o saldo desta inscrição."
                    )
                total_paid = self._total_paid(application)
                if Decimal(locked.amount) != Decimal(total_paid):
                    raise PaymentDomainError(
                        "O reembolso deve ser integral (RN-028)."
                    )
                asset = receipt_file_asset
                if (
                    receipt_file is None
                    and asset is not None
                    and (
                        asset.purpose != FileAsset.Purpose.PAYMENT_RECEIPT
                        or asset.application_id != application.pk
                    )
                ):
                    raise PaymentDomainError(
                        "O comprovante informado não pertence a esta inscrição."
                    )
                if receipt_file is not None:
                    asset, temp_key = create_temporary_file_asset(
                        application=application,
                        uploaded_by=executed_by,
                        uploaded_file=receipt_file,
                        purpose=FileAsset.Purpose.PAYMENT_RECEIPT,
                    )
                locked.status = RefundRequest.Status.EXECUTED
                locked.receipt_file_asset = asset
                locked.executed_by = executed_by
                locked.executed_at = timezone.now()
                locked.note = note or locked.note
                locked.save(
                    update_fields=[
                        "status",
                        "receipt_file_asset",
                        "executed_by",
                        "executed_at",
                        "note",
                        "updated_at",
                    ]
                )
                if temp_key is not None and asset is not None:
                    transaction.on_commit(
                        partial(finalize_pending_file_asset, asset.pk)
                    )
                application.payment_state = ServiceApplication.PaymentState.REFUNDED
                application.save(update_fields=["payment_state", "updated_at"])
                record_application_event(
                    application=application,
                    event_code="refund.executed",
                    actor=executed_by,
                    description=(
                        f"Reembolso integral de R$ {locked.amount:.2f} executado."
                    ),
                    metadata={
                        "refund_request_id": locked.pk,
                        "amount": str(locked.amount),
                        "receipt_file_asset_id": (
                            str(asset.pk) if asset is not None else None
                        ),
                    },
                )
        except Exception:
            delete_temp_upload(temp_key)
            raise
        refund_request.refresh_from_db()
        return refund_request

    @staticmethod
    def _total_paid(application: ServiceApplication) -> Decimal:
        total = Decimal("0.00")
        for fee in application.fee_requirements.all():
            total += fee.paid_amount
        return total


class OverdueBillingService:
    """Painel de inadimplência: boletos vencidos e cobrança em massa.

    Porta do ``ApplicationController@overdueIndex`` e
    ``ApplicationController@sendOverdueReminders`` do sistema legado.
    """

    def get_overdue_slips(self, term: Any = None):
        """Lista boletos vencidos ainda não pagos (com filtro opcional por semestre)."""
        from bank_slips.models import BankSlipPaymentInstrument

        today = timezone.localdate()
        queryset = (
            BankSlipPaymentInstrument.objects.select_related(
                "payment_instrument__fee_requirement__application"
            )
            .filter(
                due_date__lt=today,
                bank_status=BankSlipPaymentInstrument.BankStatus.EMITTED,
                payment_instrument__state__in=[
                    PaymentInstrument.State.ACTIVE,
                    PaymentInstrument.State.CREATED,
                ],
                payment_instrument__fee_requirement__application__soft_deleted_at__isnull=True,
            )
            .order_by("due_date")
        )
        if term is not None:
            queryset = queryset.filter(
                payment_instrument__fee_requirement__application__term=term
            )
        return queryset

    def build_overdue_rows(self, term: Any = None) -> list[dict[str, Any]]:
        """Agrupadas por inscrição (paridade com o ``overdue_index`` legado).

        Cada linha representa uma inscrição com boletos vencidos; ``slips`` traz
        os boletos individuais e ``charge_history`` os eventos de cobrança já
        enviados (``payment.overdue_reminder_sent``).
        """
        from applications.models import ApplicationEvent

        slips = list(self.get_overdue_slips(term=term))
        grouped: dict[int, dict[str, Any]] = {}
        for slip in slips:
            application = slip.payment_instrument.fee_requirement.application
            row = grouped.setdefault(
                application.pk,
                {
                    "application": application,
                    "slips": [],
                    "total_due": Decimal("0.00"),
                },
            )
            row["slips"].append(slip)
            row["total_due"] += slip.document_amount or slip.payment_instrument.amount
        charge_events = (
            ApplicationEvent.objects.filter(
                event_code="payment.overdue_reminder_sent",
                application_id__in=list(grouped.keys()),
            )
            .order_by("occurred_at")
            .values_list("application_id", "occurred_at")
        )
        for application_id, occurred_at in charge_events:
            target_row = grouped.get(application_id)
            if target_row is not None:
                target_row.setdefault("charge_history", []).append(occurred_at)
        for row in grouped.values():
            row.setdefault("charge_history", [])
        return list(grouped.values())

    def send_overdue_reminders(self, actor: Any = None, slip_ids: list[int] | None = None) -> int:
        """Dispara e-mails de cobrança; sem ``slip_ids`` usa todos os vencidos."""
        from notifications.services import NotificationService

        notification_service = NotificationService()
        slips = (
            self.get_overdue_slips().filter(pk__in=slip_ids)
            if slip_ids
            else self.get_overdue_slips()
        )
        sent = 0
        for slip in slips:
            application = slip.payment_instrument.fee_requirement.application
            notification_service.notify_overdue_reminder(application)
            record_application_event(
                application=application,
                event_code="payment.overdue_reminder_sent",
                actor=actor,
                description="Cobrança de boleto vencido enviada.",
                metadata={"bank_slip_reference": slip.bank_slip_reference},
            )
            sent += 1
        return sent


class PendingPaymentService:
    """Painel de inscrições com taxas pendentes de pagamento."""

    def list_pending_applications(self) -> list[dict[str, Any]]:
        """Lista inscrições que ainda devem alguma taxa.

        A taxa de inscrição é cobrada na criação (Projeto e Consulta),
        independentemente da auditoria de dados. Portanto, qualquer inscrição
        em andamento com pelo menos uma taxa não dispensada e não paga é
        considerada pendente — incluindo Projetos ainda em auditoria.
        """
        applications = (
            ServiceApplication.objects.select_related("term")
            .exclude(
                lifecycle_status__in=[
                    ServiceApplication.LifecycleStatus.NOT_APPROVED,
                    ServiceApplication.LifecycleStatus.CANCELED,
                ]
            )
            .prefetch_related(
                "fee_requirements",
                "fee_requirements__payment_instruments",
            )
            .order_by("protocol")
        )
        paid_states = {
            PaymentInstrument.State.PAID,
            PaymentInstrument.State.MANUAL_CONFIRMED,
        }
        rows: list[dict[str, Any]] = []
        for app in applications:
            pending_fees = []
            for fee in app.fee_requirements.all():
                if fee.is_waived or fee.is_canceled:
                    continue
                if any(
                    instrument.state in paid_states
                    for instrument in fee.payment_instruments.all()
                ):
                    continue
                pending_fees.append(fee)
            if not pending_fees:
                continue
            total = sum((fee.amount for fee in pending_fees), Decimal("0.00"))
            rows.append(
                {
                    "application": app,
                    "fees": pending_fees,
                    "total_pending": total,
                }
            )
        return rows


def __getattr__(name: str):
    """Re-exporta a porta única de modalidade sem acoplar a importação circular."""
    if name == "ModalityChangeService":
        from .modality import ModalityChangeService

        return ModalityChangeService
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
