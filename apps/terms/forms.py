from __future__ import annotations

from django import forms

from .models import AcademicTerm


class AcademicTermForm(forms.ModelForm):
    """Formulário de cadastro/edição de semestre usado pela Secretaria."""

    reason = forms.CharField(
        label="Motivo da prorrogação da janela",
        required=False,
        max_length=500,
        widget=forms.Textarea(attrs={"rows": 2}),
        help_text=(
            "Obrigatório apenas quando a data final das inscrições for "
            "prorrogada em relação ao valor atual."
        ),
    )

    class Meta:
        model = AcademicTerm
        fields = [
            "year",
            "period",
            "teaching_start_date",
            "teaching_end_date",
            "submission_start_date",
            "submission_end_date",
        ]
        widgets = {
            "teaching_start_date": forms.DateInput(
                attrs={"type": "date"}, format="%Y-%m-%d"
            ),
            "teaching_end_date": forms.DateInput(
                attrs={"type": "date"}, format="%Y-%m-%d"
            ),
            "submission_start_date": forms.DateInput(
                attrs={"type": "date"}, format="%Y-%m-%d"
            ),
            "submission_end_date": forms.DateInput(
                attrs={"type": "date"}, format="%Y-%m-%d"
            ),
        }
        labels = {
            "year": "Ano",
            "period": "Período",
            "teaching_start_date": "Data inicial",
            "teaching_end_date": "Data final",
            "submission_start_date": "Data inicial das inscrições",
            "submission_end_date": "Data final das inscrições",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if not self.instance.pk:
            self.fields.pop("reason", None)

    def clean(self):
        cleaned = super().clean()
        self._validate_period(
            cleaned,
            start_field="teaching_start_date",
            end_field="teaching_end_date",
        )
        self._validate_period(
            cleaned,
            start_field="submission_start_date",
            end_field="submission_end_date",
        )
        return cleaned

    def _validate_period(self, cleaned, *, start_field: str, end_field: str) -> None:
        start = cleaned.get(start_field)
        end = cleaned.get(end_field)
        if start and end and end < start:
            self.add_error(
                end_field,
                "A data final não pode ser anterior à data inicial.",
            )


class AcademicTermExtensionForm(forms.Form):
    """Prorrogação registrada da janela de inscrições (RGN-007)."""

    new_submission_end_date = forms.DateField(
        label="Nova data final das inscrições",
        input_formats=["%Y-%m-%d"],
        widget=forms.DateInput(
            attrs={"type": "date"},
            format="%Y-%m-%d",
        ),
    )
    reason = forms.CharField(
        label="Motivo da prorrogação",
        max_length=500,
        widget=forms.Textarea(attrs={"rows": 2}),
    )
