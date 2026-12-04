import os
from typing import cast

from django import forms
from django.core.exceptions import ValidationError
from django.forms.models import ModelChoiceIterator
from django.utils import timezone

from terms.models import AcademicTerm
from users.models import User

from .consent import DATA_USE_AUTHORIZATION_TEXT
from .models import CatalogOption, ServiceApplication
from .validators import (
    validate_br_tax_id,
    validate_contact_phone,
    validate_digits,
    validate_person_name,
)

MAX_TOTAL_ATTACHMENT_SIZE = 8 * 1024 * 1024

# Extensões consideradas seguras para upload de anexos de inscrição.
ALLOWED_ATTACHMENT_EXTENSIONS = {
    ".pdf", ".doc", ".docx", ".odt", ".rtf", ".txt",
    ".xls", ".xlsx", ".ods", ".csv",
    ".png", ".jpg", ".jpeg", ".gif", ".tiff", ".zip",
}

# MIME types proibidos (executáveis/scripts) mesmo que a extensão seja benigna.
BLOCKED_ATTACHMENT_MIME_TYPES = {
    "application/x-executable",
    "application/x-msdownload",
    "application/x-msdos-program",
    "application/x-sh",
    "application/x-php",
    "application/x-python-code",
    "application/x-msi",
    "application/java-archive",
    "text/html",
    "application/javascript",
    "text/x-php",
    "application/x-javascript",
}

YES_NO_CHOICES = [("true", "Sim"), ("false", "Não")]

REQUIRED_BANK_FIELDS = [
    "refund_account_holder_name",
    "refund_account_holder_tax_id",
    "refund_bank_name",
    "refund_branch_number",
    "refund_bank_account_number",
    "refund_bank_account_type",
]

PROJECT_DESCRIPTIVE_FIELDS = [
    "project_title",
    "context_summary",
    "general_objectives",
    "variables_and_measurements",
    "contextual_factors",
    "sampling_and_limitations",
    "data_management_plan",
    "expected_results",
    "expected_support",
]

MENTOR_REQUIRING_PURPOSES = {"undergraduate_research", "master", "doctorate"}


def _yes_no_field(label: str) -> forms.TypedChoiceField:
    return forms.TypedChoiceField(
        choices=YES_NO_CHOICES,
        widget=forms.RadioSelect,
        required=False,
        empty_value=None,
        coerce=lambda value: value == "true",
        label=label,
    )


def _is_other_option(option: CatalogOption) -> bool:
    """Options whose code is 'other' (or label starts with 'Outr') go last."""
    if option.code == "other":
        return True
    return option.label.strip().lower().startswith("outr")


class GroupedCatalogCheckboxSelect(forms.CheckboxSelectMultiple):
    """Checkboxes das opções de catálogo agrupados por categoria."""

    template_name = "applications/widgets/grouped_catalog_select.html"
    other_fields: dict[str, forms.BoundField]

    def get_context(self, name, value, attrs):
        context = super().get_context(name, value, attrs)
        if value is None:
            value = []
        if not isinstance(value, (list, tuple)):
            value = [value]
        checked = {str(v) for v in value}

        queryset = self.choices.queryset if isinstance(self.choices, ModelChoiceIterator) else []
        field_id = context["widget"]["attrs"].get("id") or f"id_{name}"

        groups = []
        other_fields = getattr(self, "other_fields", {})
        for category in CatalogOption.Category:
            options = [opt for opt in queryset if opt.category == category.value]
            if not options:
                continue
            options.sort(key=lambda opt: _is_other_option(opt))
            option_dicts = [
                {
                    "id": f"{field_id}_{opt.pk}",
                    "name": name,
                    "value": opt.pk,
                    "label": opt.label,
                    "checked": str(opt.pk) in checked,
                    "is_other": _is_other_option(opt),
                    "category": opt.category,
                    "code": opt.code,
                }
                for opt in options
            ]
            groups.append(
                {
                    "title": category.label,
                    "category": category.value,
                    "other_field": other_fields.get(category.value),
                    "other_checked": any(
                        opt["is_other"] and opt["checked"] for opt in option_dicts
                    ),
                    "options": option_dicts,
                }
            )
        context["groups"] = groups
        return context


class MultipleFileInput(forms.FileInput):
    allow_multiple_selected = True

    def value_from_datadict(self, data, files, name):
        if hasattr(files, "getlist"):
            return files.getlist(name)
        value = files.get(name)
        if value is None:
            return []
        return value if isinstance(value, (list, tuple)) else [value]


