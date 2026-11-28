import re
from typing import Any

from django import forms

from .models import LegacyOwnershipClaim


class ClaimRequestForm(forms.Form):
    protocol = forms.CharField(
        label="Protocolo",
        required=True,
        max_length=20,
        widget=forms.TextInput(attrs={"placeholder": "Ex.: 123456789"}),
    )
    contact_email_or_tax_id = forms.CharField(
        label="E-mail ou documento",
        required=True,
        widget=forms.TextInput(attrs={"placeholder": "E-mail ou CPF/CNPJ cadastrado"}),
    )

    def clean_protocol(self) -> str:
        value = (self.cleaned_data.get("protocol") or "").strip()
        digits = re.sub(r"\D", "", value)
        if len(digits) != 9:
            raise forms.ValidationError("Informe um protocolo com 9 dígitos.")
        return digits

    def clean_contact_email_or_tax_id(self) -> str:
        value = (self.cleaned_data.get("contact_email_or_tax_id") or "").strip()
        if not value:
            raise forms.ValidationError("Informe o e-mail ou CPF/CNPJ cadastrado.")
        return value

    def clean(self) -> dict[str, Any]:
        cleaned = super().clean() or {}
        return cleaned


class ClaimConfirmForm(forms.Form):
    code = forms.CharField(
        label="Código de verificação",
        required=True,
        max_length=6,
        min_length=6,
        widget=forms.TextInput(attrs={"inputmode": "numeric", "maxlength": "6"}),
    )


class ManualApprovalForm(forms.ModelForm):
    class Meta:
        model = LegacyOwnershipClaim
        fields = ["review_note"]
        widgets = {"review_note": forms.Textarea(attrs={"rows": 3})}

    def clean_review_note(self) -> str:
        note = (self.cleaned_data.get("review_note") or "").strip()
        if not note:
            raise forms.ValidationError("Informe a justificativa da aprovação manual.")
        return note


class RejectClaimForm(forms.Form):
    reason = forms.CharField(
        label="Motivo da rejeição",
        required=True,
        widget=forms.Textarea(attrs={"rows": 3}),
    )

    def clean_reason(self) -> str:
        reason = (self.cleaned_data.get("reason") or "").strip()
        if not reason:
            raise forms.ValidationError("Informe o motivo da rejeição.")
        return reason


class ManualOwnerLinkForm(forms.Form):
    identifier = forms.CharField(
        label="E-mail ou Número USP do titular",
        required=True,
        max_length=255,
        widget=forms.TextInput(attrs={"placeholder": "E-mail ou Número USP"}),
    )
    justification = forms.CharField(
        label="Justificativa",
        required=True,
        widget=forms.Textarea(attrs={"rows": 3}),
    )

    def clean_identifier(self) -> str:
        value = (self.cleaned_data.get("identifier") or "").strip()
        if not value:
            raise forms.ValidationError("Informe o e-mail ou Número USP do titular.")
        return value

    def clean_justification(self) -> str:
        value = (self.cleaned_data.get("justification") or "").strip()
        if not value:
            raise forms.ValidationError("Informe a justificativa da vinculação manual.")
        return value
