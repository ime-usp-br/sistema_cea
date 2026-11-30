from typing import cast

from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import PermissionDenied
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views import View
from django.views.generic import DetailView, FormView, TemplateView

from base.errors import public_domain_error
from base.pagination import PAGE_SIZE_CHOICES, paginate
from payments.billing import fee_status_label
from payments.models import PaymentInstrument
from payments.services import RefundRequestService
from terms.models import AcademicTerm
from terms.utils import resolve_term, term_filter_id
from users.mixins import RoleRequiredMixin
from users.models import User

from .access_log import record_access, record_read_access
from .cancellation import (
    ApplicationCancellationService,
    ApplicationSoftDeleteService,
    CancellationError,
)
from .consent import (
    DATA_USE_AUTHORIZATION_HASH,
    DATA_USE_AUTHORIZATION_VERSION,
    DATA_USE_LEGAL_BASIS,
)
from .dsar import (
    DataSubjectRequestError,
    DataSubjectRequestService,
    RetainedDataSummaryService,
)
from .events import record_application_event
from .final_decision import (
    FinalDecisionError,
    FinalDecisionService,
    current_audit_reviewer_id,
)
from .forms import ApplicationContactUpdateForm, ApplicationForm, FinalDecisionForm
from .models import (
    ApplicationEvent,
    DataAccessLog,
    DataSubjectRequest,
    ServiceApplication,
)
from .privacy import (
    ContactUpdateService,
    PrivacyError,
    SubjectAnonymizationService,
)
from .services import (
    ApplicationOutsideWindowError,
    ApplicationSubmissionError,
    ApplicationSubmissionService,
    TermTransferError,
    TermTransferService,
)

_LIFECYCLE_CHOICES = ServiceApplication.LifecycleStatus.choices
_MODALITY_CHOICES = ServiceApplication.Modality.choices


def _search_filter(queryset, request):
    """Busca textual por protocolo, nome ou e-mail (RN-036)."""
    query = (request.GET.get("q") or "").strip()
    if query:
        queryset = queryset.filter(
            Q(protocol__icontains=query)
            | Q(researcher_name__icontains=query)
            | Q(contact_email__icontains=query)
            | Q(legacy_contact_email__icontains=query)
        )
    return queryset


def _select_filters(queryset, request):
    status = (request.GET.get("status") or "").strip()
    modality = (request.GET.get("modality") or "").strip()
    if status:
        queryset = queryset.filter(lifecycle_status=status)
    if modality:
        queryset = queryset.filter(modality=modality)
    return queryset


def _filter_context(request, page_obj, page_size) -> dict:
    return {
        "page_obj": page_obj,
        "page_size": page_size,
        "page_size_choices": PAGE_SIZE_CHOICES,
        "q": (request.GET.get("q") or "").strip(),
        "selected_status": (request.GET.get("status") or "").strip(),
        "selected_modality": (request.GET.get("modality") or "").strip(),
        "status_choices": _LIFECYCLE_CHOICES,
        "modality_choices": _MODALITY_CHOICES,
    }


class CandidateDashboardView(LoginRequiredMixin, TemplateView):
    template_name = "applications/dashboard.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        owner = cast(User, self.request.user)
        context["applications"] = ServiceApplication.objects.filter(owner=owner)
        return context