class MultipleFileField(forms.Field):
    widget = MultipleFileInput

    def to_python(self, data):
        if not data:
            return []
        return data

    def validate(self, value) -> None:
        if value in self.empty_values and self.required:
            raise forms.ValidationError(self.error_messages["required"], code="required")
        for upload in value:
            if not hasattr(upload, "size"):
                raise forms.ValidationError(self.error_messages["invalid"], code="invalid")


class ApplicationForm(forms.Form):
    term = forms.ModelChoiceField(
        queryset=AcademicTerm.objects.order_by("-year", "-period"),
        label="Período letivo",
    )
    modality = forms.ChoiceField(
        choices=ServiceApplication.Modality.choices,
        widget=forms.RadioSelect,
        label="Modalidade",
    )
    researcher_name = forms.CharField(max_length=255, label="Nome do pesquisador")
    contact_email = forms.EmailField(max_length=255, label="E-mail de contato")
    contact_email_confirmation = forms.EmailField(
        max_length=255,
        required=True,
        label="Repetir e-mail",
        error_messages={"required": "Confirme o e-mail de contato."},
    )
    contact_phone = forms.CharField(
        max_length=255,
        required=True,
        label="Telefones para contato",
        error_messages={"required": "Informe ao menos um telefone para contato."},
    )
    has_whatsapp = forms.BooleanField(required=False, label="WhatsApp")
    tax_id = forms.CharField(max_length=20, required=False, label="CPF/CNPJ")
    is_foreigner_without_cpf = forms.BooleanField(
        required=False,
        label="Sou estrangeiro(a) e não possuo CPF brasileiro",
    )
    # Paridade com o legado (StoreApplicationRequest::institution => required):
    # a origem institucional é essencial para métricas e relatórios do CEA.
    institution_name = forms.CharField(
        max_length=255, required=True, label="Instituição/Unidade"
    )
    course_name = forms.CharField(max_length=255, required=False, label="Curso")
    mentor_name = forms.CharField(max_length=255, required=False, label="Colaborador(es) ou orientador")
    catalog_options = forms.ModelMultipleChoiceField(
        queryset=CatalogOption.objects.filter(is_active=True),
        required=False,
        label="Seleções",
        widget=GroupedCatalogCheckboxSelect,
    )
    catalog_other_text = forms.CharField(max_length=255, required=False, label="Descreva 'Outro'")
    catalog_other_text_institutional_tie = forms.CharField(
        max_length=255,
        required=False,
        label="Descreva a opção “Outro” — Vínculo com a Instituição",
        widget=forms.TextInput(attrs={"autocomplete": "off"}),
    )
    catalog_other_text_project_purpose = forms.CharField(
        max_length=255,
        required=False,
        label="Descreva a opção “Outra” — Finalidade do projeto",
        widget=forms.TextInput(attrs={"autocomplete": "off"}),
    )
    catalog_other_text_knowledge_area = forms.CharField(
        max_length=255,
        required=False,
        label="Descreva a opção “Outra” — Área de conhecimento",
        widget=forms.TextInput(attrs={"autocomplete": "off"}),
    )
    catalog_other_text_funding_agency = forms.CharField(
        max_length=255,
        required=False,
        label="Descreva a opção “Outra” — Agência financiadora do projeto",
        widget=forms.TextInput(attrs={"autocomplete": "off"}),
    )
    attachments = MultipleFileField(
        required=False,
        label="Anexos",
        widget=MultipleFileInput(attrs={"multiple": True}),
    )

    project_title = forms.CharField(max_length=255, required=False, label="Título do projeto")
    context_summary = forms.CharField(widget=forms.Textarea, required=False, label="Aspectos gerais")
    general_objectives = forms.CharField(widget=forms.Textarea, required=False, label="Objetivos gerais")
    variables_and_measurements = forms.CharField(
        widget=forms.Textarea, required=False, label="Características e variáveis"
    )
    contextual_factors = forms.CharField(
        widget=forms.Textarea, required=False, label="Outras características relevantes"
    )
    sampling_and_limitations = forms.CharField(
        widget=forms.Textarea, required=False, label="Amostra, restrições e limitações"
    )
    data_management_plan = forms.CharField(widget=forms.Textarea, required=False, label="Armazenamento dos dados")
    expected_results = forms.CharField(widget=forms.Textarea, required=False, label="Conclusões esperadas")
    expected_support = forms.CharField(widget=forms.Textarea, required=False, label="Ajuda esperada do CEA")
    data_already_collected = _yes_no_field("Os dados já foram coletados")
    data_use_authorization_accepted = forms.BooleanField(
        required=False,
        label=DATA_USE_AUTHORIZATION_TEXT,
    )
    mentor_declaration_accepted = forms.BooleanField(
        required=False,
        label="Declaro que estou ciente de que o(a) meu/minha orientador(a) deverá estar presente na entrevista.",
    )

    wants_refund_receipt = _yes_no_field("Recibo para reembolso")
    refund_receipt_details = forms.CharField(
        widget=forms.Textarea,
        required=False,
        label="Dados que devem constar no recibo",
    )
    refund_account_holder_name = forms.CharField(max_length=255, required=False, label="Nome completo")
    refund_account_holder_tax_id = forms.CharField(max_length=20, required=False, label="CPF/CNPJ (dados bancários)")
    refund_bank_name = forms.CharField(max_length=255, required=False, label="Nome do banco")
    refund_branch_number = forms.CharField(max_length=50, required=False, label="Número da agência (sem DV)")
    refund_bank_account_number = forms.CharField(max_length=50, required=False, label="Número da conta")
    refund_bank_account_type = forms.ChoiceField(
        choices=[("checking", "Conta Corrente"), ("savings", "Poupança")],
        widget=forms.RadioSelect,
        required=False,
        label="Tipo da Conta",
    )

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user
        self.label_suffix = ""
        # Nomes acessíveis ajudam o preenchimento automático de identidade e
        # contato (WCAG 1.3.5 / DTC-003).
        autocomplete_attrs = {
            "researcher_name": "name",
            "contact_email": "email",
            "contact_email_confirmation": "email",
            "contact_phone": "tel",
            "tax_id": "off",
            "institution_name": "organization",
            "course_name": "organization-title",
        }
        for field_name, autocomplete in autocomplete_attrs.items():
            field = self.fields.get(field_name)
            if field is not None:
                field.widget.attrs.setdefault("autocomplete", autocomplete)
        other_fields = {}
        for category in CatalogOption.Category:
            field_name = f"catalog_other_text_{category.value}"
            if field_name in self.fields:
                other_fields[category.value] = self[field_name]
        catalog_widget = cast(
            GroupedCatalogCheckboxSelect,
            self.fields["catalog_options"].widget,
        )
        catalog_widget.other_fields = other_fields
        if not self.is_bound:
            latest_term = AcademicTerm.current()
            if latest_term:
                self.fields["term"].initial = latest_term

    def apply_error_accessibility(self) -> None:
        """Marca campos inválidos para leitores de tela no retorno do servidor.

        O HTML de erro permanece no template com ``id="error-<campo>"``; aqui
        apenas ligamos ``aria-invalid``/``aria-describedby`` ao widget para que
        o vínculo exista também quando o formulário volta do backend.
        """
        for name in self.errors:
            if name == "__all__":
                continue
            field = self.fields.get(name)
            if field is None:
                continue
            error_id = f"error-{name}"
            field.widget.attrs["aria-invalid"] = "true"
            described = str(field.widget.attrs.get("aria-describedby", "")).split()
            if error_id not in described:
                described.append(error_id)
            field.widget.attrs["aria-describedby"] = " ".join(
                item for item in described if item
            )

    def clean_tax_id(self):
        value = self.cleaned_data.get("tax_id")
        if value:
            return validate_br_tax_id(value)
        return None

    def clean_researcher_name(self):
        return validate_person_name(
            self.cleaned_data.get("researcher_name", ""),
            label="nome do pesquisador",
            require_full_name=True,
        )

    def clean_contact_phone(self):
        return validate_contact_phone(self.cleaned_data.get("contact_phone", ""))

    def clean_contact_email_confirmation(self):
        email = self.cleaned_data.get("contact_email")
        confirmation = self.cleaned_data.get("contact_email_confirmation")
        if not confirmation:
            raise forms.ValidationError("Confirme o e-mail de contato.")
        if email and confirmation != email:
            raise forms.ValidationError("Os e-mails não conferem.")
        return confirmation

    def clean_mentor_name(self):
        return validate_person_name(
            self.cleaned_data.get("mentor_name", ""),
            label="nome do orientador",
        )

    def clean_refund_account_holder_name(self):
        return validate_person_name(
            self.cleaned_data.get("refund_account_holder_name", ""),
            label="nome do titular da conta",
        )

    def clean_refund_receipt_details(self):
        value = (self.cleaned_data.get("refund_receipt_details") or "").strip()
        if value and not any(char.isalnum() for char in value):
            raise forms.ValidationError(
                "Informe os dados que devem constar no recibo (texto ou números)."
            )
        return value

    def clean_refund_bank_name(self):
        value = (self.cleaned_data.get("refund_bank_name") or "").strip()
        if value and not any(char.isalpha() for char in value):
            raise forms.ValidationError("Informe um nome de banco válido.")
        return value

    def clean_refund_branch_number(self):
        value = self.cleaned_data.get("refund_branch_number")
        if value:
            return validate_digits(
                value,
                label="número da agência",
                max_length=10,
            )
        return value

    def clean_refund_bank_account_number(self):
        value = self.cleaned_data.get("refund_bank_account_number")
        if value:
            return validate_digits(
                value,
                label="número da conta",
                max_length=20,
            )
        return value

    def clean_refund_account_holder_tax_id(self):
        value = self.cleaned_data.get("refund_account_holder_tax_id")
        if value:
            return validate_br_tax_id(value)
        return None

    def clean_attachments(self):
        files = self.cleaned_data.get("attachments") or []
        total = sum(upload.size for upload in files)
        if total > MAX_TOTAL_ATTACHMENT_SIZE:
            raise forms.ValidationError("O total de anexos excede o limite de 8 MB.")
        for upload in files:
            name = (getattr(upload, "name", "") or "").lower()
            extension = os.path.splitext(name)[1]
            content_type = (getattr(upload, "content_type", "") or "").lower()
            if extension not in ALLOWED_ATTACHMENT_EXTENSIONS:
                raise forms.ValidationError(
                    "Tipo de arquivo não permitido. Envie apenas documentos "
                    "(PDF, DOC, planilhas, imagens ou texto)."
                )
            if content_type in BLOCKED_ATTACHMENT_MIME_TYPES:
                raise forms.ValidationError(
                    "Tipo de arquivo não permitido. Envie apenas documentos "
                    "(PDF, DOC, planilhas, imagens ou texto)."
                )
        return files

    def clean(self):
        cleaned_data = super().clean() or {}
        modality = cleaned_data.get("modality")
        catalog_options = cleaned_data.get("catalog_options") or []

        if cleaned_data.get("has_whatsapp") and cleaned_data.get("contact_phone"):
            try:
                validate_contact_phone(
                    cleaned_data["contact_phone"],
                    require_whatsapp=True,
                )
            except ValidationError as exc:
                self.add_error("contact_phone", exc)

        if not cleaned_data.get("data_use_authorization_accepted"):
            self.add_error(
                "data_use_authorization_accepted",
                "A autorização de uso dos dados é obrigatória.",
            )

        owner = getattr(self, "user", None)
        if (
            owner is not None
            and getattr(owner, "codpes", None) is None
            and not cleaned_data.get("tax_id")
            and not cleaned_data.get("is_foreigner_without_cpf")
        ):
            self.add_error(
                "tax_id",
                "Informe o CPF/CNPJ ou marque 'Sou estrangeiro(a) e não possuo "
                "CPF brasileiro'.",
            )

        by_category: dict[str, list] = {}
        for option in catalog_options:
            by_category.setdefault(option.category, []).append(option)
        for _category, opts in by_category.items():
            if len(opts) > 1:
                self.add_error(
                    "catalog_options",
                    "Selecione apenas uma opção por seção.",
                )
                break
        legacy_other_text = cleaned_data.get("catalog_other_text")
        for option in catalog_options:
            if option.code != "other":
                continue
            field_name = f"catalog_other_text_{option.category}"
            if field_name not in self.fields:
                continue
            if not cleaned_data.get(field_name) and not legacy_other_text:
                self.add_error(
                    field_name,
                    "Informe o texto complementar para a opção 'Outro'.",
                )

        if modality == ServiceApplication.Modality.PROJECT:
            if not cleaned_data.get("data_already_collected"):
                self.add_error(
                    "data_already_collected",
                    "Para solicitar assessoria em Projeto é necessário já ter coletado os dados.",
                )
            for field_name in PROJECT_DESCRIPTIVE_FIELDS:
                if not (cleaned_data.get(field_name) or "").strip():
                    self.add_error(
                        field_name,
                        "Este campo é obrigatório para inscrições de Projeto.",
                    )
            term = AcademicTerm.current()
            today = timezone.localdate()
            if term is None:
                self.add_error(
                    "term",
                    "Nenhum semestre vigente cadastrado para receber inscrições.",
                )
            elif (
                term.submission_start_date is None
                or term.submission_end_date is None
            ):
                self.add_error(
                    "term",
                    "A janela de inscrição do semestre vigente não está "
                    "configurada (datas inicial e final são obrigatórias).",
                )
            elif not (
                term.submission_start_date
                <= today
                <= term.submission_end_date
            ):
                self.add_error(
                    "term",
                    "A inscrição está fora do período de inscrições de Projetos "
                    f"({term.submission_start_date:%d/%m/%Y} a "
                    f"{term.submission_end_date:%d/%m/%Y}).",
                )

        purposes = {
            option.code for option in catalog_options if option.category == CatalogOption.Category.PROJECT_PURPOSE
        }
        if purposes & MENTOR_REQUIRING_PURPOSES:
            if not (cleaned_data.get("mentor_name") or "").strip():
                self.add_error(
                    "mentor_name",
                    "Informe o nome do orientador.",
                )
            if not cleaned_data.get("mentor_declaration_accepted"):
                self.add_error(
                    "mentor_declaration_accepted",
                    "A declaração de presença do orientador é obrigatória.",
                )

        if cleaned_data.get("wants_refund_receipt"):
            for field_name in REQUIRED_BANK_FIELDS + ["refund_receipt_details"]:
                if not cleaned_data.get(field_name):
                    self.add_error(
                        field_name,
                        "Este campo é obrigatório quando há recibo de reembolso.",
                    )
        return cleaned_data

    def catalog_other_texts(self) -> dict[str, str]:
        texts: dict[str, str] = {}
        for category in CatalogOption.Category:
            value = self.cleaned_data.get(f"catalog_other_text_{category.value}")
            if value:
                texts[category.value] = value
        return texts


