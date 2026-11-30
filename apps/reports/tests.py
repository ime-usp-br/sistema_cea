from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from django.core.cache import cache
from django.core.exceptions import PermissionDenied
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from applications.final_decision import FinalDecisionService
from applications.models import ServiceApplication
from applications.services import ApplicationSubmissionService
from audits.services import DatasetAuditService
from bank_slips.models import BankSlipPaymentInstrument
from files.models import FileAsset
from payments.models import PaymentInstrument, RefundRequest
from reports.models import FinancialExportAuditLog
from reports.services import ReportService
from terms.models import AcademicTerm
from users.models import User


class ReportScenarioTests(TestCase):
    def setUp(self) -> None:
        self.secretariat = User.objects.create_user(
            username="secretaria1",
            email="secretaria@example.com",
            password="pass",
            role=User.Role.SECRETARIAT,
        )
        self.administrator = User.objects.create_user(
            username="admin1",
            email="admin@example.com",
            password="pass",
            role=User.Role.ADMINISTRATOR,
        )
        self.candidate = User.objects.create_user(
            username="candidate1",
            email="candidate@example.com",
            password="pass",
            role=User.Role.CANDIDATE,
        )
        self.teacher = User.objects.create_user(
            username="teacher1",
            email="teacher@example.com",
            password="pass",
            role=User.Role.TEACHER,
        )
        self.term = AcademicTerm.objects.create(year=2026, period="first")
        self.service = ReportService()

    def create_project(self, **overrides) -> ServiceApplication:
        payload: dict[str, Any] = {
            "term": self.term,
            "owner": self.candidate,
            "modality": "project",
            "researcher_name": "Maria Pesquisadora",
            "contact_email": "maria@example.com",
        }
        payload.update(overrides)
        return ApplicationSubmissionService().create_application(**payload)

    def ensure_fee(self, app: ServiceApplication):
        from payments.services import FeeCalculationService

        fee = app.fee_requirements.first()
        if fee is None:
            fee = FeeCalculationService().create_application_fee(app)
        assert fee is not None
        return fee

    def create_paid_instrument(self, app: ServiceApplication, method: str) -> None:
        fee = self.ensure_fee(app)
        PaymentInstrument.objects.create(
            fee_requirement=fee,
            method=method,
            state=PaymentInstrument.State.PAID,
            amount=fee.amount,
        )
        app.payment_state = ServiceApplication.PaymentState.PAID
        app.save(update_fields=["payment_state", "updated_at"])

    def test_TS_REP_001_relatorio_financeiro_reune_taxas_e_metodos(self):
        app = self.create_project()
        self.create_paid_instrument(app, PaymentInstrument.Method.PIX)
        rows = self.service.build_financial_report_data()
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row["protocol"], app.protocol)
        self.assertEqual(row["candidate"], "Maria Pesquisadora")
        fee_cell = row["fees"]["application_fee"]
        self.assertEqual(fee_cell["amount"], Decimal("80.00"))
        self.assertEqual(fee_cell["method"], "pix")
        self.assertEqual(fee_cell["status"], "Pago")

    def test_TS_REP_004_exportacao_csv_bom_e_delimitador(self):
        app = self.create_project()
        self.create_paid_instrument(app, PaymentInstrument.Method.PIX)
        response = self.service.export_financial_csv()
        self.assertEqual(response["Content-Type"], "text/csv; charset=utf-8")
        content = response.content.decode("utf-8")
        self.assertTrue(content.startswith("\ufeff"))
        header_line = content.split("\n", 1)[0].lstrip("\ufeff")
        self.assertIn(";", header_line)
        self.assertIn("Protocolo", header_line)
        self.assertIn("Taxa de Inscrição", header_line)
        self.assertIn(app.protocol, content)

    def test_TS_REP_005_exportacao_xlsx_colunas_financeiras(self):
        from io import BytesIO

        import openpyxl

        app = self.create_project()
        self.create_paid_instrument(app, PaymentInstrument.Method.PIX)
        response = self.service.export_financial_xlsx()
        self.assertIn("attachment", response["Content-Disposition"])
        workbook = openpyxl.load_workbook(BytesIO(response.content))
        sheet = workbook.active
        header = [cell.value for cell in sheet[1]]
        self.assertIn("Protocolo", header)
        protocols = [
            row[header.index("Protocolo")].value
            for row in sheet.iter_rows(min_row=2)
        ]
        self.assertIn(app.protocol, protocols)

    def test_TS_REP_006_relatorio_auditoria_mostra_submissoes_e_decisoes(self):
        app = self.create_project()
        self.create_paid_instrument(app, PaymentInstrument.Method.PIX)
        audit_service = DatasetAuditService()
        app.lifecycle_status = ServiceApplication.LifecycleStatus.AWAITING_AUDIT_SELECTION
        app.dataset_audit_required = True
        app.save(
            update_fields=["lifecycle_status", "dataset_audit_required", "updated_at"]
        )
        audit_service.select_for_audit(
            applications=[app], selected_by=self.secretariat
        )
        app.refresh_from_db()
        submission = audit_service.submit_dataset(
            application=app,
            submitted_by=self.candidate,
            channel="external_link",
            external_url="https://example.com/dados",
            external_link_declaration=True,
            desidentification_declared=True,
        )
        audit_service.review_submission(
            submission=submission,
            reviewer=self.teacher,
            outcome="approved",
            note="Submissão aprovada para o relatório.",
        )
        rows = self.service.build_audit_report_data()
        row = next(r for r in rows if r["protocol"] == app.protocol)
        self.assertEqual(row["project"], app.project_title or "")
        self.assertEqual(row["channel"], "Link externo")
        self.assertEqual(row["teacher_decision"], "Aprovado")
        self.assertEqual(row["submissions"], 1)
        self.assertEqual(row["corrections"], 0)

    # TST-REP-018
    def test_TST_REP_018_relatorio_auditoria_inclui_parecer_e_divergencia(self):
        app = self.create_project()
        self.create_paid_instrument(app, PaymentInstrument.Method.PIX)
        audit_service = DatasetAuditService()
        app.lifecycle_status = (
            ServiceApplication.LifecycleStatus.AWAITING_AUDIT_SELECTION
        )
        app.dataset_audit_required = True
        app.save(
            update_fields=["lifecycle_status", "dataset_audit_required", "updated_at"]
        )
        audit_service.select_for_audit(
            applications=[app], selected_by=self.secretariat
        )
        app.refresh_from_db()
        submission = audit_service.submit_dataset(
            application=app,
            submitted_by=self.candidate,
            channel="external_link",
            external_url="https://example.com/relatorio",
            external_link_declaration=True,
            desidentification_declared=True,
        )
        audit_service.review_submission(
            submission=submission,
            reviewer=self.teacher,
            outcome="approved",
            note="Auditoria aprovada no relatório.",
        )
        app.refresh_from_db()
        FinalDecisionService().record_final_decision(
            application=app,
            decided_by=self.secretariat,
            decision="not_approved",
            note="Divergência fundamentada da auditoria.",
            acknowledge_divergence=True,
        )
        rows = self.service.build_audit_report_data(term=self.term)
        row = next(item for item in rows if item["protocol"] == app.protocol)
        self.assertEqual(row["final_decision"], "Não aprovado")
        self.assertTrue(row["divergence"])

    # TST-REP-019
    def test_TST_REP_019_exportacao_auditoria_restrita_e_registrada(self):
        with self.assertRaises(PermissionDenied):
            self.service.export_audit_csv(user=self.candidate)
        self.assertFalse(FinancialExportAuditLog.objects.exists())

        self.client.force_login(self.candidate)
        denied = self.client.get(
            reverse("reports:audit_csv"), {"term": "all", "confirm": "1"}
        )
        self.assertEqual(denied.status_code, 403)

        self.client.force_login(self.secretariat)
        response = self.client.get(
            reverse("reports:audit_csv"), {"term": "all", "confirm": "1"}
        )
        self.assertEqual(response.status_code, 200)
        log = FinancialExportAuditLog.objects.get()
        self.assertEqual(
            log.report_type, FinancialExportAuditLog.ReportType.AUDIT
        )
        self.assertEqual(
            log.export_format, FinancialExportAuditLog.ExportFormat.CSV
        )
        assert log.filters is not None
        self.assertEqual(log.filters["term"], "all")

    # TST-REP-001
    def test_views_requerem_permissao_secretaria(self):
        self.client.force_login(self.candidate)
        response = self.client.get(reverse("reports:financial_report"))
        self.assertEqual(response.status_code, 403)
        response = self.client.get(reverse("reports:audit_report"))
        self.assertEqual(response.status_code, 403)

    def _paid_bank_slip(
        self,
        fee,
        *,
        reference: str,
        amount: Decimal,
        payment_date: date,
        paid_at: datetime,
        state: str = PaymentInstrument.State.PAID,
        requires_refund: bool = False,
    ) -> PaymentInstrument:
        instrument = PaymentInstrument.objects.create(
            fee_requirement=fee,
            method=PaymentInstrument.Method.BANK_SLIP,
            state=state,
            amount=amount,
            paid_at=paid_at,
            requires_refund=requires_refund,
        )
        BankSlipPaymentInstrument.objects.create(
            payment_instrument=instrument,
            bank_slip_reference=reference,
            bank_status=BankSlipPaymentInstrument.BankStatus.PAID,
            document_amount=amount,
            paid_amount=amount,
            payment_date=payment_date,
        )
        return instrument

    def test_TS_REP_008_boleto_pago_prevalece_sobre_pix_cancelado(self):
        app = self.create_project()
        fee = self.ensure_fee(app)
        self._paid_bank_slip(
            fee,
            reference="B-001",
            amount=fee.amount,
            payment_date=date(2026, 1, 10),
            paid_at=datetime(2026, 1, 10, 12, tzinfo=UTC),
        )
        PaymentInstrument.objects.create(
            fee_requirement=fee,
            method=PaymentInstrument.Method.PIX,
            state=PaymentInstrument.State.CANCELED,
            amount=fee.amount,
        )
        rows = self.service.build_financial_report_data(term=self.term)
        cell = rows[0]["fees"]["application_fee"]
        self.assertEqual(cell["status"], "Pago")
        self.assertEqual(cell["method"], PaymentInstrument.Method.BANK_SLIP)
        self.assertFalse(cell["duplicate"])

    def test_TS_REP_009_duplicidade_usa_pagamento_mais_recente_por_paid_at(self):
        app = self.create_project()
        fee = self.ensure_fee(app)
        PaymentInstrument.objects.create(
            fee_requirement=fee,
            method=PaymentInstrument.Method.PIX,
            state=PaymentInstrument.State.PAID,
            amount=fee.amount,
            paid_at=datetime(2026, 1, 5, 10, tzinfo=UTC),
        )
        self._paid_bank_slip(
            fee,
            reference="B-002",
            amount=fee.amount,
            payment_date=date(2026, 2, 20),
            paid_at=datetime(2026, 2, 20, 10, tzinfo=UTC),
            state=PaymentInstrument.State.REQUIRES_REVIEW,
            requires_refund=True,
        )
        rows = self.service.build_financial_report_data(term=self.term)
        cell = rows[0]["fees"]["application_fee"]
        self.assertEqual(cell["method"], PaymentInstrument.Method.BANK_SLIP)
        self.assertTrue(cell["duplicate"])
        self.assertEqual(cell["duplicate_count"], 2)
        self.assertEqual(cell["total_received"], Decimal("160.00"))
        self.assertEqual(rows[0]["total_received"], Decimal("160.00"))

    def test_TS_REP_010_formula_em_nome_e_escapada_em_csv_e_xlsx(self):
        from io import BytesIO

        import openpyxl

        app = self.create_project(researcher_name="=CMD|' /C calc'!A0")
        self.create_paid_instrument(app, PaymentInstrument.Method.PIX)
        csv_response = self.service.export_financial_csv(term=self.term)
        csv_content = csv_response.content.decode("utf-8-sig")
        self.assertIn("'=CMD|' /C calc'!A0", csv_content)

        xlsx_response = self.service.export_financial_xlsx(term=self.term)
        workbook = openpyxl.load_workbook(BytesIO(xlsx_response.content))
        sheet = workbook.active
        header = [cell.value for cell in sheet[1]]
        name_index = header.index("Pesquisador") + 1
        value = sheet.cell(row=2, column=name_index).value
        self.assertEqual(value, "'=CMD|' /C calc'!A0")

    def test_TS_REP_011_exportacao_grava_audit_log_com_filtros(self):
        app = self.create_project()
        self.create_paid_instrument(app, PaymentInstrument.Method.PIX)
        self.client.force_login(self.secretariat)
        response = self.client.get(
            reverse("reports:financial_csv"),
            {"term": str(self.term.pk), "q": app.protocol},
        )
        self.assertEqual(response.status_code, 200)
        log = FinancialExportAuditLog.objects.get()
        self.assertEqual(log.user, self.secretariat)
        self.assertEqual(log.export_format, FinancialExportAuditLog.ExportFormat.CSV)
        self.assertEqual(log.report_type, FinancialExportAuditLog.ReportType.FINANCIAL)
        self.assertEqual(log.term, self.term)
        self.assertIsNotNone(log.filters)
        assert log.filters is not None
        self.assertEqual(log.filters["term"], str(self.term.pk))
        self.assertEqual(log.filters["q"], app.protocol)
        self.assertEqual(log.row_count, 1)

        self.client.get(
            reverse("reports:financial_xlsx"), {"term": self.term.pk}
        )
        self.assertEqual(FinancialExportAuditLog.objects.count(), 2)
        self.assertTrue(
            FinancialExportAuditLog.objects.filter(
                export_format=FinancialExportAuditLog.ExportFormat.XLSX
            ).exists()
        )

    def test_TS_REP_012_html_mascara_pii_e_exportacao_exporta_integral(self):
        app = self.create_project(
            tax_id="123.456.789-01",
            refund_account_holder_name="Maria",
            refund_account_holder_tax_id="123.456.789-01",
            refund_bank_name="Banco Teste",
            refund_branch_number="0001",
            refund_bank_account_number="12345-6",
            refund_bank_account_type="checking",
        )
        self.create_paid_instrument(app, PaymentInstrument.Method.PIX)
        self.client.force_login(self.secretariat)
        html = self.client.get(
            reverse("reports:financial_report"), {"term": self.term.pk}
        ).content.decode("utf-8")
        self.assertIn("***.456.789-**", html)
        self.assertIn("****345-6", html)
        self.assertNotIn("123.456.789-01", html)

        csv_content = self.service.export_financial_csv(term=self.term).content.decode(
            "utf-8-sig"
        )
        self.assertIn("123.456.789-01", csv_content)
        self.assertIn("12345-6", csv_content)

    def test_TS_REP_013_term_all_exige_confirmacao_e_aviso_de_pii(self):
        app = self.create_project()
        self.create_paid_instrument(app, PaymentInstrument.Method.PIX)
        self.client.force_login(self.secretariat)
        confirmation = self.client.get(
            reverse("reports:financial_report"), {"term": "all"}
        )
        self.assertContains(confirmation, "Confirmação obrigatória")
        self.assertContains(confirmation, "dados pessoais")
        self.assertNotContains(confirmation, app.protocol)

        confirmed = self.client.get(
            reverse("reports:financial_report"), {"term": "all", "confirm": "1"}
        )
        self.assertContains(confirmed, app.protocol)
        self.assertContains(confirmed, "Documento sigiloso")

        blocked = self.client.get(
            reverse("reports:financial_csv"), {"term": "all"}
        )
        self.assertEqual(blocked.status_code, 400)
        allowed = self.client.get(
            reverse("reports:financial_csv"), {"term": "all", "confirm": "1"}
        )
        self.assertEqual(allowed.status_code, 200)
        allowed_log = FinancialExportAuditLog.objects.get()
        self.assertIsNotNone(allowed_log.filters)
        assert allowed_log.filters is not None
        self.assertEqual(allowed_log.filters["term"], "all")

    def test_TS_REP_014_auditoria_conta_submissoes_e_correcoes_reais(self):
        app = self.create_project()
        self.create_paid_instrument(app, PaymentInstrument.Method.PIX)
        audit_service = DatasetAuditService()
        app.lifecycle_status = ServiceApplication.LifecycleStatus.AWAITING_AUDIT_SELECTION
        app.dataset_audit_required = True
        app.save(
            update_fields=["lifecycle_status", "dataset_audit_required", "updated_at"]
        )
        audit_service.select_for_audit(
            applications=[app], selected_by=self.secretariat
        )
        app.refresh_from_db()
        first = audit_service.submit_dataset(
            application=app,
            submitted_by=self.candidate,
            channel="external_link",
            external_url="https://example.com/primeira",
            external_link_declaration=True,
            desidentification_declared=True,
        )
        audit_service.review_submission(
            submission=first,
            reviewer=self.teacher,
            outcome="needs_correction",
            note="Solicitada correção da primeira submissão.",
        )
        app.refresh_from_db()
        second = audit_service.submit_dataset(
            application=app,
            submitted_by=self.candidate,
            channel="external_link",
            external_url="https://example.com/segunda",
            external_link_declaration=True,
            desidentification_declared=True,
        )
        audit_service.review_submission(
            submission=second,
            reviewer=self.teacher,
            outcome="approved",
            note="Segunda submissão aprovada.",
        )
        rows = self.service.build_audit_report_data(term=self.term)
        self.assertEqual(len(rows), 2)
        self.assertTrue(all(row["submissions"] == 2 for row in rows))
        self.assertTrue(all(row["corrections"] == 1 for row in rows))

    def test_TS_REP_015_relatorio_exibe_devolucao_e_saldo_liquido(self):
        app = self.create_project()
        self.create_paid_instrument(app, PaymentInstrument.Method.PIX)
        receipt = FileAsset.objects.create(
            original_filename="comprovante.pdf",
            storage_key=f"payment_receipt/{app.pk}/comprovante.pdf",
            purpose=FileAsset.Purpose.PAYMENT_RECEIPT,
            application=app,
            uploaded_by=self.secretariat,
        )
        executed_at = timezone.now()
        RefundRequest.objects.create(
            application=app,
            status=RefundRequest.Status.EXECUTED,
            amount=Decimal("30.00"),
            reason="Desistência",
            receipt_file_asset=receipt,
            approved_by=self.secretariat,
            approved_at=executed_at,
            executed_by=self.secretariat,
            executed_at=executed_at,
        )
        row = self.service.build_financial_report_data(term=self.term)[0]
        self.assertEqual(row["refund_status"], "Executado")
        self.assertEqual(row["refunded_amount"], Decimal("30.00"))
        self.assertEqual(row["total_received"], Decimal("80.00"))
        self.assertEqual(row["net_amount"], Decimal("50.00"))

        self.client.force_login(self.secretariat)
        html = self.client.get(
            reverse("reports:financial_report"), {"term": self.term.pk}
        ).content.decode("utf-8")
        self.assertIn("Saldo líquido", html)
        self.assertIn("Devolvido", html)

    def test_TS_REP_016_relatorios_paginam_e_filtram(self):
        for index in range(30):
            ServiceApplication.objects.create(
                term=self.term,
                owner=self.candidate,
                protocol=f"90000{index:04d}",
                modality=(
                    ServiceApplication.Modality.PROJECT
                    if index % 2 == 0
                    else ServiceApplication.Modality.CONSULTATION
                ),
                lifecycle_status=ServiceApplication.LifecycleStatus.AWAITING_PAYMENT,
                researcher_name=f"Pessoa {index}",
                contact_email=f"pessoa{index}@example.com",
            )
        self.client.force_login(self.secretariat)
        first = self.client.get(
            reverse("reports:financial_report"),
            {"term": str(self.term.pk), "page_size": "25"},
        )
        self.assertEqual(len(first.context["rows"]), 25)
        self.assertEqual(first.context["page_obj"].paginator.count, 30)
        second = self.client.get(
            reverse("reports:financial_report"),
            {"term": str(self.term.pk), "page_size": "25", "page": "2"},
        )
        self.assertEqual(len(second.context["rows"]), 5)

        filtered = self.client.get(
            reverse("reports:financial_report"),
            {
                "term": str(self.term.pk),
                "q": "900000007",
                "modality": ServiceApplication.Modality.CONSULTATION,
            },
        )
        self.assertEqual(len(filtered.context["rows"]), 1)
        self.assertEqual(filtered.context["rows"][0]["protocol"], "900000007")

    # TST-REP-002
    def test_views_disponiveis_para_secretaria_e_admin(self):
        for user in (self.secretariat, self.administrator):
            self.client.force_login(user)
            self.assertEqual(
                self.client.get(reverse("reports:financial_report")).status_code, 200
            )
            self.assertEqual(
                self.client.get(reverse("reports:audit_report")).status_code, 200
            )
            self.assertEqual(
                self.client.get(reverse("reports:financial_csv")).status_code, 200
            )
            self.assertEqual(
                self.client.get(reverse("reports:financial_xlsx")).status_code, 200
            )

    # TST-REP-017
    def test_relatorio_financeiro_sem_regressao_n_mais_1(self) -> None:
        first = self.create_project()
        self.create_paid_instrument(first, PaymentInstrument.Method.PIX)
        self.client.force_login(self.secretariat)
        cache.clear()
        AcademicTerm.current()
        AcademicTerm.cached_list()

        def count_queries() -> int:
            with CaptureQueriesContext(connection) as ctx:
                response = self.client.get(
                    reverse("reports:financial_report"),
                    {"term": str(self.term.pk), "page_size": "50"},
                )
                self.assertEqual(response.status_code, 200)
            return len(ctx)

        baseline = count_queries()
        for index in range(5):
            application = self.create_project(
                researcher_name=f"Pessoa {index}",
                contact_email=f"pessoa{index}@example.com",
            )
            self.create_paid_instrument(application, PaymentInstrument.Method.PIX)
            fee = application.fee_requirements.first()
            assert fee is not None
            PaymentInstrument.objects.create(
                fee_requirement=fee,
                method=PaymentInstrument.Method.BANK_SLIP,
                state=PaymentInstrument.State.CANCELED,
                amount=fee.amount,
            )
        after = count_queries()
        self.assertEqual(
            baseline,
            after,
            f"Relatório financeiro disparou N+1 ({baseline} -> {after}).",
        )