class CreateApplicationView(LoginRequiredMixin, FormView):
    template_name = "applications/application_form.html"
    form_class = ApplicationForm

    @staticmethod
    def _project_submission_open(term: AcademicTerm | None) -> bool:
        if term is None:
            return False
        if term.submission_start_date is None or term.submission_end_date is None:
            return False
        today = timezone.localdate()
        return term.submission_start_date <= today <= term.submission_end_date

    @staticmethod
    def _project_submission_message(term: AcademicTerm | None) -> str:
        if term is None:
            return "Nenhum período letivo está cadastrado para receber inscrições."
        if term.submission_start_date and term.submission_end_date:
            return (
                "Período de inscrições de Projetos: "
                f"{term.submission_start_date:%d/%m/%Y} a "
                f"{term.submission_end_date:%d/%m/%Y}."
            )
        return "O período de inscrição para Projetos não está configurado no sistema."

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        term = AcademicTerm.current()
        is_open = self._project_submission_open(term)
        context["selected_term"] = term
        context["project_submission_open"] = is_open
        context["project_submission_message"] = (
            self._project_submission_message(term)
            if not is_open
            else ""
        )
        context["requires_tax_id"] = not bool(
            getattr(self.request.user, "codpes", None)
        )
        context["data_use_authorization_version"] = (
            DATA_USE_AUTHORIZATION_VERSION
        )
        context["data_use_legal_basis"] = DATA_USE_LEGAL_BASIS
        return context

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["user"] = self.request.user
        return kwargs

    def form_valid(self, form):
        service = ApplicationSubmissionService()
        owner = cast(User, self.request.user)
        try:
            application = service.create_application(
                owner=owner,
                modality=form.cleaned_data["modality"],
                researcher_name=form.cleaned_data["researcher_name"],
                contact_email=form.cleaned_data["contact_email"],
                contact_phone=form.cleaned_data.get("contact_phone"),
                has_whatsapp=form.cleaned_data.get("has_whatsapp", False),
                tax_id=form.cleaned_data.get("tax_id"),
                institution_name=form.cleaned_data.get("institution_name"),
                course_name=form.cleaned_data.get("course_name"),
                mentor_name=form.cleaned_data.get("mentor_name"),
                project_title=form.cleaned_data.get("project_title"),
                context_summary=form.cleaned_data.get("context_summary"),
                general_objectives=form.cleaned_data.get("general_objectives"),
                variables_and_measurements=form.cleaned_data.get(
                    "variables_and_measurements"
                ),
                contextual_factors=form.cleaned_data.get("contextual_factors"),
                sampling_and_limitations=form.cleaned_data.get(
                    "sampling_and_limitations"
                ),
                data_management_plan=form.cleaned_data.get("data_management_plan"),
                expected_results=form.cleaned_data.get("expected_results"),
                expected_support=form.cleaned_data.get("expected_support"),
                data_already_collected=form.cleaned_data.get(
                    "data_already_collected"
                ),
                data_use_authorization_accepted=form.cleaned_data.get(
                    "data_use_authorization_accepted", False
                ),
                data_use_authorization_version=DATA_USE_AUTHORIZATION_VERSION,
                data_use_authorization_hash=DATA_USE_AUTHORIZATION_HASH,
                data_use_legal_basis=DATA_USE_LEGAL_BASIS,
                is_foreigner_without_cpf=bool(
                    form.cleaned_data.get("is_foreigner_without_cpf")
                ),
                mentor_declaration_accepted=form.cleaned_data.get(
                    "mentor_declaration_accepted", False
                ),
                wants_refund_receipt=bool(
                    form.cleaned_data.get("wants_refund_receipt")
                ),
                refund_receipt_details=form.cleaned_data.get(
                    "refund_receipt_details"
                ),
                refund_account_holder_name=form.cleaned_data.get(
                    "refund_account_holder_name"
                ),
                refund_account_holder_tax_id=form.cleaned_data.get(
                    "refund_account_holder_tax_id"
                ),
                refund_bank_name=form.cleaned_data.get("refund_bank_name"),
                refund_branch_number=form.cleaned_data.get("refund_branch_number"),
                refund_bank_account_number=form.cleaned_data.get(
                    "refund_bank_account_number"
                ),
                refund_bank_account_type=form.cleaned_data.get(
                    "refund_bank_account_type"
                ),
                catalog_option_ids=[
                    option.pk
                    for option in form.cleaned_data.get("catalog_options", [])
                ],
                catalog_other_text=form.cleaned_data.get("catalog_other_text"),
                catalog_other_texts=form.catalog_other_texts(),
                attachments=form.cleaned_data.get("attachments") or [],
            )
        except ApplicationOutsideWindowError as exc:
            form.add_error("term", public_domain_error(exc))
            return self.form_invalid(form)
        except ApplicationSubmissionError as exc:
            form.add_error(None, public_domain_error(exc))
            return self.form_invalid(form)
        messages.success(
            self.request,
            f"Inscrição enviada com sucesso! Guarde o protocolo {application.protocol}.",
        )
        return redirect(reverse("applications:detail", args=[application.protocol]))

    def form_invalid(self, form):
        form.apply_error_accessibility()
        return super().form_invalid(form)