class FinalDecisionForm(forms.Form):
    """Formulário do Parecer Final soberano (RN-030)."""

    decision = forms.ChoiceField(
        choices=ServiceApplication.FinalDecision.choices,
        label="Resultado do Parecer Final",
    )
    note = forms.CharField(
        widget=forms.Textarea,
        required=False,
        label="Fundamentação / observação",
    )
    acknowledge_divergence = forms.BooleanField(
        required=False,
        label="Estou ciente do alerta de divergência em relação à auditoria",
    )
    exception_approved_by = forms.ModelChoiceField(
        queryset=User.objects.none(),
        required=False,
        label="Aprovador superior da exceção de segregação",
        help_text=(
            "Obrigatório somente quando você revisou a auditoria desta inscrição."
        ),
    )
    exception_reason = forms.CharField(
        widget=forms.Textarea(attrs={"rows": 2}),
        required=False,
        label="Motivo da exceção de segregação",
    )

    def __init__(self, *args, actor=None, application=None, **kwargs):
        super().__init__(*args, **kwargs)
        from django.db.models import Q

        self.application = application
        candidates = User.objects.filter(
            Q(is_superuser=True) | Q(role=User.Role.ADMINISTRATOR),
            is_active=True,
        ).order_by("full_name", "username")
        if actor is not None:
            candidates = candidates.exclude(pk=actor.pk)
        approver_field = cast(
            forms.ModelChoiceField, self.fields["exception_approved_by"]
        )
        approver_field.queryset = candidates

    def clean(self):
        cleaned_data = super().clean() or {}
        decision = cleaned_data.get("decision")
        if decision and self.application is not None:
            from .final_decision import is_divergent

            if is_divergent(self.application, decision):
                if not (cleaned_data.get("note") or "").strip():
                    self.add_error(
                        "note",
                        "O Parecer divergente da auditoria exige fundamentação.",
                    )
                if not cleaned_data.get("acknowledge_divergence"):
                    self.add_error(
                        "acknowledge_divergence",
                        "Confirme a ciência do alerta de divergência para "
                        "registrar o Parecer Final.",
                    )
        return cleaned_data


class ApplicationContactUpdateForm(forms.ModelForm):
    """Edição cadastral/de contato pela Secretaria (DSAR mediado, RN-040)."""

    reason = forms.CharField(
        widget=forms.Textarea(attrs={"rows": 3}),
        label="Motivo da alteração",
        required=True,
    )

    class Meta:
        model = ServiceApplication
        fields = [
            "researcher_name",
            "contact_email",
            "contact_phone",
            "tax_id",
            "institution_name",
            "course_name",
            "mentor_name",
            "has_whatsapp",
        ]
        labels = {
            "researcher_name": "Nome do pesquisador",
            "contact_email": "E-mail de contato",
            "contact_phone": "Telefone de contato",
            "tax_id": "CPF/CNPJ",
            "institution_name": "Instituição/Unidade",
            "course_name": "Curso",
            "mentor_name": "Colaborador(es) ou orientador",
            "has_whatsapp": "Telefone possui WhatsApp",
        }


class CancellationForm(forms.Form):
    """Motivo obrigatório para Cancelamento/Lixeira."""

    reason = forms.CharField(
        widget=forms.Textarea,
        label="Motivo",
        required=True,
    )
