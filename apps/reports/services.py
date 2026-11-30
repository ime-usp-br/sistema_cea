import csv
import io
from datetime import UTC, date, datetime, time
from decimal import Decimal
from typing import Any

import openpyxl
from django.core.exceptions import PermissionDenied
from django.db.models import Q
from django.http import HttpResponse
from django.utils import timezone

from applications.models import ServiceApplication
from payments.billing import fee_status_label
from payments.models import FeeRequirement, PaymentInstrument
from reports.models import FinancialExportAuditLog

AUDIT_FIELDS = [
    "protocol",
    "project",
    "candidate",
    "submitted_at",
    "channel",
    "audit_state",
    "submission_state",
    "teacher_decision",
    "admin_decision",
    "final_decision",
    "divergence",
    "submissions",
    "corrections",
]

# Cabeçalhos do export (paridade com ``FinancialReportController`` legado +
# colunas de duplicidade/devolução exigidas por RN-036).
FINANCIAL_EXPORT_HEADERS = [
    "Protocolo",
    "Modalidade",
    "Pesquisador",
    "CPF",
    "E-mail",
    "Nome (Boleto)",
    "CPF/CNPJ (Boleto)",
    "Banco",
    "Agência",
    "Conta",
    "Tipo",
    "Recibo Reembolso",
    "Dados Reembolso",
    "Taxa de Inscrição",
    "Taxa de Projeto",
    "Complemento",
    "Duplicidade",
    "Status Reembolso",
    "Valor Devolvido",
    "Saldo Líquido",
]

FEE_ORDER = [
    FeeRequirement.FeeType.APPLICATION_FEE.value,
    FeeRequirement.FeeType.PROJECT_FEE.value,
    FeeRequirement.FeeType.SUPPLEMENT_FEE.value,
]

PAID_STATES = {
    PaymentInstrument.State.PAID,
    PaymentInstrument.State.MANUAL_CONFIRMED,
}

_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")

XLSX_CONTENT_TYPE = (
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
)


def _fmt_money(value: Any) -> str:
    decimal_value = Decimal(str(value or "0"))
    return f"{decimal_value:.2f}"


def _fmt_value(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, Decimal):
        return f"{value:.2f}"
    if isinstance(value, bool):
        return "sim" if value else "não"
    return str(value)


def sanitize_export_cell(value: Any) -> str:
    """Neutraliza injeção de fórmula em células de CSV/XLSX (RN-036)."""
    text = _fmt_value(value)
    if text and text.startswith(_FORMULA_PREFIXES):
        return "'" + text
    return text


def mask_tax_id(value: str | None) -> str:
    """Mascara CPF/CNPJ em tela mantendo apenas o miolo (``***.456.789-**``)."""
    if not value:
        return ""
    digits = "".join(char for char in str(value) if char.isdigit())
    if len(digits) == 11:
        return f"***.{digits[3:6]}.{digits[6:9]}-**"
    if len(digits) == 14:
        return f"**.{digits[2:5]}.{digits[5:8]}/{digits[8:12]}-**"
    return "***" + str(value)[-3:]


def mask_bank_account(value: str | None) -> str:
    """Mascara a conta bancária em tela mantendo os 5 últimos caracteres."""
    if not value:
        return ""
    compact = str(value).replace(" ", "")
    return "****" + compact[-5:]


def _as_timestamp(value: Any) -> float | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        if timezone.is_naive(value):
            value = timezone.make_aware(value)
        return value.timestamp()
    if isinstance(value, date):
        moment = datetime.combine(value, time.min, tzinfo=UTC)
        return moment.timestamp()
    return None


def _instrument_received_amount(instrument: PaymentInstrument) -> Decimal:
    confirmation = getattr(instrument, "manual_confirmation", None)
    if confirmation is not None and confirmation.received_amount:
        return Decimal(str(confirmation.received_amount))
    return Decimal(str(instrument.amount or "0.00"))