class ApplicationDetailView(LoginRequiredMixin, DetailView):
    model = ServiceApplication
    template_name = "applications/application_detail.html"
    slug_field = "protocol"
    slug_url_kwarg = "protocol"

    def get(self, request, *args, **kwargs):
        response = super().get(request, *args, **kwargs)
        record_read_access(
            actor=request.user,
            request=request,
            object_type="service_application",
            object_id=self.object.pk,
            path=request.path,
        )
        return response

    def get_queryset(self):
        user = cast(User, self.request.user)
        if (
            user.role
            in {
                User.Role.SECRETARIAT,
                User.Role.ADMINISTRATOR,
                User.Role.TEACHER,
            }
            or user.is_superuser
        ):
            return ServiceApplication.objects.select_related(
                "term", "owner", "project_screening", "consultation_meeting"
            ).prefetch_related(
                "catalog_selections__option",
                "attachments__file_asset",
                "events__actor",
                "audit_submissions__file_asset",
                "audit_submissions__submitted_by",
                "audit_submissions__reviews__reviewer",
                "audit_submissions__resolutions__decided_by",
                "audit_submissions__resolutions__target_term",
                "fee_requirements__payment_instruments__bank_slip_instrument",
                "fee_requirements__payment_instruments__manual_confirmation",
                "refund_requests",
                "data_subject_requests__requester",
                "data_subject_requests__mediated_by",
            )
        return (
            ServiceApplication.objects.filter(owner=user)
            .select_related("term", "owner", "project_screening", "consultation_meeting")
            .prefetch_related(
                "catalog_selections__option",
                "attachments__file_asset",
                "events__actor",
                "audit_submissions__file_asset",
                "audit_submissions__submitted_by",
                "fee_requirements__payment_instruments__bank_slip_instrument",
                "fee_requirements__payment_instruments__manual_confirmation",
                "refund_requests",
                "data_subject_requests__requester",
                "data_subject_requests__mediated_by",
            )
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        application = self.object
        user = cast(User, self.request.user)
        # CPF e dados financeiros: visíveis ao dono, Secretaria e Admin;
        # ocultos ao Docente (ARCHITECTURE.md §7.3/§38.2).
        context["can_view_financial"] = (
            user.is_superuser
            or user.role in {User.Role.SECRETARIAT, User.Role.ADMINISTRATOR}
            or (user.role == User.Role.CANDIDATE and application.owner_id == user.pk)
        )
        # Catálogo agrupado por categoria (Vínculo/Finalidade/Agência/Área).
        catalog: dict[str, list[str]] = {}
        for selection in application.catalog_selections.all():
            value = selection.option.label
            if selection.other_text:
                value = f"{value} — {selection.other_text}"
            catalog.setdefault(selection.option.category, []).append(value)
        context["catalog_by_category"] = catalog

        # Boletos da inscrição para as ações administrativas (Gap D).
        # Os instrumentos vêm do prefetch do queryset; nenhuma consulta por
        # taxa/instrumento é disparada aqui (RN-036/PERF).
        paid_states = {
            PaymentInstrument.State.PAID,
            PaymentInstrument.State.MANUAL_CONFIRMED,
        }
        today = timezone.localdate()
        financial_rows = []
        slips = []
        for fee in application.fee_requirements.all():
            instruments = []
            fee_instruments = list(fee.payment_instruments.all())
            for instrument in fee_instruments:
                slip = getattr(instrument, "bank_slip_instrument", None)
                already_paid = instrument.state in paid_states
                can_confirm = bool(
                    slip is not None
                    and slip.due_date is not None
                    and slip.due_date <= today
                    and not already_paid
                )
                if slip is not None:
                    slips.append(slip)
                instruments.append(
                    {
                        "instrument": instrument,
                        "slip": slip,
                        "can_confirm": can_confirm,
                    }
                )
            financial_rows.append(
                {
                    "fee": fee,
                    "instruments": instruments,
                    "is_paid": any(
                        instrument.state in paid_states
                        for instrument in fee_instruments
                    ),
                }
            )
        context["financial_rows"] = financial_rows
        slips.sort(key=lambda slip: slip.created_at, reverse=True)
        context["slips"] = slips
        refund_service = RefundRequestService()
        context["refund_available_amount"] = refund_service.available_for_refund(application)
        context["can_request_refund"] = (
            context["refund_available_amount"] > 0
            and refund_service.is_eligible(application)
        )
        if user.is_superuser or user.role in {
            User.Role.SECRETARIAT,
            User.Role.ADMINISTRATOR,
        }:
            context["contact_form"] = ApplicationContactUpdateForm(instance=application)
        context["data_subject_requests"] = application.data_subject_requests.all()
        context["can_open_dsar"] = bool(
            user.is_superuser
            or user.role in {User.Role.SECRETARIAT, User.Role.ADMINISTRATOR}
            or (
                user.role == User.Role.CANDIDATE
                and application.owner_id == user.pk
            )
        )
        return context


def _schedule_url_name(application: ServiceApplication) -> str | None:
    """Rota de agendamento indicada para o status atual (atalho do legado)."""
    if (
        application.lifecycle_status
        == ServiceApplication.LifecycleStatus.AWAITING_SCREENING_SCHEDULING
    ):
        return "meetings:screening_schedule"
    if (
        application.lifecycle_status
        == ServiceApplication.LifecycleStatus.AWAITING_CONSULTATION_SCHEDULING
    ):
        return "meetings:consultation_schedule"
    return None


class ApplicationListView(RoleRequiredMixin, View):
    """Secretaria/administrador visualiza todas as inscrições (visão geral).

    Alinhada ao legado: exibe protocolo, data, modalidade, nome, e-mail, status,
    taxas com status de cobrança e ações (ver, PDF, transferir, mudar modalidade,
    excluir). Filtra por período letivo com default no semestre atual.
    """

    allowed_roles = frozenset({User.Role.SECRETARIAT, User.Role.ADMINISTRATOR})
    template_name = "applications/application_list.html"

    def get(self, request):
        terms = AcademicTerm.cached_list()
        raw_term = term_filter_id(request)
        selected_term = None if raw_term == "all" else resolve_term(request)

        applications = (
            ServiceApplication.objects.select_related("term")
            .prefetch_related("fee_requirements__payment_instruments")
            .order_by("-created_at")
        )
        if selected_term is not None:
            applications = applications.filter(term=selected_term)
        applications = _select_filters(_search_filter(applications, request), request)

        page_obj, page_size = paginate(request, applications)
        rows = [self._row(app) for app in page_obj.object_list]

        if selected_term is not None:
            selected_term_id: str | None = str(selected_term.pk)
        elif raw_term == "all":
            selected_term_id = "all"
        else:
            selected_term_id = None

        return render(
            request,
            self.template_name,
            {
                "rows": rows,
                "terms": terms,
                "selected_term_id": selected_term_id,
                "selected_term": selected_term,
                "show_all": raw_term == "all",
                **_filter_context(request, page_obj, page_size),
            },
        )

    @staticmethod
    def _fee_status(fee) -> str:
        return fee_status_label(fee)

    @classmethod
    def _row(cls, application: ServiceApplication) -> dict:
        fees_info = []
        show_generate_slip = False
        for fee in application.fee_requirements.all():
            status = cls._fee_status(fee)
            if not fee.is_waived and status != "Pago":
                show_generate_slip = True
            fees_info.append(
                {
                    "label": fee.get_fee_type_display(),
                    "amount": fee.amount,
                    "status": status,
                }
            )
        return {
            "application": application,
            "fees_info": fees_info,
            "schedule_url_name": _schedule_url_name(application),
            "show_generate_slip": show_generate_slip,
        }


class EventListView(RoleRequiredMixin, View):
    """Histórico de eventos das inscrições, filtrável por semestre (legado)."""

    allowed_roles = frozenset({User.Role.SECRETARIAT, User.Role.ADMINISTRATOR})
    template_name = "applications/event_list.html"

    def get(self, request):
        terms = AcademicTerm.cached_list()
        raw_term = term_filter_id(request)
        selected_term = None if raw_term == "all" else resolve_term(request)

        events = (
            ApplicationEvent.objects.select_related("application", "actor")
            .order_by("-occurred_at")
        )
        if selected_term is not None:
            events = events.filter(application__term=selected_term)
        query = (request.GET.get("q") or "").strip()
        if query:
            events = events.filter(
                Q(application__protocol__icontains=query)
                | Q(application__researcher_name__icontains=query)
                | Q(application__contact_email__icontains=query)
                | Q(application__legacy_contact_email__icontains=query)
                | Q(event_code__icontains=query)
                | Q(description__icontains=query)
            )
        status = (request.GET.get("status") or "").strip()
        modality = (request.GET.get("modality") or "").strip()
        if status:
            events = events.filter(application__lifecycle_status=status)
        if modality:
            events = events.filter(application__modality=modality)

        page_obj, page_size = paginate(request, events)

        return render(
            request,
            self.template_name,
            {
                "events": page_obj.object_list,
                "terms": terms,
                "selected_term": selected_term,
                "selected_term_id": (
                    str(selected_term.pk)
                    if selected_term is not None
                    else ("all" if raw_term == "all" else None)
                ),
                **_filter_context(request, page_obj, page_size),
            },
        )


class DataAccessLogListView(LoginRequiredMixin, View):
    """Listagem somente leitura do log de leitura docente (RGN-002).

    Acesso restrito a Administrador, superusuário ou perfil de Auditoria com a
    permissão ``applications.view_dataaccesslog``. A própria consulta é
    registrada na trilha, sem expor nomes ou e-mails.
    """

    template_name = "applications/read_log_list.html"

    @staticmethod
    def _allowed(user) -> bool:
        if not getattr(user, "is_authenticated", False):
            return False
        if user.is_superuser or getattr(user, "role", None) == User.Role.ADMINISTRATOR:
            return True
        return bool(
            user.is_staff and user.has_perm("applications.view_dataaccesslog")
        )

    def dispatch(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            return self.handle_no_permission()
        if not self._allowed(request.user):
            raise PermissionDenied("Você não tem permissão para acessar esta área.")
        return super().dispatch(request, *args, **kwargs)

    def get(self, request):
        logs = DataAccessLog.objects.order_by("-created_at")
        page_obj, page_size = paginate(request, logs)
        record_access(
            actor=request.user,
            request=request,
            object_type="data_access_log",
            object_id="list",
            path=request.path,
            force=True,
        )
        return render(
            request,
            self.template_name,
            {
                "logs": page_obj.object_list,
                "page_obj": page_obj,
                "page_size": page_size,
                "page_size_choices": PAGE_SIZE_CHOICES,
            },
        )


class ApplicationModalityChangeView(RoleRequiredMixin, View):
    """Secretaria muda a modalidade de uma inscrição (Projeto <-> Consulta)."""

    allowed_roles = frozenset({User.Role.SECRETARIAT, User.Role.ADMINISTRATOR})

    def post(self, request, protocol: str):
        from payments.modality import ModalityChangeError, ModalityChangeService

        application = get_object_or_404(ServiceApplication, protocol=protocol)
        user = cast(User, request.user)
        service = ModalityChangeService()
        note = (request.POST.get("note") or "").strip() or None
        try:
            if application.modality == ServiceApplication.Modality.PROJECT:
                service.convert_to_consultation(
                    application=application, decided_by=user, note=note
                )
            else:
                service.convert_to_project(
                    application=application, decided_by=user, note=note
                )
        except (ModalityChangeError, ValueError) as exc:
            messages.error(request, public_domain_error(exc))
            return redirect(reverse("applications:detail", args=[protocol]))
        messages.success(request, "Modalidade convertida com sucesso.")
        return redirect(reverse("applications:detail", args=[protocol]))


class ApplicationCancelView(LoginRequiredMixin, View):
    """Cancelamento formal pelo Candidato ou pela Secretaria (RN-012)."""

    def post(self, request, protocol: str):
        user = cast(User, request.user)
        if user.role in {User.Role.SECRETARIAT, User.Role.ADMINISTRATOR} or user.is_superuser:
            application = get_object_or_404(ServiceApplication, protocol=protocol)
            by_candidate = False
        else:
            application = get_object_or_404(
                ServiceApplication, protocol=protocol, owner=user
            )
            by_candidate = True
        reason = (request.POST.get("reason") or "").strip()
        try:
            ApplicationCancellationService().cancel(
                application=application,
                actor=user,
                reason=reason,
                by_candidate=by_candidate,
            )
        except (CancellationError, ValueError) as exc:
            messages.error(request, public_domain_error(exc))
        else:
            messages.success(request, "Inscrição cancelada.")
        return redirect(reverse("applications:detail", args=[protocol]))


class ApplicationDeleteView(RoleRequiredMixin, View):
    """Envia a inscrição para a Lixeira (soft delete) com motivo (RN-013)."""

    allowed_roles = frozenset({User.Role.SECRETARIAT, User.Role.ADMINISTRATOR})

    def post(self, request, protocol: str):
        application = get_object_or_404(ServiceApplication, protocol=protocol)
        reason = (request.POST.get("reason") or "").strip()
        try:
            ApplicationSoftDeleteService().send_to_trash(
                application=application,
                actor=cast(User, request.user),
                reason=reason,
            )
        except (CancellationError, ValueError) as exc:
            messages.error(request, public_domain_error(exc))
            return redirect(reverse("applications:detail", args=[protocol]))
        messages.success(request, "Inscrição enviada para a Lixeira.")
        return redirect(reverse("applications:list"))


class ApplicationDeletedListView(RoleRequiredMixin, View):
    """Lixeira: inscrições com exclusão lógica, com restauração (paridade legado)."""

    allowed_roles = frozenset({User.Role.SECRETARIAT, User.Role.ADMINISTRATOR})
    template_name = "applications/application_deleted_list.html"

    def get(self, request):
        terms = AcademicTerm.cached_list()
        raw_term = term_filter_id(request)
        selected_term = None if raw_term == "all" else resolve_term(request)

        applications = (
            ServiceApplication.all_objects.filter(soft_deleted_at__isnull=False)
            .select_related("term", "owner")
            .order_by("-soft_deleted_at")
        )
        if selected_term is not None:
            applications = applications.filter(term=selected_term)
        applications = _select_filters(_search_filter(applications, request), request)

        page_obj, page_size = paginate(request, applications)

        return render(
            request,
            self.template_name,
            {
                "applications": page_obj.object_list,
                "terms": terms,
                "selected_term": selected_term,
                "selected_term_id": (
                    str(selected_term.pk)
                    if selected_term is not None
                    else ("all" if raw_term == "all" else None)
                ),
                **_filter_context(request, page_obj, page_size),
            },
        )


class ApplicationRestoreView(RoleRequiredMixin, View):
    """Restaura uma inscrição previamente excluída (soft delete)."""

    allowed_roles = frozenset({User.Role.SECRETARIAT, User.Role.ADMINISTRATOR})

    def post(self, request, protocol: str):
        application = get_object_or_404(
            ServiceApplication.all_objects, protocol=protocol
        )
        application.restore()
        ApplicationEvent.objects.create(
            application=application,
            event_code="application.restored",
            actor=cast(User, request.user),
            description="Inscrição restaurada pela Secretaria.",
        )
        return redirect(reverse("applications:deleted_list"))


class ApplicationContactUpdateView(RoleRequiredMixin, View):
    """Secretaria corrige dados cadastrais/de contato com motivo (RN-040)."""

    allowed_roles = frozenset({User.Role.SECRETARIAT, User.Role.ADMINISTRATOR})

    def post(self, request, protocol: str):
        application = get_object_or_404(ServiceApplication, protocol=protocol)
        form = ApplicationContactUpdateForm(request.POST, instance=application)
        if not form.is_valid():
            for field, errors in form.errors.items():
                label = form.fields[field].label if field in form.fields else field
                for error in errors:
                    messages.error(request, f"{label}: {error}")
            return redirect(reverse("applications:detail", args=[protocol]))
        try:
            changed = ContactUpdateService().update(
                application=application,
                actor=cast(User, request.user),
                reason=form.cleaned_data.get("reason", ""),
                data={
                    field: form.cleaned_data.get(field)
                    for field in form.cleaned_data
                    if field not in {"reason"}
                },
            )
        except PrivacyError as exc:
            messages.error(request, public_domain_error(exc))
        else:
            messages.success(
                request,
                "Dados cadastrais atualizados: " + ", ".join(changed) + ".",
            )
        return redirect(reverse("applications:detail", args=[protocol]))


class ApplicationAnonymizeView(RoleRequiredMixin, View):
    """Pseudonimização reversível de PII, restrita ao Administrador."""

    allowed_roles = frozenset({User.Role.ADMINISTRATOR})

    def post(self, request, protocol: str):
        application = get_object_or_404(ServiceApplication, protocol=protocol)
        reason = (request.POST.get("reason") or "").strip()
        confirm = request.POST.get("confirm") == "on"
        try:
            result = SubjectAnonymizationService().pseudonymize(
                application=application,
                actor=cast(User, request.user),
                reason=reason,
                confirm=confirm,
            )
        except PrivacyError as exc:
            messages.error(request, public_domain_error(exc))
        else:
            messages.success(
                request,
                "PII pseudonimizada sob custódia de chave para "
                f"{result['applications']} inscrição(ões); "
                f"{result['files_pseudonymized']} arquivo(s) pessoal(is) "
                f"pseudonimizado(s) (chave v{result['key_version']}).",
            )
        return redirect(reverse("applications:detail", args=[protocol]))


class DataSubjectRequestCreateView(LoginRequiredMixin, View):
    """Abre um pedido de titular (DSAR) para mediação humana (RGN-015)."""

    template_name = "applications/dsar_create.html"

    def _get_application(self, request, protocol: str) -> ServiceApplication:
        application = get_object_or_404(ServiceApplication, protocol=protocol)
        user = cast(User, request.user)
        is_staff = user.is_superuser or user.role in {
            User.Role.SECRETARIAT,
            User.Role.ADMINISTRATOR,
        }
        is_owner = (
            user.role == User.Role.CANDIDATE
            and application.owner_id == user.pk
        )
        if not (is_staff or is_owner):
            raise PermissionDenied(
                "Somente o titular da inscrição ou a Secretaria podem abrir o pedido."
            )
        return application

    def get(self, request, protocol: str):
        application = self._get_application(request, protocol)
        return render(
            request,
            self.template_name,
            {
                "object": application,
                "request_types": DataSubjectRequest.RequestType.choices,
            },
        )

    def post(self, request, protocol: str):
        application = self._get_application(request, protocol)
        try:
            DataSubjectRequestService().create(
                application=application,
                requester=cast(User, request.user),
                request_type=(request.POST.get("request_type") or "").strip(),
                description=(request.POST.get("description") or "").strip(),
            )
        except DataSubjectRequestError as exc:
            messages.error(request, public_domain_error(exc))
        else:
            messages.success(
                request,
                "Pedido de titular registrado para mediação da Secretaria.",
            )
        return redirect(reverse("applications:detail", args=[protocol]))


class DataSubjectRequestMediateView(RoleRequiredMixin, View):
    """Secretaria/Administrador registram a mediação do DSAR (RGN-015)."""

    allowed_roles = frozenset(
        {User.Role.SECRETARIAT, User.Role.ADMINISTRATOR}
    )
    template_name = "applications/dsar_mediate.html"

    def _get_dsar(self, protocol: str, pk: int):
        return get_object_or_404(
            DataSubjectRequest.objects.select_related(
                "application", "requester", "mediated_by"
            ),
            pk=pk,
            application__protocol=protocol,
        )

    def get(self, request, protocol: str, pk: int):
        dsar = self._get_dsar(protocol, pk)
        return render(
            request,
            self.template_name,
            {
                "dsar": dsar,
                "object": dsar.application,
                "statuses": DataSubjectRequest.Status.choices,
            },
        )

    def post(self, request, protocol: str, pk: int):
        dsar = self._get_dsar(protocol, pk)
        try:
            DataSubjectRequestService().mediate(
                dsar=dsar,
                actor=cast(User, request.user),
                status=(request.POST.get("status") or "").strip(),
                note=(request.POST.get("note") or "").strip(),
            )
        except DataSubjectRequestError as exc:
            messages.error(request, public_domain_error(exc))
        else:
            messages.success(request, "Mediação do pedido registrada.")
        return redirect(reverse("applications:detail", args=[protocol]))


class RetainedDataView(RoleRequiredMixin, View):
    """Único endpoint que expõe metadados de dados retidos, só ao Admin."""

    allowed_roles = frozenset({User.Role.ADMINISTRATOR})
    template_name = "applications/retained_data.html"

    def get(self, request, protocol: str):
        application = get_object_or_404(
            ServiceApplication.all_objects, protocol=protocol
        )
        summary = RetainedDataSummaryService().summarize(application)
        record_application_event(
            application=application,
            event_code="privacy.retained_data_accessed",
            actor=cast(User, request.user),
            description=(
                "Acesso administrativo aos metadados de dados retidos."
            ),
            metadata={
                "actor_id": request.user.pk,
                "protocol": application.protocol,
                "categories": summary["categories"],
                "accessed_at": timezone.now().isoformat(),
            },
        )
        return render(
            request,
            self.template_name,
            {"object": application, "summary": summary},
        )


class TransferSemesterView(RoleRequiredMixin, View):
    """Secretaria transfere uma inscrição para o próximo semestre (RN-033)."""

    allowed_roles = frozenset({User.Role.SECRETARIAT, User.Role.ADMINISTRATOR})

    def post(self, request, protocol: str):
        application = get_object_or_404(ServiceApplication, protocol=protocol)
        user = cast(User, request.user)
        note = (request.POST.get("note") or "").strip() or None
        try:
            TermTransferService().transfer_to_next_semester(
                application, decided_by=user, note=note
            )
        except (TermTransferError, ValueError) as exc:
            messages.error(request, public_domain_error(exc))
        else:
            messages.success(request, "Transferência de semestre processada.")
        return redirect(reverse("applications:detail", args=[protocol]))


class FinalDecisionListView(RoleRequiredMixin, View):
    """Fila de Parecer Final (Secretaria/Administrador)."""

    allowed_roles = frozenset({User.Role.SECRETARIAT, User.Role.ADMINISTRATOR})
    template_name = "applications/final_decision_list.html"

    def get(self, request):
        queued = (
            ServiceApplication.objects.select_related("term", "owner")
            .filter(
                lifecycle_status__in=[
                    ServiceApplication.LifecycleStatus.AWAITING_AUDIT_SELECTION,
                    ServiceApplication.LifecycleStatus.AWAITING_DATASET_SUBMISSION,
                    ServiceApplication.LifecycleStatus.AWAITING_DATASET_REVIEW,
                    ServiceApplication.LifecycleStatus.AWAITING_DATASET_CORRECTION,
                    ServiceApplication.LifecycleStatus.AWAITING_FINAL_DECISION,
                ]
            )
            .order_by("-updated_at")
        )
        return render(request, self.template_name, {"queued": queued})


class FinalDecisionView(RoleRequiredMixin, View):
    """Registra o Parecer Final soberano com alerta de divergência (RN-030)."""

    allowed_roles = frozenset({User.Role.SECRETARIAT, User.Role.ADMINISTRATOR})
    template_name = "applications/final_decision_form.html"

    def get_application(self, protocol: str) -> ServiceApplication:
        return get_object_or_404(
            ServiceApplication.objects.select_related(
                "term", "project_screening", "consultation_meeting"
            ),
            protocol=protocol,
        )

    def get(self, request, protocol: str):
        application = self.get_application(protocol)
        return render(
            request,
            self.template_name,
            self._context(
                request,
                application,
                FinalDecisionForm(actor=request.user, application=application),
            ),
        )

    def post(self, request, protocol: str):
        application = self.get_application(protocol)
        form = FinalDecisionForm(
            request.POST, actor=request.user, application=application
        )
        if not form.is_valid():
            return render(
                request,
                self.template_name,
                self._context(request, application, form),
                status=400,
            )
        try:
            FinalDecisionService().record_final_decision(
                application=application,
                decided_by=cast(User, request.user),
                decision=form.cleaned_data["decision"],
                note=form.cleaned_data.get("note") or None,
                acknowledge_divergence=form.cleaned_data.get(
                    "acknowledge_divergence", False
                ),
                exception_approved_by=form.cleaned_data.get("exception_approved_by"),
                exception_reason=form.cleaned_data.get("exception_reason") or None,
            )
        except (FinalDecisionError, ValueError) as exc:
            form.add_error(None, public_domain_error(exc))
            return render(
                request,
                self.template_name,
                self._context(request, application, form),
                status=400,
            )
        messages.success(request, "Parecer Final registrado.")
        return redirect(reverse("applications:final_decision_list"))

    def _context(self, request, application: ServiceApplication, form) -> dict:
        return {
            "application": application,
            "form": form,
            "audit_state": application.dataset_audit_state,
            "would_diverge": self._would_diverge(application),
            "segregation_conflict": self._has_segregation_conflict(
                request.user, application
            ),
        }

    @staticmethod
    def _has_segregation_conflict(user: User, application: ServiceApplication) -> bool:
        return current_audit_reviewer_id(application) == getattr(user, "pk", None)

    @staticmethod
    def _would_diverge(application: ServiceApplication) -> bool:
        return application.dataset_audit_state in {None, "rejected", "pending"} or (
            application.dataset_audit_state != "approved"
        )
