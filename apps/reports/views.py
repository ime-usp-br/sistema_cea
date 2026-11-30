from django.http import HttpRequest, HttpResponseBadRequest, JsonResponse
from django.shortcuts import get_object_or_404, render
from django.views import View

from applications.models import ServiceApplication
from base.errors import user_facing_error
from base.pagination import PAGE_SIZE_CHOICES, paginate
from terms.models import AcademicTerm
from terms.utils import resolve_term
from users.mixins import RoleRequiredMixin
from users.models import User

from .services import ReportService

_service = ReportService()

PII_WARNING = (
    "Documento sigiloso: contém dados pessoais (CPF, e-mail e dados bancários). "
    "O acesso é restrito à Secretaria/Administração e cada exportação é registrada."
)


def _raw_term(request: HttpRequest) -> str | None:
    return request.GET.get("term") or request.GET.get("semester_id")


def _filters(request: HttpRequest) -> dict[str, str]:
    return {
        "query": (request.GET.get("q") or "").strip(),
        "status": (request.GET.get("status") or "").strip(),
        "modality": (request.GET.get("modality") or "").strip(),
    }


def _term_context(request: HttpRequest) -> dict[str, object]:
    raw_term = _raw_term(request)
    selected_term = None if raw_term == "all" else resolve_term(request)
    return {
        "selected_term": selected_term,
        "terms": AcademicTerm.cached_list(),
        "selected_term_id": (
            str(selected_term.pk)
            if selected_term is not None
            else ("all" if raw_term == "all" else None)
        ),
        "show_all": raw_term == "all",
        "pii_warning": PII_WARNING,
        "page_size_choices": PAGE_SIZE_CHOICES,
        "page_size": request.GET.get("page_size") or 25,
        "q": (request.GET.get("q") or "").strip(),
        "selected_status": (request.GET.get("status") or "").strip(),
        "selected_modality": (request.GET.get("modality") or "").strip(),
        "status_choices": ServiceApplication.LifecycleStatus.choices,
        "modality_choices": ServiceApplication.Modality.choices,
    }


def _needs_all_confirmation(request: HttpRequest) -> bool:
    """``?term=all`` exige confirmação explícita de exportação/consulta (RN-036)."""
    return _raw_term(request) == "all" and request.GET.get("confirm") != "1"


def _confirm_context(request: HttpRequest, report_title: str) -> dict[str, object]:
    return {
        **_term_context(request),
        "report_title": report_title,
        "confirm_value": "1",
    }


class FinancialReportView(RoleRequiredMixin, View):
    allowed_roles = frozenset({User.Role.SECRETARIAT, User.Role.ADMINISTRATOR})
    template_name = "reports/financial_report.html"

    def get(self, request):
        if _needs_all_confirmation(request):
            return render(
                request,
                "reports/report_confirm.html",
                _confirm_context(request, "Relatório Financeiro"),
            )
        term_context = _term_context(request)
        rows = _service.build_financial_report_data(
            term=term_context["selected_term"], **_filters(request)
        )
        page_obj, page_size = paginate(request, rows)
        return render(
            request,
            self.template_name,
            {
                "rows": page_obj.object_list,
                "page_obj": page_obj,
                **{**term_context, "page_size": page_size},
            },
        )


class FinancialExportCsvView(RoleRequiredMixin, View):
    allowed_roles = frozenset({User.Role.SECRETARIAT, User.Role.ADMINISTRATOR})

    def get(self, request):
        if _needs_all_confirmation(request):
            return HttpResponseBadRequest(
                "Confirme explicitamente a exportação de todos os semestres "
                "(?term=all&confirm=1). " + PII_WARNING,
                content_type="text/plain; charset=utf-8",
            )
        term_context = _term_context(request)
        return _service.export_financial_csv(
            term=term_context["selected_term"],
            user=request.user,
            **_filters(request),
        )


class FinancialExportXlsxView(RoleRequiredMixin, View):
    allowed_roles = frozenset({User.Role.SECRETARIAT, User.Role.ADMINISTRATOR})

    def get(self, request):
        if _needs_all_confirmation(request):
            return HttpResponseBadRequest(
                "Confirme explicitamente a exportação de todos os semestres "
                "(?term=all&confirm=1). " + PII_WARNING,
                content_type="text/plain; charset=utf-8",
            )
        term_context = _term_context(request)
        return _service.export_financial_xlsx(
            term=term_context["selected_term"],
            user=request.user,
            **_filters(request),
        )


class FinancialReportSyncView(RoleRequiredMixin, View):
    """Sincroniza os pagamentos de uma inscrição via gateways (D7 opcional)."""

    allowed_roles = frozenset({User.Role.SECRETARIAT, User.Role.ADMINISTRATOR})

    def post(self, request, protocol: str):
        application = get_object_or_404(ServiceApplication, protocol=protocol)
        try:
            synced = _service.sync_application_payments(application)
        except Exception as exc:  # noqa: BLE001 - falha de gateway devolvida como JSON
            return JsonResponse(
                {
                    "protocol": protocol,
                    "error": "gateway_unavailable",
                    "detail": user_facing_error(exc),
                },
                status=502,
            )
        return JsonResponse({"protocol": protocol, "synced": synced})


class AuditReportView(RoleRequiredMixin, View):
    allowed_roles = frozenset({User.Role.SECRETARIAT, User.Role.ADMINISTRATOR})
    template_name = "reports/audit_report.html"

    def get(self, request):
        if _needs_all_confirmation(request):
            return render(
                request,
                "reports/report_confirm.html",
                _confirm_context(request, "Relatório de Auditoria"),
            )
        term_context = _term_context(request)
        rows = _service.build_audit_report_data(
            term=term_context["selected_term"], **_filters(request)
        )
        page_obj, page_size = paginate(request, rows)
        return render(
            request,
            self.template_name,
            {
                "rows": page_obj.object_list,
                "page_obj": page_obj,
                **{**term_context, "page_size": page_size},
            },
        )


class AuditExportCsvView(RoleRequiredMixin, View):
    allowed_roles = frozenset({User.Role.SECRETARIAT, User.Role.ADMINISTRATOR})

    def get(self, request):
        if _needs_all_confirmation(request):
            return HttpResponseBadRequest(
                "Confirme explicitamente a exportação de todos os semestres "
                "(?term=all&confirm=1). " + PII_WARNING,
                content_type="text/plain; charset=utf-8",
            )
        term_context = _term_context(request)
        return _service.export_audit_csv(
            term=term_context["selected_term"],
            user=request.user,
            **_filters(request),
        )
