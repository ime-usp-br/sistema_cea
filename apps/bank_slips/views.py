import contextlib
import logging
from typing import cast

from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import PermissionDenied
from django.core.files.storage import default_storage
from django.http import FileResponse, Http404, HttpRequest
from django.shortcuts import get_object_or_404, redirect, render
from django.views import View

from applications.models import ServiceApplication
from payments.models import FeeRequirement
from payments.services import FeeSelectionService
from users.mixins import RoleRequiredMixin
from users.models import User

from .models import BankSlipPaymentInstrument
from .services import BankSlipPaymentService

logger = logging.getLogger(__name__)

_slip_service = BankSlipPaymentService()
_fee_selection = FeeSelectionService()


def _parse_fee_id(raw: object) -> int | None:
    if raw is None:
        return None
    text = str(raw).strip()
    return int(text) if text.isdigit() else None


class BaseBankSlipView(LoginRequiredMixin, View):
    def get_application(self, request: HttpRequest, protocol: str) -> ServiceApplication:
        user = cast(User, request.user)
        return get_object_or_404(ServiceApplication, protocol=protocol, owner=user)

    def get_fee(
        self, application: ServiceApplication, fee_id: int | None = None
    ) -> FeeRequirement | None:
        return _fee_selection.select_fee(application, fee_id)


class GenerateBankSlipView(BaseBankSlipView):
    """Candidato gera um boleto para uma taxa da inscrição (D3)."""

    def post(self, request: HttpRequest, protocol: str):
        application = self.get_application(request, protocol)
        fee_id = _parse_fee_id(request.POST.get("fee_id") or request.GET.get("fee"))
        fee = self.get_fee(application, fee_id)
        if fee is None:
            return redirect("payments:fee_payment", protocol=application.protocol)
        try:
            _slip_service.generate_bank_slip_for_fee(
                fee_requirement=fee,
                created_by=cast(User, request.user),
            )
        except Exception:
            # Paridade com o ``NotifyInscribedAboutApplication`` do legado: se a
            # integração SOAP falhar, o candidato não deve ficar sem explicação.
            # Envia a confirmação de submissão com o aviso de instabilidade do
            # boleto (o alerta à equipe CEA já ocorre dentro do serviço).
            from notifications.services import NotificationService

            NotificationService().notify_application_submitted(
                application, boleto_failed=True
            )
            return redirect("payments:fee_payment", protocol=application.protocol)
        return redirect("bank_slips:detail", protocol=application.protocol)


class BankSlipDetailView(BaseBankSlipView):
    """Exibe o boleto gerado e o link para download do PDF."""

    template_name = "bank_slips/bank_slip_detail.html"

    def get(self, request: HttpRequest, protocol: str):
        application = self.get_application(request, protocol)
        slip = (
            BankSlipPaymentInstrument.objects.select_related(
                "pdf_asset", "payment_instrument__fee_requirement"
            )
            .filter(payment_instrument__fee_requirement__application=application)
            .order_by("-created_at")
            .first()
        )
        return render(
            request,
            self.template_name,
            {"application": application, "slip": slip},
        )


class BankSlipDownloadPdfView(LoginRequiredMixin, View):
    """Baixa o PDF do boleto (dono da inscrição ou Secretaria/Admin)."""

    def get(self, request: HttpRequest, slip_id: int):
        slip = get_object_or_404(
            BankSlipPaymentInstrument.objects.select_related(
                "pdf_asset",
                "payment_instrument__fee_requirement__application",
            ),
            pk=slip_id,
        )
        user = cast(User, request.user)
        application = slip.payment_instrument.fee_requirement.application
        is_staff_role = user.role in {
            User.Role.SECRETARIAT,
            User.Role.ADMINISTRATOR,
        }
        if not (is_staff_role or application.owner_id == user.pk):
            logger.warning(
                "Acesso negado ao PDF de boleto.",
                extra={
                    "user_id": user.pk,
                    "role": user.role,
                    "slip_id": slip_id,
                },
            )
            raise PermissionDenied("Sem permissão para este boleto.")
        asset = _slip_service.fetch_pdf(slip)
        if asset is None:
            raise Http404("PDF do boleto indisponível.")
        return FileResponse(
            default_storage.open(asset.storage_key, "rb"),
            content_type="application/pdf",
        )


class AdminRegenerateBankSlipView(RoleRequiredMixin, View):
    """Secretaria reemite um boleto e notifica o candidato.

    Porta do ``ApplicationController@regenerateBoleto`` do sistema legado:
    permite à Secretaria regenerar forçadamente um boleto e notificar o usuário.
    """

    allowed_roles = frozenset({User.Role.SECRETARIAT, User.Role.ADMINISTRATOR})

    def post(self, request: HttpRequest, slip_id: int):
        slip = get_object_or_404(BankSlipPaymentInstrument, pk=slip_id)
        user = cast(User, request.user)
        _slip_service.regenerate_slip(slip, created_by=user)
        protocol = slip.payment_instrument.fee_requirement.application.protocol
        return redirect("applications:detail", protocol=protocol)


class AdminGenerateBankSlipView(RoleRequiredMixin, View):
    """Secretaria força a emissão do boleto primário de uma inscrição.

    Porta do botão "Gerar Boleto (Manual)" do sistema legado (Gap D): permite
    gerar um boleto para uma inscrição que ainda não possui boleto ativo (ex.:
    falha na 1ª geração ou emissão forçada), sem depender de um ``slip_id``
    existente. Reutiliza o boleto ativo se já houver um.
    """

    allowed_roles = frozenset({User.Role.SECRETARIAT, User.Role.ADMINISTRATOR})

    def post(self, request: HttpRequest, protocol: str):
        application = get_object_or_404(ServiceApplication, protocol=protocol)
        user = cast(User, request.user)
        fee = (
            application.fee_requirements.filter(
                fee_type=FeeRequirement.FeeType.APPLICATION_FEE
            )
            .order_by("-created_at")
            .first()
        )
        if fee is not None and not fee.is_paid:
            with contextlib.suppress(Exception):  # noqa: BLE001
                _slip_service.generate_bank_slip_for_fee(
                    fee_requirement=fee, created_by=user
                )
        return redirect("applications:detail", protocol=protocol)
