from typing import Any, cast

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views import View

from applications.models import ServiceApplication
from base.errors import public_domain_error
from users.mixins import RoleRequiredMixin
from users.models import User

from .forms import (
    ClaimConfirmForm,
    ClaimRequestForm,
    ManualApprovalForm,
    ManualOwnerLinkForm,
)
from .models import LegacyOwnershipClaim
from .services import LegacyClaimError, LegacyClaimService

_service = LegacyClaimService()


def _request_ip(request: Any) -> str:
    if getattr(settings, "RATE_LIMIT_TRUST_X_FORWARDED_FOR", False):
        forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
        if forwarded:
            return forwarded.split(",")[0].strip()
    return request.META.get("REMOTE_ADDR") or "unknown"


class ClaimRequestView(LoginRequiredMixin, View):
    """Candidato inicia o resgate de uma inscrição importada."""

    template_name = "imports/claim_request.html"

    def get(self, request):
        form = ClaimRequestForm()
        return render(request, self.template_name, {"form": form})

    def post(self, request):
        form = ClaimRequestForm(request.POST)
        if not form.is_valid():
            return render(
                request, self.template_name, {"form": form}, status=400
            )
        try:
            claim, _token = _service.request_claim(
                user=cast(User, request.user),
                protocol=form.cleaned_data["protocol"],
                contact_email_or_tax_id=form.cleaned_data["contact_email_or_tax_id"],
                ip=_request_ip(request),
            )
        except LegacyClaimError as exc:
            form.add_error(None, public_domain_error(exc))
            return render(
                request, self.template_name, {"form": form}, status=400
            )
        request.session["pending_claim_id"] = claim.pk
        return redirect("imports:claim_confirm")


class ClaimConfirmView(LoginRequiredMixin, View):
    """Candidato confirma o código recebido por e-mail."""

    template_name = "imports/claim_confirm.html"

    def get_claim(self, request) -> LegacyOwnershipClaim | None:
        claim_id = request.session.get("pending_claim_id")
        if not claim_id:
            return None
        return get_object_or_404(
            LegacyOwnershipClaim, pk=claim_id, user=request.user
        )

    def get(self, request):
        claim = self.get_claim(request)
        if claim is None:
            return redirect("imports:claim_request")
        form = ClaimConfirmForm()
        return render(
            request, self.template_name, {"form": form, "claim": claim}
        )

    def post(self, request):
        claim = self.get_claim(request)
        if claim is None:
            return redirect("imports:claim_request")
        form = ClaimConfirmForm(request.POST)
        if not form.is_valid():
            return render(
                request, self.template_name, {"form": form, "claim": claim}, status=400
            )
        try:
            _service.confirm_claim(
                user=cast(User, request.user),
                claim_id=claim.pk,
                code=form.cleaned_data["code"],
                ip=_request_ip(request),
            )
        except LegacyClaimError as exc:
            form.add_error(None, public_domain_error(exc))
            return render(
                request, self.template_name, {"form": form, "claim": claim}, status=400
            )
        request.session.pop("pending_claim_id", None)
        return redirect("applications:dashboard")


class ClaimQueueView(RoleRequiredMixin, View):
    """Fila de solicitações de resgate pendentes de análise (RN-038)."""

    allowed_roles = frozenset({User.Role.SECRETARIAT, User.Role.ADMINISTRATOR})
    template_name = "imports/claim_queue.html"

    def get(self, request):
        claims = (
            LegacyOwnershipClaim.objects.select_related("application", "user")
            .filter(
                status__in=[
                    LegacyOwnershipClaim.Status.PENDING,
                    LegacyOwnershipClaim.Status.CODE_SENT,
                ]
            )
            .order_by("created_at")
        )
        return render(request, self.template_name, {"claims": claims})


class ClaimApproveView(RoleRequiredMixin, View):
    """Secretaria aprova manualmente um resgate."""

    allowed_roles = frozenset({User.Role.SECRETARIAT, User.Role.ADMINISTRATOR})
    template_name = "imports/claim_approve.html"

    def get_claim(self, claim_id: int) -> LegacyOwnershipClaim:
        return get_object_or_404(
            LegacyOwnershipClaim.objects.select_related("application", "user"),
            pk=claim_id,
        )

    def get_context(self, claim: LegacyOwnershipClaim) -> dict[str, Any]:
        return {"claim": claim, "form": ManualApprovalForm(instance=claim)}

    def get(self, request, claim_id: int):
        claim = self.get_claim(claim_id)
        return render(request, self.template_name, self.get_context(claim))

    def post(self, request, claim_id: int):
        claim = self.get_claim(claim_id)
        form = ManualApprovalForm(request.POST, instance=claim)
        if not form.is_valid():
            context = self.get_context(claim)
            context["form"] = form
            return render(request, self.template_name, context, status=400)
        try:
            _service.manually_approve_claim(
                claim=claim,
                secretariat_user=cast(User, request.user),
                note=form.cleaned_data.get("review_note"),
            )
        except LegacyClaimError as exc:
            form.add_error(None, public_domain_error(exc))
            context = self.get_context(claim)
            context["form"] = form
            return render(request, self.template_name, context, status=400)
        messages.success(request, "Resgate aprovado manualmente.")
        return redirect(reverse("imports:claim_queue"))


class ClaimRejectView(RoleRequiredMixin, View):
    """Secretaria rejeita uma solicitação de resgate com motivo (RN-038)."""

    allowed_roles = frozenset({User.Role.SECRETARIAT, User.Role.ADMINISTRATOR})

    def post(self, request, claim_id: int):
        claim = get_object_or_404(LegacyOwnershipClaim, pk=claim_id)
        try:
            _service.reject_claim(
                claim=claim,
                secretariat_user=cast(User, request.user),
                reason=(request.POST.get("reason") or "").strip(),
            )
        except LegacyClaimError as exc:
            messages.error(request, public_domain_error(exc))
        else:
            messages.success(request, "Solicitação de resgate rejeitada.")
        return redirect(reverse("imports:claim_queue"))


class ManualOwnerLinkView(RoleRequiredMixin, View):
    """Secretaria vincula manualmente o titular de uma inscrição importada."""

    allowed_roles = frozenset({User.Role.SECRETARIAT, User.Role.ADMINISTRATOR})

    def post(self, request, protocol: str):
        application = get_object_or_404(
            ServiceApplication.all_objects, protocol=protocol
        )
        form = ManualOwnerLinkForm(request.POST)
        if not form.is_valid():
            messages.error(
                request,
                "Informe o e-mail/Número USP do titular e a justificativa.",
            )
            return redirect(reverse("applications:detail", args=[protocol]))
        try:
            _service.link_owner_manually(
                application=application,
                actor=cast(User, request.user),
                identifier=form.cleaned_data["identifier"],
                justification=form.cleaned_data["justification"],
            )
        except LegacyClaimError as exc:
            messages.error(request, public_domain_error(exc))
        else:
            messages.success(request, "Titular vinculado manualmente.")
        return redirect(reverse("applications:detail", args=[protocol]))
