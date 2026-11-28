from __future__ import annotations

from typing import Any

from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse_lazy
from django.views import View
from django.views.generic import CreateView, ListView, UpdateView

from users.mixins import RoleRequiredMixin
from users.models import User

from .forms import AcademicTermForm
from .models import AcademicTerm


class SecretariatTermMixin(RoleRequiredMixin):
    """Restringe a gestão de semestres à Secretaria e ao Administrador."""

    allowed_roles = frozenset({User.Role.SECRETARIAT, User.Role.ADMINISTRATOR})


class AcademicTermListView(SecretariatTermMixin, ListView):
    """Página dedicada da Secretaria para listar os períodos letivos."""

    model = AcademicTerm
    template_name = "terms/term_list.html"
    context_object_name = "terms"

    def get_queryset(self):
        return AcademicTerm.objects.order_by("-year", "-period")

    def get_context_data(self, **kwargs: Any) -> dict[str, Any]:
        from applications.models import ServiceApplication
        from applications.services import TermTransferService

        context = super().get_context_data(**kwargs)
        context["current_term"] = AcademicTerm.current()
        service = TermTransferService()
        pending = ServiceApplication.objects.filter(transfer_pending=True)
        by_term: dict[int, int] = {}
        for application in pending:
            next_term = service.find_next_term(application.term)
            if next_term is not None:
                by_term[next_term.pk] = by_term.get(next_term.pk, 0) + 1
        for term in context["terms"]:
            term.pending_count = by_term.get(term.pk, 0)
        context["pending_by_term"] = by_term
        return context


class AcademicTermCreateView(SecretariatTermMixin, CreateView):
    """Cadastro de um novo semestre pela Secretaria."""

    model = AcademicTerm
    form_class = AcademicTermForm
    template_name = "terms/term_form.html"
    success_url = reverse_lazy("terms:list")

    def form_valid(self, form: AcademicTermForm):
        response = super().form_valid(form)
        messages.success(
            self.request,
            f"Semestre {self.object} cadastrado com sucesso.",
        )
        return response


class AcademicTermUpdateView(SecretariatTermMixin, UpdateView):
    """Edição de um semestre existente pela Secretaria."""

    model = AcademicTerm
    form_class = AcademicTermForm
    template_name = "terms/term_form.html"
    success_url = reverse_lazy("terms:list")

    def form_valid(self, form: AcademicTermForm):
        response = super().form_valid(form)
        messages.success(
            self.request,
            f"Semestre {self.object} atualizado com sucesso.",
        )
        return response


class AcademicTermSetCurrentView(SecretariatTermMixin, View):
    """Define o semestre vigente (POST com confirmação explícita — RN-006)."""

    def post(self, request, pk: int):
        term = get_object_or_404(AcademicTerm, pk=pk)
        AcademicTerm.set_current(term)
        messages.success(
            request,
            f"Semestre {term} definido como vigente.",
        )
        return redirect("terms:list")


class AcademicTermMigratePendingView(SecretariatTermMixin, View):
    """Migração explícita das inscrições ``transfer_pending`` (RN-033)."""

    def post(self, request, pk: int):
        from applications.services import TermTransferService

        term = get_object_or_404(AcademicTerm, pk=pk)
        migrated = TermTransferService().migrate_pending_applications(
            term, actor=request.user
        )
        messages.success(
            request,
            f"{migrated} inscrição(ões) pendente(s) migrada(s) para {term}.",
        )
        return redirect("terms:list")