class ReportService:
    """Serviço de domínio responsável por relatórios financeiros e de auditoria.

    O relatório financeiro é agrupado por inscrição (paridade com o sistema
    legado): cada linha tem uma célula por taxa (inscrição / projeto /
    complemento). Os exportadores (CSV/XLSX) seguem o mesmo formato.
    """

    # ---- Financeiro (agrupado por inscrição) ----

    def _financial_queryset(
        self,
        term: Any = None,
        *,
        query: str = "",
        status: str = "",
        modality: str = "",
    ):
        applications = ServiceApplication.objects.select_related("term").prefetch_related(
            "fee_requirements",
            "fee_requirements__payment_instruments",
            "fee_requirements__payment_instruments__bank_slip_instrument",
            "fee_requirements__payment_instruments__manual_confirmation",
            "refund_requests",
        ).order_by("protocol")
        if term is not None:
            applications = applications.filter(term=term)
        if query:
            applications = applications.filter(
                Q(protocol__icontains=query)
                | Q(researcher_name__icontains=query)
                | Q(contact_email__icontains=query)
                | Q(legacy_contact_email__icontains=query)
            )
        if status:
            applications = applications.filter(lifecycle_status=status)
        if modality:
            applications = applications.filter(modality=modality)
        return applications

    def build_financial_report_data(
        self,
        term: Any = None,
        *,
        query: str = "",
        status: str = "",
        modality: str = "",
    ) -> list[dict[str, Any]]:
        applications = self._financial_queryset(
            term, query=query, status=status, modality=modality
        )
        return [self._financial_row(app) for app in applications]

    def _paid_sort_key(self, instrument: PaymentInstrument) -> float:
        slip = getattr(instrument, "bank_slip_instrument", None)
        confirmation = getattr(instrument, "manual_confirmation", None)
        candidates = [
            _as_timestamp(instrument.paid_at),
            _as_timestamp(getattr(slip, "payment_date", None)),
            _as_timestamp(getattr(confirmation, "confirmed_at", None)),
            _as_timestamp(instrument.created_at),
        ]
        return max((value for value in candidates if value is not None), default=0.0)

    def _select_instrument(
        self, instruments: list[PaymentInstrument]
    ) -> tuple[PaymentInstrument | None, list[PaymentInstrument]]:
        """Prioriza o instrumento quitado; em duplicidade, o mais recente.

        Recebimentos isolados em ``requires_review`` com devolução obrigatória
        também representam dinheiro recebido: entram na contagem de duplicidade
        e no total recebido (INV-003/RGN-005).
        """
        paid = [
            item
            for item in instruments
            if item.state in PAID_STATES
            or (
                item.state == PaymentInstrument.State.REQUIRES_REVIEW
                and item.requires_refund
            )
        ]
        if paid:
            paid.sort(key=self._paid_sort_key, reverse=True)
            return paid[0], paid
        if instruments:
            return instruments[0], []
        return None, []

    def _financial_row(self, app: ServiceApplication) -> dict[str, Any]:
        refunds = list(app.refund_requests.all())
        refunds.sort(key=lambda item: item.created_at, reverse=True)
        refund = refunds[0] if refunds else None
        refunded_amount = sum(
            (
                Decimal(str(item.amount))
                for item in refunds
                if item.status == item.Status.EXECUTED
            ),
            Decimal("0.00"),
        )
        fees = list(app.fee_requirements.all())
        fees_by_type = {fee.fee_type: fee for fee in fees}
        credit = app.modality_credit_amount or Decimal("0.00")

        fee_cells: dict[str, dict[str, Any]] = {}
        total_received = Decimal("0.00")
        duplicate_any = False
        for fee_type in FEE_ORDER:
            fee = fees_by_type.get(fee_type)
            if fee is None:
                fee_cells[fee_type] = {
                    "label": "Não Emitido",
                    "amount": None,
                    "status": "Não Emitido",
                    "method": "",
                    "manual": False,
                    "superseded": False,
                    "bank_status": "",
                    "due_date": None,
                    "paid_date": None,
                    "duplicate": False,
                    "duplicate_count": 0,
                    "total_received": Decimal("0.00"),
                    "excess_amount": Decimal("0.00"),
                }
                continue
            instruments = list(fee.payment_instruments.all())
            instrument, paid_instruments = self._select_instrument(instruments)
            slip = getattr(instrument, "bank_slip_instrument", None) if instrument else None
            received = sum(
                (_instrument_received_amount(item) for item in paid_instruments),
                Decimal("0.00"),
            )
            duplicate = len(paid_instruments) > 1
            duplicate_any = duplicate_any or duplicate
            total_received += received
            fee_cells[fee_type] = {
                "label": fee.get_fee_type_display(),
                "amount": fee.amount,
                "status": fee_status_label(fee),
                "method": instrument.method if instrument else "",
                "manual": bool(
                    instrument
                    and instrument.state == PaymentInstrument.State.MANUAL_CONFIRMED
                ),
                "superseded": bool(
                    instrument
                    and instrument.state == PaymentInstrument.State.SUPERSEDED
                ),
                "bank_status": slip.get_bank_status_display() if slip else "",
                "due_date": slip.due_date if slip else None,
                "paid_date": (
                    slip.payment_date
                    if slip and slip.payment_date
                    else (instrument.paid_at if instrument else None)
                ),
                "duplicate": duplicate,
                "duplicate_count": len(paid_instruments),
                "total_received": received,
                "excess_amount": max(received - Decimal(str(fee.amount)), Decimal("0.00")),
            }

        net_amount = total_received - refunded_amount
        bank_data = {
            "name": app.refund_account_holder_name or "",
            "tax_id": app.refund_account_holder_tax_id or "",
            "bank": app.refund_bank_name or "",
            "agency": app.refund_branch_number or "",
            "account": app.refund_bank_account_number or "",
            "type": app.get_refund_bank_account_type_display() or "",
        }
        bank_data_masked = {
            **bank_data,
            "tax_id": mask_tax_id(bank_data["tax_id"]),
            "account": mask_bank_account(bank_data["account"]),
        }

        return {
            "application": app,
            "protocol": app.protocol,
            "modality": app.get_modality_display(),
            "candidate": app.researcher_name,
            "tax_id": app.tax_id or "",
            "tax_id_masked": mask_tax_id(app.tax_id),
            "email": app.legacy_contact_email or app.contact_email or "",
            "bank_data": bank_data,
            "bank_data_masked": bank_data_masked,
            "wants_refund_receipt": app.wants_refund_receipt,
            "refund_receipt_details": app.refund_receipt_details or "",
            "refund_status": refund.get_status_display() if refund else "",
            "refund_amount": refund.amount if refund else Decimal("0.00"),
            "refunded_amount": refunded_amount,
            "total_received": total_received,
            "net_amount": net_amount,
            "duplicate": duplicate_any,
            "modality_credit": credit,
            "fees": fee_cells,
        }

    def _fee_cell_text(self, cell: dict[str, Any]) -> str:
        if cell["amount"] is None:
            return "Não Emitido"
        pieces = [f"R$ {_fmt_money(cell['amount'])}", cell["status"]]
        if cell["method"]:
            pieces.append(PaymentInstrument.Method(cell["method"]).label)
        if cell["manual"]:
            pieces.append("Manual")
        if cell["superseded"]:
            pieces.append("Substituído")
        if cell["duplicate"]:
            pieces.append("Duplicado")
        return " — ".join(pieces)

    def _export_rows(
        self,
        term: Any = None,
        *,
        query: str = "",
        status: str = "",
        modality: str = "",
    ) -> list[list[str]]:
        rows = self.build_financial_report_data(
            term=term, query=query, status=status, modality=modality
        )
        export: list[list[str]] = []
        for row in rows:
            bank = row["bank_data"]
            fees = row["fees"]
            export.append(
                [
                    row["protocol"],
                    row["modality"],
                    row["candidate"],
                    row["tax_id"],
                    row["email"],
                    bank["name"],
                    bank["tax_id"],
                    bank["bank"],
                    bank["agency"],
                    bank["account"],
                    bank["type"],
                    "Sim" if row["wants_refund_receipt"] else "Não",
                    row["refund_receipt_details"],
                    self._fee_cell_text(
                        fees[FeeRequirement.FeeType.APPLICATION_FEE.value]
                    ),
                    self._fee_cell_text(fees[FeeRequirement.FeeType.PROJECT_FEE.value]),
                    self._fee_cell_text(
                        fees[FeeRequirement.FeeType.SUPPLEMENT_FEE.value]
                    ),
                    "Sim" if row["duplicate"] else "Não",
                    row["refund_status"],
                    _fmt_money(row["refunded_amount"]),
                    _fmt_money(row["net_amount"]),
                ]
            )
        return export

    def _export_filename(self, term: Any, extension: str) -> str:
        if term is not None:
            return f"relatorio_financeiro_{term.year}_{term.period}.{extension}"
        return f"relatorio_financeiro.{extension}"

    def _log_export(
        self,
        *,
        user: Any,
        export_format: str,
        term: Any,
        filters: dict[str, Any],
        row_count: int,
        report_type: str = FinancialExportAuditLog.ReportType.FINANCIAL,
    ) -> FinancialExportAuditLog:
        return FinancialExportAuditLog.objects.create(
            user=user if getattr(user, "is_authenticated", False) else None,
            export_format=export_format,
            report_type=report_type,
            term=term,
            filters=filters,
            row_count=row_count,
        )

    def export_financial_csv(
        self,
        term: Any = None,
        *,
        user: Any = None,
        query: str = "",
        status: str = "",
        modality: str = "",
    ) -> HttpResponse:
        """Exporta o relatório financeiro em CSV com ``;`` e BOM UTF-8 (TS-REP-004)."""
        rows = self._export_rows(
            term=term, query=query, status=status, modality=modality
        )
        self._log_export(
            user=user,
            export_format=FinancialExportAuditLog.ExportFormat.CSV,
            term=term,
            filters=self._export_filters(term, query, status, modality),
            row_count=len(rows),
        )
        response = HttpResponse(content_type="text/csv; charset=utf-8")
        filename = self._export_filename(term, "csv")
        response["Content-Disposition"] = f'attachment; filename="{filename}"'
        response.write("\ufeff")
        writer = csv.writer(response, delimiter=";", lineterminator="\n")
        writer.writerow(FINANCIAL_EXPORT_HEADERS)
        for row in rows:
            writer.writerow([sanitize_export_cell(cell) for cell in row])
        return response

    def export_financial_xlsx(
        self,
        term: Any = None,
        *,
        user: Any = None,
        query: str = "",
        status: str = "",
        modality: str = "",
    ) -> HttpResponse:
        """Exporta o relatório financeiro em XLSX real (openpyxl - TS-REP-005)."""
        rows = self._export_rows(
            term=term, query=query, status=status, modality=modality
        )
        self._log_export(
            user=user,
            export_format=FinancialExportAuditLog.ExportFormat.XLSX,
            term=term,
            filters=self._export_filters(term, query, status, modality),
            row_count=len(rows),
        )
        workbook = openpyxl.Workbook()
        worksheet = workbook.active
        worksheet.title = "Financeiro"
        worksheet.append(FINANCIAL_EXPORT_HEADERS)
        for row in rows:
            worksheet.append([sanitize_export_cell(cell) for cell in row])
        buffer = io.BytesIO()
        workbook.save(buffer)
        response = HttpResponse(buffer.getvalue(), content_type=XLSX_CONTENT_TYPE)
        filename = self._export_filename(term, "xlsx")
        response["Content-Disposition"] = f'attachment; filename="{filename}"'
        return response

    @staticmethod
    def _export_filters(
        term: Any, query: str, status: str, modality: str
    ) -> dict[str, Any]:
        return {
            "term": str(term.pk) if term is not None else "all",
            "q": query,
            "status": status,
            "modality": modality,
        }

    # ---- Sincronização de pagamentos por linha (D7 opcional) ----

    def sync_application_payments(self, application: ServiceApplication) -> dict[str, int]:
        """Consulta gateways e atualiza os instrumentos E/V da inscrição.

        Porta do ``FinancialReportController@sync`` do legado: dispara a
        verificação SOAP do boleto em ``E``/``V`` e a consulta do Pix
        ativo, sem depender de webhook.
        """
        from bank_slips.models import BankSlipPaymentInstrument
        from bank_slips.services import BankSlipPaymentService
        from pix.services import PixPaymentService

        synced = {"bank_slips": 0, "pix": 0}
        for fee in application.fee_requirements.all():
            for instrument in fee.payment_instruments.all():
                if instrument.state in PAID_STATES:
                    continue
                if instrument.method == PaymentInstrument.Method.BANK_SLIP:
                    slip = BankSlipPaymentInstrument.objects.filter(
                        payment_instrument=instrument
                    ).first()
                    if slip is not None and slip.bank_status in {
                        BankSlipPaymentInstrument.BankStatus.EMITTED,
                        BankSlipPaymentInstrument.BankStatus.VERIFY,
                    }:
                        BankSlipPaymentService().sync_bank_slip_status(slip)
                        synced["bank_slips"] += 1
                elif instrument.method == PaymentInstrument.Method.PIX:
                    pix = getattr(instrument, "pix_instrument", None)
                    if pix is not None:
                        PixPaymentService().check_pix_status(pix)
                        synced["pix"] += 1
        return synced

    # ---- Auditoria ----

    def _audit_queryset(
        self,
        term: Any = None,
        *,
        query: str = "",
        status: str = "",
        modality: str = "",
    ):
        applications = (
            ServiceApplication.objects.filter(dataset_audit_required=True)
            .select_related("term")
            .prefetch_related(
                "audit_submissions",
                "audit_submissions__reviews",
                "audit_submissions__resolutions",
            )
            .order_by("protocol")
        )
        if term is not None:
            applications = applications.filter(term=term)
        if query:
            applications = applications.filter(
                Q(protocol__icontains=query)
                | Q(researcher_name__icontains=query)
                | Q(contact_email__icontains=query)
                | Q(legacy_contact_email__icontains=query)
                | Q(project_title__icontains=query)
            )
        if status:
            applications = applications.filter(lifecycle_status=status)
        if modality:
            applications = applications.filter(modality=modality)
        return applications

    def build_audit_report_data(
        self,
        term: Any = None,
        *,
        query: str = "",
        status: str = "",
        modality: str = "",
    ) -> list[dict[str, Any]]:
        """Reúne submissões, revisões e decisões de auditoria (TS-REP-006).

        A contagem de correções reflete as submissões reais em correção
        (``NEEDS_CORRECTION``), não a quantidade de revisões por submissão
        (correção de F-30/RN-036).
        """
        applications = self._audit_queryset(
            term, query=query, status=status, modality=modality
        )
        rows: list[dict[str, Any]] = []
        for app in applications:
            submissions = list(app.audit_submissions.all())
            if not submissions:
                continue
            submissions.sort(key=lambda item: item.submitted_at)
            submission_count = len(submissions)
            correction_count = sum(
                1
                for submission in submissions
                if submission.state == submission.State.NEEDS_CORRECTION
            )
            for submission in submissions:
                review = next(
                    (item for item in submission.reviews.all() if item.is_current),
                    None,
                )
                resolution = next(iter(submission.resolutions.all()), None)
                rows.append(
                    {
                        "protocol": app.protocol,
                        "project": app.project_title or "",
                        "candidate": app.researcher_name,
                        "submitted_at": (
                            submission.submitted_at.isoformat()
                            if submission.submitted_at
                            else None
                        ),
                        "channel": submission.get_submission_channel_display(),
                        "audit_state": (
                            app.get_dataset_audit_state_display()
                            if app.dataset_audit_state
                            else ""
                        ),
                        "submission_state": submission.get_state_display(),
                        "teacher_decision": review.get_outcome_display() if review else "",
                        "admin_decision": (
                            resolution.get_resolution_display() if resolution else ""
                        ),
                        "final_decision": (
                            app.get_final_decision_display()
                            if app.final_decision
                            else ""
                        ),
                        "divergence": app.final_decision_divergence_alert,
                        "submissions": submission_count,
                        "corrections": correction_count,
                    }
                )
        return rows

    def export_audit_csv(
        self,
        term: Any = None,
        *,
        user: Any = None,
        query: str = "",
        status: str = "",
        modality: str = "",
    ) -> HttpResponse:
        from users.models import User

        if not (
            getattr(user, "is_superuser", False)
            or getattr(user, "role", None)
            in {User.Role.SECRETARIAT, User.Role.ADMINISTRATOR}
        ):
            raise PermissionDenied(
                "A exportação do relatório de auditoria é restrita à "
                "Secretaria ou Administração."
            )
        rows = self.build_audit_report_data(
            term, query=query, status=status, modality=modality
        )
        self._log_export(
            user=user,
            export_format=FinancialExportAuditLog.ExportFormat.CSV,
            term=term,
            filters=self._export_filters(term, query, status, modality),
            row_count=len(rows),
            report_type=FinancialExportAuditLog.ReportType.AUDIT,
        )
        response = HttpResponse(content_type="text/csv; charset=utf-8")
        response["Content-Disposition"] = 'attachment; filename="relatorio_auditoria.csv"'
        response.write("\ufeff")
        writer = csv.DictWriter(
            response, fieldnames=AUDIT_FIELDS, delimiter=";", lineterminator="\n"
        )
        writer.writeheader()
        for row in rows:
            writer.writerow(
                {
                    field: sanitize_export_cell(row.get(field))
                    for field in AUDIT_FIELDS
                }
            )
        return response
