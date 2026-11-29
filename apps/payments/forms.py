from decimal import Decimal
from typing import Any, cast

from django import forms
from django.core.validators import MinValueValidator

from .models import FeeRequirement, PaymentInstrument


class PaymentMethodForm(forms.Form):
    """Candidato escolhe a forma de pagamento (Pix ou Boleto)."""

    method = forms.ChoiceField(
        choices=[
            (PaymentInstrument.Method.PIX, "Pix"),
            (PaymentInstrument.Method.BANK_SLIP, "Boleto"),
        ],
        label="Forma de pagamento",
    )


class ManualPaymentConfirmationForm(forms.Form):
    """Secretaria confirma um pagamento manual."""

    note = forms.CharField(
        widget=forms.Textarea,
        required=False,
        label="Observação",
    )


class RefundRequestForm(forms.Form):
    """Candidato solicita um reembolso para a própria inscrição."""

    amount = forms.DecimalField(
        max_digits=10,
        decimal_places=2,
        min_value=Decimal("0.01"),
        label="Valor do reembolso (R$)",
        validators=[MinValueValidator(Decimal("0.01"))],
    )
    reason = forms.CharField(widget=forms.Textarea, required=False, label="Motivo")


class RefundDenialForm(forms.Form):
    """Secretaria registra a negativa de uma solicitação de reembolso."""

    denial_reason = forms.CharField(
        widget=forms.Textarea(attrs={"rows": 3}),
        label="Fundamento da negativa",
        help_text="Obrigatório. A negativa fica registrada com autor e data.",
    )

    def clean_denial_reason(self) -> str:
        reason = (self.cleaned_data.get("denial_reason") or "").strip()
        if not reason:
            raise forms.ValidationError("Informe o fundamento da negativa.")
        return reason


class RefundReceiptForm(forms.Form):
    """Secretaria anexa o comprovante e executa a devolução integral."""

    receipt_file = forms.FileField(
        label="Comprovante de devolução",
        help_text="Obrigatório. Anexe o comprovante da devolução integral.",
    )


class FeeWaiverForm(forms.Form):
    """Secretaria concede isenção integral de uma taxa da inscrição."""

    fee_id = forms.ChoiceField(label="Taxa", choices=[])
    justification = forms.CharField(
        widget=forms.Textarea(attrs={"rows": 4}),
        label="Motivo da isenção",
        help_text="Obrigatório. A isenção é sempre integral.",
    )

    def __init__(self, *args: Any, application: Any = None, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        fees = (
            application.fee_requirements.exclude(is_canceled=True)
            if application is not None
            else FeeRequirement.objects.none()
        )
        cast(forms.ChoiceField, self.fields["fee_id"]).choices = [
            (
                str(fee.pk),
                f"{fee.get_fee_type_display()} — R$ {fee.amount:.2f}",
            )
            for fee in fees
        ]
