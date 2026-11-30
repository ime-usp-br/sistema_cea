from django import forms

from base.errors import public_domain_error

from .models import DatasetAuditReview, DatasetAuditSubmission
from .services import DatasetAuditError, validate_external_url


class DatasetSubmissionForm(forms.Form):
    """Formulário de envio/correção de dados pelo candidato."""

    channel = forms.ChoiceField(
        choices=DatasetAuditSubmission.Channel.choices,
        label="Canal de envio",
    )
    file = forms.FileField(required=False, label="Arquivo (até 10 MB)")
    external_url = forms.URLField(
        max_length=2048,
        required=False,
        assume_scheme="https",
        label="Link externo (exclusivamente HTTPS)",
    )
    external_link_declaration = forms.BooleanField(
        required=False,
        label="Declaro que o link está acessível",
    )
    desidentification_declared = forms.BooleanField(
        required=True,
        label=(
            "Declaro que os dados foram desidentificados (sem nomes, CPFs, RGs, "
            "telefones ou prontuários dos participantes)"
        ),
    )
    note = forms.CharField(widget=forms.Textarea, required=False, label="Observação")

    def clean(self):
        cleaned_data = super().clean() or {}
        channel = cleaned_data.get("channel")
        file = cleaned_data.get("file")
        external_url = cleaned_data.get("external_url")
        declaration = cleaned_data.get("external_link_declaration")

        if channel == DatasetAuditSubmission.Channel.FILE.value:
            if not file:
                self.add_error("file", "Envie um arquivo para o canal por arquivo.")
            if external_url:
                self.add_error(
                    "external_url",
                    "Não informe um link ao escolher o canal por arquivo.",
                )
        elif channel == DatasetAuditSubmission.Channel.EXTERNAL_LINK.value:
            if not external_url:
                self.add_error("external_url", "Informe a URL externa.")
            else:
                try:
                    validate_external_url(external_url)
                except DatasetAuditError as exc:
                    self.add_error("external_url", public_domain_error(exc))
            if file:
                self.add_error("file", "Não envie um arquivo ao escolher o canal por link.")
            if not declaration:
                self.add_error(
                    "external_link_declaration",
                    "Confirme a declaração de acesso ao link.",
                )
        return cleaned_data


class DatasetReviewForm(forms.Form):
    """Formulário de análise do docente."""

    outcome = forms.ChoiceField(
        choices=DatasetAuditReview.Outcome.choices,
        label="Decisão",
    )
    note = forms.CharField(
        widget=forms.Textarea,
        required=True,
        label="Justificativa",
        help_text="Justifique a decisão de auditoria.",
    )
