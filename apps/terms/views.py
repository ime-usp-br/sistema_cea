from __future__ import annotations

from typing import Any, cast

from django.contrib import messages
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse_lazy
from django.views import View
from django.views.generic import CreateView, ListView, UpdateView

from base.errors import public_domain_error
from users.mixins import RoleRequiredMixin
from users.models import User

from .forms import AcademicTermExtensionForm, AcademicTermForm
from .models import AcademicTerm, TermSelectionError, TermSelectionLog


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
        # O ``ModelForm`` já aplicou os campos no mesmo objeto de ``self.object``;
        # recupera o valor persistido para detectar a prorrogação real.
        persisted = AcademicTerm.objects.get(pk=self.object.pk)
        previous_end = persisted.submission_end_date
        new_end = form.cleaned_data.get("submission_end_date")
        reason = (form.cleaned_data.get("reason") or "").strip()
        extending = new_end is not None and (
            previous_end is None or new_end > previous_end
        )
        if extending and previous_end is not None and not reason:
            form.add_error(
                "reason",
                "Informe o motivo da prorrogação da janela de inscrições.",
            )
            return self.form_invalid(form)
        latest = AcademicTerm.objects.order_by("-year", "-period").first()
        was_latest = latest is not None and latest.pk == persisted.pk
        with transaction.atomic():
            response = super().form_valid(form)
            if extending and previous_end is not None:
                TermSelectionLog.objects.create(
                    term=self.object,
                    actor=cast(User, self.request.user),
                    reason=reason,
                    manual=True,
                    action=TermSelectionLog.Action.EXTEND_WINDOW,
                    was_latest=was_latest,
                    alert=True,
                    previous_submission_end_date=previous_end,
                    new_submission_end_date=new_end,
                )
        messages.success(
            self.request,
            f"Semestre {self.object} atualizado com sucesso.",
        )
        return response


class AcademicTermSetCurrentView(SecretariatTermMixin, View):
    """Define o semestre vigente com ator, motivo e alerta registrados."""

    def post(self, request, pk: int):
        term = get_object_or_404(AcademicTerm, pk=pk)
        latest = AcademicTerm.objects.order_by("-year", "-period").first()
        try:
            AcademicTerm.set_current(
                term,
                actor=request.user,
                reason=request.POST.get("reason", ""),
                manual=True,
            )
        except TermSelectionError as exc:
            messages.error(request, public_domain_error(exc))
            return redirect("terms:list")
        if latest is not None and latest.pk != term.pk:
            messages.warning(
                request,
                f"Alerta: o semestre {term} não é o mais recente. "
                "A escolha manual foi registrada com motivo.",
            )
        else:
            messages.success(
                request,
                f"Semestre {term} definido como vigente.",
            )
        return redirect("terms:list")


class AcademicTermExtendWindowView(SecretariatTermMixin, View):
    """Prorroga a janela de inscrições com motivo e alerta (RGN-007)."""

    def post(self, request, pk: int):
        term = get_object_or_404(AcademicTerm, pk=pk)
        form = AcademicTermExtensionForm(request.POST)
        if not form.is_valid():
            messages.error(
                request,
                "Informe a nova data final e o motivo da prorrogação.",
            )
            return redirect("terms:list")
        try:
            term.extend_submission_window(
                new_end_date=form.cleaned_data["new_submission_end_date"],
                actor=request.user,
                reason=form.cleaned_data["reason"],
            )
        except TermSelectionError as exc:
            messages.error(request, public_domain_error(exc))
            return redirect("terms:list")
        messages.warning(
            request,
            f"Alerta: janela de inscrições de {term} prorrogada para "
            f"{term.submission_end_date:%d/%m/%Y}.",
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
